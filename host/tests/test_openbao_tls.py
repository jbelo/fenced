import json
from pathlib import Path
from unittest.mock import patch
import test_environment as fixtures
from test_managed_services import ServiceDocker
import fenced_environment as e
import fenced_model as m


class TLSServiceDocker(ServiceDocker):
    def call(self, kind, action, *args, **kw):
        if action == 'exec' and 'bao secrets list' in ' '.join(args):
            return json.dumps({'secret/': {'options': {'version': '2'}}})
        return super().call(kind, action, *args, **kw)


class OpenBaoTLSTests(fixtures.EnvironmentTests):
    def setUp(self):
        super().setUp();self.docker=TLSServiceDocker()
        self.manifest['capabilities']={'openbao':{'mode':'managed','tls':True}}
        self.path.write_text(json.dumps(self.manifest))
    def identity(self):return json.loads((self.instance().directory/'openbao-tls.json').read_text())
    def test_delivery_metadata_and_retention(self):
        self.execute('create');first=self.identity();self.execute('start')
        session=self.execute('session',command='true')
        raw=self.docker.objects['container',session['name']]
        env=raw['Config']['Env'];self.assertIn('BAO_ADDR=https://openbao:8443',env)
        self.assertIn('BAO_TOKEN_FILE=/run/fenced/openbao/token',env)
        self.assertFalse(any(x.startswith('BAO_TOKEN=') for x in env))
        self.assertNotIn(first['token'],str(self.docker.calls));self.assertNotIn(first['key'],str(self.docker.calls))
        mounts=[v for v in raw['Mounts'] if v['Destination']=='/run/fenced/openbao']
        self.assertEqual(len(mounts),1);self.assertFalse(mounts[0]['RW'])
        self.assertEqual(set(p.name for p in Path(mounts[0]['Source']).iterdir()),{'ca.crt','token'})
        self.execute('delete',sessions=True);self.execute('create');self.assertEqual(self.identity(),first)
        self.execute('delete',purge=True);self.assertFalse((self.instance().directory/'openbao-tls.json').exists())
    def test_renew_only_service_while_session_and_runtime_continue(self):
        self.execute('create');session=self.execute('session',command='sleep 60');before=self.identity()
        env=self.instance()
        with env.locked():
            adapter=env.adapters['openbao'];original=adapter.expires
            with patch.object(adapter,'expires',side_effect=lambda pem,seconds=0: seconds>0 or original(pem,seconds)):
                self.assertFalse(env.create()['created'])
        after=self.identity();self.assertEqual(before['ca'],after['ca']);self.assertEqual(before['token'],after['token'])
        self.assertNotEqual(before['certificate'],after['certificate'])
        self.assertTrue(self.docker.objects['container',session['name']]['State']['Running'])
        self.assertTrue(json.loads((env.directory/'runtime.json').read_text())['started'])
        stops=[c for c in self.docker.calls if c[:2]==('container','stop')]
        self.assertEqual(len(stops),1);self.assertEqual(stops[0][-1],self.docker.objects['container',m.resource_name('dev','openbao')]['Id'])
    def test_renewal_interruption_retries_same_identity(self):
        self.execute('create');self.execute('start');before=self.identity();env=self.instance()
        with env.locked():
            adapter=env.adapters['openbao'];original=adapter.expires;call=self.docker.call
            def fail_stop(kind, action, *args, **kw):
                if action == 'stop': raise e.Conflict('injected stop failure')
                return call(kind,action,*args,**kw)
            with patch.object(adapter,'expires',side_effect=lambda pem,seconds=0: seconds>0 or original(pem,seconds)), patch.object(self.docker,'call',side_effect=fail_stop):
                with self.assertRaisesRegex(e.Conflict,'injected'):env.create()
        pending=self.identity();self.assertTrue(pending['reload_pending'])
        self.execute('create');after=self.identity()
        self.assertFalse(after['reload_pending']);self.assertEqual(after['certificate'],pending['certificate'])
        self.assertEqual(after['token'],before['token']);self.assertEqual(after['ca'],before['ca'])
    def test_optional_expiry_does_not_block_unrelated_session(self):
        self.manifest['capabilities']['openbao']['start']='on-demand';self.path.write_text(json.dumps(self.manifest))
        self.execute('create');env=self.instance()
        with env.locked(), patch.object(env.adapters['openbao'],'expires',return_value=True):
            env.session(command='true')
            with self.assertRaisesRegex(e.Conflict,'required service'):env.session(command='true',required_services=['openbao'])
    def test_expired_leaf_refused_until_explicit_create(self):
        self.execute('create');env=self.instance()
        with env.locked():
            with patch.object(env.adapters['openbao'],'expires',return_value=True):
                with self.assertRaisesRegex(e.Conflict,'expired'):env.start()
    def test_tls_change_reconciles_service_and_option_is_boolean(self):
        self.execute('create');self.execute('start')
        self.manifest['capabilities']['openbao']['tls']=False;self.path.write_text(json.dumps(self.manifest))
        old=self.docker.objects['container',m.resource_name('dev','openbao')]['Id']
        self.execute('create')
        self.assertNotEqual(old,self.docker.objects['container',m.resource_name('dev','openbao')]['Id'])
        self.manifest['capabilities']['openbao']['tls']='true';self.path.write_text(json.dumps(self.manifest))
        with self.assertRaisesRegex(m.Error,'boolean'):self.instance()
    def test_session_alias_bypass_and_collision(self):
        self.proxy();self.execute('create');session=self.execute('session',command='true')
        raw=self.docker.objects['container',session['name']]
        env=dict(v.split('=',1) for v in raw['Config']['Env'])
        alias='session-'+session['session_id'].replace('-','')
        self.assertEqual(env['FENCED_SESSION_HOST'],alias)
        self.assertEqual(env['NO_PROXY'].split(',').count(alias),1)
        instance=self.instance()
        with instance.locked():
            network=instance.resource('internal')['name'];raw['NetworkSettings']['Networks'][network]['Aliases']=[alias]
            with self.assertRaisesRegex(e.Conflict,'collision'):instance.session_host(session['session_id'])

for name in list(fixtures.EnvironmentTests.__dict__):
    if name.startswith('test_') and name not in OpenBaoTLSTests.__dict__:setattr(OpenBaoTLSTests,name,None)
