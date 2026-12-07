"""Non-secret Squid projection; never relax the protected state-file contract."""
import os
from pathlib import Path
import re
import stat
import tempfile

import fenced_model as m
import fenced_state as state

LIMIT = 1024 * 1024


def directory(path, roots=(), create=False):
    path = Path(path)
    state.check_path(path.parent, roots, directory=True)
    if create and not path.exists():
        path.mkdir(mode=0o700)
    try: info = path.lstat()
    except FileNotFoundError: return None
    m.require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid() and
              stat.S_IMODE(info.st_mode) in (0o700, 0o755), 'unsafe proxy policy directory')
    return info


def checked(path):
    try: info = path.lstat()
    except FileNotFoundError: return None
    m.require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and info.st_nlink == 1 and
              stat.S_IMODE(info.st_mode) in (0o600, 0o444) and info.st_size <= LIMIT,
              'unsafe proxy policy file')
    return info


def read(path, roots=()):
    path = Path(path)
    directory(path.parent, roots)
    before = checked(path)
    if before is None: return None
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        opened = os.fstat(fd)
        m.require(state._stamp(before) == state._stamp(opened), 'proxy policy changed while opening')
        with os.fdopen(fd, 'rb', closefd=False) as stream: data = stream.read(LIMIT + 1)
        after = checked(path)
        m.require(after and state._stamp(opened) == state._stamp(after) == state._stamp(os.fstat(fd)) and
                  len(data) <= LIMIT, 'proxy policy changed while reading')
        return data.decode('utf-8')
    finally: os.close(fd)


def inventory(path, roots=()):
    if directory(path, roots) is None: return
    for child in path.iterdir():
        info = checked(child)
        m.require(info is not None, 'proxy policy entry disappeared')
        temporary = child.name.startswith('.fenced-')
        m.require(child.name == 'squid.conf' or re.fullmatch('[0-9a-f]{64}\\.conf', child.name) or
                  (temporary and stat.S_IMODE(info.st_mode) == 0o600), 'unexpected proxy policy entry')
        # Interrupted private temporary files are never consumed or made readable.


def sync(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try: os.fsync(fd)
    finally: os.close(fd)


def make_readable(path, roots=()):
    directory(path, roots)
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        m.require(state._stamp(path.lstat()) == state._stamp(os.fstat(fd)), 'proxy policy directory changed')
        os.fchmod(fd, 0o755); os.fsync(fd)
    finally: os.close(fd)


def publish(path, text, roots=()):
    path = Path(path)
    m.require(path.name == 'squid.conf' or re.fullmatch('[0-9a-f]{64}\\.conf', path.name), 'invalid policy filename')
    m.require(isinstance(text, str) and len(text.encode()) <= LIMIT, 'proxy policy too large')
    directory(path.parent, roots, create=True); inventory(path.parent, roots)
    checked(path)
    fd, temporary = tempfile.mkstemp(prefix='.fenced-policy-', dir=path.parent.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(text.encode()); stream.flush()
            os.fchmod(stream.fileno(), 0o444); os.fsync(stream.fileno())
        # Stage outside the mount, behind the 0700 environment parent. Even a
        # crash after fchmod leaves temporary bytes invisible to the consumer.
        checked(path); os.replace(temporary, path); sync(path.parent)
        make_readable(path.parent, roots)
    finally:
        if os.path.exists(temporary): os.unlink(temporary)


def needs_upgrade(path, text, roots=()):
    info = directory(path, roots)
    if info is None: return False
    inventory(path, roots)
    m.require(read(path/'squid.conf', roots) == text, 'generated proxy policy changed; refusing preparation')
    return stat.S_IMODE(info.st_mode) != 0o755 or stat.S_IMODE(checked(path/'squid.conf').st_mode) != 0o444


def upgrade(path, text, roots=()):
    if not needs_upgrade(path, text, roots): return
    # Replace only verified active bytes. Keep the mounted directory inode and
    # unused generations unchanged; a crash is retryable without a policy change.
    publish(path/'squid.conf', text, roots)
