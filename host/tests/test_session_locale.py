"""Final manifest session environment, without Docker or real user state."""
import json
import unittest
from unittest.mock import patch

import test_environment as base
from test_managed_services import ServiceDocker


class SessionLocaleTests(unittest.TestCase):
    instance = base.EnvironmentTests.instance
    execute = base.EnvironmentTests.execute
    proxy = base.EnvironmentTests.proxy

    def setUp(self):
        base.EnvironmentTests.setUp(self)
        self.docker = ServiceDocker()
        self.manifest['capabilities'] = {'openbao': {'mode': 'managed', 'start': 'on-demand'}}
        self.path.write_text(json.dumps(self.manifest))

    def check_locale(self, proxy):
        if proxy: self.proxy()
        self.execute('create'); self.execute('start')
        expected = {'SHELL': '/bin/bash', 'LANG': 'C.UTF-8', 'LC_CTYPE': 'C.UTF-8',
                    'TERM': 'xterm-256color', 'COLORTERM': 'truecolor'}
        instance = self.instance()
        adapter = instance.adapters['openbao']
        additions = [key + '=wrong' for key in expected] + list(expected) + ['EXTRA_VALUE=preserved']
        with instance.locked(), patch.object(adapter, 'session_environment',
                                             return_value=adapter.session_environment() + additions):
            session = instance.session(command='true')
        args = next(c for c in self.docker.calls if c[:2] == ('container', 'create') and session['name'] in c)
        entries = [args[i+1] for i, arg in enumerate(args) if arg == '--env']
        pairs = [value.split('=', 1) for value in entries]
        effective = dict(pairs)  # Docker's final occurrence wins.
        for key, value in expected.items():
            self.assertEqual(effective[key], value)
            self.assertEqual(sum(name == key for name, value in pairs), 1)
        self.assertEqual(effective['EXTRA_VALUE'], 'preserved')
        self.assertEqual(effective['HOME'], '/home/agent')
        self.assertEqual(effective['BAO_ADDR'], 'http://openbao:8200')

    def test_locale_with_proxy_egress(self): self.check_locale(True)
    def test_locale_without_egress(self): self.check_locale(False)
