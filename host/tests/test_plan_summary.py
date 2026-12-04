import contextlib
import copy
import io
import json
from pathlib import Path
import runpy
import sys
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'lib'))
import fenced_live as live

class PlanSummaryTests(unittest.TestCase):
    def result(self):
        return {'name':'demo','plan':{'state':'running','environment_id':'identity','changes':[{'field':'egress','class':'in-place'}],'requires_new_environment':False},'guidance':{'skills':[{'name':'kms-run','source':'extra:kms'}]},'conflicts':[],'warnings':[]}
    def test_summary_classes_actions_skills_and_blockers(self):
        result=self.result();result['plan']['impact']=[dict(field='capabilities.example',components=['example'],action='recreate',session_impact='breaking',stop_required=True)];result['conflicts']=['missing pool record'];result['warnings']=['daemon changed']
        text=live.summary(result)
        self.assertEqual(len(text.splitlines()),3)
        for part in ('egress (in-place)','stop the environment','exit active sessions','kms-run','missing pool record','daemon changed'):self.assertIn(part,text)
        result['plan']['requires_new_environment']=True
        self.assertIn('create a new environment',live.summary(result));self.assertNotIn('before create reconciles',live.summary(result))
    def test_new_sessions_absent_retained_and_unavailable(self):
        result=self.result();result['plan']['changes']=[{'field':'guidance','class':'new-sessions-only'}]
        self.assertIn('new sessions only',live.summary(result));self.assertNotIn('stop the environment',live.summary(result))
        result['plan'].update(state='absent',environment_id=None,changes=[{'field':'*','class':'new-environment'}])
        self.assertIn('run create, then start',live.summary(result))
        result['plan'].update(state='retained',environment_id='identity',changes=[])
        self.assertIn('reuse retained',live.summary(result))
        result['plan']=None;result['conflicts']=['foreign occupant']
        self.assertIn('plan unavailable',live.summary(result));self.assertIn('foreign occupant',live.summary(result))
    def test_cli_default_json_and_exit_codes(self):
        main=runpy.run_path(str(Path(__file__).resolve().parents[1]/'bin/fenced-environment'))['main']
        for code in (0,3):
            for json_mode in (False,True):
                result=self.result();out=io.StringIO()
                with patch('fenced_model.select',return_value=Path('demo.yaml')),patch.object(live,'plan',return_value=(result,code)),contextlib.redirect_stdout(out):
                    actual=main(['plan','--env','demo']+(['--json'] if json_mode else []))
                self.assertEqual(actual,code)
                if json_mode:self.assertEqual(json.loads(out.getvalue()),result)
                else:self.assertEqual(out.getvalue().strip(),live.summary(result))
