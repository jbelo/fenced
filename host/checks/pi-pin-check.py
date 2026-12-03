#!/usr/bin/env python3
"""Verify the shared Pi pin in a disposable Colima manifest home (requires PyYAML)."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import uuid

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / 'host/lib'))
import fenced_environment as environment
import fenced_home_setup as setup
import fenced_observe as observe


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--context', default='colima', help='scratch Docker context (default: colima)')
    parser.add_argument('--image', default='go-agent-all:latest', help='existing agent image; never builds or pulls')
    args = parser.parse_args()
    pin = setup.version()
    # Home paths are shared with Colima; /tmp and the host Nix store may not be.
    original_home = Path.home()
    fixture = Path(tempfile.mkdtemp(prefix='smoketest-pi-pin-', dir=original_home))
    name = 'smoketest-pi-pin-' + uuid.uuid4().hex[:12]
    os.environ.setdefault('DOCKER_CONFIG', str(original_home / '.docker'))
    os.environ['HOME'] = str(fixture / 'home')
    Path.home().mkdir()
    workspace = fixture / 'workspace'; workspace.mkdir()
    manifest = fixture / (name + '.yaml')
    manifest.write_text(json.dumps({
        'version': 1, 'runtime': {'context': args.context},
        'workspace': {'root': str(workspace), 'writable': []},
        'image': {'reference': args.image, 'tools': []},
        'storage': {'agenthome': 'private', 'gomodcache': 'private'},
        'egress': {'mode': 'none'}, 'capabilities': {},
        'guidance': {'extras': ['kms']},
    }))
    identity = None
    try:
        env = environment.Environment(manifest)
        with env.locked(creating=True):
            env.create()
            identity = env.record['environment_id']
            session = env.session(command='exec sleep 1800')
        docker = ['docker', '--context', args.context, 'exec', '-i', session['id']]
        actual = subprocess.check_output(docker + ['/home/agent/.local/bin/pi', '--version'], text=True).strip()
        if actual != pin: raise RuntimeError(f'Pi version {actual!r} differs from pin {pin!r}')
        subprocess.run(docker + ['test', '-s', '/home/agent/.tmux.conf'], check=True)
        probe = (REPO / 'host/checks/pi-discovery.mjs').read_text()
        subprocess.run(docker + ['node', '--input-type=module', '-', pin], input=probe, text=True, check=True, timeout=60)
        subprocess.run([sys.executable, str(REPO / 'host/checks/pi-rpc-probe.py'), *docker], check=True, timeout=45)
        print(f'PASS: Pi {pin} loads generated instructions and selected skills.', flush=True)
    finally:
        # Never delete by a broad name prefix. The private state record authorizes
        # only this invocation's resources, including a partially completed create.
        try:
            env = environment.Environment(manifest)
            with env.locked(teardown=True):
                if env.record:
                    identity = env.record['environment_id']
                    env.delete(sessions=True, purge=True)
            if identity:
                remaining = [r for r in observe.Docker(args.context).scan()
                             if r['labels'].get(observe.PREFIX + 'environment-id') == identity]
                if remaining: raise RuntimeError('Owned scratch resources remain after purge')
        except BaseException:
            print(f'CLEANUP REQUIRED: preserved scratch state at {fixture}', file=sys.stderr)
            raise
        else:
            shutil.rmtree(fixture)
            print('Scratch resources and fixture removed.', flush=True)


if __name__ == '__main__':
    main()
