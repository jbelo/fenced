"""Inventory tests use synthetic HOME and the planner's fake Docker only."""
import contextlib
import io
import json
from pathlib import Path
from unittest.mock import patch
import unittest
import test_live_model as fixtures
import fenced_list as listing
import fenced_live as live
import fenced_observe as observe


class ListTests(unittest.TestCase):
    setUp = fixtures.LiveTests.setUp
    save = fixtures.LiveTests.save
    owned = fixtures.LiveTests.owned
    session = fixtures.LiveTests.session
    journal = fixtures.LiveTests.journal

    def declare(self):
        target = self.home / '.config/fenced/environments/dev.yaml'
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(self.manifest))
        return target

    def run_list(self, docker=None):
        with patch.object(observe, 'Docker', return_value=docker or self.docker):
            return listing.listing()

    def snapshot(self):
        return {str(p): (p.stat().st_mode, p.read_bytes() if p.is_file() else None)
                for p in self.home.rglob('*')}

    def test_empty_no_writes(self):
        before = self.snapshot()
        self.assertEqual(self.run_list()['environments'], [])
        self.assertEqual(before, self.snapshot())

    def test_declared_only_and_both_and_orphan_no_writes(self):
        path = self.declare()
        row = self.run_list(fixtures.FakeDocker())['environments'][0]
        self.assertEqual((row['state'], row['active_sessions'], row['needs_create']), ('absent', 0, False))
        self.owned()
        before = self.snapshot()
        row = self.run_list()['environments'][0]
        self.assertEqual(row['state'], 'created')
        self.assertTrue(row['record_present'])
        self.assertEqual(before, self.snapshot())
        path.unlink()
        before = self.snapshot()
        row = self.run_list()['environments'][0]
        self.assertEqual(row['state'], 'created')
        self.assertIsNone(row['needs_create'])
        self.assertIn('orphan_record', [d['code'] for d in row['diagnostics']])
        self.assertEqual(before, self.snapshot())

    def test_invalid_entry_does_not_hide_valid(self):
        path = self.declare()
        (path.parent / 'aaa.yaml').write_text('invalid: [')
        rows = self.run_list(fixtures.FakeDocker())['environments']
        self.assertEqual([r['name'] for r in rows], ['aaa', 'dev'])
        self.assertEqual(rows[0]['state'], 'unknown')
        self.assertEqual(rows[0]['diagnostics'][-1]['code'], 'invalid_manifest')
        self.assertEqual(rows[1]['state'], 'absent')

    def test_unavailable_and_journal_are_separate(self):
        self.declare(); self.owned(); self.save('operation.json', self.journal())
        with patch.object(observe, 'observe', side_effect=observe.InspectionError('secret example')):
            row = self.run_list()['environments'][0]
        self.assertEqual(row['state'], 'unknown')
        self.assertIsNone(row['active_sessions']); self.assertIsNone(row['needs_create'])
        self.assertEqual([d['code'] for d in row['diagnostics']], ['unfinished_create', 'docker_unavailable'])
        self.assertNotIn('secret', json.dumps(row))

    def test_needs_create_matches_plan_and_legacy_session(self):
        path = self.declare(); self.owned()
        self.manifest['image']['reference'] = 'agent:changed'
        path.write_text(json.dumps(self.manifest))
        self.docker.resources += [self.session(), self.session('exited')]
        row = self.run_list()['environments'][0]
        result, _ = live.plan(path, docker=self.docker)
        self.assertEqual(row['needs_create'], live.needs_create(result))
        self.assertTrue(row['needs_create'])
        self.assertEqual(row['active_sessions'], 1)
        self.assertEqual(row['session_impact']['unknown'], 1)
        self.assertIn('run create to apply affected components', live.summary(result))

    def test_cli_json_table_exit_codes(self):
        self.declare()
        for args in ([], ['--json']):
            out = io.StringIO()
            with contextlib.redirect_stdout(out), patch.object(observe, 'Docker', return_value=fixtures.FakeDocker()):
                self.assertEqual(listing.main(args), 0)
            if args:
                self.assertEqual(json.loads(out.getvalue())['version'], 1)
            else:
                self.assertIn('NEEDS-CREATE', out.getvalue())
        with patch.object(listing, 'entries', side_effect=PermissionError()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(listing.main([]), 1)
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as exc:
            listing.main(['--env', 'dev'])
        self.assertEqual(exc.exception.code, 2)

    def test_busy_and_failed_operations_are_diagnostics(self):
        import fenced_state as state
        self.declare(); self.owned()
        with patch.object(state, 'environment_lock', side_effect=state.Busy()):
            row = self.run_list()['environments'][0]
        self.assertEqual(row['diagnostics'][-1]['code'], 'busy')
        for verb in ('create', 'delete', 'purge'):
            self.save('operation.json', self.journal(verb))
            row = self.run_list()['environments'][0]
            self.assertIn('unfinished_' + verb, [d['code'] for d in row['diagnostics']])
            self.assertFalse(row['needs_create'])

    def test_stale_count_and_table_note(self):
        self.declare(); self.owned()
        with patch('fenced_launch.reports', return_value=[dict(impact='stale', retained_writable=[])]):
            result = self.run_list()
        self.assertEqual(result['environments'][0]['session_impact']['stale'], 1)
        self.assertIn('sessions_stale', listing.table(result))

    def test_stop_required_edits_are_not_silent(self):
        path = self.declare(); self.owned()
        self.manifest['egress'] = dict(mode='proxy', image='squid:test', allow=['example.com'], tcp=[])
        path.write_text(json.dumps(self.manifest))
        result = self.run_list()
        row = result['environments'][0]
        plan, _ = live.plan(path, docker=self.docker)
        self.assertIn('stop the environment and exit active sessions', live.summary(plan))
        self.assertFalse(row['needs_create'])
        self.assertIn(dict(code='stop_required', message='Manifest changes need the environment stopped and sessions exited before create.'), row['diagnostics'])
        self.assertIn('stop_required', listing.table(result))

    def test_identity_edits_require_new_environment(self):
        path = self.declare(); self.owned()
        workspace = self.root / 'other-workspace'
        (workspace / 'stories').mkdir(parents=True)
        self.manifest['workspace']['root'] = str(workspace)
        path.write_text(json.dumps(self.manifest))
        result = self.run_list()
        row = result['environments'][0]
        plan, _ = live.plan(path, docker=self.docker)
        self.assertIn('create a new environment; identity-breaking', live.summary(plan))
        self.assertFalse(row['needs_create'])
        self.assertIn(dict(code='requires_new_environment', message='Identity-breaking manifest edits; create a new environment.'), row['diagnostics'])
        self.assertNotIn('stop_required', [d['code'] for d in row['diagnostics']])
        self.assertIn('requires_new_environment', listing.table(result))

    def test_empty_state_directory_is_not_an_orphan_record(self):
        self.directory.mkdir(parents=True, mode=0o700)
        before = self.snapshot()
        result = self.run_list()
        row = result['environments'][0]
        self.assertFalse(row['manifest_present']); self.assertFalse(row['record_present'])
        self.assertIn(dict(code='orphan_state', message='State directory without manifest or record.'), row['diagnostics'])
        self.assertNotIn('orphan_record', [d['code'] for d in row['diagnostics']])
        self.assertIn('orphan_state', listing.table(result))
        self.assertEqual(before, self.snapshot())
