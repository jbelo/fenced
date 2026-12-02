"""Install reviewed snapshots using isolated HOME and private Git fixtures only."""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('fenced_install', ROOT / 'host/install.py')
installer = importlib.util.module_from_spec(spec); spec.loader.exec_module(installer)


class InstallTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve(); self.home = self.root / 'home'; self.home.mkdir(mode=0o700)
        change = patch.dict(os.environ, HOME=str(self.home)); change.start(); self.addCleanup(change.stop)
        self.source = self.root / 'workspace/checkout'; self.source.mkdir(parents=True)
        self.target = self.home / '.local/share/fenced'
        self.git('init', '-q')
        self.git('config', 'user.name', 'Install test'); self.git('config', 'user.email', 'install@example.invalid')
        self.git('config', 'commit.gpgsign', 'false')  # Private disposable fixture only.
        for name in ('fenced', 'flake.nix', 'flake.lock', 'host/lib/fenced_state.py', 'host/lib/fenced_model.py'):
            path = self.source / name; path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / name, path)
        self.commit()

    def git(self, *args):
        return subprocess.run(['git', '-C', str(self.source), *args], check=True, capture_output=True, text=True).stdout.strip()

    def commit(self):
        self.git('add', '.'); self.git('commit', '-qm', 'Fixture revision')

    def test_snapshot_refresh_preserves_backup_and_never_uses_checkout(self):
        (self.source / 'private-untracked').write_text('must not ship')
        first = installer.install(self.source, self.target)
        self.assertIsNone(first['previous_install']); self.assertFalse((self.target / 'private-untracked').exists())
        self.assertFalse((self.target / '.git').exists())
        self.assertEqual((self.target / 'host/lib/fenced_state.py').stat().st_mode & 0o777, 0o644)
        self.assertEqual(self.target.stat().st_mode & 0o777, 0o700)
        self.assertTrue(os.access(first['command'], os.X_OK))
        (self.source / 'fixture-version').write_text('new revision'); self.commit()
        second = installer.install(self.source, self.target)
        self.assertNotEqual(first['revision'], second['revision'])
        backup = Path(second['previous_install'])
        self.assertEqual(json.loads((backup / installer.MARKER).read_text())['revision'], first['revision'])
        self.assertEqual((self.target / 'fixture-version').read_text(), 'new revision')
        # Removing the checkout cannot change or break installed CLI resolution.
        shutil.rmtree(self.source)
        fake = self.root / 'bin'; fake.mkdir()
        nix = fake / 'nix'; nix.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n'); nix.chmod(0o755)
        result = subprocess.run([second['command'], 'model', 'plan', '--env', 'smoketest'], cwd=self.root,
                                env=dict(os.environ, PATH=str(fake)+os.pathsep+os.environ['PATH']), capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('path:' + str(self.target) + '#host', result.stdout)
        self.assertNotIn(str(self.source), result.stdout)
        # The real gateway import-path check has no checkout dependency either.
        code = 'import sys;sys.path.insert(0,sys.argv[1]);import fenced_state,fenced_model;from pathlib import Path;assert Path(fenced_state.__file__).parent==Path(sys.argv[1]);assert Path(fenced_model.__file__).parent==Path(sys.argv[1])'
        subprocess.run([sys.executable, '-c', code, second['fenced_lib']], check=True)

    def test_installed_source_refused_before_git_or_destination_changes(self):
        (self.source / installer.MARKER).write_text('{}')
        with patch.object(installer, 'git') as git:
            with self.assertRaisesRegex(ValueError, 'not the installed copy'):
                installer.install(self.source, self.target)
            git.assert_not_called()
        self.assertFalse(self.target.exists())

    def test_only_latest_managed_previous_copy_survives(self):
        installer.install(self.source, self.target)
        old = Path(installer.install(self.source, self.target)['previous_install'])
        unknown = self.target.parent / ('.fenced-previous-' + 'f' * 32)
        unknown.mkdir(mode=0o700); (unknown / 'owner-file').write_text('preserve')
        third = installer.install(self.source, self.target)
        self.assertFalse(old.exists()); self.assertTrue(Path(third['previous_install']).exists())
        self.assertIn(str(old), third['removed_previous_installs'])
        self.assertIn(str(unknown), third['preserved_unverified_paths'])
        self.assertEqual((unknown / 'owner-file').read_text(), 'preserve')
        newest = Path(installer.install(self.source, self.target)['previous_install'])
        self.assertFalse(Path(third['previous_install']).exists()); self.assertTrue(newest.exists())

    def test_failed_publication_preserves_previous_and_rolls_back(self):
        installer.install(self.source, self.target)
        old = Path(installer.install(self.source, self.target)['previous_install'])
        rename = Path.rename
        def fail(path, target):
            if path.name.startswith('.fenced-install-'): raise OSError('publication failed')
            return rename(path, target)
        with patch.object(Path, 'rename', fail):
            with self.assertRaises(OSError): installer.install(self.source, self.target)
        self.assertTrue(self.target.exists()); self.assertTrue(old.exists())
        self.assertEqual(list(self.target.parent.glob('.fenced-previous-*')), [old])

    def test_modified_backup_with_link_is_preserved(self):
        installer.install(self.source, self.target)
        old = Path(installer.install(self.source, self.target)['previous_install'])
        outside = self.home / 'precious'; outside.write_text('keep')
        (old / 'substituted').symlink_to(outside)
        result = installer.install(self.source, self.target)
        self.assertIn(str(old), result['preserved_unverified_paths'])
        self.assertTrue(old.exists()); self.assertEqual(outside.read_text(), 'keep')

    def test_dirty_source_unmanaged_destination_and_symlinks_refused(self):
        (self.source / 'fenced').write_text('changed')
        with self.assertRaises(ValueError): installer.install(self.source, self.target)
        self.git('checkout', '--', 'fenced')
        self.target.mkdir(parents=True, mode=0o700)
        (self.target / 'owner-file').write_text('preserve')
        with self.assertRaisesRegex(ValueError, 'unmanaged'): installer.install(self.source, self.target)
        self.assertEqual((self.target / 'owner-file').read_text(), 'preserve')
        link = self.root / 'destination-link'; link.symlink_to(self.target, target_is_directory=True)
        with self.assertRaises(ValueError): installer.install(self.source, link)
        (self.source / 'link').symlink_to('/etc/passwd'); self.commit()
        with self.assertRaisesRegex(ValueError, 'non-regular'): installer.install(self.source, self.home / 'elsewhere')

    def test_registered_legacy_historical_and_explicit_mounts_block_install(self):
        config = self.home / '.config/fenced'; config.mkdir(parents=True)
        policy = config / 'environments/smoketest.yaml'; policy.parent.mkdir()
        policy.write_text(json.dumps({'workspace': {'root': str(self.target.parent), 'writable': []}}))
        with self.assertRaises(ValueError): installer.install(self.source, self.target)
        policy.unlink()
        legacy = config / 'settings.json'; legacy.write_text(json.dumps({'workspace': str(self.target.parent)}))
        with self.assertRaises(ValueError): installer.install(self.source, self.target)
        legacy.unlink()
        record = self.home / '.local/state/fenced/environments/smoketest/record.json'
        record.parent.mkdir(parents=True); record.write_text(json.dumps({'manifest': {'workspace': {'root': str(self.target.parent)}}}))
        with self.assertRaises(ValueError): installer.install(self.source, self.target)
        record.unlink()
        with self.assertRaises(ValueError): installer.install(self.source, self.target, [self.target.parent])
        self.assertFalse(self.target.exists())

    def test_unsafe_parent_and_competing_install_fail_closed(self):
        self.target.parent.mkdir(parents=True); self.target.parent.chmod(0o777)
        with self.assertRaises(ValueError): installer.install(self.source, self.target)
        self.target.parent.chmod(0o700)
        installer.install(self.source, self.target)
        import fcntl
        lock = self.target.parent / '.fenced-install.lock'
        with lock.open('r') as stream:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaises(installer.state.Busy): installer.install(self.source, self.target)
        self.assertFalse(list(self.target.parent.glob('.fenced-install-*')))


if __name__ == '__main__': unittest.main()
