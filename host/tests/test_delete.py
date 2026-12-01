"""Owned-resource teardown/recovery, with no live Docker."""
import json
from unittest.mock import patch
import unittest
import uuid

import test_environment as base
import fenced_environment as e
import fenced_observe as o
import fenced_model as m


class DeleteTests(unittest.TestCase):
    setUp = base.EnvironmentTests.setUp
    instance = base.EnvironmentTests.instance
    execute = base.EnvironmentTests.execute
    proxy = base.EnvironmentTests.proxy
    edit_manifest = base.EnvironmentTests.edit_manifest

    def record(self):return json.loads((self.instance().directory/'record.json').read_text())

    def test_retained_repeat_and_recreate_preserve_uuid_data(self):
        self.proxy();self.execute('create');before=self.record();self.execute('start')
        self.assertEqual(self.execute('delete')['state'],'retained')
        record=self.record();self.assertEqual(record['environment_id'],before['environment_id'])
        self.assertEqual(record['resources'],[r for r in before['resources'] if r['kind']=='volume'])
        self.assertTrue(all(k[0]=='volume' for k in self.docker.objects))
        calls=len(self.docker.calls);self.execute('delete');self.assertEqual(calls,len(self.docker.calls))
        self.execute('create');after=self.record()
        self.assertEqual(after['environment_id'],before['environment_id'])
        self.assertEqual([r for r in after['resources'] if r['kind']=='volume'],record['resources'])
        self.assertFalse(any(v.get('State',{}).get('Running') for v in self.docker.objects.values()))

    def test_session_refusal_precedes_any_write_and_delete_cleans_inactive(self):
        self.execute('create');session=self.execute('session',command='sleep 40')
        directory=self.instance().directory;before={p.name:p.read_bytes() for p in directory.iterdir()};calls=len(self.docker.calls)
        with self.assertRaisesRegex(e.Conflict,'delete.*--sessions'):self.execute('delete')
        self.assertEqual(before,{p.name:p.read_bytes() for p in directory.iterdir()});self.assertEqual(calls,len(self.docker.calls))
        self.execute('delete',sessions=True)
        self.assertFalse(any(k[0]=='container' for k in self.docker.objects))

    def test_paused_session_is_resumed_only_for_explicit_graceful_stop(self):
        self.execute('create');session=self.execute('session',command='sleep 40')
        self.docker.objects['container',session['name']]['State'].update(Status='paused')
        with self.assertRaises(e.Conflict):self.execute('delete')
        self.execute('delete',sessions=True)
        self.assertIn(('container','unpause',session['id']),self.docker.calls)

    def test_resume_exact_deletion_after_docker_remove_interruption(self):
        self.proxy();self.execute('create');call=self.docker.call
        def fail(kind,action,*args,**kw):
            value=call(kind,action,*args,**kw)
            if action=='rm':raise o.InspectionError('interrupted after remove')
            return value
        with patch.object(self.docker,'call',side_effect=fail):
            with self.assertRaises(o.InspectionError):self.execute('delete')
        self.assertTrue((self.instance().directory/'operation.json').exists())
        self.execute('delete');self.assertFalse((self.instance().directory/'operation.json').exists())
        self.assertTrue(all(r['kind']=='volume' for r in self.record()['resources']))

    def test_unjournaled_absence_replacement_and_failed_inspect_never_authorize_remove(self):
        self.execute('create');key=next(k for k in self.docker.objects if k[0]=='volume')
        raw=self.docker.objects.pop(key);calls=len(self.docker.calls)
        with self.assertRaises(e.Conflict):self.execute('delete')
        self.assertEqual(calls,len(self.docker.calls))
        self.docker.objects[key]=raw;raw['Labels']['io.fenced.volume-id']=str(uuid.uuid4())
        with self.assertRaises(e.Conflict):self.execute('delete')
        with patch.object(self.docker,'scan',side_effect=o.InspectionError('offline')):
            with self.assertRaises(o.InspectionError):self.execute('delete')
        self.assertEqual(calls,len(self.docker.calls))

    def test_applied_manifest_and_context_used_for_teardown(self):
        self.proxy();self.execute('create')
        self.manifest['runtime']['context']='other';self.manifest['egress']={'mode':'none'};self.edit_manifest()
        self.execute('delete');self.assertTrue(all(k[0]=='volume' for k in self.docker.objects))
        self.assertEqual(self.record()['manifest']['runtime']['context'],'default')

    def test_pending_create_requires_resume_and_absent_is_noncreating(self):
        self.assertEqual(self.execute('delete')['state'],'absent')
        self.assertFalse(self.instance().directory.exists())
        self.docker.fail_after='internal'
        with self.assertRaises(o.InspectionError):self.execute('create')
        calls=len(self.docker.calls)
        with self.assertRaises(e.Conflict):self.execute('delete')
        self.assertEqual(calls,len(self.docker.calls))


if __name__=='__main__':unittest.main()
