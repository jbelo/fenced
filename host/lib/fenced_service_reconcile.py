"""Exact-resource service reconciliation; pending intent closes new admission.

The resource journal is authoritative across stop/rm/create crashes. Applied
capabilities advance independently after readiness, without clearing started intent.
"""
import copy
import uuid

import fenced_impact as impact
import fenced_launch as launch
import fenced_model as m
import fenced_state as state
import fenced_observe as observer

PHASES = ('prepared', 'sessions-stopped', 'resources', 'ready', 'committed')


def keys(source, target):
    a, b = source['capabilities'], target['capabilities']
    return sorted(k for k in a.keys() | b.keys() if a.get(k) != b.get(k))


def validate(journal):
    v = journal['services']
    m.fields(v, ('version', 'phase', 'running', 'sessions', 'images'))
    source, target = journal['source_manifest'], journal['target_manifest']
    changed = keys(source, target)
    m.require(v['version'] == 1 and v['phase'] in PHASES and journal['verb'] == 'create' and
              'online' not in journal and 'proxy_policy_migration' not in journal and changed and
              impact.online(source, target), 'invalid service reconcile scope')
    m.require(type(v['running']) is dict and set(v['running']) == set(changed), 'invalid service running intent')
    for key, running in v['running'].items():
        m.require(type(running) is bool, 'invalid service running flag')
    m.require(type(v['sessions']) is list, 'invalid session consent')
    for session in v['sessions']:
        m.fields(session, ('id', 'session_id', 'name'))
        m.identifier(session['session_id']); m.string(session['id']); m.string(session['name'])
    m.require(len({s['id'] for s in v['sessions']}) == len(v['sessions']), 'duplicate session consent')
    m.require(type(v['images']) is dict, 'invalid pinned service images')
    expected={'agent'} | {k for k,c in target['capabilities'].items() if c['mode']=='managed'}
    if target['egress']['mode']=='proxy': expected.add('egress')
    m.require(set(v['images'])==expected, 'incomplete pinned service images')
    for image in v['images'].values():
        m.require(type(image) is str and image.startswith('sha256:'), 'invalid pinned image')
        state._digest(image[7:])
    allowed = set(changed) | {k+'-data' for k in changed}
    for step in journal['steps']:
        m.require(step['role'] in allowed and (step['kind'] == 'container' or
                  (step['kind'] == 'volume' and step['action'] == 'create')),
                  'online reconciliation cannot replace shared infrastructure or persistent data')


def cohorts(env, sessions, source, target):
    """Only a changed service can authorize stopping an existing consumer.

A session already stale/broken for an unrelated old edit is not consent for this
operation. Legacy snapshots cannot establish non-consumption and fail closed.
"""
    changed = keys(source, target)
    if not changed: return []
    result = []
    for session in sessions:
        if not session['active']: continue
        snapshot = launch.read(env.directory, env.roots, session)
        reasons = []
        if snapshot is None:
            effect = 'breaking'; reasons = changed
        else:
            granted = snapshot['template']['capabilities']
            effects = []
            for key in changed:
                before, after = granted.get(key), target['capabilities'].get(key)
                effect = impact.capability_impact(key, before, after) if before != after else 'none'
                effects.append(effect)
                if effect != 'none': reasons.append(key)
            effect = max(effects, key={'none':0, 'stale':1, 'breaking':2}.get, default='none')
        result.append(dict(session_id=session['session_id'], name=session['name'], impact=effect, components=reasons))
    return result


def network_blockers(env):
    messages = []
    for key in keys(env.record['manifest'], env.manifest):
        if key in env.manifest['capabilities'] and not env.adapters[key].replacement_roles() <= {key}:
            messages.append(key + ': adding this capability requires shared network replacement; stop the environment and sessions first')
    return messages


def begin(env, consent):
    from fenced_environment import require
    source, target = copy.deepcopy(env.record['manifest']), env.manifest
    changed = keys(source, target)
    observed, sessions, _ = env.observation()
    reports = cohorts(env, sessions, source, target)
    breaking = {r['session_id'] for r in reports if r['impact'] == 'breaking'}
    affected = [s for s in sessions if s['active'] and s['session_id'] in breaking]
    env.require_sessions(affected, consent, 'create')
    # Full observation and applied isolation before any intent or effects.
    require({(r['kind'], r['name']) for r in env.record['resources']} <=
            {(r['kind'], r['name']) for r in observed['resources']}, 'missing recorded resource; recovery required')
    with env.applied():
        env.preflight(); env.check_config()
        if env.manifest['egress']['mode']=='proxy':
            from fenced_policy_projection import upgrade
            from fenced_reconcile import directory, policy
            upgrade(directory(env),policy(env.manifest),env.roots)
    desired = [r for r in m.desired(env.name, target) if r['owner'] == 'environment']
    for key in changed:
        if key in target['capabilities']:
            roles = env.adapters[key].replacement_roles()
            require(roles <= {key}, key + ': adding this capability requires shared network replacement; stop the environment and sessions first')
    if source['image'] != target['image']: env.verify_image_tools()
    for key in changed:
        if key in target['capabilities']:
            getattr(env.adapters[key], 'verify_tools', lambda: None)()
    current = {r['role']:r for r in env.record['resources']}
    steps = []
    scheduling={e['components'][0] for e in impact.changes(source,target) if e['action'] in ('schedule','initialize')}
    for key in changed:
        if key in scheduling: continue
        if key in current:
            r = current[key]
            steps.append(dict(action='remove', role=key, kind=r['kind'], name=r['name'],
                creation_id=None, prior_id=r['id'], result_id=None, status='pending'))
        for r in desired:
            if r['role'] not in (key, key+'-data') or (r['role'] in current and r['role'] != key): continue
            steps.append(dict(action='create', role=r['role'], kind=r['kind'], name=r['name'],
                creation_id=str(uuid.uuid4()), prior_id=None, result_id=None, status='pending'))
    started = (env.snapshot['runtime'] or {}).get('started', False)
    running = {key: key in target['capabilities'] and (any(r['role']==key and r['status']=='running' for r in observed['resources']) or
                        (started and target['capabilities'][key].get('start') != 'on-demand')) for key in changed}
    value = dict(version=1, phase='prepared', running=running,
                 sessions=[{k:s[k] for k in ('id','session_id','name')} for s in affected], images=env.images.copy())
    journal = dict(version=1, environment_id=env.record['environment_id'], operation_id=str(uuid.uuid4()), verb='create',
        source_manifest=source, target_manifest=target, target_digest=state.manifest_digest(target), phase='pending', steps=steps, services=value)
    validate(journal); env.save('operation', journal)
    return journal


def run(env, consent=False, credentials=None, teardown=False):
    from fenced_environment import require
    journal = env.snapshot['operation'] or begin(env, consent)
    require(journal['target_digest'] == state.manifest_digest(env.manifest), 'different operation pending')
    validate(journal)
    v = journal['services']; source, target = journal['source_manifest'], journal['target_manifest']
    require(all(env.images.get(k)==image for k,image in v['images'].items()), 'resolved image changed during pending operation; restore recorded images')
    changed = keys(source, target)
    desired = [r for r in m.desired(env.name, target) if r['owner']=='environment']
    def phase(name): v['phase']=name; env.save('operation',journal)
    env.guard_create(env.docker.scan(), desired, journal)
    # The durable consent names exact physical IDs, never a later session by name.
    # Newly appeared breaking consumers require fresh explicit consent.
    _, observed, sessions, conflicts, _ = observer.observe(env.name, env.manifest, env.snapshot, env.pools, env.docker)
    require(observed is not None and not conflicts, 'incomplete ownership observation during service recovery')
    reports = cohorts(env, sessions, source, target)
    breaking = {r['session_id'] for r in reports if r['impact']=='breaking'}
    affected = [s for s in sessions if s['active'] and s['session_id'] in breaking]
    approved = {s['id'] for s in v['sessions']}
    new = [s for s in affected if s['id'] not in approved]
    env.require_sessions(new, consent, 'create')
    if new:
        v['sessions'] += [{k:s[k] for k in ('id','session_id','name')} for s in new]
        env.save('operation',journal)
    if affected:
        import sys
        print('Stopping breaking sessions (30 second grace): '+', '.join(s['name'] for s in affected), file=sys.stderr)
    env.stop_sessions(affected)
    if v['phase']=='prepared': phase('sessions-stopped')
    if teardown:
        v['running'] = {key:False for key in changed}; env.save('operation',journal)
    preparing = {s['role'] for s in journal['steps']
                 if s['action']=='create' and s['kind']=='container' and s['status']=='pending'}
    for key in preparing:
        getattr(env.adapters[key], 'prepare_create', lambda: None)()
    for step in journal['steps']:
        if step['action']!='remove': continue
        inventory=env.docker.scan(); env.guard_create(inventory,desired,journal)
        old=next((r for r in inventory if r['kind']==step['kind'] and r['name']==step['name']),None)
        if old and old['docker_id']==step['prior_id']:
            require(step['status']=='pending','completed service removal reappeared')
            if old['status']=='paused': env.docker.call('container','unpause',step['prior_id'])
            if old['status'] not in ('created','exited','dead'):
                env.docker.call('container','stop','--time','30',step['prior_id'])
            raw=env.docker.inspect('container',[step['prior_id']])[0]
            require(not raw['State']['Running'],'affected service did not stop')
            env.adapters[step['role']].detach()
            env.docker.call('container','rm',step['prior_id'])
        step['status']='complete'; env.save('operation',journal)
        resources=[r for r in env.record['resources'] if not (r['kind']==step['kind'] and r['id']==step['prior_id'])]
        env.save('record',{**env.record,'resources':resources})
    for step in journal['steps']:
        if step['action']!='create': continue
        inventory=env.docker.scan(); env.guard_create(inventory,desired,journal)
        found=next((r for r in inventory if r['kind']==step['kind'] and r['name']==step['name']),None)
        if not found:
            require(step['status']=='pending','completed service resource disappeared')
            env.make_resource(next(r for r in desired if r['role']==step['role']),step['creation_id'])
        raw=env.docker.inspect(step['kind'],[step['name']])[0]
        labels=raw['Config']['Labels'] if step['kind']=='container' else raw['Labels']
        require(labels.get(observer.PREFIX+'environment-id')==env.record['environment_id'] and
                labels.get(observer.PREFIX+'role')==step['role'] and labels.get(observer.PREFIX+'creation-id')==step['creation_id'],
                'service creation identity changed')
        rid=labels.get(observer.PREFIX+'volume-id') if step['kind']=='volume' else raw['Id']
        require(step['result_id'] is None or step['result_id']==rid,'service physical identity changed')
        env.record_resource(next(r for r in desired if r['role']==step['role']),raw)
        step['result_id']=rid; step['status']='complete'; env.save('operation',journal)
    phase('resources')
    for key in changed:
        if key in target['capabilities']:
            adapter=env.adapters[key]; resource=env.resource(key)
            raw=env.docker.inspect('container',[resource['id']])[0]
            adapter.check_config(raw)
            if not teardown: adapter.ensure(credentials)
            if v['running'][key]:
                adapter.attach(); getattr(adapter,'validate_start',lambda:None)()
                if not raw['State']['Running']: env.docker.call('container','start',resource['id'])
                init_only=any(e['components']==[key] and e['action']=='initialize' for e in impact.changes(source,target))
                if init_only and raw['State']['Running']:
                    getattr(adapter,'transport_ready',adapter.ready)()
                else:
                    getattr(adapter,'initialize_service',lambda:None)()
                    adapter.ready()
            elif teardown and raw['State']['Running']:
                env.docker.call('container','stop','--time','30',resource['id'])
        # Per-component applied projection. Retained descriptors preserve data
        # version checks through removal/re-add; private identity files stay put.
        applied=copy.deepcopy(env.record['manifest']); retained=copy.deepcopy(env.record.get('retained_capabilities',{}))
        # Every intermediate projection must remain a valid manifest, even when
        # adding a service also adds client tool declarations (or removes others).
        applied['image']['tools']=sorted(set(source['image']['tools']) | set(target['image']['tools']))
        if key in target['capabilities']:
            applied['capabilities'][key]=target['capabilities'][key]; retained.pop(key,None)
        else:
            applied['capabilities'].pop(key,None)
            if key in source['capabilities']: retained[key]=source['capabilities'][key]
        env.save('record',{**env.record,'manifest':applied,'retained_capabilities':retained})
    phase('ready'); phase('committed')
    env.end_operation()
    if not teardown and env.record['manifest']!=target:
        # Slice-1 policy/template journal follows the committed service projection.
        # A crash between journals leaves only remaining changes in the next plan.
        return env.create(credentials, sessions=consent)
    return dict(name=env.name,created=False,reconciled=True,session_impact=reports)


def teardown(env, consent, action):
    """Finish target resource shape without starting affected services, then stop/delete."""
    from fenced_environment import require, capability_adapters
    journal=env.snapshot['operation']
    _, observed, sessions, conflicts, _=observer.observe(env.name,env.manifest,env.snapshot,env.pools,env.docker)
    require(observed is not None and not conflicts,'incomplete ownership observation during recovery')
    env.require_sessions(sessions,consent,action)
    desired, adapters, images=env.manifest,env.adapters,env.images
    try:
        env.manifest=journal['target_manifest'];env.adapters=capability_adapters(env)
        env.preflight();run(env,consent,teardown=True)
    finally:env.manifest,env.adapters,env.images=desired,adapters,images
