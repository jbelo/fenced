"""Home CLI bootstrap/dispatch without credentials, network or Docker."""
import contextlib
import fcntl
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import test_environment as fixtures
import fenced_agent_clis as host

ROOT=Path(__file__).resolve().parents[2]
spec=importlib.util.spec_from_file_location('agent_cli_home',ROOT/'scripts/agent-cli-home.py')
worker=importlib.util.module_from_spec(spec);spec.loader.exec_module(worker)


class AgentCliTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        self.root=Path(temp.name);self.home=self.root/'home'
        self.bin=self.home/'.local/bin';self.bin.mkdir(parents=True)
        self.state=self.home/'.local/state/fenced/agent-clis';self.state.mkdir(parents=True)
        self.image=self.root/'image';self.image.mkdir()
        for tool in worker.TOOLS:self.program(self.image/tool,'echo "image '+tool+' 1.0"')
    def program(self,path,body):path.write_text('#!/bin/sh\n'+body+'\n');path.chmod(0o755)
    def wrapper(self,tool):
        path=self.root/tool
        path.write_text((ROOT/'scripts/agent-cli-launcher.sh').read_text().replace('/opt/fenced-tools/image-bin',str(self.image)))
        path.chmod(0o755);return path
    def invoke(self,path,*args):
        return subprocess.run([str(path),*args],env=dict(os.environ,HOME=str(self.home)),capture_output=True,text=True)
    def test_wrapper_fallback_update_refusal_home_argv_and_exit(self):
        for tool in worker.TOOLS:
            with self.subTest(tool=tool):
                wrapper=self.wrapper(tool)
                result=self.invoke(wrapper,'--version');self.assertIn('image '+tool,result.stdout);self.assertIn('pinned image',result.stderr)
                result=self.invoke(wrapper,'update');self.assertEqual(result.returncode,1);self.assertIn('install',result.stderr);self.assertNotIn('image '+tool,result.stdout)
                self.program(self.bin/tool,'printf "<%s>\\n" "$@"; exit 7')
                result=self.invoke(wrapper,'update','two words','*')
                self.assertEqual(result.returncode,7);self.assertEqual(result.stdout,'<update>\n<two words>\n<*>\n');self.assertEqual(result.stderr,'')
    def test_cached_path_switches_to_home_without_hash_reset(self):
        wrapper=self.wrapper('claude')
        script='hash -p "$1" claude; claude --version; printf "#!/bin/sh\\necho home\\n" > "$HOME/.local/bin/claude"; chmod +x "$HOME/.local/bin/claude"; claude update'
        result=subprocess.run(['bash','-c',script,'test',str(wrapper)],env=dict(os.environ,HOME=str(self.home)),capture_output=True,text=True,check=True)
        self.assertIn('image claude',result.stdout);self.assertTrue(result.stdout.endswith('home\n'))
    def test_home_link_to_wrapper_does_not_recurse(self):
        wrapper=self.wrapper('claude');(self.bin/'claude').symlink_to(wrapper)
        self.assertIn('image claude',self.invoke(wrapper,'--version').stdout)
    def test_installs_only_missing_and_preserves_repeat_log(self):
        calls=[]
        def install(command,log,**kw):
            calls.append(command)
            if command[0]=='sh':self.program(self.bin/'codex','echo codex 9.0')
            elif command[1:]==['install','latest']:self.program(self.bin/'claude','echo claude 9.0')
            return 0
        with patch.object(worker,'IMAGE',self.image),patch.object(worker,'run',side_effect=install):
            worker.bootstrap(self.home);before=(self.state/'install.log').read_bytes();worker.bootstrap(self.home)
        self.assertEqual(len(calls),3);self.assertEqual((self.state/'install.log').read_bytes(),before)
        self.assertFalse(any('update' in c for c in calls))
    def test_lock_contention_never_waits_or_installs(self):
        with (self.state/'install.lock').open('w') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            with patch.object(worker,'run',side_effect=AssertionError('no installer')):worker.bootstrap(self.home)
        self.assertFalse((self.state/'install.log').exists())
    def test_denied_download_and_existing_home_not_reinstalled(self):
        self.program(self.bin/'claude','echo native')
        with patch.object(worker,'run',return_value=22) as run:worker.bootstrap(self.home)
        self.assertEqual(run.call_count,1);self.assertEqual(run.call_args.args[0][0],'curl')
        self.assertIn('image fallback',(self.state/'install.log').read_text())
    def test_timeout_and_bounded_output(self):
        with tempfile.TemporaryFile() as log:
            result=worker.run(['sh','-c','sleep 10'],log,timeout=.05)
            self.assertEqual(result,124)
        with tempfile.TemporaryFile() as log,patch.object(worker,'LOG_LIMIT',32):
            self.assertEqual(worker.run(['sh','-c','printf "%0100d" 1'],log),0)
            self.assertEqual(log.tell(),32)
    def test_bootstrap_log_symlink_is_not_followed(self):
        target=self.root/'sentinel';target.write_text('leave alone');(self.state/'install.log').symlink_to(target)
        with self.assertRaises(OSError):worker.bootstrap(self.home)
        self.assertEqual(target.read_text(),'leave alone')
    def test_report_does_not_install_and_shows_home_or_image(self):
        self.program(self.bin/'claude','echo "2.1.999 (Claude Code)"')
        with patch.object(worker,'IMAGE',self.image),patch.object(worker,'bootstrap',side_effect=AssertionError('read only')):
            result=worker.report(self.home)
        self.assertEqual([x['source'] for x in result],['home','image']);self.assertEqual(result[0]['version'],'2.1.999 (Claude Code)')
        self.assertFalse((self.state/'install.log').exists())
    def test_layout_and_both_build_paths(self):
        layout=json.loads((ROOT/'host/home-layout.json').read_text())
        paths={e['path']:e for e in layout['entries']}
        for path in ('.local/bin','.local/share/claude/versions','.local/state/fenced/agent-clis','.codex/packages/standalone/releases'):
            self.assertEqual(paths[path]['owner'],'session')
        dockerfile=(ROOT/'Dockerfile').read_text()
        self.assertIn('npm ci --prefix /opt/fenced-tools',dockerfile)
        self.assertIn('npm install -g --allow-scripts=',dockerfile)
        self.assertLess(dockerfile.index('npm install -g'),dockerfile.index('COPY scripts/agent-cli-launcher.sh'))
        self.assertIn('RUN python3 /tmp/fenced-install-agent-cli-launchers.py',dockerfile)
        pins=json.loads((ROOT/'host/images/package.json').read_text())['dependencies']
        for tool,key in [('CLAUDE','@anthropic-ai/claude-code'),('CODEX','@openai/codex')]:self.assertIn('ARG '+tool+'_VERSION='+pins[key],dockerfile)


class IntegrationTests(unittest.TestCase):
    setUp=fixtures.EnvironmentTests.setUp
    instance=fixtures.EnvironmentTests.instance
    execute=fixtures.EnvironmentTests.execute
    def test_session_runs_worker_in_background_without_waiting(self):
        self.execute('create');session=self.execute('session',command='printf done')
        create=next(c for c in self.docker.calls if c[:2]==('container','create') and session['name'] in c)
        script=create[-1]
        self.assertIn('bootstrap </dev/null >/dev/null 2>&1 & fi;',script)
        self.assertTrue(script.endswith('printf done'))
        self.assertNotIn('claude update',script);self.assertNotIn('curl',script)
    def test_report_home_readonly_network_none_cleanup(self):
        self.execute('create');env=self.instance()
        with env.locked(),patch.object(env,'ephemeral',return_value=json.dumps([
                {'tool':t,'source':'image','path':'/usr/local/bin/'+t,'version':'1.0'} for t in worker.TOOLS])) as probe:
            result=host.report(env)
        self.assertEqual(result['version'],1)
        self.assertEqual(probe.call_args.kwargs,dict(volumes=True,readonly_volumes=True,network='none'))
        self.assertIn(' report',probe.call_args.args[0]);self.assertIn('[image]',host.human(result))
