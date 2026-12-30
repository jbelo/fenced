"""Trusted packaged service descriptors; no manifest-supplied executable policy."""
import re
import shlex
import time
from pathlib import PurePosixPath

from fenced_container_logs import ARGS as CONTAINER_LOG_ARGS
import fenced_model as m
import fenced_observe as observer


def path(value):
    m.string(value)
    p = PurePosixPath(value)
    m.require(p.is_absolute() and str(p) == value and '..' not in p.parts and
              value != '/' and not any(value == x or value.startswith(x + '/')
              for x in ('/proc', '/sys', '/dev')) and ',' not in value, 'unsafe service mount path')
    return value


def argv(value):
    m.require(type(value) is list, 'service command must be an argv list')
    for arg in value: m.string(arg)


def validate_descriptor(item):
    d = item['service']
    m.fields(d, ('schema', 'image', 'version', 'alias', 'ports', 'user', 'entrypoint',
                 'command', 'environment', 'tmpfs', 'readiness', 'session'), ('data',))
    m.require(type(d['schema']) is int and d['schema'] == 1, 'unsupported service schema')
    m.require(item['modes'] == ['managed'], 'declarative services must be managed')
    m.image(d['image']); m.string(d['version'])
    m.require(re.fullmatch(r'[a-z][a-z0-9.-]{0,62}', d['alias']) and d['alias'] not in
              ('localhost', 'fenced-proxy', 'agent-gateway', 'foundationdb'), 'invalid/reserved service alias')
    m.require(type(d['ports']) is dict and d['ports'], 'service ports required')
    for key, port in d['ports'].items():
        m.name(key); m.require(type(port) is int and 1 <= port <= 65535, 'invalid service port')
    m.require(re.fullmatch(r'[0-9]+:[0-9]+', d['user']), 'service user must be explicit numeric UID:GID')
    argv(d['entrypoint']); argv(d['command'])
    m.require(len(d['entrypoint']) <= 1, 'entrypoint must contain at most one executable')
    for values in (d['environment'], d['session'].get('environment', {})):
        m.require(type(values) is dict, 'service environment must be a mapping')
        for key, value in values.items():
            m.require(re.fullmatch(r'[A-Z_][A-Z0-9_]*', key), 'invalid service environment key'); m.string(value)
    m.fields(d['session'], ('environment',))
    m.require(type(d['tmpfs']) is list, 'service tmpfs must be a list')
    paths = []
    for mount in d['tmpfs']:
        m.fields(mount, ('path', 'mode', 'size_mb'))
        paths.append(path(mount['path']))
        m.require(re.fullmatch(r'[0-7]{3,4}', mount['mode']) and type(mount['size_mb']) is int and
                  1 <= mount['size_mb'] <= 4096, 'invalid tmpfs mode/size')
    m.require(item['data'] == ('data' in d), 'service data descriptor mismatch')
    if item['data']:
        m.fields(d['data'], ('mount', 'uid', 'gid'))
        paths.append(path(d['data']['mount']))
        for k in ('uid', 'gid'): m.require(type(d['data'][k]) is int and d['data'][k] >= 0, 'invalid data owner')
        m.require(d['user'] == str(d['data']['uid']) + ':' + str(d['data']['gid']), 'data owner must match service user')
    m.require(not any(a == b or a.startswith(b + '/') or b.startswith(a + '/')
                      for i,a in enumerate(paths) for b in paths[i+1:]), 'overlapping service mounts')
    r = d['readiness']
    m.fields(r, ('exec', 'run_in', 'timeout_seconds', 'interval_seconds', 'attempts'))
    argv(r['exec']); m.require(r['exec'] and r['run_in'] in ('service', 'agent'), 'invalid readiness probe')
    for k, upper in (('timeout_seconds', 60), ('interval_seconds', 30), ('attempts', 120)):
        m.require(type(r[k]) is int and 1 <= r[k] <= upper, 'invalid readiness bound')
    # Substitution is deliberately small; no arbitrary format expressions.
    texts = d['command'] + d['entrypoint'] + list(d['environment'].values()) + r['exec'] + list(d['session']['environment'].values())
    allowed = {'alias', 'environment_id'} | {'port.' + key for key in d['ports']}
    for text in texts:
        for token in re.findall(r'\{([^{}]*)\}', text): m.require(token in allowed, 'unknown service substitution')
        m.require('{' not in re.sub(r'\{[^{}]*\}', '', text) and '}' not in re.sub(r'\{[^{}]*\}', '', text), 'invalid service substitution')


class Adapter:
    def __init__(self, environment, key, descriptor):
        self.env, self.key, self.descriptor = environment, key, descriptor
        self.d = descriptor['service']

    def config(self): return self.env.manifest['capabilities'][self.key]
    def expand(self, text):
        values = {'alias': self.d['alias'], 'environment_id': self.env.record['environment_id']}
        values.update({'port.' + k: str(v) for k,v in self.d['ports'].items()})
        return re.sub(r'\{([^{}]+)\}', lambda match: values[match[1]], text)
    def preflight(self):
        self.env.images[self.key] = self.env.docker.image(self.config()['image'])
        self.image_config = self.env.docker.run('image', 'inspect', self.env.images[self.key])[0]['Config']
        allowed = {self.d['data']['mount']} if self.descriptor['data'] else set()
        m.require(set(self.image_config.get('Volumes') or {}) <= allowed, self.key + ': image declares unowned anonymous volumes')
        if self.env.record:
            old = self.env.record['manifest']['capabilities'].get(self.key) or self.env.record.get('retained_capabilities', {}).get(self.key)
            if old and self.descriptor['data']:
                m.require(old.get('version') == self.config().get('version'), self.key + ': data version change requires explicit migration')
    def replacement_roles(self):
        if not self.env.record: return set()
        old = self.env.record['manifest']['capabilities'].get(self.key)
        ignored=set(self.descriptor.get('reconciliation',{}).get('in_place',[]))
        return {self.key} if old and {k:v for k,v in old.items() if k not in ignored}!={k:v for k,v in self.config().items() if k not in ignored} else set()
    def network_options(self, role): return []
    def attach(self): pass
    def detach(self): pass
    def ensure(self, credentials=None): pass
    def retire(self): pass
    def internal_aliases(self): return [self.d['alias']]

    def session_environment(self): return [k + '=' + self.expand(v) for k,v in self.d['session']['environment'].items()]
    def tmpfs(self):
        return {x['path']: f'rw,mode={x["mode"]},size={x["size_mb"]}m' for x in self.d['tmpfs']}
    def command(self):
        return list(map(self.expand, self.d['command'])) if self.d['command'] else (self.image_config.get('Cmd') or [])
    def entrypoint(self):
        return list(map(self.expand, self.d['entrypoint'])) if self.d['entrypoint'] else (self.image_config.get('Entrypoint') or [])
    def make_resource(self, resource, labels):
        args = ['container', 'create', '--name', resource['name'], *labels, *CONTAINER_LOG_ARGS,
                '--network', self.env.resource('internal')['name'], '--network-alias', self.d['alias'],
                '--read-only', '--user', self.d['user'], '--cap-drop', 'ALL', '--security-opt', 'no-new-privileges']
        for key, value in self.tmpfs().items(): args += ['--tmpfs', key + ':' + value]
        for key, value in self.d['environment'].items(): args += ['--env', key + '=' + self.expand(value)]
        if self.descriptor['data']:
            args += ['--mount', f'type=volume,src={self.env.resource(self.key + "-data")["name"]},dst={self.d["data"]["mount"]}']
        if self.d['entrypoint']: args += ['--entrypoint', self.expand(self.d['entrypoint'][0])]
        self.env.docker.call(*args, self.env.images[self.key], *self.command())
    def check_config(self, raw):
        from fenced_environment import require
        hc, config = raw['HostConfig'], raw['Config']
        require(raw['Image'] == self.env.images[self.key] and not any(hc.get(k) for k in
                ('Privileged', 'PortBindings', 'Binds', 'Devices', 'CapAdd', 'ExtraHosts', 'VolumesFrom')) and
                hc.get('ReadonlyRootfs') and hc.get('CapDrop') == ['ALL'] and
                'no-new-privileges' in hc.get('SecurityOpt', []) and
                hc.get('Tmpfs', {}) == self.tmpfs() and config.get('User') == self.d['user'],
                self.key + ': service isolation changed')
        nets = raw['NetworkSettings']['Networks']
        require(set(nets) == {self.env.resource('internal')['name']}, self.key + ': service network changed')
        require((config.get('Entrypoint') or []) == self.entrypoint(), self.key + ': entrypoint changed')
        require((config.get('Cmd') or []) == self.command(), self.key + ': command changed')
        require(all(k + '=' + self.expand(v) in config.get('Env', []) for k,v in self.d['environment'].items()), self.key + ': environment changed')
        mounts = [v for v in raw['Mounts'] if v.get('Type') != 'tmpfs']
        if self.descriptor['data']:
            require(len(mounts) == 1 and mounts[0]['Type'] == 'volume' and mounts[0]['Name'] == self.env.resource(self.key + '-data')['name'] and
                    mounts[0]['Destination'] == self.d['data']['mount'] and mounts[0]['RW'], self.key + ': data mount changed')
        else: require(not mounts, self.key + ': unexpected mounts')
    def ready_once(self): return self.ready(attempts=1)

    def ready(self, attempts=None):
        from fenced_environment import require, Conflict
        resource = self.env.resource(self.key)
        raw = self.env.docker.inspect('container', [resource['name']])[0]
        require(raw['State']['Running'], self.key + ': service is stopped')
        if self.descriptor['data']:
            owner = self.env.docker.call('container', 'exec', resource['name'], 'stat', '-c', '%u:%g', self.d['data']['mount'])
            require(owner == self.d['user'], self.key + ': data owner differs from descriptor; refusing automatic chown')
        r = self.d['readiness']; command = list(map(self.expand, r['exec']))
        attempts = attempts or r['attempts']
        for attempt in range(attempts):
            raw = self.env.docker.inspect('container', [resource['name']])[0]
            if not raw['State']['Running']: raise observer.InspectionError(self.key + ': service exited during startup; inspect its logs')
            try:
                if r['run_in'] == 'service':
                    # Docker exec has no timeout flag; bound the command inside the service.
                    self.env.docker.call('container', 'exec', resource['name'], 'timeout', '-k', '2', str(r['timeout_seconds']), *command)
                else:
                    self.env.ephemeral('timeout -k 2 ' + str(r['timeout_seconds']) + ' ' + shlex.join(command), network=self.env.resource('internal')['name'])
                return
            except (observer.InspectionError, Conflict) as exc:
                if attempt + 1 == attempts: raise observer.InspectionError(self.key + ': readiness failed') from exc
                time.sleep(r['interval_seconds'])
