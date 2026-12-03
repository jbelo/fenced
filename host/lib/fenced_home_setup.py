"""Identity-bound fresh-home preparation and explicit operator Pi upgrades."""
import os
from pathlib import Path
import re
import shlex
import shutil
import uuid

import fenced_model as m
import fenced_state as state
import fenced_observe as observer

FILE = 'home-setup.json'


def files():
    base = Path(__file__).resolve().parent
    installed = base/'home-setup'
    if installed.is_dir(): return installed, installed/'tmux.conf'
    return base.parent.parent/'scripts', base.parent.parent/'config/tmux.conf'


def version(value=None):
    value = (files()[0]/'pi-version').read_text().strip() if value is None else value
    m.require(type(value) is str and re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+',value), 'Pi version must be numeric MAJOR.MINOR.PATCH')
    return value


def load(directory, roots, record):
    value = state.read_json(directory/FILE,roots)
    if value is None:return None
    m.fields(value,('version','environment_id','target_id','mode','phase','pi_version'))
    m.require(value['version']==1 and record and value['environment_id']==record['environment_id'], 'home setup identity mismatch')
    target=next((r for r in record['resources'] if r['role']=='agenthome'),None)
    m.require(target and value['target_id']==target['id'], 'home setup volume identity changed')
    m.require(value['mode'] in ('fresh','import') and value['phase'] in ('pending','complete','awaiting-import'), 'invalid home setup state')
    version(value['pi_version'])
    return value


def receipt(env):
    return load(env.directory,env.roots,env.record)


def consumers_stopped(env):
    from fenced_environment import require
    home=env.resource('agenthome')['name']
    ids=[r['docker_id'] for r in env.docker.scan() if r['kind']=='container']
    raw=env.docker.inspect('container',ids) if ids else []
    require(not any(c['State']['Running'] and any(x.get('Name')==home for x in c['Mounts']) for c in raw),
            'home has active consumers; stop all containers using it before preparation/upgrade-pi')


def helper(env, script, *, root=False, network=False):
    from fenced_environment import require, trusted_plugin, private_directory, atomic
    home=env.resource('agenthome')
    raw=env.docker.inspect('volume',[home['name']])[0]
    labels=raw.get('Labels') or {}
    require(raw['Name']==home['name'] and labels.get(observer.PREFIX+'volume-id')==home['id'] and
            labels.get(observer.PREFIX+'environment-id')==env.record['environment_id'] and labels.get(observer.PREFIX+'role')=='agenthome',
            'private home identity changed; refusing preparation')
    scripts,tmux=files()
    for path in [scripts/name for name in ('install-agent-pi.sh','pi-managed-layout.sh','install-agent-tmux.sh','pi-version')]+[tmux]:
        require(',' not in str(path),'setup source path contains a Docker mount separator')
        trusted_plugin(path,env.roots)
    # Colima shares home paths, not the host Nix store. Stage trusted bytes in
    # protected environment state before giving Docker any bind source.
    staging=env.directory/'home-tools';private_directory(staging,env.roots)
    staged=[]
    for path in [scripts/n for n in ('install-agent-pi.sh','pi-managed-layout.sh','install-agent-tmux.sh')]+[tmux]:
        destination=staging/path.name;atomic(destination,path.read_text());staged.append(destination)
    sid=str(uuid.uuid4());name=m.resource_name(env.name,'session',sid)
    args=['container','create','--name',name,*env.labels('session',session=sid),
          '--network','bridge' if network else 'none','--read-only','--cap-drop','ALL','--security-opt','no-new-privileges',
          '--tmpfs','/tmp:rw,mode=1777','--user','0:0' if root else f'{os.getuid()}:{os.getgid()}',
          '--env','HOME=/home/agent','--mount',f'type=volume,src={env.resource("agenthome")["name"]},dst=/home/agent,volume-nocopy']
    if root:args+=['--cap-add','CHOWN','--cap-add','FOWNER','--cap-add','DAC_OVERRIDE']
    for path in staged:
        args+=['--mount',f'type=bind,src={path},dst=/opt/fenced-setup/{path.name},readonly']
    cid=env.docker.call(*args,'--entrypoint','/bin/sh',env.images['agent'],'-ec',script)
    try:
        env.docker.call('container','start','--attach',cid,capture=False,output_to_stderr=True)
        require(env.docker.inspect('container',[cid])[0]['State']['ExitCode']==0,'home preparation failed; retry the explicit command')
    finally:env.remove_session(cid)


def prepare(env, mode):
    from fenced_environment import require, atomic
    value=receipt(env)
    if value is None:
        value=dict(version=1,environment_id=env.record['environment_id'],target_id=env.resource('agenthome')['id'],
                   mode=mode,phase='awaiting-import' if mode=='import' else 'pending',pi_version=version())
        atomic(env.directory/FILE,value)
    require(value['mode']==mode,'home setup intent changed; resume the original create command')
    if mode=='import' or value['phase']=='complete':return
    consumers_stopped(env)
    token=shlex.quote(env.record['environment_id'])
    helper(env,f'''if [ -e "$HOME/.fenced-owner" ]; then test ! -L "$HOME/.fenced-owner"; test "$(cat "$HOME/.fenced-owner")" = {token};
else test -z "$(ls -A "$HOME")"; printf %s {token} > "$HOME/.fenced-owner"; fi
chown {os.getuid()}:{os.getgid()} "$HOME" "$HOME/.fenced-owner"
sh /opt/fenced-setup/install-agent-tmux.sh /opt/fenced-setup/tmux.conf "$HOME/.tmux.conf" {os.getuid()} {os.getgid()}
''',root=True)
    helper(env,'sh /opt/fenced-setup/install-agent-pi.sh '+shlex.quote(value['pi_version'])+' install',network=True)
    value['phase']='complete';atomic(env.directory/FILE,value)


def admit(env):
    from fenced_environment import require
    import fenced_home_import
    value=receipt(env)
    if not value:return  # Existing/retained homes have no automatic setup authority.
    if value['mode']=='import':
        imported=fenced_home_import.journal(env.directory,env.roots,env.record)
        require(imported and imported['phase']=='complete','home reserved for import; run import-home before start/shell')
    else:require(value['phase']=='complete','home preparation incomplete; retry create before start/shell')


def upgrade(env, requested=None):
    from fenced_environment import require
    selected=version(requested)
    require(env.record is not None,'environment absent; run create first')
    require(not env.snapshot['operation'],'pending lifecycle operation; resume it before upgrade-pi')
    import fenced_home_import
    imported=fenced_home_import.journal(env.directory,env.roots,env.record)
    require(not imported or imported['phase']=='complete','home import pending; resume import-home first')
    admit(env)
    env.preflight();observed,sessions,plan=env.observation()
    require(any(r['kind']=='volume' and r['role']=='agenthome' and r['id']==env.resource('agenthome')['id'] for r in observed['resources']),
            'private home missing; explicit recovery required')
    require(not (env.snapshot['runtime'] or {}).get('started') and not any(r['kind']=='container' and r['status']=='running' for r in observed['resources']),
            'upgrade-pi requires a stopped environment; run stop first')
    require(not any(r['active'] for r in sessions),'exit active sessions before upgrade-pi')
    consumers_stopped(env)
    helper(env,'sh /opt/fenced-setup/install-agent-pi.sh '+shlex.quote(selected)+' upgrade',network=True)
    return {'name':env.name,'pi_version':selected,'upgraded':True}


def purge(env):
    path=env.directory/'home-tools'
    state.check_path(path,env.roots,directory=True)
    if path.exists():shutil.rmtree(path)
