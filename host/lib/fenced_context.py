"""Read-only session context folders, never executable host policy."""
import os
from pathlib import Path
import stat

import fenced_model as m


def overlap(a, b): return m.within(a, b) or m.within(b, a)


def normalize(entries, filename, workspace, snapshot=False):
    m.require(type(entries) is list, 'context must be a list of source/name mappings')
    result=[]; names=set()
    home=Path.home().resolve()
    protected=[home/p for p in ('.config','.local','.ssh','.aws','.gnupg','.kube','.docker','.agents','.codex','.claude')]
    protected += [Path(p) for p in ('/etc','/private/etc','/var','/private/var','/proc','/sys','/dev','/run','/root','/nix')]
    protected += [Path(__file__).resolve().parents[2], Path(filename).absolute()]
    writes=[Path(workspace['root'])/p for p in workspace['writable']]
    # Include other configured writable workspace mounts without loading context recursively.
    for registered in (home/'.config/fenced/environments').glob('*.yaml'):
        m.protected(registered)
        value=m.read_data(registered); w=value.get('workspace',{})
        if 'root' in w and 'writable' in w:
            root=(registered.parent/w['root']).resolve()
            writes.extend((root/p).resolve() for p in w['writable'])
    for item in entries:
        m.fields(item,('source','name'),('skills',)); name=m.name(item['name'])
        m.require(name != 'fenced', 'context name fenced is reserved')
        m.require(name not in names,'context names must be unique'); names.add(name)
        source=Path(m.string(item['source'])).expanduser()
        if not source.is_absolute(): source=Path(filename).parent/source
        raw=Path(os.path.abspath(source)); resolved=raw.resolve(strict=not snapshot)
        m.require(',' not in str(resolved), 'context source cannot contain mount separators')
        if snapshot:
            m.require(Path(item['source']).is_absolute(),'recorded context source must be absolute')
        else:
            m.require(raw==resolved,'context source must not use symlink components')
            info=resolved.stat()
            m.require(stat.S_ISDIR(info.st_mode) and info.st_uid==os.getuid() and not info.st_mode & 0o022,
                      'context must be an operator-owned directory, not group/world writable')
            for parent in resolved.parents:
                info=parent.stat(); sticky=info.st_uid==0 and bool(info.st_mode & stat.S_ISVTX)
                m.require(info.st_uid in (0,os.getuid()) and (not info.st_mode & 0o022 or sticky),'untrusted context ancestor')
            # Explicit skill declarations may expose only the skill leaf, never
            # an agent's authentication/configuration parent directory.
            skill_parent = next((home/p for p in ('.agents','.codex','.claude')
                                 if 'skills' in item and m.within(resolved,home/p/'skills')), None)
            blocked = [p for p in protected if p != skill_parent]
            m.require(not any(overlap(resolved,p.resolve()) for p in blocked),'context overlaps protected host config/state/code')
            m.require(not any(overlap(resolved,p) for p in writes),'context overlaps a writable workspace path')
        entry = {'name':name,'source':str(resolved)}
        if 'skills' in item:
            from fenced_guidance import safe_relative
            entry['skills'] = str(safe_relative(item['skills']))
        result.append(entry)
    return sorted(result,key=lambda x:x['name'])
