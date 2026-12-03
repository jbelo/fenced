"""Synthetic context paths/import journals and retired command behavior."""
import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import test_environment as fixtures
import fenced_environment as e
import fenced_model as m
import fenced_home_import as home


class MigrationDocker(fixtures.FakeDocker):
    def run(self,*args,**kw):
        if args[:2]==('container','ls'):return []
        return super().run(*args)


class HomeImportTests(fixtures.EnvironmentTests):
    def setUp(self):
        with patch.object(tempfile,'tempdir','/private/tmp'):super().setUp()
        self.docker=MigrationDocker()
        self.context=self.root/'context';self.context.mkdir()
    def source(self):
        self.docker.call('volume','create','--label','fixture=smoketest','--label','io.fenced.role=import-source','smoketest-source')
        return self.docker.objects['volume','smoketest-source']
    def test_import_idempotence_and_source_unchanged(self):
        self.execute('create',for_import=True);source=copy.deepcopy(self.source());scripts=[]
        with patch.object(home,'helper',side_effect=lambda *a,**kw:scripts.append((a,kw))):
            self.assertTrue(self.execute('import_home',source='smoketest-source')['imported'])
            self.assertFalse(self.execute('import_home',source='smoketest-source')['imported'])
        self.assertEqual(len(scripts),3)
        self.assertEqual(self.docker.objects['volume','smoketest-source'],source)
        self.assertTrue(scripts[0][1]['readonly'])
        self.assertIn('--no-same-owner',scripts[1][0][1])
        with self.assertRaises(e.Conflict):self.execute('import_home',source='different-source')
    def test_interrupted_import_blocks_start_and_resumes(self):
        self.execute('create',for_import=True);self.source()
        calls=[]
        def fail_publish(*args,**kw):
            calls.append(args)
            if len(calls)==3:raise e.Conflict('interrupted publication')
        with patch.object(home,'helper',side_effect=fail_publish):
            with self.assertRaises(e.Conflict):self.execute('import_home',source='smoketest-source')
        with self.assertRaisesRegex(e.Conflict,'import pending'):self.execute('start')
        with patch.object(home,'helper') as helper:
            self.execute('import_home',source='smoketest-source')
            self.assertEqual(helper.call_count,1) # publishing only; never recopy source
        self.assertEqual(json.loads((self.instance().directory/home.FILE).read_text())['phase'],'complete')
    def test_nonempty_target_refused_before_journal_and_source_change_refused(self):
        self.execute('create',for_import=True);self.source()
        with patch.object(home,'helper',side_effect=e.Conflict('nonempty')):
            with self.assertRaises(e.Conflict):self.execute('import_home',source='smoketest-source')
        self.assertFalse((self.instance().directory/home.FILE).exists())
        with patch.object(home,'helper',side_effect=[None,e.Conflict('interrupted copy')]):
            with self.assertRaises(e.Conflict):self.execute('import_home',source='smoketest-source')
        self.docker.objects['volume','smoketest-source']['CreatedAt']='different'
        with patch.object(home,'helper') as helper:
            with self.assertRaisesRegex(e.Conflict,'identity changed'):self.execute('import_home',source='smoketest-source')
            helper.assert_not_called()
    def test_source_mount_is_readonly_no_copy_network_none(self):
        self.execute('create',for_import=True);self.source();instance=self.instance()
        with instance.locked():
            instance.preflight();home.helper(instance,'true','smoketest-source')
        args=next(c for c in reversed(self.docker.calls) if c[:2]==('container','create'))
        self.assertIn('type=volume,src=smoketest-source,dst=/source,readonly,volume-nocopy',args)
        self.assertEqual(args[args.index('--network')+1],'none')
    def test_import_rejects_started_environment(self):
        self.execute('create',for_import=True);self.source();self.execute('import_home',source='smoketest-source');self.execute('start')
        with self.assertRaisesRegex(e.Conflict,'stopped environment'):self.execute('import_home',source='smoketest-source')

for name in list(fixtures.EnvironmentTests.__dict__):
    if name.startswith('test_') and name not in HomeImportTests.__dict__:setattr(HomeImportTests,name,None)
