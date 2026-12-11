"""Manifest-selected guidance, immutable snapshots and projection safety."""
import copy
import json
import os
import shlex
from pathlib import Path
import tempfile
from unittest.mock import patch

import test_environment as fixtures
import fenced_guidance as g
import fenced_model as m
import fenced_observe as o


class GuidanceTests(fixtures.EnvironmentTests):
    def setUp(self):
        with patch.object(tempfile, 'tempdir', '/private/tmp'): super().setUp()
        self.context = self.root/'context'; self.context.mkdir()

    def skill(self, name='owner-example', body='Owner instructions'):
        folder = self.context/name; folder.mkdir(exist_ok=True)
        (folder/'SKILL.md').write_text(f'---\nname: {name}\ndescription: Owner skill\n---\n{body}\n')
        return folder

    def select(self):
        self.manifest['context']=[{'source':str(self.context),'name':'personal','skills':'.'}]
        self.path.write_text(json.dumps(self.manifest))
        return self.instance().manifest

    def test_host_entry_facts_mac_vm_and_shell_quoting(self):
        for host in ('/Users/operator/project space', '/home/ubuntu/workspace'):
            with self.subTest(host=host):
                manifest=copy.deepcopy(self.instance().manifest)
                manifest['workspace']['root']=host
                story=Path(host)/"stories/sc-owner's review"
                guide=g.assemble(manifest, environment='dev', story_path=story)['guide'].decode()
                self.assertIn('Environment name: `dev`',guide)
                self.assertIn(f'Host workspace root: `{host}`',guide)
                command=guide.split('```sh\n')[1].split('\n```')[0]
                self.assertEqual(shlex.split(command),['fenced','shell','--env','dev','--story',str(story)])
                self.assertIn('run on the host, not in this session',guide)
                self.assertIn('does not launch Pi',guide)
                meta=g.assemble(manifest,environment='dev')['guide'].decode()
                template=meta.split('```sh\n')[1].split('\n```')[0]
                self.assertEqual(shlex.split(template)[-1],host+'/stories/<story>')
                self.assertIn('replace <story>',meta)

    def test_actual_story_session_bundle_has_validated_host_entry(self):
        self.execute('create')
        session=self.execute('session',story='a/',command='true')
        bundle=self.instance().directory/'guidance'/session['session_id']
        guide=(bundle/'AGENTS.md').read_text()
        command=guide.split('```sh\n')[1].split('\n```')[0]
        self.assertEqual(shlex.split(command),['fenced','shell','--env',self.instance().name,
                                             '--story',str(self.workspace/'stories/a')])
        self.assertNotIn('replace <story>',guide)

    def test_selected_extras_and_core(self):
        self.manifest['capabilities']={'openbao':{'mode':'managed','start':'on-demand'}}
        self.manifest['guidance']={'extras':['kms']}
        self.manifest['feedback']='outbox'
        self.path.write_text(json.dumps(self.manifest))
        result=g.assemble(self.instance().manifest)
        self.assertEqual(set(result['skills']), {'openbao-connect','kms-connect','kms-run','fenced-outbox'})
        guide=result['guide'].decode()
        for text in ('/workspace/stories', '/outbox', 'on-demand', 'openbao', 'BAO_ADDR'): self.assertIn(text,guide)
        for text in ('redpanda', 'cassandra', 'go-agent-openbao', 'BAO_TOKEN='): self.assertNotIn(text,guide)
        result=g.assemble(m.normalize(fixtures.EnvironmentTests.instance(self).manifest,self.path))
        self.assertIn('kms-run',result['skills'])
        self.assertNotIn('fenced-outbox',g.assemble({**self.manifest,'capabilities':{},'feedback':'off'})['skills'])

    def test_every_shipped_fragment_and_skill_renders(self):
        for key,(path,desc,capability) in g.catalog().items():
            value=copy.deepcopy(self.manifest)
            if capability:
                value['capabilities']={key:{'mode':'managed','version':'1','start':'on-demand'}}
            else: value['guidance']={'extras':[key]}
            with self.subTest(extra=key):
                rendered=g.assemble(value)
                self.assertEqual(set(rendered['skills']),
                                 {g.metadata((path / skill / 'SKILL.md').read_bytes()) for skill in desc['guidance']['skills']})
                self.assertTrue(rendered['guide'])

    def test_story_setup_is_valid_without_workflow_skills(self):
        names={'story-review-setup','story-implementation-setup'}
        self.assertFalse(names & set(g.assemble(self.instance().manifest)['skills']))
        self.manifest['guidance']={'extras':['story-setup']}
        self.path.write_text(json.dumps(self.manifest))
        manifest=self.instance().manifest
        self.assertEqual(g.inventory(manifest),[])
        self.assertIn('supplies no workflow skills',g.assemble(manifest)['guide'].decode())
        for name in names:self.skill(name, 'Synthetic owner workflow')
        manifest=self.select()
        rendered=g.assemble(manifest)
        self.assertEqual(set(rendered['skills']),names)
        self.assertTrue(all(origin=='context:personal' for origin in rendered['origins'].values()))
        registry=(Path(__file__).resolve().parents[2]/'extras/agent-skills.list').read_text()
        self.assertNotIn('story-setup/skills/',registry)

    def test_snapshot_is_immutable_and_includes_resources(self):
        folder=self.skill();(folder/'reference.txt').write_text('before')
        manifest=self.select(); result=g.assemble(manifest)
        (folder/'reference.txt').write_text('after')
        self.assertEqual(result['skills']['owner-example']['reference.txt'],b'before')
        self.assertEqual(g.inventory(manifest),[{'name':'owner-example','source':'context:personal'}])

    def test_clashes_reserved_names_symlinks_modes_and_writes(self):
        folder=self.skill('openbao-connect')
        with self.assertRaisesRegex(m.Error,'reserved'):g.assemble(self.select())
        (folder/'SKILL.md').unlink();folder.rmdir();folder=self.skill()
        (folder/'link').symlink_to(folder/'SKILL.md')
        with self.assertRaisesRegex(m.Error,'symlink'):g.assemble(self.select())
        (folder/'link').unlink();(folder/'SKILL.md').chmod(0o666)
        with self.assertRaisesRegex(m.Error,'permissions'):g.assemble(self.select())
        (folder/'SKILL.md').chmod(0o644)
        with self.assertRaisesRegex(m.Error,'writable'):g.owner_skills(self.select()['context'][0],[folder])
        manifest=self.select();manifest['context'].append({**manifest['context'][0],'name':'again'})
        with self.assertRaisesRegex(m.Error,'clash'):g.assemble(manifest)

    def test_limits_and_metadata(self):
        folder=self.skill();manifest=self.select()
        (folder/'large').write_bytes(b'x'*(g.FILE_LIMIT+1))
        with self.assertRaisesRegex(m.Error,'limit'):g.assemble(manifest)
        (folder/'large').unlink();(folder/'SKILL.md').write_text('no metadata')
        with self.assertRaisesRegex(m.Error,'frontmatter'):g.assemble(manifest)
        for path in ('../outside','/absolute','a/../b','a//b'):
            with self.assertRaises(m.Error):g.safe_relative(path)
        self.assertEqual(g.render('{alias} ${{HOME}}',{'alias':'service'}),'service ${HOME}')
        with self.assertRaisesRegex(m.Error,'token'):g.render('{secret}',{})

    def test_explicit_home_skill_leaf_only(self):
        folder=self.home/'.agents/skills/owner-example';folder.mkdir(parents=True)
        (folder/'SKILL.md').write_text('---\nname: owner-example\ndescription: Owner example\n---\nOwner text\n')
        self.manifest['context']=[{'source':str(folder.parent),'name':'personal','skills':'.'}]
        self.assertIn('owner-example',g.assemble(m.normalize(self.manifest,self.path))['skills'])
        self.manifest['context'][0].pop('skills')
        with self.assertRaisesRegex(m.Error,'protected'):m.normalize(self.manifest,self.path)
        self.manifest['context'][0].update(source=str(folder.parent.parent),skills='skills')
        with self.assertRaisesRegex(m.Error,'protected'):m.normalize(self.manifest,self.path)

    def test_manifest_validation_and_classification(self):
        before=m.normalize(self.manifest,self.path)
        self.manifest['guidance']={'extras':['kms']}
        after=m.normalize(self.manifest,self.path)
        self.assertEqual(m.changes(before,after),[{'field':'guidance','class':'new-sessions-only'}])
        self.assertEqual(m.desired('dev',before),m.desired('dev',after))
        self.manifest['guidance']={'extras':['openbao']}
        with self.assertRaisesRegex(m.Error,'guidance-only'):m.normalize(self.manifest,self.path)
        self.manifest.pop('guidance');self.manifest['context']=[{'source':str(self.context),'name':'fenced'}]
        with self.assertRaisesRegex(m.Error,'reserved'):m.normalize(self.manifest,self.path)

    def test_session_projections_and_cleanup(self):
        self.skill();self.select();self.execute('create')
        session=self.execute('session',command='true')
        raw=self.docker.objects['container',session['name']]
        bundle=self.instance().directory/'guidance'/session['session_id']
        self.assertTrue((bundle/'skills/owner-example/SKILL.md').exists())
        targets={r['Destination']:r for r in raw['Mounts']}
        for target in ['/context/fenced', *['/home/agent/'+p for p in g.SKILL_TARGETS+g.EMPTY_TARGETS+g.INSTRUCTION_TARGETS+g.LEGACY_TARGETS]]:
            self.assertFalse(targets[target]['RW'])
        self.assertEqual(json.loads((bundle/'bundle.json').read_text())['session_id'],session['session_id'])
        self.execute('stop',sessions=True)
        self.assertFalse(bundle.exists())

    def test_invalid_guidance_refused_before_docker_mutation(self):
        self.execute('create');self.skill('openbao-connect');self.select()
        before=len(self.docker.calls)
        with self.assertRaisesRegex(m.Error,'reserved'):self.execute('session')
        self.assertEqual(len(self.docker.calls),before)

    def test_plan_command_lists_declared_skill_set(self):
        import contextlib, io, runpy
        self.skill();self.select()
        cli=runpy.run_path(str(Path(__file__).resolve().parents[1]/'bin/fenced-model'))
        output=io.StringIO()
        with contextlib.redirect_stdout(output):code=cli['main'](['plan','--manifest',str(self.path)])
        self.assertEqual(code,0)
        self.assertEqual(json.loads(output.getvalue())['guidance']['skills'],[{'name':'owner-example','source':'context:personal'}])
        self.assertFalse(self.instance().directory.exists())

    def test_projection_target_failure_is_actionable(self):
        import fenced_environment as e
        self.execute('create');env=self.instance()
        with patch.object(env,'ephemeral',side_effect=e.Conflict('probe failed')):
            with self.assertRaisesRegex(e.Conflict,'projection target'):g.check_targets(env)

    def test_cleanup_keeps_live_and_unknown_sessions(self):
        self.execute('create');session=self.execute('session',command='true')
        env=self.instance();bundle=env.directory/'guidance'/session['session_id']
        with env.locked():
            g.cleanup(env,env.record['environment_id']);self.assertTrue(bundle.exists())
            with patch.object(self.docker,'scan',side_effect=o.InspectionError('unavailable')):
                with self.assertRaises(o.InspectionError):g.cleanup(env,env.record['environment_id'])
            self.assertTrue(bundle.exists())
            self.docker.objects.pop(('container',session['name']))
            g.cleanup(env,env.record['environment_id']);self.assertFalse(bundle.exists())

for name in list(fixtures.EnvironmentTests.__dict__):
    if name.startswith('test_') and name not in GuidanceTests.__dict__:setattr(GuidanceTests,name,None)
