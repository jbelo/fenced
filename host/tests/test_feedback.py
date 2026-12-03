"""Synthetic HOME, fake Docker and scratch inbox only."""
import base64
import copy
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

import test_environment as base
import fenced_feedback as f
import fenced_model as m
import fenced_state as state

DRAFT = b'---\nstory: Test feedback\npriority: medium\n---\nA useful observation.\n'


class FeedbackTests(unittest.TestCase):
    def setUp(self):
        base.EnvironmentTests.setUp(self)
        directory = self.home / '.config/fenced/environments'
        directory.mkdir(parents=True, mode=0o700)
        self.path = directory / 'dev.yaml'
        self.path.write_text(json.dumps(self.manifest))
        self.path.chmod(0o600)
        # Subprocess protocol fixtures also inherit this unavailable Docker stub;
        # collection tests never consult a real daemon.
        bin_dir=self.home/'bin'; bin_dir.mkdir()
        docker=bin_dir/'docker'; docker.write_text('#!/bin/sh\nexit 1\n'); docker.chmod(0o700)
        environment=patch.dict(os.environ, PATH=str(bin_dir)+os.pathsep+os.environ['PATH'])
        environment.start(); self.addCleanup(environment.stop)
    instance = base.EnvironmentTests.instance
    execute = base.EnvironmentTests.execute

    def setup_outbox(self):
        self.manifest['feedback'] = 'outbox'
        self.path.write_text(json.dumps(self.manifest))
        self.execute('create')
        session = self.execute('session', story='a', command='true')
        self.directory = self.instance().directory
        self.outbox = self.directory / 'outbox' / session['session_id']
        self.hubspace = self.home / 'hub'; self.hubspace.mkdir()
        self.config_path = self.home / '.config/fenced/hub.yaml'
        self.config_path.write_text(json.dumps({'version': 1, 'workspace': str(self.hubspace)}))
        self.config_path.chmod(0o600)
        self.config = f.config(self.config_path)
        return session

    def write(self, name='test.md', content=DRAFT):
        (self.outbox / name).write_bytes(content)

    def test_isolated_mount_and_default_off(self):
        self.execute('create'); first = self.execute('session', command='true')
        args = next(c for c in self.docker.calls if c[:2] == ('container','create') and first['name'] in c)
        self.assertNotIn('/outbox', str(args))
        session = self.setup_outbox()
        second = self.execute('session', command='true')
        args = next(c for c in self.docker.calls if c[:2] == ('container','create') and session['name'] in c)
        self.assertIn(f'type=bind,src={self.outbox},dst=/outbox,bind-recursive=disabled', args)
        self.assertNotIn(second['session_id'], str(args))
        self.assertEqual(self.outbox.stat().st_mode & 0o777, 0o700)
        provenance = f.read(self.directory/'feedback/sessions'/ (session['session_id']+'.json'))
        self.assertEqual(provenance['story_path'], 'stories/a')
        self.assertEqual(m.changes({**self.manifest, 'feedback':'off'}, self.manifest)[0]['class'], 'new-sessions-only')

    def test_collect_metadata_collision_resend_and_no_resurrection(self):
        self.setup_outbox(); self.write(); self.write('second.md')
        result = f.collect(self.config)
        self.assertEqual(result['code'], 0, result)
        files = sorted((self.hubspace/'inbox').glob('*.md'))
        self.assertEqual(len(files), 2)
        self.assertTrue(any('-2.md' in p.name for p in files))
        text = files[0].read_text()
        self.assertIn('status: inbox', text); self.assertIn('story_path: stories/a', text)
        self.assertEqual(list(self.outbox.iterdir()), [])
        self.write(); files[0].unlink()  # Curated/deleted tickets are never resurrected.
        result = f.collect(self.config)
        self.assertEqual(result['sources'][0]['duplicate'], 1)
        self.assertEqual(len(list((self.hubspace/'inbox').glob('*.md'))), 1)

    def test_dropped_ack_snapshot_immutable(self):
        self.setup_outbox(); self.write()
        with f.lock('source'):
            source = f.Source(); source.capture(); item = source.pending()[0]
            self.write(content=DRAFT.replace(b'observation', b'changed'))
            with f.lock('hub'):
                hub = f.Hub(self.config)
                self.assertFalse(hub.file(item)[1]); self.assertTrue(hub.file(item)[1])
            source.ack([{'id':item['id'],'outcome':'filed'}], {item['id']})
            self.assertEqual(source.pending(), [])
        self.assertEqual(len(list((self.hubspace/'inbox').glob('*.md'))), 1)
        self.assertIn(b'observation', base64.b64decode(item['content_base64']))

    def test_validation_and_unsafe_entries_quarantined(self):
        self.setup_outbox()
        for name, data in [('bad.md', b'---\nstory: Fine\nstatus: done\n---\nbody'),
                           ('duplicate.md', b'---\nstory: One\nstory: Two\n---\nbody'),
                           ('big.md', b'x'*(f.MAX_DRAFT+1)), ('number.md', b'---\nstory: 12\n---\nbody'),
                           ('empty.md', b'---\nstory: Hi\n---\n'), ('alias.md', b'---\nstory: &x [*x]\n---\nbody')]:
            self.write(name, data)
        outside = self.home/'precious'; outside.write_text('keep')
        (self.outbox/'link.md').symlink_to(outside)
        os.mkfifo(self.outbox/'fifo.md')
        (self.outbox/'nested.md').mkdir()
        self.write('unfinished.tmp', b'not ready')
        result = f.collect(self.config)
        self.assertEqual(result['code'], 0, result)
        self.assertEqual(result['sources'][0]['rejected'], 9)
        self.assertEqual(outside.read_text(), 'keep')
        self.assertEqual([p.name for p in self.outbox.iterdir()], ['unfinished.tmp'])
        self.assertFalse(list((self.hubspace/'inbox').glob('*.md')))

    def test_cap_fairness_and_purge(self):
        self.setup_outbox()
        for n in range(18): self.write(f'draft-{n}.md')
        with self.assertRaises(f.Conflict): self.execute('delete', purge=True, sessions=True)
        result = f.collect(self.config)
        self.assertEqual(result['sources'][0]['filed'], 16)
        self.assertEqual(len(list(self.outbox.iterdir())), 2)
        f.collect(self.config)
        self.write('bad.md', b'bad'); f.collect(self.config)
        self.execute('delete', purge=True, sessions=True)
        self.assertFalse((self.directory/'feedback').exists())
        self.assertEqual(len(list((self.hubspace/'inbox').glob('*.md'))), 18)

    def test_purge_ignores_staging_but_not_collectable_invalid_entries(self):
        self.setup_outbox()
        self.write('unfinished.tmp', b'not submitted')
        (self.outbox/'directory.tmp').mkdir()
        outside=self.home/'precious'; outside.write_text('keep')
        (self.outbox/'link.tmp').symlink_to(outside)
        os.mkfifo(self.outbox/'fifo.tmp')
        # Invalid non-staging entries are collectable (into rejected), so still block.
        self.write('invalid-name.txt', b'bad')
        with self.assertRaises(f.Conflict): self.execute('delete', purge=True, sessions=True)
        result=f.collect(self.config)
        self.assertEqual(result['sources'][0]['rejected'],1)
        self.assertEqual(len(list(self.outbox.iterdir())),4)
        self.execute('delete', purge=True, sessions=True)
        self.assertFalse((self.directory/'outbox').exists())
        self.assertFalse((self.directory/'feedback').exists())
        self.assertEqual(outside.read_text(),'keep')

    def test_readonly_status_and_busy(self):
        self.setup_outbox()
        feedback = f.root()/'feedback'
        before = sorted(str(p) for p in feedback.rglob('*'))
        self.assertEqual(f.status(self.config)['state'], 'uninitialized')
        self.assertEqual(before, sorted(str(p) for p in feedback.rglob('*')))
        with f.lock('hub'):
            self.assertTrue(f.status(self.config)['running'])
            with self.assertRaises(state.Busy): f.collect(self.config)

    def test_inbox_write_boundary_and_unsafe_config(self):
        self.setup_outbox()
        self.config_path.write_text(json.dumps({'version':1, 'workspace':str(self.workspace)}))
        # A writable inbox is never an acceptable destination.
        (self.workspace/'inbox').mkdir()
        self.manifest['workspace']['writable'].append('inbox')
        self.path.write_text(json.dumps(self.manifest))
        with self.assertRaises(f.Conflict): f.config(self.config_path)

    def test_historical_inbox_mount_and_utf8_frontmatter_limit(self):
        self.setup_outbox()
        record_path=self.directory/'record.json'
        record=f.read(record_path)
        record['manifest']['workspace']={'root':str(self.hubspace),'writable':['inbox']}
        f.atomic(record_path,record)
        with self.assertRaises(f.Conflict): f.config(self.config_path)
        header='---\nstory: Test\n#'+('界'*6000)+'\n---\nbody'
        with self.assertRaises(f.Invalid): f.document(header.encode())

    def test_publication_crash_recovers_without_second_file(self):
        self.setup_outbox(); self.write()
        with f.lock('source'):
            source=f.Source(); source.capture(); item=source.pending()[0]
        original=f.atomic
        def fail_receipt(path,value):
            if path.parent.name=='receipts' and value.get('phase')=='complete': raise OSError('crash')
            return original(path,value)
        with f.lock('hub'):
            hub=f.Hub(self.config)
            with patch.object(f,'atomic',side_effect=fail_receipt):
                with self.assertRaises(OSError): hub.file(item)
            hub.file(item)
        self.assertEqual(len(list((self.hubspace/'inbox').glob('*.md'))),1)
