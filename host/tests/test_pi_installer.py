"""Installer actions with fake registry/npm, no network or real agent home."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[2]

@unittest.skipUnless(shutil.which('node'),'Node needed to validate installer fixture metadata')
class PiInstallerTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);self.root=Path(tmp.name)
        self.home=self.root/'home';self.home.mkdir();self.bin=self.root/'bin';self.bin.mkdir()
        curl='''import json,sys,os
from pathlib import Path
if os.environ.get('FAIL_FETCH'):sys.exit(22)
a=sys.argv;url=next(x for x in a if x.startswith('https://'));v=url.split('/')[-2];p='@earendil-works/pi-coding-agent'
value={'version':v,'dependencies':{p:v}}
if url.endswith('package-lock.json'):value={'version':v,'lockfileVersion':3,'packages':{'':value,'node_modules/'+p:{'version':v}}}
Path(a[a.index('-o')+1]).write_text(json.dumps(value))
'''
        npm='''import json,os
from pathlib import Path
v=json.loads(Path('package.json').read_text())['version'];p=Path('node_modules/.bin/pi');p.parent.mkdir(parents=True)
p.write_text('#!/bin/sh\\nprintf "%s\\\\n" '+v+'\\n');p.chmod(0o755)
'''
        for name,script in [('curl',curl),('npm',npm)]:
            p=self.bin/name;p.write_text('#!'+sys.executable+'\n'+script);p.chmod(0o755)
        self.env={**os.environ,'HOME':str(self.home),'PATH':str(self.bin)+os.pathsep+os.environ['PATH']}
    def install(self,v='1.8.0',action='install',**env):
        return subprocess.run(['sh',str(ROOT/'scripts/install-agent-pi.sh'),v,action],env={**self.env,**env},capture_output=True,text=True)
    def current(self):return subprocess.check_output([str(self.home/'.local/bin/pi'),'--version'],env=self.env,text=True).strip()
    def test_explicit_upgrade_reuse_and_failed_download_preserve_versions(self):
        result=self.install();self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(self.current(),'1.8.0')
        self.assertEqual(self.install('1.9.0','upgrade',FAIL_FETCH='1').returncode,22)
        self.assertEqual(self.current(),'1.8.0')
        result=self.install('1.9.0','upgrade');self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(self.current(),'1.9.0')
        result=self.install('1.8.0','upgrade',FAIL_FETCH='1');self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(self.current(),'1.8.0')
        self.assertTrue((self.home/'.pi/agent/install/releases/1.9.0/node_modules/.bin/pi').exists())
        self.install('1.9.0');self.assertEqual(self.current(),'1.8.0')
    def test_unknown_existing_entrypoint_is_preserved_and_refused(self):
        p=self.home/'.local/bin/pi';p.parent.mkdir(parents=True);p.write_text('#!/bin/sh\necho owner-version\n');p.chmod(0o755)
        original=p.read_bytes();self.assertEqual(self.install().returncode,0)
        result=self.install(action='upgrade');self.assertNotEqual(result.returncode,0);self.assertIn('Unrecognized Pi entry point',result.stderr)
        self.assertEqual(p.read_bytes(),original)
    def test_make_and_host_share_default_pin(self):
        makefile=self.root/'Makefile'
        makefile.write_text('include '+str(ROOT/'Makefile')+'\nfenced-test-pin:\n\t@echo $(PI_VERSION)\n')
        result=subprocess.run(['make','-s','--no-print-directory','-f',str(makefile),'fenced-test-pin'],cwd=ROOT,capture_output=True,text=True,check=True)
        self.assertEqual(result.stdout.strip(),(ROOT/'scripts/pi-version').read_text().strip())
