"""Creation-time caps without changing existing-container compatibility."""
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import test_environment as fixtures
import fenced_model as m
import test_managed_services as managed
import test_foundationdb_lifecycle as fdb
import test_openbao_tls as bao
import test_xks_lifecycle as xks
from fenced_container_logs import ARGS

ROOT = Path(__file__).resolve().parents[2]


class ContainerLogTests(unittest.TestCase):
    def fixture(self, cls):
        fixture = cls()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        return fixture

    def capped(self, args):
        self.assertEqual(args.count('--log-driver'), 1)
        self.assertEqual(args[args.index('--log-driver') + 1], 'json-file')
        self.assertEqual([args[i+1] for i,a in enumerate(args) if a == '--log-opt'],
                         ['max-size=10m', 'max-file=3'])

    def creation(self, fixture, name):
        return next(c for c in fixture.docker.calls
                    if c[:2] == ('container','create') and name in c)

    def test_proxy_sessions_helpers_and_existing_uncapped_container(self):
        f = self.fixture(fixtures.EnvironmentTests)
        f.proxy(); f.execute('create')
        proxy = next(v for (k,n),v in f.docker.objects.items()
                     if k == 'container' and n == m.resource_name('dev','egress'))
        self.capped(self.creation(f, m.resource_name('dev','egress')))
        # An old container without a cap must remain valid, with unchanged ID.
        proxy['HostConfig']['LogConfig'] = {'Type':'json-file','Config':{}}
        before = proxy['Id']; calls = len(f.docker.calls)
        f.execute('create'); f.execute('start')
        self.assertEqual(proxy['Id'], before)
        self.assertFalse(any(c[:2] == ('container','create') and m.resource_name('dev','egress') in c for c in f.docker.calls[calls:]))
        for kw in ({'command':'true'}, {'defer_start':True}, {'command':'exec bash','defer_start':True}):
            with self.subTest(kw=kw):
                session = f.execute('session', **kw)
                self.capped(self.creation(f, session['name']))
        env = f.instance()
        with env.locked():
            env.images['agent'] = 'sha256:' + '1' * 64
            env.ephemeral('true')
        helper = [c for c in f.docker.calls if c[:2] == ('container','create')][-1]
        self.assertNotIn('--log-driver', helper)

    def test_generic_managed_service(self):
        f = self.fixture(managed.ManagedServiceTests)
        f.execute('create')
        self.capped(self.creation(f, m.resource_name('dev', 'openbao')))

    def test_foundationdb(self):
        f = self.fixture(fdb.FoundationDBTests)
        f.configure(); f.execute('create')
        self.capped(self.creation(f, m.resource_name('dev', 'foundationdb')))

    def test_openbao_tls(self):
        f = self.fixture(bao.OpenBaoTLSTests)
        f.execute('create')
        self.capped(self.creation(f, m.resource_name('dev', 'openbao')))

    def test_xks(self):
        f = self.fixture(xks.XksFixtureTests)
        f.execute('create')
        self.capped(self.creation(f, m.resource_name('dev', 'xks-test-proxy')))

    def test_standalone_tls_service_only(self):
        spec = importlib.util.spec_from_file_location('log_test_tls', ROOT/'extras/openbao/scripts/tls.py')
        module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
        missing = subprocess.CompletedProcess([], 1, stdout='')
        with patch.object(module.subprocess, 'run', return_value=missing), \
             patch.object(module, 'run', return_value='') as run, \
             patch('sys.argv', ['tls.py','up']), contextlib.redirect_stdout(io.StringIO()):
            module.main()
        creates = [c.args for c in run.call_args_list if c.args[0] == 'run']
        self.assertEqual(len(creates), 2)
        self.assertNotIn('--log-driver', creates[0])
        self.capped(creates[1])

    def test_bash_launcher_policy_matches_shared_module(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp); binary = root/'docker'
            binary.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n')
            binary.chmod(0o755)
            env = dict(os.environ, PATH=str(root)+os.pathsep+os.environ['PATH'])
            result = subprocess.run(['bash', str(ROOT/'bin/run-shell'), '--workspace-root',temp,
                                     '--no-egress-proxy','--no-tmux'], env=env,
                                    text=True,capture_output=True,check=True)
            args = result.stdout.splitlines()
            self.capped(args)
            index = args.index('--log-driver')
            self.assertEqual(tuple(args[index:index+len(ARGS)]), ARGS)
