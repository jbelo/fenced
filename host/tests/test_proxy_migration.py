"""One-time layout migration is a stopped, identity-preserving create operation."""
import copy
import json
from unittest.mock import patch
import unittest
import test_environment as fixture
import fenced_environment as e
import fenced_live as live
import fenced_model as m
import fenced_observe as o


class MigrationTests(unittest.TestCase):
    setUp=fixture.EnvironmentTests.setUp
    instance=fixture.EnvironmentTests.instance
    execute=fixture.EnvironmentTests.execute
    proxy=fixture.EnvironmentTests.proxy
    edit_manifest=fixture.EnvironmentTests.edit_manifest

    def legacy(self):
        self.proxy();self.execute('create')
        raw=self.docker.objects['container',m.resource_name('dev','egress')]
        raw['Mounts']=[dict(Type='bind',Source=str(self.instance().directory/'squid.conf'),Destination='/etc/squid/squid.conf',RW=False)]
        raw['Config']['Cmd']=['-N','-f','/etc/squid/squid.conf']
        e.atomic(self.instance().directory/'squid.conf',e.legacy_squid_policy(self.instance().manifest))
        self.before=json.loads((self.instance().directory/'record.json').read_text())
        return raw

    def check_migrated(self):
        current=json.loads((self.instance().directory/'record.json').read_text())
        self.assertEqual(self.before['environment_id'],current['environment_id'])
        def stable(record):return {r['role']:r['id'] for r in record['resources'] if r['role']!='egress'}
        self.assertEqual(stable(self.before),stable(current))
        old=next(r['id'] for r in self.before['resources'] if r['role']=='egress')
        raw=self.docker.objects['container',m.resource_name('dev','egress')]
        self.assertNotEqual(old,raw['Id']);self.assertFalse(raw['State']['Running'])
        self.assertEqual(raw['Mounts'][0]['Destination'],'/etc/fenced-egress')
        self.assertFalse((self.instance().directory/'operation.json').exists())
        return raw['Id']

    def test_unchanged_manifest_migrates_once_and_plan_is_read_only(self):
        self.legacy();before=len(self.docker.calls)
        plan,code=live.plan(self.path,docker=self.docker)
        self.assertEqual(code,0);self.assertEqual(before,len(self.docker.calls))
        step=next(i for i in plan['plan']['impact'] if i['action']=='migrate-policy-layout')
        self.assertFalse(step['stop_required']);self.assertIn('migrate-policy-layout',live.summary(plan))
        self.execute('create');cid=self.check_migrated();self.execute('create')
        self.assertEqual(cid,self.docker.objects['container',m.resource_name('dev','egress')]['Id'])
        plan,code=live.plan(self.path,docker=self.docker)
        self.assertFalse(any(i['action']=='migrate-policy-layout' for i in plan['plan']['impact']))

    def test_stopped_migration_includes_rule_edits(self):
        self.legacy();self.manifest['egress']['allow']=['new.example'];self.edit_manifest()
        plan,code=live.plan(self.path,docker=self.docker);self.assertEqual(code,0)
        self.execute('create');self.check_migrated()
        self.assertIn('new.example',(self.instance().directory/'egress-policies/squid.conf').read_text())

    def test_each_running_signal_prevents_online_migration_before_effects(self):
        self.legacy()
        # Independently test persisted start intent, a running proxy and an active
        # session with all infrastructure stopped. None permits implicit migration.
        for signal in ('marker','service','session'):
            with self.subTest(signal=signal):
                env=self.instance()
                if signal=='marker':
                    with env.locked():env.marker(True)
                elif signal=='service':
                    self.docker.objects['container',m.resource_name('dev','egress')]['State'].update(Status='running',Running=True)
                else:
                    session=self.execute('session',command='sleep 600')
                    self.docker.call('container','stop',m.resource_name('dev','egress'))
                    with env.locked():env.marker(False)
                self.manifest['egress']['allow'].append(signal+'.test');self.edit_manifest();before=len(self.docker.calls)
                plan,code=live.plan(self.path,docker=self.docker)
                self.assertEqual(code,3);self.assertIn('fenced stop --env dev --sessions',live.summary(plan))
                with self.assertRaisesRegex(e.Conflict,'then fenced create'):
                    self.execute('create')
                self.assertEqual(before,len(self.docker.calls));self.assertFalse((self.instance().directory/'operation.json').exists())
                self.manifest['egress']['allow'].remove(signal+'.test');self.edit_manifest()
                self.execute('stop',sessions=True)

    def test_crashes_after_remove_record_and_creation_resume(self):
        self.legacy();original=self.docker.call
        def removed(kind,action,*args,**kwargs):
            value=original(kind,action,*args,**kwargs)
            if action=='rm':raise o.InspectionError('after remove')
            return value
        with patch.object(self.docker,'call',side_effect=removed):
            with self.assertRaises(o.InspectionError):self.execute('create')
        journal=json.loads((self.instance().directory/'operation.json').read_text())
        self.assertTrue(journal['proxy_policy_migration']);self.assertEqual(journal['source_manifest'],journal['target_manifest'])
        self.docker.fail_after='egress'
        with self.assertRaises(o.InspectionError):self.execute('create')
        replacement=self.docker.objects['container',m.resource_name('dev','egress')]['Id']
        self.execute('create');self.assertEqual(replacement,self.check_migrated())

    def test_before_and_after_each_durable_write_resume(self):
        # One fresh fake environment per fault; no effect counts as absence until
        # its removal or creation intent is durable.
        for when in ('before','after'):
            for write_index in range(1,7):
                with self.subTest(when=when,index=write_index):
                    # Reuse setup's paths but purge own state/objects between cases.
                    if self.docker.objects:self.execute('delete',sessions=True,purge=True)
                    self.legacy();save=e.Environment.save;count=[]
                    def crash(env,key,value):
                        count.append(key)
                        if when=='before' and len(count)==write_index:raise o.InspectionError('before write')
                        save(env,key,value)
                        if when=='after' and len(count)==write_index:raise o.InspectionError('after write')
                    with patch.object(e.Environment,'save',crash):
                        with self.assertRaises(o.InspectionError):self.execute('create')
                    self.execute('create');self.check_migrated()

    def test_retry_rechecks_stopped_even_with_identical_manifest(self):
        self.legacy();self.docker.fail_after='egress'
        with self.assertRaises(o.InspectionError):self.execute('create')
        raw=self.docker.objects['container',m.resource_name('dev','egress')]
        raw['State'].update(Status='running',Running=True);before=len(self.docker.calls)
        with self.assertRaisesRegex(e.Conflict,'stop services and sessions'):self.execute('create')
        self.assertEqual(before,len(self.docker.calls))
        raw['State'].update(Status='created',Running=False);self.execute('create');self.check_migrated()

    def test_foreign_replacement_is_never_adopted(self):
        self.legacy();self.docker.fail_after='egress'
        with self.assertRaises(o.InspectionError):self.execute('create')
        self.docker.objects['container',m.resource_name('dev','egress')]['Config']['Labels'][o.PREFIX+'creation-id']='foreign'
        before=len(self.docker.calls)
        with self.assertRaises(e.Conflict):self.execute('create')
        self.assertEqual(before,len(self.docker.calls))
