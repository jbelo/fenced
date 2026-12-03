"""Explicit launchd wrapper; setup changes require an operator command."""
import hashlib
import os
from pathlib import Path
import platform
import plistlib
import subprocess

import fenced_feedback as f
import fenced_model as m
import fenced_state as state

LABEL = 'dev.fenced.feedback.collect'


def paths():
    return (Path.home() / 'Library/LaunchAgents' / (LABEL+'.plist'), f.root() / 'feedback/timer.json')


def directory(path):
    state.check_path(path / '.feedback-path-check')
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    state.check_path(path / '.feedback-path-check')


def command(*args):
    return subprocess.run(['launchctl', *args], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode


def change(action, config_path=None, launcher=None, interval=300):
    f.require(platform.system()=='Darwin', 'feedback timer requires macOS launchd')
    f.require(type(interval) is int and 60<=interval<=86400, 'timer interval must be 60..86400 seconds')
    plist, record = paths()
    target = f'gui/{os.getuid()}/{LABEL}'
    with f.lock('hub'):
        previous=f.read(record)
        state.check_path(plist)
        if previous:
            f.require(previous.get('label')==LABEL and previous.get('path')==str(plist), 'invalid timer receipt')
            if plist.exists(): f.require(f.digest(plist.read_bytes())==previous['sha256'], 'timer plist modified; refusing overwrite/removal')
        else:
            f.require(not plist.exists(), 'unmanaged timer plist; refusing overwrite')
        if action=='remove':
            if previous is None: return {'timer':'not-installed'}
            if command('print',target)==0:
                f.require(command('bootout',target)==0, 'timer bootout failed')
            if plist.exists(): plist.unlink(); f.sync(plist.parent)
            record.unlink(); f.sync(record.parent)
            return {'timer':'not-installed'}
        f.require(action=='install', 'unknown timer operation')
        config_path=(Path(config_path) if config_path else Path.home()/'.config/fenced/hub.yaml').absolute()
        f.config(config_path)
        f.require(launcher is not None, 'timer install requires --launcher /absolute/installed/fenced')
        launcher=Path(launcher)
        f.require(launcher.is_absolute() and launcher==launcher.resolve() and launcher.is_file(), 'launcher must be a canonical installed executable')
        m.protected(launcher, m.workspace_boundaries())
        f.require(os.access(launcher,os.X_OK) and (launcher.parent/'.fenced-install.json').is_file(), 'timer launcher must be installed outside workspaces')
        state.check_path(launcher.parent/'.fenced-install.json')
        logs=Path.home()/'Library/Logs/FencedFeedback'
        directory(logs); directory(plist.parent)
        for path in (logs/'stdout.log', logs/'stderr.log'):
            state.check_path(path)
            if not path.exists():
                fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600); os.close(fd)
        value={'Label':LABEL, 'ProgramArguments':[str(launcher),'collect','--hub-config',str(config_path)],
               'StartInterval':interval, 'RunAtLoad':False,
               'EnvironmentVariables':{'HOME':str(Path.home()),'PATH':'/usr/bin:/bin:/usr/sbin:/sbin'},
               'StandardOutPath':str(logs/'stdout.log'),'StandardErrorPath':str(logs/'stderr.log')}
        content=plistlib.dumps(value).decode()
        expected=f.digest(content.encode())
        if previous:
            f.require(previous['sha256']==expected, 'timer config changed; remove before installing replacement')
        elif command('print',target)==0:
            raise f.DiagnosticConflict('unmanaged loaded timer label; refusing replacement')
        # Intent precedes publication; retries own only this exact digest/path.
        f.atomic(record, {'version':1,'label':LABEL,'path':str(plist),'sha256':expected,'phase':'pending'})
        f.atomic(plist,content)
        if command('print',target)!=0:
            f.require(command('bootstrap',f'gui/{os.getuid()}',str(plist))==0, 'timer bootstrap failed; retry install')
        f.atomic(record, {'version':1,'label':LABEL,'path':str(plist),'sha256':expected,'phase':'installed'})
        return {'timer':'installed','interval':interval,'path':str(plist)}


def status():
    plist, record=paths()
    receipt=f.read(record)
    if receipt is None: return 'unknown' if plist.exists() else 'not-installed'
    state.check_path(plist)
    if not plist.exists() or receipt.get('phase')!='installed': return 'unknown'
    if f.digest(plist.read_bytes()) != receipt.get('sha256'): return 'unknown'
    # Recorded state only: never launch launchctl from --status.
    return 'installed'
