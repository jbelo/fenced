"""Real pipe exchange with fake SSH peers; no network or remote host."""
import base64
import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

import test_feedback as base
import fenced_feedback as f
import fenced_feedback_transport as t


class TransportTests(unittest.TestCase):
    setUp = base.FeedbackTests.setUp
    instance = base.FeedbackTests.instance
    execute = base.FeedbackTests.execute
    setup_outbox = base.FeedbackTests.setup_outbox
    write = base.FeedbackTests.write

    def prepare(self):
        self.setup_outbox(); self.write()
        with f.lock('source'):
            source=f.Source(); source.capture(); self.item=source.pending()[0]
        self.cli=Path(__file__).resolve().parents[1]/'bin/fenced-collect'
        self.remote={'name':'fake','target':'fake-host'}

    def test_pipe_export_ack_and_dropped_ack(self):
        self.prepare()
        # Read a complete batch then drop the connection before acknowledgement.
        child=subprocess.Popen([sys.executable,str(self.cli),'--export'],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        wire=t.Wire(child.stdout)
        self.assertEqual(wire.read()['type'],'hello'); self.assertEqual(wire.read()['type'],'draft')
        self.assertEqual(wire.read()['type'],'batch_end')
        child.stdin.close(); child.wait(timeout=10)
        child.stdout.close(); child.stderr.close()
        with f.lock('source'): self.assertEqual(len(f.Source().pending()),1)
        with f.lock('hub'):
            hub=f.Hub(self.config)
            # Hub already committed before a previous ack was dropped.
            hub.file(self.item,'fake')
            result=t.pull(hub,self.remote,command=[sys.executable,str(self.cli),'--export'])
        self.assertEqual(result['duplicate'],1)
        with f.lock('source'): self.assertEqual(f.Source().pending(),[])
        self.assertEqual(len(list((self.hubspace/'inbox').glob('*.md'))),1)

    def test_wire_rejection_and_changed_remote_identity(self):
        self.prepare()
        bad=copy.deepcopy(self.item)
        content=b'---\nstory: Invalid\nstatus: done\n---\nbody'
        bad['content_base64']=base64.b64encode(content).decode()
        bad['provenance']['content_sha256']=f.digest(content)
        bad['id']=f.draft_id(bad['provenance'])
        with f.lock('source'):
            source=f.Source(); source.ack([{'id':self.item['id'],'outcome':'filed'}],{self.item['id']})
            f.atomic(self.directory/'feedback/pending'/(bad['id']+'.json'),bad)
        with f.lock('hub'):
            hub=f.Hub(self.config)
            result=t.pull(hub,self.remote,command=[sys.executable,str(self.cli),'--export'])
            self.assertEqual(result['rejected'],1)
            pin=hub.directory/'sources/fake.json'
            f.atomic(pin,{'source_host_id':'00000000-0000-4000-8000-000000000001','target':'fake-host'})
            with self.assertRaises(f.Conflict):
                t.pull(hub,self.remote,command=[sys.executable,str(self.cli),'--export'])
        self.assertTrue((self.directory/'feedback/rejected'/(bad['id']+'.json')).exists())
        self.assertFalse(list((self.hubspace/'inbox').glob('*.md')))

    def test_source_ack_validation_is_all_or_nothing(self):
        self.prepare()
        with f.lock('source'):
            source=f.Source()
            with self.assertRaises(f.Conflict):
                source.ack([{'id':self.item['id'],'outcome':'filed'}, {'id':'fb1-'+'0'*64,'outcome':'filed'}],{self.item['id']})
            self.assertEqual(len(source.pending()),1)

    def test_rejected_ack_preserves_snapshot(self):
        self.prepare()
        with f.lock('source'):
            source=f.Source()
            source.ack([{'id':self.item['id'],'outcome':'rejected','reason_code':'format'}],{self.item['id']})
            self.assertEqual(source.pending(),[])
        saved=f.read(self.directory/'feedback/rejected'/(self.item['id']+'.json'))
        self.assertEqual(saved['draft']['content_base64'],self.item['content_base64'])

    def test_capture_crashes_resume_each_durable_boundary(self):
        self.prepare()
        with f.lock('source'):
            source=f.Source(); source.ack([{'id':self.item['id'],'outcome':'filed'}],{self.item['id']})
        original=f.atomic
        for stage in ('pending','intent'):
            self.write('crash-'+stage+'.md')
            failed=[False]
            def crash(path,value):
                original(path,value)
                match=(stage=='pending' and path.parent.name=='pending') or (stage=='intent' and 'pending_id' in value)
                if match and not failed[0]: failed[0]=True; raise OSError('crash')
            with f.lock('source'):
                with patch.object(f,'atomic',side_effect=crash): f.Source().capture()
                source=f.Source(); source.capture()
                matches=[x for x in source.pending() if x['provenance']['source_filename']=='crash-'+stage+'.md']
                self.assertEqual(len(matches),1)
                self.assertFalse(list((self.directory/'feedback/capture').iterdir()))

    def test_ack_crash_after_terminal_receipt_replays_safely(self):
        self.prepare()
        original=f.atomic
        def fail(path,value):
            original(path,value)
            if path.parent.name=='collected': raise OSError('crash after ack receipt')
        with f.lock('source'):
            source=f.Source(); decisions=[{'id':self.item['id'],'outcome':'filed'}]
            with patch.object(f,'atomic',side_effect=fail):
                with self.assertRaises(OSError): source.ack(decisions,{self.item['id']})
            self.assertEqual(len(source.pending()),1)
            source.ack(decisions,{self.item['id']})
            self.assertEqual(source.pending(),[])

    def test_capture_rename_crash_recovers(self):
        self.prepare(); self.write('rename.md')
        original=f.os.rename; failed=[False]
        def fail(src,dst):
            original(src,dst)
            if Path(dst).name=='input' and not failed[0]: failed[0]=True; raise OSError('crash after move')
        with f.lock('source'):
            with patch.object(f.os,'rename',side_effect=fail): f.Source().capture()
            source=f.Source(); source.capture()
            self.assertEqual(len(source.pending()),2)
            self.assertFalse(list((self.directory/'feedback/capture').iterdir()))

    def test_malformed_wire_size_and_duplicate_json(self):
        for data in (b'{"type":"hello","type":"bad"}\n', b'x'*(t.MAX_LINE+2)+b'\n'):
            r,w=os.pipe()
            # A subprocess writes, avoiding pipe-capacity deadlock in the test.
            child=subprocess.Popen([sys.executable,'-c','import os,sys;os.write(int(sys.argv[1]),sys.stdin.buffer.read())',str(w)],
                                   stdin=subprocess.PIPE,pass_fds=(w,))
            os.close(w)
            with os.fdopen(r,'rb') as stream:
                child.stdin.write(data); child.stdin.close()
                with self.assertRaises((f.Conflict, f.m.Error)): t.Wire(stream).read()
            child.wait(timeout=5)

    def test_remote_failure_does_not_skip_other_sources(self):
        self.prepare()
        config={**self.config,'remotes':[self.remote,{'name':'next','target':'next'}]}
        with patch.object(t,'pull',side_effect=[OSError('unreachable'),{'name':'next','errors':[]}]) as pull:
            result=f.collect(config)
        self.assertEqual(pull.call_count,2); self.assertEqual(result['code'],1)
        self.assertEqual(result['sources'][0]['filed'],1)
