import contextlib
import io
import json
from pathlib import Path
import runpy
import unittest
from unittest.mock import patch
import test_feedback as base
import fenced_feedback as f
import fenced_model as m
import fenced_state as state

class CollectDiagnosticTests(unittest.TestCase):
    setUp=base.FeedbackTests.setUp
    instance=base.FeedbackTests.instance
    execute=base.FeedbackTests.execute
    setup_outbox=base.FeedbackTests.setup_outbox
    write=base.FeedbackTests.write
    def cli(self):return runpy.run_path(str(Path(__file__).resolve().parents[1]/'bin/fenced-collect'))['main']
    def invoke(self):
        output=io.StringIO();errors=io.StringIO()
        with contextlib.redirect_stdout(output),contextlib.redirect_stderr(errors):code=self.cli()(['--hub-config',str(self.config_path)])
        return code,output.getvalue(),errors.getvalue()
    def test_overlap_explains_real_config_failure(self):
        self.setup_outbox();self.config_path.write_text(json.dumps({'version':1,'workspace':str(self.workspace/'stories')}))
        code,out,err=self.invoke()
        self.assertEqual(code,2);self.assertEqual(out,'');self.assertIn('hub inbox overlaps agent writable path',err)
    def test_schema_errors_do_not_echo_secret_keys_values_or_yaml(self):
        self.setup_outbox()
        for content in ('version: [secret-draft-text',json.dumps({'secret-key':'secret-value'})):
            self.config_path.write_text(content);code,out,err=self.invoke()
            self.assertEqual(code,2)
            self.assertNotIn('secret',out+err)
            self.assertTrue('invalid YAML' in err or 'missing or unknown fields' in err)
        self.assertNotIn('secret',f.diagnostic(m.Error('manifest /secret/path: unknown guidance-only extra: secret')))
        self.assertNotIn('secret',f.diagnostic(OSError('secret-draft-text')))
    def test_top_level_conflicts_and_exit_codes(self):
        self.setup_outbox()
        for error,code,text in ((f.DiagnosticConflict('duplicate ID content conflict'),3,'duplicate ID content conflict'),
                                (state.Changed('state file changed while reading'),3,'state file changed while reading'),
                                (state.Busy('busy'),4,'busy'),(OSError('secret'),1,'operation failed')):
            with self.subTest(error=error),patch.object(f,'collect',side_effect=error):
                actual,out,err=self.invoke();self.assertEqual(actual,code);self.assertIn(text,err);self.assertNotIn('secret',err)
    def test_local_publication_and_capture_reasons_survive_collection(self):
        self.setup_outbox();self.write()
        with patch.object(f.Source,'finish_capture',side_effect=f.DiagnosticConflict('capture incomplete; retry')):
            result=f.collect(self.config)
        self.assertEqual(result['code'],3)
        self.assertEqual(result['sources'][0]['diagnostics'][0]['reason'],'capture incomplete; retry')
        self.assertEqual(set(result['sources'][0]['errors'][0]),{'environment','code'})
        with patch.object(f.Source,'pending',side_effect=f.DiagnosticConflict('pending filename mismatch')):
            result=f.collect(self.config)
        self.assertEqual(result['code'],3);self.assertEqual(result['sources'][0]['reason'],'pending filename mismatch')
