"""Online reconciliation: exact identities, durable barriers and session cohorts."""
import copy
import json
from pathlib import Path
import unittest
from unittest.mock import patch
import test_environment as fixture
import fenced_environment as e
import fenced_impact as impact
import fenced_launch as launch
import fenced_model as m
import fenced_observe as o
import fenced_reconcile as r


class OnlineTests(unittest.TestCase):
    setUp=fixture.EnvironmentTests.setUp
    instance=fixture.EnvironmentTests.instance
    execute=fixture.EnvironmentTests.execute
    proxy=fixture.EnvironmentTests.proxy
    edit_manifest=fixture.EnvironmentTests.edit_manifest

    def setup_proxy(self):
        self.proxy();self.execute('create');self.execute('start')
        self.cid=self.docker.objects['container',m.resource_name('dev','egress')]['Id']
        self.session=self.execute('session',command='sleep 600')
        self.old=copy.deepcopy(self.manifest)
        self.active_policy=r.policy(self.manifest)
        original=self.docker.call
        def call(kind,action,*args,**kwargs):
            if kind=='container' and action=='kill' and 'HUP' in args:
                self.docker.calls.append((kind,action,*args))
                self.active_policy=(self.instance().directory/'egress-policies/squid.conf').read_text();return ''
            if kind=='container' and action=='exec':
                self.docker.calls.append((kind,action,*args))
                if 'reconfigure' in args:
                    self.active_policy=(self.instance().directory/'egress-policies/squid.conf').read_text();return ''
                raw=self.docker.inspect('container',[args[0]])[0]
                if not raw['State']['Running']:raise o.InspectionError('stopped')
                return 'HTTP/1.1 200 OK\r\n\r\nacl all src ::/0\n'+self.active_policy
            result=original(kind,action,*args,**kwargs)
            if kind=='container' and action=='start' and args[-1]==self.cid:
                self.active_policy=(self.instance().directory/'egress-policies/squid.conf').read_text()
            return result
        patcher=patch.object(self.docker,'call',side_effect=call);patcher.start();self.addCleanup(patcher.stop)

    def edit(self,restrictive=False):
        self.manifest['egress']['allow']=['new.example'] if restrictive else self.manifest['egress']['allow']+['new.example']
        self.edit_manifest()

    def assert_sessions_unchanged(self):
        raw=self.docker.inspect('container',[self.session['id']])[0]
        self.assertTrue(raw['State']['Running'])
        self.assertFalse(any(c[0]=='container' and c[1] in ('kill','stop','rm') and c[-1]==self.session['id'] for c in self.docker.calls))

    def test_add_reload_and_remove_fence_keep_session_and_proxy_ids(self):
        self.setup_proxy();self.edit();before=len(self.docker.calls);self.execute('create')
        calls=self.docker.calls[before:]
        self.assertTrue(any('HUP' in c for c in calls));self.assertFalse(any(c[1]=='kill' and 'KILL' in c for c in calls))
        self.assertEqual(self.cid,self.docker.inspect('container',[self.cid])[0]['Id'])
        self.edit(True);before=len(self.docker.calls);self.execute('create')
        calls=self.docker.calls[before:]
        self.assertTrue(any(c[1]=='kill' and c[-1]==self.cid for c in calls))
        self.assertEqual(self.active_policy,r.policy(self.manifest));self.assert_sessions_unchanged()

    def test_ack_failure_falls_back_then_stays_fenced(self):
        self.setup_proxy();self.edit()
        original=r.wait_ack;calls=[]
        def fail_once(*args):
            calls.append(1)
            if len(calls)==1:raise e.Conflict('no acknowledgement')
            return original(*args)
        with patch.object(r,'wait_ack',side_effect=fail_once):self.execute('create')
        self.assertTrue(any(c[1]=='kill' for c in self.docker.calls));self.assert_sessions_unchanged()
        self.edit(True)
        with patch.object(r,'wait_ack',side_effect=e.Conflict('no acknowledgement')):
            with self.assertRaises(e.Conflict):self.execute('create')
        self.assertFalse(self.docker.inspect('container',[self.cid])[0]['State']['Running'])
        with self.assertRaisesRegex(e.Conflict,'pending operation'):self.execute('session')
        self.assert_sessions_unchanged();self.execute('create')

    def test_malformed_utf8_ack_stays_fenced_without_replacement_decoding(self):
        self.setup_proxy();self.edit(True)
        call=self.docker.call
        def malformed(*args,**kwargs):
            if args[:2]==('container','exec'):
                raise UnicodeDecodeError('utf-8',b'\xff',0,1,'invalid byte')
            return call(*args,**kwargs)
        with patch.object(self.docker,'call',side_effect=malformed),patch.object(r.time,'sleep'):
            with self.assertRaisesRegex(e.Conflict,'not valid UTF-8'):self.execute('create')
        self.assertFalse(self.docker.inspect('container',[self.cid])[0]['State']['Running'])
        self.assertTrue((self.instance().directory/'operation.json').exists())
        self.assert_sessions_unchanged()

    def test_every_durable_phase_recovers_without_broader_policy(self):
        self.setup_proxy()
        # Exercise interruption just after each durable journal phase. Fresh edits
        # alternate restrictions, so every path must kill before publishing.
        for phase in r.PHASES:
            with self.subTest(phase=phase):
                self.manifest['egress']['allow']=['only-'+phase+'.example'];self.edit_manifest()
                save=e.Environment.save;hit=[]
                def crash(env,key,value):
                    save(env,key,value)
                    if key=='operation' and value.get('online',{}).get('phase')==phase and not hit:
                        hit.append(True);raise o.InspectionError('crash after '+phase)
                with patch.object(e.Environment,'save',crash):
                    with self.assertRaises(o.InspectionError):self.execute('create')
                self.assertTrue(hit)
                with self.assertRaisesRegex(e.Conflict,'pending operation'):self.execute('session')
                self.execute('create');self.assertEqual(self.active_policy,r.policy(self.manifest));self.assert_sessions_unchanged()

    def test_crash_before_each_phase_write(self):
        self.setup_proxy()
        for phase in r.PHASES:
            with self.subTest(phase=phase):
                self.manifest['egress']['allow']=['before-'+phase+'.example'];self.edit_manifest()
                save=e.Environment.save;hit=[]
                def crash(env,key,value):
                    if key=='operation' and value.get('online',{}).get('phase')==phase and not hit:
                        hit.append(True);raise o.InspectionError('before '+phase)
                    save(env,key,value)
                with patch.object(e.Environment,'save',crash):
                    with self.assertRaises(o.InspectionError):self.execute('create')
                self.assertTrue(hit);self.execute('create')
                self.assertEqual(self.active_policy,r.policy(self.manifest));self.assert_sessions_unchanged()

    def test_gateway_changes_keep_stop_requirement(self):
        self.setup_proxy()
        env=self.instance()
        with env.locked():
            target=copy.deepcopy(env.manifest)
            target['capabilities']['gateway']={'mode':'external','endpoint':'http://agent-gateway:8080'}
            effects=impact.changes(env.record['manifest'],target)
            self.assertTrue(effects[0]['stop_required']);self.assertIn('stopped',effects[0]['reason'])
        self.assert_sessions_unchanged()

    def test_publication_tamper_after_crash_is_repaired_only_behind_fence(self):
        self.setup_proxy();self.edit(True)
        save=e.Environment.save
        def crash(env,key,value):
            save(env,key,value)
            if key=='operation' and value.get('online',{}).get('phase')=='published':raise o.InspectionError('crash')
        with patch.object(e.Environment,'save',crash):
            with self.assertRaises(o.InspectionError):self.execute('create')
        path=self.instance().directory/'egress-policies/squid.conf';r.projection.publish(path,r.policy(self.old))
        self.execute('create');self.assertEqual(self.active_policy,r.policy(self.manifest));self.assert_sessions_unchanged()

    def test_stop_refuses_sessions_before_recovery_and_then_completes(self):
        self.setup_proxy();self.edit(True)
        with patch.object(r,'wait_ack',side_effect=e.Conflict('unavailable')):
            with self.assertRaises(e.Conflict):self.execute('create')
        before=len(self.docker.calls)
        with self.assertRaisesRegex(e.Conflict,'active sessions'):self.execute('stop')
        self.assertEqual(before,len(self.docker.calls))
        with patch.object(self.docker,'image',side_effect=e.Conflict('image no longer available')):
            self.execute('stop',sessions=True)
        self.assertFalse((self.instance().directory/'operation.json').exists())
        self.assertFalse(self.docker.inspect('container',[self.cid])[0]['State']['Running'])

    def test_inspection_failure_and_foreign_proxy_never_become_absence(self):
        self.setup_proxy();self.edit(True)
        with patch.object(self.docker,'scan',side_effect=o.InspectionError('unavailable')):
            with self.assertRaises(o.InspectionError):self.execute('create')
        before=len(self.docker.calls)
        raw=self.docker.objects['container',m.resource_name('dev','egress')];raw['Id']='foreign'
        with self.assertRaises(e.Conflict):self.execute('create')
        self.assertEqual(before,len(self.docker.calls))

    def test_kill_ack_without_checkpoint_and_publication_without_checkpoint(self):
        self.setup_proxy()
        for effect in ('kill','publish'):
            self.manifest['egress']['allow']=[effect+'.example'];self.edit_manifest()
            hit=[]
            if effect=='kill':
                original=r.fence
                def crash(*args,**kwargs):
                    result=original(*args,**kwargs)
                    if not hit:hit.append(True);raise o.InspectionError('after kill')
                    return result
                target='fence'
            else:
                original=r.prepare
                def crash(*args,**kwargs):
                    result=original(*args,**kwargs)
                    if kwargs.get('publish') and not hit:hit.append(True);raise o.InspectionError('after publish')
                    return result
                target='prepare'
            with patch.object(r,target,side_effect=crash):
                with self.assertRaises(o.InspectionError):self.execute('create')
            self.assertTrue(hit);self.assertFalse(self.docker.inspect('container',[self.cid])[0]['State']['Running'])
            self.execute('create');self.assertEqual(self.active_policy,r.policy(self.manifest));self.assert_sessions_unchanged()

    def test_legacy_policy_edit_refuses_before_mutation(self):
        self.setup_proxy()
        raw=self.docker.objects['container',m.resource_name('dev','egress')]
        raw['Mounts']=[dict(Type='bind',Source=str(self.instance().directory/'squid.conf'),Destination='/etc/squid/squid.conf',RW=False)]
        e.atomic(self.instance().directory/'squid.conf',e.legacy_squid_policy(self.instance().manifest))
        self.edit();before=len(self.docker.calls)
        import fenced_live
        plan,code=fenced_live.plan(self.path,docker=self.docker)
        self.assertEqual(code,3);self.assertIn('legacy single-file proxy',fenced_live.summary(plan))
        with self.assertRaisesRegex(e.Conflict,'legacy single-file proxy'):
            self.execute('create')
        self.assertEqual(before,len(self.docker.calls))
        self.assertFalse((self.instance().directory/'operation.json').exists())
        self.assertTrue(self.docker.inspect('container',[self.cid])[0]['State']['Running'])
        self.assert_sessions_unchanged()

    def test_legacy_unchanged_policy_survives_stopped_capability_edit(self):
        self.setup_proxy();self.execute('stop',sessions=True)
        raw=self.docker.objects['container',m.resource_name('dev','egress')]
        raw['Mounts']=[dict(Type='bind',Source=str(self.instance().directory/'squid.conf'),Destination='/etc/squid/squid.conf',RW=False)]
        policy=e.legacy_squid_policy(self.instance().manifest)
        e.atomic(self.instance().directory/'squid.conf',policy)
        self.manifest['capabilities']={'openbao':{'mode':'managed'}};self.edit_manifest()
        self.execute('create')
        self.assertEqual((self.instance().directory/'squid.conf').read_text(),e.squid_policy(self.instance().manifest))
        env=self.instance()
        with env.locked():env.preflight();env.check_config()

    def test_live_and_pure_impact_agree_without_mutation(self):
        import fenced_live
        self.setup_proxy();self.edit();before=len(self.docker.calls)
        plan,code=fenced_live.plan(self.path,docker=self.docker)
        self.assertEqual(code,0);self.assertEqual(before,len(self.docker.calls))
        env=self.instance()
        with env.locked():
            self.assertEqual(plan['plan']['impact'],impact.changes(env.record['manifest'],env.manifest))
        self.assertIn('sessions none',fenced_live.summary(plan))
        self.assertEqual(plan['session_impact'][0]['impact'],'none')

    def test_launch_snapshot_actual_grants_and_new_template(self):
        self.setup_proxy()
        self.manifest['workspace']['writable']=[];self.manifest['image']['tools']=['go'];self.edit_manifest()
        result=self.execute('create')
        self.assertEqual(result['session_impact'][0]['retained_writable'],['stories'])
        self.assertEqual(result['session_impact'][0]['impact'],'stale');self.assert_sessions_unchanged()
        new=self.execute('session',command='sleep 600')
        env=self.instance()
        with env.locked():
            _,sessions,_=env.observation()
            reports=launch.reports(env.directory,env.roots,sessions,env.manifest,[])
            byid={s['session_id']:s for s in reports}
            sid=next(s['session_id'] for s in sessions if s['id']==new['id'])
            self.assertEqual(byid[sid]['impact'],'none')
            row=next(s for s in sessions if s['id']==self.session['id'])
            value=launch.read(env.directory,env.roots,row)
            self.assertNotIn('environment',value);self.assertEqual(value['writable_grants'],['stories'])
            e.atomic(env.directory/'guidance'/row['session_id']/'launch.json',{**value,'image_id':'tampered'})
            with self.assertRaisesRegex(m.Error,'digest mismatch'):launch.read(env.directory,env.roots,row)


class ImpactTests(unittest.TestCase):
    def test_unknown_and_additive_conservative(self):
        self.assertEqual(impact.session_report(None,{},[])['impact'],'breaking')
        old=dict(mode='proxy',image='p',allow=['.example.com'],tcp=[])
        self.assertFalse(impact.additive(old,{**old,'allow':['example.com']}))
        self.assertTrue(impact.additive(old,{**old,'tcp':[{'host':'x','port':443}]}))

    def test_ack_requires_entire_access_program_and_generation(self):
        manifest={'egress':dict(mode='proxy',image='p',allow=['x'],tcp=[])}
        class Docker:
            def call(self,*args):return self.response
        env=type('Env',(),{'docker':Docker()})()
        good='HTTP/1.0 200 OK\r\n\r\nacl all src ::/0\n'+r.policy(manifest)
        for response in (good.replace('http_access deny all','http_access allow all'),good.replace('visible_hostname','old_hostname'),good.replace('workers 1','workers 2')):
            env.docker.response=response
            with self.assertRaises(e.Conflict):r.acknowledged(env,'id',manifest)
        env.docker.response=good;r.acknowledged(env,'id',manifest)
