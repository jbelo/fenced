"""Manifest execution using fake Docker; no running environments needed."""
import argparse
import contextlib
import importlib.machinery
import io
import subprocess
import copy
import json
import os
from pathlib import Path
import platform
import sys
import tempfile
import unittest
from unittest.mock import patch
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lib'))
import fenced_environment as e
import fenced_model as m
import fenced_observe as o
import fenced_state as s


class FakeDocker:
    context = 'default'
    def __init__(self):
        self.objects = {}; self.calls = []; self.fail_after = None
    def runtime(self): return {'context': self.context, 'daemon_id': 'daemon'}
    def image(self, name): return 'sha256:' + ('b' if 'proxy' in name else 'a') * 64
    def run(self, *args):
        if args[:2] == ('image', 'inspect'): return [{'Config': {'Env': ['PATH=/usr/local/bin:/usr/bin:/bin']}}]
        if args[0] == 'info': return {'OSType': 'linux', 'Architecture': platform.machine()}
        raise AssertionError(args)
    def scan(self):
        values = []
        for (kind, name), raw in self.objects.items():
            values.append({'kind': kind, 'name': name, 'docker_id': raw['Name'] if kind == 'volume' else raw['Id'],
                           'labels': copy.deepcopy(raw['Config']['Labels'] if kind == 'container' else raw['Labels']),
                           'status': raw['State']['Status'] if kind == 'container' else 'created'})
            if kind=='container' and raw['Config']['Labels'].get(o.PREFIX+'role')=='egress':
                values[-1]['policy_layout']='legacy' if any(v.get('Destination')=='/etc/squid/squid.conf' for v in raw.get('Mounts',[])) else 'directory'
        return sorted(values, key=lambda x:(x['kind'], x['name']))
    def inspect(self, kind, names):
        return [copy.deepcopy(next(raw for (k,n), raw in self.objects.items() if k == kind and
                                   (n == name or raw.get('Id') == name))) for name in names]
    def call(self, kind, action, *args, **kwargs):
        self.calls.append((kind, action, *args))
        if action == 'create':
            labels = dict(args[i+1].split('=',1) for i,a in enumerate(args) if a == '--label')
            name = args[args.index('--name')+1] if kind == 'container' else args[-1]
            rid = str(uuid.uuid4())
            raw = {'Id': rid, 'Name': name, 'Labels': labels, 'Driver': 'local' if kind == 'volume' else 'bridge', 'Options': {}}
            if kind == 'network': raw.update(Internal='--internal' in args, EnableIPv6=False, IPAM={'Config':[{'Subnet':args[args.index('--subnet')+1] if '--subnet' in args else '172.22.0.0/24','Gateway':'172.22.0.1'}]}, Containers={})
            if kind == 'container':
                network = args[args.index('--network')+1]
                mounts = []
                for i,a in enumerate(args):
                    if a == '--mount':
                        parts = dict(v.split('=',1) if '=' in v else (v,True) for v in args[i+1].split(','))
                        mounts.append({'Type':parts['type'], 'Name':parts['src'] if parts['type']=='volume' else '', 'Source':parts['src'], 'Destination':parts['dst'], 'RW': not parts.get('readonly')})
                raw.update(Image=next(a for a in args if a.startswith('sha256:')), Config={'Env':[args[i+1] for i,a in enumerate(args) if a=='--env'],'Entrypoint':[args[args.index('--entrypoint')+1]] if '--entrypoint' in args else None,'Cmd':list(args[args.index(next(a for a in args if a.startswith('sha256:')))+1:]),'Labels':labels,'User':args[args.index('--user')+1] if '--user' in args else ''},
                           HostConfig={'SecurityOpt':[args[i+1] for i,a in enumerate(args) if a=='--security-opt'],'Privileged':False,'ReadonlyRootfs':'--read-only' in args,
                             'CapDrop':['ALL'] if '--cap-drop' in args else [],
                             'Tmpfs':dict(args[i+1].split(':',1) for i,a in enumerate(args) if a=='--tmpfs')}, Mounts=mounts,
                           State={'Status':'created','Running':False,'ExitCode':0}, NetworkSettings={'Networks':{network:{'IPAMConfig':{'IPv4Address':args[args.index('--ip')+1]} if '--ip' in args else {}}}})
            self.objects[kind,name] = raw
            if self.fail_after == labels.get(o.PREFIX+'role'):
                self.fail_after=None
                raise o.InspectionError('simulated interruption after creation')
            return rid if kind == 'container' else name
        if kind == 'network' and action == 'connect':
            network, name = args[-2:]
            self.objects['container',name]['NetworkSettings']['Networks'][network]={}
            return ''
        raw = next(raw for (k,n),raw in self.objects.items() if k==kind and (n==args[-1] or raw.get('Id')==args[-1]))
        if action == 'wait': return str(raw['State']['ExitCode'])
        if action == 'start':
            if any('FENCED_HOME_LAYOUT_HELPER' in arg for arg in raw['Config']['Cmd']):
                raw['State'].update(Status='exited',Running=False)
                return json.dumps(dict(created=[],repaired=[],root_owned=[],errors=[],repair_search=False))
            raw['State'].update(Status='exited' if '--attach' in args else 'running', Running='--attach' not in args)
        elif action == 'unpause': raw['State'].update(Status='running',Running=True)
        elif action in ('stop','kill'): raw['State'].update(Status='exited',Running=False)
        elif action == 'rm': del self.objects[kind,raw['Name']]
        else: raise AssertionError((kind,action,args))
        return ''


class EnvironmentTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);self.root=Path(tmp.name).resolve()
        self.home=self.root/'home';self.home.mkdir()
        patcher=patch.dict(os.environ,HOME=str(self.home));patcher.start();self.addCleanup(patcher.stop)
        self.workspace=self.root/'workspace';(self.workspace/'stories/a').mkdir(parents=True)
        self.path=self.root/'dev.yaml'
        self.manifest={'version':1,'runtime':{'context':'default'},'workspace':{'root':str(self.workspace),'writable':['stories']},
                       'image':{'reference':'agent:test','tools':[]},'storage':{'agenthome':'private','gomodcache':'private'},
                       'egress':{'mode':'none'},'capabilities':{}}
        self.path.write_text(json.dumps(self.manifest));self.docker=FakeDocker()
    def instance(self):return e.Environment(self.path,self.docker)
    def execute(self,action,**kw):
        instance=self.instance()
        with instance.locked(creating=action=='create',teardown=action in ('stop','delete')): return getattr(instance,action)(**kw)
    def proxy(self):
        self.manifest['egress']={'mode':'proxy','image':'proxy:test','allow':['example.com','.example.org'],'tcp':[{'host':'specific.example','port':8443}]}
        self.path.write_text(json.dumps(self.manifest))
    def test_create_stopped_and_repeat_preserves_ids(self):
        self.proxy();self.execute('create')
        ids={k:v['Id'] for k,v in self.docker.objects.items()}
        self.assertFalse(any(c[1]=='start' and '--attach' not in c for c in self.docker.calls))
        self.assertFalse(self.execute('create')['created'])
        self.assertEqual(ids,{k:v['Id'] for k,v in self.docker.objects.items()})
    def test_create_recovers_exact_journal_identity(self):
        self.docker.fail_after='agenthome'
        with self.assertRaises(o.InspectionError):self.execute('create')
        ids={k:v['Id'] for k,v in self.docker.objects.items()}
        self.execute('create')
        self.assertTrue(all(self.docker.objects[k]['Id']==v for k,v in ids.items()))
        self.assertFalse((self.instance().directory/'operation.json').exists())
    def test_recovery_refuses_foreign_and_changed_physical_ids(self):
        self.docker.fail_after='agenthome'
        with self.assertRaises(o.InspectionError):self.execute('create')
        raw=next(v for (k,n),v in self.docker.objects.items() if k=='volume')
        raw['Labels'][o.PREFIX+'creation-id']=str(uuid.uuid4())
        before=len(self.docker.calls)
        with self.assertRaises(e.Conflict):self.execute('create')
        self.assertEqual(before,len(self.docker.calls))
    def test_foreign_collision_before_any_mutation(self):
        name=m.resource_name('dev','agenthome')
        self.docker.objects['volume',name]={'Id':'foreign','Name':name,'Labels':{},'Options':{},'Driver':'local'}
        with self.assertRaises(e.Conflict):self.execute('create')
        self.assertEqual(self.docker.calls,[])
    def test_start_stop_and_shell_autostart(self):
        self.execute('create');self.execute('start')
        instance=self.instance();marker=instance.directory/'runtime.json'
        self.assertTrue(json.loads(marker.read_text())['started'])
        self.execute('stop');self.assertFalse(json.loads(marker.read_text())['started'])
        session=self.execute('session',story='a',command='sleep 60')
        self.assertTrue(json.loads(marker.read_text())['started'])
        args=next(c for c in self.docker.calls if c[:2]==('container','create') and session['name'] in c)
        mounts=[args[i+1] for i,a in enumerate(args) if a=='--mount']
        self.assertIn(f'type=bind,src={self.workspace},dst=/workspace,readonly',mounts)
        self.assertIn(f'type=bind,src={self.workspace}/stories/a,dst=/workspace/stories/a',mounts)
        before=marker.read_bytes();calls=len(self.docker.calls)
        with self.assertRaisesRegex(e.Conflict,'--sessions'):self.execute('stop')
        self.assertEqual(marker.read_bytes(),before);self.assertEqual(len(self.docker.calls),calls)
        self.execute('stop',sessions=True)
        self.assertEqual(sum(k[0]=='volume' for k in self.docker.objects),2)
    def test_absent_shell_requires_create(self):
        with self.assertRaisesRegex(e.Conflict,'create'):self.execute('session')
        self.assertEqual(self.docker.calls,[])
    def test_failed_start_marker_and_missing_resources(self):
        self.execute('create')
        with patch.object(e.Environment,'ready',side_effect=e.Conflict('not ready')):
            with self.assertRaises(e.Conflict):self.execute('start')
        self.assertFalse(json.loads((self.instance().directory/'runtime.json').read_text())['started'])
        self.docker.objects.pop(next(k for k in self.docker.objects if k[0]=='volume'))
        before=len(self.docker.calls)
        with self.assertRaises(e.Conflict):self.execute('start')
        self.assertEqual(len(self.docker.calls),before)
    def test_story_escape_rejected_before_autostart(self):
        self.execute('create');before=len(self.docker.calls)
        with self.assertRaises(e.Conflict):self.execute('session',story=str(self.workspace))
        self.assertEqual(len(self.docker.calls),before)
    def test_story_trailing_slashes_and_path_forms_keep_same_workdir_and_grant(self):
        self.execute('create')
        with contextlib.chdir(self.workspace):
            for story in ('a','a/','a//','stories/a/',str(self.workspace/'stories/a')+'/'):
                with self.subTest(story=story):
                    session=self.execute('session',story=story,command='pwd')
                    args=next(c for c in self.docker.calls if c[:2]==('container','create') and session['name'] in c)
                    self.assertIn('/workspace/stories/a',args)
                    self.assertIn(f'type=bind,src={self.workspace}/stories/a,dst=/workspace/stories/a',args)

    def test_missing_story_cli_is_specific_exit_two_without_host_paths_or_mutation(self):
        self.execute('create');before=len(self.docker.calls)
        cli=importlib.machinery.SourceFileLoader('story_cli',str(Path(__file__).resolve().parents[1]/'bin/fenced-environment')).load_module()
        for story,expected in [('missing/','stories/missing'),('stories/missing/','stories/missing'),
                               (str(self.root/'private-missing'),'requested path outside workspace')]:
            with self.subTest(story=story),contextlib.chdir(self.workspace),patch.object(cli.env,'Environment',return_value=self.instance()),contextlib.redirect_stderr(io.StringIO()) as stderr:
                code=cli.main(['shell','--manifest',str(self.path),'--story',story,'--','pwd'])
                self.assertEqual(code,2)
                self.assertEqual(stderr.getvalue().strip(),'story not found: '+expected)
                self.assertNotIn(str(self.root),stderr.getvalue())
        self.assertEqual(len(self.docker.calls),before)

    def test_story_paths_and_symlinks_still_respect_stories_and_writable_boundaries(self):
        (self.workspace/'outside').mkdir()
        (self.workspace/'stories/private').mkdir()
        (self.workspace/'stories/a/escape').symlink_to(self.workspace/'stories/private',target_is_directory=True)
        self.manifest['workspace']['writable']=['stories/a'];self.path.write_text(json.dumps(self.manifest))
        self.execute('create');before=len(self.docker.calls)
        with contextlib.chdir(self.workspace):
            for story in ('outside/','stories/private/','stories/a/escape/',str(self.workspace/'outside'),
                          'stories/a/../../outside/','stories/a/../private/','./','../','/','.'):
                with self.subTest(story=story):
                    with self.assertRaises((e.Conflict,m.Error)):self.execute('session',story=story,command='pwd')
        self.assertEqual(len(self.docker.calls),before)

    def test_gateway_fails_closed_before_mutation(self):
        self.proxy();self.manifest['capabilities']={'gateway':{'mode':'external','endpoint':'http://agent-gateway:8080'}}
        self.manifest['image']['tools']=['agentctl'];self.path.write_text(json.dumps(self.manifest))
        with self.assertRaisesRegex(e.Conflict,'gateway'):self.execute('create')
        self.assertEqual(self.docker.calls,[])
    def test_generated_policy_uses_exact_rules_and_denies_default(self):
        self.proxy();policy=e.squid_policy(self.manifest)
        self.assertIn('example.com .example.org',policy)
        self.assertIn('http_access allow CONNECT tcp_host_0 tcp_port_0',policy)
        self.assertTrue(policy.endswith('http_access deny all\n'))
        self.assertNotIn('.openai.com',policy)
    def test_generate_nonoverwriting_no_docker(self):
        args=argparse.Namespace(env='fresh',manifest=None,workspace=str(self.workspace),image='agent:test',context='default',
                                egress='none',without_gateway=True,gateway_endpoint=None,proxy_image=None,allow=None,writable=['stories'])
        result=e.generate(args);path=Path(result['manifest']);self.assertEqual(m.load_manifest(path)['egress'],{'mode':'none'})
        with self.assertRaises(e.Conflict):e.generate(args)
        self.assertFalse((self.home/'.local/state').exists())

    def test_incomplete_shell_and_stop_report_damage(self):
        self.execute('create');self.execute('start')
        self.docker.objects.pop(next(k for k in self.docker.objects if k[0]=='volume'))
        before=len(self.docker.calls)
        with self.assertRaisesRegex(e.Conflict,'incomplete'):self.execute('session')
        self.assertEqual(len(self.docker.calls),before)
        with self.assertRaisesRegex(e.Conflict,'missing recorded'):self.execute('stop')

    def test_proxy_attachment_crash_resumes_without_replacing_container(self):
        self.proxy();self.docker.fail_after='egress'
        with self.assertRaises(o.InspectionError):self.execute('create')
        cid=next(v['Id'] for (k,n),v in self.docker.objects.items() if k=='container')
        self.execute('create')
        proxy=next(v for (k,n),v in self.docker.objects.items() if k=='container')
        self.assertEqual(proxy['Id'],cid);self.assertEqual(len(proxy['NetworkSettings']['Networks']),2)

    def edit_manifest(self):
        self.path.write_text(json.dumps(self.manifest))

    def test_reconcile_policy_and_modes_preserves_identity_and_data(self):
        self.proxy();self.execute('create')
        record=json.loads((self.instance().directory/'record.json').read_text())
        stable={r['role']:r['id'] for r in record['resources'] if r['role'] in ('internal','agenthome','gomodcache')}
        proxy=self.docker.objects['container',m.resource_name('dev','egress')]['Id']
        self.manifest['egress']['allow']=['new.example'];self.edit_manifest();self.execute('create')
        self.assertEqual(proxy,self.docker.objects['container',m.resource_name('dev','egress')]['Id'])
        self.assertIn('new.example',(self.instance().directory/'egress-policies/squid.conf').read_text())
        self.execute('start');self.execute('stop')
        self.manifest['egress']={'mode':'none'};self.edit_manifest();self.execute('create')
        self.assertFalse(any(k[0]=='container' for k in self.docker.objects))
        self.proxy();self.execute('create')
        final=json.loads((self.instance().directory/'record.json').read_text())
        self.assertEqual(record['environment_id'],final['environment_id'])
        self.assertEqual(stable,{r['role']:r['id'] for r in final['resources'] if r['role'] in stable})

    def test_reconcile_requires_stop_and_rejects_identity_change(self):
        self.execute('create');self.execute('start')
        self.manifest['workspace']['writable']=[];self.edit_manifest();before=len(self.docker.calls)
        self.execute('create')
        self.assertEqual(before,len(self.docker.calls));self.execute('stop')
        self.manifest['runtime']['context']='different';self.edit_manifest();before=len(self.docker.calls)
        with self.assertRaisesRegex(e.Conflict,'identity-breaking'):self.execute('create')
        self.assertEqual(before,len(self.docker.calls))

    def test_reconcile_resumes_after_remove_and_after_new_proxy(self):
        self.proxy();self.execute('create')
        self.manifest['egress']['image']='proxy:changed';self.edit_manifest()
        original=self.docker.call
        def interrupted(kind,action,*args,**kw):
            value=original(kind,action,*args,**kw)
            if action=='rm':raise o.InspectionError('crash after removal')
            return value
        with patch.object(self.docker,'call',side_effect=interrupted):
            with self.assertRaises(o.InspectionError):self.execute('create')
        self.docker.fail_after='egress'
        with self.assertRaises(o.InspectionError):self.execute('create')
        cid=self.docker.objects['container',m.resource_name('dev','egress')]['Id']
        self.execute('create')
        self.assertEqual(cid,self.docker.objects['container',m.resource_name('dev','egress')]['Id'])
        self.assertFalse((self.instance().directory/'operation.json').exists())

    def test_pending_reconciliation_refuses_new_active_service(self):
        self.proxy();self.execute('create')
        self.manifest['egress']['image']='proxy:changed';self.edit_manifest()
        self.docker.fail_after='egress'
        with self.assertRaises(o.InspectionError):self.execute('create')
        raw=self.docker.objects['container',m.resource_name('dev','egress')]
        raw['State'].update(Status='running',Running=True)
        before=len(self.docker.calls)
        with self.assertRaisesRegex(e.Conflict,'stop services'):self.execute('create')
        self.assertEqual(before,len(self.docker.calls))

    def test_reconcile_foreign_replacement_is_never_removed(self):
        self.proxy();self.execute('create')
        self.manifest['egress']={'mode':'none'};self.edit_manifest()
        original=self.docker.call
        def interrupted(kind,action,*args,**kw):
            value=original(kind,action,*args,**kw)
            if action=='rm':raise o.InspectionError('crash after removal')
            return value
        with patch.object(self.docker,'call',side_effect=interrupted):
            with self.assertRaises(o.InspectionError):self.execute('create')
        name=m.resource_name('dev','egress')
        self.docker.objects['container',name]={'Id':'foreign','Name':name,'Config':{'Labels':{}},'State':{'Status':'created'}}
        before=len(self.docker.calls)
        with self.assertRaises(e.Conflict):self.execute('create')
        self.assertEqual(before,len(self.docker.calls))

    def test_stop_sessions_tolerates_shell_removal_but_not_inspection_failure(self):
        self.proxy();self.execute('create');session=self.execute('session',command='sleep 40')
        call=self.docker.call;inspect=self.docker.inspect
        def racing_call(kind, action, *args, **kw):
            result=call(kind,action,*args,**kw)
            if action=='stop' and args[-1]==session['id']:
                call('container','rm',session['id'])
            return result
        def missing_inspect(kind, names):
            try:return inspect(kind,names)
            except StopIteration:raise o.InspectionError('removed by shell')
        with patch.object(self.docker,'call',side_effect=racing_call),patch.object(self.docker,'inspect',side_effect=missing_inspect):
            result=self.execute('stop',sessions=True)
        self.assertIsNone(result['sessions'][0]['exit_code'])
        self.assertFalse(any(v.get('State',{}).get('Running') for v in self.docker.objects.values()))
        instance=self.instance()
        with patch.object(self.docker,'inspect',side_effect=o.InspectionError('failed')),patch.object(self.docker,'scan',side_effect=o.InspectionError('failed')):
            with self.assertRaises(o.InspectionError):instance.session_raw(session['id'])

    def test_shell_tolerates_stop_removing_exact_session(self):
        cli=importlib.machinery.SourceFileLoader('environment_cli_race',str(Path(__file__).resolve().parents[1]/'bin/fenced-environment')).load_module()
        self.execute('create');instance=self.instance();call=self.docker.call;inspect=self.docker.inspect
        def logs(args,**kw):
            cid=args[-1];call('container','stop',cid);call('container','rm',cid)
            return subprocess.CompletedProcess(args,0)
        def missing_call(*args,**kw):
            try:return call(*args,**kw)
            except StopIteration:raise o.InspectionError('removed by stop')
        def missing_inspect(*args):
            try:return inspect(*args)
            except StopIteration:raise o.InspectionError('removed by stop')
        with patch.object(cli.env,'Environment',return_value=instance),patch.object(cli.subprocess,'run',side_effect=logs),patch.object(self.docker,'call',side_effect=missing_call),patch.object(self.docker,'inspect',side_effect=missing_inspect):
            self.assertEqual(cli.main(['shell','--manifest',str(self.path),'--','sleep','40']),0)

    def test_explicit_cli_command_waits_and_propagates_exit(self):
        cli=importlib.machinery.SourceFileLoader('environment_cli',str(Path(__file__).resolve().parents[1]/'bin/fenced-environment')).load_module()
        self.execute('create')
        instance=self.instance()
        def logs(args,**kwargs):
            self.assertIn('--follow',args)
            raw=next(v for (k,n),v in self.docker.objects.items() if k=='container' and v['Id']==args[-1])
            raw['State'].update(Status='exited',Running=False,ExitCode=7)
            return subprocess.CompletedProcess(args,0)
        with patch.object(cli.env,'Environment',return_value=instance),patch.object(cli.subprocess,'run',side_effect=logs):
            code=cli.main(['shell','--manifest',str(self.path),'--','bash','-c','exit 7'])
        self.assertEqual(code,7)
        self.assertTrue(any(c[1]=='wait' for c in self.docker.calls))
        self.assertFalse(any(k[0]=='container' for k in self.docker.objects))


if __name__=='__main__':unittest.main()
