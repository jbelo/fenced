import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

HELPER=Path(__file__).resolve().parents[2]/'extras/kms/skills/kms-run/kms-test-env'

class KMSHelperTests(unittest.TestCase):
    def test_scoped_mapping_and_no_tracing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);bin=root/'bin';bin.mkdir()
            for name,output in [('curl',''),('fdbcli','The database is available.'),('python3','')]:
                p=bin/name;p.write_text('#!/bin/sh\ncat >/dev/null < /dev/null\nprintf "%s\\n" "'+output+'"\n');p.chmod(0o755)
            for name in ('ca','token','cluster','xks'): (root/name).write_text('fixture-'+name)
            env={**os.environ,'HOME':str(root),'PATH':str(bin)+':'+os.environ['PATH'],'BAO_ADDR':'https://openbao:8443','BAO_CACERT':str(root/'ca'),
                 'BAO_TOKEN_FILE':str(root/'token'),'FDB_CLUSTER_FILE':str(root/'cluster'),'KAFKA_BROKERS':'redpanda:9092',
                 'XKS_ENDPOINT':'https://xks-proxy.test:19443/example/uri/path/prefix','XKS_CA_FILE':str(root/'xks'),'FENCED_SESSION_HOST':'session-'+'a'*32}
            script='test "$FDB_USE_EXTERNAL" = true && test "$SSL_CERT_FILE" = "$XKS_CA_FILE" && test "$OPENBAO_TEST_ADMIN_TOKEN" = fixture-token && test "$OPENBAO_TEST_TOKENREVIEW_URL" = http://session-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa:18443 && test "$XKS_PROXY_USE_EXTERNAL" = true'
            result=subprocess.run(['bash','-x',str(HELPER),'sh','-c',script],env=env,capture_output=True,text=True)
            self.assertEqual(result.returncode,0,result.stderr);self.assertNotIn('fixture-token',result.stderr)
            del env['FDB_CLUSTER_FILE']
            result=subprocess.run(['bash',str(HELPER),'touch',str(root/'must-not-run')],env=env,capture_output=True,text=True)
            self.assertEqual(result.returncode,2);self.assertFalse((root/'must-not-run').exists())
