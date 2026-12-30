"""Per-environment disposable OpenBao TLS; no credentials in Docker metadata."""
import copy
import os
from pathlib import Path
import secrets
import json
import stat
import sys
import shutil
import subprocess
import tempfile

from fenced_container_logs import ARGS as CONTAINER_LOG_ARGS
import fenced_model as m
import fenced_state as state
from fenced_environment import atomic, private_directory, require
from fenced_managed_services import Adapter as Managed

SERVER = '/run/fenced-openbao'
CLIENT = '/run/fenced/openbao'
COMMAND = ['-ec', 'set -eu; export BAO_DEV_ROOT_TOKEN_ID="$(cat /run/fenced-openbao/token)"; exec bao server -dev -dev-no-store-token -config=/run/fenced-openbao/server.hcl > /tmp/server.log 2>&1']
CONFIG = 'disable_mlock = true\nlistener "tcp" {\n address = "0.0.0.0:8443"\n tls_cert_file = "/run/fenced-openbao/server.crt"\n tls_key_file = "/run/fenced-openbao/server.key"\n}\n'


class Adapter(Managed):
    def __init__(self, environment):
        super().__init__(environment, 'openbao', m.catalog()['openbao'])
        self.tls = environment.manifest['capabilities'].get('openbao', {}).get('tls', False)
        self.path = environment.directory / 'openbao-tls.json'
        self.server = environment.directory / 'openbao-server'
        self.client = environment.directory / 'openbao-client'
        if self.tls:
            self.d = copy.deepcopy(self.d)
            self.d.update(user=f'{os.getuid()}:{os.getgid()}', entrypoint=['/bin/sh'], command=COMMAND,
                          environment={'HOME': '/tmp', 'BAO_ADDR': 'https://openbao:8443', 'BAO_CACERT': SERVER + '/ca.crt'})
            self.d['readiness']['exec'] = ['bao', 'status']

    def preflight(self):
        super().preflight()
        if self.tls and self.env.record and self.env.record['resources']:
            old = self.env.record['manifest']['capabilities'].get('openbao', {})
            if old.get('tls'):
                require(self.identity(False) is not None, 'OpenBao TLS identity missing; explicit recovery required')

    def openssl(self, *args, cwd=None, input=None, check=True):
        result = subprocess.run(['openssl', *args], cwd=cwd, input=input, text=True, capture_output=True, timeout=30)
        if check: require(result.returncode == 0, 'OpenBao TLS validation/generation failed; inspect fixture state')
        return result

    def identity(self, required=True):
        value = state.read_json(self.path, self.env.roots)
        if value is None:
            require(not required, 'OpenBao TLS identity missing; resume create')
            return None
        m.fields(value, ('version', 'environment_id', 'ca', 'ca_key', 'certificate', 'key', 'token', 'reload_pending', 'resume_running'))
        require(value['version'] == 1 and self.env.record and value['environment_id'] == self.env.record['environment_id'], 'OpenBao TLS identity mismatch')
        for k in ('ca', 'ca_key', 'certificate', 'key'):
            require(type(value[k]) is str and value[k].startswith('-----BEGIN ') and len(value[k]) < 16384, 'invalid OpenBao TLS material')
        require(type(value['token']) is str and len(value['token']) == 64 and all(c in '0123456789abcdef' for c in value['token']), 'invalid OpenBao test token')
        require(type(value['reload_pending']) is bool and type(value['resume_running']) is bool, 'invalid OpenBao renewal state')
        return value

    def expires(self, pem, seconds=0):
        return self.openssl('x509', '-noout', '-checkend', str(seconds), input=pem, check=False).returncode != 0

    def generate(self, old=None):
        with tempfile.TemporaryDirectory(prefix='openbao-tls-', dir=self.env.directory) as tmp:
            tmp = Path(tmp)
            if old:
                (tmp/'ca.crt').write_text(old['ca']); (tmp/'ca.key').write_text(old['ca_key'])
            else:
                self.openssl('req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '3650', '-subj', '/CN=Fenced OpenBao Test CA', '-keyout', 'ca.key', '-out', 'ca.crt', cwd=tmp)
            self.openssl('req', '-newkey', 'rsa:2048', '-nodes', '-subj', '/CN=openbao', '-keyout', 'server.key', '-out', 'server.csr', cwd=tmp)
            (tmp/'ext').write_text('subjectAltName=DNS:openbao\nbasicConstraints=CA:FALSE\nkeyUsage=digitalSignature,keyEncipherment\nextendedKeyUsage=serverAuth\n')
            self.openssl('x509', '-req', '-in', 'server.csr', '-CA', 'ca.crt', '-CAkey', 'ca.key', '-set_serial', '0x'+secrets.token_hex(16), '-days', '730', '-extfile', 'ext', '-out', 'server.crt', cwd=tmp)
            return dict(version=1, environment_id=self.env.record['environment_id'], ca=(tmp/'ca.crt').read_text(),
                        ca_key=(tmp/'ca.key').read_text(), certificate=(tmp/'server.crt').read_text(), key=(tmp/'server.key').read_text(),
                        token=old['token'] if old else secrets.token_hex(32), reload_pending=True, resume_running=False)

    def files(self, value):
        return {self.server: {'ca.crt': value['ca'], 'server.crt': value['certificate'], 'server.key': value['key'], 'token': value['token'], 'server.hcl': CONFIG},
                self.client: {'ca.crt': value['ca'], 'token': value['token']}}

    def project(self, value):
        for directory, files in self.files(value).items():
            private_directory(directory, self.env.roots)
            for name, content in files.items():
                path = directory/name
                self.check_file(path)
                if path.exists(): path.chmod(0o600)
                atomic(path, content)
                if name.endswith('.crt'): path.chmod(0o644)

    def check_file(self, path):
        if path.name.endswith('.crt'):
            state.check_path(path.parent, self.env.roots, directory=True)
            if path.exists() or path.is_symlink():
                info = path.lstat()
                require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_uid == os.getuid() and
                        stat.S_IMODE(info.st_mode) in (0o600, 0o644), 'unsafe OpenBao public certificate')
        else: state.check_path(path, self.env.roots)

    def verify_files(self, value):
        for directory, files in self.files(value).items():
            state.check_path(directory, self.env.roots, directory=True)
            for name, content in files.items():
                path = directory/name
                self.check_file(path)
                require(path.is_file() and path.read_text() == content, 'OpenBao TLS files changed; refusing use')
        self.openssl('verify', '-no_check_time', '-CAfile', str(self.server/'ca.crt'), '-verify_hostname', 'openbao', str(self.server/'server.crt'))

    def prepare_create(self):
        if not self.tls: return
        value = self.identity(False)
        if value is None:
            value = self.generate(); atomic(self.path, value)
        self.project(value)
        value['reload_pending'] = False; atomic(self.path, value)

    def make_resource(self, resource, labels):
        if not self.tls: return super().make_resource(resource, labels)
        self.prepare_create()
        args = ['container', 'create', '--name', resource['name'], *labels, *CONTAINER_LOG_ARGS,
                '--network', self.env.resource('internal')['name'], '--network-alias', 'openbao',
                '--read-only', '--user', self.d['user'], '--cap-drop', 'ALL', '--security-opt', 'no-new-privileges',
                '--mount', f'type=bind,src={self.server},dst={SERVER},readonly']
        for key, value in self.tmpfs().items(): args += ['--tmpfs', key+':'+value]
        for key, value in self.d['environment'].items(): args += ['--env', key+'='+value]
        self.env.docker.call(*args, '--entrypoint', '/bin/sh', self.env.images[self.key], *COMMAND)

    def check_config(self, raw):
        if not self.tls: return super().check_config(raw)
        mounts = [v for v in raw['Mounts'] if v.get('Type') != 'tmpfs']
        require(len(mounts) == 1 and mounts[0]['Type'] == 'bind' and mounts[0]['Source'] == str(self.server) and
                mounts[0]['Destination'] == SERVER and not mounts[0]['RW'], 'OpenBao private TLS mount changed')
        sanitized = copy.deepcopy(raw); sanitized['Mounts'] = []
        super().check_config(sanitized)
        value = self.identity()
        if not value['reload_pending']: self.verify_files(value)

    def ensure(self, credentials=None):
        if not self.tls: return
        value = self.identity()
        require(not self.expires(value['ca']), 'OpenBao CA expired; explicit fixture recreation required')
        raw = self.env.docker.inspect('container', [self.env.resource(self.key)['id']])[0]
        if not value['reload_pending'] and self.expires(value['certificate'], 30*86400):
            old = value; value = self.generate(old)
            value['resume_running'] = raw['State']['Running']; atomic(self.path, value)
        if value['reload_pending']:
            # Directory binds observe atomic file replacement on restart. Intent
            # precedes projection and stop/start, so interruption is retryable.
            self.project(value); self.verify_files(value)
            if value['resume_running']:
                if raw['State']['Running']: self.env.docker.call('container', 'stop', '--time', '2', raw['Id'])
                self.env.docker.call('container', 'start', raw['Id'])
                super().ready()
            value['reload_pending'] = False; value['resume_running'] = False; atomic(self.path, value)
            print('OpenBao TLS leaf renewed; CA/token unchanged. Only OpenBao was restarted if previously running; its dev data is in-memory.', file=sys.stderr)
        self.verify_files(value)

    def validate_start(self):
        if not self.tls: return
        value = self.identity()
        require(not value['reload_pending'], 'OpenBao certificate renewal pending; run create')
        require(not self.expires(value['ca']) and not self.expires(value['certificate']), 'OpenBao TLS certificate expired; run create to renew (expired CA requires explicit fixture recreation)')
        self.verify_files(value)

    def ready(self, attempts=None):
        self.validate_start()
        super().ready(attempts)
        if self.tls:
            raw = self.env.docker.call('container', 'exec', self.env.resource(self.key)['id'], 'timeout', '10', 'sh', '-ec',
                'export BAO_TOKEN="$(cat /run/fenced-openbao/token)"; bao secrets list -format=json')
            require(json.loads(raw).get('secret/', {}).get('options', {}).get('version') == '2', 'OpenBao requires secret/ KV v2')

    def session_environment(self):
        if not self.tls: return super().session_environment()
        return ['BAO_ADDR=https://openbao:8443', 'BAO_CACERT='+CLIENT+'/ca.crt', 'BAO_TOKEN_FILE='+CLIENT+'/token']

    def session_mounts(self):
        if not self.tls: return []
        value = self.identity()
        for name in ('ca.crt', 'token'):
            self.check_file(self.client/name)
            require((self.client/name).read_text() == value['ca' if name == 'ca.crt' else 'token'], 'OpenBao client projection changed')
        return ['--mount', f'type=bind,src={self.client},dst={CLIENT},readonly']

    def retire(self):
        for path in (self.server, self.client):
            state.check_path(path, self.env.roots, directory=True)
            if path.exists(): shutil.rmtree(path)
        if self.identity(False): self.path.unlink()
