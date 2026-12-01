"""Independent pool identity, reference locks and recovery using fake Docker."""
import json
from pathlib import Path
import unittest
from unittest.mock import patch
import uuid
import test_environment as base
import fenced_pools as pools
import fenced_environment as e
import fenced_model as m
import fenced_state as s
import fenced_observe as o
import fenced_live as live


class PoolTests(unittest.TestCase):
    setUp = base.EnvironmentTests.setUp
    instance = base.EnvironmentTests.instance
    execute = base.EnvironmentTests.execute

    def pool(self, action='create'):
        return pools.execute(action, 'shared', 'default', self.docker)

    def share(self):
        self.manifest['storage'] = dict(agenthome='private', gomodcache='shared:shared')
        self.path.write_text(json.dumps(self.manifest))

    def test_two_environments_retain_and_purge_leave_pool_and_references(self):
        self.pool();self.share();self.execute('create');self.execute('start')
        original=self.path;other=self.root/'other.yaml';other.write_bytes(original.read_bytes())
        self.path=other;self.execute('create');self.execute('start')
        self.assertEqual(len([k for k in self.docker.objects if k[0]=='volume']),3)
        with self.assertRaisesRegex(m.Error,'referenced'):self.pool('remove')
        self.execute('delete',purge=True);self.path=original;self.execute('delete')
        with self.assertRaisesRegex(m.Error,'referenced'):self.pool('remove')
        self.execute('create');self.execute('delete',purge=True)
        self.assertEqual(len(self.docker.objects),1);self.pool('remove');self.assertEqual(self.docker.objects,{})

    def test_no_implicit_provision_and_busy_lock(self):
        self.share()
        with self.assertRaisesRegex(m.Error,'not provisioned'):self.execute('create')
        self.assertEqual(self.docker.calls,[]);self.pool()
        with pools.locks(['shared']):
            with self.assertRaises(s.Busy):self.execute('create')
            with self.assertRaises(s.Busy):self.pool('remove')
        self.execute('create')

    def test_create_and_remove_resume_after_effect_before_checkpoint(self):
        self.docker.fail_after='pool-gomodcache'
        with self.assertRaises(o.InspectionError):self.pool()
        saved=next(iter(self.docker.objects.values()))['Labels'].copy()
        self.pool();self.assertEqual(next(iter(self.docker.objects.values()))['Labels'],saved)
        call=self.docker.call
        def fail(*args,**kw):
            result=call(*args,**kw)
            if args[:2]==('volume','rm'):raise o.InspectionError('crash')
            return result
        with patch.object(self.docker,'call',side_effect=fail):
            with self.assertRaises(o.InspectionError):self.pool('remove')
        self.pool('remove');self.assertEqual(self.docker.objects,{})

    def test_teardown_ignores_unapplied_pool_reference(self):
        self.execute('create')
        self.share()  # No such pool exists; this edit was never applied.
        self.execute('stop'); self.execute('delete',purge=True)
        self.assertEqual(self.docker.objects,{})

    def test_completed_creation_loss_is_not_silently_recreated(self):
        write=pools.write
        def fail(path,value,roots=()):
            if path.name=='shared.json':raise OSError('crash before registry publication')
            return write(path,value,roots)
        with patch.object(pools,'write',side_effect=fail):
            with self.assertRaises(OSError):self.pool()
        self.docker.objects.clear();calls=len(self.docker.calls)
        with self.assertRaisesRegex(m.Error,'completed'):self.pool()
        self.assertEqual(calls,len(self.docker.calls))

    def test_shared_home_refused_before_any_docker_change(self):
        self.manifest['storage']['agenthome']='shared:shared';self.path.write_text(json.dumps(self.manifest))
        with self.assertRaisesRegex(m.Error,'agenthome must be private'):self.execute('create')
        self.assertEqual(self.docker.calls,[])
        self.assertFalse((self.home/'.local/state/fenced').exists())

    def test_conflicts_missing_and_failed_inspection_cannot_remove(self):
        self.pool();raw=next(iter(self.docker.objects.values()));old=raw['Labels']['io.fenced.volume-id']
        raw['Labels']['io.fenced.volume-id']=str(uuid.uuid4());calls=len(self.docker.calls)
        with self.assertRaises(m.Error):self.pool('remove')
        raw['Labels']['io.fenced.volume-id']=old
        with patch.object(self.docker,'scan',side_effect=o.InspectionError('offline')):
            with self.assertRaises(o.InspectionError):self.pool('remove')
        self.docker.objects.pop(next(iter(self.docker.objects)))
        with self.assertRaises(m.Error):self.pool('remove')
        self.assertEqual(calls,len(self.docker.calls))

    def test_list_noncreating_and_registry_mode_same_offline_live(self):
        self.assertEqual(pools.execute('list'),{'pools':[]});self.assertFalse(pools.root().exists())
        self.pool();self.share();path=pools.root()/'shared.json';path.chmod(0o644)
        self.assertEqual(m.load_pool_registry(['shared'])['shared'],pools.read('shared'))
        result,code=live.plan(self.path,docker=self.docker);self.assertEqual(code,0,result)
        self.execute('create');self.pool()  # Repeat accepts same mode as read-only readers.
        path.chmod(0o666)
        with self.assertRaises(m.Error):pools.read('shared')
        with self.assertRaises(m.Error):m.load_pool_registry(['shared'])

    def test_foreign_container_mount_refuses_pool_remove(self):
        self.pool();self.share();self.execute('create');session=self.execute('session',command='sleep 40')
        # Even with no environment registry, Docker references independently block removal.
        (self.instance().directory/'record.json').unlink()
        with self.assertRaisesRegex(m.Error,'mounted'):self.pool('remove')

if __name__=='__main__':unittest.main()
