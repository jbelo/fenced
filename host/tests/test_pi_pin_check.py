"""Check failure cleanup without touching Docker or an operator home."""
from contextlib import nullcontext
import importlib.util
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('pi_pin_check', ROOT / 'host/checks/pi-pin-check.py')
check = importlib.util.module_from_spec(spec); spec.loader.exec_module(check)


class PinCheckTests(unittest.TestCase):
    def run_check(self, cleanup_failure=False):
        with tempfile.TemporaryDirectory() as tmp:
            fixture = Path(tmp) / 'smoketest-fixture'; fixture.mkdir()
            env = Mock()
            env.locked.return_value = nullcontext()
            env.record = {'environment_id': 'scratch-identity'}
            env.session.return_value = {'id': 'scratch-session'}
            if cleanup_failure: env.delete.side_effect = RuntimeError('cleanup failed')
            with patch.dict(os.environ, {'HOME': tmp}), \
                 patch.object(check.tempfile, 'mkdtemp', return_value=str(fixture)), \
                 patch.object(check.environment, 'Environment', return_value=env), \
                 patch.object(check.observe, 'Docker') as docker, \
                 patch.object(check.subprocess, 'check_output', side_effect=subprocess.CalledProcessError(1, 'probe')), \
                 patch('sys.argv', ['pi-pin-check']):
                docker.return_value.scan.return_value = []
                with self.assertRaises(RuntimeError if cleanup_failure else subprocess.CalledProcessError): check.main()
                env.delete.assert_called_once_with(sessions=True, purge=True)
                self.assertEqual(fixture.exists(), cleanup_failure)
                self.assertTrue(env.session.call_args.kwargs['command'].startswith('exec sleep'))
    def test_failed_probe_purges_and_removes_fixture(self): self.run_check()
    def test_failed_cleanup_keeps_recovery_state(self): self.run_check(cleanup_failure=True)
