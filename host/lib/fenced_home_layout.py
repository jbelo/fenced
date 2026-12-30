"""Declared home structure, mount-derived layout, and scoped session preparation."""
import json
import os
from pathlib import Path, PurePosixPath
import re
import shlex
import stat
import sys
import uuid

import fenced_model as m
import fenced_observe as observer

HOME = '/home/agent'
LIMIT = 256


def relative(path):
    m.require(isinstance(path, str) and len(path) <= 1024 and
              re.fullmatch(r'[A-Za-z0-9._/-]+', path) and
              not path.startswith('/') and all(x not in ('', '.', '..') for x in path.split('/')) and
              len(path.split('/')) <= 16, 'invalid home layout path')
    return path


def validate(entries):
    m.require(type(entries) is list and len(entries) <= LIMIT, 'invalid/bounded home layout entries')
    for entry in entries:
        m.fields(entry, ('path', 'kind', 'owner', 'mode'))
        relative(entry['path'])
        m.require(entry['kind'] in ('folder', 'folder-mountpoint') and entry['owner'] == 'session', 'invalid home layout kind/owner')
        m.require(isinstance(entry['mode'], str) and re.fullmatch(r'0[0-7]{3}', entry['mode']) and
                  int(entry['mode'], 8) & 0o700 == 0o700, 'invalid home layout mode; owner rwx required')
    return entries


def core_entries():
    base = Path(__file__).resolve().parent
    path = base/'home-layout.json' if (base/'home-layout.json').exists() else base.parent/'home-layout.json'
    value = m.read_data(path); m.fields(value, ('version', 'entries'))
    m.require(type(value['version']) is int and value['version'] == 1, 'unsupported home layout version')
    return validate(value['entries'])


def mount_entries(argv, origin):
    result = []
    i = 0
    while i < len(argv):
        flag = argv[i]; m.require(i+1 < len(argv) and flag in ('--mount', '--tmpfs'), 'unsupported extra session mount argument')
        value = argv[i+1]; i += 2
        if flag == '--tmpfs':
            destination = value.split(':', 1)[0]; kind = 'folder'
        else:
            pairs = [p.split('=', 1) for p in value.split(',')]
            keys = [p[0] for p in pairs]
            m.require(len(keys) == len(set(keys)), 'duplicate session mount fields')
            opts = {p[0]: p[1] if len(p)==2 else True for p in pairs}
            destinations = [opts[k] for k in ('dst', 'destination', 'target') if k in opts]
            m.require(len(destinations)==1 and isinstance(destinations[0], str), 'ambiguous session mount destination')
            destination = destinations[0]
            m.require(destination.startswith('/') and str(PurePosixPath(destination)) == destination and '..' not in PurePosixPath(destination).parts, 'noncanonical session mount destination')
            kind = opts.get('type')
            m.require(destination != HOME, 'extra must not replace the agent home volume')
            if not destination.startswith(HOME+'/'): continue
            if kind == 'bind':
                sources = [opts[k] for k in ('src', 'source') if k in opts]
                m.require(len(sources)==1, 'ambiguous home mount source')
                info = Path(sources[0]).lstat()
                m.require(stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode), 'home bind source must be a regular file or directory')
                kind = 'folder' if stat.S_ISDIR(info.st_mode) else 'file'
            else:
                m.require(kind in ('volume', 'tmpfs'), 'unsupported home mount type')
                kind = 'folder'
        m.require(destination.startswith('/') and str(PurePosixPath(destination)) == destination and '..' not in PurePosixPath(destination).parts, 'noncanonical session mount destination')
        if destination == HOME: raise m.Error('extra must not replace the agent home volume')
        if destination.startswith(HOME+'/'):
            result.append((relative(destination[len(HOME)+1:]), kind, origin))
    return result


def compute(manifest, mounts, *, declarations=None, uid=None, gid=None):
    owner = {'uid': os.getuid() if uid is None else uid, 'gid': os.getgid() if gid is None else gid}
    selected = set(manifest['capabilities']) | set(manifest.get('guidance', {}).get('extras', []))
    if declarations is None:
        catalog = m.catalog()
        declarations = [('core', core_entries())] + [('extra:'+key, catalog[key].get('home_layout', [])) for key in sorted(selected) if key in catalog]
    entries, files, destinations, explicit = {}, set(), {}, {}
    def add(path, kind, mode, origin):
        relative(path)
        old = entries.get(path)
        if old:
            m.require(old['kind'] == kind or {old['kind'],kind} == {'folder','folder-mountpoint'}, 'conflicting home layout kinds')
            if kind=='folder-mountpoint': old['kind']=kind
            old['origin'] = sorted(set(old['origin']) | {origin})
        else: entries[path] = dict(path=path,kind=kind,owner=owner.copy(),mode=mode,origin=[origin])
    def parents(path, origin):
        parts = path.split('/')
        for n in range(1,len(parts)): add('/'.join(parts[:n]), 'folder', '0700', origin)
    for path, kind, origin in mounts:
        relative(path); m.require(path not in destinations, 'duplicate home mount destination: '+path)
        destinations[path]=kind; parents(path,origin)
        if kind=='file': files.add(path)
        else: add(path,'folder-mountpoint','0700',origin)
    for origin, declared in declarations:
        for entry in validate(declared):
            path=entry['path']; parents(path,origin)
            if entry['kind']=='folder-mountpoint': m.require(destinations.get(path)=='folder','declared mountpoint has no directory mount: '+path)
            m.require(path not in explicit or explicit[path]==(entry['kind'],entry['mode']), 'conflicting home layout declaration: '+path)
            explicit[path]=(entry['kind'],entry['mode']); add(path,entry['kind'],entry['mode'],origin)
            entries[path]['mode']=entry['mode']
    m.require(not files.intersection(entries), 'home layout file/folder collision')
    for path in set(entries)|files:
        m.require(not any(path.startswith(other+'/') for other in destinations), 'nested home projection/layout: '+path)
    m.require(len(entries)+len(files)<=LIMIT,'home layout exceeds entry limit')
    result = dict(version=1,owner=owner,entries=[entries[p] for p in sorted(entries,key=lambda p:(p.count('/'),p))],files=sorted(files))
    m.require(len(json.dumps(result)) <= 65536, 'home layout exceeds serialized size limit')
    return result


def extra_mounts(env):
    return [(key, getattr(env.adapters[key], 'session_mounts', lambda: [])()) for key in env.manifest['capabilities']]


def layout(env, extra):
    import fenced_guidance as guidance
    mounts = [(dst[len(HOME)+1:],kind,'core:guidance') for _,dst,kind in guidance.projections(None) if dst.startswith(HOME+'/')]
    for key,args in extra: mounts.extend(mount_entries(args,'extra:'+key))
    return compute(env.manifest,mounts)


def report(env):
    value=layout(env,extra_mounts(env))
    return {'version':1, 'environment':env.name, 'computed_only':True, 'entries':value['entries']}


def human(value):
    lines=['Computed home layout (not a live ownership check):', 'PATH  KIND  OWNER  NEW-MODE  ORIGIN']
    for e in value['entries']:
        lines.append(f'{e["path"]}  {e["kind"]}  {e["owner"]["uid"]}:{e["owner"]["gid"]}  {e["mode"]}  '+','.join(e['origin']))
    return '\n'.join(lines)


def helper_args(env, value, repair=False, search=False):
    from fenced_environment import require
    home=env.resource('agenthome'); raw=env.docker.inspect('volume',[home['name']])[0]; labels=raw.get('Labels') or {}
    require(raw['Name']==home['name'] and labels.get(observer.PREFIX+'volume-id')==home['id'] and
            labels.get(observer.PREFIX+'environment-id')==env.record['environment_id'] and labels.get(observer.PREFIX+'role')=='agenthome', 'home layout volume identity changed')
    source=Path(__file__).with_name('fenced_home_layout_helper.py')
    from fenced_environment import trusted_plugin
    trusted_plugin(source,env.roots)
    sid=str(uuid.uuid4());name=m.resource_name(env.name,'session',sid)
    args=['container','create','--name',name,*env.labels('session',session=sid),
          '--network','none','--read-only','--cap-drop','ALL','--security-opt','no-new-privileges',
          '--user','0:0' if repair else f'{value["owner"]["uid"]}:{value["owner"]["gid"]}',
          '--mount',f'type=volume,src={home["name"]},dst={HOME},volume-nocopy']
    if repair: args+=['--cap-add','CHOWN']
    if search: args+=['--cap-add','DAC_READ_SEARCH']
    return args+['--entrypoint','python3',env.images['agent'],'-c',source.read_text(),json.dumps({'layout':value,'repair':repair})]


def invoke(env,value,repair=False,search=False):
    from fenced_environment import require
    cid=env.docker.call(*helper_args(env,value,repair,search))
    try:
        output=env.docker.call('container','start','--attach',cid)
        require(env.docker.inspect('container',[cid])[0]['State']['ExitCode']==0,'home layout helper failed')
        require(len(output)<=65536,'home layout helper output exceeds bound')
        result=json.loads(output)
        require(type(result) is dict and set(result)=={'created','repaired','root_owned','errors','repair_search'}, 'invalid home layout helper result')
        return result
    finally: env.docker.call('container','rm','--force',cid)


def active_sessions(env):
    return [r['name'] for r in env.docker.scan() if r['kind']=='container' and
            r['labels'].get(observer.PREFIX+'environment-id')==env.record['environment_id'] and
            r['labels'].get(observer.PREFIX+'role')=='session' and r['status'] in ('running','paused','restarting')]


def refuse(env,value,result):
    from fenced_environment import Conflict
    if not result['errors']:return
    messages=[]
    for error in result['errors']:
        path=error['path'];message=path+': '+error['reason']
        if error['reason'].startswith('foreign owner'):
            # Exact directory only, no following links, no recursive ownership change.
            code='import os,stat; fd=os.open("/home/agent",os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW); '+\
                 '\nfor part in '+repr(path.split('/'))+':\n n=os.open(part,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=fd); os.close(fd); fd=n\n'+\
                 f'os.fchown(fd,{value["owner"]["uid"]},{value["owner"]["gid"]}); os.close(fd)'
            command=['docker','--context',env.docker.context,'run','--rm','--pull=never','--network','none','--read-only','--cap-drop','ALL','--cap-add','CHOWN','--cap-add','DAC_READ_SEARCH','--security-opt','no-new-privileges','--user','0:0',
                     '--mount',f'type=volume,src={env.resource("agenthome")["name"]},dst={HOME},volume-nocopy','--entrypoint','python3',env.images['agent'],'-c',code]
            message+='; after exiting environment sessions, review and run on the host: '+shlex.join(command)
        messages.append(message)
    raise Conflict('home layout refused: '+'; '.join(messages))


def prepare(env,value):
    from fenced_environment import require
    result=invoke(env,value);refuse(env,value,result)
    created=result['created'];repaired=[]
    if result['root_owned']:
        active=active_sessions(env)
        require(not active,'home layout root-owned paths '+', '.join(result['root_owned'])+'; exit environment sessions '+', '.join(active)+' and rerun fenced shell --env '+env.name+' with the original options; no sessions were stopped')
        fixed=invoke(env,value,repair=True,search=result['repair_search'])
        if not result['repair_search'] and fixed['errors'] and all(e['reason']=='directory traversal denied' for e in fixed['errors']):
            require(not active_sessions(env), 'home layout repair requires environment sessions to exit; retry shell')
            fixed=invoke(env,value,repair=True,search=True)
        refuse(env,value,fixed)
        repaired=fixed['repaired']
        result=invoke(env,value);refuse(env,value,result)
        require(not result['root_owned'],'home layout root-owned entries remain: '+', '.join(result['root_owned']))
        created+=result['created']
    if created or repaired:
        print('Home layout: created '+str(len(created))+'; repaired '+str(len(repaired))+' directories.',file=sys.stderr)
