"""Gateway helper contract fixtures. No provider, credential or Docker access."""
import copy
import json
from pathlib import Path
import unittest
import uuid
from unittest.mock import patch

import test_environment as base
import fenced_environment as e
import fenced_model as m
import fenced_observe as o
import fenced_state as state


class GatewayTests(unittest.TestCase):
    setUp = base.EnvironmentTests.setUp
    execute = base.EnvironmentTests.execute
    proxy = base.EnvironmentTests.proxy
    edit_manifest = base.EnvironmentTests.edit_manifest

    def instance(self):
        instance=e.Environment(self.path,self.docker)
        instance.adapters['gateway'].runner=self.helper
        return instance

    def configure(self):
        self.proxy()
        self.manifest['capabilities']={'gateway':{'mode':'external','endpoint':'http://agent-gateway:8080'}}
        self.manifest['image']['tools']=['agentctl'];self.edit_manifest()
        directory=self.home/'.local/libexec';directory.mkdir(parents=True)
        for name in ('agent-gateway-provision','agent-gateway-access'):
            path=directory/name;path.write_text('#!/bin/sh\nexit 1\n');path.chmod(0o700)
        self.calls=[];self.enrollment=None;self.attached=False;self.running=True;self.maintenance=False;self.conflicts=[]
        self.fail=None

    def helper(self, executable, args):
        self.calls.append((executable,args))
        verb=args[0]
        if self.fail==verb:raise o.InspectionError('helper unavailable')
        def arg(key):return args[args.index('--'+key)+1]
        self.assertIn('--invoked-by-fenced',args)
        if verb=='ensure':
            if self.enrollment is None:
                self.enrollment={'version':1,'environment_id':arg('environment-id'),'enrollment_id':str(uuid.uuid4()),
                    'instance_id':str(uuid.uuid4()),'container_id':'gateway-container','internal_network_id':arg('network-id'),
                    'outbound_network_id':'gateway-outbound','address':arg('address'),'endpoint':'http://agent-gateway:8080',
                    'credentials':arg('credentials') if '--credentials' in args else 'shared'}
                self.attached=True
            elif '--credentials' in args and arg('credentials')!=self.enrollment['credentials']:
                raise e.Conflict('credentials conflict')
            return copy.deepcopy(self.enrollment)
        self.assertEqual(arg('enrollment-id'),self.enrollment['enrollment_id'])
        if verb=='attach':self.attached=True
        if verb=='detach':self.attached=False
        binding=self.enrollment
        networks={'outbound':{'NetworkID':binding['outbound_network_id']}}
        if self.attached:networks['internal']={'NetworkID':binding['internal_network_id'],'IPAddress':binding['address'],'Aliases':['agent-gateway']}
        self.docker.objects['container','external-gateway']={'Id':binding['container_id'],'Name':'external-gateway',
            'Config':{'Labels':{'io.agent-gateway.instance-id':binding['instance_id'],'io.agent-gateway.consumer-environment-id':binding['environment_id']}},
            'HostConfig':{},'Mounts':[],'State':{'Status':'running' if self.running else 'exited','Running':self.running},
            'NetworkSettings':{'Networks':networks}}
        return {k:v for k,v in self.enrollment.items() if k!='credentials'} | {
            'identity_match':True,'attached':self.attached,'running':self.running,'maintenance':self.maintenance,'conflicts':self.conflicts}

    def test_create_start_session_stop_binding_and_scope(self):
        self.configure();self.execute('create',credentials='dedicated')
        binding=json.loads((self.instance().directory/'gateway-binding.json').read_text())
        self.assertNotIn('credentials',binding)
        self.assertEqual((self.instance().directory/'gateway-binding.json').stat().st_mode & 0o777,0o600)
        self.assertEqual(self.calls[0][0],'agent-gateway-provision')
        self.execute('create')
        ensure=[args for executable,args in self.calls if args[0]=='ensure']
        self.assertNotIn('--credentials',ensure[-1])
        session=self.execute('session',command='sleep 40')
        container=next(c for c in self.docker.calls if c[:2]==('container','create') and session['name'] in c)
        self.assertIn('NO_PROXY=localhost,127.0.0.1,session-'+session['session_id'].replace('-','')+',agent-gateway',container)
        before=len(self.calls)
        with self.assertRaises(e.Conflict):self.execute('stop')
        self.assertEqual(before,len(self.calls))
        self.execute('stop',sessions=True);self.assertFalse(self.attached)
        self.assertTrue((self.instance().directory/'gateway-binding.json').exists())
        record=json.loads((self.instance().directory/'record.json').read_text())
        self.assertNotIn('gateway-container',json.dumps(record))
        self.assertEqual(sum(args[0]=='ensure' for _,args in self.calls),2)

    def test_gateway_failure_closes_admission_without_reprovision(self):
        self.configure();self.execute('create');self.execute('start')
        self.running=False;before=len(self.docker.calls)
        with self.assertRaises(e.Conflict):self.execute('session')
        self.assertFalse(json.loads((self.instance().directory/'runtime.json').read_text())['started'])
        self.assertEqual(before,len(self.docker.calls))
        with self.assertRaises(e.Conflict):self.execute('start')
        self.assertEqual(sum(args[0]=='ensure' for _,args in self.calls),1)

    def test_incomplete_ensure_retries_same_address_and_identity(self):
        self.configure();self.fail='ensure'
        with self.assertRaises(o.InspectionError):self.execute('create')
        request=(self.instance().directory/'gateway-request.json').read_bytes()
        self.fail=None;self.execute('create')
        self.assertEqual(request,(self.instance().directory/'gateway-request.json').read_bytes())
        self.assertFalse((self.instance().directory/'operation.json').exists())

    def test_gateway_remove_detaches_and_keeps_external_binding(self):
        self.configure();self.execute('create');binding=(self.instance().directory/'gateway-binding.json').read_bytes()
        self.manifest['capabilities']={};self.edit_manifest();self.execute('create')
        self.assertFalse(self.attached)
        self.assertEqual(binding,(self.instance().directory/'gateway-binding.json').read_bytes())
        self.manifest['capabilities']={'gateway':{'mode':'external','endpoint':'http://agent-gateway:8080'}};self.edit_manifest();self.execute('create')
        self.assertEqual(binding,(self.instance().directory/'gateway-binding.json').read_bytes())

    def test_identity_conflicts_maintenance_and_probe_failure(self):
        self.configure();self.execute('create')
        self.maintenance=True
        with self.assertRaises(e.Conflict):self.execute('start')
        self.maintenance=False;self.conflicts=['wrong attachment']
        with self.assertRaises(e.Conflict):self.execute('start')
        self.conflicts=[]
        with patch.object(e.Environment,'ephemeral',side_effect=e.Conflict('readiness failed')):
            with self.assertRaises(e.Conflict):self.execute('start')
        self.assertFalse(json.loads((self.instance().directory/'runtime.json').read_text())['started'])
        self.enrollment['container_id']='replacement'
        with self.assertRaises(e.Conflict):self.execute('start')

    def test_busy_and_failed_detach_keep_binding(self):
        self.configure();self.execute('create');self.execute('start')
        self.fail='detach'
        with self.assertRaises(o.InspectionError):self.execute('stop')
        self.assertTrue((self.instance().directory/'gateway-binding.json').exists())
        instance=self.instance()
        with instance.locked():
            instance.adapters['gateway'].runner=lambda *a: (_ for _ in ()).throw(state.Busy('busy'))
            with self.assertRaises(state.Busy):instance.start()
        self.assertFalse(json.loads((instance.directory/'runtime.json').read_text())['started'])

    def test_add_gateway_and_failed_ensure_keep_applied_snapshot(self):
        base.EnvironmentTests.execute(self,'create')
        before=json.loads((self.instance().directory/'record.json').read_text())
        self.configure();self.fail='ensure'
        with self.assertRaises(o.InspectionError):self.execute('create')
        record=json.loads((self.instance().directory/'record.json').read_text())
        self.assertEqual(record['manifest']['capabilities'],{})
        self.fail=None;self.execute('create')
        record=json.loads((self.instance().directory/'record.json').read_text())
        self.assertIn('gateway',record['manifest']['capabilities'])
        self.assertEqual(before['environment_id'],record['environment_id'])
        self.assertEqual([r for r in before['resources'] if r['kind']=='volume'],[r for r in record['resources'] if r['kind']=='volume'])
        self.assertNotEqual(next(r['id'] for r in before['resources'] if r['role']=='internal'),next(r['id'] for r in record['resources'] if r['role']=='internal'))
        with self.assertRaises(e.Conflict):self.execute('create',credentials='dedicated')

    def test_readiness_checks_actual_container_not_just_helper_claim(self):
        self.configure();self.execute('create')
        instance=self.instance()
        helper=self.helper
        def lying_helper(executable,args):
            value=helper(executable,args)
            if args[0]=='inspect':
                self.docker.objects['container','external-gateway']['Config']['Labels']['io.agent-gateway.instance-id']=str(uuid.uuid4())
            return value
        with instance.locked():
            instance.adapters['gateway'].runner=lying_helper
            with self.assertRaisesRegex(e.Conflict,'identity mismatch'):instance.start()
        self.assertFalse(json.loads((instance.directory/'runtime.json').read_text())['started'])

    def test_delete_confirms_detach_preserves_provider_and_binding(self):
        self.configure();self.execute('create');self.execute('start')
        self.fail='detach';before={k:v['Id'] for k,v in self.docker.objects.items()}
        with self.assertRaises(o.InspectionError):self.execute('delete')
        self.assertEqual(before,{k:v['Id'] for k,v in self.docker.objects.items()})
        self.fail=None;self.execute('delete')
        self.assertFalse(self.attached)
        self.assertIn(('container','external-gateway'),self.docker.objects)
        self.assertTrue((self.instance().directory/'gateway-binding.json').exists())
        self.execute('delete')

    def test_retained_gateway_recreate_keeps_network_and_enrollment(self):
        import fenced_live
        self.configure();self.execute('create');self.execute('start')
        before=copy.deepcopy(self.enrollment)
        self.execute('delete');self.assertFalse(self.attached)
        result,code=fenced_live.plan(self.path,docker=self.docker)
        self.assertEqual(code,0,result);self.assertEqual(result['plan']['state'],'retained')
        self.assertFalse(any(k=='container' and n!='external-gateway' for k,n in self.docker.objects))
        self.execute('create');self.execute('start');self.assertEqual(before,self.enrollment)
        self.assertTrue(self.attached)
        self.execute('delete',purge=True)
        self.assertFalse(any(k=='network' for k,n in self.docker.objects))
        self.assertIn(('container','external-gateway'),self.docker.objects)

    def test_retained_network_with_foreign_endpoint_requires_release(self):
        self.configure();self.execute('create')
        raw=next(v for (k,n),v in self.docker.objects.items() if k=='network' and v['Internal'])
        raw['Containers']={'foreign':{'Name':'not-owned'}}
        with self.assertRaisesRegex(e.Conflict,'endpoints'):self.execute('delete')
        self.assertTrue((self.instance().directory/'operation.json').exists())
        raw['Containers']={};self.execute('delete');self.execute('create')

    def test_stopped_foreign_reference_blocks_retention_and_reuse(self):
        self.configure();self.execute('create');self.execute('delete')
        network=self.enrollment['internal_network_id']
        self.docker.objects['container','foreign']={'Id':'foreign','Name':'foreign','Config':{'Labels':{}},
            'State':{'Status':'exited','Running':False},'NetworkSettings':{'Networks':{'retained':{'NetworkID':network}}}}
        calls=len(self.docker.calls)
        with self.assertRaisesRegex(e.Conflict,'reference'):self.execute('create')
        self.assertEqual(calls,len(self.docker.calls))
        with self.assertRaisesRegex(e.Conflict,'reference'):self.execute('delete')
        del self.docker.objects['container','foreign'];self.execute('delete');self.execute('create')

    def test_purge_archives_binding_without_removing_provider(self):
        self.configure();self.execute('create')
        binding=json.loads((self.instance().directory/'gateway-binding.json').read_text())
        self.execute('delete',purge=True)
        self.assertIn(('container','external-gateway'),self.docker.objects)
        directory=self.instance().directory
        self.assertFalse((directory/'gateway-binding.json').exists())
        archive=directory/('retired-'+binding['environment_id']+'-gateway-binding.json')
        self.assertEqual(json.loads(archive.read_text()),binding)
        self.assertFalse((directory/'record.json').exists())

    def test_transport_codes_invalid_json_and_bounded_output(self):
        self.configure();adapter=self.instance().adapters['gateway']
        invoke=adapter.__class__.__init__.__globals__['invoke']
        helper=self.home/'.local/libexec/agent-gateway-access'
        for code,exception in [(1,o.InspectionError),(2,m.Error),(3,e.Conflict),(4,state.Busy)]:
            helper.write_text('#!/bin/sh\nexit '+str(code)+'\n')
            with self.assertRaises(exception):invoke('agent-gateway-access',['inspect'])
        helper.write_text('#!/bin/sh\nprintf invalid\n')
        with self.assertRaises(o.InspectionError):invoke('agent-gateway-access',['inspect'])
        helper.write_text('#!/bin/sh\n/usr/bin/head -c 70000 /dev/zero\n')
        with self.assertRaises(e.Conflict):invoke('agent-gateway-access',['inspect'])
        helper.write_text('#!/bin/sh\nprintf \'{"version":1}\'\n')
        self.assertEqual(invoke('agent-gateway-access',['inspect']),{'version':1})


if __name__=='__main__':unittest.main()
