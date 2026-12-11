"""Load the shipped configuration in disposable real tmux servers/PTY clients."""
import os
from pathlib import Path
import pty
import shutil
import subprocess
import tempfile
import time
import unittest

CONFIG = Path(__file__).resolve().parents[2] / 'config/tmux.conf'


@unittest.skipUnless(shutil.which('tmux'), 'tmux is required for config/client checks')
class TmuxConfigTests(unittest.TestCase):
    def test_direct_and_nested_terminal_features(self):
        for terminal in ('xterm-256color', 'tmux-256color'):
            with self.subTest(terminal=terminal), tempfile.TemporaryDirectory(prefix='smoketest-tmux-') as tmp:
                socket = str(Path(tmp) / 'server')
                env = {**os.environ, 'TERM': terminal}; env.pop('TMUX', None)
                base = ['tmux', '-S', socket]
                master = slave = None; client = None
                try:
                    subprocess.run(base + ['-f', str(CONFIG), 'new-session', '-d', '-s', 'smoketest', 'sleep 30'],
                                   env=env, check=True, capture_output=True)
                    def query(*args):
                        return subprocess.check_output(base + list(args), env=env, text=True).strip()
                    self.assertEqual(query('show-options', '-sv', 'extended-keys'), 'on')
                    self.assertEqual(query('show-options', '-sv', 'extended-keys-format'), 'csi-u')
                    master, slave = pty.openpty()
                    client = subprocess.Popen(base + ['attach-session', '-t', 'smoketest'], stdin=slave,
                                              stdout=slave, stderr=slave, env=env)
                    os.set_blocking(master, False)
                    deadline = time.monotonic() + 5; features = ''
                    while time.monotonic() < deadline:
                        try: os.read(master, 65536)
                        except BlockingIOError: pass
                        features = query('list-clients', '-F', '#{client_termfeatures}')
                        if 'extkeys' in features.split(','): break
                        time.sleep(.05)
                    self.assertIn('extkeys', features.split(','))
                finally:
                    subprocess.run(base + ['kill-server'], env=env, capture_output=True)
                    if client:
                        try: client.wait(timeout=3)
                        except subprocess.TimeoutExpired: client.kill(); client.wait()
                    for fd in (master, slave):
                        if fd is not None: os.close(fd)
