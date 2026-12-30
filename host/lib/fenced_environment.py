"""Manifest lifecycle executor. Legacy profile execution remains in fenced-harness."""
from contextlib import contextmanager
import json
import importlib.util
import os
from pathlib import Path
import platform
import re
import shlex
import subprocess
import sys
import stat
import tempfile
import time
import uuid

from fenced_container_logs import ARGS as CONTAINER_LOG_ARGS
import fenced_model as m
import fenced_state as state
import fenced_observe as observer
import fenced_pools as pools
import fenced_policy_projection as projection


class Conflict(Exception):
    pass


def require(ok, message):
    if not ok:
        raise Conflict(message)


def atomic(path, value):
    """Durable protected state update; never follow an existing unsafe target."""
    path = Path(path)
    state.check_path(path)
    fd, temporary = tempfile.mkstemp(prefix='.fenced-', dir=path.parent)
    try:
        with os.fdopen(fd, 'w') as stream:
            stream.write(value if isinstance(value, str) else json.dumps(value, sort_keys=True, indent=2) + '\n')
            stream.flush(); os.fsync(stream.fileno())
        os.replace(temporary, path)
        directory = os.open(path.parent, os.O_RDONLY)
        try: os.fsync(directory)
        finally: os.close(directory)
    finally:
        if os.path.exists(temporary): os.unlink(temporary)


def private_directory(path, roots):
    state.check_path(path, roots, directory=True)
    Path(path).mkdir(parents=True, mode=0o700, exist_ok=True)
    state.check_path(path, roots, directory=True)


def generate(args):
    m.require(bool(args.env) != bool(args.manifest), 'init requires explicit --env NEW or --manifest PATH')
    path = Path(args.manifest).absolute() if args.manifest else Path.home() / '.config/fenced/environments' / (m.name(args.env) + '.yaml')
    m.require(path.suffix == '.yaml', 'manifest filename must end in .yaml')
    m.name(path.stem)
    m.require(args.workspace and args.image and args.context, 'init requires --workspace, --image and --context')
    root = Path(args.workspace).resolve(strict=True)
    m.require(root.is_dir(), 'workspace must be a directory')
    mode = args.egress or 'proxy'
    capabilities = {}
    if not args.without_gateway:
        m.require(args.gateway_endpoint, 'provide --gateway-endpoint or explicitly --without-gateway')
        capabilities['gateway'] = {'mode': 'external', 'endpoint': args.gateway_endpoint}
    egress = {'mode': mode}
    if mode == 'proxy':
        m.require(args.proxy_image, 'proxy mode requires --proxy-image')
        egress.update(image=args.proxy_image, allow=args.allow or [], tcp=[])
    else:
        m.require(not args.allow and not args.proxy_image, 'none egress cannot use proxy options')
    value = {'version': 1, 'runtime': {'context': args.context},
             'workspace': {'root': str(root), 'writable': args.writable or []},
             'image': {'reference': args.image, 'tools': ['agentctl'] if capabilities else []},
             'storage': {'agenthome': 'private', 'gomodcache': 'private'},
             'egress': egress, 'capabilities': capabilities}
    if getattr(args, 'context_folder', None):
        value['context'] = []
        for entry in args.context_folder:
            m.require('=' in entry, '--context-folder requires NAME=PATH')
            name, source = entry.split('=', 1)
            value['context'].append({'name':name, 'source':source})
    roots = m.workspace_boundaries(writable=[root])
    # Validate outside the workspace; temporary file is not a registered manifest.
    for boundary in roots:
        m.require(not m.within(path.resolve(), Path(boundary).resolve()), 'manifest must be outside agent workspaces')
    if path.exists() or path.is_symlink(): raise Conflict('manifest already exists; init never overwrites it')
    state.check_path(path, roots)
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix='.fenced-init-', dir=path.parent)
    try:
        with os.fdopen(fd, 'w') as stream:
            json.dump(value, stream, indent=2); stream.write('\n'); stream.flush(); os.fsync(stream.fileno())
        m.normalize(value, temporary, roots)
        # JSON is a valid YAML document. Exclusive link publishes without replacement.
        try: os.link(temporary, path)
        except FileExistsError as exc: raise Conflict('manifest already exists; init never overwrites it') from exc
        os.unlink(temporary)
        parent_fd = os.open(path.parent, os.O_RDONLY)
        try: os.fsync(parent_fd)
        finally: os.close(parent_fd)
        return {'manifest': str(path), 'name': path.stem, 'created': True}
    finally:
        if os.path.exists(temporary): os.unlink(temporary)


def legacy_squid_policy(manifest):
    egress = manifest['egress']
    m.require(egress['mode'] == 'proxy', 'proxy policy requires proxy mode')
    lines = ['http_port 3128', 'shutdown_lifetime 1 seconds', 'cache_effective_user proxy', 'acl web_ports port 80 443',
             'acl CONNECT method CONNECT', 'cache deny all', 'access_log stdio:/var/log/squid/access.log',
             'cache_log stdio:/var/log/squid/cache.log', 'pid_filename /run/squid.pid', 'coredump_dir /tmp',
             'via off', 'forwarded_for delete']
    if egress['allow']:
        lines += ['acl permitted dstdomain ' + ' '.join(egress['allow']), 'http_access allow permitted web_ports']
    for i, forward in enumerate(egress['tcp']):
        lines += [f'acl tcp_host_{i} dstdomain {forward["host"]}', f'acl tcp_port_{i} port {forward["port"]}',
                  f'http_access allow CONNECT tcp_host_{i} tcp_port_{i}']
    return '\n'.join([*lines, 'http_access deny all', ''])


def squid_policy(manifest):
    from fenced_reconcile import policy
    return policy(manifest)


class Docker(observer.Docker):
    def call(self, *args, capture=True, input=None, output_to_stderr=False):
        try:
            result = subprocess.run(['docker', '--context', self.context, *args], input=input,
                                    text=True, capture_output=capture, stdout=sys.stderr if output_to_stderr and not capture else None,
                                    timeout=120 if capture else None)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise observer.InspectionError('Docker operation failed or timed out; inspect state before retry') from exc
        if result.returncode:
            raise observer.InspectionError('Docker operation failed: ' + args[0] + '; inspect owned resources before retry')
        return result.stdout.strip() if capture else result.returncode

    def inspect(self, kind, names):
        return self.run(kind, 'inspect', *names) if names else []

    def image(self, reference):
        result = self.run('image', 'inspect', reference)
        require(type(result) is list and len(result) == 1, 'image missing; acquire it explicitly')
        value = result[0]
        arch = {'aarch64': 'arm64', 'x86_64': 'amd64'}.get(platform.machine(), platform.machine())
        require(value.get('Architecture') == arch and value.get('Os') == 'linux', 'image architecture does not match host')
        require(re.fullmatch('sha256:[0-9a-f]{64}', value.get('Id', '')), 'image must resolve to immutable ID')
        return value['Id']


def trusted_plugin(path, roots):
    """Operator checkout or immutable root-owned package, never agent input."""
    raw = Path(os.path.abspath(path)); resolved = raw.resolve(strict=True)
    m.require(raw == resolved, 'plugin paths must not use symlinks')
    info = resolved.stat()
    m.require(stat.S_ISREG(info.st_mode) and info.st_uid in (0, os.getuid()) and
              not info.st_mode & 0o022 and (info.st_uid == 0 or info.st_nlink == 1), 'untrusted plugin file')
    for parent in resolved.parents:
        p = parent.stat(); sticky = p.st_uid == 0 and bool(p.st_mode & stat.S_ISVTX)
        m.require(p.st_uid in (0, os.getuid()) and (not p.st_mode & 0o022 or sticky), 'untrusted plugin ancestor')
    for root in roots:
        m.require(not m.within(resolved, Path(root).resolve()), 'plugin is inside an agent-writable workspace')


def capability_adapters(environment):
    """Extra code is packaged beside its descriptor, never loaded from operator data."""
    base = Path(__file__).resolve().parent
    installed = base / 'model-capabilities'
    descriptors = installed.glob('*.json') if installed.is_dir() else (base.parent.parent / 'extras').glob('*/model-capability.json')
    result = {}
    for descriptor in descriptors:
        source = descriptor.with_suffix('.py') if installed.is_dir() else descriptor.parent / 'lifecycle.py'
        trusted_plugin(descriptor, environment.roots)
        item = m.catalog()[json.loads(descriptor.read_text())['id']]
        key = item['id']
        if not source.is_file():
            if 'service' in item:
                from fenced_managed_services import Adapter
                result[key] = Adapter(environment, key, item)
            continue
        trusted_plugin(source, environment.roots)
        spec = importlib.util.spec_from_file_location('fenced_extra_' + key, source)
        module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
        result[key] = module.Adapter(environment)
    return result


class Environment:
    def __init__(self, filename, docker=None, *, validated_inputs=None):
        self.filename = Path(filename)
        self.name = self.filename.stem
        self.manifest, self.roots = validated_inputs if validated_inputs is not None else (
            m.load_manifest(self.filename), m.workspace_boundaries(selected=self.filename))
        self.directory = Path.home() / '.local/state/fenced/environments' / self.name
        self.docker = docker or Docker(self.manifest['runtime']['context'])
        self.snapshot = None
        self.runtime = None
        self.images = {}
        self.pools = {}
        self.adapters = capability_adapters(self)

    @contextmanager
    def locked(self, creating=False, teardown=False):
        if creating: private_directory(self.directory, self.roots)
        with state.environment_lock(self.directory, self.roots):
            self.reload()
            selected = self.record['manifest'] if teardown and self.record else self.manifest
            names = pools.references(selected) if not teardown or self.record else set()
            if self.record: names.update(self.record.get('pools', []))
            if self.snapshot['operation']: names.update(pools.references(self.snapshot['operation']['target_manifest']))
            with pools.locks(names, self.roots):
                self.pools = pools.load(names, self.roots)
                yield self

    def reload(self):
        current = m.load_manifest(self.filename)
        require(current == self.manifest, 'manifest changed during operation; retry')
        self.snapshot, self.roots = state.load(self.directory, self.filename, self.manifest, self.roots)
        self.runtime = self.docker.runtime()

    @property
    def record(self): return self.snapshot['record']

    def save(self, key, value):
        state.check_path(self.directory, self.roots, directory=True)
        atomic(self.directory / {'record': 'record.json', 'runtime': 'runtime.json', 'operation': 'operation.json'}[key], value)
        self.snapshot[key] = value

    def marker(self, started):
        require(self.record is not None, 'environment absent; run create first')
        self.save('runtime', {'version': 1, 'environment_id': self.record['environment_id'],
                              'daemon_id': self.runtime['daemon_id'], 'started': started})

    def supported(self):
        for pool in self.pools.values():
            require(pool['runtime'] == self.manifest['runtime'], 'pool runtime mismatch')
            pools.inventory(pool, self.docker)
        for key in self.manifest['capabilities']:
            retained = (self.record or {}).get('retained_capabilities', {}).get(key)
            require(not retained or retained['mode']==self.manifest['capabilities'][key]['mode'],
                    'identity-breaking retained capability mode change; create a new environment')
            require(key in self.adapters, 'capability execution unavailable: ' + key + ' requires its lifecycle adapter')
            self.adapters[key].preflight()

    def preflight(self):
        self.supported()
        require(',' not in str(self.directory) and ',' not in self.manifest['workspace']['root'], 'Docker mount paths cannot contain commas')
        info = self.docker.run('info', '--format', '{{json .}}')
        arch = {'aarch64': 'arm64', 'x86_64': 'amd64'}.get(platform.machine(), platform.machine())
        daemon_arch = {'aarch64': 'arm64', 'x86_64': 'amd64'}.get(info.get('Architecture'), info.get('Architecture'))
        require(info.get('OSType') == 'linux' and daemon_arch == arch, 'daemon architecture does not match host')
        self.images['agent'] = self.docker.image(self.manifest['image']['reference'])
        if self.manifest['egress']['mode'] == 'proxy': self.images['egress'] = self.docker.image(self.manifest['egress']['image'])

    def observation(self, permit_pending=False):
        runtime, observed, sessions, conflicts, warnings = observer.observe(self.name, self.manifest, self.snapshot, self.pools, self.docker)
        require(observed is not None and not conflicts, '; '.join(conflicts) or 'incomplete ownership observation')
        plan = m.plan(self.name, self.manifest, self.record, observed, pool_registry=self.pools)
        require(not plan['conflicts'], '; '.join(plan['conflicts']))
        if not permit_pending: require(not self.snapshot['operation'], 'pending operation; resume its create/delete command before proceeding')
        return observed, sessions, plan

    def labels(self, role, creation=None, session=None):
        values = {'environment-id': self.record['environment_id'], 'role': role}
        if creation:
            values['creation-id'] = creation
            if any(r['role'] == role and r['kind'] == 'volume' for r in m.desired(self.name, self.manifest)): values['volume-id'] = creation
        if session: values['session-id'] = session
        return [v for k, value in values.items() for v in ('--label', observer.PREFIX + k + '=' + value)]

    def record_resource(self, resource, raw):
        labels = raw.get('Labels', {}) if resource['kind'] != 'container' else raw['Config']['Labels']
        rid = labels[observer.PREFIX + 'volume-id'] if resource['kind'] == 'volume' else raw['Id']
        item = {k: resource[k] for k in ('kind', 'name', 'role', 'owner')}; item['id'] = rid
        self.record['resources'] = [r for r in self.record['resources'] if (r['kind'], r['name']) != (item['kind'], item['name'])] + [item]
        self.save('record', self.record)
        return rid

    def resource(self, role):
        mode = self.manifest['storage'].get(role, 'private')
        if mode.startswith('shared:'):
            return next(r for r in self.pools[mode[7:]]['resources'] if r['role'] == 'pool-' + role)
        return next(r for r in self.record['resources'] if r['role'] == role)

    def check_config(self):
        """Ownership is necessary but does not prove isolation/configuration."""
        for kind in ('network', 'volume', 'container'):
            resources = [r for r in self.record['resources'] if r['kind'] == kind]
            for raw in self.docker.inspect(kind, [r['name'] for r in resources]):
                name = raw['Name'].lstrip('/')
                resource = next(r for r in resources if r['name'] == name)
                if kind == 'network':
                    require(raw['Driver'] == 'bridge' and raw['Internal'] == (resource['role'] == 'internal') and
                            not raw.get('Options') and not raw.get('EnableIPv6'), 'network isolation/configuration changed')
                elif kind == 'volume':
                    require(raw['Driver'] == 'local' and not raw.get('Options'), 'volume driver/options changed')
                elif resource['role'] in self.adapters:
                    self.adapters[resource['role']].check_config(raw)
                else:
                    hc = raw['HostConfig']
                    require(raw['Image'] == self.images['egress'] and not hc['Privileged'] and
                            not hc.get('PortBindings') and not hc.get('Binds') and not hc.get('Devices') and
                            not hc.get('CapAdd') and not hc.get('ExtraHosts') and hc.get('ReadonlyRootfs') and
                            hc.get('CapDrop') == ['ALL'] and raw['Config'].get('User') == 'proxy' and
                            hc.get('Tmpfs') == {p: 'rw,mode=1777' for p in ('/var/log/squid', '/var/spool/squid', '/run')},
                            'proxy container configuration changed')
                    require(set(raw['NetworkSettings']['Networks']) == {self.resource('internal')['name'], self.resource('upstream')['name']},
                            'proxy network attachments changed')
                    mounts = [v for v in raw['Mounts'] if v.get('Type') != 'tmpfs']
                    require(len(mounts) == 1 and not mounts[0]['RW'] and (
                        (mounts[0]['Source'] == str(self.directory / 'squid.conf') and mounts[0]['Destination'] == '/etc/squid/squid.conf') or
                        (mounts[0]['Source'] == str(self.directory / 'egress-policies') and mounts[0]['Destination'] == '/etc/fenced-egress')), 'proxy policy mount changed')
                    require(not hc.get('RestartPolicy', {}).get('Name') or hc['RestartPolicy']['Name']=='no', 'proxy auto-restart must be disabled')
        if self.manifest['egress']['mode'] == 'proxy':
            raw=self.docker.inspect('container',[self.resource('egress')['id']])[0]
            modern=any(v.get('Destination')=='/etc/fenced-egress' for v in raw['Mounts'])
            if modern:require(raw['Config'].get('Entrypoint')==['squid'] and raw['Config'].get('Cmd')==['-N','-f','/etc/fenced-egress/squid.conf'],'proxy startup command changed')
            path = self.directory / ('egress-policies/squid.conf' if modern else 'squid.conf')
            if modern: text = projection.read(path, self.roots)
            else:
                state.check_path(path, self.roots); text = path.read_text()
            require(text == (squid_policy(self.manifest) if modern else legacy_squid_policy(self.manifest)), 'generated proxy policy changed; refusing startup')

    def create(self, credentials=None, for_import=False, sessions=False):
        import fenced_home_setup
        if for_import and self.record and any(r["role"]=="agenthome" for r in self.record["resources"]):
            setup=fenced_home_setup.receipt(self)
            require((setup and setup["mode"]=="import") or (self.snapshot["operation"] or {}).get("home_setup")=="import", "--for-import requires a new empty home; existing homes are unchanged")
        self.preflight()
        for key in self.manifest['capabilities']:
            getattr(self.adapters[key], 'validate_create', lambda: None)()
        if self.record:
            require(not any(c['class']=='new-environment-required' for c in m.changes(self.record['manifest'],self.manifest)),
                    'identity-breaking manifest change; create a new environment')
        from fenced_reconcile import run as online_create
        from fenced_impact import online, fully_stopped
        migrate_proxy = False
        from fenced_service_reconcile import run as service_create
        if self.snapshot['operation'] and 'services' in self.snapshot['operation']:
            return service_create(self, sessions, credentials)
        if self.snapshot['operation'] and 'online' in self.snapshot['operation']:
            return online_create(self)
        if self.record and not self.snapshot['operation'] and not m.retained_record(self.record):
            observed, observed_sessions, _ = self.observation()
            saved = next((r for r in self.record['resources'] if r['role']=='egress'), None)
            if saved and self.manifest['egress']['mode']=='proxy':
                raw_proxy = self.docker.inspect('container',[saved['id']])[0]
                legacy = any(v.get('Destination')=='/etc/squid/squid.conf' for v in raw_proxy['Mounts'])
                migrate_proxy = legacy and fully_stopped(self.snapshot, observed['resources'], observed_sessions)
            if not migrate_proxy and online(self.record['manifest'],self.manifest):
                if self.record['manifest']['capabilities'] != self.manifest['capabilities']:
                    from fenced_service_reconcile import network_blockers
                    blockers = network_blockers(self)
                    if not blockers or not fully_stopped(self.snapshot, observed['resources'], observed_sessions):
                        require(not blockers, '; '.join(blockers))
                        return service_create(self, sessions, credentials)
                else:
                    return online_create(self)
        if m.retained_record(self.record) and not self.snapshot['operation']:
            self.check_retained_networks(self.record['resources'])
        raw = self.docker.scan()
        desired = [r for r in m.desired(self.name, self.manifest) if r['owner'] == 'environment']
        if not self.record:
            # Check all name collisions before allocating identity.
            targets = {(r['kind'], r['name']) for r in desired}
            require(not any((r['kind'], r['name']) in targets for r in raw), 'foreign resource name collision; no resources adopted')
            self.save('record', {'version': 1, 'name': self.name, 'environment_id': str(uuid.uuid4()),
                                 'manifest': self.manifest, 'resources': [], 'pools': sorted(pools.references(self.manifest))})
            self.marker(False)
        journal = self.snapshot['operation']
        if journal:
            require(journal['verb'] == 'create' and journal['target_digest'] == state.manifest_digest(self.manifest), 'different operation pending')
        else:
            observed, sessions, plan = self.observation()
            changed = migrate_proxy or m.resource_manifest(self.record['manifest']) != m.resource_manifest(self.manifest)
            if changed:
                require(not any(r['active'] for r in sessions) and
                        not any(r['kind'] == 'container' and r['status'] == 'running' for r in observed['resources']) and
                        not (self.snapshot['runtime'] or {}).get('started'),
                        'stop the environment and active sessions before reconciling manifest edits')
            present = {(r['kind'], r['name']) for r in raw}
            for saved in self.record['resources']:
                require((saved['kind'], saved['name']) in present, 'recorded resource missing; explicit recovery required')
            saved_roles = {r['role'] for r in self.record['resources']}
            if not changed and {r['role'] for r in desired} <= saved_roles:
                self.check_config()
                if self.manifest['egress']['mode']=='proxy':
                    projection.upgrade(self.directory/'egress-policies', squid_policy(self.manifest), self.roots)
                for key in self.manifest['capabilities']: self.adapters[key].ensure(credentials)
                return {'name': self.name, 'created': False}
            removals = []
            target_roles = {r['role'] for r in desired}
            egress_changed = migrate_proxy or self.record['manifest']['egress'] != self.manifest['egress']
            replace_roles = set().union(*(self.adapters[key].replacement_roles() for key in self.manifest['capabilities']))
            for r in reversed(self.record['resources']):
                if r['kind'] == 'volume' and r['role'] not in target_roles: continue
                if r['role'] not in target_roles or r['role'] in replace_roles or (r['role'] == 'egress' and egress_changed):
                    require(r['kind'] != 'volume', 'reconciliation never deletes persistent data')
                    removals.append(dict(action='remove', role=r['role'], kind=r['kind'], name=r['name'],
                                         creation_id=None, prior_id=r['id'], result_id=None, status='pending'))
            removed_roles = {r['role'] for r in removals}
            journal = {'version': 1, 'environment_id': self.record['environment_id'], 'operation_id': str(uuid.uuid4()),
                       'verb': 'create', 'target_manifest': self.manifest, 'target_digest': state.manifest_digest(self.manifest),
                       'source_manifest': self.record['manifest'],
                       'phase': 'pending', 'steps': removals + [dict(action='create', role=r['role'], kind=r['kind'], name=r['name'],
                         creation_id=str(uuid.uuid4()), prior_id=None, result_id=None, status='pending') for r in desired
                         if r['role'] not in saved_roles or r['role'] in removed_roles]}
            if migrate_proxy: journal['proxy_policy_migration'] = True
            if 'agenthome' not in saved_roles:
                journal['home_setup'] = 'import' if for_import else 'fresh'
            self.save('operation', journal)
        if for_import: require(journal.get('home_setup')=='import', '--for-import cannot change existing setup intent')
        if journal.get('proxy_policy_migration') or journal.get('source_manifest', self.manifest) != self.manifest:
            # Recheck on retries too: a pending journal never authorizes replacing
            # resources beneath a session or service started outside this executor.
            inventory = self.docker.scan()
            require(not (self.snapshot['runtime'] or {}).get('started') and not any(
                r['kind'] == 'container' and r['labels'].get(observer.PREFIX + 'environment-id') == self.record['environment_id'] and
                (r['status'] not in ('created', 'exited', 'dead') or (r['labels'].get(observer.PREFIX + 'role') == 'session' and r['status'] not in ('exited', 'dead')))
                for r in inventory), 'stop services and sessions before resuming reconciliation')
        self.guard_create(self.docker.scan(), desired, journal)
        for key in self.manifest['capabilities']:
            getattr(self.adapters[key], 'prepare_create', lambda: None)()
        for key in set(journal.get('source_manifest', self.manifest)['capabilities']) - set(self.manifest['capabilities']):
            require(key in self.adapters, 'missing adapter for capability removal')
            self.adapters[key].detach()
        if any(step['action'] == 'remove' and step['role'] == 'internal' for step in journal['steps']):
            # Exited ephemeral sessions may retain a network endpoint. Never force
            # removal: a concurrently restarted container makes Docker refuse it.
            for obj in self.docker.scan():
                if obj['kind'] == 'container' and obj['labels'].get(observer.PREFIX + 'environment-id') == self.record['environment_id'] and obj['labels'].get(observer.PREFIX + 'role') == 'session':
                    sid = obj['labels'].get(observer.PREFIX + 'session-id')
                    require(sid and obj['name'] == m.resource_name(self.name, 'session', sid) and obj['status'] in ('exited', 'dead'),
                            'active or invalid session prevents internal network reconciliation')
                    self.remove_session(obj['docker_id'])
        # Removal intent precedes effects; absence is accepted only for an exact prior ID.
        for step in journal['steps']:
            if step['action'] != 'remove': continue
            raw = self.docker.scan()
            self.guard_create(raw, desired, journal)
            existing = next((r for r in raw if (r['kind'], r['name']) == (step['kind'], step['name'])), None)
            if existing and existing['docker_id'] == step['prior_id']:
                require(step['status'] == 'pending', 'completed removal reappeared')
                require(existing['status'] != 'running', 'stop services before reconciliation')
                self.docker.call(step['kind'], 'rm', step['prior_id'])
            # Persist completion before dropping the obsolete physical ID from the record.
            step['status'] = 'complete'; self.save('operation', journal)
            resources = [r for r in self.record['resources'] if not (r['kind'] == step['kind'] and r['id'] == step['prior_id'])]
            self.save('record', {**self.record, 'resources': resources})
        if self.manifest['egress']['mode'] == 'proxy':
            kept=next((r for r in self.record['resources'] if r['role']=='egress'),None)
            legacy=bool(kept and any(v.get('Destination')=='/etc/squid/squid.conf'
                for v in self.docker.inspect('container',[kept['id']])[0]['Mounts']))
            text=legacy_squid_policy(self.manifest) if legacy else squid_policy(self.manifest)
            policy = self.directory / 'squid.conf'
            if policy.exists():
                state.check_path(policy, self.roots)
                allowed = {squid_policy(self.manifest),legacy_squid_policy(self.manifest)}
                source = journal.get('source_manifest', self.manifest)
                if source['egress']['mode'] == 'proxy': allowed.update((squid_policy(source),legacy_squid_policy(source)))
                require(source['egress']['mode'] == 'none' or policy.read_text() in allowed, 'proxy policy mismatch')
            if not policy.exists() or policy.read_text() != text:
                atomic(policy, text)
            from fenced_reconcile import prepare
            prepare(self,self.manifest,publish=True)
        # Reconcile only exact journaled creations; unexpected labelled objects still block.
        for step in journal['steps']:
            if step['action'] != 'create': continue
            resource = next(r for r in desired if r['role'] == step['role'])
            raw = self.docker.scan()
            self.guard_create(raw, desired, journal)
            existing = next((r for r in raw if (r['kind'], r['name']) == (step['kind'], step['name'])), None)
            if existing:
                labels = existing['labels']
                require(labels.get(observer.PREFIX + 'environment-id') == self.record['environment_id'] and
                        labels.get(observer.PREFIX + 'role') == step['role'] and
                        labels.get(observer.PREFIX + 'creation-id') == step['creation_id'], 'journal creation identity mismatch')
                require(not step['result_id'] or step['result_id'] ==
                        (labels.get(observer.PREFIX + 'volume-id') if step['kind'] == 'volume' else existing['docker_id']), 'physical identity changed')
            else:
                require(step['status'] != 'complete', 'completed resource disappeared; recovery required')
                self.make_resource(resource, step['creation_id'])
            inspected = self.docker.inspect(step['kind'], [step['name']])[0]
            if step['role'] == 'egress':
                networks = set(inspected['NetworkSettings']['Networks'])
                internal, upstream = self.resource('internal')['name'], self.resource('upstream')['name']
                require(upstream in networks and networks <= {internal, upstream}, 'unexpected proxy network attachment')
                if internal not in networks:
                    require(step['status'] == 'pending', 'completed proxy attachment changed')
                    self.docker.call('network', 'connect', '--alias', 'fenced-proxy', internal, step['name'])
                    inspected = self.docker.inspect(step['kind'], [step['name']])[0]
            labels = inspected.get('Labels', {}) if step['kind'] != 'container' else inspected['Config']['Labels']
            require(labels.get(observer.PREFIX + 'environment-id') == self.record['environment_id'] and
                    labels.get(observer.PREFIX + 'role') == step['role'] and
                    labels.get(observer.PREFIX + 'creation-id') == step['creation_id'], 'creation identity changed before recording')
            step['result_id'] = self.record_resource(resource, inspected)
            step['status'] = 'complete'; self.save('operation', journal)
        self.observation(permit_pending=True)
        self.check_config()
        for key in self.manifest['capabilities']: self.adapters[key].ensure(credentials)
        if journal.get('home_setup'): fenced_home_setup.prepare(self,journal['home_setup'])
        retained = dict(self.record.get('retained_capabilities', {}))
        retained.update({k:v for k,v in journal.get('source_manifest', self.manifest)['capabilities'].items()
                         if k not in self.manifest['capabilities']})
        retained = {k:v for k,v in retained.items() if k not in self.manifest['capabilities']}
        self.save('record', {**self.record, 'manifest': self.manifest, 'retained_capabilities': retained})
        (self.directory / 'operation.json').unlink()
        parent_fd = os.open(self.directory, os.O_RDONLY)
        try: os.fsync(parent_fd)
        finally: os.close(parent_fd)
        self.snapshot['operation'] = None
        return {'name': self.name, 'created': True}

    def guard_create(self, raw, desired, journal):
        """Reject every unrelated/conflicting object before resuming any side effect."""
        targets = {(r['kind'], r['name']): r for r in desired}
        recorded = {(r['kind'], r['name']): r for r in self.record['resources']}
        steps = {(r['kind'], r['name']): r for r in journal['steps'] if r['action'] == 'create'}
        removals = {(r['kind'], r['name']): r for r in journal['steps'] if r['action'] == 'remove'}
        actual = {(r['kind'], r['name']): r for r in raw}
        for key, saved in recorded.items():
            if key in removals and saved['id'] == removals[key]['prior_id']:
                obj = actual.get(key)
                if obj is None: continue
                if obj['docker_id'] != saved['id']:
                    require(removals[key]['status'] == 'complete' and key in steps and
                            obj['labels'].get(observer.PREFIX + 'creation-id') == steps[key]['creation_id'] and
                            obj['labels'].get(observer.PREFIX + 'environment-id') == self.record['environment_id'] and
                            obj['labels'].get(observer.PREFIX + 'role') == steps[key]['role'],
                            'replacement at journal removal target')
                    continue
            require(key in actual, 'recorded resource disappeared; explicit recovery required')
            obj = actual[key]; labels = obj['labels']
            rid = labels.get(observer.PREFIX + 'volume-id') if saved['kind'] == 'volume' else obj['docker_id']
            require(rid == saved['id'] and labels.get(observer.PREFIX + 'environment-id') == self.record['environment_id'] and
                    labels.get(observer.PREFIX + 'role') == saved['role'], 'recorded ownership/physical identity changed')
        for key, obj in actual.items():
            labels = obj['labels']
            owned = labels.get(observer.PREFIX + 'environment-id') == self.record['environment_id']
            if key not in targets and key not in removals and not owned: continue
            if key in recorded:
                # Record validation above includes removal/replacement recovery.
                continue
            if key in removals and obj['docker_id'] == removals[key]['prior_id']:
                raise Conflict('removed resource reappeared outside the record')
            if key in steps:
                step = steps[key]
                require(owned and labels.get(observer.PREFIX + 'role') == step['role'] and
                        labels.get(observer.PREFIX + 'creation-id') == step['creation_id'], 'unowned journal target; refusing adoption')
            elif owned and labels.get(observer.PREFIX + 'role') == 'session' and obj['kind'] == 'container':
                session = labels.get(observer.PREFIX + 'session-id')
                try: expected = m.resource_name(self.name, 'session', session)
                except (ValueError, TypeError, AttributeError): expected = None
                require(session and obj['name'] == expected, 'invalid session identity')
            else: raise Conflict('unexpected environment resource or foreign name occupant')

    def make_resource(self, resource, creation):
        kind, role, name = resource['kind'], resource['role'], resource['name']
        labels = self.labels(role, creation=creation)
        if kind == 'network':
            fixed = [getattr(self.adapters[key], 'fixed_network_options', lambda role: [])(role) for key in self.manifest['capabilities']]
            fixed = [v for v in fixed if v]
            require(len(fixed) <= 1, 'conflicting capability network reservations')
            options = fixed[0] if fixed else [v for key in self.manifest['capabilities'] for v in self.adapters[key].network_options(role)]
            self.docker.call('network', 'create', '--driver', 'bridge', *(['--internal'] if role == 'internal' else []), *options, *labels, name)
        elif kind == 'volume': self.docker.call('volume', 'create', *labels, name)
        elif role in self.adapters: self.adapters[role].make_resource(resource, labels)
        else:
            self.docker.call('container', 'create', '--name', name, *labels, *CONTAINER_LOG_ARGS,
                             '--network', self.resource('upstream')['name'], '--security-opt', 'no-new-privileges',
                             '--read-only', '--user', 'proxy', '--cap-drop', 'ALL',
                             '--tmpfs', '/var/log/squid:rw,mode=1777', '--tmpfs', '/var/spool/squid:rw,mode=1777',
                             '--tmpfs', '/run:rw,mode=1777',
                             '--mount', f'type=bind,src={self.directory / "egress-policies"},dst=/etc/fenced-egress,readonly',
                             '--entrypoint','squid',self.images['egress'],'-N','-f','/etc/fenced-egress/squid.conf')

    def ephemeral(self, script, *, root=False, network=None, volumes=False, readonly_volumes=False):
        uid = str(uuid.uuid4()); name = m.resource_name(self.name, 'session', uid)
        args = ['container', 'create', '--name', name, *self.labels('session', session=uid),
                '--network', network or 'none', '--read-only', '--cap-drop', 'ALL', '--security-opt', 'no-new-privileges',
                '--tmpfs', '/tmp:rw,mode=1777', '--tmpfs', '/run:rw', '--user', '0' if root else f'{os.getuid()}:{os.getgid()}']
        if root: args += ['--cap-add', 'CHOWN']
        if volumes:
            for role, destination in (('agenthome', '/home/agent'), ('gomodcache', '/go/pkg/mod')):
                args += ['--mount', f'type=volume,src={self.resource(role)["name"]},dst={destination},volume-nocopy' + (',readonly' if readonly_volumes else '')]
        cid = self.docker.call(*args, '--entrypoint', '/bin/sh', self.images['agent'], '-ec', script)
        try:
            output = self.docker.call('container', 'start', '--attach', cid)
            exit_code = self.docker.inspect('container', [cid])[0]['State']['ExitCode']
            require(exit_code == 0, 'readiness/volume initialization probe failed')
            return output
        finally:
            self.docker.call('container', 'rm', '--force', cid)

    def on_demand(self, key):
        return self.manifest['capabilities'].get(key, {}).get('start') == 'on-demand'

    def ready(self, initialize=False):
        self.check_config()
        for key in self.manifest['capabilities']:
            if not self.on_demand(key):
                if initialize: getattr(self.adapters[key], 'initialize_service', lambda: None)()
                self.adapters[key].ready()
        if self.manifest['egress']['mode'] == 'proxy':
            proxy = self.resource('egress')
            raw = self.docker.inspect('container', [proxy['name']])[0]
            require(raw['State']['Running'], 'proxy is not running')
            # Check actual agent path and a guaranteed denied target without external access.
            self.ephemeral("command -v curl >/dev/null; for attempt in 1 2 3 4 5 6 7 8 9 10; do code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 2 -x http://fenced-proxy:3128 http://denied.invalid) || true; if [ \"$code\" = 403 ]; then exit 0; fi; sleep 1; done; exit 1",
                           network=self.resource('internal')['name'])

    def import_home(self, source):
        import fenced_home_import
        return fenced_home_import.run(self, source)

    def start(self):
        import fenced_home_import
        pending = fenced_home_import.journal(self.directory, self.roots, self.record)
        require(not pending or pending['phase'] == 'complete', 'home import pending; resume import-home first')
        require(self.record is not None, 'environment absent; run create first')
        require(not self.snapshot['operation'], 'pending operation; resume it before start')
        import fenced_home_setup
        fenced_home_setup.admit(self)
        self.marker(False)
        self.preflight()
        observed, sessions, plan = self.observation()
        require(m.resource_manifest(self.record['manifest']) == m.resource_manifest(self.manifest), 'manifest changed; reconcile with create before start')
        expected = {(r['kind'], r['name']) for r in m.desired(self.name, self.manifest)}
        require(expected <= {(r['kind'], r['name']) for r in observed['resources']}, 'environment incomplete or retained; run create/recovery first')
        self.check_config()
        if self.manifest['egress']['mode']=='proxy':
            projection.upgrade(self.directory/'egress-policies', squid_policy(self.manifest), self.roots)
        for key in self.manifest['capabilities']:
            self.adapters[key].attach()
            if not self.on_demand(key): getattr(self.adapters[key], 'validate_start', lambda: None)()
        # Initialize only empty newly created private volumes; never recursively chown data.
        tokens = [(path, self.record['environment_id'] if self.manifest['storage'][role] == 'private'
                   else self.pools[self.manifest['storage'][role][7:]]['pool_id'])
                  for role, path in (('agenthome', '/home/agent'), ('gomodcache', '/go/pkg/mod'))]
        script = 'set -eu; ' + '; '.join(
            f'if [ -e {v}/.fenced-owner ]; then test "$(cat {v}/.fenced-owner)" = {token}; '
            f'else test -z "$(ls -A {v})"; printf %s {token} > {v}/.fenced-owner; '
            f'chown {os.getuid()}:{os.getgid()} {v}; fi' for v, token in tokens)
        self.ephemeral(script, root=True, volumes=True)
        self.verify_image_tools()
        for r in observed['resources']:
            if r['kind'] == 'container' and r['status'] != 'running' and not self.on_demand(r['role']):
                self.docker.call('container', 'start', r['id'])
        self.ready(initialize=True)
        self.marker(True)
        return {'name': self.name, 'started': True}

    def verify_image_tools(self):
        declared = set()
        for key in self.manifest['capabilities']:
            adapter = self.adapters[key]
            getattr(adapter, 'verify_tools', lambda: None)()
            declared.update(getattr(adapter, 'declared_tools', lambda: [])())
        tools = ['bash', 'curl', 'tmux'] + [t for t in self.manifest['image']['tools'] if t not in declared]
        require(all(re.fullmatch(r'[a-zA-Z0-9_.+-]+', tool) for tool in tools), 'unsupported tool declaration for base environment')
        self.ephemeral('; '.join('command -v ' + shlex.quote(tool) + ' >/dev/null' for tool in tools))

    def session_raw(self, cid):
        """A competing shell/stop may remove this exact session, never its replacement."""
        try:
            return self.docker.inspect('container', [cid])[0]
        except observer.InspectionError:
            if any(r['kind'] == 'container' and r['docker_id'] == cid for r in self.docker.scan()):
                raise
            return None

    def remove_session(self, cid):
        raw = self.session_raw(cid)
        try:
            self.docker.call('container', 'rm', cid)
        except observer.InspectionError:
            if self.session_raw(cid) is not None:
                raise
        if raw:
            labels = raw['Config']['Labels']
            sid = labels.get(observer.PREFIX + 'session-id')
            eid = labels.get(observer.PREFIX + 'environment-id')
            if sid and eid and labels.get(observer.PREFIX + 'role') == 'session' and raw['Name'].lstrip('/') == m.resource_name(self.name, 'session', sid):
                from fenced_guidance import remove
                remove(self, sid, eid)

    @contextmanager
    def applied(self):
        """Teardown follows the protected applied configuration, never desired edits."""
        desired, context, runtime = self.manifest, self.docker.context, self.runtime
        adapters, images = self.adapters, self.images.copy()
        try:
            if self.record:
                self.manifest = self.record['manifest']
                self.docker.context = self.manifest['runtime']['context']
                self.runtime = self.docker.runtime()
                rebuilt = capability_adapters(self)
                self.adapters = {key: (rebuilt[key] if desired['capabilities'].get(key) != self.manifest['capabilities'].get(key)
                                       else adapter) for key, adapter in adapters.items()}
            yield
        finally:
            self.manifest, self.docker.context, self.runtime = desired, context, runtime
            self.adapters, self.images = adapters, images

    def end_operation(self):
        state.check_path(self.directory / 'operation.json', self.roots)
        (self.directory / 'operation.json').unlink()
        parent = os.open(self.directory, os.O_RDONLY)
        try: os.fsync(parent)
        finally: os.close(parent)
        self.snapshot['operation'] = None

    def check_retained_networks(self, resources):
        networks = [r for r in resources if r['kind'] == 'network']
        if not networks: return
        raw = self.docker.inspect('network', [r['id'] for r in networks])
        require(not any(r.get('Containers') for r in raw), 'retained internal network still has endpoints; release them before retry')
        ids = [r['docker_id'] for r in self.docker.scan() if r['kind'] == 'container']
        for container in self.docker.inspect('container', ids):
            attachments = container['NetworkSettings']['Networks']
            require(not any(r['name'] in attachments or any(v.get('NetworkID') == r['id'] for v in attachments.values()) for r in networks),
                    'retained internal network has a container reference; release it before retry')

    def delete(self, sessions=False, purge=False):
        from fenced_reconcile import teardown_pending
        teardown_pending(self, sessions, 'delete')
        with self.applied():
            observed, active, plan = self.observation(permit_pending=True)
            self.require_sessions(active, sessions, 'delete')
            if not self.record: return {'name': self.name, 'state': 'absent'}
            if purge:
                from fenced_feedback import purge_check
                purge_check(self.directory)
            retained_roles = set().union(*(getattr(self.adapters[key], 'retained_roles', lambda: set())() for key in self.manifest['capabilities']))
            def keep(resource): return not purge and (resource['kind'] == 'volume' or resource['role'] in retained_roles)
            verb = 'purge' if purge else 'delete'
            journal = self.snapshot['operation']
            if journal:
                require(journal['verb'] == verb and journal['target_digest'] == state.manifest_digest(self.manifest),
                        'different operation pending; resume it before delete')
            else:
                present = {(r['kind'], r['name']) for r in observed['resources']}
                require(all((r['kind'], r['name']) in present for r in self.record['resources']),
                        'missing recorded resource without deletion intent; recovery assessment required')
                if not purge and all(r['kind'] == 'volume' for r in self.record['resources']) and not active:
                    return {'name': self.name, 'state': 'retained', 'environment_id': self.record['environment_id']}
                journal = {'version': 1, 'environment_id': self.record['environment_id'], 'operation_id': str(uuid.uuid4()),
                           'verb': verb, 'target_manifest': self.manifest, 'target_digest': state.manifest_digest(self.manifest),
                           'phase': 'pending', 'steps': [dict(action='retain' if keep(r) else 'remove',
                             role=r['role'], kind=r['kind'], name=r['name'], creation_id=None, prior_id=r['id'],
                             result_id=None, status='pending') for r in sorted(self.record['resources'], key=lambda r: {'container': 0, 'network': 1, 'volume': 2}[r['kind']])]}
                self.save('operation', journal)
            # Journaled absence is legal only for the precise recorded removal target.
            self.verify_delete(journal)
            self._stop(sessions, missing_ok={r['name'] for r in journal['steps'] if r['action'] == 'remove'},
                       release='retirement_record' not in journal)
            _, remaining, _ = self.observation(permit_pending=True)
            for session in remaining:
                require(not session['active'], 'session remains active; refusing delete')
                self.remove_session(session['id'])
            if purge: purge_check(self.directory)
            for step in journal['steps']:
                observed = self.verify_delete(journal)
                found = next((r for r in observed['resources'] if r['kind'] == step['kind'] and r['name'] == step['name']), None)
                if step['action'] == 'remove' and found:
                    require(step['status'] != 'complete', 'removed resource reappeared; recovery required')
                    # No force: unexpected network endpoints/container state make Docker refuse.
                    self.docker.call(step['kind'], 'rm', step['name'] if step['kind'] == 'volume' else found['id'])
                    after = self.verify_delete(journal)
                    require(not any(r['kind'] == step['kind'] and r['name'] == step['name'] for r in after['resources']),
                            'resource removal not confirmed')
                step['status'] = 'complete'; self.save('operation', journal)
            self.verify_delete(journal)
            if purge: return self.finish_purge(journal)
            self.check_retained_networks([r for r in self.record['resources'] if keep(r)])
            self.save('record', {**self.record, 'resources': [r for r in self.record['resources'] if keep(r)]})
            self.end_operation()
            return {'name': self.name, 'state': 'retained', 'environment_id': self.record['environment_id']}

    def finish_purge(self, journal):
        observed, sessions, _ = self.observation(permit_pending=True)
        require(not sessions and not any(r['owner'] == 'environment' for r in observed['resources']),
                'private resources remain; UUID cannot be retired')
        identity = self.record['environment_id']
        if 'retirement_record' not in journal:
            journal['retirement_record'] = json.loads(json.dumps(self.record))
            self.save('operation', journal)
        for adapter in self.adapters.values():
            getattr(adapter, 'retire', lambda: None)()
        from fenced_feedback import purge as purge_feedback
        purge_feedback(self.directory)
        from fenced_guidance import cleanup
        cleanup(self, identity)
        import fenced_home_setup
        fenced_home_setup.purge(self)
        policy_dir=self.directory/'egress-policies'
        projection.inventory(policy_dir,self.roots)
        if policy_dir.exists():
            import shutil
            shutil.rmtree(policy_dir)
        for filename in ('squid.conf', 'home-import.json', 'home-setup.json', 'record.json', 'runtime.json'):
            path = self.directory / filename
            state.check_path(path, self.roots)
            if path.exists(): path.unlink()
        self.end_operation()  # Last durable evidence disappears only after all metadata.
        self.snapshot['record'] = self.snapshot['runtime'] = None
        return {'name': self.name, 'state': 'absent', 'retired_environment_id': identity}

    def verify_delete(self, journal):
        observed, sessions, plan = self.observation(permit_pending=True)
        actual = {(r['kind'], r['name']): r for r in observed['resources']}
        steps = {(r['kind'], r['name']): r for r in journal['steps']}
        for saved in self.record['resources']:
            key = (saved['kind'], saved['name']); step = steps.get(key)
            require(step and step['prior_id'] == saved['id'], 'deletion intent does not match recorded identity')
            if key not in actual:
                require(step['action'] == 'remove', 'retained data missing; recovery required')
        for key, step in steps.items():
            if key in actual:
                require(actual[key]['id'] == step['prior_id'] and not (step['action'] == 'remove' and step['status'] == 'complete'),
                        'deletion target identity changed or reappeared')
        return observed

    def require_sessions(self, sessions, allowed, action):
        active = [r for r in sessions if r['active']]
        require(not active or allowed, 'active sessions: ' + ', '.join(r['name'] for r in active) +
                f'; exit them or run fenced {action} --env {self.name} --sessions (terminates agents/tmux)')

    def stop_sessions(self, active):
        session_results = []
        for r in active:
            try:
                if r['status'] == 'paused': self.docker.call('container', 'unpause', r['id'])
                self.docker.call('container', 'stop', '--time', '30', r['id'])
            except observer.InspectionError:
                if self.session_raw(r['id']) is not None: raise
            raw = self.session_raw(r['id'])
            require(raw is None or not raw['State']['Running'], 'session failed to stop; services preserved')
            session_results.append({'name': r['name'], 'exit_code': raw['State']['ExitCode'] if raw else None, 'grace_seconds': 30})
            if raw is not None: self.remove_session(r['id'])
        return session_results

    def stop(self, sessions=False):
        from fenced_reconcile import teardown_pending
        teardown_pending(self, sessions, 'stop')
        with self.applied(): return self._stop(sessions)

    def _stop(self, sessions=False, missing_ok=(), release=True):
        if not self.record:
            self.observation(); return {'name': self.name, 'stopped': True}
        observed, active, plan = self.observation(permit_pending=True)
        active = [r for r in active if r['active']]
        self.require_sessions(active, sessions, 'stop')
        self.marker(False)
        session_results = self.stop_sessions(active)
        for r in reversed(observed['resources']):
            if r['kind'] == 'container' and r['status'] == 'running': self.docker.call('container', 'stop', '--time', '30', r['id'])
        keys = set(self.record['manifest']['capabilities'])
        if self.snapshot['operation']:
            keys.update(self.snapshot['operation']['target_manifest']['capabilities'])
        if not release or not any(r['role'] == 'internal' for r in self.record['resources']): keys = set()
        for key in keys:
            require(key in self.adapters, 'missing adapter for capability stop')
            self.adapters[key].detach()
        found = {(r['kind'], r['name']) for r in observed['resources']}
        missing = [r['name'] for r in self.record['resources'] if (r['kind'], r['name']) not in found and r['name'] not in missing_ok]
        require(not missing, 'verified survivors stopped; missing recorded resources still require recovery: ' + ', '.join(missing))
        from fenced_guidance import cleanup
        cleanup(self, self.record['environment_id'])
        return {'name': self.name, 'stopped': True, 'sessions': session_results}

    def service(self, action, key=None):
        require(self.record is not None, 'environment absent; run create first')
        require(not self.snapshot['operation'], 'pending operation; resume recovery first')
        self.preflight()
        observed, sessions, plan = self.observation()
        require(m.resource_manifest(self.record['manifest']) == m.resource_manifest(self.manifest), 'manifest changed; reconcile with create first')
        self.check_config()
        keys = [k for k,c in self.manifest['capabilities'].items() if c['mode'] == 'managed']
        require(key is None or key in keys, 'unknown managed service: ' + str(key))
        if action != 'status':
            require(key is not None, 'select a managed service')
            if action == 'start':
                require(self.snapshot['runtime'] and self.snapshot['runtime']['started'], 'environment is not started; run fenced start first')
            r = next((r for r in observed['resources'] if r['role'] == key and r['kind'] == 'container'), None)
            require(r is not None, 'service resource missing; run create/recovery first')
            if action == 'init':
                require(r['status']=='running', 'service is stopped; start it explicitly first')
                require(hasattr(self.adapters[key], 'initialize_service'), 'service has no initialization hook')
                self.adapters[key].initialize_service(); self.adapters[key].ready()
                return {'name':self.name,'service':key,'status':'initialized'}
            if action == 'stop':
                if r['status'] == 'running': self.docker.call('container', 'stop', '--time', '10', r['id'])
                return {'name': self.name, 'service': key, 'status': 'stopped'}
            self.adapters[key].attach()
            getattr(self.adapters[key], 'validate_start', lambda: None)()
            if r['status'] != 'running': self.docker.call('container', 'start', r['id'])
            try:
                getattr(self.adapters[key], 'initialize_service', lambda: None)()
                self.adapters[key].ready()
            except (Conflict, m.Error) as exc:
                raise observer.InspectionError(key + ': readiness failed; inspect service logs') from exc
            return {'name': self.name, 'service': key, 'status': 'ready'}
        result = []
        for k in ([key] if key else keys):
            r = next((r for r in observed['resources'] if r['role'] == k and r['kind'] == 'container'), None)
            status = 'missing' if r is None else r['status']
            if status == 'running':
                try: getattr(self.adapters[k], 'ready_once', self.adapters[k].ready)(); status = 'ready'
                except (Conflict, observer.InspectionError, m.Error): status = 'unhealthy'
            result.append({'service': k, 'status': status, 'start': 'on-demand' if self.on_demand(k) else 'with-environment'})
        return {'name': self.name, 'services': result}

    def session_path(self, directory):
        # Read the resolved image, not the operator's PATH or a prior home.
        config = self.docker.run('image', 'inspect', self.images['agent'])[0]['Config']
        values = [entry[5:] for entry in (config.get('Env') or []) if entry.startswith('PATH=')]
        # Docker supplies this default for Linux images without their own PATH.
        image_path = values[-1] if values else '/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin'
        require(isinstance(image_path, str) and image_path and '\n' not in image_path and '\x00' not in image_path,
                'image PATH must be a nonempty single line')
        local = '/home/agent/.local/bin'
        path = ':'.join([local] + [part for part in image_path.split(':') if part != local])
        profile = directory / 'session-path.sh'
        atomic(profile, '# Fenced session image toolchain PATH; generated, read-only.\nexport PATH=' + shlex.quote(path) + '\n')
        return path, profile

    def session_host(self, uid):
        alias = 'session-' + uuid.UUID(uid).hex
        network = self.resource('internal')['name']
        ids = [r['docker_id'] for r in self.docker.scan() if r['kind'] == 'container']
        for raw in self.docker.inspect('container', ids) if ids else []:
            endpoint = raw['NetworkSettings']['Networks'].get(network)
            if endpoint is not None:
                require(alias not in (endpoint.get('Aliases') or []) and
                        alias != raw['Name'].lstrip('/'), 'session network alias collision')
        return alias

    def session(self, story=None, command=None, required_services=(), *, defer_start=False):
        require(self.record is not None, 'environment absent; run create first')
        root = Path(self.manifest['workspace']['root'])
        writes = [root / w for w in self.manifest['workspace']['writable']]
        selected = root
        if story:
            # Tab completion may append separators to a bare story name. Keep
            # explicit path forms (including ./, ../ and /) on their existing path.
            name = story.rstrip('/')
            bare = bool(name) and '/' not in name and name not in ('.', '..')
            candidate = root / 'stories' / name if bare else (root / 'stories' / story if '/' not in story else Path(story))
            try:
                selected = candidate.resolve(strict=True)
            except FileNotFoundError as exc:
                diagnostic = Path(os.path.abspath(candidate))
                display = str(diagnostic.relative_to(root)) if m.within(diagnostic, root) else 'requested path outside workspace'
                raise m.Error('story not found: ' + display) from exc
            require(selected.is_dir() and root / 'stories' in selected.parents and
                    any(m.within(selected, w) for w in writes), 'story must be beneath stories and an allowed writable subtree')
            writes = [selected]
        import fenced_guidance as guidance
        prepared = guidance.assemble(self.manifest, ['/workspace/' + str(p.relative_to(root)) for p in writes],
                                     environment=self.name, story_path=selected if story else None)
        self.preflight()
        observed, sessions, plan = self.observation()
        require(m.resource_manifest(self.record['manifest']) == m.resource_manifest(self.manifest), 'manifest changed; reconcile before launching')
        expected = {(r['kind'], r['name']) for r in m.desired(self.name, self.manifest)}
        require(expected <= {(r['kind'], r['name']) for r in observed['resources']},
                'environment incomplete or retained; run create/recovery before shell')
        marker = self.snapshot['runtime']
        # The model falls back to optional-container status when there are no
        # automatic services. That alone must never trigger environment startup.
        automatic_stopped = plan['state'] == 'stopped' and any(
            r['kind'] == 'container' and not self.on_demand(r['role']) for r in observed['resources'])
        if not marker or not marker['started'] or automatic_stopped:
            self.start()
        else:
            try: self.ready()
            except (Conflict, observer.InspectionError, state.Busy, m.Error, OSError, ValueError):
                self.marker(False)
                raise
        for key in required_services:
            require(key in self.manifest['capabilities'] and self.manifest['capabilities'][key]['mode'] == 'managed', 'unknown managed service: ' + key)
            try: getattr(self.adapters[key], 'ready_once', self.adapters[key].ready)()
            except (Conflict, observer.InspectionError, m.Error) as exc:
                raise Conflict(key + ': required service is not ready; on the host run fenced service start --env ' + self.name + ' ' + key) from exc
        optional = []
        for key in self.manifest['capabilities']:
            if not self.on_demand(key): continue
            try:
                getattr(self.adapters[key], 'ready_once', self.adapters[key].ready)()
                health = 'ready'
            except (Conflict, observer.InspectionError, m.Error): health = 'stopped/unhealthy'
            optional.append(key + ': ' + health)
        if optional: print('Optional services: ' + '; '.join(optional) + '. Control them from the host with fenced service.', file=sys.stderr)
        guidance.cleanup(self, self.record['environment_id'])
        uid = str(uuid.uuid4()); name = m.resource_name(self.name, 'session', uid)
        session_host = self.session_host(uid)
        directory = guidance.bundle(self, uid, prepared)
        import fenced_home_layout as home_layout
        extra_mounts = home_layout.extra_mounts(self)
        home_layout.prepare(self, home_layout.layout(self, extra_mounts))
        session_path, profile = self.session_path(directory)
        from fenced_launch import write as launch_snapshot
        launch_digest = launch_snapshot(self, directory, uid, required_services, prepared, writes)
        args = ['container', 'create', '--name', name, *self.labels('session', session=uid), *CONTAINER_LOG_ARGS,
                '--label', observer.PREFIX + 'launch-digest=' + launch_digest, '--interactive', '--tty', '--user', f'{os.getuid()}:{os.getgid()}', '--read-only', '--cap-drop', 'ALL',
                '--security-opt', 'no-new-privileges', '--tmpfs', '/tmp:rw,mode=1777', '--tmpfs', '/run:rw',
                '--network', self.resource('internal')['name'], '--mount', f'type=bind,src={root},dst=/workspace,readonly',
                '--workdir', '/workspace/' + str(selected.relative_to(root)), '--env', 'HOME=/home/agent',
                '--env', 'PATH=' + session_path, '--mount', f'type=bind,src={profile},dst=/etc/profile.d/zz-fenced-path.sh,readonly',
                '--env', 'SHELL=/bin/bash', '--env', 'LANG=C.UTF-8', '--env', 'LC_CTYPE=C.UTF-8',
                '--env', 'TERM=xterm-256color', '--env', 'COLORTERM=truecolor',
                '--network-alias', session_host, '--env', 'FENCED_SESSION_HOST=' + session_host]
        if self.manifest.get('feedback') == 'outbox':
            from fenced_feedback import session_outbox
            outbox = session_outbox(self, uid, str(selected.relative_to(root)) if story else None)
            args += ['--mount', f'type=bind,src={outbox},dst=/outbox,bind-recursive=disabled']
        for folder in self.manifest.get('context', []):
            args += ['--mount', f'type=bind,src={folder["source"]},dst=/context/{folder["name"]},readonly,bind-recursive=disabled']
        for path in writes:
            require(',' not in str(path), 'workspace path cannot contain Docker mount separators')
            args += ['--mount', f'type=bind,src={path},dst=/workspace/{path.relative_to(root)}']
        for role, destination in (('agenthome', '/home/agent'), ('gomodcache', '/go/pkg/mod')):
            args += ['--mount', f'type=volume,src={self.resource(role)["name"]},dst={destination},volume-nocopy']
        if self.manifest['egress']['mode'] == 'proxy':
            for key in ('HTTP_PROXY', 'HTTPS_PROXY', 'http_proxy', 'https_proxy'):
                args += ['--env', key + '=http://fenced-proxy:3128']
            aliases = [alias for key in self.manifest['capabilities']
                       for alias in self.adapters[key].internal_aliases()]
            bypass = ','.join(dict.fromkeys(['localhost', '127.0.0.1', session_host, *aliases]))
            args += ['--env', 'NO_PROXY=' + bypass, '--env', 'no_proxy=' + bypass, '--env', 'NODE_USE_ENV_PROXY=1']
        for key in self.manifest['capabilities']:
            for variable in self.adapters[key].session_environment():
                # Proxy and session terminal policy belong to core, never to adapters. Filter
                # both cases (including bare Docker env names) before appending.
                if variable.split('=', 1)[0].upper() in (
                    'NO_PROXY', 'HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'NODE_USE_ENV_PROXY',
                    'HOME', 'PATH', 'SHELL', 'LANG', 'LC_CTYPE', 'TERM', 'COLORTERM', 'FENCED_SESSION_HOST',
                    'CODEX_HOME', 'CLAUDE_CONFIG_DIR', 'PI_CODING_AGENT_DIR',
                ):
                    continue
                args += ['--env', variable]
        for key, mount_args in extra_mounts:
            args += mount_args
        args += guidance.mounts(directory)
        script = command or 'if command -v tmux >/dev/null; then tmux new-session -A -s agent; fi; exec bash'
        identity = r'''
if ! getent passwd "$(id -u)" >/dev/null && [ -r /usr/local/lib/libnss_wrapper.so ]; then
  identity_dir=$(mktemp -d /tmp/agent-identity.XXXXXX) || exit 1
  cp /etc/passwd "$identity_dir/passwd" || exit 1
  cp /etc/group "$identity_dir/group" || exit 1
  printf 'agent-%s:x:%s:%s:Agent:%s:/bin/bash\n' "$(id -u)" "$(id -u)" "$(id -g)" "$HOME" >> "$identity_dir/passwd"
  if ! getent group "$(id -g)" >/dev/null; then
    printf 'agent-%s:x:%s:\n' "$(id -g)" "$(id -g)" >> "$identity_dir/group"
  fi
  export NSS_WRAPPER_PASSWD="$identity_dir/passwd" NSS_WRAPPER_GROUP="$identity_dir/group"
  export LD_PRELOAD=/usr/local/lib/libnss_wrapper.so
fi;
'''
        # No foreground network work, terminal output or wait for first installs.
        bootstrap = ('if [ -r /usr/local/libexec/fenced-agent-cli-home.py ]; then '
                     'python3 /usr/local/libexec/fenced-agent-cli-home.py bootstrap '
                     '</dev/null >/dev/null 2>&1 & fi; ')
        cid = self.docker.call(*args, '--entrypoint', '/bin/bash', self.images['agent'], '-lc', identity + bootstrap + ''.join(getattr(self.adapters[key], 'session_setup', lambda: '')() for key in self.manifest['capabilities']) + script)
        if not defer_start:
            self.docker.call('container', 'start', cid)
        return {'name': name, 'id': cid, 'session_id': uid}
