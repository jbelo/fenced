"""Bounded attached-start under the lifecycle lock; interaction outside it."""
import json
import subprocess
import sys
import termios
import time

from fenced_environment import Conflict
import fenced_state as state


class Attachment:
    def __init__(self, instance, cid):
        self.instance, self.cid = instance, cid
        self.command = ['docker', '--context', instance.docker.context]
        self.child = None
        self.terminal = None

    def restore_terminal(self):
        if self.terminal is not None:
            fd, settings = self.terminal
            try: termios.tcsetattr(fd, termios.TCSADRAIN, settings)
            except (OSError, termios.error): pass
            self.terminal = None

    def reap(self):
        if self.child is None: return
        if self.child.poll() is None:
            self.child.terminate()
            try: self.child.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.child.kill()
                self.child.wait(timeout=2)
        else:
            self.child.wait()

    def abort(self):
        # Reap the only process that can issue Start before removing the exact ID.
        try:
            self.reap()
            result = subprocess.run(self.command + ['container', 'rm', '--force', self.cid],
                                    capture_output=True, timeout=10, check=False)
            if result.returncode:
                # Do not mistake a failed inspect/daemon connection for absence.
                raise Conflict('Attached startup cleanup failed; inspect session ' + self.cid)
        finally:
            self.restore_terminal()

    def start(self, timeout=30):
        """Caller holds the operation lock. Never waits for user input."""
        try:
            try:
                fd = sys.stdin.fileno()
                self.terminal = (fd, termios.tcgetattr(fd)) if sys.stdin.isatty() else None
            except (AttributeError, OSError, ValueError, termios.error): pass
            deadline = time.monotonic() + timeout
            self.child = subprocess.Popen(self.command + ['start', '--attach', '--interactive', self.cid])
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise Conflict('Attached session startup timed out')
                result = subprocess.run(self.command + ['container', 'inspect', '--format', '{{json .State}}', self.cid],
                                        capture_output=True, text=True, timeout=min(5, remaining), check=False)
                if result.returncode:
                    raise Conflict('Cannot inspect attached session startup')
                state = json.loads(result.stdout)
                if state.get('Running') is True or state.get('Status') in ('exited', 'dead'):
                    return self
                if self.child.poll() is not None:
                    raise Conflict('Docker attachment exited before the session started')
                # Poll pacing only: elapsed time is never evidence of startup.
                time.sleep(min(.05, max(0, deadline - time.monotonic())))
        except BaseException:
            self.abort()
            raise

    def wait(self):
        """Caller has released the lock. Preserve Docker detach and exit semantics."""
        try:
            code = self.child.wait()
            deadline = time.monotonic() + 30
            while True:
                raw = self.instance.session_raw(self.cid)
                if raw is None: return 0
                if raw['State']['Running']: return code
                try:
                    # Stop owns this same lock. Never race its container removal.
                    with state.environment_lock(self.instance.directory, self.instance.roots):
                        raw = self.instance.session_raw(self.cid)
                        if raw is None: return 0
                        if raw['State']['Running']: return code
                        self.instance.remove_session(self.cid)
                        return raw['State']['ExitCode']
                except state.Busy:
                    if time.monotonic() >= deadline:
                        raise Conflict('Session exited; cleanup is busy for ' + self.cid)
                    time.sleep(.05)  # Wait outside the lock; stop may prove absence.

        finally:
            try: self.reap()
            finally: self.restore_terminal()
