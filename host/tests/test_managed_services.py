"""Managed plugin policy and on-demand admission with fake Docker."""
import copy
import json
from pathlib import Path
from unittest.mock import patch

import test_environment as fixtures
import fenced_environment as e
import fenced_model as m
import fenced_managed_services as services
import fenced_observe as o


class ServiceDocker(fixtures.FakeDocker):
    unhealthy = False
    segment_step = '33554432'
    def run(self, *args):
        if args[:2] == ('image','inspect'): return [{'Config': {}}]
        return super().run(*args)
    def call(self, kind, action, *args, **kw):
        if action == 'exec':
            if 'stat' in args: return {'/var/lib/cassandra':'999:999','/var/lib/redpanda/data':'101:101','/fenced-xks-data':'0:0'}[args[-1]]
            if self.unhealthy: raise o.InspectionError('unhealthy')
            if 'segment_fallocation_step' in args:
                if 'set' in args: self.segment_step = args[args.index('segment_fallocation_step')+1]
                return self.segment_step
            return 'ready'
        result = super().call(kind, action, *args, **kw)
        if kind == 'container' and action == 'create':
            raw = next(v for (k,n),v in self.objects.items() if k == kind and v['Id'] == result)
            raw['Config']['Env'] = [args[i+1] for i,a in enumerate(args) if a == '--env']
            raw['HostConfig']['SecurityOpt'] = [args[i+1] for i,a in enumerate(args) if a == '--security-opt']
        return result


class ManagedServiceTests(fixtures.EnvironmentTests):
    def setUp(self):
        super().setUp(); self.docker = ServiceDocker()
        self.manifest['capabilities'] = {'openbao': {'mode':'managed', 'start':'on-demand'}}
        self.path.write_text(json.dumps(self.manifest))
    def execute(self, method, **kw):
        instance=self.instance()
        with instance.locked(creating=method=='create', teardown=method in ('stop','delete')):
            return getattr(instance,method)(**kw)
    def test_on_demand_required_and_unrelated_admission(self):
        self.execute('create'); self.execute('start')
        raw = self.docker.objects['container',m.resource_name('dev','openbao')]
        self.assertFalse(raw['State']['Running'])
        self.execute('session',command='true')
        with self.assertRaisesRegex(e.Conflict,'host run fenced service start'):
            self.execute('session',command='true',required_services=['openbao'])
        self.execute('service',action='start',key='openbao')
        self.execute('session',command='true',required_services=['openbao'])
        self.docker.unhealthy = True
        with patch.object(services.time,'sleep'):
            self.execute('session',command='true')
            with self.assertRaises(e.Conflict): self.execute('session',command='true',required_services=['openbao'])
        self.assertTrue(json.loads((self.instance().directory/'runtime.json').read_text())['started'])
    def test_stop_leaves_sessions_and_runtime(self):
        self.execute('create'); self.execute('start'); self.execute('service',action='start',key='openbao')
        session=self.execute('session',command='sleep 60')
        marker=(self.instance().directory/'runtime.json').read_bytes()
        self.execute('service',action='stop',key='openbao')
        self.assertTrue(self.docker.objects['container',session['name']]['State']['Running'])
        self.assertEqual(marker,(self.instance().directory/'runtime.json').read_bytes())
        self.execute('service',action='stop',key='openbao')
    def test_restart_does_not_restart_optional_service(self):
        self.execute('create'); self.execute('start'); self.execute('service',action='start',key='openbao')
        self.execute('start')
        self.assertTrue(self.docker.objects['container',m.resource_name('dev','openbao')]['State']['Running'])
        self.execute('stop'); self.execute('start')
        self.assertFalse(self.docker.objects['container',m.resource_name('dev','openbao')]['State']['Running'])
    def test_shell_recovers_externally_stopped_automatic_service_on_first_attempt(self):
        self.manifest['capabilities']['openbao'].pop('start')
        self.path.write_text(json.dumps(self.manifest))
        self.execute('create'); self.execute('start')
        raw = self.docker.objects['container',m.resource_name('dev','openbao')]
        self.docker.call('container','stop',raw['Id'])
        marker = self.instance().directory/'runtime.json'
        self.assertTrue(json.loads(marker.read_text())['started'])
        original_start = e.Environment.start
        with patch.object(e.Environment,'start',autospec=True,side_effect=original_start) as start:
            session = self.execute('session',command='true')
            self.assertEqual(start.call_count,1)
        self.assertTrue(raw['State']['Running'])
        self.assertTrue(self.docker.objects['container',session['name']]['State']['Running'])
        self.assertTrue(json.loads(marker.read_text())['started'])
    def test_stopped_optional_service_does_not_trigger_shell_autostart(self):
        # Cover both mixed services and the model's optional-only status fallback.
        for automatic in (False, True):
            with self.subTest(automatic=automatic):
                if automatic:
                    self.manifest['capabilities']['redpanda'] = {'mode':'managed'}
                    self.path.write_text(json.dumps(self.manifest))
                self.execute('create'); self.execute('start')
                self.execute('service',action='start',key='openbao')
                raw = self.docker.objects['container',m.resource_name('dev','openbao')]
                self.docker.call('container','stop',raw['Id'])
                marker = self.instance().directory/'runtime.json'
                before = marker.read_bytes()
                original_start = e.Environment.start
                with patch.object(e.Environment,'start',autospec=True,side_effect=original_start) as start:
                    session = self.execute('session',command='true')
                    start.assert_not_called()
                self.assertFalse(raw['State']['Running'])
                self.assertTrue(self.docker.objects['container',session['name']]['State']['Running'])
                self.assertEqual(marker.read_bytes(),before)
                self.execute('delete',sessions=True,purge=True)
    def test_start_requires_environment_started(self):
        self.execute('create')
        with self.assertRaisesRegex(e.Conflict,'not started'):self.execute('service',action='start',key='openbao')
    def test_runtime_isolation_changes_refused_before_mutation(self):
        self.execute('create')
        raw=self.docker.objects['container',m.resource_name('dev','openbao')]
        baseline=copy.deepcopy(raw)
        for field,value in [('Privileged',True),('PortBindings',{'8200/tcp':[{'HostPort':'8200'}]}),
                            ('CapAdd',['SYS_ADMIN']),('Devices',[{}]),('Binds',['/host:/host']),('ReadonlyRootfs',False)]:
            raw.clear();raw.update(copy.deepcopy(baseline));raw['HostConfig'][field]=value
            before=len(self.docker.calls)
            with self.subTest(field=field),self.assertRaises(e.Conflict):self.execute('start')
            self.assertEqual(len(self.docker.calls),before)
    def test_failed_optional_start_keeps_unrelated_admission(self):
        self.execute('create');self.execute('start');self.docker.unhealthy=True
        with patch.object(services.time,'sleep'):
            with self.assertRaises(o.InspectionError):self.execute('service',action='start',key='openbao')
            self.execute('session',command='true')
        self.assertTrue(json.loads((self.instance().directory/'runtime.json').read_text())['started'])
    def test_private_service_data_retained_and_purged(self):
        self.manifest['capabilities']={'redpanda':{'mode':'managed','start':'on-demand'}}
        self.path.write_text(json.dumps(self.manifest));self.execute('create')
        resource=m.resource_name('dev','redpanda-data');original=copy.deepcopy(self.docker.objects['volume',resource])
        self.execute('delete');self.assertEqual(original,self.docker.objects['volume',resource])
        self.execute('create');self.assertEqual(original,self.docker.objects['volume',resource])
        self.execute('delete',purge=True);self.assertNotIn(('volume',resource),self.docker.objects)
    def test_default_start_is_canonical_and_external_rejected(self):
        self.manifest['capabilities']['openbao']['start']='with-environment'
        self.path.write_text(json.dumps(self.manifest))
        self.assertNotIn('start',self.instance().manifest['capabilities']['openbao'])
        self.manifest['capabilities']['openbao']['start']='sometimes'
        self.path.write_text(json.dumps(self.manifest))
        with self.assertRaises(m.Error):self.instance()
    def test_unsafe_descriptors_refused(self):
        d=m.catalog()['openbao']
        for key in ('ports_publish','privileged','cap_add','devices','files','public_files','binds','network','config_volume'):
            bad=copy.deepcopy(d);bad['service'][key]=True
            with self.subTest(key=key),self.assertRaises(m.Error):services.validate_descriptor(bad)
        for path in ('/proc/x','/sys','/dev','/','/tmp/../etc','relative'):
            bad=copy.deepcopy(d);bad['service']['tmpfs'][0]['path']=path
            with self.subTest(path=path),self.assertRaises(m.Error):services.validate_descriptor(bad)
    def test_agent_writable_plugin_source_rejected(self):
        # A supplied workspace cannot turn the executing checkout into trusted plugins.
        self.manifest['workspace']={'root':str(Path(e.__file__).resolve().parents[2]),'writable':[]}
        self.path.write_text(json.dumps(self.manifest))
        with self.assertRaisesRegex(m.Error,'agent-writable'): self.instance()
    def test_no_manifest_descriptor_injection(self):
        self.manifest['capabilities']['openbao']['service']={'command':['evil']}
        self.path.write_text(json.dumps(self.manifest))
        with self.assertRaises(m.Error):self.instance()

# Inherited base tests exercise environments without assumptions about optional services.
for name in list(fixtures.EnvironmentTests.__dict__):
    if name.startswith('test_') and name not in ManagedServiceTests.__dict__:
        setattr(ManagedServiceTests,name,None)

class PluginDescriptorTests(__import__('unittest').TestCase):
    def test_bad_substitution_and_mount_overlap(self):
        d=copy.deepcopy(m.catalog()['openbao'])
        d['service']['command']=['{workspace.root}']
        with self.assertRaises(m.Error):services.validate_descriptor(d)
        d=copy.deepcopy(m.catalog()['openbao'])
        d['service']['tmpfs'].append(dict(path='/tmp/nested',mode='1777',size_mb=10))
        with self.assertRaises(m.Error):services.validate_descriptor(d)
    def test_cli_is_host_only_and_no_session_stop_option(self):
        import subprocess,sys
        command=Path(e.__file__).resolve().parents[1]/'bin/fenced-service'
        result=subprocess.run([sys.executable,str(command),'stop','--env','unused','openbao','--sessions'],capture_output=True,text=True)
        self.assertEqual(result.returncode,2)
        self.assertIn('unrecognized arguments',result.stderr)
    def test_all_shipped_descriptors_validate(self):
        for item in m.catalog().values():
            if 'service' in item:services.validate_descriptor(item)
