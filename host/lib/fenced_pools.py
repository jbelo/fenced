"""Explicit independent volume pools. Environment operations only reference them."""
from contextlib import contextmanager, ExitStack
import json
import os
from pathlib import Path
import tempfile
import uuid

import fenced_model as m
import fenced_state as s
import fenced_observe as o


def root(): return Path.home() / '.local/state/fenced/pools'
def references(manifest): return {v[7:] for v in manifest['storage'].values() if v.startswith('shared:')}


def validate(value, name):
    m.fields(value, ('version', 'name', 'pool_id', 'runtime', 'resources'))
    m.require(value['version'] == 1 and value['name'] == name, 'invalid pool registry')
    m.identifier(value['pool_id']); m.fields(value['runtime'], ('context',)); m.name(value['runtime']['context'])
    m.require(type(value['resources']) is list and len(value['resources']) == 2, 'pool requires both storage volumes')
    m.require({r.get('role') for r in value['resources']} == {'pool-agenthome', 'pool-gomodcache'}, 'invalid pool roles')
    for r in value['resources']:
        m.validate_resource(r)
        m.require(r['kind'] == 'volume' and r['owner'] == 'pool:' + name and r['name'] == m.resource_name(name, r['role']), 'invalid pool resource')
        m.identifier(r['id'])
    return value


def read(name, roots=()):
    value = s.read_json(root() / (m.name(name) + '.json'), roots, pool=True)
    return validate(value, name) if value else None


@contextmanager
def locks(names, roots=(), creating=False):
    if creating:
        s.check_path(root(), roots, directory=True); root().mkdir(parents=True, mode=0o700, exist_ok=True)
    with ExitStack() as stack:
        for name in sorted(set(names)):
            path = root() / '.locks' / m.name(name)
            if creating:
                s.check_path(path, roots, directory=True); path.mkdir(parents=True, mode=0o700, exist_ok=True)
            stack.enter_context(s.environment_lock(path, roots))
        yield


def load(names, roots=()):
    result = {}
    for name in sorted(names):
        m.require(s.read_json(root() / (name + '.operation.json'), roots) is None, 'pool operation pending: ' + name)
        value = read(name, roots)
        m.require(value is not None, 'pool is not provisioned: ' + name)
        result[name] = value
    return result


def write(path, value, roots=()):
    # Registry has the same protected, non-writable-by-others rule offline/live.
    if path.exists() or path.is_symlink(): m.protected(path, roots)
    else: s.check_path(path, roots)
    fd, temp = tempfile.mkstemp(prefix='.pool-', dir=path.parent)
    try:
        with os.fdopen(fd, 'w') as stream:
            json.dump(value, stream, indent=2); stream.write('\n'); stream.flush(); os.fsync(stream.fileno())
        os.replace(temp, path); sync(path.parent)
    finally:
        if os.path.exists(temp): os.unlink(temp)


def sync(path):
    fd = os.open(path, os.O_RDONLY)
    try: os.fsync(fd)
    finally: os.close(fd)


def inventory(record, docker, missing=False):
    targets = {r['name']: r for r in record['resources']}
    found = {}
    for raw in docker.scan():
        labels = raw['labels']
        if not (raw['kind'] == 'volume' and raw['name'] in targets) and labels.get(o.PREFIX + 'pool-id') != record['pool_id']: continue
        r = targets.get(raw['name'])
        m.require(r and raw['kind'] == 'volume' and labels.get(o.PREFIX + 'pool-id') == record['pool_id'] and
                  labels.get(o.PREFIX + 'role') == r['role'] and labels.get(o.PREFIX + 'volume-id') == r['id'] and
                  labels.get(o.PREFIX + 'creation-id') == r['id'] and not labels.get(o.PREFIX + 'environment-id') and
                  not labels.get(o.PREFIX + 'session-id'), 'pool ownership conflict; refusing adoption/removal')
        found[raw['name']] = raw
    m.require(missing or set(found) == set(targets), 'registered pool volume missing; recovery required')
    for raw in docker.inspect('volume', list(found)):
        m.require(raw['Driver'] == 'local' and not raw.get('Options'), 'pool volume driver/options changed')
    return found


def unreferenced(name, record, docker, roots):
    directory = root().parent / 'environments'
    s.check_path(directory / '.reference-check', roots)
    if directory.exists():
        for child in directory.iterdir():
            s.check_path(child, roots, directory=True)
            saved = s.read_json(child / 'record.json', roots)
            pending = s.read_json(child / 'operation.json', roots)
            for value in (saved, (pending or {}).get('retirement_record')):
                if value:
                    m.require(name not in value.get('pools', []) and name not in references(value['manifest']), 'pool referenced by environment: ' + child.name)
            if pending:
                m.require(name not in references(pending['target_manifest']), 'pool referenced by pending operation: ' + child.name)
    names = {r['name'] for r in record['resources']}
    ids = [r['docker_id'] for r in docker.scan() if r['kind'] == 'container']
    for raw in docker.inspect('container', ids):
        m.require(not any(v.get('Name') in names or v.get('Source') in names for v in raw['Mounts']), 'pool volume mounted by a container; remove its reference first')


def execute(action, name=None, context=None, docker=None):
    import fenced_environment as e
    roots = m.workspace_boundaries()
    if action == 'list':
        s.check_path(root(), roots, directory=True)
        if not root().exists(): return {'pools': []}
        names = sorted(p.stem for p in root().glob('*.json') if not p.name.endswith('.operation.json'))
        with locks(names, roots):
            return {'pools': [dict(read(n, roots), pending_operation=s.read_json(root() / (n + '.operation.json'), roots) is not None) for n in names]}
    m.name(name)
    with locks([name], roots, creating=True):
        path = root() / (name + '.json'); op = root() / (name + '.operation.json')
        record = read(name, roots); journal = s.read_json(op, roots)
        if journal:
            m.fields(journal, ('version', 'verb', 'record', 'completed'))
            m.require(journal['version'] == 1 and journal['verb'] == action, 'different pool operation pending')
            intended = validate(journal['record'], name)
            m.require(record is None or record == intended, 'pool journal identity mismatch')
            record = intended
            m.require(type(journal['completed']) is list and set(journal['completed']) <= {r['name'] for r in record['resources']}, 'invalid pool operation progress')
        if record:
            m.require(context is None or context == record['runtime']['context'], 'pool runtime mismatch')
            context = record['runtime']['context']
        elif action == 'remove': return {'name': name, 'state': 'absent'}
        else:
            m.require(context is not None, 'pool create requires --context'); m.name(context)
            record = {'version': 1, 'name': name, 'pool_id': str(uuid.uuid4()), 'runtime': {'context': context},
                      'resources': [dict(kind='volume', role='pool-' + role, name=m.resource_name(name, 'pool-' + role),
                                        owner='pool:' + name, id=str(uuid.uuid4())) for role in ('agenthome', 'gomodcache')]}
        docker = docker or e.Docker(context)
        m.require(docker.context == context, 'pool Docker context mismatch')
        found = inventory(record, docker, missing=bool(journal) or not path.exists())
        if action == 'remove': unreferenced(name, record, docker, roots)
        if not journal:
            journal = {'version': 1, 'verb': action, 'record': record, 'completed': []}; write(op, journal, roots)
        for r in record['resources']:
            found = inventory(record, docker, missing=True)
            if r['name'] in journal['completed']:
                m.require((r['name'] in found) == (action == 'create'), 'completed pool operation target changed; recovery required')
            if action == 'create' and r['name'] not in found:
                labels = {'pool-id': record['pool_id'], 'role': r['role'], 'volume-id': r['id'], 'creation-id': r['id']}
                docker.call('volume', 'create', *[a for k,v in labels.items() for a in ('--label', o.PREFIX + k + '=' + v)], r['name'])
            elif action == 'remove' and r['name'] in found:
                docker.call('volume', 'rm', r['name'])
            actual = inventory(record, docker, missing=True)
            m.require((r['name'] in actual) == (action == 'create'), 'pool effect not confirmed')
            if r['name'] not in journal['completed']:
                journal['completed'].append(r['name']); write(op, journal, roots)
        found = inventory(record, docker, missing=action == 'remove')
        m.require(action != 'remove' or not found, 'pool removal not confirmed')
        if action == 'create': write(path, record, roots)
        elif path.exists(): path.unlink(); sync(path.parent)
        op.unlink(); sync(op.parent)
        return {'name': name, 'state': 'created' if action == 'create' else 'absent', 'pool_id': record['pool_id']}
