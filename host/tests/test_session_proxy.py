"""Final Docker session environment with real capability adapters, fake Docker."""
import contextlib
import copy
import unittest
from unittest.mock import patch

import test_environment as base
import fenced_environment as e
import fenced_model as m


class SessionProxyTests(unittest.TestCase):
    setUp = base.EnvironmentTests.setUp
    instance = base.EnvironmentTests.instance
    execute = base.EnvironmentTests.execute
    proxy = base.EnvironmentTests.proxy

    def test_all_enabled_aliases_and_adapter_override_filter(self):
        self.proxy(); self.execute('create'); self.execute('start')
        instance = self.instance()
        with instance.locked(), contextlib.ExitStack() as stack:
            # Keep resource lifecycle out of this session-argument regression. Use
            # real adapters for aliases/environment; fake complete observations.
            instance.manifest['capabilities'] = {
                'gateway': {'mode': 'external'}, 'foundationdb': {'mode': 'managed'},
                **{key: {'mode': 'managed', 'start': 'on-demand'}
                   for key in ('openbao', 'redpanda', 'cassandra', 'xks-test-proxy')},
            }
            instance.record['manifest'] = copy.deepcopy(instance.manifest)
            instance.images['agent'] = self.docker.image(instance.manifest['image']['reference'])
            resources = [dict(r, status='running') for r in m.desired(instance.name, instance.manifest)]
            stack.enter_context(patch.object(instance, 'preflight'))
            stack.enter_context(patch.object(instance, 'ready'))
            stack.enter_context(patch.object(instance, 'observation', return_value=(
                {'resources': resources}, [], {'state': 'running'})))
            protected = ['NO_PROXY', 'no_proxy', 'HTTP_PROXY', 'http_proxy',
                         'HTTPS_PROXY', 'https_proxy', 'ALL_PROXY', 'all_proxy', 'NODE_USE_ENV_PROXY', 'FENCED_SESSION_HOST', 'PATH']
            for adapter in instance.adapters.values():
                stack.enter_context(patch.object(adapter, 'session_setup', return_value='', create=True))
                stack.enter_context(patch.object(adapter, 'ready_once', side_effect=e.Conflict('stopped'), create=True))
            last = instance.adapters['xks-test-proxy']
            self.assertEqual(last.internal_aliases(), ['xks-proxy.test'])
            self.assertEqual(instance.adapters['gateway'].session_environment(), [])
            original = last.session_environment()
            stack.enter_context(patch.object(last, 'session_environment', return_value=
                original + [key + '=untrusted' for key in protected] + protected + ['KEEP_ME=yes']))
            # Also exercise duplicate alias handling independent of capability order.
            stack.enter_context(patch.object(last, 'internal_aliases', return_value=['xks-proxy.test', 'localhost', 'openbao']))
            result = instance.session(command='true')
        args = next(c for c in self.docker.calls if c[:2] == ('container', 'create') and result['name'] in c)
        entries = [args[i+1] for i, arg in enumerate(args) if arg == '--env']
        pairs = [value.split('=', 1) for value in entries]
        effective = dict(pairs)  # Docker's last value wins: assert the actual effective values.
        expected = ['localhost', '127.0.0.1', effective['FENCED_SESSION_HOST'], 'agent-gateway', 'foundationdb',
                    'openbao', 'redpanda', 'cassandra', 'xks-proxy.test']
        for key in ('NO_PROXY', 'no_proxy'):
            self.assertEqual(effective[key].split(','), expected)
            self.assertEqual(sum(name == key for name, value in pairs), 1)
        for key in ('HTTP_PROXY', 'http_proxy', 'HTTPS_PROXY', 'https_proxy'):
            self.assertEqual(effective[key], 'http://fenced-proxy:3128')
            self.assertEqual(sum(name == key for name, value in pairs), 1)
        self.assertNotIn('ALL_PROXY', effective); self.assertNotIn('all_proxy', effective)
        self.assertEqual(effective['NODE_USE_ENV_PROXY'], '1')
        self.assertEqual(effective['KEEP_ME'], 'yes')
        self.assertTrue(effective['PATH'].startswith('/home/agent/.local/bin:'))
        self.assertNotIn('untrusted', effective['PATH'])
        self.assertIn('FDB_CLUSTER_FILE', effective)
        self.assertEqual(effective['BAO_ADDR'], 'http://openbao:8200')
