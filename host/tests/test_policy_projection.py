"""Consumer permissions never relax private executor state or policy barriers."""
import os
from pathlib import Path
import stat
import unittest
from unittest.mock import patch

import test_environment as fixture
import fenced_environment as e
import fenced_model as m
import fenced_live
import fenced_policy_projection as p
import fenced_reconcile as r
import fenced_state as state


class ProjectionTests(unittest.TestCase):
    setUp = fixture.EnvironmentTests.setUp
    instance = fixture.EnvironmentTests.instance
    execute = fixture.EnvironmentTests.execute
    proxy = fixture.EnvironmentTests.proxy

    def setup_projection(self):
        self.proxy(); self.execute('create')
        self.env = self.instance(); self.root = self.env.directory/'egress-policies'
        self.active = self.root/'squid.conf'; self.text = self.active.read_text()

    def test_exact_modes_independent_of_umask_and_private_state_unchanged(self):
        self.setup_projection()
        for mask in (0o002, 0o077):
            previous = os.umask(mask)
            try:p.publish(self.active,self.text)
            finally:os.umask(previous)
            self.assertEqual(stat.S_IMODE(self.root.stat().st_mode),0o755)
            self.assertEqual(stat.S_IMODE(self.active.stat().st_mode),0o444)
        self.assertEqual(stat.S_IMODE(self.env.directory.stat().st_mode),0o700)
        for name in ('record.json','runtime.json','squid.conf'):
            self.assertEqual(stat.S_IMODE((self.env.directory/name).stat().st_mode),0o600)
        with self.assertRaises(m.Error):state.check_path(self.active)

    def test_plan_read_only_then_create_and_start_upgrade_without_proxy_recreation(self):
        self.setup_projection();self.execute('start')
        identity=self.docker.objects['container',m.resource_name('dev','egress')]['Id']
        inode=self.root.stat().st_ino
        for command in ('create','start'):
            self.active.chmod(0o600);self.root.chmod(0o700)
            value,code=fenced_live.plan(self.path,docker=self.docker)
            self.assertEqual(code,0)
            self.assertTrue(any(x['field']=='proxy.policy_permissions' for x in value['plan']['impact']))
            self.assertEqual(stat.S_IMODE(self.root.stat().st_mode),0o700)
            self.assertEqual(stat.S_IMODE(self.active.stat().st_mode),0o600)
            before=len(self.docker.calls);self.execute(command)
            self.assertEqual(self.root.stat().st_ino,inode)
            self.assertEqual(self.docker.objects['container',m.resource_name('dev','egress')]['Id'],identity)
            self.assertFalse(any(c[:2] in [('container','stop'),('container','kill'),('container','rm')] and identity in c for c in self.docker.calls[before:]))
            self.assertFalse(p.needs_upgrade(self.root,self.text))

    def test_unsafe_permissions_links_owner_and_bytes_are_refused(self):
        self.setup_projection()
        for mode in (0o666,0o644,0o400):
            self.active.chmod(mode)
            with self.assertRaises(m.Error):p.read(self.active)
        self.active.chmod(0o444)
        for mode in (0o777,0o775):
            self.root.chmod(mode)
            with self.assertRaises(m.Error):p.read(self.active)
        self.root.chmod(0o755)
        link=self.root/'link';os.link(self.active,link)
        with self.assertRaises(m.Error):p.read(self.active)
        link.unlink();self.active.unlink();self.active.symlink_to(self.env.directory/'record.json')
        with self.assertRaises(m.Error):p.read(self.active)
        self.active.unlink();p.publish(self.active,self.text)
        with patch.object(p.os,'getuid',return_value=os.getuid()+1):
            with self.assertRaises(m.Error):p.read(self.active)
        with self.assertRaises(m.Error):p.upgrade(self.root,'different policy')
        private=self.root/'unexpected';private.write_text('do not publish');private.chmod(0o600)
        with self.assertRaises(m.Error):p.upgrade(self.root,self.text)
        self.assertEqual(stat.S_IMODE(private.stat().st_mode),0o600)

    def test_upgrade_crash_keeps_bytes_and_retry_is_idempotent(self):
        self.setup_projection();self.root.chmod(0o700);self.active.chmod(0o600)
        with patch.object(p,'make_readable',side_effect=OSError('crash after publication')):
            with self.assertRaises(OSError):p.upgrade(self.root,self.text)
        self.assertEqual(self.active.read_text(),self.text)
        self.assertEqual(stat.S_IMODE(self.root.stat().st_mode),0o700)
        self.assertEqual(stat.S_IMODE(self.active.stat().st_mode),0o444)
        p.upgrade(self.root,self.text);p.upgrade(self.root,self.text)
        self.assertFalse(p.needs_upgrade(self.root,self.text))

    def test_atomic_publication_stages_outside_mount_and_failure_keeps_old_policy(self):
        self.setup_projection();old=self.active.read_text()
        replace=os.replace;seen=[]
        def fail(source,target):
            source=Path(source);seen.append(source)
            self.assertEqual(source.parent,self.env.directory)
            self.assertEqual(stat.S_IMODE(source.stat().st_mode),0o444)
            raise OSError('crash before rename')
        with patch.object(p.os,'replace',side_effect=fail):
            with self.assertRaises(OSError):p.publish(self.active,'new policy')
        self.assertEqual(self.active.read_text(),old)
        self.assertTrue(seen);self.assertFalse(seen[0].exists())
        p.publish(self.active,'new policy');self.assertEqual(p.read(self.active),'new policy')

    def test_generation_mismatch_never_overwritten_and_purge_accepts_projection(self):
        self.setup_projection();generation=next(x for x in self.root.glob('*.conf') if x.name!='squid.conf')
        generation.chmod(0o600);generation.write_text('changed')
        with self.env.locked():
            with self.assertRaises(e.Conflict):r.prepare(self.env,self.env.manifest)
        self.execute('delete',purge=True)
        self.assertFalse(self.root.exists())


if __name__=='__main__':unittest.main()
