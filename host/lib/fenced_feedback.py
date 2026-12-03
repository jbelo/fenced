"""Host-owned feedback snapshots, durable inbox delivery and read-only status.

Agent files are untrusted. No shell, Docker or recursive traversal during collection.
"""
from contextlib import contextmanager
from datetime import datetime, timezone
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
import uuid

import yaml
import fenced_model as m
import fenced_state as state
import fenced_observe as observer

MAX_DRAFT = 256 * 1024
MAX_BATCH = 16 * 1024 * 1024
MAX_FILES = 256
READY = re.compile(r'[a-z0-9][a-z0-9-]{0,79}\.md\Z')
ID = re.compile(r'fb1-[0-9a-f]{64}\Z')


from fenced_environment import Conflict
class Invalid(Exception): pass


class DiagnosticConflict(Conflict):
    """A collector-owned explanation, never formatted with input values."""


def diagnostic(exc):
    """Expose known validation reasons, not parser text, paths or remote payloads."""
    if isinstance(exc, DiagnosticConflict): return str(exc)
    message = str(exc)
    safe = {
        'expected nonempty text', 'expected canonical UUID', 'expected list', 'duplicate list entry',
        'names must use 1–48 lowercase letters, digits or hyphens',
        'invalid YAML; use plain mappings, lists and scalars', 'YAML aliases are unsupported',
        'duplicate or non-string YAML key', 'input exceeds 1 MiB', 'invalid executor JSON',
        'host inputs must not use symlink components', 'host input must be a regular file with one link',
        'host input must be operator-owned and not group/world writable',
        'host input has an untrusted writable ancestor',
        'host input is inside an agent-writable mount; move it to protected host storage',
        'state is inside an agent-writable mount', 'state paths must not use symlinks',
        'untrusted state ancestor', 'state must be operator-owned',
        'environment state directory must have mode 0700', 'state file must have mode 0600 and one link',
        'state file changed while opening', 'state file changed while reading',
        'environment state appeared during observation; retry',
        'environment directory changed during lock acquisition', 'environment directory changed during observation',
    }
    if isinstance(exc, (m.Error, state.Changed)):
        if message in safe: return message
        # fields() lists trusted expected keys, never the received values/keys.
        if re.fullmatch(r'missing or unknown fields \(expected: [a-z0-9_, ]+\)', message): return message
        if message.startswith('manifest '):
            for reason in sorted(safe):
                if message.endswith(': '+reason): return 'configured manifest: '+reason
            return 'invalid configured manifest; check its schema and protected path'
    if isinstance(exc, OSError): return 'protected feedback input/state is inaccessible; check existence and permissions'
    return 'invalid feedback configuration or protected state; inspect for recovery'



def require(ok, message):
    if not ok: raise DiagnosticConflict(message)


def now(): return datetime.now(timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')
def root(): return Path.home() / '.local/state/fenced'
def digest(data): return hashlib.sha256(data).hexdigest()


def sync(directory):
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try: os.fsync(fd)
    finally: os.close(fd)


def private(path):
    state.check_path(path, m.workspace_boundaries(), directory=True)
    missing = []
    cursor = path
    while not cursor.exists():
        missing.append(cursor); cursor = cursor.parent
    for directory in reversed(missing):
        try: directory.mkdir(mode=0o700)
        except FileExistsError: pass
    state.check_path(path, directory=True)
    return path


def atomic(path, value):
    from fenced_environment import atomic as write
    write(path, value)


def read(path): return state.read_json(path, m.workspace_boundaries())


def exclusive(path, value):
    """Publish complete private data without replacing an existing identity."""
    temporary = path.with_name('.new-' + str(uuid.uuid4()))
    atomic(temporary, value)
    try:
        try: os.link(temporary, path)
        except FileExistsError: pass
    finally: temporary.unlink()
    sync(path.parent)
    return read(path)


def host_id():
    directory = private(root() / 'feedback')
    value = exclusive(directory / 'identity.json', {'version': 1, 'source_host_id': str(uuid.uuid4())})
    m.identifier(value['source_host_id'])
    return value['source_host_id']


@contextmanager
def lock(name):
    directory = private(root() / 'feedback' / name)
    with state.environment_lock(directory): yield directory


def session_outbox(env, session_id, story):
    """Caller holds the environment lock; no additional global lock needed."""
    m.identifier(session_id)
    directory = private(env.directory / 'feedback' / 'sessions')
    value = {'version': 1, 'source_host_id': host_id(), 'environment_id': env.record['environment_id'],
             'environment': env.name, 'session_id': session_id,
             'workspace': env.manifest['workspace']['root'], 'story_path': story,
             'session_created_at': now()}
    target = directory / (session_id + '.json')
    require(not target.exists(), 'feedback session identity already exists')
    atomic(target, value)
    path = private(env.directory / 'outbox' / session_id)
    require(',' not in str(path), 'outbox path cannot contain Docker mount separators')
    return path


def collectable(name):
    """Only staging entries are intentionally ignored; invalid ready entries reject."""
    return not name.endswith('.tmp')


def purge_check(directory):
    """Under environment lock, fail before destroying resources or feedback."""
    for subdir in ('outbox', 'feedback/pending', 'feedback/capture'):
        path = directory / subdir
        state.check_path(path, directory=True)
        if not path.exists(): continue
        for item in path.iterdir():
            if subdir == 'outbox':
                state.check_path(item, directory=True)
                require(not any(collectable(entry.name) for entry in item.iterdir()), 'uncollected feedback in outbox; collect before purge')
            else: raise DiagnosticConflict('uncollected feedback pending; collect before purge')


def purge(directory):
    purge_check(directory)
    for name in ('feedback', 'outbox'):
        path = directory / name
        state.check_path(path, directory=True)
        if path.exists(): shutil.rmtree(path)  # Only after sessions stopped; never follows symlinks.
    sync(directory)


def document(data):
    if len(data) > MAX_DRAFT: raise Invalid('size')
    try: text = data.decode('utf-8')
    except UnicodeError: raise Invalid('invalid-content')
    if '\0' in text or not text.startswith('---\n'): raise Invalid('format')
    end = text.find('\n---\n', 4)
    if end < 0 or end > 16384: raise Invalid('format')
    header, body = text[4:end], text[end+5:]
    if len(header.encode('utf-8')) > 16384: raise Invalid('format')
    try:
        # Reject aliases and explicit tags before construction (including YAML bombs).
        for token in yaml.scan(header):
            if isinstance(token, (yaml.tokens.AliasToken, yaml.tokens.AnchorToken, yaml.tokens.TagToken)):
                raise Invalid('format')
        node = yaml.compose(header, Loader=yaml.BaseLoader)
        if not isinstance(node, yaml.MappingNode): raise Invalid('format')
        fields = {}
        for key, value in node.value:
            if not isinstance(key, yaml.ScalarNode) or not isinstance(value, yaml.ScalarNode): raise Invalid('format')
            if key.value in fields: raise Invalid('format')
            fields[key.value] = value.value
        if set(fields) - {'story', 'priority', 'project'} or 'story' not in fields: raise Invalid('format')
        # SafeLoader enforces scalar types, e.g. numeric story is not a string.
        typed = yaml.safe_load(header)
        if any(type(v) is not str for v in typed.values()): raise Invalid('format')
    except (yaml.YAMLError, RecursionError, ValueError): raise Invalid('format')
    if not fields['story'].strip() or len(fields['story']) > 200 or '\n' in fields['story']: raise Invalid('format')
    if fields.get('priority', 'medium') not in ('low', 'medium', 'high', 'critical'): raise Invalid('format')
    if 'project' in fields and not re.fullmatch('[a-z0-9][a-z0-9-]{0,63}', fields['project']): raise Invalid('format')
    if not body.strip(): raise Invalid('format')
    return fields, body


def draft_id(provenance):
    p = provenance
    data = [1, p['source_host_id'], p['environment_id'], p['session_id'], p['source_filename'], p['content_sha256']]
    return 'fb1-' + digest(json.dumps(data, ensure_ascii=False, separators=(',', ':')).encode())


def validate_snapshot(item):
    require(type(item) is dict and set(item) == {'id', 'provenance', 'content_base64'}, 'invalid snapshot fields')
    p = item['provenance']
    required = {'version', 'source_host_id', 'environment_id', 'environment', 'session_id', 'workspace',
                'story_path', 'session_created_at', 'captured_at', 'source_filename', 'content_sha256'}
    require(type(p) is dict and set(p) == required and type(p['version']) is int and p['version'] == 1, 'invalid provenance fields')
    for key in ('source_host_id', 'environment_id', 'session_id'): m.identifier(p[key])
    m.name(p['environment'])
    require(type(p['workspace']) is str and Path(p['workspace']).is_absolute() and len(p['workspace']) <= 4096, 'invalid workspace')
    story = p['story_path']
    require(story is None or (type(story) is str and len(story) <= 4096 and not Path(story).is_absolute()
                            and '..' not in Path(story).parts), 'invalid story path')
    for key in ('session_created_at', 'captured_at'):
        require(type(p[key]) is str and re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ', p[key]), 'invalid timestamp')
        datetime.fromisoformat(p[key].replace('Z', '+00:00'))
    require(type(p['source_filename']) is str and READY.fullmatch(p['source_filename']), 'invalid source filename')
    require(type(p['content_sha256']) is str and re.fullmatch('[0-9a-f]{64}', p['content_sha256']), 'invalid digest')
    encoded = item['content_base64']
    require(type(encoded) is str and len(encoded) <= (MAX_DRAFT + 2)//3*4, 'oversized payload')
    try: data = base64.b64decode(encoded, validate=True)
    except ValueError: raise Conflict('invalid payload encoding')
    require(base64.b64encode(data).decode() == encoded and len(data) <= MAX_DRAFT, 'invalid payload encoding/size')
    require(digest(data) == p['content_sha256'] and item['id'] == draft_id(p), 'snapshot ID/hash mismatch')
    return data


class Source:
    def __init__(self):
        self.directory = root() / 'environments'
        self.errors = []; self.diagnostics = []
        self.rejected = 0

    def environments(self):
        state.check_path(self.directory / '.feedback-path-check')
        if not self.directory.exists(): return []
        result = []
        for path in sorted(self.directory.iterdir()):
            m.name(path.name); state.check_path(path, directory=True)
            if (path / 'feedback').exists(): result.append(path)
        return result

    def capture(self):
        """Caller owns source lock. Rotate environment/session cursor across batches."""
        candidates = []
        for env in self.environments():
            sessions = env / 'feedback/sessions'
            state.check_path(sessions, directory=True)
            if sessions.exists(): candidates.extend((env, p) for p in sorted(sessions.glob('*.json')))
        cursor_path = root() / 'feedback/source/cursor.json'
        cursor = read(cursor_path) or {'last': ''}
        candidates.sort(key=lambda pair: str(pair[1]))
        candidates = [p for p in candidates if str(p[1]) > cursor['last']] + [p for p in candidates if str(p[1]) <= cursor['last']]
        total = count = 0
        for env, path in candidates:
            if count >= MAX_FILES or total >= MAX_BATCH: break
            try:
                with state.environment_lock(env):
                    policy = Path.home() / '.config/fenced/environments' / (env.name + '.yaml')
                    m.load_manifest(policy)  # Missing/unsafe registration is never silently adopted.
                    record = read(env / 'record.json')
                    p = read(path)
                    identity = read(root() / 'feedback/identity.json')
                    require(identity and p and identity['source_host_id'] == p['source_host_id'], 'source identity missing or changed')
                    require(record and p and p['environment_id'] == record['environment_id'], 'missing feedback identity record')
                    require(p['session_id'] == path.stem and p['environment'] == env.name, 'feedback provenance mismatch')
                    for key in ('session_id', 'environment_id', 'source_host_id'): m.identifier(p[key])
                    outbox = env / 'outbox' / path.stem
                    state.check_path(outbox, directory=True)
                    capture = private(env / 'feedback/capture')
                    # Resume intents before capturing more entries.
                    jobs = sorted(capture.iterdir())
                    used = number = 0
                    for job in jobs:
                        if number >= 16 or used >= 4*1024*1024 or count >= MAX_FILES or total >= MAX_BATCH: break
                        intent = read(job / 'intent.json')
                        if intent and intent['provenance']['session_id'] == path.stem:
                            size = self.finish_capture(env, job, outbox)
                            number += 1; count += 1; used += size; total += size
                    # Bounded processing; names sorted only for deterministic tests.
                    if outbox.exists():
                        for entry in outbox.iterdir():
                            if number >= 16 or used >= 4*1024*1024 or count >= MAX_FILES or total >= MAX_BATCH: break
                            if not collectable(entry.name): continue
                            job = private(capture / str(uuid.uuid4()))
                            atomic(job / 'intent.json', {'filename': entry.name, 'provenance': p, 'captured_at': now()})
                            os.rename(entry, job / 'input'); sync(outbox); sync(job)
                            size = self.finish_capture(env, job, outbox)
                            number += 1; count += 1; used += size; total += size
                    self.close_empty_session(env, path, p, record, outbox)
                    atomic(cursor_path, {'last': str(path)})
            except (Conflict, m.Error, OSError, state.Changed, state.Busy) as exc:
                self.errors.append({'environment': env.name, 'code': 'busy' if isinstance(exc, state.Busy) else 'recovery-required'})
                self.diagnostics.append({'environment': env.name, 'reason': 'collector busy; retry later' if isinstance(exc, state.Busy) else diagnostic(exc)})
        return count

    def close_empty_session(self, env, path, provenance, record, outbox):
        """Caller holds source + environment locks. Absence must be observed, not guessed.

        Pending snapshots and rejection intents already embed their own provenance.
        An unfinished capture still needs its session record to resume, so retain it.
        """
        state.check_path(outbox, directory=True)
        if outbox.exists() and any(outbox.iterdir()): return
        capture = env / 'feedback/capture'
        state.check_path(capture, directory=True)
        if capture.exists():
            for job in capture.iterdir():
                intent = read(job / 'intent.json')
                if not intent or intent['provenance']['session_id'] == provenance['session_id']: return
        try:
            # Use applied context, never a newly edited manifest or ambient default.
            docker = observer.Docker(record['manifest']['runtime']['context'])
            docker.runtime()  # Validates overrides, local socket and reachable daemon.
            names = docker.run('container', 'ls', '--all', '--no-trunc', '--format', '{{.Names}}', json_output=False)
            expected = m.resource_name(provenance['environment'], 'session', provenance['session_id'])
            if expected in names: return  # Includes exited containers and foreign name occupants.
            ids = docker.run('container', 'ls', '--all', '--quiet', '--no-trunc', '--filter',
                             observer.PREFIX + 'session-id=' + provenance['session_id'], json_output=False)
            if ids: return  # Also keep renamed containers bearing the session identity.
        except (observer.InspectionError, m.Error, OSError, KeyError, TypeError, ValueError):
            return  # Optional housekeeping must not turn unavailable Docker into absence.
        if outbox.exists():
            try: outbox.rmdir()  # Never recursively remove a nonempty directory here.
            except OSError: return  # A concurrent host writer or failed removal keeps provenance.
            sync(outbox.parent)
        state.check_path(path)
        path.unlink(); sync(path.parent)

    def finish_capture(self, env, job, outbox):
        state.check_path(job, directory=True)
        intent = read(job / 'intent.json')
        require(intent is not None, 'incomplete feedback capture intent')
        filename = intent['filename']
        require(type(filename) is str and '/' not in filename and filename not in ('.', '..'), 'invalid capture filename')
        source = job / 'input'
        pending_id = intent.get('pending_id')
        if pending_id:
            require(ID.fullmatch(pending_id), 'invalid captured identity')
            evidence = [env / 'feedback' / kind / (pending_id + '.json') for kind in ('pending', 'collected', 'rejected')]
            require(any(read(path) is not None for path in evidence), 'captured snapshot missing; recovery required')
            # Never re-snapshot an agent inode after an immutable snapshot was committed.
            shutil.rmtree(job); sync(job.parent); return 0
        if not os.path.lexists(source):
            original = outbox / filename
            require(os.path.lexists(original), 'capture interrupted before snapshot; recovery required')
            os.rename(original, source); sync(outbox); sync(job)
        try:
            if not READY.fullmatch(filename): raise Invalid('format')
            before = source.lstat()
            if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1: raise Invalid('unsafe-entry')
            if before.st_size > MAX_DRAFT: raise Invalid('size')
            fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            try:
                opened = os.fstat(fd)
                require(stat.S_ISREG(opened.st_mode) and opened.st_nlink == 1 and state._stamp(before) == state._stamp(opened), 'capture changed while opening')
                data = os.read(fd, MAX_DRAFT + 1)
                require(len(data) == opened.st_size, 'capture incomplete; retry')
                require(state._stamp(opened) == state._stamp(os.fstat(fd)) == state._stamp(source.lstat()), 'capture changed while reading')
            finally: os.close(fd)
            document(data)
        except Invalid as exc:
            atomic(job / 'rejection.json', {'reason_code': str(exc), 'rejected_at': now()})
            rejected = private(env / 'feedback/rejected')
            os.rename(job, rejected / job.name); sync(rejected); sync(job.parent)
            self.rejected += 1
            return 0
        p = {**intent['provenance'], 'source_filename': filename, 'captured_at': intent['captured_at'], 'content_sha256': digest(data)}
        item = {'id': draft_id(p), 'provenance': p, 'content_base64': base64.b64encode(data).decode()}
        validate_snapshot(item)
        pending = private(env / 'feedback/pending') / (item['id'] + '.json')
        prior = read(pending)
        require(prior is None or prior['content_base64'] == item['content_base64'], 'pending ID conflict')
        if prior is None: atomic(pending, item)
        atomic(job / 'intent.json', {**intent, 'pending_id': item['id']})
        source.unlink(); sync(job)
        shutil.rmtree(job); sync(job.parent)
        return len(data)

    def pending(self):
        items = []; size = 0
        cursor_path = root() / 'feedback/source/pending-cursor.json'
        cursor = read(cursor_path) or {'last': ''}
        paths = []
        for env in self.environments():
            directory = env / 'feedback/pending'
            state.check_path(directory, directory=True)
            if directory.exists(): paths.extend((env, p) for p in directory.glob('*.json'))
        paths.sort(key=lambda pair: str(pair[1]))
        paths = [p for p in paths if str(p[1]) > cursor['last']] + [p for p in paths if str(p[1]) <= cursor['last']]
        for env, path in paths:
            with state.environment_lock(env):
                item = read(path); data = validate_snapshot(item)
                require(path.stem == item['id'], 'pending filename mismatch')
                if len(items) >= MAX_FILES or size + len(data) > MAX_BATCH: return items
                items.append(item); size += len(data)
                atomic(cursor_path, {'last': str(path)})
        return items

    def counts(self):
        counts = {'pending': 0, 'rejected': 0, 'collected': 0, 'deferred': 0}
        for env in self.environments():
            with state.environment_lock(env):
                for name in ('pending', 'rejected', 'collected'):
                    directory = env / 'feedback' / name
                    state.check_path(directory, directory=True)
                    if directory.exists() and counts[name] is not None:
                        for _ in directory.iterdir():
                            counts[name] += 1
                            if counts[name] > 10000: counts[name] = None; break
                outbox = env / 'outbox'
                state.check_path(outbox, directory=True)
                if outbox.exists():
                    for directory in outbox.iterdir():
                        state.check_path(directory, directory=True)
                        for _ in directory.iterdir():
                            counts['deferred'] += 1
                            if counts['deferred'] > 10000:
                                counts['deferred'] = None; return counts
        return counts

    def ack(self, decisions, offered):
        require(type(decisions) is list and len(decisions) <= MAX_FILES, 'invalid ack')
        seen = set()
        for d in decisions:
            require(type(d) is dict and set(d) <= {'id', 'outcome', 'reason_code', 'reason'} and {'id', 'outcome'} <= set(d), 'invalid ack decision')
            require(d['id'] in offered and d['id'] not in seen and d['outcome'] in ('filed', 'rejected'), 'invalid ack ID/outcome')
            if d['outcome'] == 'rejected':
                require(d.get('reason_code') in ('format', 'size', 'unsafe-entry', 'invalid-provenance', 'invalid-content'), 'invalid rejection reason')
                require(type(d.get('reason', '')) is str and len(d.get('reason', '')) <= 512, 'invalid rejection detail')
            seen.add(d['id'])
        by_id = {d['id']: d for d in decisions}
        for env in self.environments():
            with state.environment_lock(env):
                for identity, decision in by_id.items():
                    path = env / 'feedback/pending' / (identity + '.json')
                    item = read(path)
                    if item is None: continue
                    dest = private(env / 'feedback' / ('collected' if decision['outcome'] == 'filed' else 'rejected'))
                    receipt = {**decision, 'acknowledged_at': now()}
                    if decision['outcome'] == 'rejected': receipt['draft'] = item
                    # Durable terminal decision first, then unlink pending; repeat is safe.
                    atomic(dest / path.name, receipt)
                    path.unlink(); sync(path.parent)


def config(path=None):
    path = Path(path) if path else Path.home() / '.config/fenced/hub.yaml'
    m.protected(path, m.workspace_boundaries())
    # Strict bounded YAML, same protected scalar reader semantics as model policy.
    value = m.read_data(path)
    m.fields(value, ('version', 'workspace'), ('remotes',))
    require(type(value['version']) is int and value['version'] == 1 and type(value['workspace']) is str, 'invalid hub config')
    workspace = Path(value['workspace'])
    require(workspace.is_absolute() and workspace == workspace.resolve() and workspace.is_dir(), 'hub workspace must be an existing canonical absolute directory')
    state.check_path(workspace / '.feedback-path-check')
    require(workspace.stat().st_uid == os.getuid(), 'hub workspace must be operator owned')
    inbox = workspace / 'inbox'
    state.check_path(inbox / '.feedback-path-check')
    policies = [m.load_manifest(manifest) for manifest in (Path.home() / '.config/fenced/environments').glob('*.yaml')]
    # Applied records may retain mounts of sessions started before a manifest edit.
    for record_path in (root() / 'environments').glob('*/record.json'):
        record = read(record_path)
        require(record and type(record.get('manifest')) is dict, 'invalid registered environment record')
        policies.append(record['manifest'])
    for policy in policies:
        for writable in policy['workspace']['writable']:
            target = Path(policy['workspace']['root']) / writable
            require(not m.within(inbox, target) and not m.within(target, inbox) and
                    not m.within(inbox, target.resolve()) and not m.within(target.resolve(), inbox),
                    'hub inbox overlaps agent writable path')
    remotes = value.get('remotes', [])
    require(type(remotes) is list and len(remotes) <= 64, 'invalid remotes')
    names = set()
    for remote in remotes:
        m.fields(remote, ('name', 'target')); m.name(remote['name'])
        require(remote['name'] not in names and type(remote['target']) is str and re.fullmatch('[A-Za-z0-9][A-Za-z0-9_.@-]{0,253}', remote['target']), 'invalid SSH target/name')
        names.add(remote['name'])
    return {**value, 'remotes': remotes}


def has_h1(body):
    """Recognize ATX/setext H1s, ignoring fenced and indented code."""
    fence = None
    previous = ''
    for line in body.splitlines():
        marker = re.match(r' {0,3}(`{3,}|~{3,})(.*)$', line)
        if fence:
            if marker and marker[1][0] == fence[0] and len(marker[1]) >= len(fence) and not marker[2].strip():
                fence = None
            continue
        if marker:
            fence = marker[1]; previous = ''; continue
        if line.startswith(('    ', '\t')):
            previous = ''; continue
        if re.match(r' {0,3}#(?:[ \t]|$)', line): return True
        if previous.strip() and re.fullmatch(r' {0,3}=+[ \t]*', line): return True
        previous = '' if re.match(r' {0,3}(?:#{1,6}(?:[ \t]|$)|>|[-+*][ \t]+|[0-9]+[.)][ \t]+)', line) else line
    return False


class Hub:
    def __init__(self, value):
        self.config = value
        self.inbox = Path(value['workspace']) / 'inbox'
        self.directory = private(root() / 'feedback/hub')
        self.receipts = private(self.directory / 'receipts')
        self.inbox.mkdir(mode=0o700, exist_ok=True)
        state.check_path(self.inbox / '.feedback-path-check')

    def file(self, item, label='local'):
        data = validate_snapshot(item)
        path = self.receipts / (item['id'] + '.json')
        receipt = read(path)
        if receipt:
            require(receipt['content_sha256'] == digest(data), 'duplicate ID content conflict')
            if receipt['phase'] == 'complete': return receipt['decision'], True
        try: fields, body = document(data)
        except Invalid as exc:
            decision = {'id': item['id'], 'outcome': 'rejected', 'reason_code': str(exc)}
            dest = private(self.directory / 'rejected')
            atomic(dest / path.name, item)
            atomic(path, {'phase': 'complete', 'content_sha256': digest(data), 'decision': decision})
            return decision, False
        if receipt is None:
            date = datetime.now().astimezone().date()
            slug = re.sub('[^a-z0-9]+', '-', fields['story'].lower()).strip('-')[:80] or 'feedback'
            filename = date.isoformat() + '-' + slug
            metadata = {'type': 'ticket', 'status': 'inbox', 'priority': fields.get('priority', 'medium'),
                        'story': fields['story'], 'created': date}
            if 'project' in fields: metadata['project'] = fields['project']
            metadata['feedback'] = {**item['provenance'], 'id': item['id'], 'source_label': label, 'collected_at': now()}
            if not has_h1(body): body = '# ' + fields['story'] + '\n\n' + body
            content = '---\n' + yaml.safe_dump(metadata, allow_unicode=True, sort_keys=False) + '---\n' + body
            receipt = {'phase': 'prepared', 'content_sha256': digest(data), 'filename': filename + '.md',
                       'base': filename, 'suffix': 1, 'content': content, 'workspace': self.config['workspace']}
            atomic(path, receipt)
        require(receipt['workspace'] == self.config['workspace'], 'hub workspace changed during publication')
        while True:
            destination = self.inbox / receipt['filename']
            if receipt['phase'] == 'publishing':
                # No silent re-publication when the owner might have moved a published file.
                require(destination.is_file() and not destination.is_symlink(), 'ambiguous feedback publication; recovery required')
                fd = os.open(destination, os.O_RDONLY | os.O_NOFOLLOW)
                try: existing = os.read(fd, MAX_DRAFT + 32768)
                finally: os.close(fd)
                require(existing == receipt['content'].encode(), 'ambiguous feedback publication; recovery required')
                break
            if os.path.lexists(destination):
                receipt['suffix'] += 1
                receipt['filename'] = receipt['base'] + '-' + str(receipt['suffix']) + '.md'
                atomic(path, receipt); continue
            # Retain staged bytes inside inbox; only its exact private temp name is used.
            fd, stage = tempfile.mkstemp(prefix='.fenced-feedback-', dir=self.inbox)
            try:
                with os.fdopen(fd, 'wb') as stream:
                    stream.write(receipt['content'].encode()); stream.flush(); os.fsync(stream.fileno())
                receipt['phase'] = 'publishing'; atomic(path, receipt)
                try: os.link(stage, destination)
                except FileExistsError:
                    receipt['phase'] = 'prepared'; atomic(path, receipt); continue
                sync(self.inbox)
                break
            finally:
                os.unlink(stage); sync(self.inbox)
        decision = {'id': item['id'], 'outcome': 'filed'}
        atomic(path, {'phase': 'complete', 'content_sha256': digest(data), 'decision': decision,
                      'workspace': self.config['workspace'], 'filename': receipt['filename']})
        return decision, False


def status(value):
    directory = root() / 'feedback/hub'
    cached = read(directory / 'status.json')
    running = False
    try:
        with state.environment_lock(directory): pass
    except state.Busy: running = True
    from fenced_feedback_timer import status as timer_status
    return {'version': 1, 'workspace': value['workspace'], 'running': running,
            'state': 'initialized' if cached else 'uninitialized', 'last_run': cached,
            'timer': timer_status()}


def errors_code(errors):
    return 3 if any(e['code']=='recovery-required' for e in errors) else (4 if errors else 0)


def combine_codes(left, right):
    return max((left, right), key=lambda code: {0:0, 1:1, 4:2, 3:3}[code])


def collect(value):
    with lock('hub'):
        hub = Hub(value)
        result = {'version': 1, 'attempted_at': now(), 'sources': [], 'code': 0}
        source = Source()
        try:
            with lock('source'):
                source.capture(); decisions = []; duplicates = 0
                items = source.pending()
                for item in items:
                    decision, duplicate = hub.file(item)
                    decisions.append(decision); duplicates += duplicate
                source.ack(decisions, {i['id'] for i in items})
                result['sources'].append({'name': 'local', 'filed': sum(d['outcome'] == 'filed' for d in decisions),
                                          'duplicate': duplicates, 'rejected': source.rejected + sum(d['outcome'] == 'rejected' for d in decisions),
                                          'errors': source.errors, 'diagnostics': source.diagnostics, 'observed_at': now(), 'inventory': source.counts()})
                result['code'] = errors_code(source.errors)
        except state.Busy:
            result['sources'].append({'name': 'local', 'error': 'busy'}); result['code'] = 4
        except (OSError, Conflict, m.Error, state.Changed) as exc:
            result['sources'].append({'name': 'local', 'error': 'recovery-required', 'reason': diagnostic(exc)}); result['code'] = 3
        from fenced_feedback_transport import pull
        for remote in value['remotes']:
            try:
                outcome = pull(hub, remote)
                result['sources'].append(outcome)
                result['code'] = combine_codes(result['code'], errors_code(outcome['errors']))
            except (Conflict, m.Error, state.Changed) as exc:
                result['sources'].append({'name':remote['name'], 'error':'protocol-conflict', 'reason':diagnostic(exc)})
                result['code'] = 3
            except (OSError, ValueError):
                result['sources'].append({'name':remote['name'], 'error':'transport-failed'})
                if result['code'] == 0: result['code'] = 1
        previous = read(hub.directory / 'status.json') or {}
        result['succeeded_at'] = now() if result['code'] == 0 else previous.get('succeeded_at')
        atomic(hub.directory / 'status.json', result)
        return result
