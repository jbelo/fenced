#!/usr/bin/env python3
"""First-install only, inside an unprivileged session; never invokes updates."""
import fcntl
import json
import os
from pathlib import Path
import selectors
import signal
import stat
import subprocess
import sys
import tempfile
import time

IMAGE = Path('/opt/fenced-tools/image-bin')
TOOLS = ('claude', 'codex')
TIMEOUT = 180
LOG_LIMIT = 1024 * 1024


def home_cli(home, tool):
    return home / '.local/bin' / tool


def image_cli(tool):
    path = IMAGE / tool
    return path if path.exists() else Path('/usr/local/bin') / tool


def secure_file(path):
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1:
        os.close(fd)
        raise OSError('unsafe bootstrap lock/log file')
    return fd


def run(command, log, timeout=TIMEOUT, environment=None):
    """Drain bounded output, terminate the entire installer group at deadline."""
    process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, start_new_session=True, env=environment)
    deadline = time.monotonic() + timeout
    selector = selectors.DefaultSelector()
    selector.register(process.stdout, selectors.EVENT_READ)
    timed_out = False
    try:
        while selector.get_map():
            left = deadline - time.monotonic()
            if left <= 0:
                timed_out = True
                break
            for key, _ in selector.select(min(left, 0.25)):
                data = os.read(key.fileobj.fileno(), 8192)
                if not data:
                    selector.unregister(key.fileobj)
                elif log.tell() < LOG_LIMIT:
                    log.write(data[:LOG_LIMIT-log.tell()]); log.flush()
        if timed_out:
            try: os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError: pass
            process.wait()
            return 124
        # A child may close output before exiting; the same deadline still applies.
        try: return process.wait(timeout=max(0.01, deadline-time.monotonic()))
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL); process.wait(); return 124
    finally:
        selector.close(); process.stdout.close()
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGKILL); process.wait()


def bootstrap(home):
    # Fixed parents are created only by Fenced's declared home layout.
    directory = home / '.local/state/fenced/agent-clis'
    with os.fdopen(secure_file(directory/'install.lock'), 'r+b') as lock:
        try: fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError: return
        missing = [tool for tool in TOOLS if not os.path.lexists(home_cli(home, tool))]
        if not missing: return  # Do not even truncate the log on repeat sessions.
        with os.fdopen(secure_file(directory/'install.log'), 'w+b') as log:
            log.truncate(0)
            for tool in missing:
                if os.path.lexists(home_cli(home, tool)): continue
                log.write((tool+': first install\n').encode()); log.flush()
                if tool == 'claude':
                    code = run([str(image_cli(tool)), 'install', 'latest'], log)
                else:
                    with tempfile.TemporaryDirectory(prefix='fenced-codex-install-') as tmp:
                        installer = Path(tmp)/'install.sh'
                        code = run(['curl','-q','--proto','=https','--proto-redir','=https',
                                    '-fsSL','--connect-timeout','5','--max-time','30',
                                    'https://chatgpt.com/codex/install.sh','-o',str(installer)], log, timeout=35)
                        if code == 0:
                            env = dict(os.environ, CODEX_NON_INTERACTIVE='1', CODEX_RELEASE='latest')
                            code = run(['sh',str(installer)], log, environment=env, timeout=145)
                log.write((f'\n{tool}: installer exit {code}; '+
                           ('home entry present' if os.path.lexists(home_cli(home,tool)) else 'using image fallback')+'\n').encode())
                log.flush()


def report(home):
    result = []
    for tool in TOOLS:
        candidate = home_cli(home, tool)
        source = 'home' if os.access(candidate, os.X_OK) else 'image'
        path = candidate if source == 'home' else image_cli(tool)
        version = None
        try:
            value = subprocess.run([str(path), '--version'], stdin=subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                   text=True, timeout=5, check=True).stdout.strip()
            # Versions only, bounded and single-line; never emit arbitrary diagnostics.
            if value and len(value) <= 256 and '\n' not in value and not any(ord(c)<32 for c in value): version=value
        except (OSError, subprocess.SubprocessError, UnicodeError): pass
        result.append(dict(tool=tool, path=str(path), source=source, version=version))
    return result


if __name__ == '__main__':
    home = Path(os.environ['HOME'])
    if sys.argv[1:] == ['report']: print(json.dumps(report(home)))
    elif sys.argv[1:] == ['bootstrap']:
        try: bootstrap(home)
        except OSError: pass  # Home/setup failures never affect a session's startup.
    else: raise SystemExit('usage: agent-cli-home.py bootstrap|report')
