"""Every retired entry point must fail before any resource helper call."""
import json,os,subprocess,tempfile,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
class MakeRetirementTests(unittest.TestCase):
    def test_all_retired_targets_are_fail_only_even_with_legacy_overrides(self):
        targets=json.loads((Path(__file__).with_name('retired-make-targets.json')).read_text())
        with tempfile.TemporaryDirectory() as tmp:
            tmp=Path(tmp);log=tmp/'calls'
            for name in ('docker','fenced','rm','chown','install','nested-make'):
                p=tmp/name;p.write_text('#!/bin/sh\nprintf "%s\\n" called >> "'+str(log)+'"\nexit 99\n');p.chmod(0o755)
            env={**os.environ,'PATH':str(tmp)+os.pathsep+os.environ['PATH']}
            for makefile,names in targets.items():
                for name in names:
                    with self.subTest(makefile=makefile,target=name):
                        result=subprocess.run(['/usr/bin/make','-j4','-f',str(ROOT/makefile),name,
                            'MAKE='+str(tmp/'nested-make'),'AGENTHOME=legacy-default','CASSANDRA_CONTAINER=legacy-default'],
                            cwd=ROOT,env=env,text=True,capture_output=True)
                        self.assertNotEqual(result.returncode,0)
                        self.assertIn(name+' is retired',result.stderr)
                        self.assertFalse(log.exists(),result.stderr)
    def test_retained_build_graph_has_no_retired_prerequisites(self):
        for path,targets in [('Makefile',['build','egress-proxy-build']),('extras/all/Makefile',['agent-all-build','agent-all-check']),
            ('extras/xks-test-proxy/Makefile',['xks-test-proxy-build','xks-test-proxy-check'])]:
            for target in targets:
                result=subprocess.run(['/usr/bin/make','-n','-f',str(ROOT/path),target,'MAKE=echo'],cwd=ROOT,text=True,capture_output=True)
                self.assertEqual(result.returncode,0,result.stderr)
                self.assertNotIn(' is retired',result.stdout)
                if 'xks-' in target:self.assertNotIn('authorized_keys',result.stdout);self.assertNotIn('extras/ssh',result.stdout)
