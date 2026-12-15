"""Read-only enumeration; lifecycle state and session impact belong to the planner."""
import argparse
import json
from pathlib import Path
import sys

import fenced_live as live
import fenced_model as model
import fenced_observe as observe
import fenced_state as state


def entries(directory):
    try:
        return list(directory.iterdir())
    except FileNotFoundError:
        return []


def listing():
    manifests = Path.home() / '.config/fenced/environments'
    records = Path.home() / '.local/state/fenced/environments'
    declared = {p.stem: p for p in entries(manifests) if p.suffix == '.yaml'}
    recorded = {p.name: p for p in entries(records) if p.is_dir() or p.is_symlink()}
    # Recover all readable workspace boundaries, even from otherwise invalid manifests.
    # Bad entries remain visible but cannot poison other rows' manifest validation.
    roots = []
    for path in declared.values():
        try:
            model.protected(path)
            value = model.read_data(path)
            root = path.parent / model.string(value['workspace']['root'])
            roots.extend((root.absolute(), root.resolve()))
        except (model.Error, OSError, ValueError, TypeError, KeyError):
            pass
    rows = []
    for name in sorted(declared.keys() | recorded.keys()):
        filename = manifests / (name + '.yaml')
        directory = records / name
        row = dict(name=name, manifest_present=name in declared,
                   record_present=(directory / 'record.json').exists(), state='unknown',
                   active_sessions=None, needs_create=None, session_impact=None, diagnostics=[])
        rows.append(row)
        def note(code, message):
            row['diagnostics'].append(dict(code=code, message=message))
        if not row['manifest_present']:
            if row['record_present']:
                note('orphan_record', 'No manifest; observing the recorded snapshot only.')
            else:
                note('orphan_state', 'State directory without manifest or record.')
        elif not row['record_present']:
            note('manifest_only', 'No ownership record.')
        error_code = 'invalid_input'
        try:
            model.name(name)
            # Report durable operation intent even if Docker inspection fails.
            with state.environment_lock(directory, roots):
                operation = state.read_json(directory / 'operation.json', roots)
                if operation:
                    verb = operation.get('verb')
                    if verb in ('create', 'delete', 'purge'):
                        note('unfinished_' + verb, 'Unfinished ' + verb + ' operation; recovery required.')
                    else:
                        note('invalid_operation', 'Invalid operation journal.')
            if row['manifest_present']:
                error_code = 'invalid_manifest'
                model.protected(filename, roots)
                model.normalize(model.read_data(filename), filename, roots)
                error_code = 'invalid_input'
            result, _ = live.plan(filename, listing_roots=roots)
            plan = result['plan']
            if plan:
                row['state'] = plan['state']
                if plan['requires_new_environment']:
                    note('requires_new_environment', 'Identity-breaking manifest edits; create a new environment.')
                elif plan['environment_id'] and any(c['stop_required'] for c in plan.get('impact', [])):
                    note('stop_required', 'Manifest changes need the environment stopped and sessions exited before create.')
            row['active_sessions'] = sum(s['active'] for s in result['sessions'])
            row['needs_create'] = live.needs_create(result) if row['manifest_present'] else None
            counts = dict(stale=0, breaking=0, unknown=0)
            for session in result['session_impact']:
                kind = 'unknown' if session.get('retained_writable') == 'unknown' else session['impact']
                if kind in counts:
                    counts[kind] += 1
            row['session_impact'] = counts
            for code, count in counts.items():
                if count:
                    note('sessions_' + code, f'{count} active session(s): {code}.')
            for message in result['conflicts']:
                note('conflict', message)
            for message in result['warnings']:
                note('warning', message)
        except state.Busy:
            note('busy', 'Environment is busy; retry observation.')
        except state.Changed:
            note('changed', 'Inputs changed during observation; retry.')
        except observe.InspectionError:
            note('docker_unavailable', 'Docker inspection unavailable or incomplete; state is unknown.')
        except (model.Error, OSError, ValueError, TypeError, KeyError):
            # Never include raw file contents or untrusted parser exception excerpts.
            note(error_code, 'Invalid or inaccessible manifest.' if error_code == 'invalid_manifest' else
                 'Invalid or inaccessible protected record or runtime input; run plan for details.')
    return dict(version=1, environments=rows)


def table(result):
    headers = ['NAME', 'MANIFEST', 'RECORD', 'STATE', 'SESSIONS', 'NEEDS-CREATE', 'NOTES']
    def cell(value):
        return '?' if value is None else 'yes' if value is True else 'no' if value is False else str(value)
    rows = [[r['name'], cell(r['manifest_present']), cell(r['record_present']), r['state'],
             cell(r['active_sessions']), cell(r['needs_create']),
             '; '.join(d['code'] + ': ' + d['message'] for d in r['diagnostics']) or '-']
            for r in result['environments']]
    # Prevent control characters in disk names/diagnostics from becoming terminal commands.
    rows = [[''.join(c if c.isprintable() else '?' for c in value) for value in row] for row in rows]
    widths = [max(len(row[i]) for row in [headers, *rows]) for i in range(len(headers))]
    return '\n'.join('  '.join(value.ljust(widths[i]) for i, value in enumerate(row)).rstrip()
                     for row in [headers, *rows])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--json', action='store_true', help='versioned JSON inventory')
    args = parser.parse_args(argv)
    try:
        result = listing()
    except OSError:
        print('Cannot enumerate environment manifest/state directories.', file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2) if args.json else table(result))
    return 0
