"""Retired command entrypoints never invoke JSON-profile operations."""
import unittest
import os
import tempfile
from pathlib import Path
import subprocess

class LegacyCommandsTests(unittest.TestCase):
    def test_retired_commands_refuse_before_nix_or_reading_profiles(self):
        root=Path(__file__).resolve().parents[2]
        for args in (['configure'],['init'],['meta'],['story'],['launch'],['shell'],['template'],['upgrade-agent'],['refresh-service'],
                     *[[action,'--profile','/does-not-exist','--state-dir','/does-not-exist'] for action in ('init','start','stop','plan','validate','shell')]):
            with self.subTest(args=args):
                with tempfile.TemporaryDirectory() as home:
                    environ=dict(os.environ, HOME=home)
                    environ.pop('FENCED_ENV',None)
                    result=subprocess.run(['/bin/bash',str(root/'fenced'),*args],capture_output=True,text=True,env=environ)
                self.assertEqual(result.returncode,2)
                self.assertTrue('retired' in result.stderr or 'Legacy commands do not run' in result.stderr)
                self.assertNotIn('Traceback',result.stderr)
