"""Single-node managed FoundationDB; external routing deliberately unsupported."""
import ipaddress
import json
import re
import shlex
import time
import uuid

from fenced_container_logs import ARGS as CONTAINER_LOG_ARGS
import fenced_model as m
import fenced_state as state
from fenced_environment import atomic, require

KEY = 'foundationdb'
DATA = '/var/fdb/data'
CLIENT = '/tmp/fenced-foundationdb.cluster'


def canonical_connection(text):
    require(isinstance(text,str) and len(text.encode())<=4096, 'invalid FoundationDB cluster file')
    lines=[line.strip() for line in text.splitlines() if line.strip() and not line.lstrip().startswith('#')]
    require(len(lines)==1 and re.fullmatch(r'[A-Za-z0-9_]+:[A-Za-z0-9]+@(?:foundationdb|[0-9.]+):4500',lines[0]),
            'invalid FoundationDB cluster connection')
    host=lines[0].split('@')[1].split(':')[0]
    if host!='foundationdb': ipaddress.IPv4Address(host)
    return lines[0]


class Adapter:
    def __init__(self, environment):
        self.env = environment
        self.path = environment.directory / 'foundationdb.json'
        self.tools_verified = False

    def config(self): return self.env.manifest['capabilities'][KEY]

    def identity(self, required=True):
        value = state.read_json(self.path, self.env.roots)
        if value is None:
            require(not required, 'FoundationDB identity missing; resume create')
            return None
        common=('version', 'environment_id', 'volume_id', 'cluster_id', 'initialized', 'initialization_attempted', 'server_version')
        require(type(value.get('version')) is int and value['version'] in (1,2), 'unsupported FoundationDB identity version')
        m.fields(value, common + (('subnet','address') if value['version']==1 else ('coordinator',)))
        require(self.env.record and value['environment_id'] == self.env.record['environment_id'], 'FoundationDB identity mismatch')
        m.identifier(value['volume_id']); m.identifier(value['cluster_id'])
        require(type(value['initialized']) is bool and type(value['initialization_attempted']) is bool,
                'invalid FoundationDB initialization state')
        if value['version']==1:
            subnet = ipaddress.IPv4Network(value['subnet']); address = ipaddress.IPv4Address(value['address'])
            require(address in subnet and address not in (subnet.network_address, subnet.broadcast_address),
                    'invalid FoundationDB address')
        else: require(value['coordinator']=='foundationdb:4500', 'invalid FoundationDB hostname coordinator')
        return value

    def preflight(self):
        config = self.config()
        require(config['mode'] == 'managed', 'external FoundationDB routing is deferred; no direct access is enabled')
        require(config['version'].startswith('7.3.'), 'managed FoundationDB currently supports version-aligned 7.3.x images')
        previous = self.identity(False)
        require(previous is not None or not self.env.record or not any(r['role'] == KEY + '-data' for r in self.env.record['resources']),
                'FoundationDB data exists without protected identity; recovery required')
        if previous: require(previous['server_version'] == config['version'], 'FoundationDB version change requires explicit database migration')
        self.env.images[KEY] = self.env.docker.image(config['image'])

    def replacement_roles(self):
        if not self.env.record: return set()
        old = self.env.record['manifest']['capabilities'].get(KEY)
        roles = {KEY} if old and old != self.config() else set()
        return roles

    def external(self): return any(c['mode'] == 'external' for c in self.env.manifest['capabilities'].values())
    def network_options(self, role): return []

    def reserve(self):
        value = self.identity(False)
        if value: return value
        saved = next((r for r in self.env.record['resources'] if r['role'] == KEY + '-data'), None)
        require(saved is None, 'existing FoundationDB data without protected identity; recovery required')
        step = next(s for s in self.env.snapshot['operation']['steps'] if s['role'] == KEY + '-data' and s['action'] == 'create')
        value = dict(version=2, environment_id=self.env.record['environment_id'], volume_id=step['creation_id'],
                     cluster_id=str(uuid.uuid4()), coordinator='foundationdb:4500', initialized=False,
                     initialization_attempted=False, server_version=self.config()['version'])
        atomic(self.path, value)
        return value

    def prepare_create(self):
        # Reserve cluster identity before its data volume can be recorded. A crash
        # between volume creation and server creation must never orphan identity.
        self.reserve()

    def fixed_network_options(self, role):
        if role != 'internal': return []
        value = self.reserve()
        if value['version']==2:return []
        subnet = ipaddress.ip_network(value['subnet'])
        networks = self.env.docker.inspect('network', [r['docker_id'] for r in self.env.docker.scan() if r['kind'] == 'network'])
        require(not any(subnet.overlaps(ipaddress.ip_network(c['Subnet'])) for n in networks
                        for c in (n.get('IPAM', {}).get('Config') or []) if c.get('Subnet') and ':' not in c['Subnet']),
                'retained FoundationDB subnet occupied; do not move existing database identity')
        return ['--subnet', str(subnet)]

    def connection(self):
        v = self.identity()
        coordinator=v['address']+':4500' if v['version']==1 else v['coordinator']
        return canonical_connection('fenced_' + v['environment_id'].replace('-', '') + ':' + v['cluster_id'].replace('-', '') + '@' + coordinator)

    def startup(self):
        v = self.identity(); connection = shlex.quote(self.connection()); version = shlex.quote('(v' + v['server_version'] + ')')
        check='test "$(cat fdb.cluster)" = '+connection
        if v['version']==2:
            check="test \"$(wc -c < fdb.cluster)\" -le 4096\n" + "test \"$(LC_ALL=C awk '{ sub(/^[ \\t\\r]+/, \"\"); sub(/[ \\t\\r]+$/, \"\"); if ($0 != \"\" && $0 !~ /^#/) print }' fdb.cluster)\" = "+connection
        # Atomic cluster file publication is restartable only before any database
        # files exist. A missing file on initialized data never means a new cluster.
        return f'''set -eu
fdbserver --version | grep -F {version} >/dev/null
fdbcli --version | grep -F {version} >/dev/null
cd {DATA}
if [ ! -f fdb.cluster ]; then
  test ! -e db
  test -z "$(ls -A | grep -v '^.fdb.cluster.tmp$')"
  printf '%s\\n' {connection} > .fdb.cluster.tmp
  sync; mv .fdb.cluster.tmp fdb.cluster; sync
fi
{check}
mkdir -p db
exec fdbserver -p {v['address'] if v['version']==1 else 'auto'}:4500 -l 0.0.0.0:4500 -C {DATA}/fdb.cluster -d {DATA}/db -L /tmp --logsize 5MiB --maxlogssize 20MiB --memory 1GiB --cache-memory 128MiB
'''

    def make_resource(self, resource, labels):
        value=self.reserve()
        self.env.docker.call('container', 'create', '--name', resource['name'], *labels, *CONTAINER_LOG_ARGS,
            '--network', self.env.resource('internal')['name'], *(['--ip',value['address']] if value['version']==1 else []), '--network-alias', 'foundationdb',
            '--read-only', '--user', '0', '--cap-drop', 'ALL', '--security-opt', 'no-new-privileges',
            '--tmpfs', '/tmp:rw,mode=1777', '--mount', f'type=volume,src={self.env.resource(KEY + "-data")["name"]},dst={DATA},volume-nocopy',
            '--entrypoint', '/bin/sh', self.env.images[KEY], '-ec', self.startup())

    def check_config(self, raw):
        v = self.identity(); hc = raw['HostConfig']; network = self.env.resource('internal')['name']
        require(raw['Image'] == self.env.images[KEY] and not hc['Privileged'] and not hc.get('PortBindings') and
                not hc.get('Binds') and not hc.get('Devices') and not hc.get('CapAdd') and not hc.get('ExtraHosts') and
                hc.get('ReadonlyRootfs') and hc.get('CapDrop') == ['ALL'] and hc.get('Tmpfs') == {'/tmp':'rw,mode=1777'} and
                raw['Config'].get('User') == '0' and raw['Config'].get('Entrypoint') == ['/bin/sh'] and
                raw['Config'].get('Cmd') == ['-ec', self.startup()], 'FoundationDB service configuration changed')
        nets = raw['NetworkSettings']['Networks']
        require(set(nets) == {network}, 'FoundationDB network binding changed')
        pin=(nets[network].get('IPAMConfig') or {}).get('IPv4Address')
        require(pin == v['address'] if v['version']==1 else not pin, 'FoundationDB network address changed')
        mounts = [r for r in raw['Mounts'] if r.get('Type') != 'tmpfs']
        require(len(mounts) == 1 and mounts[0].get('Name') == self.env.resource(KEY + '-data')['name'] and
                mounts[0]['Destination'] == DATA and mounts[0]['RW'], 'FoundationDB data mount changed')
        require(self.env.resource(KEY + '-data')['id'] == v['volume_id'], 'FoundationDB data identity changed')
        if v['version']==1:
            network_raw = self.env.docker.inspect('network', [network])[0]
            require(any(c.get('Subnet') == v['subnet'] for c in network_raw['IPAM']['Config']), 'FoundationDB subnet changed')

    def ensure(self, credentials=None): self.identity()
    def attach(self): pass
    def detach(self): pass

    def declared_tools(self): return ['fdbcli:' + self.config()['version'], 'libfdb_c:' + self.config()['version']]

    def verify_tools(self):
        if self.tools_verified: return
        version = self.config()['version']
        code = ('import ctypes; l=ctypes.CDLL("libfdb_c.so"); '
                'l.fdb_select_api_version_impl.argtypes=[ctypes.c_int,ctypes.c_int]; '
                'assert l.fdb_select_api_version_impl(730,730)==0; '
                'l.fdb_get_client_version.restype=ctypes.c_char_p; '
                f'assert l.fdb_get_client_version().decode().split(",")[0]=={version!r}')
        self.env.ephemeral('fdbcli --version | grep -F ' + shlex.quote('(v' + version + ')') + ' >/dev/null; python3 -c ' + shlex.quote(code))

        self.tools_verified = True

    def internal_aliases(self): return ['foundationdb']

    def session_environment(self): return ['FDB_CLUSTER_FILE=' + CLIENT]
    def session_setup(self): return 'umask 077; printf \'%s\\n\' ' + shlex.quote(self.connection()) + ' > ' + CLIENT + ' || exit 1; export FDB_CLUSTER_FILE=' + CLIENT + '; '

    def cli(self, command):
        return self.env.ephemeral(self.session_setup() + 'fdbcli -C ' + CLIENT + ' --no-status --timeout 30 --exec ' + shlex.quote(command) + (' || true' if command == 'status json' else ''), network=self.env.resource('internal')['name'])

    def status(self):
        try:
            value = json.loads(self.cli('status json'))
            require(type(value) is dict and type(value.get('client')) is dict and type(value.get('cluster', {})) is dict, 'invalid FoundationDB status object')
            return value
        except (ValueError, TypeError) as exc: raise m.Error('FoundationDB returned invalid status JSON') from exc

    def initialize(self):
        # Only the reserved new volume/cluster may enter this path. Admission is
        # closed until initialized=True is durably saved. Native `configure new`
        # refuses an already configured DB; never fall back to configure/force.
        command = 'fdbcli -C ' + CLIENT + ' --no-status --timeout 30 --exec ' + shlex.quote('configure new single ssd')
        exists = "ERROR: Database already exists! To change configuration, don't say `new'"
        self.env.ephemeral(self.session_setup() + 'if ' + command + ' >/tmp/fenced-fdb-init-output 2>&1; then :; else '
                           + 'test "$(cat /tmp/fenced-fdb-init-output)" = ' + shlex.quote(exists) + '; fi',
                           network=self.env.resource('internal')['name'])

    def ready_once(self):
        """Admission/status probe only: never initializes or journals a database."""
        v = self.identity()
        require(v['initialized'], 'FoundationDB is not initialized; start it from the host')
        raw = self.env.docker.inspect('container', [self.env.resource(KEY)['id']])[0]
        require(raw['State']['Running'], 'FoundationDB is not running')
        status = self.status()
        processes = status.get('cluster', {}).get('processes', {})
        require(status.get('client', {}).get('database_status', {}).get('available') is True and
                processes and all(p.get('version') == v['server_version'] for p in processes.values()),
                'FoundationDB is not ready')

    def ready(self):
        self.verify_tools()
        v = self.identity()
        raw = self.env.docker.inspect('container', [self.env.resource(KEY)['id']])[0]
        require(raw['State']['Running'], 'FoundationDB is not running; inspect service logs')
        if not v['initialized']:
            already_available = False
            if v['initialization_attempted']:
                try: already_available = self.status().get('client', {}).get('database_status', {}).get('available') is True
                except m.Error: pass  # Still pending first admission; native new-only guard below.
            if not already_available:
                v['initialization_attempted'] = True; atomic(self.path, v)
                self.initialize()
        for attempt in range(4):
            try: status = self.status()
            except m.Error:
                if attempt == 3: raise
                time.sleep(1); continue
            cluster = status.get('cluster', {}); client = status.get('client', {})
            if client.get('database_status', {}).get('available') is True:
                processes = cluster.get('processes', {})
                require(processes and all(p.get('version') == v['server_version'] for p in processes.values()), 'FoundationDB server version mismatch')
                if not v['initialized']:
                    v['initialized'] = True; atomic(self.path, v)
                return
            if attempt < 3: time.sleep(1)
        require(False, 'FoundationDB readiness failed; recovery required; no session admitted')

    def retire(self):
        if self.identity(False): self.path.unlink()
