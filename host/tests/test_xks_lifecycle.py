"""XKS identity and TLS handoff; fake Docker, generated test-only certificates."""
import json
from test_managed_services import fixtures, ServiceDocker, e, o


class XksFixtureTests(fixtures.EnvironmentTests):
    def setUp(self):
        super().setUp();self.docker=ServiceDocker()
        self.manifest['capabilities']={'xks-test-proxy':{'mode':'managed'}}
        self.path.write_text(json.dumps(self.manifest))
    def test_identity_survives_recreate_and_is_removed_on_purge(self):
        self.execute('create')
        path=self.instance().directory/'xks-test-proxy.json';before=path.read_bytes()
        self.execute('delete');self.assertEqual(path.read_bytes(),before)
        self.execute('create');self.assertEqual(path.read_bytes(),before)
        instance=self.instance()
        with instance.locked():
            setup=instance.adapters['xks-test-proxy'].session_setup()
            self.assertNotIn('PRIVATE KEY',setup)
            self.assertNotIn('PRIVATE KEY',__import__('base64').b64decode(setup.split('printf %s ')[1].split(' ')[0]).decode())
        self.execute('delete',purge=True);self.assertFalse(path.exists())
    def test_partial_create_keeps_identity_and_recovers(self):
        self.docker.fail_after='xks-test-proxy-data'
        with self.assertRaises(o.InspectionError):self.execute('create')
        path=self.instance().directory/'xks-test-proxy.json';before=path.read_bytes()
        self.execute('create');self.assertEqual(path.read_bytes(),before)
    def test_adding_xks_to_existing_network_reserves_before_volume(self):
        saved=self.manifest['capabilities'];self.manifest['capabilities']={}
        self.path.write_text(json.dumps(self.manifest));self.execute('create')
        self.manifest['capabilities']=saved;self.path.write_text(json.dumps(self.manifest))
        self.docker.fail_after='xks-test-proxy-data'
        with self.assertRaises(o.InspectionError):self.execute('create')
        path=self.instance().directory/'xks-test-proxy.json';before=path.read_bytes()
        self.execute('create');self.assertEqual(path.read_bytes(),before)
    def test_missing_identity_never_reseeds_existing_data(self):
        self.execute('create');(self.instance().directory/'xks-test-proxy.json').unlink()
        with self.assertRaisesRegex(e.Conflict,'without protected'):self.execute('create')

for name in list(fixtures.EnvironmentTests.__dict__):
    if name.startswith('test_') and name not in XksFixtureTests.__dict__:setattr(XksFixtureTests,name,None)
