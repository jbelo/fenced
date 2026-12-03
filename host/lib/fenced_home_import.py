"""Explicit, restartable import into a new private home; source always read-only."""
import hashlib
import json
import os
import re
import shlex
import uuid

import fenced_model as m
import fenced_state as state

FILE = 'home-import.json'


def journal(directory, roots, record):
    value=state.read_json(directory/FILE, roots)
    if value is None:return None
    m.fields(value,('version','environment_id','target_id','source','source_fingerprint','operation_id','phase'))
    m.require(value['version']==1 and record and value['environment_id']==record['environment_id'],'home import identity mismatch')
    m.identifier(value['operation_id']);m.identifier(value['target_id'])
    m.require(value['phase'] in ('copying','publishing','complete'),'invalid home import phase')
    volume_name(value['source'])
    m.require(re.fullmatch('[a-f0-9]{64}',value['source_fingerprint']),'invalid home import source fingerprint')
    target=next((r for r in record['resources'] if r['role']=='agenthome'),None)
    m.require(target and target['id']==value['target_id'],'home import target identity changed')
    return value


def volume_name(value):
    m.require(type(value) is str and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*',value),'source must be an existing named Docker volume')
    return value


def fingerprint(raw):
    # Docker volumes have no opaque physical ID: capture the full inspected identity,
    # including CreatedAt, labels and mountpoint, without exposing file contents.
    return hashlib.sha256(json.dumps(raw,sort_keys=True,separators=(',',':')).encode()).hexdigest()


def helper(env, script, source=None, readonly=False):
    from fenced_environment import require
    sid=str(uuid.uuid4());name=m.resource_name(env.name,'session',sid)
    args=['container','create','--name',name,*env.labels('session',session=sid),
          '--network','none','--read-only','--user','0:0','--cap-drop','ALL','--security-opt','no-new-privileges',
          '--tmpfs','/tmp:rw,mode=1777','--cap-add','DAC_OVERRIDE']
    if not readonly: args+=['--cap-add','CHOWN','--cap-add','FOWNER']
    args+=['--mount',f'type=volume,src={env.resource("agenthome")["name"]},dst=/target,volume-nocopy'+(',readonly' if readonly else '')]
    if source:args+=['--mount',f'type=volume,src={source},dst=/source,readonly,volume-nocopy']
    cid=env.docker.call(*args,'--entrypoint','/bin/bash',env.images['agent'],'-ec','set -euo pipefail; '+script)
    try:
        env.docker.call('container','start','--attach',cid,capture=False)
        raw=env.docker.inspect('container',[cid])[0]
        require(raw['State']['ExitCode']==0,'home import failed; source unchanged; retry import-home with the same source')
    finally:env.remove_session(cid)


def run(env, source):
    from fenced_environment import require, atomic
    volume_name(source)
    require(env.record is not None,'environment absent; run create first')
    require(not env.snapshot['operation'],'pending lifecycle operation; resume it first')
    require(m.resource_manifest(env.record['manifest']) == m.resource_manifest(env.manifest), 'manifest changed; reconcile with create before import-home')
    env.preflight(); observed,sessions,plan=env.observation()
    require(not (env.snapshot['runtime'] or {}).get('started') and not any(r['kind']=='container' and r['status']=='running' for r in observed['resources']),
            'import-home requires a created, stopped environment')
    require(not any(r['active'] for r in sessions),'exit all sessions before import-home')
    require({(r['kind'],r['name']) for r in m.desired(env.name,env.manifest)} <= {(r['kind'],r['name']) for r in observed['resources']},'environment incomplete; run create first')
    env.check_config()
    target=env.resource('agenthome');require(source!=target['name'],'source and target home must differ')
    import fenced_home_setup
    setup=fenced_home_setup.receipt(env)
    require(not setup or setup['mode']=='import', 'home was prepared; import requires an empty target created with --for-import')
    value=journal(env.directory,env.roots,env.record)
    if value:
        require(value['source']==source,'home already imported or import pending from a different source')
        if value['phase']=='complete':return {'name':env.name,'imported':False,'complete':True}
    raw=env.docker.inspect('volume',[source])[0]
    require(raw['Name']==source and raw['Driver']=='local' and not raw.get('Options'),'source volume must use the local driver without options')
    token=fingerprint(raw)
    users=set()
    for volume in (source,target['name']):
        users.update(env.docker.run('container','ls','--all','--quiet','--no-trunc','--filter','volume='+volume,json_output=False))
    containers=env.docker.inspect('container',sorted(users))
    require(not any(c['State']['Running'] and any(x.get('Name') in (source,target['name']) for x in c['Mounts']) for c in containers),
            'stop all containers using the source or target volume before import-home')
    if value:require(value['source_fingerprint']==token,'source volume identity changed; refusing import recovery')
    else:
        helper(env,'test -z "$(ls -A /target)"',readonly=True)
        value=dict(version=1,environment_id=env.record['environment_id'],target_id=target['id'],source=source,
                   source_fingerprint=token,operation_id=str(uuid.uuid4()),phase='copying')
        atomic(env.directory/FILE,value)
    env.marker(False)
    stage='.fenced-import-'+value['operation_id']; dest='/target/'+stage
    if value['phase']=='copying':
        # Only this journal's staging directory may exist. It contains our copy, never
        # source data. A retry discards only that copy and recopies a quiesced source.
        script=f'''test -z "$(find /target -mindepth 1 -maxdepth 1 ! -name {shlex.quote(stage)} -print -quit)"
test -z "$(find /source -mindepth 1 -maxdepth 1 -name '.fenced-import-*' -print -quit)"
test -z "$(find /source -xdev ! -type d ! -type f ! -type l -print -quit)"
rm -rf -- {dest}; mkdir -- {dest}
tar -C /source --exclude='./.fenced-owner' -cf - . | tar -C {dest} --no-same-owner -xpf -
chown -hR {os.getuid()}:{os.getgid()} {dest}
sync
'''
        helper(env,script,source)
        require(fingerprint(env.docker.inspect('volume',[source])[0])==token,'source volume identity changed during import')
        value['phase']='publishing';atomic(env.directory/FILE,value)
    # Entry-by-entry publication resumes after interruption without overwriting
    # already published entries. The source remains unnecessary in this phase.
    script=f'''test ! -L {dest}
if [ -d {dest} ]; then
 find {dest} -mindepth 1 -maxdepth 1 -exec mv -n -t /target -- {{}} +
 test -z "$(ls -A {dest})"
 printf %s {shlex.quote(env.record['environment_id'])} > /target/.fenced-owner
 sync
 rmdir -- {dest}
else
 test "$(cat /target/.fenced-owner)" = {shlex.quote(env.record['environment_id'])}
fi
chown {os.getuid()}:{os.getgid()} /target /target/.fenced-owner
sync
'''
    helper(env,script)
    value['phase']='complete';atomic(env.directory/FILE,value)
    return {'name':env.name,'imported':True,'complete':True}
