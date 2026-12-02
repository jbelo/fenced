#!/usr/bin/env python3
"""Explicitly install a reviewed source revision outside agent workspaces."""
import argparse
import fcntl
import io
import json
import os
import re
import stat
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parent / 'lib'))
import fenced_model as model
import fenced_state as state

MARKER = '.fenced-install.json'


def git(source, *args):
    result = subprocess.run(['git', '-C', str(source), *args], capture_output=True)
    model.require(result.returncode == 0, 'use a clean, committed Fenced checkout; Git inspection failed')
    return result.stdout


def boundaries(source, extra):
    roots = model.workspace_boundaries(writable=[str(source), *extra])
    home = Path.home()
    # Known legacy/default profiles and historical applied manifests are also mounts.
    paths = [home / '.config/fenced/development.json', home / '.local/state/fenced/development-profile.json']
    paths += sorted((home / '.local/state/fenced/environments').glob('*/record.json'))
    for path in paths:
        if not path.exists() and not path.is_symlink(): continue
        model.protected(path)
        value = model.read_data(path)
        value = value.get('manifest', value)
        root = path.parent / model.string(value['workspace']['root'])
        roots.extend((root.absolute(), root.resolve()))
    settings = home / '.config/fenced/settings.json'
    if settings.exists() or settings.is_symlink():
        model.protected(settings)
        root = settings.parent / model.string(model.read_data(settings)['workspace'])
        roots.extend((root.absolute(), root.resolve()))
    return roots


def prune_previous(destination, keep, roots):
    """Prune only identifiable managed snapshots, after publishing the new install."""
    candidates, skipped, removed = [], [], []
    prefix = '.' + destination.name + '-previous-'
    for path in destination.parent.glob(prefix + '*'):
        if not re.fullmatch(re.escape(prefix) + r'[0-9a-f]{32}', path.name): continue
        try:
            state.check_path(path, roots, directory=True)
            model.require(not any(model.within(Path(root).resolve(), path.resolve()) for root in roots),
                          'previous installation contains a workspace')
            receipt = state.read_json(path / MARKER, roots)
            model.require(receipt and receipt.get('version') == 1 and receipt.get('destination') == str(destination) and
                          re.fullmatch(r'[0-9a-f]{40,64}', receipt.get('revision', '')), 'unmanaged previous installation')
            # Never recursively remove a substituted link, mount or untrusted subtree.
            device = path.stat().st_dev
            for child in path.rglob('*'):
                info = child.lstat()
                model.require(info.st_uid == os.getuid() and info.st_dev == device and not info.st_mode & 0o022 and
                              (stat.S_ISDIR(info.st_mode) or (stat.S_ISREG(info.st_mode) and info.st_nlink == 1)),
                              'unsafe previous installation content')
            candidates.append(path)
        except (model.Error, OSError, TypeError):
            skipped.append(str(path))
    if keep is None and candidates:
        keep = max(candidates, key=lambda p: p.stat().st_mtime_ns)
    for path in candidates:
        if path == keep: continue
        try: shutil.rmtree(path); removed.append(str(path))
        except OSError: skipped.append(str(path))
    return keep, removed, skipped


def install(source, destination, writable=()):
    source = Path(source).resolve(strict=True)
    model.require(not (source / MARKER).exists(),
                  "install must run from a Fenced Git checkout, not the installed copy; run ./fenced install from the reviewed checkout")
    destination = Path(os.path.abspath(Path(destination).expanduser()))
    model.require(git(source, 'rev-parse', '--show-toplevel').decode().strip() == str(source),
                  'install source must be the Fenced Git checkout root')
    revision = git(source, 'rev-parse', 'HEAD').decode().strip()
    git(source, 'diff', '--quiet', 'HEAD', '--')
    roots = boundaries(source, [str(Path(p).absolute()) for p in writable])
    state.check_path(destination, roots, directory=True)
    model.require(not model.within(source, destination), 'installation must not contain its source checkout')
    archive = git(source, 'archive', '--format=tar', revision)
    with tarfile.open(fileobj=io.BytesIO(archive)) as bundle:
        members = bundle.getmembers()
        names = {m.name for m in members}
        model.require({'fenced', 'flake.nix', 'flake.lock', 'host/lib/fenced_state.py', 'host/lib/fenced_model.py'} <= names,
                      'source revision is not a complete Fenced installation')
        for member in members:
            path = Path(member.name)
            model.require(not path.is_absolute() and '..' not in path.parts and member.name != MARKER and
                          (member.isdir() or member.isfile()), 'archive contains unsafe paths or non-regular source entries')
        destination.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        state.check_path(destination, roots, directory=True)
        lock = destination.parent / ('.' + destination.name + '-install.lock')
        state.check_path(lock, roots)
        fd = os.open(lock, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        staging = None
        try:
            state.check_path(lock, roots)
            model.require(os.fstat(fd).st_ino == lock.stat().st_ino, 'install lock changed')
            try: fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc: raise state.Busy('another install is active; retry') from exc
            state.check_path(destination, roots, directory=True)
            if destination.exists():
                receipt = state.read_json(destination / MARKER, roots)
                model.require(receipt is not None and type(receipt.get('version')) is int and receipt['version'] == 1 and
                              receipt.get('destination') == str(destination), 'refusing to replace an unmanaged destination')
            staging = Path(tempfile.mkdtemp(prefix='.fenced-install-', dir=destination.parent))
            for member in members:
                output = staging / member.name
                if member.isdir(): output.mkdir(parents=True, exist_ok=True, mode=0o755)
                else:
                    output.parent.mkdir(parents=True, exist_ok=True, mode=0o755)
                    with bundle.extractfile(member) as incoming, output.open('xb') as outgoing:
                        shutil.copyfileobj(incoming, outgoing)
                    output.chmod(0o755 if member.mode & 0o111 else 0o644)
            receipt = {'version': 1, 'revision': revision, 'destination': str(destination)}
            marker = staging / MARKER
            marker.write_text(json.dumps(receipt, indent=2) + '\n'); marker.chmod(0o600)
            backup = None
            if destination.exists():
                backup = destination.parent / ('.' + destination.name + '-previous-' + uuid.uuid4().hex)
                destination.rename(backup)
            try: staging.rename(destination)
            except OSError:
                if backup is not None: backup.rename(destination)
                raise
            staging = None
            backup, removed, skipped = prune_previous(destination, backup, roots)
            return {**receipt, 'removed_previous_installs': removed, 'preserved_unverified_paths': skipped, 'command': str(destination / 'fenced'),
                    'fenced_lib': str(destination / 'host/lib'), 'previous_install': str(backup) if backup else None}
        finally:
            os.close(fd)
            if staging is not None: shutil.rmtree(staging)  # Only this invocation's unpublished files.


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, default=Path(__file__).resolve().parent.parent)
    parser.add_argument('--destination', type=Path, default=Path.home() / '.local/share/fenced')
    parser.add_argument('--workspace', action='append', default=[], help='additional unregistered/legacy agent mount (repeatable)')
    args = parser.parse_args(argv)
    try:
        print(json.dumps(install(args.source, args.destination, args.workspace), indent=2))
        return 0
    except state.Busy as exc:
        print(str(exc), file=sys.stderr); return 4
    except (model.Error, OSError, ValueError, KeyError, TypeError, tarfile.TarError) as exc:
        print(str(exc) if isinstance(exc, model.Error) else 'invalid/inaccessible installation input', file=sys.stderr)
        return 2


if __name__ == '__main__': sys.exit(main())
