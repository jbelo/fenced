"""Offline image launcher preservation (no provider installers or credentials)."""
import importlib.util
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('image_cli_install', ROOT/'scripts/install-agent-cli-launchers.py')
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)


class ImageUpgradeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        launcher = self.root/'usr/local/libexec/fenced-agent-cli-launcher'
        launcher.parent.mkdir(parents=True)
        launcher.write_text((ROOT/'scripts/agent-cli-launcher.sh').read_text().replace(
            '/opt/fenced-tools/image-bin', str(self.root/'opt/fenced-tools/image-bin')))

    def commands(self, directory='usr/local/bin', linked=False):
        for tool in installer.TOOLS:
            entry = self.root/directory/tool
            entry.parent.mkdir(parents=True, exist_ok=True)
            if linked:
                target = self.root/'opt/packages'/tool/'bin'/tool
                target.parent.mkdir(parents=True)
                # Resolve symlinks like package launchers before locating siblings.
                target.write_text('#!/bin/sh\ncat "$(dirname "$(readlink -f "$0")")/version"\n')
                target.with_name('version').write_text(tool+' 1.2.3\n')
                entry.symlink_to(target)
            else:
                target = entry
                target.write_text('#!/bin/sh\ncat "$(dirname "$0")/'+tool+'-version"\n')
                target.with_name(tool+'-version').write_text(tool+' 1.2.3\n')
            target.chmod(0o755)

    def check_installed(self):
        expected = {tool:tool+' 1.2.3' for tool in installer.TOOLS}
        self.assertEqual(installer.install(self.root), expected)
        env = dict(os.environ, HOME=str(self.root/'empty-home'))
        for tool in installer.TOOLS:
            for path in ('usr/local/bin', 'opt/fenced-tools/image-bin'):
                self.assertEqual(installer.version(self.root/path/tool, env), expected[tool])
        return expected

    def test_plain_scripts_keep_sibling_resolution(self):
        self.commands()
        self.check_installed()
        for tool in installer.TOOLS:
            self.assertTrue((self.root/'usr/local/bin'/('.fenced-image-'+tool)).is_file())
            self.assertFalse((self.root/'opt/fenced-tools/image-bin'/tool).is_symlink())

    def test_package_links_keep_package_location(self):
        self.commands(linked=True)
        self.check_installed()
        for tool in installer.TOOLS:
            self.assertEqual((self.root/'opt/fenced-tools/image-bin'/tool).resolve(),
                             self.root/'opt/packages'/tool/'bin'/tool)

    def test_usr_bin_commands_also_get_local_dispatchers(self):
        self.commands(directory='usr/bin', linked=True)
        self.check_installed()
        for tool in installer.TOOLS:
            self.assertEqual((self.root/'usr/bin'/tool).resolve(),
                             (self.root/'usr/local/bin'/tool).resolve())

    def test_repeat_refuses_before_changing_existing_entries(self):
        self.commands()
        self.check_installed()
        fallback = self.root/'opt/fenced-tools/image-bin/claude'
        before = fallback.read_bytes()
        with self.assertRaisesRegex(ValueError, 'already installed'):
            installer.install(self.root)
        self.assertEqual(fallback.read_bytes(), before)

    def test_missing_tool_and_reserved_sidecar_refuse_before_mutation(self):
        self.commands()
        codex = self.root/'usr/local/bin/codex'
        original = codex.read_bytes()
        codex.unlink()
        with self.assertRaisesRegex(ValueError, 'Missing executable codex'):
            installer.install(self.root)
        self.assertFalse((self.root/'usr/local/bin/claude').is_symlink())
        codex.write_bytes(original)
        codex.chmod(0o755)
        (codex.parent/'.fenced-image-codex').write_text('reserved')
        with self.assertRaisesRegex(ValueError, 'Refusing to overwrite'):
            installer.install(self.root)
        self.assertFalse((self.root/'opt/fenced-tools/image-bin').exists())

    def test_fallback_and_home_dispatch_preserve_arguments_and_exit(self):
        self.commands()
        self.check_installed()
        home = self.root/'test-home'
        bin_dir = home/'.local/bin'
        bin_dir.mkdir(parents=True)
        for tool in installer.TOOLS:
            command = bin_dir/tool
            command.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\nexit 23\n')
            command.chmod(0o755)
            result = subprocess.run([str(self.root/'usr/local/bin'/tool), 'hello world', '--flag'],
                                    env=dict(os.environ, HOME=str(home)), capture_output=True, text=True)
            self.assertEqual(result.returncode, 23)
            self.assertEqual(result.stdout, 'hello world\n--flag\n')

    def test_build_paths_share_offline_installer(self):
        for name in ('Dockerfile', 'host/images/Dockerfile.agent-clis-upgrade'):
            text = (ROOT/name).read_text()
            self.assertIn('RUN python3 /tmp/fenced-install-agent-cli-launchers.py', text)
        upgrade = (ROOT/'host/images/Dockerfile.agent-clis-upgrade').read_text()
        self.assertIn('FROM ${AGENT_IMAGE}', upgrade)
        self.assertNotIn('apt-get', upgrade)
        self.assertNotIn('curl', upgrade)


if __name__ == '__main__':
    unittest.main()
