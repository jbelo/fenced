"""Conservative feedback metadata housekeeping with read-only Docker fakes."""
import unittest
from unittest.mock import Mock, patch

import test_feedback as base
import fenced_feedback as f
import fenced_model as m


class CleanupTests(unittest.TestCase):
    setUp = base.FeedbackTests.setUp
    instance = base.FeedbackTests.instance
    execute = base.FeedbackTests.execute
    setup_outbox = base.FeedbackTests.setup_outbox
    write = base.FeedbackTests.write

    def prepare(self):
        session=self.setup_outbox()
        self.session_id=session['session_id']
        self.provenance=self.directory/'feedback/sessions'/(self.session_id+'.json')
        self.docker_probe=Mock()
        self.docker_probe.run.return_value=[]
        return session

    def capture(self):
        with f.lock('source'):
            source=f.Source(); source.capture(); return source

    def test_absence_removes_empty_outbox_and_record_but_keeps_pending_and_rejected_provenance(self):
        self.prepare(); original=f.read(self.provenance)
        self.write(); self.write('bad.md',b'bad')
        with patch.object(f.observer,'Docker',return_value=self.docker_probe) as factory:
            source=self.capture()
        factory.assert_called_once_with('default')
        self.docker_probe.runtime.assert_called_once()
        calls=self.docker_probe.run.call_args_list
        self.assertEqual(len(calls),2)
        self.assertTrue(all(call.args[:2]==('container','ls') and '--all' in call.args for call in calls))
        self.assertIn('io.fenced.session-id='+self.session_id,calls[1].args)
        self.assertFalse(self.outbox.exists()); self.assertFalse(self.provenance.exists())
        with f.lock('source'):
            pending=source.pending()
            self.assertEqual(len(pending),1)
            self.assertEqual(pending[0]['provenance']['session_id'],self.session_id)
            self.assertEqual(pending[0]['provenance']['story_path'],original['story_path'])
        intents=list((self.directory/'feedback/rejected').glob('*/intent.json'))
        self.assertEqual(f.read(intents[0])['provenance'],original)
        result=f.collect(self.config)
        self.assertEqual(result['code'],0); self.assertEqual(result['sources'][0]['filed'],1)

    def test_running_or_exited_container_or_renamed_session_retains_records(self):
        self.prepare()
        expected=m.resource_name('dev','session',self.session_id)
        for names,ids in (([expected],[]),([],['renamed-session-id'])):
            with self.subTest(names=names):
                self.docker_probe.reset_mock()
                self.docker_probe.run.side_effect=[names,ids]
                with patch.object(f.observer,'Docker',return_value=self.docker_probe): self.capture()
                self.assertTrue(self.outbox.exists()); self.assertTrue(self.provenance.exists())

    def test_unavailable_runtime_or_failed_listing_does_not_block_collection(self):
        self.prepare()
        for failure in ('runtime','names','ids'):
            with self.subTest(failure=failure):
                self.write()
                probe=Mock()
                if failure=='runtime': probe.runtime.side_effect=f.observer.InspectionError('unavailable')
                elif failure=='names': probe.run.side_effect=f.observer.InspectionError('failed')
                else: probe.run.side_effect=[[],f.observer.InspectionError('failed')]
                with patch.object(f.observer,'Docker',return_value=probe):
                    result=f.collect(self.config)
                self.assertEqual(result['code'],0,result)
                self.assertTrue(self.outbox.exists()); self.assertTrue(self.provenance.exists())

    def test_nonempty_outbox_and_unfinished_capture_skip_docker_and_cleanup(self):
        self.prepare(); self.write('unfinished.tmp',b'not ready')
        with patch.object(f.observer,'Docker') as docker: self.capture(); docker.assert_not_called()
        self.assertTrue(self.provenance.exists())
        (self.outbox/'unfinished.tmp').unlink()
        job=f.private(self.directory/'feedback/capture/unfinished')
        f.atomic(job/'intent.json',{'filename':'missing.md','provenance':f.read(self.provenance),'captured_at':f.now()})
        with patch.object(f.observer,'Docker') as docker:
            source=self.capture(); docker.assert_not_called()
        self.assertTrue(source.errors); self.assertTrue(self.provenance.exists())
        self.assertTrue(self.outbox.exists())

    def test_applied_context_missing_directory_retry_and_status_no_probe(self):
        self.prepare()
        record=f.read(self.directory/'record.json')
        record['manifest']['runtime']['context']='applied-context'
        f.atomic(self.directory/'record.json',record)
        self.outbox.rmdir()  # Interrupted cleanup after rmdir, before record unlink.
        with patch.object(f.observer,'Docker',return_value=self.docker_probe) as factory:
            self.capture()
            factory.assert_called_once_with('applied-context')
        self.assertFalse(self.provenance.exists())
        with patch.object(f.observer,'Docker') as docker:
            f.status(self.config); docker.assert_not_called()
