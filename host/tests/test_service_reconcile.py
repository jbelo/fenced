"""Online service changes: consent cohorts, retained identity and crash recovery."""
import copy
import json
import unittest
from unittest.mock import patch
import test_environment as fixture
from test_openbao_tls import TLSServiceDocker
import fenced_environment as e
import fenced_model as m
import fenced_observe as o
import fenced_service_reconcile as reconcile
import fenced_impact as impact


class ServiceReconcileTests(unittest.TestCase):
    instance=fixture.EnvironmentTests.instance
    def execute(self, method, **kw):
        env=self.instance()
        with env.locked(creating=method=='create',teardown=method in ('stop','delete')):
            return getattr(env,method)(**kw)
    edit_manifest=fixture.EnvironmentTests.edit_manifest

    def setUp(self):
        fixture.EnvironmentTests.setUp(self)
        self.docker=TLSServiceDocker()
        self.manifest['capabilities']={'redpanda':{'mode':'managed'}}
        self.edit_manifest()

    def raw(self,key): return self.docker.objects['container',m.resource_name('dev',key)]
    def add(self,key='openbao',**settings):
        self.manifest['capabilities'][key]={'mode':'managed',**settings};self.edit_manifest()

    def test_two_cohorts_tls_consent_only_breaking_and_data_retention(self):
        self.execute('create'); self.execute('start')
        independent=self.execute('session',command='sleep 600')
        untouched=copy.deepcopy(self.raw('redpanda'));internal=copy.deepcopy(self.docker.objects['network',m.resource_name('dev','internal')])
        self.add(); result=self.execute('create')
        self.assertEqual(result['session_impact'][0]['impact'],'stale')
        consumer=self.execute('session',command='sleep 600');old=self.raw('openbao')['Id']
        self.add(tls=True);before=len(self.docker.calls)
        with self.assertRaisesRegex(e.Conflict,'--sessions'):self.execute('create')
        self.assertEqual(len(self.docker.calls),before)
        self.assertFalse((self.instance().directory/'operation.json').exists())
        result=self.execute('create',sessions=True)
        self.assertNotEqual(old,self.raw('openbao')['Id']);self.assertTrue(self.raw('openbao')['State']['Running'])
        self.assertNotIn(('container',consumer['name']),self.docker.objects)
        self.assertTrue(self.docker.objects['container',independent['name']]['State']['Running'])
        self.assertEqual(self.raw('redpanda'),untouched)
        self.assertEqual(self.docker.objects['network',m.resource_name('dev','internal')],internal)
        self.assertTrue(json.loads((self.instance().directory/'runtime.json').read_text())['started'])
        self.execute('session',command='true')

    def test_remove_readd_retains_data_version_and_only_consumer_stops(self):
        self.execute('create');self.execute('start')
        data=copy.deepcopy(self.docker.objects['volume',m.resource_name('dev','redpanda-data')])
        session=self.execute('session',command='sleep 600')
        config=self.manifest['capabilities'].pop('redpanda');self.edit_manifest()
        with self.assertRaisesRegex(e.Conflict,'--sessions'):self.execute('create')
        self.execute('create',sessions=True)
        self.assertNotIn(('container',session['name']),self.docker.objects)
        self.assertNotIn(('container',m.resource_name('dev','redpanda')),self.docker.objects)
        self.assertEqual(data,self.docker.objects['volume',m.resource_name('dev','redpanda-data')])
        self.manifest['capabilities']['redpanda']={**config,'version':'99.0.0'};self.edit_manifest()
        with self.assertRaisesRegex(m.Error,'migration'):self.execute('create')
        self.manifest['capabilities']['redpanda']=config;self.edit_manifest();self.execute('create')
        self.assertEqual(data,self.docker.objects['volume',m.resource_name('dev','redpanda-data')])
        self.assertTrue(self.raw('redpanda')['State']['Running'])

    def test_on_demand_add_stays_stopped_and_running_replacement_stays_running(self):
        self.execute('create');self.execute('start');self.add(start='on-demand');self.execute('create')
        self.assertFalse(self.raw('openbao')['State']['Running'])
        self.execute('service',action='start',key='openbao')
        self.add(start='on-demand',image='openbao:other');self.execute('create')
        self.assertTrue(self.raw('openbao')['State']['Running'])

    def test_phase_crashes_resume_with_unchanged_unrelated_service(self):
        self.execute('create');self.execute('start');self.add();self.execute('create')
        unrelated=copy.deepcopy(self.raw('redpanda'))
        for phase in reconcile.PHASES:
            for after in (False,True):
                with self.subTest(phase=phase,after=after):
                    self.add(image='openbao:'+phase+str(after));save=e.Environment.save;hit=[]
                    def fail(env,key,value):
                        matches=key=='operation' and value.get('services',{}).get('phase')==phase and not hit
                        if after or not matches:save(env,key,value)
                        if matches:hit.append(True);raise o.InspectionError('crash')
                    with patch.object(e.Environment,'save',fail):
                        with self.assertRaisesRegex(o.InspectionError,'crash'):self.execute('create')
                    self.assertTrue(hit)
                    self.execute('create')
                    self.assertEqual(unrelated,self.raw('redpanda'))
                    self.assertTrue(self.raw('openbao')['State']['Running'])
                    self.assertFalse((self.instance().directory/'operation.json').exists())

    def test_effect_crashes_and_readiness_retry_never_touch_other_service(self):
        self.execute('create');self.execute('start');self.add();self.execute('create')
        unrelated=copy.deepcopy(self.raw('redpanda'))
        for action in ('stop','rm','create','start'):
            for after in (False,True):
                self.add(image='openbao:'+action+str(after));call=self.docker.call;hit=[]
                def fail(kind,verb,*args,**kw):
                    matches=kind=='container' and verb==action and not hit
                    if after or not matches:result=call(kind,verb,*args,**kw)
                    if matches:hit.append(True);raise o.InspectionError('crash')
                    return result
                with patch.object(self.docker,'call',side_effect=fail):
                    with self.assertRaises(o.InspectionError):self.execute('create')
                self.assertTrue(hit)
                with self.assertRaises(e.Conflict):self.execute('session')
                self.execute('create');self.assertEqual(unrelated,self.raw('redpanda'))
        self.add(image='openbao:unready')
        with patch('fenced_managed_services.Adapter.ready',side_effect=o.InspectionError('unready')):
            with self.assertRaisesRegex(o.InspectionError,'unready'):self.execute('create')
        self.execute('create');self.assertEqual(unrelated,self.raw('redpanda'))

    def test_unknown_legacy_sessions_and_foreign_replacement_refuse(self):
        self.execute('create');self.execute('start');session=self.execute('session',command='sleep 600')
        (self.instance().directory/'guidance'/session['session_id']/'launch.json').unlink()
        self.add()
        with self.assertRaisesRegex(e.Conflict,'--sessions'):self.execute('create')
        self.execute('create',sessions=True)
        self.add(image='openbao:new');self.docker.fail_after='openbao'
        with self.assertRaises(o.InspectionError):self.execute('create')
        self.raw('openbao')['Config']['Labels'][o.PREFIX+'creation-id']='foreign'
        before=len(self.docker.calls)
        with self.assertRaises(e.Conflict):self.execute('create')
        self.assertEqual(before,len(self.docker.calls))

    def test_stop_delete_during_partial_never_start_service(self):
        for action in ('stop','delete'):
            self.execute('create');self.execute('start');self.add();self.docker.fail_after='openbao'
            with self.assertRaises(o.InspectionError):self.execute('create')
            before=len(self.docker.calls);self.execute(action,sessions=True)
            self.assertFalse(any(c[:2]==('container','start') for c in self.docker.calls[before:]))
            self.assertFalse((self.instance().directory/'operation.json').exists())
            self.execute('delete',purge=True)
            self.manifest['capabilities']={'redpanda':{'mode':'managed'}};self.edit_manifest()

    def test_declared_compatibility_and_gateway_stopped_only(self):
        old=m.load_manifest(self.path);new=copy.deepcopy(old)
        new['capabilities']['redpanda']['start']='on-demand'
        self.assertEqual(impact.changes(old,new)[0]['session_impact'],'none')
        new['capabilities']['redpanda']['image']='unknown:tag'
        self.assertEqual(impact.changes(old,new)[0]['session_impact'],'breaking')
        new=copy.deepcopy(old);new['capabilities']['gateway']={'mode':'external','endpoint':'http://agent-gateway:8080'}
        self.assertTrue(impact.changes(old,new)[0]['stop_required'])

    def test_schedule_does_not_replace_and_adapter_compatible_restart_keeps_consumers(self):
        self.execute('create');self.execute('start');self.add(start='on-demand');self.execute('create')
        optional=self.raw('openbao')['Id']
        self.add();self.execute('create')
        self.assertEqual(self.raw('openbao')['Id'],optional);self.assertTrue(self.raw('openbao')['State']['Running'])
        session=self.execute('session',command='sleep 600');other=copy.deepcopy(self.raw('redpanda'))
        descriptors=m.catalog();descriptors['openbao']['reconciliation']['compatibility']['image']='none'
        self.add(image='openbao:adapter-compatible')
        with patch.object(m,'catalog',return_value=descriptors):
            result=self.execute('create')
        self.assertNotEqual(self.raw('openbao')['Id'],optional)
        self.assertEqual(result['session_impact'][0]['impact'],'none')
        self.assertTrue(self.docker.objects['container',session['name']]['State']['Running'])
        self.assertEqual(other,self.raw('redpanda'))

    def test_live_plan_cohorts_and_json_survive_without_mutation(self):
        import fenced_live
        self.execute('create');self.execute('start');old=self.execute('session',command='sleep 600')
        self.add();self.execute('create');consumer=self.execute('session',command='sleep 600')
        self.add(tls=True);before=len(self.docker.calls)
        result,code=fenced_live.plan(self.path,docker=self.docker)
        self.assertEqual(code,0);self.assertEqual(before,len(self.docker.calls))
        cohorts={s['session_id']:s['impact'] for s in result['service_cohorts']}
        self.assertEqual(cohorts,{old['session_id']:'stale',consumer['session_id']:'breaking'})
        self.assertIn('create --sessions',fenced_live.summary(result))
        self.assertIn('openbao',fenced_live.summary(result))

    def test_record_projection_crash_and_inspection_failure(self):
        self.execute('create');self.execute('start');self.add();self.execute('create')
        unrelated=copy.deepcopy(self.raw('redpanda'))
        for after in (False,True):
            self.add(image='openbao:projection'+str(after));save=e.Environment.save;hit=[]
            def fail(env,key,value):
                matches=(key=='record' and value['manifest']['capabilities'].get('openbao',{}).get('image')==self.manifest['capabilities']['openbao']['image'] and not hit)
                if after or not matches:save(env,key,value)
                if matches:hit.append(True);raise o.InspectionError('projection crash')
            with patch.object(e.Environment,'save',fail):
                with self.assertRaisesRegex(o.InspectionError,'projection crash'):self.execute('create')
            self.assertTrue(hit);self.execute('create');self.assertEqual(unrelated,self.raw('redpanda'))
        self.add(image='openbao:inspection');before=len(self.docker.calls)
        with patch.object(self.docker,'scan',side_effect=o.InspectionError('unavailable')):
            with self.assertRaises(o.InspectionError):self.execute('create')
        self.assertEqual(before,len(self.docker.calls))

    def test_pending_target_is_fixed_and_teardown_stops_verified_survivors(self):
        self.execute('create');self.execute('start');self.add();self.docker.fail_after='openbao'
        with self.assertRaises(o.InspectionError):self.execute('create')
        self.add(image='openbao:different');before=len(self.docker.calls)
        with self.assertRaisesRegex(e.Conflict,'different operation'):self.execute('create')
        self.assertEqual(before,len(self.docker.calls))
        self.execute('delete',sessions=True,purge=True)
        self.assertEqual(self.docker.objects,{})

    def test_first_fdb_add_reports_shared_network_requirement_before_effects(self):
        import fenced_live
        self.execute('create');self.execute('start')
        self.add('foundationdb',image='fdb:test',version='7.3.68')
        self.manifest['image']['tools']=['fdbcli:7.3.68','libfdb_c:7.3.68'];self.edit_manifest()
        before=len(self.docker.calls)
        result,code=fenced_live.plan(self.path,docker=self.docker)
        item=next(c for c in result['plan']['impact'] if c['field']=='capabilities.foundationdb')
        self.assertTrue(item['stop_required']);self.assertIn('shared network',item['reason'])
        with self.assertRaisesRegex(e.Conflict,'shared network'):self.execute('create',sessions=True)
        self.assertEqual(before,len(self.docker.calls))

    def test_scheduling_preserves_pending_openbao_leaf_renewal(self):
        self.add(tls=True);self.execute('create');self.execute('start')
        session=self.execute('session',command='sleep 600');cid=self.raw('openbao')['Id']
        path=self.instance().directory/'openbao-tls.json';value=json.loads(path.read_text())
        value.update(reload_pending=True,resume_running=True);e.atomic(path,value)
        self.add(tls=True,start='on-demand');before=len(self.docker.calls)
        self.execute('create')
        self.assertEqual(self.raw('openbao')['Id'],cid)
        self.assertTrue(any(c[:2]==('container','stop') and c[-1]==cid for c in self.docker.calls[before:]))
        self.assertTrue(self.docker.objects['container',session['name']]['State']['Running'])
        renewed=json.loads(path.read_text());self.assertFalse(renewed['reload_pending'])
        self.assertEqual(renewed['ca'],value['ca']);self.assertEqual(renewed['token'],value['token'])
