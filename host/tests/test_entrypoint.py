"""Check launcher argument/cwd boundaries without Nix, Docker or network access."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

SOURCE = Path(__file__).resolve().parents[2] / 'fenced'


class EntrypointTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.checkout = self.root / 'checkout with spaces'
        self.checkout.mkdir()
        shutil.copy2(SOURCE, self.checkout / 'fenced')
        (self.checkout / 'flake.lock').write_text('{}')
        self.bin = self.root / 'bin'
        self.bin.mkdir()
        nix = self.bin / 'nix'
        nix.write_text('#!/usr/bin/env python3\nimport json,os,sys\nprint(json.dumps({"args":sys.argv[1:],"cwd":os.getcwd()}))\nsys.exit(int(os.environ.get("FAKE_EXIT",0)))\n')
        nix.chmod(0o755)
        self.env = dict(os.environ, HOME=str(self.root / 'home'), PATH=str(self.bin) + os.pathsep + os.environ['PATH'])
        self.env.pop('FENCED_ENV', None)

    def run_entry(self, *args, entry=None):
        return subprocess.run([str(entry or self.checkout / 'fenced'), *args],
                              cwd=self.root, env=self.env, text=True, capture_output=True)

    def test_manifest_paths_and_cwd(self):
        r=self.run_entry('plan','--manifest','manifest with spaces.yaml')
        self.assertEqual(r.returncode,0,r.stderr)
        data=json.loads(r.stdout)
        self.assertEqual(data['cwd'],str(self.root.resolve()))
        self.assertEqual(data['args'][-4:],['fenced-environment','plan','--manifest','manifest with spaces.yaml'])

    def test_exec_preserves_arguments_and_exit(self):
        self.env['FAKE_EXIT'] = '17'
        r = self.run_entry('exec', 'printf', '%s', '$(touch unsafe); two words')
        self.assertEqual(r.returncode, 17)
        self.assertEqual(json.loads(r.stdout)['args'][-3:], ['printf', '%s', '$(touch unsafe); two words'])
        self.assertFalse((self.root / 'unsafe').exists())

    def test_exec_preserves_downstream_profile_options(self):
        r=self.run_entry('exec','tool','--profile','application-profile','--state-dir','application-state')
        self.assertEqual(r.returncode,0,r.stderr)
        self.assertEqual(json.loads(r.stdout)['args'][-5:],['tool','--profile','application-profile','--state-dir','application-state'])

    def test_relative_symlink(self):
        link = self.root / 'shortcut'
        link.symlink_to('checkout with spaces/fenced')
        r = self.run_entry('doctor', '--help', entry=link)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(str(self.checkout.resolve()) + '#host', json.loads(r.stdout)['args'])

    def test_help_and_invalid_commands_do_not_enter_nix(self):
        self.assertIn('Usage:', self.run_entry('--help').stdout)
        for args in [('wrong',), ('exec',), ('shell', 'unexpected')]:
            self.assertEqual(self.run_entry(*args).returncode, 2)

    def test_explicit_install_dispatch_ignores_environment_selection(self):
        self.env['FENCED_ENV'] = 'work'
        result = self.run_entry('install', '--destination', 'outside workspace')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['args'][-7:], ['--command', 'python3',
            str(self.checkout.resolve() / 'host/install.py'), '--source', str(self.checkout.resolve()),
            '--destination', 'outside workspace'])

    def test_installed_install_refuses_before_nix_even_from_checkout(self):
        (self.checkout / '.fenced-install.json').write_text('{}')
        link = self.bin / 'fenced'; link.symlink_to(self.checkout / 'fenced')
        result = subprocess.run(['fenced', 'install'], cwd=self.checkout,
                                env=self.env, text=True, capture_output=True)
        self.assertEqual(result.returncode, 2)
        self.assertIn('Git checkout', result.stderr)
        self.assertIn('./fenced install', result.stderr)
        self.assertEqual(result.stdout, '')  # Fake Nix would print its invocation.
        self.assertEqual((self.checkout / '.fenced-install.json').read_text(), '{}')

    def test_list_does_not_select_an_environment(self):
        self.env['FENCED_ENV'] = 'ignored'
        result = self.run_entry('list', '--json')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['args'][-3:], ['fenced-environment', 'list', '--json'])

    def test_model_is_additive(self):
        args = json.loads(self.run_entry('model', 'plan', '--env', 'company').stdout)['args']
        self.assertEqual(args[-5:], ['--command', 'fenced-model', 'plan', '--env', 'company'])

    def test_shell_and_validate(self):
        self.assertNotIn('--command',json.loads(self.run_entry('host-shell').stdout)['args'])
        self.assertEqual(self.run_entry('shell').returncode,2)
        self.assertEqual(self.run_entry('validate','--profile','p.json').returncode,2)

    def test_normal_commands_require_manifest_and_never_legacy_apply(self):
        for action in ('init','start','stop','plan','validate','meta','story','launch','configure'):
            self.assertEqual(self.run_entry(action).returncode,2)
        args=json.loads(self.run_entry('start','--env','dev').stdout)['args']
        self.assertEqual(args[-4:],['fenced-environment','start','--env','dev'])
        self.assertNotIn('--apply',args)

    def test_explicit_manifest_dispatch_and_host_alias(self):
        for action in ('init', 'create', 'start', 'stop', 'shell'):
            r = self.run_entry(action, '--env', 'dev')
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(json.loads(r.stdout)['args'][-4:], ['fenced-environment', action, '--env', 'dev'])
        self.assertNotIn('--command', json.loads(self.run_entry('host-shell').stdout)['args'])
        self.assertEqual(self.run_entry('start', '--env', 'dev', '--profile', 'legacy').returncode, 2)

    def test_manifest_discovery_selects_shell_but_never_init(self):
        directory = Path(self.env['HOME']) / '.config/fenced/environments'; directory.mkdir(parents=True)
        (directory / 'dev.yaml').write_text('{}')
        self.assertIn('fenced-environment', json.loads(self.run_entry('start').stdout)['args'])
        self.assertEqual(self.run_entry('init').returncode,2)
        self.assertEqual(json.loads(self.run_entry('shell').stdout)['args'][-2:], ['fenced-environment','shell'])
        self.env['FENCED_ENV'] = 'dev'
        self.assertEqual(self.run_entry('shell').returncode,0)
        self.assertEqual(self.run_entry('init').returncode,2)
        self.assertEqual(self.run_entry('start','--profile','legacy','--state-dir','state').returncode,2)


if __name__ == '__main__':
    unittest.main()
