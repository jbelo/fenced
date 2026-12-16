"""Attached-start ordering and failure paths without Docker or real user state."""
import contextlib
import importlib.machinery
import io
import json
from pathlib import Path
from types import SimpleNamespace
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

import test_environment as base
import fenced_attach as a

CLI = importlib.machinery.SourceFileLoader('attached_cli', str(Path(__file__).resolve().parents[1]/'bin/fenced-environment')).load_module()


class AttachTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(); self.addCleanup(temporary.cleanup)
        self.instance = Mock(docker=SimpleNamespace(context='scratch'), directory=Path(temporary.name).resolve(), roots=[])
        self.child = Mock()
        self.child.poll.return_value = None
        self.child.wait.return_value = 0
        self.instance.session_raw.return_value = {'State': {'Running': True}}
        self.attach = a.Attachment(self.instance, 'exact-id')
        self.popen = patch.object(a.subprocess, 'Popen', return_value=self.child).start()
        self.run = patch.object(a.subprocess, 'run').start()
        self.addCleanup(patch.stopall)

    def reply(self, status):
        return SimpleNamespace(returncode=0, stdout=json.dumps({'Running':status=='running','Status':status}))

    def test_running_then_wait_outside_start(self):
        self.run.side_effect = [self.reply('created'), self.reply('running')]
        self.attach.start()
        self.child.wait.assert_not_called()
        self.popen.assert_called_once_with(['docker','--context','scratch','start','--attach','--interactive','exact-id'])
        self.assertEqual(self.attach.wait(),0)
        self.instance.remove_session.assert_not_called()

    def test_fast_exit(self):
        self.run.return_value=self.reply('exited')
        self.instance.session_raw.return_value={'State':{'Running':False,'ExitCode':17}}
        self.attach.start()
        self.assertEqual(self.attach.wait(),17)
        self.instance.remove_session.assert_called_once_with('exact-id')

    def test_child_failed_before_start_reaped_and_removed(self):
        self.child.poll.return_value=125
        self.run.side_effect=[self.reply('created'),SimpleNamespace(returncode=0)]
        with self.assertRaisesRegex(a.Conflict,'exited before'):self.attach.start()
        self.child.wait.assert_called()
        self.assertEqual(self.run.call_args.args[0][-4:],['container','rm','--force','exact-id'])

    def test_timeout_terminates_kills_reaps_before_cleanup(self):
        self.child.wait.side_effect=[subprocess.TimeoutExpired('docker',2),0]
        self.run.return_value=SimpleNamespace(returncode=0)
        events=[]
        self.child.kill.side_effect=lambda:events.append('kill')
        self.run.side_effect=lambda *args,**kw:events.append('remove') or SimpleNamespace(returncode=0)
        with self.assertRaisesRegex(a.Conflict,'timed out'):self.attach.start(timeout=0)
        self.child.terminate.assert_called_once(); self.child.kill.assert_called_once()
        self.assertEqual(events,['kill','remove'])

    def test_inspection_failure_and_cleanup_failure(self):
        self.run.side_effect=[SimpleNamespace(returncode=1),SimpleNamespace(returncode=1)]
        with self.assertRaisesRegex(a.Conflict,'cleanup failed.*exact-id'):self.attach.start()
        self.child.terminate.assert_called_once(); self.child.wait.assert_called_once()

    def test_spawn_failure_still_settles_created_id(self):
        self.popen.side_effect=OSError('no executable')
        self.run.return_value=SimpleNamespace(returncode=0)
        with self.assertRaises(OSError):self.attach.start()
        self.assertEqual(self.run.call_args.args[0][-1],'exact-id')

    def test_stop_after_start_confirmed_absence(self):
        self.run.return_value=self.reply('running')
        self.attach.start()
        self.instance.session_raw.return_value=None
        self.assertEqual(self.attach.wait(),0)
        self.instance.remove_session.assert_not_called()

    def test_wait_interruption_reaps_without_killing_session(self):
        self.run.return_value=self.reply('running');self.attach.start()
        self.child.wait.side_effect=[KeyboardInterrupt(),0]
        with self.assertRaises(KeyboardInterrupt):self.attach.wait()
        self.child.terminate.assert_called_once()
        self.instance.remove_session.assert_not_called()
        self.assertEqual(self.run.call_count,1)

    def test_stop_holds_cleanup_lock_then_removes_exact_session(self):
        self.run.return_value=self.reply('running');self.attach.start()
        self.instance.session_raw.side_effect=[{'State':{'Running':False,'ExitCode':137}}, None]
        with patch.object(a.state,'environment_lock',side_effect=a.state.Busy()),patch.object(a.time,'sleep'):
            self.assertEqual(self.attach.wait(),0)
        self.instance.remove_session.assert_not_called()

    def test_normal_exit_removal_is_serialized(self):
        self.run.return_value=self.reply('exited');self.attach.start()
        self.instance.session_raw.return_value={'State':{'Running':False,'ExitCode':7}}
        def remove(cid):
            with self.assertRaises(a.state.Busy):
                with a.state.environment_lock(self.instance.directory,[]):pass
        self.instance.remove_session.side_effect=remove
        self.assertEqual(self.attach.wait(),7)



class DispatchTests(unittest.TestCase):
    def test_modes_and_operation_lock(self):
        for flags,command_mode in (([],False),(['--no-tmux'],False),(['--','bash','-c','exit 7'],True)):
            with self.subTest(flags=flags):
                locked=False; timeline=[]
                @contextlib.contextmanager
                def lock(**kw):
                    nonlocal locked
                    locked=True;timeline.append('locked')
                    try:yield
                    finally:locked=False;timeline.append('unlocked')
                instance=Mock(docker=SimpleNamespace(context='scratch'))
                instance.locked.side_effect=lock
                def session(*args,**kwargs):
                    self.assertTrue(locked)
                    self.assertEqual(kwargs['defer_start'],not command_mode)
                    timeline.append('created');return {'id':'exact-id'}
                instance.session.side_effect=session
                attachment=Mock()
                def start():
                    self.assertTrue(locked);timeline.append('startup');return attachment
                def wait():
                    self.assertFalse(locked);timeline.append('interaction');return 0
                attachment.start.side_effect=start;attachment.wait.side_effect=wait
                def call(*args):
                    self.assertFalse(locked);return '7'
                instance.docker=Mock(context='scratch');instance.docker.call.side_effect=call
                with patch.object(CLI.model,'select',return_value=Path('/scratch/manifest')),patch.object(CLI.env,'Environment',return_value=instance),patch.object(CLI,'Attachment',return_value=attachment) as factory,patch.object(CLI.subprocess,'run') as run,contextlib.redirect_stdout(io.StringIO()) as out,contextlib.redirect_stderr(io.StringIO()) as err:
                    code=CLI.main(['shell','--env','smoketest',*flags])
                self.assertEqual(out.getvalue()+err.getvalue(),'')
                self.assertEqual(code,7 if command_mode else 0)
                if command_mode:
                    factory.assert_not_called();self.assertIn('logs',run.call_args.args[0])
                    instance.remove_session.assert_called_once_with('exact-id')
                else:
                    self.assertEqual(timeline,['locked','created','startup','unlocked','interaction'])
                    run.assert_not_called()


class SessionPreparationTests(unittest.TestCase):
    setUp=base.EnvironmentTests.setUp
    instance=base.EnvironmentTests.instance
    execute=base.EnvironmentTests.execute

    def test_interactive_preparation_does_not_detached_start(self):
        self.execute('create');self.execute('start')
        instance=self.instance()
        with instance.locked():result=instance.session(defer_start=True)
        self.assertNotIn(('container','start',result['id']),self.docker.calls)
        self.assertEqual(instance.session_raw(result['id'])['State']['Status'],'created')

    def test_optional_notice_precedes_attached_start_in_both_interactive_modes(self):
        from test_managed_services import ServiceDocker
        self.docker = ServiceDocker()
        self.manifest['capabilities'] = {'openbao': {'mode': 'managed', 'start': 'on-demand'}}
        self.path.write_text(json.dumps(self.manifest))
        self.execute('create'); self.execute('start')
        for flags in ([], ['--no-tmux']):
            with self.subTest(flags=flags):
                instance = self.instance()
                attachment = Mock()
                attachment.wait.return_value = 0
                output, error = io.StringIO(), io.StringIO()
                before_start = []
                def start():
                    notice = error.getvalue()
                    self.assertIn('Optional services: openbao: stopped/unhealthy.', notice)
                    self.assertIn('fenced service', notice)
                    before_start.append(notice)
                    return attachment
                attachment.start.side_effect = start
                with patch.object(CLI.model, 'select', return_value=self.path), patch.object(CLI.env, 'Environment', return_value=instance), patch.object(CLI, 'Attachment', return_value=attachment), contextlib.redirect_stdout(output), contextlib.redirect_stderr(error):
                    self.assertEqual(CLI.main(['shell', '--env', 'dev', *flags]), 0)
                self.assertEqual(output.getvalue(), '')
                self.assertEqual(error.getvalue(), before_start[0])
                self.assertEqual(error.getvalue().count('Optional services:'), 1)
