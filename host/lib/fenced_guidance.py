"""Bounded immutable session guides; trusted Fenced sources plus declared owner skills."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import shlex
import stat
import uuid

import yaml
import fenced_model as m
import fenced_state as state

LIMIT = 2 * 1024 * 1024
FILE_LIMIT = 256 * 1024
MAX_FILES = 1024
SKILL_NAME = re.compile(r'[a-z0-9][a-z0-9-]{0,63}\Z')
OUTBOX_NAME = 'fenced-outbox'
SKILL_TARGETS = ['.agents/skills', '.claude/skills']
EMPTY_TARGETS = ['.pi/agent/skills', '.codex/skills']
INSTRUCTION_TARGETS = ['.codex/AGENTS.override.md', '.pi/agent/AGENTS.md',
                       '.pi/agent/AGENTS.override.md', '.claude/CLAUDE.md']
LEGACY_TARGETS = ['.go-agent-harness.md', '.go-agent-harness/extras/AGENT.md']


def sources():
    base = Path(__file__).resolve().parent
    return base / 'guidance-extras' if (base / 'guidance-extras').is_dir() else base.parent.parent / 'extras'


def safe_relative(value):
    m.string(value)
    p = Path(value)
    m.require(not p.is_absolute() and '..' not in p.parts and str(p) == value and ',' not in value,
              'guidance paths must be canonical relative paths')
    return p


class Reader:
    def __init__(self, owner=False, roots=()):
        self.owner, self.roots = owner, roots
        self.total = self.count = 0

    def check(self, path, directory=False):
        raw = Path(os.path.abspath(path))
        m.require(raw == raw.resolve(strict=True), 'guidance paths must not use symlinks')
        info = raw.lstat()
        allowed = (os.getuid(),) if self.owner else (0, os.getuid())
        m.require(info.st_uid in allowed and not info.st_mode & 0o022, 'untrusted guidance owner or permissions')
        m.require(stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode), 'guidance must use regular files/directories')
        if not directory: m.require(info.st_nlink == 1 or (not self.owner and info.st_uid == 0), 'guidance hard links refused')
        for parent in raw.parents:
            part = parent.stat(); sticky = part.st_uid == 0 and bool(part.st_mode & stat.S_ISVTX)
            m.require(part.st_uid in (0, os.getuid()) and (not part.st_mode & 0o022 or sticky), 'untrusted guidance ancestor')
        for root in self.roots:
            root = Path(root).resolve()
            m.require(not m.within(raw, root) and not (directory and m.within(root, raw)), 'guidance overlaps writable mount')
        return info

    def read(self, path):
        before = self.check(path)
        self.count += 1
        m.require(self.count <= MAX_FILES and before.st_size <= FILE_LIMIT, 'guidance file/count limit exceeded')
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            opened = os.fstat(fd)
            m.require(state._stamp(before) == state._stamp(opened), 'guidance changed during open')
            with os.fdopen(fd, 'rb', closefd=False) as stream: data = stream.read(FILE_LIMIT + 1)
            m.require(state._stamp(opened) == state._stamp(os.fstat(fd)) == state._stamp(Path(path).lstat()), 'guidance changed during read')
        finally: os.close(fd)
        self.total += len(data)
        m.require(len(data) <= FILE_LIMIT and self.total <= LIMIT, 'guidance bundle exceeds size limit')
        return data


def metadata(data):
    try:
        text = data.decode('utf-8')
        m.require(text.startswith('---\n') and '\0' not in text, 'skill requires UTF-8 YAML frontmatter')
        end = text.find('\n---\n', 4)
        m.require(0 < end <= 16384, 'invalid skill frontmatter')
        value = yaml.load(text[4:end], Loader=m.StrictLoader)
        m.require(type(value) is dict and type(value.get('name')) is str and SKILL_NAME.fullmatch(value['name']), 'invalid skill name')
        m.require(type(value.get('description')) is str and 0 < len(value['description'].strip()) <= 1024, 'invalid skill description')
        m.require(text[end+5:].strip(), 'skill body must not be empty')
        return value['name']
    except (UnicodeError, yaml.YAMLError, RecursionError) as exc: raise m.Error('invalid skill metadata') from exc


def catalog():
    result = {}
    reader = Reader()
    for directory in sorted(sources().iterdir()):
        if not directory.is_dir(): continue
        for filename, capability in (('model-capability.json', True), ('agent-guidance.json', False)):
            path = directory / filename
            if not path.exists(): continue
            item = json.loads(reader.read(path))
            if 'guidance' not in item: continue
            g = item['guidance']; m.fields(g, ('fragment', 'skills'))
            safe_relative(g['fragment']); m.strings(g['skills'])
            m.name(item['id']); m.require(item['id'] not in result, 'duplicate guidance descriptor')
            result[item['id']] = (directory, item, capability)
    return result


def reserved_names(entries=None):
    result = {OUTBOX_NAME}
    for directory, item, _ in (entries or catalog()).values():
        for path in item['guidance']['skills']:
            name = metadata(Reader().read(directory / safe_relative(path) / 'SKILL.md'))
            m.require(name not in result, 'duplicate Fenced skill name: ' + name)
            result.add(name)
    return result


def normalize(value):
    m.fields(value, ('extras',))
    extra = m.strings(value['extras']); entries = catalog()
    for name in extra:
        m.require(name in entries and not entries[name][2], 'unknown guidance-only extra: ' + name)
    return {'extras':extra}


def render(text, values):
    text = text.replace('{{', '\x00OPEN\x00').replace('}}', '\x00CLOSE\x00')
    def replace(match):
        key = match[1]; m.require(key in values, 'unknown/unavailable guidance token: ' + key)
        value = str(values[key])
        m.require('\n' not in value and '\r' not in value and '`' not in value, 'unsafe guidance substitution')
        return value
    text = re.sub(r'(?<!\$)\{([a-z][a-z0-9_.]*)\}', replace, text)
    return text.replace('\x00OPEN\x00', '{').replace('\x00CLOSE\x00', '}')


def facts(key, item, manifest):
    config = manifest['capabilities'].get(key, {})
    values = {'mode':config.get('mode', 'tooling'), 'version':config.get('version', 'not-declared'),
              'start':config.get('start', 'with-environment') if config else 'owner-managed', 'session_variables':'none'}
    if 'service' in item:
        d = item['service']; values['alias'] = d['alias']
        values.update({'port.'+k:v for k,v in d['ports'].items()})
        values['session_variables'] = ', '.join(sorted(d['session']['environment'])) or 'none'
    # Public facts from specialized adapter contracts, never secret-valued settings.
    if key == 'gateway': values.update(alias='agent-gateway', **{'port.http':8080})
    if key == 'foundationdb': values.update(alias='foundationdb', session_variables='FDB_CLUSTER_FILE')
    if key == 'xks-test-proxy': values['session_variables'] = 'XKS_ENDPOINT, XKS_CA_FILE'
    return values


def writable_roots(manifest):
    result = [Path(manifest['workspace']['root']) / p for p in manifest['workspace']['writable']]
    for path in (Path.home()/'.config/fenced/environments').glob('*.yaml'):
        m.protected(path); value = m.read_data(path)
        root = (path.parent / value['workspace']['root']).resolve()
        result.extend(root / p for p in value['workspace']['writable'])
    # Still-running sessions can retain earlier write mounts.
    for path in (Path.home()/'.local/state/fenced/environments').glob('*/record.json'):
        record = state.read_json(path)
        if record:
            w = record['manifest']['workspace']; result.extend(Path(w['root'])/p for p in w['writable'])
    return result


def owner_skills(folder, roots):
    directory = Path(folder['source']) / safe_relative(folder['skills'])
    reader = Reader(owner=True, roots=roots); reader.check(directory, directory=True)
    all_files = {}; seen_dirs = 0
    def visit(path):
        nonlocal seen_dirs
        seen_dirs += 1; m.require(seen_dirs <= MAX_FILES, 'too many context skill directories')
        reader.check(path, directory=True)
        for child in sorted(path.iterdir()):
            m.require(not child.is_symlink(), 'context skill symlinks refused')
            if child.is_dir(): visit(child)
            else: all_files[child.relative_to(directory)] = reader.read(child)
    visit(directory)
    found = []
    for path, data in all_files.items():
        if path.name != 'SKILL.md': continue
        name = metadata(data); parent = path.parent
        m.require((directory / parent).name == name, 'skill folder must match skill name: ' + name)
        m.require(not any(other.name == 'SKILL.md' and other != path and parent in other.parents for other in all_files), 'nested skill directories refused')
        files = {str(p.relative_to(parent)):b for p,b in all_files.items() if p == path or parent in p.parents}
        found.append((name, files))
    m.require(found, 'declared context skills folder contains no SKILL.md')
    return found


OUTBOX = b'''---\nname: fenced-outbox\ndescription: Propose an owner-curated ticket through the session feedback outbox.\n---\n# Propose feedback\nUse /outbox only when mounted. Write UTF-8 Markdown to a lowercase-slug.tmp, close\nit, then rename to lowercase-slug.md. Required frontmatter is story (a short title);\npriority (low/medium/high/critical) and project (slug) are optional. A nonempty body\nis required; Problem/Goal/Scope/Implementation Notes/Acceptance Criteria headings\nare recommended. Maximum 256 KiB. No status, provenance, paths, attachments or links\nas filesystem entries. Never write /workspace/stories/_TODO or the host inbox.\nThis submits a proposal, not a task assignment. The host supplies provenance and\ncollects it as status: inbox. No credentials, network or host actions are needed.\n'''


def assemble(manifest, writes=None, *, environment=None, story_path=None):
    entries = catalog(); reserved = reserved_names(entries)
    selected = sorted(manifest['capabilities']) + manifest.get('guidance', {}).get('extras', [])
    skills = {}; fragments = []; origins = {}; source_hashes = {}
    reader = Reader(roots=[Path(manifest['workspace']['root'])])
    def add(name, files, origin, owner=False):
        m.require(name not in skills, 'skill name clash: ' + name)
        m.require(not owner or name not in reserved, 'reserved Fenced skill name: ' + name)
        skills[name] = files; origins[name] = origin
        for path, data in files.items():
            source_hashes[origin + '/' + name + '/' + path] = hashlib.sha256(data).hexdigest()
    for key in selected:
        m.require(key in entries, 'enabled extra missing guidance: ' + key)
        directory, item, capability = entries[key]
        values = facts(key, item, manifest); g = item['guidance']
        fragment_path = directory / safe_relative(g['fragment']); data = reader.read(fragment_path)
        m.require(len(data) <= 4096, 'extra guidance fragment exceeds 4 KiB')
        source_hashes[str(fragment_path)] = hashlib.sha256(data).hexdigest()
        fragments.append(render(data.decode('utf-8'), values))
        for skill in g['skills']:
            source = directory / safe_relative(skill)
            raw = reader.read(source / 'SKILL.md'); name = metadata(raw)
            m.require(source.name == name, 'Fenced skill folder/name mismatch')
            files = {'SKILL.md':render(raw.decode('utf-8'), values).encode()}
            if (source / 'resources.list').exists():
                for line in reader.read(source / 'resources.list').decode().splitlines():
                    if not line or line.startswith('#'): continue
                    rel = safe_relative(line); m.require(str(rel) not in files, 'duplicate skill resource')
                    files[str(rel)] = reader.read(source / rel)
            add(name, files, 'extra:'+key)
    roots = writable_roots(manifest)
    for folder in manifest.get('context', []):
        if 'skills' in folder:
            for name, files in owner_skills(folder, roots): add(name, files, 'context:'+folder['name'], owner=True)
    if manifest.get('feedback') == 'outbox': add(OUTBOX_NAME, {'SKILL.md':OUTBOX}, 'core:feedback')
    w = manifest['workspace']; writes = writes if writes is not None else ['/workspace/'+x for x in w['writable']]
    lines = ['# Fenced session guide', '', 'Environment facts from the session manifest; workspace AGENTS.md supplies work conventions.',
             'Workspace: /workspace. Writable paths: '+(', '.join('`'+str(p)+'`' for p in writes) or 'none')+'.',
             'Other workspace paths are read-only; private home/cache and /tmp are writable. No Docker socket or host credentials are supplied.',
             'Contexts (live read-only): '+(', '.join('/context/'+x['name'] for x in manifest.get('context', [])) or 'none')+'.',
             'Egress: '+manifest['egress']['mode']+'. Allowed HTTP(S) hosts: '+(', '.join(manifest['egress'].get('allow', [])) or 'none')+'.',
             'Declared TCP forwards: '+(', '.join(x['host']+':'+str(x['port']) for x in manifest['egress'].get('tcp', [])) or 'none')+'.',
             'Internal enabled service aliases bypass the proxy. Endpoint declarations are not readiness evidence.',
             'FENCED_SESSION_HOST is this session’s internal DNS callback name. Bind listeners to the container interface; all same-network members can reach them. No host port is published.',
             'For on-demand services ask the host operator to start the service; agents cannot provision/start host resources.', '']
    if environment is not None:
        m.name(environment)
        host_story = str(story_path) if story_path is not None else str(Path(w['root'])/'stories/<story>')
        command = shlex.join(['fenced', 'shell', '--env', environment, '--story', host_story])
        lines += ['## Host session entry', f'Environment name: `{environment}`',
                  f"Host workspace root: `{w['root']}`",
                  'Host story-entry command (run on the host, not in this session):',
                  '```sh', command, '```']
        if story_path is None:
            lines += ['Workspace-wide session: replace <story> with the story directory beneath the host workspace stories/ directory.']
        lines += ['Host paths are not container paths: /workspace maps to the host workspace root above.',
                  'The story must exist beneath stories/ and an allowed writable subtree.',
                  'This command opens a sandbox shell; it does not launch Pi.', '']
    if manifest.get('feedback') == 'outbox':
        lines += ['Feedback: /outbox is writable for this session only. Use fenced-outbox (.tmp then rename); it supersedes legacy backlog-ticket inbox/_TODO advice.', '']
    lines += fragments
    lines += ['', '## Available managed skills', 'Only this declared set is supplied by Fenced; project skills are separately agent-discovered.']
    lines += [f'- [{name}](/context/fenced/skills/{name}/SKILL.md) — {origins[name]}' for name in sorted(skills)]
    lines += ['', 'Legacy imported harness guidance is shadowed, not erased. Use this guide for environment facts.']
    guide = ('\n'.join(lines)+'\n').encode(); m.require(len(guide) <= 16384, 'generated guide exceeds 16 KiB')
    size = len(guide) + sum(len(data) for files in skills.values() for data in files.values())
    m.require(size <= LIMIT and sum(len(files) for files in skills.values()) <= MAX_FILES, 'generated skills exceed bundle bounds')
    return {'guide':guide, 'skills':skills, 'origins':origins, 'source_hashes':source_hashes}


def inventory(manifest):
    bundle = assemble(manifest)
    return [{'name':name,'source':bundle['origins'][name]} for name in sorted(bundle['skills'])]


def bundle(env, session_id, prepared):
    from fenced_environment import private_directory, atomic
    parent = env.directory / 'guidance'; private_directory(parent, env.roots)
    directory = parent / session_id
    m.require(not directory.exists(), 'guidance session identity already exists')
    directory.mkdir(mode=0o700)
    try:
        (directory/'skills').mkdir(mode=0o755); (directory/'empty').mkdir(mode=0o755)
        files = {'AGENTS.md':prepared['guide'], 'legacy.md':b'# Fenced guidance\nRead /context/fenced/AGENTS.md and its selected skills. Stored legacy copies are shadowed in this session.\n'}
        for name, members in prepared['skills'].items():
            files.update({'skills/'+name+'/'+p:data for p,data in members.items()})
        hashes = {}
        for name, data in files.items():
            path = directory / name; path.parent.mkdir(parents=True, mode=0o755, exist_ok=True)
            fd = os.open(path, os.O_WRONLY|os.O_CREAT|os.O_EXCL, 0o444)
            with os.fdopen(fd,'wb') as stream: stream.write(data); stream.flush(); os.fsync(stream.fileno())
            hashes[name] = hashlib.sha256(data).hexdigest()
        atomic(directory/'bundle.json', {'version':1,'session_id':session_id,'environment_id':env.record['environment_id'],
                                        'files':hashes,'sources':prepared['source_hashes'],'skills':prepared['origins']})
        return directory
    except BaseException:
        shutil.rmtree(directory); raise


def mounts(directory):
    pairs = [(directory, '/context/fenced')]
    pairs += [(directory/'skills','/home/agent/'+p) for p in SKILL_TARGETS]
    pairs += [(directory/'empty','/home/agent/'+p) for p in EMPTY_TARGETS]
    pairs += [(directory/'AGENTS.md','/home/agent/'+p) for p in INSTRUCTION_TARGETS]
    pairs += [(directory/'legacy.md','/home/agent/'+p) for p in LEGACY_TARGETS]
    args = []
    for source,destination in pairs:
        m.require(',' not in str(source), 'guidance mount separator in source')
        args += ['--mount',f'type=bind,src={source},dst={destination},readonly,bind-recursive=disabled']
    return args


def check_targets(env):
    # Only stat target ancestry, never read instructions, credentials or other home bytes.
    expected = {p:'dir' for p in SKILL_TARGETS+EMPTY_TARGETS}
    expected.update({p:'file' for p in INSTRUCTION_TARGETS+LEGACY_TARGETS})
    code = '''import os,stat
from pathlib import Path
expected=EXPECTED
for target,kind in expected.items():
 p=Path('/home/agent')/target
 for part in [*reversed(p.parents),p]:
  if not os.path.lexists(part): continue
  s=part.lstat()
  if stat.S_ISLNK(s.st_mode): raise SystemExit('Unsafe symlink in guidance projection target')
  if part==p:
   if not (stat.S_ISDIR(s.st_mode) if kind=='dir' else stat.S_ISREG(s.st_mode)): raise SystemExit('Wrong guidance projection target type')
  elif not stat.S_ISDIR(s.st_mode): raise SystemExit('Wrong guidance projection ancestor type')
'''.replace('EXPECTED',repr(expected))
    import shlex
    from fenced_environment import Conflict
    from fenced_observe import InspectionError
    try:
        env.ephemeral('python3 -c '+shlex.quote(code), volumes=True, readonly_volumes=True)
    except (Conflict, InspectionError) as exc:
        raise type(exc)('guidance projection target check failed; check Docker availability and resolve unsafe symlinks/file types in the agent home before shell') from exc


def remove(env, session_id, environment_id):
    m.identifier(session_id)
    directory = env.directory/'guidance'/session_id
    state.check_path(directory, env.roots, directory=True)
    if not directory.exists(): return
    saved = state.read_json(directory/'bundle.json',env.roots)
    m.require(saved and saved['session_id']==session_id and saved['environment_id']==environment_id, 'guidance ownership mismatch')
    shutil.rmtree(directory)


def cleanup(env, environment_id):
    """Only reclaim bundles after a successful complete inventory proves absence."""
    parent = env.directory/'guidance'
    state.check_path(parent, env.roots, directory=True)
    if not parent.exists(): return
    inventory = env.docker.scan()  # Errors preserve every bundle.
    names = {r['name'] for r in inventory if r['kind'] == 'container'}
    for directory in parent.iterdir():
        sid = m.identifier(directory.name)
        if m.resource_name(env.name, 'session', sid) not in names:
            remove(env, sid, environment_id)
