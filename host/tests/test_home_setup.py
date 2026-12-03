import copy
import json
from pathlib import Path
import unittest
from unittest.mock import patch
import test_environment as fixtures
import fenced_environment as e
import fenced_home_setup as h
import fenced_model as m
import fenced_observe as o

class HomeSetupTests(fixtures.EnvironmentTests):
    def upgrade(self,version=None):
        env=self.instance()
        with env.locked():return h.upgrade(env,version)
    def test_fresh_setup_once_and_retained_home_not_reinstalled(self):
        with patch.object(h,'helper') as helper:
            self.execute('create');self.assertEqual(helper.call_count,2)
            self.assertTrue(helper.call_args.kwargs['network'])
            value=json.loads((self.instance().directory/h.FILE).read_text())
            self.assertEqual(value['pi_version'],'1.8.0');self.assertEqual(value['phase'],'complete')
            self.execute('create');self.assertEqual(helper.call_count,2)
            self.execute('delete');self.execute('create');self.assertEqual(helper.call_count,2)
    def test_existing_home_without_setup_record_is_not_bootstrapped(self):
        self.execute('create');(self.instance().directory/h.FILE).unlink()
        with patch.object(h,'helper') as helper:
            self.execute('create');self.execute('start');helper.assert_not_called()
    def test_failure_retains_intent_blocks_start_and_retries(self):
        with patch.object(h,'helper',side_effect=[None,o.InspectionError('download unavailable')]):
            with self.assertRaises(o.InspectionError):self.execute('create')
        ids={k:v['Id'] for k,v in self.docker.objects.items()}
        with self.assertRaisesRegex(e.Conflict,'pending operation'):self.execute('start')
        with patch.object(h,'helper') as helper:
            self.execute('create');self.assertEqual(helper.call_count,2)
        self.assertEqual(ids,{k:v['Id'] for k,v in self.docker.objects.items()})
    def test_import_intent_empty_until_explicit_import(self):
        with patch.object(h,'helper') as helper:
            self.execute('create',for_import=True);self.execute('create',for_import=True);helper.assert_not_called()
        with self.assertRaisesRegex(e.Conflict,'reserved for import'):self.execute('start')
        with self.assertRaisesRegex(e.Conflict,'reserved for import'):self.upgrade()
        self.assertEqual(json.loads((self.instance().directory/h.FILE).read_text())['phase'],'awaiting-import')
    def test_prepared_target_refuses_import_and_mode_change(self):
        self.execute('create')
        with self.assertRaisesRegex(e.Conflict,'existing homes'):self.execute('create',for_import=True)
        with self.assertRaisesRegex(e.Conflict,'prepared'):self.execute('import_home',source='smoketest-source')
    def test_upgrade_explicit_version_and_running_refusal(self):
        self.execute('create');self.execute('start')
        with self.assertRaisesRegex(e.Conflict,'stop first'):self.upgrade()
        self.execute('stop')
        with patch.object(h,'helper') as helper:
            result=self.upgrade('1.7.0');self.assertEqual(result['pi_version'],'1.7.0')
            self.assertIn('1.7.0 upgrade',helper.call_args.args[1]);self.assertTrue(helper.call_args.kwargs['network'])
        with self.assertRaises(m.Error):self.upgrade('1.8.0; echo unsafe')
    def test_foreign_active_home_consumer_blocks_upgrade(self):
        self.execute('create');env=self.instance()
        with env.locked():home=env.resource('agenthome')['name']
        self.docker.call('container','create','--name','smoketest-foreign','--label','io.fenced.role=foreign','--network','none','--mount',f'type=volume,src={home},dst=/home/agent','sha256:'+'a'*64)
        self.docker.call('container','start','smoketest-foreign')
        with patch.object(h,'helper') as helper:
            with self.assertRaisesRegex(e.Conflict,'active consumers'):self.upgrade()
            helper.assert_not_called()
    def test_missing_home_never_creates_replacement_during_upgrade(self):
        self.execute('create')
        self.docker.objects.pop(next(k for k,v in self.docker.objects.items() if k[0]=='volume' and v['Labels'].get(o.PREFIX+'role')=='agenthome'))
        with patch.object(h,'helper') as helper:
            with self.assertRaisesRegex(e.Conflict,'home missing'):self.upgrade()
            helper.assert_not_called()
    def test_setup_receipt_bound_to_physical_identity(self):
        self.execute('create');path=self.instance().directory/h.FILE
        value=json.loads(path.read_text());value['target_id']='wrong';path.write_text(json.dumps(value))
        with self.assertRaisesRegex(m.Error,'identity changed'):self.execute('start')
    def test_preparation_network_does_not_change_manifest_policy(self):
        self.execute('create')
        helpers=[c for c in self.docker.calls if c[:2]==('container','create') and '/opt/fenced-setup/install-agent-pi.sh 1.8.0 install' in ' '.join(c)]
        self.assertEqual(len(helpers),1);call=helpers[0]
        self.assertEqual(call[call.index('--network')+1],'bridge')
        mounts=[call[i+1] for i,a in enumerate(call) if a=='--mount' and call[i+1].startswith('type=bind')]
        self.assertTrue(all(str(self.instance().directory/'home-tools') in mount for mount in mounts))
        self.assertEqual(self.instance().manifest['egress'],{'mode':'none'})
        self.assertTrue(all(k[0]!='container' for k in self.docker.objects))

for name in list(fixtures.EnvironmentTests.__dict__):
    if name.startswith('test_') and name not in HomeSetupTests.__dict__:setattr(HomeSetupTests,name,None)
