"""Slice-1 online create: session templates and journalled proxy policy cutover."""
import copy
import time
import uuid

import fenced_impact as impact
import fenced_model as m
import fenced_state as state
import fenced_observe as observer
import fenced_policy_projection as projection

MOUNT='/etc/fenced-egress'
PHASES=('prepared','fenced','published','installed','verified','committed')


def policy(manifest):
    from fenced_environment import legacy_squid_policy
    base=legacy_squid_policy(manifest)
    marker='fenced-policy-'+impact.digest(manifest['egress'])
    # Manager is reachable only from proxy loopback via docker exec; never from sessions.
    # Squid 5.7 mgr:config crashes without an explicit logformat (upstream bug 5344).
    return ('logformat fenced %ts.%03tu %rm %ru %>Hs\nworkers 1\nvisible_hostname '+marker+'\nacl fenced_manager url_regex -i ^cache_object:// ^https?://[^/]+/squid-internal-mgr/\n'
            'acl fenced_loopback src 127.0.0.1/32 ::1\nhttp_access allow fenced_manager fenced_loopback\n'
            'http_access deny fenced_manager\ncachemgr_passwd none config\n'+base)


def directory(env):return env.directory/'egress-policies'


def prepare(env, manifest, publish=False):
    from fenced_environment import require
    root=directory(env)
    require(',' not in str(root),'policy directory contains a mount separator')
    text=policy(manifest);generation=root/(impact.digest(text)+'.conf')
    previous=projection.read(generation,env.roots)
    require(previous is None or previous==text,'policy generation changed')
    projection.publish(generation,text,env.roots)
    if publish:projection.publish(root/'squid.conf',text,env.roots)
    return generation


def validate_policy(env, manifest):
    generation=prepare(env,manifest)
    sid=str(uuid.uuid4());name=m.resource_name(env.name,'session',sid)
    cid=env.docker.call('container','create','--name',name,*env.labels('session',session=sid),
        '--network','none','--read-only','--cap-drop','ALL','--security-opt','no-new-privileges','--user','proxy',
        '--tmpfs','/run:rw,mode=1777','--tmpfs','/var/log/squid:rw,mode=1777','--tmpfs','/var/spool/squid:rw,mode=1777',
        '--mount',f'type=bind,src={directory(env)},dst={MOUNT},readonly',
        '--entrypoint','squid',env.images['egress'],'-k','parse','-f',MOUNT+'/'+generation.name)
    try:
        env.docker.call('container','start','--attach',cid)
        from fenced_environment import require
        require(env.docker.inspect('container',[cid])[0]['State']['ExitCode']==0,'target proxy policy failed syntax validation')
    finally:env.remove_session(cid)


def acknowledged(env, cid, target):
    from fenced_environment import require, Conflict
    try:
        response=env.docker.call('container','exec',cid,'timeout','4','bash','-c',
            "exec 3<>/dev/tcp/127.0.0.1/3128; printf 'GET http://127.0.0.1:3128/squid-internal-mgr/config HTTP/1.0\\r\\nHost: localhost\\r\\n\\r\\n' >&3; cat <&3")
    except UnicodeError as exc:
        raise Conflict('proxy acknowledgement is not valid UTF-8; keep the proxy fenced and use a compatible image') from exc
    require(response.startswith('HTTP/1.1 200') or response.startswith('HTTP/1.0 200'),'active proxy config unavailable')
    lines=[' '.join(line.split()) for line in response.splitlines()]
    desired=policy(target).splitlines()
    require('visible_hostname fenced-policy-'+impact.digest(target['egress']) in lines,'proxy has not acknowledged target generation')
    # Compare the complete ordered access program, not just its marker/file hash.
    require([v for v in lines if v.startswith('http_access ')] == [v for v in desired if v.startswith('http_access ')], 'active proxy access program differs')
    # Squid canonicalizes src addresses, sorts set ACLs and joins regex alternatives.
    # Accept only these known-equivalent renderings; unknown forms fail closed.
    for line in desired:
        if not line.startswith('acl '):continue
        _,name,kind,*values=line.split()
        found=[v.split()[3:] for v in lines if v.startswith('acl '+name+' '+kind+' ')]
        require(len(found)==1,'active proxy ACL missing or repeated: '+name)
        actual=found[0]
        if kind=='src':
            import ipaddress
            try:same={ipaddress.ip_network(v,strict=False) for v in values}=={ipaddress.ip_network(v,strict=False) for v in actual}
            except ValueError:same=False
        elif kind=='url_regex':
            same=actual==values or actual==['-i','|'.join('('+v+')' for v in values[1:])]
        else:same=set(actual)==set(values)
        require(same,'active proxy ACL differs: '+name)
    require(any(v in lines for v in ('acl all src ::/0','acl all src 0.0.0.0/0 ::/0')),'default deny ACL unavailable')
    require('workers 1' in lines,'proxy must use one worker for acknowledgement')


def wait_ack(env,cid,target):
    from fenced_environment import Conflict
    for attempt in range(10):
        try:acknowledged(env,cid,target);return
        except (Conflict,observer.InspectionError):
            if attempt==9:raise
            time.sleep(.2)


def validate(journal):
    value=journal['online']
    m.fields(value,('version','phase','proxy_id','running','restrictive','agent_image_id','proxy_image_id'))
    m.require(value['version']==1 and value['phase'] in PHASES,'invalid online reconcile phase')
    for k in ('running','restrictive'):m.require(type(value[k]) is bool,'invalid online flag')
    for k in ('proxy_id',):
        m.require(value[k] is None or type(value[k]) is str,'invalid online identity')
    for key in ('agent_image_id','proxy_image_id'):
        if key=='proxy_image_id' and value[key] is None:continue
        m.require(type(value[key]) is str and value[key].startswith('sha256:'),'invalid pinned image identity')
        state._digest(value[key][7:])
    m.require('source_manifest' in journal,'online journal needs source manifest')
    source,target=journal['source_manifest'],journal['target_manifest']
    changed=source['egress']!=target['egress']
    m.require(bool(value['proxy_id'])==changed and value['restrictive']==(changed and not impact.additive(source['egress'],target['egress'])),'inconsistent online policy intent')
    m.require(journal['verb']=='create' and not journal['steps'] and source['capabilities']==target['capabilities'] and impact.online(source,target), 'invalid online create scope')


def proxy_raw(env,value,missing=False):
    from fenced_environment import require
    entries=[r for r in env.docker.scan() if r['kind']=='container' and r['name']==m.resource_name(env.name,'egress')]
    if not entries:
        require(missing,'recorded proxy missing without replacement intent');return None
    raw=env.docker.inspect('container',[entries[0]['docker_id']])[0]
    labels=raw['Config']['Labels']
    require(labels.get(observer.PREFIX+'environment-id')==env.record['environment_id'] and labels.get(observer.PREFIX+'role')=='egress','foreign proxy occupant')
    require(raw['Id']==value['proxy_id'],'proxy physical identity changed')
    return raw


def fence(env,value,missing=False):
    from fenced_environment import require
    raw=proxy_raw(env,value,missing)
    if raw and raw['State']['Running']:
        # No graceful drain: accepted revocation boundary requires old tunnels gone.
        env.docker.call('container','kill','--signal','KILL',raw['Id'])
        raw=env.docker.inspect('container',[raw['Id']])[0]
    require(raw is None or not raw['State']['Running'],'proxy quiescence unconfirmed; revocation not applied')
    return raw


def begin(env):
    from fenced_environment import require
    source=copy.deepcopy(env.record['manifest']);target=env.manifest
    observed,sessions,_=env.observation()
    require({(r['kind'],r['name']) for r in env.record['resources']} <= {(r['kind'],r['name']) for r in observed['resources']},'missing recorded resource; recovery required')
    # Check applied configuration, not the desired policy that has not been installed.
    with env.applied():env.check_config()
    changed=source['egress']!=target['egress']
    raw=env.docker.inspect('container',[env.resource('egress')['id']])[0] if changed else None
    legacy=bool(raw and any(v.get('Destination')=='/etc/squid/squid.conf' for v in raw['Mounts']))
    require(not legacy,impact.migration_message(env.name))
    if source['egress']['mode']=='proxy':projection.upgrade(directory(env),policy(source),env.roots)
    if source['image']!=target['image']:env.verify_image_tools()
    if changed:validate_policy(env,target)
    value=dict(version=1,phase='prepared',proxy_id=raw['Id'] if raw else None,running=bool(raw and raw['State']['Running']),
               restrictive=bool(raw and not impact.additive(source['egress'],target['egress'])),
               agent_image_id=env.images['agent'],proxy_image_id=env.images.get('egress'))
    journal=dict(version=1,environment_id=env.record['environment_id'],operation_id=str(uuid.uuid4()),verb='create',
                 source_manifest=source,target_manifest=target,target_digest=state.manifest_digest(target),phase='pending',steps=[],online=value)
    env.save('operation',journal)
    return journal


def run(env, teardown=False):
    from fenced_environment import require, Conflict
    journal=env.snapshot['operation'] or begin(env)
    require(journal['target_digest']==state.manifest_digest(env.manifest),'different operation pending')
    validate(journal);v=journal['online']
    require(env.images['agent']==v['agent_image_id'] and env.images.get('egress')==v['proxy_image_id'],'resolved image changed during pending operation; restore the recorded image before recovery')
    if teardown and v['running']:
        v['running']=False;env.save('operation',journal)
    def phase(name):v['phase']=name;env.save('operation',journal)
    if v['proxy_id']:
        # On every retry, prove the mounted file is target before starting anything.
        # Corrupt/unpublished input is repaired only behind a confirmed fence.
        if v['phase'] in ('published','installed','verified','committed'):
            path=directory(env)/'squid.conf'
            if projection.read(path,env.roots)!=policy(env.manifest):
                fence(env,v);prepare(env,env.manifest,publish=True)
                phase('installed')
            projection.upgrade(directory(env),policy(env.manifest),env.roots)
        if teardown:fence(env,v)
        if v['phase']=='prepared':
            if v['restrictive'] or not v['running']:fence(env,v)
            phase('fenced')
        if v['phase']=='fenced':
            # After a crash re-establish quiescence before publishing any restriction.
            if v['restrictive'] or not v['running']:fence(env,v)
            prepare(env,env.manifest,publish=True);phase('published')
        if v['phase']=='published':
            raw=proxy_raw(env,v)
            phase('installed')
        if v['phase']=='installed':
            raw=proxy_raw(env,v)
            if not teardown:env.check_config()
            if v['running']:
                try:
                    if raw['State']['Running'] and not v['restrictive']:
                        # Squid -k rejects PID 1; signal the exact container's foreground Squid.
                        env.docker.call('container','kill','--signal','HUP',raw['Id'])
                    elif not raw['State']['Running']:env.docker.call('container','start',raw['Id'])
                    wait_ack(env,raw['Id'],env.manifest)
                except (Conflict,observer.InspectionError):
                    fence(env,v)
                    env.docker.call('container','start',raw['Id'])
                    try:wait_ack(env,raw['Id'],env.manifest)
                    except BaseException:
                        fence(env,v);raise
            else:fence(env,v)
            phase('verified')
        if v['phase'] in ('verified','committed') and v['running']:
            raw=proxy_raw(env,v)
            try:wait_ack(env,raw['Id'],env.manifest)
            except (Conflict,observer.InspectionError):
                fence(env,v)
                # Leave intent recoverable, without starting an unverified process.
                phase('installed');raise
        if v['phase']=='verified':
            # Atomic per-component applied projection; template still source until completion.
            applied=copy.deepcopy(env.record['manifest']);applied['egress']=env.manifest['egress']
            env.save('record',{**env.record,'manifest':applied});phase('committed')
    else:phase('committed')
    if v['proxy_id']:
        from fenced_environment import atomic
        atomic(env.directory/'squid.conf',policy(env.manifest))
    # Old images/mount grants stay in immutable launch snapshots. No session mutation.
    env.save('record',{**env.record,'manifest':env.manifest})
    from fenced_launch import reports
    _,sessions,_=env.observation(permit_pending=True)
    result=reports(env.directory,env.roots,sessions,env.manifest,impact.changes(journal['source_manifest'],env.manifest))
    env.end_operation()
    return dict(name=env.name,created=False,reconciled=True,session_impact=result)


def teardown_pending(env, sessions=False, action='stop'):
    """Complete pending policy only in stopped form; never revive broader old policy."""
    journal=env.snapshot['operation']
    if journal and 'services' in journal:
        from fenced_service_reconcile import teardown
        return teardown(env, sessions, action)
    if not journal or 'online' not in journal:return
    # Refusal must precede any proxy effect, including recovery. Observe labels even
    # when the policy is pending and readiness is not yet established.
    _,observed,active,conflicts,_=observer.observe(env.name,env.manifest,env.snapshot,env.pools,env.docker)
    from fenced_environment import require
    require(observed is not None and not conflicts,'incomplete ownership observation during recovery')
    env.require_sessions(active,sessions,action)
    desired=env.manifest
    try:
        env.manifest=journal['target_manifest']
        # Teardown must not depend on image tags still resolving or start-time
        # adapter prerequisites. No create/start occurs on this recovery path.
        env.images={'agent':journal['online']['agent_image_id']}
        if journal['online']['proxy_image_id']:env.images['egress']=journal['online']['proxy_image_id']
        run(env,teardown=True)
    finally:env.manifest=desired
