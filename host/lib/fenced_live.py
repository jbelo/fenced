"""Additive live planning, with no state writes or Docker resource mutations."""
from pathlib import Path
from contextlib import ExitStack

import fenced_model as model
import fenced_observe as observe
import fenced_state as state


def _inputs(filename, writable, pool_directory, directory, listing_roots=None):
    if listing_roots is None:
        manifest = model.load_manifest(filename, writable)
        roots = model.workspace_boundaries(writable=writable, selected=filename)
    else:
        roots = list(listing_roots)
        if filename.exists():
            model.protected(filename, roots)
            manifest = model.normalize(model.read_data(filename), filename, roots)
        else:
            record = state.read_json(directory / 'record.json', roots)
            model.require(record is not None, 'state directory has no record')
            manifest = model.normalize(record['manifest'], filename, roots, snapshot=True)

    snapshot, roots = state.load(directory, filename, manifest, roots, allow_missing_manifest=listing_roots is not None)
    names = {v[7:] for v in manifest['storage'].values() if v.startswith('shared:')}
    if snapshot['record']:
        names.update(snapshot['record'].get('pools', []))
    pool_root = Path(pool_directory) if pool_directory else Path.home() / '.local/state/fenced/pools'
    pools = {}
    for name in sorted(names):
        value = state.read_json(pool_root / (model.name(name) + '.json'), roots, pool=True)
        if value is not None:
            pools[name] = value
    # Validate all registry/record inputs before contacting Docker.
    model.plan(filename.stem, manifest, snapshot['record'], pool_registry=pools)
    return manifest, snapshot, pools


def plan(filename, writable=(), pool_directory=None, session=None, docker=None, *, listing_roots=None):
    filename = Path(filename)
    directory = Path.home() / '.local/state/fenced/environments' / filename.stem
    roots = model.workspace_boundaries(writable=writable, selected=filename) if listing_roots is None else listing_roots
    with state.environment_lock(directory, roots), ExitStack() as locks:
        manifest, snapshot, pools = _inputs(filename, writable, pool_directory, directory, listing_roots)
        pool_root = Path(pool_directory) if pool_directory else Path.home() / '.local/state/fenced/pools'
        names = {v[7:] for v in manifest['storage'].values() if v.startswith('shared:')}
        if snapshot['record']: names.update(snapshot['record'].get('pools', []))
        for name in sorted(names):
            locks.enter_context(state.environment_lock(pool_root / '.locks' / name, roots))
        if (manifest, snapshot, pools) != _inputs(filename, writable, pool_directory, directory, listing_roots):
            raise state.Changed('pool inputs changed while taking locks; retry')
        if session is not None:
            model.identifier(session)
        from fenced_guidance import inventory
        guidance = {'skills': inventory(manifest) if listing_roots is None else []}
        runtime, observed, sessions, conflicts, warnings = observe.observe(filename.stem, manifest, snapshot, pools, docker)
        if (manifest, snapshot, pools) != _inputs(filename, writable, pool_directory, directory, listing_roots):
            raise state.Changed('protected inputs changed during observation; retry')
        inner = None
        if observed is not None:
            inner = model.plan(filename.stem, manifest, snapshot['record'], observed, session, pools)
            conflicts.extend(inner['conflicts'])
            if snapshot['record']:
                actual = {(r['kind'], r['name']) for r in observed['resources']}
                for resource in snapshot['record']['resources']:
                    if (resource['kind'], resource['name']) not in actual:
                        conflicts.append(resource['name'] + ': recorded resource absent; recovery required')
        for name in sorted(names):
            if state.read_json(pool_root / (name + '.operation.json'), roots):
                conflicts.append('pending pool operation: ' + name + '; recovery required')
        import fenced_home_import
        home_import = fenced_home_import.journal(directory, roots, snapshot['record'])
        if home_import and home_import['phase'] != 'complete':
            conflicts.append('pending home import; resume import-home before start')
        import fenced_home_setup
        setup=fenced_home_setup.load(directory,roots,snapshot['record'])
        if setup and setup['mode']=='import' and not (home_import and home_import['phase']=='complete'):
            conflicts.append('home reserved for import; run import-home before start/shell')
        if setup and setup['mode']=='fresh' and setup['phase']!='complete':
            conflicts.append('home preparation incomplete; retry create')
        if snapshot['operation']:
            conflicts.append('pending ' + snapshot['operation']['verb'] + ' operation; recovery required')
        legacy = [w for w in warnings if w.startswith('legacy single-file proxy:')]
        if legacy and inner and not snapshot['operation']:
            from fenced_impact import fully_stopped
            stopped=fully_stopped(snapshot,observed['resources'],sessions)
            rule_edit=any(c['action'] in ('reload','fence-restart') for c in inner['impact'])
            if stopped:
                for item in inner['impact']:
                    if item['action'] in ('reload','fence-restart'):
                        item['action']='configure-during-migration'
                        item['reason']='Target rules are included in the stopped proxy replacement.'
            inner['impact'].append(dict(field='proxy.policy_layout',components=['egress'],action='migrate-policy-layout',
                session_impact='none',stop_required=not stopped,
                reason='Recreate only the fully stopped proxy with a directory-mounted policy; run create, then start. UUID and volumes retained.' if stopped else legacy[0]))
            inner['changes'].append(dict(field='proxy.policy_layout',**{'class':'in-place'}))
            if stopped:warnings=[w for w in warnings if w not in legacy]
            elif rule_edit:conflicts.extend(legacy)
        if inner and snapshot['record'] and not snapshot['operation'] and snapshot['record']['manifest']['egress']['mode']=='proxy':
            import fenced_policy_projection as projection
            from fenced_reconcile import policy
            if projection.needs_upgrade(directory/'egress-policies',policy(snapshot['record']['manifest']),roots):
                inner['impact'].append(dict(field='proxy.policy_permissions',components=['egress'],action='prepare-policy-permissions',
                    session_impact='none',stop_required=False,reason='Run create or start to prepare the read-only policy projection; no proxy restart required.'))
                inner['changes'].append({'field':'proxy.policy_permissions','class':'in-place'})
        if inner and snapshot['record'] and snapshot['record']['manifest']['capabilities'] != manifest['capabilities']:
            # Packaged replacement-role hooks only read protected metadata. Do not
            # preflight, resolve images or execute any lifecycle/helper operation.
            from fenced_environment import Environment
            from fenced_service_reconcile import network_blockers
            candidate = Environment(filename, docker, validated_inputs=(manifest, roots))
            candidate.snapshot = snapshot
            for message in network_blockers(candidate):
                key = message.split(':', 1)[0]
                for item in inner['impact']:
                    if item['field'] == 'capabilities.'+key:
                        item['stop_required'] = True; item['reason'] = message
        result = {'version': 1, 'name': filename.stem, 'runtime': runtime, 'complete': True,
                  'observations': observed, 'plan': inner, 'sessions': sessions,
                  'pending_operation': snapshot['operation'], 'readiness': 'not-assessed', 'guidance': guidance,
                  'warnings': warnings, 'conflicts': sorted(set(conflicts)), 'executable': False}
        from fenced_launch import reports
        result['session_impact'] = reports(directory, roots, sessions, manifest, inner['impact'] if inner else [])
        result['service_cohorts'] = []
        if snapshot['record']:
            from types import SimpleNamespace
            from fenced_service_reconcile import cohorts
            result['service_cohorts'] = cohorts(SimpleNamespace(directory=directory, roots=roots), sessions,
                                               snapshot['record']['manifest'], manifest)
        code = 3 if result['conflicts'] or (inner and inner['requires_new_environment']) else 0
    return result, code


def needs_create(result):
    """The same apply-changes branch used by the human plan summary."""
    plan = result.get('plan')
    return bool(plan and plan['environment_id'] and plan['state'] != 'retained'
                and not plan['requires_new_environment']
                and not any(c['stop_required'] for c in plan.get('impact', []))
                and plan['changes'] and not result.get('conflicts'))


def summary(result):
    """Three human-facing bullets; never a second planner or authorization."""
    plan = result.get('plan')
    changes = plan['changes'] if plan else []
    state_name = plan['state'] if plan else 'unavailable'
    change_text = '; '.join(c['field'] + ' (' + c['class'] + ')' for c in changes)
    actions = list(result.get('conflicts', []))
    actions.extend(c['notice'] for c in changes if c.get('notice'))
    if plan and plan['requires_new_environment']:
        actions.append('create a new environment; identity-breaking edits cannot be reconciled')
    elif plan and not plan['environment_id']:
        actions.append('run create, then start (or shell)')
    elif plan and any(c['stop_required'] for c in plan.get('impact', [])):
        if plan['environment_id']:
            actions.append('stop the environment and exit active sessions before create reconciles resource edits')
        else:
            actions.append('run create, then start (or shell)')
    elif plan and state_name == 'retained':
        actions.append('run create to reuse retained resources before start or shell')
    elif needs_create(result):
        breaking=[s['name'] for s in result.get('service_cohorts',[]) if s['impact']=='breaking']
        actions.append('exit breaking sessions or run create --sessions: '+', '.join(breaking) if breaking else 'run create to apply affected components; existing sessions continue')
        if all(c['class']=='new-sessions-only' for c in changes):actions.append('new sessions only; old launch grants remain until exit')
    actions.extend('warning: ' + w for w in result.get('warnings', []))
    for item in (plan or {}).get('impact', []):
        actions.append(item['field'] + ': ' + item['action'] + ' [' + ','.join(item['components']) + ']; sessions ' + item['session_impact'] + ('; '+item['reason'] if item.get('reason') else ''))
    for item in result.get('session_impact', []):
        if item['impact'] != 'none': actions.append(item['name'] + ': ' + item['impact'] + '; retained writable grants=' + str(item['retained_writable']))
    for item in result.get('service_cohorts', []):
        actions.append(item['name']+': services '+item['impact']+' ['+', '.join(item['components'])+']')
    skills = result.get('guidance', {}).get('skills', [])
    return '\n'.join([
        '- ' + result['name'] + ' [' + state_name + ']: ' + (change_text or ('no manifest changes' if plan else 'plan unavailable')),
        '- Actions/blockers: ' + ('; '.join(dict.fromkeys(actions)) or 'none reported; readiness is not assessed'),
        '- Skills: ' + (', '.join(s['name'] for s in skills) or 'none'),
    ])
