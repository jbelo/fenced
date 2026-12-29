"""Versioned, offline manifest and resource model. No resource operations or writes."""
import copy
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import uuid
from urllib.parse import urlsplit

import yaml


class Error(ValueError):
    pass


def require(ok, message):
    if not ok:
        raise Error(message)


def fields(value, required, optional=()):
    require(type(value) is dict and set(required) <= set(value) <= set(required) | set(optional),
            'missing or unknown fields (expected: ' + ', '.join(required) + ')')


def string(value):
    require(type(value) is str and value and not any(ord(c) < 32 for c in value), 'expected nonempty text')
    return value


def name(value):
    require(type(value) is str and re.fullmatch(r'[a-z0-9][a-z0-9-]{0,47}', value),
            'names must use 1–48 lowercase letters, digits or hyphens')
    return value


def identifier(value):
    require(type(value) is str and str(uuid.UUID(value)) == value, 'expected canonical UUID')
    return value


def strings(value):
    require(type(value) is list, 'expected list')
    for item in value:
        string(item)
    require(len(value) == len(set(value)), 'duplicate list entry')
    return sorted(value)


class StrictLoader(yaml.SafeLoader):
    def compose_node(self, parent, index):
        require(not self.check_event(yaml.AliasEvent), 'YAML aliases are unsupported')
        return super().compose_node(parent, index)


def mapping(loader, node):
    result = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node)
        require(type(key) is str and key not in result, 'duplicate or non-string YAML key')
        result[key] = loader.construct_object(value_node)
    return result


StrictLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, mapping)


def read_data(path):
    require(Path(path).stat().st_size <= 1024 * 1024, 'input exceeds 1 MiB')
    try:
        return yaml.load(Path(path).read_text(), Loader=StrictLoader)
    except (yaml.YAMLError, RecursionError) as exc:
        raise Error('invalid YAML; use plain mappings, lists and scalars') from exc


def within(path, root):
    return path == root or root in path.parents


def protected(path, writable=()):
    """Check both lexical and canonical ancestry; reject aliases and writable parents."""
    raw = Path(os.path.abspath(path))
    resolved = raw.resolve(strict=True)
    require(raw == resolved, 'host inputs must not use symlink components')
    info = resolved.stat()
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, 'host input must be a regular file with one link')
    require(info.st_uid == os.getuid() and not info.st_mode & 0o022, 'host input must be operator-owned and not group/world writable')
    for parent in resolved.parents:
        p = parent.stat()
        # Root-owned sticky temporary directories cannot replace operator-owned children.
        sticky = p.st_uid == 0 and bool(p.st_mode & stat.S_ISVTX)
        require(p.st_uid in (0, os.getuid()) and (not p.st_mode & 0o022 or sticky),
                'host input has an untrusted writable ancestor')
    for root in writable:
        root = Path(root)
        require(root.is_absolute(), 'agent-writable inventory paths must be absolute')
        require(not within(raw, Path(os.path.abspath(root))) and not within(resolved, root.resolve()),
                'host input is inside an agent-writable mount; move it to protected host storage')
    return resolved


def select(env=None, manifest=None, directory=None, environ=None):
    environ = os.environ if environ is None else environ
    directory = Path(directory) if directory else Path.home() / '.config/fenced/environments'
    require(not (env is not None and manifest is not None), '--env and --manifest are mutually exclusive')
    if manifest is not None:
        chosen = Path(manifest).absolute()
    else:
        selected = env if env is not None else environ.get('FENCED_ENV')
        if selected is not None:
            chosen = directory / (name(selected) + '.yaml')
        else:
            available = sorted(directory.glob('*.yaml'))
            require(len(available) == 1, 'select --env NAME or --manifest PATH; available: ' +
                    (', '.join(p.stem for p in available) or '(none)'))
            chosen = available[0]
    require(chosen.suffix == '.yaml', 'manifest filename must be <environment>.yaml')
    name(chosen.stem)
    require(chosen.is_file(), 'selected manifest does not exist')
    return chosen


def catalog():
    base = Path(__file__).resolve().parent
    installed = base / 'model-capabilities'
    paths = installed.glob('*.json') if installed.is_dir() else (base.parent.parent / 'extras').glob('*/model-capability.json')
    result = {}
    for path in sorted(paths):
        item = read_data(path)
        fields(item, ('id', 'modes', 'tools', 'data', 'versioned'), ('retain_internal_network', 'service', 'guidance', 'options', 'recreate_warning', 'reconciliation', 'home_layout'))
        require(type(item.get('retain_internal_network', False)) is bool, 'invalid network retention descriptor')
        if 'recreate_warning' in item: string(item['recreate_warning'])
        if 'reconciliation' in item:
            r = item['reconciliation']
            fields(r, ('online', 'compatibility'), ('in_place',))
            strings(r.get('in_place', []))
            require(type(r['online']) is bool and type(r['compatibility']) is dict, 'invalid reconciliation descriptor')
            for field, effect in r['compatibility'].items():
                name(field)
                require(effect in ('none', 'stale', 'breaking'), 'invalid session compatibility')
        key = name(item['id'])
        require(key not in result, 'duplicate capability descriptor')
        require(set(strings(item['modes'])) <= {'managed', 'external'}, 'invalid capability modes')
        strings(item['tools'])
        require(type(item['data']) is bool and type(item['versioned']) is bool, 'invalid capability descriptor')
        require(type(item.get('options', {})) is dict, 'capability options must be a mapping')
        for option, kind in item.get('options', {}).items():
            name(option); require(kind in ('boolean', 'service-init') and option not in ('mode', 'image', 'version', 'start'), 'invalid capability option')
        if 'home_layout' in item:
            from fenced_home_layout import validate
            validate(item['home_layout'])
        if 'service' in item:
            from fenced_managed_services import validate_descriptor
            validate_descriptor(item)
        result[key] = item
    return result


def endpoint(value):
    parsed = urlsplit(string(value))
    require(parsed.scheme in ('http', 'https', 'tcp') and parsed.hostname and
            parsed.port and not parsed.username and not parsed.password and
            parsed.path in ('', '/') and not parsed.query and not parsed.fragment,
            'endpoint needs scheme://host:port without credentials, path, query or fragment')
    return value


def image(value):
    require(type(value) is str and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._/:@-]*', value), 'invalid image reference')


def domain_rule(value):
    """Exact hostname, or leading-dot domain including apex and subdomains."""
    value = string(value)
    domain = value[1:] if value.startswith('.') else value
    labels = domain.split('.')
    require(len(domain) <= 253 and all(re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', label) for label in labels),
            'allow entries must be lowercase hostnames or leading-dot domain suffixes; no wildcards')
    require(len(labels) >= 2 and re.fullmatch(r'[a-z]{2,63}', labels[-1]),
            'allow rules must contain at least two DNS labels with an alphabetic TLD, not a bare TLD or IP address')
    return value


def normalize(value, filename, writable=(), descriptors=None, snapshot=False, inactive_capabilities=False):
    p = copy.deepcopy(value)
    fields(p, ('version', 'runtime', 'workspace', 'image', 'storage', 'egress', 'capabilities'), ('context', 'feedback', 'guidance'))
    require(type(p['version']) is int and p['version'] == 1, 'unsupported manifest version')
    fields(p['runtime'], ('context',))
    name(p['runtime']['context'])
    fields(p['workspace'], ('root', 'writable'))
    raw_root = Path(filename).parent / string(p['workspace']['root'])
    require(not snapshot or Path(p['workspace']['root']).is_absolute(), 'snapshot workspace root must be canonical and absolute')
    root = raw_root.resolve(strict=not snapshot)
    require(snapshot or root.is_dir(), 'workspace root must be an existing directory')
    writes = []
    for item in strings(p['workspace']['writable']):
        child = (root / item).resolve(strict=not snapshot)
        require((snapshot or child.is_dir()) and child != root and within(child, root), 'writable path escapes or grants the entire workspace')
        writes.append(str(child.relative_to(root)))
    require(len(writes) == len(set(writes)), 'duplicate canonical writable path')
    p['workspace'] = {'root': str(root), 'writable': sorted(writes)}
    require(p.get('feedback', 'off') in ('off', 'outbox'), 'feedback must be off or outbox')
    if p.get('feedback') == 'off': del p['feedback']
    if p.get('context'):
        from fenced_context import normalize as normalize_context
        p['context'] = normalize_context(p['context'], filename, p['workspace'], snapshot)
    elif 'context' in p:
        require(type(p['context']) is list, 'context must be a list')
        del p['context']
    if 'guidance' in p:
        from fenced_guidance import normalize as normalize_guidance
        p['guidance'] = normalize_guidance(p['guidance'])
        if not p['guidance']['extras']: del p['guidance']
    # Conservative: do not keep security policy anywhere in its own agent workspace,
    # even a currently read-only subtree. Additional mounts come from trusted host input.
    if not snapshot:
        protected(filename, [raw_root.absolute(), root, *writable])
    fields(p['image'], ('reference', 'tools'))
    image(p['image']['reference'])
    p['image']['tools'] = strings(p['image']['tools'])
    fields(p['storage'], ('agenthome', 'gomodcache'))
    require(p['storage']['agenthome'] == 'private', 'agenthome must be private; shared startup files/tools cross environment boundaries')
    for mode in p['storage'].values():
        require(type(mode) is str and (mode == 'private' or mode.startswith('shared:')), 'storage must be private or shared:<pool>')
        if mode != 'private':
            name(mode.split(':', 1)[1])
    fields(p['egress'], ('mode',), ('allow', 'tcp', 'image'))
    egress = p['egress']
    require(egress['mode'] in ('none', 'proxy'), 'egress cannot be disabled/open; use none or proxy')
    if egress['mode'] == 'none':
        require(set(egress) == {'mode'}, 'none egress cannot grant destinations')
    else:
        fields(egress, ('mode', 'allow', 'tcp', 'image'))
        image(egress['image'])
        egress['allow'] = strings(egress['allow'])
        for host in egress['allow']:
            domain_rule(host)
        require(type(egress['tcp']) is list, 'tcp must be a list of explicit destinations')
        seen = set()
        for forward in egress['tcp']:
            fields(forward, ('host', 'port'))
            require(type(forward['host']) is str and re.fullmatch(r'[a-z0-9][a-z0-9.-]*', forward['host']), 'invalid TCP host')
            require(type(forward['port']) is int and 1 <= forward['port'] <= 65535, 'invalid TCP port')
            pair = (forward['host'], forward['port'])
            require(pair not in seen, 'duplicate TCP destination')
            seen.add(pair)
        egress['tcp'].sort(key=lambda f: (f['host'], f['port']))
    require(type(p['capabilities']) is dict, 'capabilities must be a mapping')
    descriptors = catalog() if descriptors is None else descriptors
    for key, config in p['capabilities'].items():
        require(key in descriptors, 'unsupported capability; install its model descriptor')
        desc = descriptors[key]
        require(type(config) is dict and config.get('mode') in desc['modes'], key + ': unsupported mode (managed gateway is not implemented)')
        if config['mode'] == 'managed' and 'service' in desc:
            for field in ('image', 'version'):
                if field == 'image' or desc['versioned']:
                    config.setdefault(field, desc['service'][field])
        keys = ['mode', 'image' if config['mode'] == 'managed' else 'endpoint']
        if desc['versioned']:
            keys.append('version')
        fields(config, keys, tuple(desc.get('options', {})) + (('start',) if config['mode'] == 'managed' else ()))
        for option in desc.get('options', {}):
            if option in config:
                if desc['options'][option]=='service-init':
                    fields(config[option], ('schema','source'))
                    name(config[option]['schema']); string(config[option]['source'])
                    require(Path(config[option]['source']).is_absolute() and '..' not in Path(config[option]['source']).parts,
                            'schema source must be an absolute operator path')
                else:
                    require(type(config[option]) is bool, option + ' must be boolean')
                    if not config[option]: del config[option]
        if 'start' in config:
            require(config['start'] in ('with-environment', 'on-demand'), 'start must be with-environment or on-demand')
            if config['start'] == 'with-environment': del config['start']
        if config['mode'] == 'managed':
            image(config['image'])
        else:
            require(inactive_capabilities or egress['mode'] != 'none', key + ': external capability requires proxy egress and explicit lifecycle routing')
            endpoint(config['endpoint'])
        if desc['versioned']:
            require(type(config['version']) is str and re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+', config['version']), 'capability version must be a quoted x.y.z string')
        needed = [tool.format(version=config.get('version', '')) for tool in desc['tools']]
        require(inactive_capabilities or set(needed) <= set(p['image']['tools']), key + ': image.tools missing ' + ', '.join(sorted(set(needed) - set(p['image']['tools']))))
    aliases = [descriptors[k]['service']['alias'] for k in p['capabilities'] if 'service' in descriptors[k]]
    require(len(aliases) == len(set(aliases)), 'duplicate managed service alias')
    return p


def workspace_boundaries(directory=None, writable=(), selected=None):
    """Inventory all configured workspaces before trusting any selected manifest."""
    directory = Path(directory) if directory is not None else Path.home() / '.config/fenced/environments'
    try:
        paths = sorted(path for path in directory.iterdir() if path.suffix == '.yaml')
    except FileNotFoundError:
        paths = []
    if selected is not None and Path(selected) not in paths:
        paths.append(Path(selected))
    roots = list(writable)
    for path in paths:
        try:
            protected(path, writable)
            value = read_data(path)
            require(type(value) is dict and 'workspace' in value, 'cannot derive workspace boundary from registered manifest')
            fields(value['workspace'], ('root', 'writable'))
            root = path.parent / string(value['workspace']['root'])
            roots.extend((root.absolute(), root.resolve()))
        except Error as exc:
            raise Error(f'manifest {path}: {exc}') from exc
        except (OSError, UnicodeError) as exc:
            raise Error(f'manifest {path}: cannot read workspace boundary') from exc
    # Fail closed if any registered policy lies in any registered workspace.
    for path in paths:
        protected(path, roots)
    return roots


def load_manifest(filename, writable=(), directory=None, descriptors=None):
    roots = workspace_boundaries(directory, writable, filename)
    return normalize(read_data(filename), filename, roots, descriptors)


def load_pool_registry(names, writable=(), directory=None):
    directory = Path(directory) if directory is not None else Path.home() / '.local/state/fenced/pools'
    result = {}
    for pool in sorted(set(names)):
        path = directory / (name(pool) + '.json')
        # Broken links or inaccessible records must fail, not masquerade as absent.
        if not path.exists() and not path.is_symlink():
            continue
        protected(path, writable)
        result[pool] = read_data(path)
    return result


def resource_name(environment, role, session=None):
    name(environment)
    require(type(role) is str and re.fullmatch(r'[a-z0-9][a-z0-9-]*', role), 'invalid resource role')
    if session is not None:
        identifier(session)
    identity = json.dumps([environment, role, session], separators=(',', ':'))
    digest = hashlib.sha256(identity.encode()).hexdigest()[:20]
    return 'fenced-' + environment[:16] + '-' + role[:16] + '-' + digest


def desired(environment, p, descriptors=None):
    require(p['storage']['agenthome'] == 'private', 'agenthome must be private')
    descriptors = catalog() if descriptors is None else descriptors
    result = []
    def add(role, kind, dependencies=(), pool=None):
        result.append({'role': role, 'kind': kind, 'name': resource_name(pool or environment, role),
                       'owner': 'pool:' + pool if pool else 'environment',
                       'persistent': kind == 'volume', 'depends_on': list(dependencies)})
    add('internal', 'network')
    for role, mode in p['storage'].items():
        # Pool role prefix makes pool and environment namespaces disjoint.
        pool = mode.split(':', 1)[1] if mode != 'private' else None
        add(('pool-' if pool else '') + role, 'volume', pool=pool)
    if p['egress']['mode'] == 'proxy':
        add('upstream', 'network')
        add('egress', 'container', ('internal', 'upstream'))
    for key, config in sorted(p['capabilities'].items()):
        if config['mode'] == 'managed':
            deps = ['internal']
            if descriptors[key]['data']:
                add(key + '-data', 'volume')
                deps.append(key + '-data')
            add(key, 'container', deps)
    require(len({r['name'] for r in result}) == len(result), 'derived resource name collision')
    return result


def resource_manifest(manifest):
    return {k:v for k,v in manifest.items() if k not in ('context', 'feedback', 'guidance')}


def changes(before, after):
    if before is None:
        return [{'field': '*', 'class': 'new-environment'}]
    result = []
    for key in sorted(set(before) | set(after)):
        if before.get(key) != after.get(key):
            if key in ('context', 'feedback', 'guidance', 'image') or (key == 'workspace' and before[key]['root'] == after[key]['root']):
                result.append({'field': key, 'class': 'new-sessions-only'})
                continue
            identity_change = key in ('runtime', 'storage') or (key == 'workspace' and before[key]['root'] != after[key]['root'])
            classification = 'new-environment-required' if identity_change else 'in-place'
            result.append({'field': key, 'class': classification})
    removed = sorted(set(before['capabilities']) - set(after['capabilities']))
    for key in removed:
        result.append({'field': 'capabilities.' + key, 'class': 'remove-service-retain-data'})
    descriptors = catalog()
    for key in set(before['capabilities']) & set(after['capabilities']):
        notice = descriptors.get(key, {}).get('recreate_warning')
        if notice and before['capabilities'][key] != after['capabilities'][key]:
            result.append({'field': 'capabilities.' + key, 'class': 'in-place', 'notice': notice})
        if before['capabilities'][key]['mode'] != after['capabilities'][key]['mode']:
            result.append({'field': 'capabilities.' + key + '.mode', 'class': 'new-environment-required'})
    return result


def validate_resource(item, observed=False):
    fields(item, ('role', 'kind', 'name', 'owner', 'id') + (('labels', 'status') if observed else ()))
    for key in ('role', 'name', 'owner', 'id'):
        string(item[key])
    require(item['kind'] in ('network', 'volume', 'container'), 'invalid resource kind')
    if observed:
        label = 'pool_id' if item['owner'].startswith('pool:') else 'environment_id'
        fields(item['labels'], (label, 'role'))
        identifier(item['labels'][label])
        require(item['labels']['role'] == item['role'], 'resource role label mismatch')
        require(item['status'] in ('created', 'running', 'stopped', 'retained'), 'invalid resource status')
        require(item['status'] != 'retained' or item['kind'] == 'volume', 'only volumes may be retained')


def retained_record(record, descriptors=None):
    if not record or not record['resources']: return False
    descriptors = catalog() if descriptors is None else descriptors
    retain_network = any(descriptors.get(key, {}).get('retain_internal_network', False) for key in record['manifest']['capabilities'])
    return any(r['kind'] == 'volume' for r in record['resources']) and all(
        r['kind'] == 'volume' or (retain_network and r['kind'] == 'network' and r['role'] == 'internal')
        for r in record['resources'])


def plan(environment, manifest, record=None, observations=None, session=None, pool_registry=None, descriptors=None):
    """Consume trusted offline state. None observations means unknown, never absent."""
    name(environment)
    descriptors = catalog() if descriptors is None else descriptors
    resources = desired(environment, manifest, descriptors)
    before = None
    environment_id = None
    records = {}
    pool_references = []
    if record is not None:
        fields(record, ('version', 'name', 'environment_id', 'manifest', 'resources'), ('pools', 'retained_capabilities'))
        require(type(record['version']) is int and record['version'] == 1 and record['name'] == environment, 'state record identity/version mismatch')
        environment_id = identifier(record['environment_id'])
        pool_references = strings(record.get('pools', []))
        for pool in pool_references:
            name(pool)
        before = record['manifest']
        require(type(before) is dict and set(resource_manifest(before)) == set(resource_manifest(manifest)), 'invalid prior manifest snapshot')
        require(type(before['capabilities']) is dict, 'invalid prior capabilities')
        require(type(record['resources']) is list, 'record resources must be a list')
        for item in record['resources']:
            validate_resource(item)
            key = (item['kind'], item['name'])
            require(key not in records, 'duplicate recorded resource')
            require(item['owner'] == 'environment', 'environment records contain only private resources; use the independent pool registry')
            require(item['name'] == resource_name(environment, item['role']), 'recorded name/role mismatch')
            records[key] = item
    pool_registry = {} if pool_registry is None else pool_registry
    require(type(pool_registry) is dict, 'pool registry must be a mapping')
    pools = {}
    pool_resources = {}
    requested_pools = {r['owner'][5:] for r in resources if r['owner'].startswith('pool:')} | set(pool_references)
    for pool in sorted(requested_pools & pool_registry.keys()):
        name(pool)
        entry = pool_registry[pool]
        fields(entry, ('version', 'name', 'pool_id', 'runtime', 'resources'))
        require(type(entry['version']) is int and entry['version'] == 1 and entry['name'] == pool, 'pool registry name/version mismatch')
        fields(entry['runtime'], ('context',))
        name(entry['runtime']['context'])
        pools[pool] = identifier(entry['pool_id'])
        require(type(entry['resources']) is list and len(entry['resources']) == 1, 'pool must contain exactly one cache volume')
        for item in entry['resources']:
            validate_resource(item)
            require(item['owner'] == 'pool:' + pool and item['kind'] == 'volume' and
                    item['role'] == 'pool-gomodcache', 'invalid pool resource ownership/role')
            require(item['name'] == resource_name(pool, item['role']), 'pool resource name/role mismatch')
            key = (item['kind'], item['name'])
            require(key not in pool_resources, 'duplicate pool resource')
            pool_resources[key] = item
    diff = changes(before, manifest)
    conflicts = []
    actual = {}
    if observations is not None:
        fields(observations, ('version', 'runtime', 'complete', 'resources'))
        require(type(observations['version']) is int and observations['version'] == 1 and observations['complete'] is True,
                'observations must be a complete version 1 inventory, not a failed/partial inspect')
        require(observations['runtime'] == manifest['runtime'], 'observation runtime mismatch')
        require(type(observations['resources']) is list, 'observed resources must be a list')
        for item in observations['resources']:
            validate_resource(item, True)
            key = (item['kind'], item['name'])
            require(key not in actual, 'duplicate observed resource')
            actual[key] = item
    expected = {(r['kind'], r['name']): r for r in resources}
    # Include removed services/data in ownership checks, never silently forget them.
    for key in expected.keys() | records.keys():
        found = actual.get(key)
        saved = records.get(key)
        target = expected.get(key, saved)
        pool = target['owner'][5:] if target['owner'].startswith('pool:') else None
        if pool:
            saved = pool_resources.get(key)
            if not saved:
                conflicts.append(target['name'] + ': missing independent pool record; ask the pool owner to provision or repair the registry')
            elif pool_registry[pool]['runtime'] != manifest['runtime']:
                conflicts.append(target['name'] + ': pool runtime mismatch; ask the pool owner to resolve it')
            elif observations is not None and found is None:
                conflicts.append(target['name'] + ': registered pool volume absent; ask the pool owner to repair it')
        if found:
            owner_id = pools.get(pool) if pool else environment_id
            label = 'pool_id' if pool else 'environment_id'
            if not saved or owner_id is None:
                if not pool:
                    conflicts.append(target['name'] + ': no ownership record; explicit lifecycle --adopt-retained or purge assessment required')
            elif any(found[k] != saved[k] for k in ('id', 'role', 'kind', 'name', 'owner')) or found['labels'] != {label: owner_id, 'role': saved['role']}:
                conflicts.append(target['name'] + (': pool ownership mismatch; ask the pool owner to repair the registry' if pool else ': ownership mismatch; refuse adoption or deletion'))
        if key in expected:
            expected[key]['observed'] = 'unknown' if observations is None else found['status'] if found else 'absent'
    for key, found in actual.items():
        if environment_id and found['labels'].get('environment_id') == environment_id and key not in records:
            conflicts.append(found['name'] + ': environment-labelled resource missing from ownership record')
    owned_observed = [v for k, v in actual.items() if v['owner'] == 'environment' and (k in expected or k in records)]
    if observations is None:
        state = 'unknown'
    elif conflicts:
        state = 'partial'
    elif not owned_observed:
        state = 'absent'
    elif retained_record(record, descriptors) and any(v['kind'] == 'volume' and v['status'] == 'retained' for v in owned_observed) and all(
            (v['kind'] == 'volume' and v['status'] == 'retained') or (v['kind'] == 'network' and v['role'] == 'internal') for v in owned_observed):
        state = 'retained'
    elif all(v['kind'] == 'volume' for v in owned_observed):
        state = 'retained' if all(v['status'] == 'retained' for v in owned_observed) else 'partial'
    elif any(k not in actual for k in expected):
        state = 'partial'
    else:
        containers = [v for v in owned_observed if v['kind'] == 'container']
        automatic = [v for v in containers if manifest['capabilities'].get(v['role'], {}).get('start') != 'on-demand']
        statuses = {v['status'] for v in (automatic or containers)}
        state = ('created' if not statuses or statuses == {'created'} else 'running' if statuses == {'running'}
                 else 'stopped' if statuses == {'stopped'} else 'partial')
    from fenced_impact import changes as impacts
    requirements = sorted({t.format(version=c.get('version', '')) for key, c in manifest['capabilities'].items() for t in descriptors[key]['tools']})
    return {'version': 1, 'name': environment, 'environment_id': environment_id,
            'identity_action': 'reuse-recorded-uuid' if environment_id else 'allocate-uuid-on-explicit-create',
            'state': state, 'manifest': manifest, 'resources': resources, 'changes': diff,
            'impact': impacts(before, manifest),
            'retained': [r for k, r in records.items() if k not in expected and r['kind'] == 'volume'],
            'removed_resources': [r for k, r in records.items() if k not in expected],
            'conflicts': conflicts, 'requires_new_environment': any(c['class'] == 'new-environment-required' for c in diff),
            'pool_requirements': sorted({r['owner'][5:] for r in resources if r['owner'].startswith('pool:')}),
            'pool_policy': 'reference only; explicit pool record and labels required; environment delete/purge never removes shared volumes',
            'agent_requirements': requirements, 'tool_verification': 'declared-only; lifecycle must probe the resolved image',
            'external_capabilities': {k: v for k, v in manifest['capabilities'].items() if v['mode'] == 'external'},
            'session': None if session is None else {'id': identifier(session), 'name': resource_name(environment, 'session', session),
                'depends_on': [r['role'] for r in resources]},
            'executable': False}
