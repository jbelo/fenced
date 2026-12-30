"""Packaged XKS test fixture: private SoftHSM data and per-environment test TLS.

No SSH, host mounts, registry login, imported keys, or generic file templates.
"""
import base64
import json
from pathlib import Path
import shlex
import subprocess
import tempfile

from fenced_container_logs import ARGS as CONTAINER_LOG_ARGS
import fenced_model as m
import fenced_state as state
from fenced_environment import atomic, require
from fenced_managed_services import Adapter as Managed

KEY = 'xks-test-proxy'
DATA = '/fenced-xks-data'
CA = '/tmp/fenced-xks-ca.pem'
# These are public test fixtures, not operator credentials.
SETTINGS = '''[server]
ip = "0.0.0.0"
port = 19443
region = "ch-gva-2"
service = "kms-xks-proxy"
[security]
is_sigv4_auth_enabled = true
is_tls_enabled = true
is_mtls_enabled = false
[tls]
tls_cert_pem = "/tmp/xks/server.pem"
tls_key_pem = "/tmp/xks/server-key.pem"
[[external_key_stores]]
uri_path_prefix = "/example/uri/path/prefix"
sigv4_access_key_id = "BETWEEN2TENAND3TENCHARACTERS"
sigv4_secret_access_key = "PleaseReplaceThisWithSomeSecretOfLength43To64"
xks_key_id_set = ["foo"]
[server.tcp_keepalive]
tcp_keepalive_secs = 60
tcp_keepalive_retries = 3
tcp_keepalive_interval_secs = 1
[tracing]
is_stdout_writer_enabled = true
is_file_writer_enabled = false
directory = "/tmp"
file_prefix = "xks-proxy.log"
rotation_kind = "HOURLY"
level = "INFO"
[pkcs11]
session_pool_max_size = 30
session_pool_timeout_milli = 0
session_eager_close = false
user_pin = "1234"
PKCS11_HSM_MODULE = "/usr/lib/softhsm/libsofthsm2.so"
context_read_timeout_milli = 10
[pkcs11_logger]
PKCS11_LOGGER_LIBRARY_PATH = ""
PKCS11_LOGGER_LOG_FILE_PATH = ""
PKCS11_LOGGER_FLAGS = "0"
[limits]
max_plaintext_in_base64 = 8192
max_aad_in_base64 = 16384
[hsm_capabilities]
can_generate_iv = false
is_zero_iv_required = false
'''


def write(path, value):
    return 'printf %s ' + shlex.quote(base64.b64encode(value.encode()).decode()) + ' | base64 -d > ' + path + '; '


class Adapter(Managed):
    def __init__(self, environment):
        super().__init__(environment, KEY, m.catalog()[KEY])
        self.path = environment.directory / 'xks-test-proxy.json'
    def identity(self, required=True):
        value = state.read_json(self.path, self.env.roots)
        if value is None:
            require(not required, 'XKS fixture identity missing; resume create')
            return None
        m.fields(value, ('version','environment_id','volume_id','image_id','ca','certificate','key'))
        require(value['version'] == 1 and self.env.record and value['environment_id'] == self.env.record['environment_id'], 'XKS fixture identity mismatch')
        m.identifier(value['volume_id'])
        m.string(value['image_id'])
        for k in ('ca','certificate','key'):
            require(type(value[k]) is str and value[k].startswith('-----BEGIN ') and len(value[k]) < 16384, 'invalid XKS test TLS material')
        return value
    def preflight(self):
        super().preflight()
        v = self.identity(False)
        if v:
            require(v['image_id'] == self.env.images[KEY], 'XKS data version change requires migration')
        else:
            require(not self.env.record or not any(r['role'] == KEY + '-data' for r in self.env.record['resources']), 'XKS data exists without protected fixture identity')
    def reserve(self):
        old = self.identity(False)
        if old: return old
        step = next(s for s in self.env.snapshot['operation']['steps'] if s['role'] == KEY + '-data')
        # Private ephemeral host directory; only generated test material enters it.
        with tempfile.TemporaryDirectory(prefix='xks-tls-', dir=self.env.directory) as directory:
            directory = Path(directory)
            def openssl(*args):
                result = subprocess.run(['openssl',*args],cwd=directory,capture_output=True,text=True,timeout=30)
                require(result.returncode == 0, 'XKS test TLS generation failed; openssl is required')
            openssl('req','-x509','-newkey','rsa:2048','-nodes','-days','3650','-subj','/CN=Fenced XKS test CA','-keyout','ca.key','-out','ca.pem')
            openssl('req','-newkey','rsa:2048','-nodes','-subj','/CN=xks-proxy.test','-keyout','server.key','-out','server.csr')
            (directory/'extensions').write_text('subjectAltName=DNS:xks-proxy.test\nextendedKeyUsage=serverAuth\n')
            openssl('x509','-req','-in','server.csr','-CA','ca.pem','-CAkey','ca.key','-CAcreateserial','-days','3650','-extfile','extensions','-out','server.pem')
            value=dict(version=1,environment_id=self.env.record['environment_id'],volume_id=step['creation_id'],image_id=self.env.images[KEY],
                       ca=(directory/'ca.pem').read_text(),certificate=(directory/'server.pem').read_text(),key=(directory/'server.key').read_text())
        atomic(self.path,value);return value
    def prepare_create(self): self.reserve()
    def startup(self):
        v=self.identity()
        # Tokens are copied from the immutable image only once. A marker mismatch or
        # partial copy fails closed; no automatic deletion/reseeding of existing data.
        marker=shlex.quote(v['volume_id'])
        seed=f'''if [ -f {DATA}/.fenced-volume ]; then
 test "$(cat {DATA}/.fenced-volume)" = {marker}
 test -n "$(find {DATA} -name '*.object' -print -quit)"
else
 test -z "$(ls -A {DATA})"
 cp -R /var/lib/softhsm/tokens/. {DATA}/
 test -n "$(find {DATA} -name '*.object' -print -quit)"
 printf %s {marker} > {DATA}/.fenced-volume
 sync
fi
'''
        return ('set -eu; umask 077; mkdir -p /tmp/xks; ' + seed +
                write('/tmp/xks/ca.pem',v['ca']) + write('/tmp/xks/server.pem',v['certificate']) +
                write('/tmp/xks/server-key.pem',v['key']) + write('/tmp/xks/settings.toml',SETTINGS) +
                write('/tmp/xks/softhsm.conf','directories.tokendir = '+DATA+'\nobjectstore.backend = file\nlog.level = ERROR\nslots.removable = false\n') +
                'exec /usr/sbin/xks-proxy')
    def command(self): return ['-ec', self.startup()]
    def make_resource(self, resource, labels):
        self.reserve()
        self.env.docker.call('container','create','--name',resource['name'],*labels,*CONTAINER_LOG_ARGS,
            '--network',self.env.resource('internal')['name'],'--network-alias','xks-proxy.test',
            '--read-only','--user','0:0','--cap-drop','ALL','--security-opt','no-new-privileges',
            '--tmpfs','/tmp:rw,mode=1777,size=256m',
            '--env','XKS_PROXY_SETTINGS_TOML=/tmp/xks/settings.toml','--env','SOFTHSM2_CONF=/tmp/xks/softhsm.conf',
            '--mount',f'type=volume,src={self.env.resource(KEY+"-data")["name"]},dst={DATA},volume-nocopy',
            '--entrypoint','/bin/sh',self.env.images[KEY],'-ec',self.startup())
    def check_config(self, raw):
        # The generic checks enforce isolation, mounts, env, and entrypoint. This hook
        # owns the exact bootstrap command rather than exposing templates in schema v1.
        super().check_config(raw)
        require(raw['Config']['Cmd'] == ['-ec',self.startup()], 'XKS bootstrap changed')
        require(self.env.resource(KEY+'-data')['id'] == self.identity()['volume_id'], 'XKS data identity changed')
    def ensure(self, credentials=None): self.identity()
    def session_environment(self): return ['XKS_CA_FILE='+CA,'XKS_ENDPOINT=https://xks-proxy.test:19443/example/uri/path/prefix']
    def session_setup(self): return 'umask 077; '+write(CA,self.identity()['ca'])
    def retire(self):
        if self.identity(False): self.path.unlink()
