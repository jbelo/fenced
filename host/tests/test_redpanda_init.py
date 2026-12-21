"""Exercise the extra through real lifecycle dispatch, with fake Docker only."""
import json
import unittest
from unittest.mock import patch

import test_environment as fixtures
import test_managed_services as managed
import fenced_observe as observer
import fenced_model as model


class RedpandaDocker(managed.ServiceDocker):
    fail_set = False
    mismatch = False
    def __init__(self):
        super().__init__()
        self.config_calls = []
    def call(self, kind, action, *args, **kw):
        if 'segment_fallocation_step' in args:
            self.config_calls.append((kind, action, *args))
            if 'set' in args:
                if self.fail_set: raise observer.InspectionError('fake failure')
                if self.mismatch: return ''
        return super().call(kind, action, *args, **kw)


class RedpandaInitializationTests(unittest.TestCase):
    setUp = fixtures.EnvironmentTests.setUp
    instance = fixtures.EnvironmentTests.instance
    execute = managed.ManagedServiceTests.execute

    def prepare(self):
        self.docker = RedpandaDocker()
        self.manifest['capabilities'] = {'redpanda': {'mode': 'managed'}}
        self.path.write_text(json.dumps(self.manifest))
        self.execute('create')

    def writes(self):
        return [c for c in self.docker.config_calls if 'set' in c]

    def test_new_start_and_repeat_start(self):
        self.prepare()
        self.assertEqual(self.docker.config_calls, [])
        self.execute('start')
        self.assertEqual(self.docker.segment_step, '4096')
        self.assertEqual(len(self.writes()), 1)
        cid = self.docker.objects['container', model.resource_name('dev', 'redpanda')]['Id']
        for call in self.docker.config_calls:
            self.assertEqual(call[:3], ('container', 'exec', cid))
            self.assertIn('timeout', call)
            self.assertIn('admin.hosts=127.0.0.1:9644', call)
        self.execute('start')
        self.assertEqual(len(self.writes()), 1)

    def test_already_correct_does_not_write(self):
        self.prepare(); self.docker.segment_step = '4096'
        self.execute('start')
        self.assertEqual(self.writes(), [])

    def test_service_start_and_explicit_init_repair_without_replacement(self):
        self.prepare(); self.execute('start')
        before = {k: v['Id'] for k, v in self.docker.objects.items()}
        for action in ('start', 'init'):
            self.docker.segment_step = '33554432'
            self.execute('service', action=action, key='redpanda')
            self.assertEqual(self.docker.segment_step, '4096')
            self.assertEqual(before, {k: v['Id'] for k, v in self.docker.objects.items()})

    def test_set_failure_is_clear_and_retryable(self):
        self.prepare(); self.docker.fail_set = True
        with self.assertRaisesRegex(observer.InspectionError, 'redpanda: segment_fallocation_step configuration set failed'):
            self.execute('start')
        self.docker.fail_set = False
        self.execute('start')
        self.assertEqual(self.docker.segment_step, '4096')

    def test_readback_mismatch_is_bounded_and_fails(self):
        self.prepare(); self.docker.mismatch = True
        with patch('time.sleep'):
            with self.assertRaisesRegex(observer.InspectionError, 'segment_fallocation_step read-back mismatch'):
                self.execute('start')
        self.assertEqual(len(self.writes()), 1)
        self.assertEqual(len(self.docker.config_calls), 7)  # initial get, set, five read-backs

    def test_read_only_probes_and_unchanged_create_do_not_initialize(self):
        self.prepare(); self.execute('start')
        self.docker.segment_step = '33554432'
        before = list(self.docker.config_calls)
        self.execute('service', action='status', key='redpanda')
        self.execute('create')
        self.assertEqual(self.docker.segment_step, '33554432')
        self.assertEqual(self.docker.config_calls, before)
