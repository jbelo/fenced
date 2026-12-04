"""Probe status/cleanup and admission tests; no Docker daemon required."""
import json
import unittest
from unittest.mock import patch
import test_environment as fixture
import fenced_check as c
import fenced_environment as e
import fenced_model as m
import fenced_observe as o
import fenced_reconcile as reconcile


class CheckTests(unittest.TestCase):
    setUp=fixture.EnvironmentTests.setUp
    instance=fixture.EnvironmentTests.instance
    execute=fixture.EnvironmentTests.execute
    proxy=fixture.EnvironmentTests.proxy
    def setup_proxy(self):
        self.proxy();self.execute('create');self.execute('start')
        self.scripts=[];self.answers=[];self.fail=False
        original=self.docker.call
        def call(kind,action,*args,**kwargs):
            if kind=='container' and action=='exec':
                if 'getent' in args:return '93.184.216.34 STREAM example.com'
                return 'HTTP/1.1 200 OK\r\n\r\nacl all src ::/0\n'+reconcile.policy(self.instance().manifest)
            if kind=='container' and action=='start' and '--attach' in args:
                raw=self.docker.inspect('container',[args[-1]])[0];script=raw['Config']['Cmd'][-1]
                self.scripts.append(script)
                original(kind,action,*args,**kwargs)
                if self.fail:raise o.InspectionError('probe interrupted')
                return self.answers.pop(0)
            return original(kind,action,*args,**kwargs)
        patcher=patch.object(self.docker,'call',side_effect=call);patcher.start();self.addCleanup(patcher.stop)
    def run_check(self,**kwargs):
        env=self.instance()
        with env.locked():return c.run(env,**kwargs)
    def test_pass_skip_and_probe_isolation_cleanup(self):
        self.setup_proxy();before=set(self.docker.objects)
        self.answers=['403 000 0.001 56','200 404 0.001 0','000 000 0.000 7']
        result=self.run_check();self.assertEqual(c.exit_code(result),0)
        self.assertIn('SKIP wildcard:',c.human(result));self.assertEqual(before,set(self.docker.objects))
        probes=[call for call in self.docker.calls if call[:2]==('container','create') and '--entrypoint' in call and call[call.index('--entrypoint')+1]=='/bin/sh'][-3:]
        for args in probes:
            self.assertIn('--read-only',args);self.assertNotIn('--mount',args)
            self.assertIn(self.instance().resource('internal')['name'] if self.instance().snapshot else m.resource_name('dev','internal'),args)
        self.assertIn('--resolve example.com:443:93.184.216.34',self.scripts[-1])
        self.assertTrue(all('curl -q' in s and '--noproxy' in s and '--proxy' in s for s in self.scripts))
    def test_denied_transport_is_not_success_and_direct_dns_is_inconclusive(self):
        self.setup_proxy();self.answers=['000 000 0.000 28','200 200 0.001 0','000 000 0.000 6']
        result=self.run_check();self.assertEqual(c.exit_code(result),1)
        statuses={x['check']:x['status'] for x in result['checks']}
        self.assertEqual(statuses['denied-connect'],'FAIL');self.assertEqual(statuses['direct:example.com'],'INCONCLUSIVE')
    def test_direct_bypass_and_allowed_deny_are_failures(self):
        self.setup_proxy();self.answers=['403 000 0.001 56','200 200 0.001 0','000 200 0.001 0']
        result=self.run_check();self.assertEqual(result['summary']['FAIL'],1)
        self.answers=['403 000 0.001 56','403 000 0.001 56'];result=self.run_check()
        self.assertEqual(result['summary']['FAIL'],1)
    def test_cleanup_on_probe_exception_and_no_service_mutation(self):
        self.setup_proxy();before=set(self.docker.objects);self.fail=True
        with self.assertRaises(o.InspectionError):self.run_check()
        self.assertEqual(before,set(self.docker.objects))
        self.assertFalse(any(call[1] in ('stop','kill') for call in self.docker.calls))
    def test_stopped_changed_unowned_and_inactive_policy_refuse_before_probes(self):
        self.setup_proxy();self.execute('stop');before=len(self.scripts)
        with self.assertRaisesRegex(e.Conflict,'stopped'):self.run_check()
        self.assertEqual(before,len(self.scripts))
    def test_none_go_is_inconclusive_and_input_validated(self):
        self.execute('create');self.execute('start')
        self.assertEqual(c.exit_code(self.run_check()),0)
        self.assertEqual(c.exit_code(self.run_check(go=True)),1)
        for target in ['http://example.com','https://user:pass@example.com','https://example.com/?secret=x','https://outside.test','https://example.com:8443']:
            with self.assertRaises(m.Error):c.url(target,['example.com'])
    def test_go_isolated_cache_and_endpoint_requirements(self):
        self.setup_proxy();self.answers=['403 000 0.001 56','200 200 0.001 0','000 000 0.000 7']
        result=self.run_check(go=True);self.assertEqual(result['checks'][-1]['status'],'INCONCLUSIVE')
        # Test fixed-module script on an explicitly allowed manifest; lifecycle covered above.
        env=self.instance()
        with env.locked():
            env.manifest['egress']['allow']=['.golang.org','.googleapis.com']
            env.record['manifest']=env.manifest
            with patch.object(env,'preflight'),patch.object(env,'observation',return_value=({'resources':[{'role':'egress','status':'running'}]},[],{})),patch.object(env,'check_config'),patch.object(c,'acknowledged'),patch.object(c,'curl',return_value=(403,0,56,0.001)),patch.object(env,'ephemeral',return_value='PASS') as probe:
                result=c.run(env,go=True)
            script=probe.call_args.args[0]
            for value in ['GOTOOLCHAIN=local','GOENV=off','GOPRIVATE=','/tmp/mod','golang.org/x/text@v0.14.0','NO_PROXY=']:
                self.assertIn(value,script)
            self.assertEqual(result['checks'][-1]['status'],'PASS')

    def test_timeout_after_direct_connection_is_a_bypass_failure(self):
        self.setup_proxy();self.answers=['403 000 0.001 56','200 200 0.001 0','000 000 0.001 28']
        result=self.run_check()
        self.assertEqual(next(x['status'] for x in result['checks'] if x['check']=='direct:example.com'),'FAIL')

    def test_changed_manifest_foreign_resource_and_wrong_active_policy_refuse(self):
        self.setup_proxy()
        self.manifest['egress']['allow'].append('new.example');self.path.write_text(json.dumps(self.manifest))
        with self.assertRaisesRegex(e.Conflict,'manifest changed'):self.run_check()
        self.manifest['egress']['allow'].remove('new.example');self.path.write_text(json.dumps(self.manifest))
        with patch.object(c,'acknowledged',side_effect=e.Conflict('active proxy access program differs')):
            with self.assertRaisesRegex(e.Conflict,'active proxy'):self.run_check()
        self.docker.objects['container',m.resource_name('dev','egress')]['Config']['Labels']={}
        with self.assertRaises(e.Conflict):self.run_check()
        self.assertEqual(self.scripts,[])
