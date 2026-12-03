"""Timer installation in synthetic HOME with launchctl mocked, never a real job."""
import json
from pathlib import Path
import plistlib
import unittest
from unittest.mock import patch

import test_feedback as base
import fenced_feedback as f
import fenced_feedback_timer as t


class TimerTests(unittest.TestCase):
    setUp = base.FeedbackTests.setUp
    instance = base.FeedbackTests.instance
    execute = base.FeedbackTests.execute
    setup_outbox = base.FeedbackTests.setup_outbox

    def prepare(self):
        self.setup_outbox()
        self.installed=f.private(self.home/'.local/share/fenced')
        self.launcher=self.installed/'fenced'; self.launcher.write_text('#!/bin/sh\nexit 0\n'); self.launcher.chmod(0o700)
        f.atomic(self.installed/'.fenced-install.json',{'version':1})
        self.loaded=False; self.calls=[]
    def command(self,*args):
        self.calls.append(args)
        if args[0]=='print': return 0 if self.loaded else 1
        if args[0]=='bootstrap': self.loaded=True; return 0
        if args[0]=='bootout': self.loaded=False; return 0
        raise AssertionError(args)
    def test_explicit_install_repeat_status_remove(self):
        self.prepare()
        with patch.object(t.platform,'system',return_value='Darwin'),patch.object(t,'command',side_effect=self.command):
            value=t.change('install',self.config_path,self.launcher,120)
            self.assertTrue(self.loaded)
            plist=plistlib.loads(Path(value['path']).read_bytes())
            self.assertEqual(plist['ProgramArguments'],[str(self.launcher),'collect','--hub-config',str(self.config_path)])
            self.assertEqual(plist['StartInterval'],120); self.assertFalse(plist['RunAtLoad'])
            self.assertNotIn('sh',plist['ProgramArguments'])
            before=len(self.calls); self.assertEqual(f.status(self.config)['timer'],'installed'); self.assertEqual(len(self.calls),before)
            t.change('install',self.config_path,self.launcher,120)
            self.assertEqual(sum(c[0]=='bootstrap' for c in self.calls),1)
            t.change('remove'); self.assertFalse(self.loaded); self.assertFalse(Path(value['path']).exists())
            t.change('remove')
    def test_refuse_modified_plist_and_non_macos(self):
        self.prepare()
        with patch.object(t.platform,'system',return_value='Linux'):
            with self.assertRaises(f.Conflict): t.change('install',self.config_path,self.launcher)
        with patch.object(t.platform,'system',return_value='Darwin'),patch.object(t,'command',side_effect=self.command):
            t.change('install',self.config_path,self.launcher)
            plist,_=t.paths(); plist.write_text('operator changed it')
            with self.assertRaises(f.Conflict): t.change('remove')
            self.assertTrue(plist.exists())
    def test_failed_bootstrap_retry_and_unmanaged_path(self):
        self.prepare()
        with patch.object(t.platform,'system',return_value='Darwin'),patch.object(t,'command',return_value=1):
            with self.assertRaises(f.Conflict): t.change('install',self.config_path,self.launcher)
            self.assertEqual(t.status(),'unknown')
        with patch.object(t.platform,'system',return_value='Darwin'),patch.object(t,'command',side_effect=self.command):
            t.change('install',self.config_path,self.launcher); t.change('remove')
            plist,_=t.paths(); plist.write_text('unmanaged'); plist.chmod(0o600)
            with self.assertRaises(f.Conflict): t.change('install',self.config_path,self.launcher)
