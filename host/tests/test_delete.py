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
        directory=self.instance().directory;before={str(p.relative_to(directory)):p.read_bytes() for p in directory.rglob('*') if p.is_file()};calls=len(self.docker.calls)
        with self.assertRaisesRegex(e.Conflict,'delete.*--sessions'):self.execute('delete')
        self.assertEqual(before,{str(p.relative_to(directory)):p.read_bytes() for p in directory.rglob('*') if p.is_file()});self.assertEqual(calls,len(self.docker.calls))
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

    def test_purge_retires_uuid_only_after_private_removal(self):
        self.execute('create');old=self.record()['environment_id'];self.execute('delete')
        self.execute('delete',purge=True)
        self.assertEqual(self.docker.objects,{})
        directory=self.instance().directory
        self.assertFalse(any((directory/n).exists() for n in ('record.json','runtime.json','operation.json')))
        self.execute('delete',purge=True);self.execute('create')
        self.assertNotEqual(old,self.record()['environment_id'])

    def test_purge_resumes_after_volume_removal_without_replacing_data(self):
        self.execute('create');call=self.docker.call
        def fail(kind,action,*args,**kw):
            value=call(kind,action,*args,**kw)
            if kind=='volume' and action=='rm':raise o.InspectionError('interrupted volume removal')
            return value
        with patch.object(self.docker,'call',side_effect=fail):
            with self.assertRaises(o.InspectionError):self.execute('delete',purge=True)
        with self.assertRaises(e.Conflict):self.execute('delete')
        self.execute('delete',purge=True);self.assertEqual(self.docker.objects,{})

    def test_purge_metadata_retirement_survives_record_unlink(self):
        from pathlib import Path
        self.execute('create');identity=self.record()['environment_id'];directory=self.instance().directory
        unlink=Path.unlink
        def fail(path,*args,**kwargs):
            value=unlink(path,*args,**kwargs)
            if path==directory/'record.json':raise OSError('crash after record unlink')
            return value
        with patch.object(Path,'unlink',fail):
            with self.assertRaises(OSError):self.execute('delete',purge=True)
        self.assertFalse((directory/'record.json').exists())
        journal=json.loads((directory/'operation.json').read_text())
        self.assertEqual(journal['retirement_record']['environment_id'],identity)
        with self.assertRaises(e.Conflict):self.execute('create')
        self.execute('delete',purge=True)
        self.assertFalse((directory/'operation.json').exists())
        self.execute('create');self.assertNotEqual(identity,self.record()['environment_id'])

    def test_pending_create_requires_resume_and_absent_is_noncreating(self):
        self.assertEqual(self.execute('delete')['state'],'absent')
        self.assertFalse(self.instance().directory.exists())
        self.docker.fail_after='internal'
        with self.assertRaises(o.InspectionError):self.execute('create')
        calls=len(self.docker.calls)
        with self.assertRaises(e.Conflict):self.execute('delete')
        self.assertEqual(calls,len(self.docker.calls))


if __name__=='__main__':unittest.main()
