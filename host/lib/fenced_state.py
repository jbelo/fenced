"""Protected executor state readers and a non-creating host-local environment lock."""
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat

import fenced_model as model


class Busy(Exception):
    """Another process holds the environment operation lock."""


class Changed(Exception):
    """Inputs changed during read-only observation; no snapshot is authoritative."""


def _pairs(items):
    result = {}
    for key, value in items:
        model.require(key not in result, 'duplicate JSON key')
        result[key] = value
    return result


def check_path(path, writable=(), directory=False):
    """Validate existing ancestry even when the final path does not exist."""
    path = Path(os.path.abspath(path))
    for root in writable:
        root = Path(root)
        model.require(root.is_absolute(), 'workspace boundary must be absolute')
        model.require(not model.within(path, root) and not model.within(path.resolve(), root.resolve()),
                      'state is inside an agent-writable mount')
    missing = False
    for part in [*reversed(path.parents), path]:
        try:
            info = part.lstat()
        except FileNotFoundError:
            missing = True
            continue
        model.require(not missing and not stat.S_ISLNK(info.st_mode), 'state paths must not use symlinks')
        if part != path:
            sticky = info.st_uid == 0 and bool(info.st_mode & stat.S_ISVTX)
            model.require(stat.S_ISDIR(info.st_mode) and info.st_uid in (0, os.getuid()) and
                          (not info.st_mode & 0o022 or sticky), 'untrusted state ancestor')
        else:
            model.require(info.st_uid == os.getuid(), 'state must be operator-owned')
            if directory:
                model.require(stat.S_ISDIR(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o700,
                              'environment state directory must have mode 0700')
            else:
                model.require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and
                              stat.S_IMODE(info.st_mode) == 0o600, 'state file must have mode 0600 and one link')
    return None if missing else info


def read_json(path, writable=(), pool=False):
    def checked():
        if not pool:
            return check_path(path, writable)
        try:
            Path(path).lstat()
        except FileNotFoundError:
            return None
        model.protected(path, writable)
        return Path(path).stat()
    before = checked()
    if before is None:
        return None
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        opened = os.fstat(fd)
        if (opened.st_dev, opened.st_ino) != (before.st_dev, before.st_ino):
            raise Changed('state file changed while opening')
        with os.fdopen(fd, 'rb', closefd=False) as stream:
            data = stream.read(1024 * 1024 + 1)
        model.require(len(data) <= 1024 * 1024, 'state input exceeds 1 MiB')
        after = checked()
        if after is None or _stamp(opened) != _stamp(after) or _stamp(opened) != _stamp(os.fstat(fd)):
            raise Changed('state file changed while reading')
        try:
            value = json.loads(data, object_pairs_hook=_pairs,
                               parse_constant=lambda _: model.require(False, 'invalid JSON constant'))
            model.require(type(value) is dict, 'executor JSON must be an object')
            return value
        except (ValueError, UnicodeError, RecursionError) as exc:
            raise model.Error('invalid executor JSON') from exc
    finally:
        os.close(fd)


def _stamp(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


@contextmanager
def environment_lock(directory, writable=()):
    """flock the stable environment directory inode (macOS/Linux), never create it.

    Future writers must use this same lock and must not replace the directory.
    Absent directories use optimistic validation by the live-plan caller.
    """
    before = check_path(directory, writable, directory=True)
    if before is None:
        yield
        if check_path(directory, writable, directory=True) is not None:
            raise Changed('environment state appeared during observation; retry')
        return
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise Busy('environment is busy; retry later') from exc
        current = check_path(directory, writable, directory=True)
        if current is None or (current.st_dev, current.st_ino) != (before.st_dev, before.st_ino) or \
                (os.fstat(fd).st_dev, os.fstat(fd).st_ino) != (before.st_dev, before.st_ino):
            raise Changed('environment directory changed during lock acquisition')
        yield
        current = check_path(directory, writable, directory=True)
        if current is None or (current.st_dev, current.st_ino) != (before.st_dev, before.st_ino):
            raise Changed('environment directory changed during observation')
    finally:
        os.close(fd)


def _version(value, required, optional=()):
    model.fields(value, ('version', *required), optional)
    model.require(type(value['version']) is int and value['version'] == 1, 'unsupported executor metadata version')


def _digest(value):
    model.require(type(value) is str and re.fullmatch('[0-9a-f]{64}', value), 'expected SHA-256 digest')


def manifest_digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def load(directory, filename, manifest, writable, *, allow_missing_manifest=False):
    """Return validated model record, runtime marker and create/delete/purge journal."""
    directory = Path(directory)
    check_path(directory, writable, directory=True)
    paths = [directory / name for name in ('record.json', 'runtime.json', 'operation.json')]
    record, runtime, operation = [read_json(path, writable) for path in paths]
    roots = list(writable)
    retirement = operation.get('retirement_record') if type(operation) is dict else None
    if retirement is not None:
        model.require(operation.get('verb') == 'purge' and type(retirement) is dict and
                      (record is None or record == retirement), 'invalid purge retirement evidence')
        # Durable completed intent bridges unlink(record) -> unlink(operation).
        record = retirement
    if record is not None:
        model.fields(record, ('version', 'name', 'environment_id', 'manifest', 'resources'), ('pools', 'retained_capabilities'))
        record['manifest'] = model.normalize(record['manifest'], filename, snapshot=True)
        retained = record.get('retained_capabilities', {})
        model.require(type(retained) is dict and not set(retained) & set(record['manifest']['capabilities']), 'invalid retained capability metadata')
        model.normalize({**record['manifest'], 'capabilities': retained}, filename, snapshot=True, inactive_capabilities=True)
        roots.append(record['manifest']['workspace']['root'])
        # Reuse model validation, including roles, physical IDs, pool references and UUID.
        model.plan(filename.stem, manifest, record)
    for value in (runtime, operation):
        if value is not None:
            model.require(record is not None, 'executor metadata without an environment record requires recovery')
            model.require(type(value) is dict and value.get('environment_id') == record['environment_id'],
                          'executor environment identity mismatch')
    if runtime is not None:
        _version(runtime, ('environment_id', 'daemon_id', 'started'))
        model.identifier(runtime['environment_id'])
        model.string(runtime['daemon_id'])
        model.require(type(runtime['started']) is bool, 'started must be boolean')
    if operation is not None:
        _version(operation, ('environment_id', 'operation_id', 'verb', 'target_digest', 'target_manifest', 'phase', 'steps'), ('source_manifest', 'retirement_record', 'home_setup', 'online', 'proxy_policy_migration', 'services'))
        if 'home_setup' in operation:
            model.require(operation['verb']=='create' and operation['home_setup'] in ('fresh','import'), 'invalid home setup intent')
        model.identifier(operation['environment_id'])
        model.identifier(operation['operation_id'])
        model.require(operation['verb'] in ('create', 'delete', 'purge') and
                      operation['phase'] in ('pending', 'failed'), 'invalid pending operation')
        _digest(operation['target_digest'])
        operation['target_manifest'] = model.normalize(operation['target_manifest'], filename, snapshot=True)
        model.require(manifest_digest(operation['target_manifest']) == operation['target_digest'],
                      'operation target manifest digest mismatch')
        roots.append(operation['target_manifest']['workspace']['root'])
        model.require(type(operation['steps']) is list, 'operation steps must be a list')
        candidates = {(r['kind'], r['name'], r['role']) for r in
                      [*model.desired(filename.stem, operation['target_manifest']), *record['resources']]
                      if r['owner'] == 'environment'}
        if 'source_manifest' in operation:
            source = model.normalize(operation['source_manifest'], filename, snapshot=True)
            roots.append(source['workspace']['root'])
            model.require(operation['verb'] == 'create' and not any(
                c['class'] == 'new-environment-required' for c in model.changes(source, operation['target_manifest'])),
                'reconciliation journal cannot change environment identity')
            candidates.update((r['kind'], r['name'], r['role']) for r in model.desired(filename.stem, source)
                              if r['owner'] == 'environment')
        if 'services' in operation:
            from fenced_service_reconcile import validate
            validate(operation)
        if 'online' in operation:
            from fenced_reconcile import validate
            validate(operation)
        seen = set()
        for step in operation['steps']:
            model.fields(step, ('action', 'role', 'kind', 'name', 'creation_id', 'prior_id', 'result_id', 'status'))
            model.require(step['action'] in ('create', 'remove', 'retain') and
                          step['kind'] in ('container', 'network', 'volume') and
                          step['status'] in ('pending', 'complete'), 'invalid journal step')
            model.require(step['name'] == model.resource_name(filename.stem, step['role']) and
                          step['role'] != 'session', 'journal step must name a private infrastructure resource')
            model.require((step['kind'], step['name'], step['role']) in candidates,
                          'journal resource is outside the private resource plan/record')
            model.require(operation['verb'] == 'create' or step['action'] in
                          (('remove', 'retain') if operation['verb'] == 'delete' else ('remove',)),
                          'journal action does not match operation')
            key = (step['action'], step['kind'], step['name'])
            model.require(key not in seen, 'duplicate journal step')
            seen.add(key)
            for key in ('prior_id', 'result_id'):
                if step[key] is not None:
                    model.string(step[key])
            if step['creation_id'] is not None:
                model.identifier(step['creation_id'])
        if 'proxy_policy_migration' in operation:
            model.require(operation['proxy_policy_migration'] is True and operation['verb']=='create' and
                          operation['target_manifest']['egress']['mode']=='proxy' and 'online' not in operation and
                          {s['action'] for s in operation['steps'] if s['role']=='egress'}=={'remove','create'},
                          'invalid proxy policy migration intent')
        if retirement is not None:
            model.require(operation['target_manifest'] == record['manifest'] and
                          all(s['action'] == 'remove' and s['status'] == 'complete' for s in operation['steps']) and
                          {(s['kind'], s['name'], s['prior_id']) for s in operation['steps']} ==
                          {(r['kind'], r['name'], r['id']) for r in record['resources']},
                          'purge retirement requires completed removal intent for every private resource')
    # Historical/target workspace roots can make a previously safe state location unsafe.
    check_path(directory, roots, directory=True)
    for path in paths:
        check_path(path, roots)
    if not allow_missing_manifest or filename.exists():
        model.protected(filename, roots)
    return {'record': record, 'runtime': runtime, 'operation': operation}, roots
