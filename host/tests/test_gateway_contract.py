"""Provider-facing contract, matching gateway 199929d Host initialization/locking.

Only public Fenced imports are used by the consumer portion; records are produced
by the actual executor, not a second hand-maintained provider record fixture.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

import test_environment as lifecycle
import fenced_model as model
import fenced_state as state


class GatewayContractTests(unittest.TestCase):
    setUp = lifecycle.EnvironmentTests.setUp
    instance = lifecycle.EnvironmentTests.instance
    execute = lifecycle.EnvironmentTests.execute

    def consumer(self, directory, manifests, writable=()):
        roots = model.workspace_boundaries(directory=manifests, writable=writable)
        state.check_path(directory, roots, directory=True)
        record = state.read_json(directory / 'record.json', roots)
        roots.append(record['manifest']['workspace']['root'])
        state.check_path(directory, roots, directory=True)
        return record, roots

    def test_record_and_read_only_library_surface_matches_gateway(self):
        self.execute('create')
        directory = self.instance().directory
        record, roots = self.consumer(directory, self.home / '.config/fenced/environments')
        self.assertEqual(record['version'], 1)
        self.assertEqual(record['name'], self.path.stem)
        model.identifier(record['environment_id'])
        self.assertEqual(record['manifest']['workspace']['root'], str(self.workspace))
        self.assertEqual(record['manifest']['runtime']['context'], self.docker.context)
        network = next(v for v in record['resources'] if v['role'] == 'internal' and v['kind'] == 'network')
        raw = self.docker.inspect('network', [network['id']])[0]
        self.assertEqual(raw['Labels']['io.fenced.environment-id'], record['environment_id'])
        self.assertEqual(raw['Labels']['io.fenced.role'], 'internal')
        self.assertTrue(raw['Internal']); self.assertEqual(raw['Driver'], 'bridge')
        before = {str(p.relative_to(directory)): (p.stat().st_ino, p.read_bytes()) for p in directory.rglob('*') if p.is_file()}
        inode = directory.stat().st_ino
        with state.environment_lock(directory, roots):
            self.assertEqual(state.read_json(directory / 'record.json', roots), record)
            code = '''import sys
sys.path.insert(0,sys.argv[1])
import fenced_state
try:
    with fenced_state.environment_lock(sys.argv[2]): pass
except fenced_state.Busy as exc:
    assert type(exc).__name__ == 'Busy'
    sys.exit(4)
sys.exit(99)
'''
            result = subprocess.run([sys.executable, '-c', code, str(Path(state.__file__).parent), str(directory)])
            self.assertEqual(result.returncode, 4)
        with state.environment_lock(directory, roots): pass
        self.assertEqual(directory.stat().st_ino, inode)
        self.assertEqual(before, {str(p.relative_to(directory)): (p.stat().st_ino, p.read_bytes()) for p in directory.rglob('*') if p.is_file()})

    def test_boundaries_and_errors_fail_closed_without_creation(self):
        missing = self.home / 'absent'
        self.assertIsNone(state.check_path(missing, [], directory=True))
        self.assertIsNone(state.read_json(missing / 'record.json', []))
        with state.environment_lock(missing, []): pass
        self.assertFalse(missing.exists())
        registered = self.home / 'manifests'; registered.mkdir()
        (registered / 'smoketest.yaml').write_text(json.dumps(self.manifest))
        roots = model.workspace_boundaries(directory=registered, writable=[str(self.root / 'extra')])
        self.assertIn(str(self.workspace), [str(p) for p in roots])
        self.assertIn(str(self.root / 'extra'), [str(p) for p in roots])
        with self.assertRaises(ValueError): state.check_path(self.workspace / 'host-state', roots, directory=True)
        self.execute('create'); directory = self.instance().directory
        path = directory / 'bad.json'; path.write_text('{"a":1,"a":2}'); path.chmod(0o600)
        with self.assertRaises(ValueError): state.read_json(path, roots)
        path.write_text('{}'); path.chmod(0o644)
        with self.assertRaises(ValueError): state.read_json(path, roots)
        path.unlink(); path.symlink_to(directory / 'record.json')
        with self.assertRaises(ValueError): state.read_json(path, roots)
        directory.chmod(0o755)
        with self.assertRaises(ValueError): state.check_path(directory, roots, directory=True)
        directory.chmod(0o700)
        (registered / 'broken.yaml').write_text('invalid: boundary')
        with self.assertRaises(ValueError): model.workspace_boundaries(directory=registered)


if __name__ == '__main__': unittest.main()
