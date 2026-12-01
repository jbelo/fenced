"""Host-only gateway enrollment client; provider resources remain externally owned."""
import ipaddress
import json
import os
from pathlib import Path
import selectors
import subprocess
import time

import fenced_model as m
import fenced_state as state
import fenced_observe as observer
from fenced_environment import atomic, require, Conflict

ENDPOINT = 'http://agent-gateway:8080'
BINDING = ('version', 'environment_id', 'enrollment_id', 'instance_id', 'container_id',
           'internal_network_id', 'outbound_network_id', 'address', 'endpoint')


def invoke(executable, arguments):
    """Never capture credential prompts/input. Bound public stdout and runtime."""
    path = Path.home() / '.local/libexec' / executable
    m.protected(path, [])
    require(path.is_file() and os.access(path, os.X_OK), 'install gateway host helpers before create')
    try:
        process = subprocess.Popen([str(path), *arguments], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE)
    except OSError as exc:
        raise observer.InspectionError('gateway helper could not start') from exc
    output = bytearray()
    try:
        with selectors.DefaultSelector() as selector:
            selector.register(process.stdout, selectors.EVENT_READ)
            deadline = time.monotonic() + 300
            while True:
                left = deadline - time.monotonic()
                if left <= 0 or not selector.select(left):
                    raise observer.InspectionError('gateway helper timed out; retry create or inspect enrollment')
                chunk = os.read(process.stdout.fileno(), 65537 - len(output))
                if not chunk: break
                output.extend(chunk)
                require(len(output) <= 65536, 'gateway helper response too large')
        code = process.wait(timeout=max(1, deadline-time.monotonic()))
        if code == 4: raise state.Busy('gateway helper busy; retry')
        if code == 3: raise Conflict('gateway identity/configuration conflict; inspect enrollment')
        if code == 2: raise m.Error('gateway prerequisite missing or invalid; inspect helper diagnostics')
        if code: raise observer.InspectionError('gateway helper failed; inspect enrollment before retry')
        value = json.loads(output, object_pairs_hook=state._pairs,
                           parse_constant=lambda _: m.require(False, 'invalid gateway JSON constant'))
        require(type(value) is dict, 'invalid gateway helper response')
        return value
    except (json.JSONDecodeError, UnicodeError, subprocess.TimeoutExpired) as exc:
        raise observer.InspectionError('invalid or incomplete gateway helper response') from exc
    finally:
        if process.poll() is None: process.kill()
        process.wait()
        process.stdout.close()


class Adapter:
    def __init__(self, environment, runner=invoke):
        self.env = environment
        self.runner = runner
        self.path = environment.directory / 'gateway-binding.json'
        self.request_path = environment.directory / 'gateway-request.json'

    def preflight(self):
        if self.env.record and not any(r['role'] == 'internal' for r in self.env.record['resources']):
            previous = state.read_json(self.path, self.env.roots) or state.read_json(self.request_path, self.env.roots)
            require(previous is None, 'retained gateway enrollment pins the removed network; explicit gateway re-enrollment required before create (interface agreement pending)')
        require(self.env.manifest['capabilities']['gateway']['endpoint'] == ENDPOINT,
                'manifest gateway endpoint must be http://agent-gateway:8080')
        for name in ('agent-gateway-provision', 'agent-gateway-access'):
            path = Path.home() / '.local/libexec' / name
            require(path.is_file() and os.access(path, os.X_OK), 'install gateway host helpers before create/start')
            m.protected(path, self.env.roots)

    def network_options(self, role):
        if role != 'internal': return []
        # Docker rejects fixed-IP attachment to an automatically allocated subnet.
        ids = [r['docker_id'] for r in self.env.docker.scan() if r['kind'] == 'network']
        used = [ipaddress.ip_network(c['Subnet']) for raw in self.env.docker.inspect('network', ids)
                for c in (raw.get('IPAM', {}).get('Config') or []) if c.get('Subnet')]
        subnet = None
        for i in range(1, 255):
            candidate = ipaddress.ip_network(f'10.245.{i}.0/24')
            if not any(candidate.overlaps(other) for other in used if other.version == 4):
                subnet = str(candidate); break
        require(subnet, 'no non-overlapping gateway subnet available in 10.245.0.0/16')
        return ['--subnet', subnet]

    def retained_roles(self): return {'internal'}

    def replacement_roles(self):
        if self.env.record and 'gateway' not in self.env.record['manifest']['capabilities'] and not self.binding(required=False):
            # First enrollment of a base environment needs an explicit-IPAM internal
            # network. No binding exists yet; data volumes and environment UUID stay.
            return {'internal', 'egress'}
        return set()

    def binding(self, required=True):
        value = state.read_json(self.path, self.env.roots)
        if value is None:
            require(not required, 'gateway enrollment incomplete; retry create')
            return None
        self.validate(value)
        return value

    def validate(self, value):
        m.fields(value, BINDING)
        require(type(value['version']) is int and value['version'] == 1, 'unsupported gateway binding')
        for key in ('environment_id', 'enrollment_id', 'instance_id'): m.identifier(value[key])
        for key in ('container_id', 'internal_network_id', 'outbound_network_id'): m.string(value[key])
        require(value['environment_id'] == self.env.record['environment_id'] and
                value['internal_network_id'] == self.env.resource('internal')['id'] and
                value['endpoint'] == ENDPOINT, 'gateway binding identity mismatch; explicit re-enrollment required')
        require(str(ipaddress.IPv4Address(value['address'])) == value['address'], 'invalid gateway IPv4')

    def arguments(self, value):
        return ['--env', self.env.name, '--environment-id', self.env.record['environment_id'],
                '--enrollment-id', value['enrollment_id'], '--invoked-by-fenced']

    def ensure(self, credentials=None):
        old = self.binding(required=False)
        request = state.read_json(self.request_path, self.env.roots)
        fresh = request is None
        if request is None:
            require(old is None, 'gateway reservation missing; explicit operator repair required')
            network = self.env.docker.inspect('network', [self.env.resource('internal')['id']])[0]
            subnets = [ipaddress.ip_network(c['Subnet']) for c in network['IPAM']['Config'] if ':' not in c['Subnet']]
            require(len(subnets) == 1, 'gateway requires one IPv4 internal subnet')
            used = {c.get('IPv4Address', '').split('/')[0] for c in network.get('Containers', {}).values()}
            used.update(c.get('Gateway') for c in network['IPAM']['Config'])
            subnet = subnets[0]
            address = next((str(subnet[-i]) for i in range(2, min(subnet.num_addresses-1, 257)) if str(subnet[-i]) not in used), None)
            require(address, 'no free gateway IPv4 address in internal network')
            request = {'version': 1, 'environment_id': self.env.record['environment_id'],
                       'internal_network_id': self.env.resource('internal')['id'], 'address': address}
            atomic(self.request_path, request)
        m.fields(request, ('version', 'environment_id', 'internal_network_id', 'address'))
        require(type(request['version']) is int and request['version'] == 1 and
                request['environment_id'] == self.env.record['environment_id'] and
                request['internal_network_id'] == self.env.resource('internal')['id'], 'gateway request identity mismatch')
        ipaddress.IPv4Address(request['address'])
        args = ['ensure', '--env', self.env.name, '--environment-id', request['environment_id'],
                '--context', self.env.manifest['runtime']['context'], '--network-id', request['internal_network_id'],
                '--address', request['address'], '--invoked-by-fenced']
        choice = credentials or ('shared' if fresh else None)
        if choice: args += ['--credentials', choice]
        receipt = self.runner('agent-gateway-provision', args)
        m.fields(receipt, (*BINDING, 'credentials'))
        require(receipt['credentials'] in ('shared', 'dedicated') and (not choice or receipt['credentials'] == choice),
                'gateway credentials selection mismatch')
        binding = {k: receipt[k] for k in BINDING}
        self.validate(binding)
        require(binding['address'] == request['address'] and (old is None or old == binding),
                'gateway enrollment changed; explicit operator repair required')
        atomic(self.path, binding)
        self.inspect()

    def inspect(self, admission=False):
        binding = self.binding()
        value = self.runner('agent-gateway-access', ['inspect', *self.arguments(binding)])
        # Provider HOST-HELPERS.md: access returns binding fields plus status;
        # stopped gateways report attached=false even with configured membership.
        m.fields(value, (*BINDING, 'identity_match', 'attached', 'running', 'maintenance', 'conflicts'))
        require({k: value[k] for k in BINDING} == binding, 'gateway inspection binding mismatch')
        require(all(type(value[k]) is bool for k in ('identity_match','attached','running','maintenance')) and
                type(value['conflicts']) is list, 'invalid gateway inspection status')
        require(value['identity_match'] and not value['conflicts'], 'gateway identity conflict')
        if value['running'] or value['attached']:
            raw = self.env.docker.inspect('container', [binding['container_id']])[0]
            labels = raw['Config']['Labels']
            require(raw['State']['Running'] == value['running'] and raw['Id'] == binding['container_id'] and
                    labels.get('io.agent-gateway.instance-id') == binding['instance_id'] and
                    labels.get('io.agent-gateway.consumer-environment-id') == binding['environment_id'],
                    'gateway container labels/physical identity mismatch')
            networks = list(raw['NetworkSettings']['Networks'].values())
            expected = {binding['outbound_network_id']} | ({binding['internal_network_id']} if value['attached'] else set())
            require(len(networks) == len(expected) and {n['NetworkID'] for n in networks} == expected and
                    not raw['HostConfig'].get('PortBindings'), 'gateway topology changed')
            if value['attached']:
                internal = next(n for n in networks if n['NetworkID'] == binding['internal_network_id'])
                require(internal['IPAddress'] == binding['address'] and 'agent-gateway' in (internal.get('Aliases') or []),
                        'gateway address/alias changed')
        if admission:
            require(value['running'] and value['attached'] and not value['maintenance'],
                    'gateway unavailable or in maintenance; admission closed')
        return value

    def attach(self):
        value = self.inspect()
        require(value['running'] and not value['maintenance'], 'gateway unavailable or in maintenance; no automatic repair')
        self.runner('agent-gateway-access', ['attach', *self.arguments(self.binding())])
        self.inspect(admission=True)

    def detach(self):
        binding = self.binding()
        self.runner('agent-gateway-access', ['detach', *self.arguments(binding)])
        require(not self.inspect()['attached'], 'gateway attachment remains; stop incomplete')

    def retire(self):
        # Preserve provider references for explicit retirement; never delete provider data.
        identity = self.env.record['environment_id']
        for path in (self.path, self.request_path):
            value = state.read_json(path, self.env.roots)
            if value is None: continue
            require(value.get('environment_id') == identity, 'gateway retirement identity mismatch')
            archive = path.with_name('retired-' + identity + '-' + path.name)
            previous = state.read_json(archive, self.env.roots)
            require(previous is None or previous == value, 'gateway retirement archive conflict')
            if previous is None: atomic(archive, value)
            path.unlink()

    def ready(self):
        value = self.inspect(admission=True)
        address = str(ipaddress.IPv4Address(value['address']))
        self.env.ephemeral("test \"$(getent ahostsv4 agent-gateway | awk '{print $1}' | sort -u)\" = " + address +
                           "; test \"$(curl --noproxy '*' -s -o /dev/null -w '%{http_code}' --max-time 5 " + ENDPOINT +
                           "/readyz)\" = 200", network=self.env.resource('internal')['name'])

    def session_environment(self):
        return ['NO_PROXY=localhost,127.0.0.1,agent-gateway', 'no_proxy=localhost,127.0.0.1,agent-gateway']
