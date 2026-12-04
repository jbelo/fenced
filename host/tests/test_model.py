"""Offline security and planning contracts; no Docker or network required."""
import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lib'))
import fenced_model as m


class ModelTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.home = self.root / 'home'
        self.home.mkdir()
        home_patch = patch.dict(os.environ, {'HOME': str(self.home)})
        home_patch.start()
        self.addCleanup(home_patch.stop)
        self.workspace = self.root / 'workspace'
        (self.workspace / 'stories').mkdir(parents=True)
        self.path = self.root / 'dev.yaml'
        self.p = {'version': 1, 'runtime': {'context': 'default'},
                  'workspace': {'root': str(self.workspace), 'writable': ['stories']},
                  'image': {'reference': 'agent:test', 'tools': ['agentctl']},
                  'storage': {'agenthome': 'private', 'gomodcache': 'private'},
                  'egress': {'mode': 'none'}, 'capabilities': {}}
        self.path.write_text(json.dumps(self.p))

    def load(self, p=None):
        self.path.write_text(json.dumps(self.p if p is None else p))
        return m.load_manifest(self.path)

    def fixture(self):
        p = self.load()
        uid = str(uuid.uuid4())
        resources = [{'role': r['role'], 'kind': r['kind'], 'name': r['name'], 'owner': r['owner'], 'id': 'id-' + r['role']}
                     for r in m.desired('dev', p)]
        record = {'version': 1, 'name': 'dev', 'environment_id': uid, 'manifest': p, 'resources': resources}
        observed = {'version': 1, 'runtime': p['runtime'], 'complete': True,
                    'resources': [dict(r, labels={'environment_id': uid, 'role': r['role']}, status='created') for r in resources]}
        return p, record, observed

    def test_selection_precedence_and_ambiguity(self):
        self.assertEqual(m.select(directory=self.root, environ={}), self.path)
        other = self.root / 'other.yaml'; other.write_text('{}')
        with self.assertRaisesRegex(m.Error, 'dev, other'):
            m.select(directory=self.root, environ={})
        self.assertEqual(m.select(directory=self.root, environ={'FENCED_ENV': 'other'}), other)
        self.assertEqual(m.select(env='dev', directory=self.root, environ={'FENCED_ENV': 'other'}), self.path)
        self.assertEqual(m.select(manifest=str(self.path), environ={'FENCED_ENV': 'missing'}), self.path)
        with self.assertRaises(m.Error): m.select(env='dev', manifest=self.path)
        for bad in ('../dev', '', 'DEV'):
            with self.assertRaises(m.Error): m.select(env=bad, directory=self.root, environ={})

    def test_strict_yaml(self):
        for text in ('version: 1\nversion: 2', 'a: &x {}\nb: *x', '!!python/object:os.system {}', '[]', '---\n{}\n---\n{}', 'name: secret'):
            self.path.write_text(text)
            with self.subTest(text=text), self.assertRaises(m.Error): m.load_manifest(self.path)

    def test_paths_and_write_boundaries(self):
        unsafe = self.workspace / 'stories/dev.yaml'; unsafe.write_text(json.dumps(self.p))
        with self.assertRaisesRegex(m.Error, 'agent-writable'): m.load_manifest(unsafe)
        link = self.root / 'alias.yaml'; link.symlink_to(self.path)
        with self.assertRaisesRegex(m.Error, 'symlink'): m.load_manifest(link)
        with self.assertRaisesRegex(m.Error, 'agent-writable'): m.load_manifest(self.path, [self.root])
        hard = self.root / 'hard.yaml'; os.link(self.path, hard)
        with self.assertRaisesRegex(m.Error, 'one link'): m.load_manifest(self.path)
        hard.unlink()
        self.path.chmod(0o666)
        with self.assertRaisesRegex(m.Error, 'writable'): m.load_manifest(self.path)
        self.path.chmod(0o600)
        (self.workspace / 'escape').symlink_to(self.root)
        self.p['workspace']['writable'] = ['escape']
        with self.assertRaisesRegex(m.Error, 'escapes'): self.load()

    def test_reject_unknown_secrets_open_egress_and_bad_types(self):
        variants = []
        for key, value in [('version', True), ('credentials', 'secret'), ('name', 'dev'), ('capabilities', [])]:
            p = copy.deepcopy(self.p); p[key] = value; variants.append(p)
        for egress in ({'mode': 'open'}, {'mode': 'none', 'allow': ['example.com']}, {'mode': False}):
            p = copy.deepcopy(self.p); p['egress'] = egress; variants.append(p)
        for p in variants:
            with self.subTest(p=p), self.assertRaises(m.Error): self.load(p)

    def test_capability_dependencies_and_tools(self):
        self.p['capabilities']['foundationdb'] = {'mode': 'managed', 'image': 'fdb:7.3.68', 'version': '7.3.68'}
        with self.assertRaisesRegex(m.Error, 'image.tools missing'): self.load()
        self.p['image']['tools'] += ['fdbcli:7.3.68', 'libfdb_c:7.3.68']
        p = self.load()
        resources = m.desired('dev', p)
        fdb = next(r for r in resources if r['role'] == 'foundationdb')
        self.assertEqual(fdb['depends_on'], ['internal', 'foundationdb-data'])
        self.p['capabilities']['foundationdb']['version'] = '7.3.69'
        with self.assertRaisesRegex(m.Error, 'missing'): self.load()

    def test_external_gateway_is_opt_in_no_resources_or_credentials(self):
        self.p['capabilities']['gateway'] = {'mode': 'external', 'endpoint': 'http://agent-gateway:8080'}
        self.p['egress'] = {'mode': 'proxy', 'image': 'proxy:test', 'allow': [], 'tcp': []}
        p = self.load()
        self.assertEqual(len(m.desired('dev', p)), 5)
        for endpoint in ('http://user:secret@host:8080', 'https://host:443/?token=x', 'http://host', 'file:///tmp/a'):
            self.p['capabilities']['gateway']['endpoint'] = endpoint
            with self.assertRaises(m.Error): self.load()
        self.p['capabilities']['gateway'] = {'mode': 'managed', 'image': 'gateway:test'}
        with self.assertRaisesRegex(m.Error, 'unsupported mode'): self.load()

    def test_names_separate_environments_sessions_and_truncated_prefixes(self):
        environments = ['x' * 47 + c for c in 'abc'] + ['dev', 'company']
        names = {m.resource_name(e, r) for e in environments for r in ('internal', 'agenthome', 'foundationdb-data')}
        self.assertEqual(len(names), 15)
        self.assertTrue(all(len(n) <= 63 for n in names))
        a, b = str(uuid.uuid4()), str(uuid.uuid4())
        self.assertNotEqual(m.resource_name('dev', 'session', a), m.resource_name('dev', 'session', b))
        self.assertEqual(m.resource_name('dev', 'session', a), m.resource_name('dev', 'session', a))

    def test_unknown_absent_and_owned_states(self):
        p, record, observed = self.fixture()
        self.assertEqual(m.plan('dev', p)['state'], 'unknown')
        self.assertEqual(m.plan('dev', p, record, observed)['state'], 'created')
        observed['resources'] = []
        self.assertEqual(m.plan('dev', p, record, observed)['state'], 'absent')
        observed['complete'] = False
        with self.assertRaisesRegex(m.Error, 'complete'): m.plan('dev', p, record, observed)

    def test_matching_names_without_record_and_mismatched_ids_labels_refused(self):
        p, record, observed = self.fixture()
        self.assertTrue(m.plan('dev', p, None, observed)['conflicts'])
        for change in ('id', 'labels'):
            bad = copy.deepcopy(observed)
            bad['resources'][0][change] = 'foreign' if change == 'id' else {'environment_id': str(uuid.uuid4()), 'role': bad['resources'][0]['role']}
            self.assertTrue(m.plan('dev', p, record, bad)['conflicts'])
        record['name'] = 'other'
        with self.assertRaises(m.Error): m.plan('dev', p, record, observed)

    def test_retained_data_and_removed_capabilities(self):
        self.p['capabilities']['foundationdb'] = {'mode': 'managed', 'image': 'fdb:test', 'version': '7.3.68'}
        self.p['image']['tools'] += ['fdbcli:7.3.68', 'libfdb_c:7.3.68']
        p, record, observed = self.fixture()
        observed['resources'] = [dict(r, status='retained') for r in observed['resources'] if r['kind'] == 'volume']
        self.assertEqual(m.plan('dev', p, record, observed)['state'], 'retained')
        after = copy.deepcopy(p); after['capabilities'] = {}
        result = m.plan('dev', after, record, observed)
        self.assertEqual([r['role'] for r in result['retained']], ['foundationdb-data'])
        self.assertIn('remove-service-retain-data', [c['class'] for c in result['changes']])
        self.assertFalse(result['conflicts'])

    def test_change_classification_and_sharing(self):
        p = self.load()
        for key, value, expected in [('runtime', {'context': 'other'}, 'new-environment-required'),
                                      ('storage', {'agenthome': 'private', 'gomodcache': 'shared:team'}, 'new-environment-required'),
                                      ('image', {'reference': 'other', 'tools': []}, 'new-sessions-only'),
                                      ('egress', {'mode': 'proxy'}, 'in-place')]:
            after = copy.deepcopy(p); after[key] = value
            self.assertEqual(m.changes(p, after)[0]['class'], expected)
        self.p['storage']['gomodcache'] = 'shared:team'
        p = self.load()
        a = next(r for r in m.desired('dev', p) if r['owner'] == 'pool:team')
        b = next(r for r in m.desired('other', p) if r['owner'] == 'pool:team')
        self.assertEqual(a['name'], b['name'])
        self.assertNotEqual(a['name'], m.resource_name('team', 'gomodcache'))

    def pool_fixture(self):
        self.p['storage']['gomodcache'] = 'shared:team'
        p, record, observed = self.fixture()
        pool = next(r for r in observed['resources'] if r['owner'] == 'pool:team')
        pool_id = str(uuid.uuid4())
        pool['labels'] = {'pool_id': pool_id, 'role': pool['role']}
        resource = next(r for r in record['resources'] if r['owner'] == 'pool:team')
        registry = {'team': {'version': 1, 'name': 'team', 'pool_id': pool_id,
                             'runtime': p['runtime'], 'resources': [resource]}}
        record['resources'] = [r for r in record['resources'] if r['owner'] == 'environment']
        record['pools'] = ['team']
        return p, record, observed, registry

    def test_pool_reuse_requires_independent_identity(self):
        p, record, observed, registry = self.pool_fixture()
        self.assertFalse(m.plan('dev', p, record, observed, pool_registry=registry)['conflicts'])
        pool = next(r for r in observed['resources'] if r['owner'] == 'pool:team')
        pool['labels']['pool_id'] = record['environment_id']
        result = m.plan('dev', p, record, observed, pool_registry=registry)
        self.assertTrue(result['conflicts'])
        self.assertNotIn('purge', ' '.join(result['conflicts']))

    def test_new_and_second_environment_share_registered_pool(self):
        p, record, observed, registry = self.pool_fixture()
        observed['resources'] = [r for r in observed['resources'] if r['owner'] == 'pool:team']
        for env in ('first', 'second'):
            result = m.plan(env, p, observations=observed, pool_registry=registry)
            self.assertFalse(result['conflicts'])
            self.assertEqual(result['state'], 'absent')
            self.assertIsNone(result['environment_id'])
        result = m.plan('second', p, observations=observed)
        self.assertTrue(result['conflicts'])
        self.assertNotRegex(' '.join(result['conflicts']), 'adopt|purge')
        registry['team']['runtime'] = {'context': 'foreign'}
        self.assertTrue(m.plan('second', p, observations=observed, pool_registry=registry)['conflicts'])

    def test_pool_ids_cannot_be_supplied_by_environment_record(self):
        p, record, observed, registry = self.pool_fixture()
        record['pools'] = {'team': registry['team']['pool_id']}
        with self.assertRaises(m.Error): m.plan('dev', p, record, observed)
        record['pools'] = ['team']
        record['resources'].extend(registry['team']['resources'])
        with self.assertRaisesRegex(m.Error, 'only private'): m.plan('dev', p, record, observed)

    def test_unrecorded_environment_resources_conflict(self):
        p, record, observed = self.fixture()
        orphan = dict(observed['resources'][0], name='orphan', id='orphan')
        observed['resources'].append(orphan)
        self.assertTrue(m.plan('dev', p, record, observed)['conflicts'])
        observed['runtime'] = {'context': 'other'}
        with self.assertRaisesRegex(m.Error, 'runtime'): m.plan('dev', p, record, observed)

    def test_proxy_order_and_mixed_state(self):
        self.p['egress'] = {'mode': 'proxy', 'image': 'proxy:test', 'allow': ['example.com'],
                            'tcp': [{'host': 'service.example.com', 'port': 443}]}
        p, record, observed = self.fixture()
        roles = [r['role'] for r in m.desired('dev', p)]
        self.assertLess(roles.index('upstream'), roles.index('egress'))
        proxy = next(r for r in observed['resources'] if r['role'] == 'egress')
        for state in ('running', 'stopped'):
            proxy['status'] = state
            self.assertEqual(m.plan('dev', p, record, observed)['state'], state)
        observed['resources'].pop(0)
        self.assertEqual(m.plan('dev', p, record, observed)['state'], 'partial')
        self.p['egress']['tcp'][0]['port'] = True
        with self.assertRaises(m.Error): self.load()

    def test_examples_validate_and_have_distinct_private_resources(self):
        resources = []
        examples = Path(__file__).resolve().parents[1] / 'examples/environments'
        for example in sorted(examples.glob('*.yaml')):
            data = m.read_data(example)
            data['workspace']['root'] = str(self.workspace)
            filename = self.root / example.name
            filename.write_text(json.dumps(data))
            p = m.load_manifest(filename)
            resources.append({r['name'] for r in m.desired(filename.stem, p) if r['owner'] == 'environment'})
        self.assertEqual(len(resources), 2)
        self.assertFalse(resources[0] & resources[1])

    def test_historical_snapshot_does_not_require_old_workspace(self):
        p = self.load()
        p['workspace']['root'] = str(self.root / 'removed-workspace')
        snapshot = m.normalize(p, self.path, snapshot=True)
        self.assertEqual(snapshot['workspace']['root'], p['workspace']['root'])
        with self.assertRaises(OSError): m.normalize(p, self.path)

    def test_incomplete_volume_creation_is_not_retained(self):
        p, record, observed = self.fixture()
        observed['resources'] = [r for r in observed['resources'] if r['kind'] == 'volume']
        self.assertEqual(m.plan('dev', p, record, observed)['state'], 'partial')

    def test_cli_protects_manifest_from_previous_workspace_mount(self):
        p, record, observed = self.fixture()
        old = self.root / 'old-workspace'
        (old / 'stories').mkdir(parents=True)
        record['manifest'] = copy.deepcopy(p)
        record['manifest']['workspace']['root'] = str(old)
        record_path = self.root / 'record.yaml'
        record_path.write_text(json.dumps(record))
        manifest_path = old / 'dev.yaml'
        manifest_path.write_text(json.dumps(p))
        command = [sys.executable, str(Path(__file__).resolve().parents[1] / 'bin/fenced-model')]
        r = subprocess.run(command + ['plan', '--manifest', str(manifest_path), '--record', str(record_path)],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)
        self.assertIn('agent-writable', r.stderr)

    def test_other_registered_workspace_protects_explicit_manifest(self):
        directory = self.home / '.config/fenced/environments'
        directory.mkdir(parents=True)
        other = self.root / 'other/stories'
        other.mkdir(parents=True)
        config = copy.deepcopy(self.p)
        config['workspace']['root'] = str(other.parent)
        (directory / 'other.yaml').write_text(json.dumps(config))
        unsafe = other / 'dev.yaml'
        unsafe.write_text(json.dumps(self.p))
        with self.assertRaisesRegex(m.Error, 'agent-writable'):
            m.load_manifest(unsafe)
        alias = self.root / 'alias'
        alias.symlink_to(other)
        with self.assertRaises(m.Error): m.load_manifest(alias / 'dev.yaml')
        command = [sys.executable, str(Path(__file__).resolve().parents[1] / 'bin/fenced-model')]
        r = subprocess.run(command + ['validate', '--manifest', str(unsafe)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)
        self.assertIn('agent-writable', r.stderr)
        self.assertEqual(m.load_manifest(self.path)['workspace']['root'], str(self.workspace))
        (directory / 'broken.yaml').write_text('{}')
        with self.assertRaisesRegex(m.Error, 'derive workspace'): m.load_manifest(self.path)

    def test_boundary_errors_identify_malformed_manifest_without_contents(self):
        directory = self.home / '.config/fenced/environments'
        directory.mkdir(parents=True)
        broken = directory / 'broken.yaml'
        command = [sys.executable, str(Path(__file__).resolve().parents[1] / 'bin/fenced-model'),
                   'validate', '--manifest', str(self.path)]
        for content in ('secret: sensitive-marker', 'workspace: {}', 'workspace: [sensitive-marker]',
                        'workspace: {root: [sensitive-marker], writable: []}', 'workspace: [sensitive-marker'):
            broken.write_text(content)
            with self.subTest(content=content):
                with self.assertRaises(m.Error) as raised:
                    m.load_manifest(self.path)
                self.assertIn(str(broken), str(raised.exception))
                self.assertNotIn('sensitive-marker', str(raised.exception))
                result = subprocess.run(command, capture_output=True, text=True)
                self.assertEqual(result.returncode, 2)
                self.assertIn(str(broken), result.stderr)
                self.assertNotIn('sensitive-marker', result.stderr)
                self.assertEqual(result.stdout, '')

    def test_exact_allow_rules_reject_tlds_and_ip_literals(self):
        self.p['egress'] = {'mode': 'proxy', 'image': 'proxy:test', 'allow': [], 'tcp': []}
        for rule in ('com', 'localhost', '1.2.3.4', '127.0.0.1', '::1', '[2001:db8::1]'):
            self.p['egress']['allow'] = [rule]
            with self.subTest(rule=rule), self.assertRaises(m.Error): self.load()
        self.p['egress']['allow'] = ['api.anthropic.com', 'storage.googleapis.com', '.openai.com']
        self.assertEqual(self.load()['egress']['allow'], sorted(self.p['egress']['allow']))

    def test_external_capabilities_rejected_with_none(self):
        for key, config in [('gateway', {'mode': 'external', 'endpoint': 'http://gateway:8080'}),
                            ('foundationdb', {'mode': 'external', 'endpoint': 'tcp://fdb:4500', 'version': '7.3.68'})]:
            self.p['capabilities'] = {key: config}
            with self.assertRaisesRegex(m.Error, 'external capability requires'): self.load()

    def test_domain_rules_and_example_coverage(self):
        for rule in ('.anthropic.com', '.claude.ai', 'api.openai.com', 'storage.googleapis.com'):
            self.assertEqual(m.domain_rule(rule), rule)
        for rule in ('.com', '.', '*', '*.example.com', '..example.com', '.EXAMPLE.com', 'a..com',
                     'https://api.openai.com', '.127.0.0.1', '.-bad.com', 'example.com/path'):
            with self.subTest(rule=rule), self.assertRaises(m.Error): m.domain_rule(rule)
        for example in (Path(__file__).resolve().parents[1] / 'examples/environments').glob('*.yaml'):
            allow = m.read_data(example)['egress']['allow']
            for required in ('.anthropic.com', '.openai.com', '.npmjs.org', 'storage.googleapis.com'):
                self.assertIn(required, allow)

    def test_workspace_root_breaks_identity_but_writes_do_not(self):
        p = self.load()
        after = copy.deepcopy(p)
        after['workspace']['root'] += '-new'
        self.assertEqual(m.changes(p, after), [{'field': 'workspace', 'class': 'new-environment-required'}])
        after = copy.deepcopy(p)
        after['workspace']['writable'] = []
        self.assertEqual(m.changes(p, after), [{'field': 'workspace', 'class': 'new-sessions-only'}])

    def test_plan_uses_injected_descriptors_without_catalog(self):
        desc = {'test-service': {'modes': ['managed'], 'tools': ['test-cli'], 'data': True, 'versioned': False}}
        self.p['capabilities'] = {'test-service': {'mode': 'managed', 'image': 'service:test'}}
        self.p['image']['tools'] = ['test-cli']
        with patch.object(m, 'catalog', side_effect=AssertionError('unexpected catalog read')):
            p = m.normalize(self.p, self.path, descriptors=desc)
            result = m.plan('dev', p, descriptors=desc)
        self.assertEqual(result['agent_requirements'], ['test-cli'])
        self.assertIn('test-service-data', [r['role'] for r in result['resources']])

    def test_cli_pool_registry_and_exit_codes(self):
        p, record, observed, registry = self.pool_fixture()
        directory = self.home / '.local/state/fenced/pools'
        directory.mkdir(parents=True)
        pool_path = directory / 'team.json'
        pool_path.write_text(json.dumps(registry['team']))
        observed['resources'] = [r for r in observed['resources'] if r['owner'] == 'pool:team']
        observation_path = self.root / 'observed.json'
        observation_path.write_text(json.dumps(observed))
        command = [sys.executable, str(Path(__file__).resolve().parents[1] / 'bin/fenced-model'),
                   'plan', '--manifest', str(self.path), '--observed', str(observation_path)]
        r = subprocess.run(command, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(json.loads(r.stdout)['conflicts'])
        pool_path.unlink()
        r = subprocess.run(command, capture_output=True, text=True)
        self.assertEqual(r.returncode, 3, r.stderr)
        self.assertTrue(json.loads(r.stdout)['conflicts'])
        pool_path.write_text('{}')
        r = subprocess.run(command, capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)
        self.assertEqual(r.stdout, '')
        pool_path.write_text(json.dumps(registry['team']))
        pool_path.chmod(0o666)
        r = subprocess.run(command, capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)

    def test_cli_is_read_only_and_rejects_apply(self):
        command = [sys.executable, str(Path(__file__).resolve().parents[1] / 'bin/fenced-model')]
        before = self.path.read_bytes()
        with patch('subprocess.run', wraps=subprocess.run) as run:
            r = run(command + ['plan', '--manifest', str(self.path)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(json.loads(r.stdout)['executable'])
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ['dev.yaml', 'home', 'workspace'])
        r = subprocess.run(command + ['plan', '--manifest', str(self.path), '--apply'], capture_output=True)
        self.assertEqual(r.returncode, 2)


if __name__ == '__main__':
    unittest.main()
