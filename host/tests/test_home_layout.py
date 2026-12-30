import json
import os
import stat
from pathlib import Path
import runpy
import tempfile
import unittest
from unittest.mock import patch
import contextlib
import io
import sys

import test_environment as fixtures
import fenced_environment as e
import fenced_guidance as g
import fenced_home_layout as h
import fenced_home_layout_helper as helper
import fenced_model as m
import fenced_observe as o


class LayoutTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);os.chown(self.root,os.getuid(),os.getgid());self.manifest={'capabilities':{}}
    def entry(self,path,**kw): return dict(path=path,kind='folder',owner='session',mode='0700',**kw)
    def layout(self,entries=(),mounts=(),**kw): return h.compute(self.manifest,mounts,declarations=[('fixture',list(entries))],**kw)
    def test_packaged_guidance_only_extras_do_not_declare_layout(self):
        catalog=m.catalog()
        guidance=g.catalog()
        guidance_only=sorted(set(guidance)-set(catalog))
        self.assertIn('kms',guidance_only)  # Real packaged regression, not a mock catalog.
        baseline=h.compute(self.manifest,[])
        for key in guidance_only:
            with self.subTest(extra=key):
                manifest={'capabilities':{},'guidance':{'extras':[key]}}
                self.assertEqual(h.compute(manifest,[]),baseline)
        manifest={'capabilities':{},'guidance':{'extras':sorted(guidance)}}
        h.compute(manifest,[])  # Also cover capability-backed and guidance-only extras together.

    def test_guidance_and_fixture_mounts_and_declarations(self):
        fixture=json.loads((Path(__file__).parent/'fixtures/home-layout/model-capability.json').read_text())
        source=self.root/'source';source.mkdir()
        mounts=[(dst[12:],kind,'core:guidance') for _,dst,kind in g.projections(None) if dst.startswith('/home/agent/')]
        mounts+=h.mount_entries(['--mount',f'type=bind,src={source},destination=/home/agent/.fixture/tools,readonly'],'extra:fixture')
        value=self.layout(fixture['home_layout'],mounts,uid=1000,gid=1000)
        paths={x['path']:x for x in value['entries']}
        for p in ('.claude','.codex','.agents','.pi','.pi/agent','.go-agent-harness/extras'):self.assertIn(p,paths)
        self.assertEqual(paths['.fixture/tools']['kind'],'folder-mountpoint')
        self.assertEqual(paths['.fixture/cache']['mode'],'0750')
        self.assertEqual(value['owner'],{'uid':1000,'gid':1000})
        self.assertEqual(h.mount_entries(['--mount','type=bind,src=/missing,dst=/run/other'],'fixture'),[])
    def test_paths_modes_collisions_and_sources(self):
        for path in ('../bad','/absolute','a//b','a/./b','a\n'):
            with self.subTest(path=path),self.assertRaises(m.Error):self.layout([self.entry(path)])
        for patch_value in ({'mode':'07777'},{'mode':'0600'},{'owner':'root'},{'script':'true'}):
            entry=self.entry('a');entry.update(patch_value)
            with self.assertRaises(m.Error):self.layout([entry])
        with self.assertRaises(m.Error):self.layout([self.entry('a')],[('a','file','mount')])
        with self.assertRaises(m.Error):self.layout([self.entry('a/child')],[('a','folder','mount')])
        with self.assertRaises(m.Error):self.layout([dict(self.entry('a'),kind='folder-mountpoint')])
        with self.assertRaises(m.Error):h.mount_entries(['--mount','type=volume,src=x,dst=/home/agent'],'x')
        with self.assertRaises(m.Error):h.mount_entries(['--mount','type=volume,src=x,dst=/home//agent/a'],'x')
        source=self.root/'link';source.symlink_to(self.root)
        with self.assertRaises(m.Error):h.mount_entries(['--mount',f'type=bind,src={source},dst=/home/agent/a'],'x')
    def test_create_idempotent_modes_and_metadata_only(self):
        value=self.layout([dict(self.entry('a/b'),mode='0750')])
        result=helper.reconcile(str(self.root),value)
        self.assertEqual(result['errors'],[]);self.assertEqual(result['created'],['a','a/b'])
        self.assertEqual((self.root/'a/b').stat().st_mode&0o777,0o750)
        (self.root/'a/opaque').write_text('synthetic sentinel')
        before=(self.root/'a/opaque').stat()
        with patch('builtins.open',side_effect=AssertionError('no content reads')):
            self.assertEqual(helper.reconcile(str(self.root),value)['created'],[])
        self.assertEqual((self.root/'a/opaque').stat(),before)
    def test_symlink_and_file_leaf_refused_before_creation(self):
        target=self.root/'target';target.mkdir();(self.root/'a').symlink_to(target)
        value=self.layout([self.entry('a'),self.entry('b')])
        self.assertIn('symlink',helper.reconcile(str(self.root),value)['errors'][0]['reason'])
        self.assertFalse((self.root/'b').exists())
        (self.root/'a').unlink();(self.root/'a').mkdir();(self.root/'a/file').mkdir()
        value=self.layout([self.entry('b')],[('a/file','file','mount')])
        self.assertIn('file target',helper.reconcile(str(self.root),value)['errors'][0]['reason'])
        self.assertFalse((self.root/'b').exists())
    def test_replaced_directory_refused_before_creation(self):
        (self.root/'a').mkdir();value=self.layout([self.entry('a/b')])
        real=helper.os.stat;count=0
        def swap(path,*args,**kw):
            nonlocal count
            if path=='a':
                count+=1
                if count==2:
                    (self.root/'a').rename(self.root/'old');(self.root/'a').mkdir()
            return real(path,*args,**kw)
        with patch.object(helper.os,'stat',side_effect=swap):result=helper.reconcile(str(self.root),value)
        self.assertTrue(result['errors']);self.assertFalse((self.root/'old/b').exists())
    def test_mountpoint_owner_and_mode_never_require_repair(self):
        (self.root/'agent').mkdir();(self.root/'agent/skills').mkdir()
        value=self.layout(mounts=[('agent/skills','folder','guidance')])
        real=helper.os.stat
        for uid,gid in ((0,0),(2000,3000)):
            def metadata(path,*args,**kw):
                result=real(path,*args,**kw)
                if path=='skills':
                    fields=list(result);fields[0]=stat.S_IFDIR;fields[4]=uid;fields[5]=gid
                    return os.stat_result(fields)
                return result
            with self.subTest(owner=(uid,gid)),patch.object(helper.os,'stat',side_effect=metadata),patch.object(helper.os,'fchown',side_effect=AssertionError('mountpoint must never be repaired')):
                for repair in (False,True):
                    result=helper.reconcile(str(self.root),value,repair=repair)
                    self.assertEqual(result['errors'],[])
                    self.assertEqual(result['root_owned'],[])
                    self.assertEqual(result['repaired'],[])
                    self.assertEqual(result['created'],[])
        (self.root/'agent/skills').rmdir()
        self.assertEqual(helper.reconcile(str(self.root),value)['created'],['agent/skills'])
        (self.root/'agent/skills').rmdir();(self.root/'agent/skills').symlink_to(self.root/'agent')
        self.assertIn('symlink',helper.reconcile(str(self.root),value)['errors'][0]['reason'])

    def test_foreign_owner_and_mode_refused(self):
        (self.root/'a').mkdir(mode=0o500)
        self.assertIn('mode',helper.reconcile(str(self.root),self.layout([self.entry('a')]))['errors'][0]['reason'])


class SessionLayoutTests(unittest.TestCase):
    setUp=fixtures.EnvironmentTests.setUp
    instance=fixtures.EnvironmentTests.instance
    execute=fixtures.EnvironmentTests.execute
    def test_normal_helper_before_session_and_capabilities(self):
        self.execute('create');session=self.execute('session',command='true')
        calls=self.docker.calls
        helpers=[c for c in calls if any(isinstance(v,str) and 'FENCED_HOME_LAYOUT_HELPER' in v for v in c)]
        self.assertEqual(len(helpers),1);args=helpers[0]
        self.assertNotIn('--cap-add',args);self.assertIn(f'{os.getuid()}:{os.getgid()}',args)
        mounts=[args[i+1] for i,a in enumerate(args) if a=='--mount'];self.assertEqual(len(mounts),1)
        self.assertIn('dst=/home/agent',mounts[0]);self.assertNotIn('gomodcache',mounts[0])
        self.assertLess(calls.index(args), next(i for i,c in enumerate(calls) if session['name'] in c))
    def test_conditional_repair_and_active_refusal(self):
        self.execute('create');env=self.instance()
        normal=dict(created=[],repaired=[],root_owned=['.claude'],errors=[],repair_search=False)
        repaired=dict(normal,repaired=['.claude']);done=dict(normal,root_owned=[],created=['.codex'])
        with env.locked(),patch.object(h,'invoke',side_effect=[normal,repaired,done]) as invoke,patch.object(h,'active_sessions',return_value=[]),contextlib.redirect_stderr(io.StringIO()) as notice:
            h.prepare(env,h.layout(env,[]));self.assertEqual(invoke.call_count,3)
            self.assertEqual(invoke.call_args_list[1].kwargs,{'repair':True,'search':False})
        self.assertIn('repaired 1',notice.getvalue())
        with env.locked(),patch.object(h,'invoke',return_value=normal) as invoke,patch.object(h,'active_sessions',return_value=['scratch-session']):
            with self.assertRaisesRegex(e.Conflict,'.claude.*exit environment sessions'):h.prepare(env,h.layout(env,[]))
            self.assertEqual(invoke.call_count,1)
    def test_failed_inventory_never_repairs(self):
        self.execute('create');env=self.instance();normal=dict(created=[],repaired=[],root_owned=['.codex'],errors=[],repair_search=False)
        with env.locked(),patch.object(h,'invoke',return_value=normal) as invoke,patch.object(h,'active_sessions',side_effect=o.InspectionError('unavailable')):
            with self.assertRaises(o.InspectionError):h.prepare(env,h.layout(env,[]))
            self.assertEqual(invoke.call_count,1)
    def test_foreign_owner_exact_repair_command(self):
        self.execute('create');env=self.instance()
        with env.locked():
            env.preflight();value=h.layout(env,[])
            with self.assertRaisesRegex(e.Conflict,'(?s)docker --context default run.*CHOWN.*os.fchown'):
                h.refuse(env,value,{'errors':[{'path':'.codex','reason':'foreign owner 2000:2000'}]})
    def test_report_computed_only_and_no_receipt(self):
        self.execute('create');env=self.instance();before=list(self.docker.calls)
        with env.locked(),patch.object(h,'invoke',side_effect=AssertionError('no helper')):
            value=h.report(env)
        self.assertTrue(value['computed_only']);self.assertIn('NEW-MODE',h.human(value))
        self.assertEqual(before,self.docker.calls)
        self.assertFalse((env.directory/'home-layout.json').exists())

    def test_extra_mount_inventory_reused_for_session(self):
        self.execute('create')
        source=self.root/'fixture-source';source.mkdir()
        argv=['--mount',f'type=bind,src={source},dst=/home/agent/.fixture/tools,readonly']
        with patch.object(h,'extra_mounts',return_value=[('fixture',argv)]) as collect:
            session=self.execute('session',command='true')
        collect.assert_called_once()
        raw=self.docker.objects['container',session['name']]
        self.assertIn('/home/agent/.fixture/tools',[v['Destination'] for v in raw['Mounts']])
        calls=[c for c in self.docker.calls if any(isinstance(v,str) and 'FENCED_HOME_LAYOUT_HELPER' in v for v in c)]
        supplied=json.loads(calls[0][-1])['layout']
        self.assertIn('.fixture/tools',[x['path'] for x in supplied['entries']])

    def test_check_cli_reports_json_and_rejects_mixed_checks(self):
        self.execute('create');instance=self.instance()
        cli=runpy.run_path(str(Path(__file__).parents[1]/'bin/fenced-check'))
        with patch.object(e,'Environment',return_value=instance),patch.object(sys,'argv',['fenced-check','--manifest',str(self.path),'--home-layout','--json']),contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(cli['main'](),0)
        self.assertTrue(json.loads(output.getvalue())['computed_only'])
        with patch.object(sys,'argv',['fenced-check','--manifest',str(self.path),'--home-layout','--go']),contextlib.redirect_stderr(io.StringIO()) as output:
            self.assertEqual(cli['main'](),2)
        self.assertIn('cannot be combined',output.getvalue())

    def test_guidance_only_extra_report_and_session_prepare(self):
        self.manifest['guidance']={'extras':['kms']}
        self.path.write_text(json.dumps(self.manifest))
        self.execute('create');instance=self.instance()
        with instance.locked():
            value=h.report(instance)
        self.assertTrue(value['computed_only'])
        self.assertIn('.claude',[entry['path'] for entry in value['entries']])
        with patch.object(h,'prepare',wraps=h.prepare) as prepare:
            session=self.execute('session',command='true')
        prepare.assert_called_once()
        self.assertTrue(self.docker.objects['container',session['name']]['State']['Running'])
        bundle=instance.directory/'guidance'/session['session_id']
        self.assertTrue((bundle/'skills/kms-run/SKILL.md').is_file())
