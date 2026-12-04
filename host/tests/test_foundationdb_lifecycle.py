"""Managed database ownership/admission/recovery contracts with fake Docker."""
import copy
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import test_environment as base
import fenced_environment as e
import fenced_observe as o


class FoundationDBTests(unittest.TestCase):
    setUp = base.EnvironmentTests.setUp
    execute = base.EnvironmentTests.execute
    edit_manifest = base.EnvironmentTests.edit_manifest

    def configure(self):
        self.manifest['capabilities']={'foundationdb':{'mode':'managed','image':'fdb:test','version':'7.3.68'}}
        self.manifest['image']['tools']=['fdbcli:7.3.68','libfdb_c:7.3.68'];self.edit_manifest()
        self.configured=False;self.configures=0;self.probes=[];self.fail_version=False;self.unknown=False

    def instance(self):
        instance=e.Environment(self.path,self.docker)
        def probe(script,**kwargs):
            self.probes.append(script)
            if 'ctypes' in script and self.fail_version:raise e.Conflict('version mismatch')
            if 'status json' in script:
                return json.dumps({'client':{'database_status':{'available':self.configured},'messages':[] if self.configured or self.unknown else [{'name':'database_not_configured'}]},
                                   'cluster':{'processes':{'a':{'version':'7.3.68'}}}})
            if 'configure new' in script:self.configures+=1;self.configured=True
            return ''
        instance.ephemeral=probe
        return instance

    def metadata(self):return json.loads((self.instance().directory/'foundationdb.json').read_text())

    def test_create_start_repeat_session_and_retained_recreate(self):
        self.configure();self.execute('create');first=self.metadata()
        self.assertFalse(any(c[1]=='start' and '--attach' not in c for c in self.docker.calls))
        self.execute('start');self.execute('start');self.assertEqual(self.configures,1)
        session=self.execute('session',command='true')
        args=next(c for c in self.docker.calls if c[:2]==('container','create') and session['name'] in c)
        self.assertIn('FDB_CLUSTER_FILE=/tmp/fenced-foundationdb.cluster',args)
        self.assertIn(first['cluster_id'].replace('-',''),args[-1])
        self.execute('delete',sessions=True);self.execute('create');self.execute('start')
        self.assertEqual(self.metadata(),dict(first,initialized=True,initialization_attempted=True));self.assertEqual(self.configures,1)
        self.execute('delete',purge=True);self.assertFalse((self.instance().directory/'foundationdb.json').exists())
        self.assertEqual(self.docker.objects,{})

    def test_crash_after_initialize_resumes_status_without_configure_again(self):
        self.configure();self.execute('create');instance=self.instance();adapter=instance.adapters['foundationdb']
        atomic=adapter.ready.__globals__['atomic']
        def fail(path,value):
            if value.get('initialized'):raise OSError('crash before readiness receipt')
            return atomic(path,value)
        with instance.locked(),patch.dict(adapter.ready.__globals__,atomic=fail):
            with self.assertRaises(OSError):instance.start()
        self.assertFalse(self.metadata()['initialized']);self.assertEqual(self.configures,1)
        self.execute('start');self.assertTrue(self.metadata()['initialized']);self.assertEqual(self.configures,1)

    def test_interrupted_initialization_attempt_retries_same_identity(self):
        self.configure();self.execute('create');first=self.metadata();instance=self.instance()
        with instance.locked(),patch.object(instance.adapters['foundationdb'],'initialize',side_effect=o.InspectionError('interrupted')):
            with self.assertRaises(o.InspectionError):instance.start()
        self.assertTrue(self.metadata()['initialization_attempted']);self.assertFalse(self.metadata()['initialized'])
        self.execute('start');self.assertEqual(self.configures,1)
        self.assertEqual(self.metadata()['cluster_id'],first['cluster_id'])

    def test_initialized_data_loss_never_reinitializes(self):
        self.configure();self.execute('create');self.execute('start');self.configured=False;self.unknown=True
        with patch('time.sleep'):
            with self.assertRaisesRegex(e.Conflict,'recovery'):self.execute('start')
        self.assertEqual(self.configures,1)
        self.unknown=False
        with patch('time.sleep'):
            with self.assertRaisesRegex(e.Conflict,'recovery'):self.execute('start')
        self.assertEqual(self.configures,1)

    def test_tool_mismatch_prevents_server_start_and_session(self):
        self.configure();self.execute('create');self.fail_version=True
        with self.assertRaisesRegex(e.Conflict,'version'):self.execute('session',command='true')
        self.assertFalse(any(c[:2]==('container','start') and '--attach' not in c for c in self.docker.calls))
        self.assertEqual(self.configures,0)
        self.assertFalse(json.loads((self.instance().directory/'runtime.json').read_text())['started'])

    def test_replaced_data_missing_identity_and_changed_network_refused(self):
        self.configure();self.execute('create');path=self.instance().directory/'foundationdb.json'
        value=path.read_bytes();path.unlink();before=len(self.docker.calls)
        with self.assertRaisesRegex(e.Conflict,'identity'):self.execute('create')
        self.assertEqual(before,len(self.docker.calls));path.write_bytes(value);path.chmod(0o600)
        service=next(v for (k,n),v in self.docker.objects.items() if k=='container')
        service['HostConfig']['PortBindings']={'4500/tcp':[{'HostPort':'4500'}]}
        with self.assertRaisesRegex(e.Conflict,'configuration'):self.execute('start')

    def test_remove_capability_retains_data_and_reenable_reuses_identity(self):
        self.configure();self.execute('create');self.execute('start');self.execute('stop');before=self.metadata()
        config=self.manifest['capabilities'].pop('foundationdb');self.manifest['image']['tools']=[];self.edit_manifest()
        self.execute('create');self.execute('create')
        self.assertTrue(any(v['Labels'].get('io.fenced.role')=='foundationdb-data' for (k,n),v in self.docker.objects.items() if k=='volume'))
        self.manifest['capabilities']['foundationdb']=config;self.manifest['image']['tools']=['fdbcli:7.3.68','libfdb_c:7.3.68'];self.edit_manifest()
        self.execute('create');self.execute('start');self.assertEqual(before,self.metadata());self.assertEqual(self.configures,1)

    def test_null_ipam_network_and_missing_cluster_identity_fail_closed(self):
        self.configure()
        self.docker.objects['network','host']={'Id':'host','Name':'host','Labels':{},'IPAM':{'Config':None}}
        self.execute('create');self.execute('start')
        metadata=self.instance().directory/'foundationdb.json';metadata.unlink()
        before=len(self.docker.calls)
        with self.assertRaisesRegex(e.Conflict,'identity'):self.execute('start')
        self.assertEqual(before,len(self.docker.calls))

    def test_same_version_image_change_replaces_service_only(self):
        self.configure();self.execute('create');old=self.metadata()
        service=next(v['Id'] for (k,n),v in self.docker.objects.items() if k=='container')
        self.manifest['capabilities']['foundationdb']['image']='fdb:other';self.edit_manifest();self.execute('create')
        self.assertNotEqual(service,next(v['Id'] for (k,n),v in self.docker.objects.items() if k=='container'))
        self.assertEqual(old,self.metadata())

    def test_external_remains_fail_closed_and_version_change_refused(self):
        self.configure();self.manifest['capabilities']['foundationdb']={'mode':'external','endpoint':'tcp://db.example:4500','version':'7.3.68'}
        self.manifest['egress']={'mode':'proxy','image':'proxy:test','allow':[],'tcp':[]};self.edit_manifest()
        with self.assertRaisesRegex(e.Conflict,'deferred'):self.execute('create')
        self.assertEqual(self.docker.calls,[])
        self.configure();self.execute('create');self.manifest['capabilities']['foundationdb']['version']='7.3.69'
        self.manifest['image']['tools']=['fdbcli:7.3.69','libfdb_c:7.3.69'];self.edit_manifest()
        with self.assertRaisesRegex(e.Conflict,'migration'):self.execute('create')

    def test_retained_readd_projection_crash_keeps_valid_tool_contract(self):
        self.configure();self.execute('create');self.execute('start');self.execute('stop')
        config=self.manifest['capabilities'].pop('foundationdb');self.manifest['image']['tools']=[];self.edit_manifest();self.execute('create')
        self.manifest['capabilities']['foundationdb']=config
        self.manifest['image']['tools']=['fdbcli:7.3.68','libfdb_c:7.3.68'];self.edit_manifest()
        save=e.Environment.save;hit=[]
        def fail(env,key,value):
            save(env,key,value)
            if key=='record' and 'foundationdb' in value['manifest']['capabilities'] and not hit:
                hit.append(True);raise o.InspectionError('projection crash')
        with patch.object(e.Environment,'save',fail):
            with self.assertRaises(o.InspectionError):self.execute('create')
        self.assertTrue(hit)
        self.execute('create');self.execute('start');self.assertEqual(self.configures,1)

if __name__=='__main__':unittest.main()
