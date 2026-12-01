"""Fake-Docker tests of protected state, locking and complete live observations."""
import contextlib
import copy
import importlib.machinery
import io
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lib'))
import fenced_model as m
import fenced_state as s
import fenced_observe as o
import fenced_live as live
ENTRY = Path(__file__).resolve().parents[1] / 'bin/fenced-model'
cli = importlib.machinery.SourceFileLoader('live_model_cli', str(ENTRY)).load_module()


class FakeDocker:
    def __init__(self, resources=()):
        self.resources = copy.deepcopy(list(resources))
        self.calls = 0
        self.daemon = 'daemon'

    def runtime(self):
        return {'context': 'default', 'daemon_id': self.daemon}

    def scan(self):
        self.calls += 1
        return copy.deepcopy(self.resources)


class LiveTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.home = self.root / 'home'; self.home.mkdir()
        env = patch.dict(os.environ, {'HOME': str(self.home)}); env.start(); self.addCleanup(env.stop)
        for k in ('DOCKER_HOST', 'DOCKER_CONTEXT', 'DOCKER_TLS_VERIFY', 'DOCKER_CERT_PATH', 'FENCED_ENV'):
            os.environ.pop(k, None)
        self.workspace = self.root / 'workspace'; (self.workspace / 'stories/task').mkdir(parents=True)
        self.filename = self.root / 'dev.yaml'
        self.manifest = {'version': 1, 'runtime': {'context': 'default'},
                         'workspace': {'root': str(self.workspace), 'writable': ['stories']},
                         'image': {'reference': 'agent:test', 'tools': []},
                         'storage': {'agenthome': 'private', 'gomodcache': 'private'},
                         'egress': {'mode': 'none'}, 'capabilities': {}}
        self.filename.write_text(json.dumps(self.manifest))
        self.directory = self.home / '.local/state/fenced/environments/dev'
        self.uid = str(uuid.uuid4())
        self.record = {'version': 1, 'name': 'dev', 'environment_id': self.uid,
                       'manifest': self.manifest, 'resources': []}
        self.raw = []
        for r in m.desired('dev', self.manifest):
            rid = str(uuid.uuid4()) if r['kind'] == 'volume' else 'physical-' + r['role']
            self.record['resources'].append({k: r[k] for k in ('role', 'kind', 'name', 'owner')} | {'id': rid})
            labels = {o.PREFIX + 'environment-id': self.uid, o.PREFIX + 'role': r['role']}
            if r['kind'] == 'volume': labels[o.PREFIX + 'volume-id'] = rid
            self.raw.append({'kind': r['kind'], 'name': r['name'], 'docker_id': r['name'] if r['kind'] == 'volume' else rid,
                             'labels': labels, 'status': 'created'})
        self.docker = FakeDocker(self.raw)

    def save(self, name, value):
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        path = self.directory / name; path.write_text(json.dumps(value)); path.chmod(0o600)
        return path

    def owned(self):
        self.save('record.json', self.record)
        self.save('runtime.json', {'version': 1, 'environment_id': self.uid, 'daemon_id': 'daemon', 'started': True})

    def invoke(self, args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), patch.object(o, 'Docker', return_value=self.docker):
            code = cli.main(['plan', '--manifest', str(self.filename), *args])
        return code, out.getvalue(), err.getvalue()

    def journal(self, verb='create'):
        return {'version': 1, 'environment_id': self.uid, 'operation_id': str(uuid.uuid4()),
                'verb': verb, 'phase': 'pending', 'target_manifest': self.manifest,
                'target_digest': s.manifest_digest(self.manifest), 'steps': []}

    def session(self, status='running'):
        uid = str(uuid.uuid4())
        return {'kind': 'container', 'name': m.resource_name('dev', 'session', uid), 'docker_id': 'session-' + uid,
                'status': status, 'labels': {o.PREFIX + 'environment-id': self.uid,
                                           o.PREFIX + 'session-id': uid, o.PREFIX + 'role': 'session'}}

    def test_absent_state_and_owned_plan_never_write(self):
        before = sorted(self.home.rglob('*'))
        result, code = live.plan(self.filename, docker=FakeDocker())
        self.assertEqual(code, 0); self.assertEqual(result['plan']['state'], 'absent')
        self.assertEqual(before, sorted(self.home.rglob('*')))
        self.owned(); before = {p: p.read_bytes() for p in self.directory.iterdir()}
        result, code = live.plan(self.filename, docker=self.docker)
        self.assertEqual(code, 0); self.assertEqual(result['plan']['state'], 'created')
        self.assertFalse(result['executable']); self.assertEqual(result['readiness'], 'not-assessed')
        self.assertEqual(before, {p: p.read_bytes() for p in self.directory.iterdir()})
        self.assertEqual(self.docker.calls, 2)

    def test_busy_four_without_docker_or_lock_file(self):
        self.owned()
        with s.environment_lock(self.directory):
            code, out, err = self.invoke(['--live'])
            self.assertEqual(code, 4); self.assertEqual(out, ''); self.assertIn('busy', err)
            self.assertEqual(self.docker.calls, 0)
        with s.environment_lock(self.directory): pass
        self.assertEqual({p.name for p in self.directory.iterdir()}, {'record.json', 'runtime.json'})

    def test_lock_excludes_process_and_releases(self):
        self.owned()
        script = 'import sys; import fenced_state as s\nwith s.environment_lock(sys.argv[1]): print("locked", flush=True); sys.stdin.read()'
        proc = subprocess.Popen([sys.executable, '-c', script, str(self.directory)], stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, text=True, env=dict(os.environ, PYTHONPATH=str(ENTRY.parent.parent / 'lib')))
        try:
            self.assertEqual(proc.stdout.readline().strip(), 'locked')
            with self.assertRaises(s.Busy):
                with s.environment_lock(self.directory): pass
        finally: proc.communicate('')
        self.assertEqual(proc.returncode, 0)
        with s.environment_lock(self.directory): pass

    def test_unsafe_modes_links_and_ancestors(self):
        self.owned(); record = self.directory / 'record.json'
        record.chmod(0o644); self.assertEqual(self.invoke(['--live'])[0], 2)
        record.chmod(0o600); self.directory.chmod(0o755); self.assertEqual(self.invoke(['--live'])[0], 2)
        self.directory.chmod(0o700)
        alias = self.root / 'alias'; os.link(record, alias)
        with self.assertRaises(m.Error): s.read_json(record)
        alias.unlink(); record.rename(alias); record.symlink_to(alias)
        with self.assertRaises(m.Error): s.read_json(record)
        record.unlink(); alias.rename(record); self.directory.parent.chmod(0o777)
        with self.assertRaises(m.Error): s.read_json(record)
        self.assertEqual(self.docker.calls, 0)

    def test_historical_and_target_workspace_boundaries(self):
        self.owned(); old = copy.deepcopy(self.record)
        old['manifest']['workspace'] = {'root': str(self.home), 'writable': []}
        self.save('record.json', old); self.assertEqual(self.invoke(['--live'])[0], 2)
        self.save('record.json', self.record); op = self.journal()
        op['target_manifest'] = copy.deepcopy(self.manifest)
        op['target_manifest']['workspace'] = {'root': str(self.home), 'writable': []}
        op['target_digest'] = s.manifest_digest(op['target_manifest'])
        self.save('operation.json', op); self.assertEqual(self.invoke(['--live'])[0], 2)
        self.assertEqual(self.docker.calls, 0)

    def test_metadata_strict_and_orphans(self):
        self.owned()
        for marker in [{'version': True, 'environment_id': self.uid, 'daemon_id': 'd', 'started': True},
                       {'version': 1, 'environment_id': self.uid, 'daemon_id': 'd', 'started': 1},
                       {'version': 1, 'environment_id': str(uuid.uuid4()), 'daemon_id': 'd', 'started': True},
                       {'version': 1, 'environment_id': self.uid, 'daemon_id': 'd', 'started': True, 'generation': 1}]:
            self.save('runtime.json', marker); self.assertEqual(self.invoke(['--live'])[0], 2)
        path = self.save('runtime.json', {})
        for data in ('{"version":1,"version":1}', 'version: 1', 'null', '[]', '{"started":NaN}', 'x' * (1024 * 1024 + 1)):
            path.write_text(data)
            with self.assertRaises(m.Error): s.read_json(path)
        self.owned(); (self.directory / 'record.json').unlink()
        self.assertEqual(self.invoke(['--live'])[0], 2)

    def test_journal_only_create_delete_purge(self):
        self.owned()
        for verb in ('create', 'delete', 'purge'):
            self.save('operation.json', self.journal(verb))
            result, code = live.plan(self.filename, docker=self.docker)
            self.assertEqual(code, 3); self.assertEqual(result['pending_operation']['verb'], verb)
        for verb in ('start', 'stop', 'session'):
            self.save('operation.json', self.journal(verb)); self.assertEqual(self.invoke(['--live'])[0], 2)
        op = self.journal(); op['target_digest'] = 'a' * 64
        self.save('operation.json', op); self.assertEqual(self.invoke(['--live'])[0], 2)

    def test_daemon_warning_does_not_relax_physical_identity(self):
        self.owned(); self.docker.daemon = 'replacement-colima'
        result, code = live.plan(self.filename, docker=self.docker)
        self.assertEqual(code, 0); self.assertTrue(result['warnings'])
        self.docker.resources[0]['docker_id'] = 'replaced'
        self.assertEqual(live.plan(self.filename, docker=self.docker)[1], 3)
        self.docker.resources.pop()
        self.assertIn('recorded resource absent', ' '.join(live.plan(self.filename, docker=self.docker)[0]['conflicts']))

    def test_foreign_and_unexpected_objects_not_hidden(self):
        self.owned(); self.docker.resources[0]['labels'] = {}
        result, code = live.plan(self.filename, docker=self.docker)
        self.assertEqual(code, 3); self.assertIsNone(result['plan']); self.assertIsNone(result['observations'])
        self.assertIn('foreign occupant', ' '.join(result['conflicts']))
        self.docker.resources = copy.deepcopy(self.raw)
        extra = copy.deepcopy(self.raw[0]); extra['name'] = 'extra'; extra['docker_id'] = 'extra'
        self.docker.resources.append(extra)
        result, code = live.plan(self.filename, docker=self.docker)
        self.assertEqual(code, 3); self.assertIn('missing from ownership record', ' '.join(result['conflicts']))

    def test_sessions_by_labels_without_registry(self):
        self.owned()
        self.docker.resources += [self.session(status) for status in ('created', 'running', 'paused', 'restarting', 'exited', 'dead')]
        result, code = live.plan(self.filename, docker=self.docker)
        self.assertEqual(code, 0); self.assertEqual(len(result['sessions']), 6)
        self.assertEqual(sum(r['active'] for r in result['sessions']), 4)
        self.assertEqual(len(result['observations']['resources']), 3)
        self.assertFalse((self.directory / 'sessions.json').exists())
        self.docker.resources[-1]['name'] = 'wrong'
        self.assertEqual(live.plan(self.filename, docker=self.docker)[1], 3)

    def test_retention_requires_completed_volume_only_record(self):
        self.owned(); self.docker.resources = [r for r in self.docker.resources if r['kind'] == 'volume']
        self.assertNotEqual(live.plan(self.filename, docker=self.docker)[0]['plan']['state'], 'retained')
        self.record['resources'] = [r for r in self.record['resources'] if r['kind'] == 'volume']
        self.save('record.json', self.record)
        result, code = live.plan(self.filename, docker=self.docker)
        self.assertEqual(code, 0); self.assertEqual(result['plan']['state'], 'retained')
        self.save('operation.json', self.journal())
        self.assertNotEqual(live.plan(self.filename, docker=self.docker)[0]['plan']['state'], 'retained')

    def test_changing_inventory_and_inspect_failure_emit_no_envelope(self):
        self.owned()
        def unstable():
            self.docker.calls += 1; values = copy.deepcopy(self.raw)
            values[0]['docker_id'] = str(self.docker.calls); return values
        self.docker.scan = unstable
        code, out, err = self.invoke(['--live'])
        self.assertEqual(code, 1); self.assertEqual(out, ''); self.assertIn('kept changing', err)
        self.docker.scan = lambda: (_ for _ in ()).throw(o.InspectionError('inspect failed'))
        code, out, _ = self.invoke(['--live']); self.assertEqual(code, 1); self.assertEqual(out, '')

    def test_absent_directory_and_input_race(self):
        original = self.docker.scan
        def changes(): self.owned(); return original()
        self.docker.scan = changes
        code, out, _ = self.invoke(['--live']); self.assertEqual(code, 1); self.assertEqual(out, '')

    def test_cli_offline_unchanged_and_invalid_live_combinations(self):
        self.owned(); code, out, _ = self.invoke(['--live'])
        self.assertEqual(code, 0); self.assertTrue(json.loads(out)['complete'])
        code, out, _ = self.invoke([])
        self.assertEqual(code, 0); self.assertEqual(json.loads(out)['state'], 'unknown')
        self.assertNotIn('plan', json.loads(out))
        for args in (['validate', '--live'], ['plan', '--live', '--record', 'snapshot'], ['plan', '--live', '--observed', 'snapshot']):
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as caught: cli.main(args)
            self.assertEqual(caught.exception.code, 2)

    def test_transport_local_socket_readonly_commands_and_redaction(self):
        sock = socket.socket(socket.AF_UNIX); self.addCleanup(sock.close)
        sock_path = self.root / 'docker.sock'; sock.bind(str(sock_path))
        commands = []
        def runner(args, **kwargs):
            commands.append(args); tail = args[3:]
            if tail[:2] == ['context', 'inspect']: value = 'unix://' + str(sock_path)
            elif tail[0] == 'info': value = 'daemon'
            elif tail[1] == 'ls': return subprocess.CompletedProcess(args, 0, '', '')
            else: self.fail(args)
            return subprocess.CompletedProcess(args, 0, json.dumps(value), '')
        docker = o.Docker('default', runner)
        self.assertEqual(live.plan(self.filename, docker=docker)[1], 0)
        self.assertTrue(any('--all' in c for c in commands))
        with patch.dict(os.environ, {'DOCKER_HOST': 'ssh://remote'}), self.assertRaises(m.Error): docker.runtime()
        def fail(args, **kwargs): return subprocess.CompletedProcess(args, 1, '', 'SECRET')
        with self.assertRaises(o.InspectionError) as caught: o.Docker('default', fail).runtime()
        self.assertNotIn('SECRET', str(caught.exception))

    def test_disappeared_resource_never_absent(self):
        def runner(args, **kwargs):
            if args[4] == 'ls': return subprocess.CompletedProcess(args, 0, 'id\n', '')
            return subprocess.CompletedProcess(args, 1, '', 'no such object')
        with self.assertRaises(o.InspectionError): o.Docker('default', runner).scan()

    def test_inspect_shapes_strip_credentials(self):
        raw = {'container': {'Id': 'cid', 'Name': '/session', 'Config': {'Labels': {}, 'Env': ['SECRET=hidden']}, 'State': {'Status': 'exited'}},
               'network': {'Id': 'nid', 'Name': 'net', 'Labels': {}}, 'volume': {'Name': 'vol', 'Labels': {}}}
        def runner(args, **kwargs):
            kind, action = args[3:5]; value = raw[kind]
            if action == 'ls': return subprocess.CompletedProcess(args, 0, value.get('Id', value['Name']) + '\n', '')
            return subprocess.CompletedProcess(args, 0, json.dumps([value]), '')
        values = o.Docker('default', runner).scan()
        self.assertEqual(len(values), 3); self.assertEqual(values[0]['status'], 'exited')
        self.assertNotIn('SECRET', json.dumps(values))

    def test_pool_records_and_labels_are_independent(self):
        self.manifest['storage']['gomodcache'] = 'shared:team'
        self.filename.write_text(json.dumps(self.manifest))
        self.record['resources'] = [r for r in self.record['resources'] if r['role'] != 'gomodcache']
        self.record['pools'] = ['team']
        self.owned()
        self.docker.resources = [r for r in self.docker.resources if r['labels'][o.PREFIX + 'role'] != 'gomodcache']
        uid, vid = str(uuid.uuid4()), str(uuid.uuid4())
        name = m.resource_name('team', 'pool-gomodcache')
        resource = {'kind': 'volume', 'role': 'pool-gomodcache', 'owner': 'pool:team', 'name': name, 'id': vid}
        registry = {'version': 1, 'name': 'team', 'pool_id': uid, 'runtime': {'context': 'default'}, 'resources': [resource]}
        poolpath = self.home / '.local/state/fenced/pools/team.json'
        poolpath.parent.mkdir(); poolpath.write_text(json.dumps(registry)); poolpath.chmod(0o600)
        self.docker.resources.append({'kind': 'volume', 'name': name, 'docker_id': name, 'status': 'created',
                                      'labels': {o.PREFIX + 'pool-id': uid, o.PREFIX + 'role': 'pool-gomodcache', o.PREFIX + 'volume-id': vid}})
        result, code = live.plan(self.filename, docker=self.docker)
        self.assertEqual(code, 0)
        self.assertEqual(result['plan']['retained'], [])
        self.docker.resources[-1]['labels'][o.PREFIX + 'volume-id'] = str(uuid.uuid4())
        self.assertEqual(live.plan(self.filename, docker=self.docker)[1], 3)
        self.docker.resources[-1]['labels'][o.PREFIX + 'volume-id'] = vid
        extra = copy.deepcopy(self.docker.resources[-1]); extra['name'] = 'unregistered-pool-volume'
        self.docker.resources.append(extra)
        self.assertIn('independent registry', ' '.join(live.plan(self.filename, docker=self.docker)[0]['conflicts']))
        poolpath.unlink()
        self.assertEqual(live.plan(self.filename, docker=self.docker)[1], 3)

    def test_journal_steps_validate_plan_scope_and_types(self):
        self.owned()
        r = self.record['resources'][0]
        op = self.journal()
        op['steps'] = [{'action': 'create', 'kind': r['kind'], 'role': r['role'], 'name': r['name'],
                        'creation_id': None, 'prior_id': None, 'result_id': r['id'], 'status': 'complete'}]
        self.save('operation.json', op)
        self.assertEqual(self.invoke(['--live'])[0], 3)
        for key, value in [('role', 'session'), ('kind', 'volume'), ('status', True),
                           ('creation_id', 'invalid'), ('action', 'start')]:
            bad = copy.deepcopy(op); bad['steps'][0][key] = value
            self.save('operation.json', bad)
            self.assertEqual(self.invoke(['--live'])[0], 2)

    def test_unsafe_pool_path_and_broken_state_symlink_fail_closed(self):
        self.manifest['storage']['gomodcache'] = 'shared:team'
        self.filename.write_text(json.dumps(self.manifest))
        pool = self.home / '.local/state/fenced/pools/team.json'; pool.parent.mkdir(parents=True)
        pool.symlink_to(self.root / 'missing')
        self.assertEqual(self.invoke(['--live'])[0], 2)
        self.assertEqual(self.docker.calls, 0)
        pool.unlink(); self.directory.mkdir(parents=True, mode=0o700)
        (self.directory / 'record.json').symlink_to(self.root / 'missing')
        self.assertEqual(self.invoke(['--live'])[0], 2)

    def test_inspect_bad_json_identity_and_timeout_fail_safely(self):
        responses = ['not json', '{}', '[{}]', '[{"Name":null}]']
        for response in responses:
            def runner(args, **kwargs):
                return subprocess.CompletedProcess(args, 0, 'id\n' if args[4] == 'ls' else response, '')
            with self.subTest(response=response), self.assertRaises(o.InspectionError):
                o.Docker('default', runner).scan()
        def timeout(args, **kwargs): raise subprocess.TimeoutExpired(args, 30, stderr='SECRET')
        with self.assertRaises(o.InspectionError) as caught: o.Docker('default', timeout).scan()
        self.assertNotIn('SECRET', str(caught.exception))

    def test_changed_existing_input_and_daemon_during_scan(self):
        self.owned(); original = self.docker.scan
        def changed():
            self.save('runtime.json', {'version': 1, 'environment_id': self.uid, 'daemon_id': 'daemon', 'started': False})
            return original()
        self.docker.scan = changed
        code, out, _ = self.invoke(['--live']); self.assertEqual(code, 1); self.assertEqual(out, '')
        self.docker.scan = original
        count = [0]
        def runtime():
            count[0] += 1
            return {'context': 'default', 'daemon_id': str(count[0])}
        self.docker.runtime = runtime
        code, out, _ = self.invoke(['--live']); self.assertEqual(code, 1); self.assertEqual(out, '')

    def test_volume_missing_creation_uuid_and_infrastructure_paused(self):
        self.owned()
        self.docker.resources[-1]['labels'].pop(o.PREFIX + 'volume-id')
        self.assertEqual(live.plan(self.filename, docker=self.docker)[1], 3)
        raw = {'kind': 'container', 'name': m.resource_name('dev', 'egress'), 'docker_id': 'cid',
               'status': 'paused', 'labels': {o.PREFIX + 'environment-id': self.uid, o.PREFIX + 'role': 'egress'}}
        self.docker.resources = copy.deepcopy(self.raw) + [raw]
        self.assertEqual(live.plan(self.filename, docker=self.docker)[1], 3)

    def test_orphan_derived_resource_outside_desired_set_is_conflict(self):
        orphan = {'kind': 'container', 'name': m.resource_name('dev', 'removed-service'),
                  'docker_id': 'orphan', 'status': 'exited',
                  'labels': {o.PREFIX + 'environment-id': self.uid, o.PREFIX + 'role': 'removed-service'}}
        result, code = live.plan(self.filename, docker=FakeDocker([orphan]))
        self.assertEqual(code, 3)
        self.assertIn('without a record', ' '.join(result['conflicts']))

    def test_batch_inspection_one_call_per_kind(self):
        calls=[]
        def runner(args, **kwargs):
            calls.append(args[3:])
            kind, action=args[3:5]
            if action=='ls': return subprocess.CompletedProcess(args,0,'a\nb\n' if kind=='network' else '', '')
            values=[{'Id':i,'Name':i,'Labels':{}} for i in reversed(args[5:])]
            return subprocess.CompletedProcess(args,0,json.dumps(values),'')
        values=o.Docker('default',runner).scan()
        self.assertEqual(len(values),2)
        self.assertEqual([c for c in calls if c[1]=='inspect'],[['network','inspect','a','b']])

    def test_pool_file_mode_matches_offline(self):
        root=self.root/'pools';root.mkdir()
        path=root/'team.json';path.write_text('{}')
        for mode,allowed in ((0o600,True),(0o644,True),(0o640,True),(0o660,False),(0o666,False)):
            path.chmod(mode)
            with self.subTest(mode=mode):
                if allowed:
                    self.assertEqual(m.load_pool_registry(['team'],directory=root),{'team':{}})
                    self.assertEqual(s.read_json(path,pool=True),{})
                else:
                    with self.assertRaises(m.Error):m.load_pool_registry(['team'],directory=root)
                    with self.assertRaises(m.Error):s.read_json(path,pool=True)


if __name__ == '__main__': unittest.main()
