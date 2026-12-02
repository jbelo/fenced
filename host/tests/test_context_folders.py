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


class MigrationDocker(fixtures.FakeDocker):
    def run(self,*args,**kw):
        if args[:2]==('container','ls'):return []
        return super().run(*args)


class ContextFolderTests(fixtures.EnvironmentTests):
    def setUp(self):
        with patch.object(tempfile,'tempdir','/private/tmp'):super().setUp()
        self.docker=MigrationDocker()
        self.context=self.root/'context';self.context.mkdir()
    def context_manifest(self,entries=None):
        self.manifest['context']=entries if entries is not None else [{'name':'notes','source':str(self.context)}]
        self.path.write_text(json.dumps(self.manifest))
    def test_context_edit_applies_to_next_session_without_recreate(self):
        self.execute('create');self.execute('start')
        before=copy.deepcopy(self.instance().docker.objects)
        self.context_manifest()
        session=self.execute('session',command='true')
        raw=self.docker.objects['container',session['name']]
        mount=next(x for x in raw['Mounts'] if x['Destination']=='/context/notes')
        self.assertEqual(mount['Source'],str(self.context));self.assertFalse(mount['RW'])
        self.assertTrue(all(v['Id']==self.docker.objects[k]['Id'] for k,v in before.items()))
        del self.manifest['context'];self.path.write_text(json.dumps(self.manifest))
        other=self.execute('session',command='true')
        self.assertFalse(any(x['Destination'].startswith('/context/') for x in self.docker.objects['container',other['name']]['Mounts']))
    def test_context_refuses_unsafe_paths_and_names(self):
        protected=self.home/'.ssh';protected.mkdir()
        alias=self.root/'alias';alias.symlink_to(self.context,target_is_directory=True)
        for path in (protected,self.home,self.workspace/'stories',self.workspace,alias):
            with self.subTest(path=path):
                self.context_manifest([{'name':'notes','source':str(path)}])
                with self.assertRaises((m.Error,OSError)):self.instance()
        for entries in ([{'name':'../escape','source':str(self.context)}],
                        [{'name':'same','source':str(self.context)}]*2):
            self.context_manifest(entries)
            with self.assertRaises(m.Error):self.instance()
    def test_context_only_change_is_classified_for_new_sessions(self):
        before=copy.deepcopy(self.manifest);self.context_manifest()
        normalized=self.instance().manifest
        self.assertEqual(m.changes(m.normalize(before,self.path),normalized),[{'field':'context','class':'new-sessions-only'}])
        self.assertEqual(m.desired('dev',m.normalize(before,self.path)),m.desired('dev',normalized))

for name in list(fixtures.EnvironmentTests.__dict__):
    if name.startswith('test_') and name not in ContextFolderTests.__dict__:setattr(ContextFolderTests,name,None)
