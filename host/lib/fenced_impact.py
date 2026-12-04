"""Pure per-field compatibility/impact decisions shared by planning and create."""
import hashlib
import json


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def additive(old, new):
    return (old.get('mode') == new.get('mode') == 'proxy' and old.get('image') == new.get('image') and
            set(old['allow']) <= set(new['allow']) and
            {(v['host'],v['port']) for v in old['tcp']} <= {(v['host'],v['port']) for v in new['tcp']})


def capability_impact(key, old, new):
    """Packaged adapter declarations; unrecognized fields never imply compatibility."""
    import fenced_model as model
    declaration = model.catalog().get(key, {}).get('reconciliation', {})
    if old is None: return 'stale'
    if new is None: return 'breaking'
    rank = {'none': 0, 'stale': 1, 'breaking': 2}
    values = [declaration.get('compatibility', {}).get(field, 'breaking')
              for field in old.keys() | new.keys() if old.get(field) != new.get(field)]
    return max(values, key=rank.get, default='none')


def changes(old, new):
    if old is None:
        return [dict(field='*', components=['environment'], action='create', session_impact='none', stop_required=False, reason='')]
    result=[]
    def add(field, components, action, impact, stop=False, reason=''):
        result.append(dict(field=field,components=components,action=action,session_impact=impact,stop_required=stop,reason=reason))
    for key in ('runtime','storage'):
        if old[key]!=new[key]:add(key,['environment'],'new-environment','breaking',True)
    if old['workspace']['root']!=new['workspace']['root']:add('workspace.root',['environment'],'new-environment','breaking',True)
    if old['workspace']['writable']!=new['workspace']['writable']:
        add('workspace.writable',['session-template'],'new-sessions-only','stale',reason='Old sessions keep their original writable grants until exit, including removed grants.')
    for key in ('image','context','feedback','guidance'):
        if old.get(key)!=new.get(key):add(key,['session-template'],'new-sessions-only','stale')
    a,b=old['egress'],new['egress']
    if a!=b:
        rules=a.get('mode')==b.get('mode')=='proxy' and a.get('image')==b.get('image')
        if rules:
            for field in ('allow','tcp'):
                if a[field]!=b[field]:add('egress.'+field,['egress'],'reload' if additive(a,b) else 'fence-restart','none',reason='Additive reload may fall back to proxy restart.' if additive(a,b) else 'Revocation cuts open proxy connections; sessions continue.')
        else:add('egress',['egress'],'replace','breaking',True,'Egress mode/image transitions still require stop in slice 1.')
    for key in sorted(set(old['capabilities'])|set(new['capabilities'])):
        a,b=old['capabilities'].get(key),new['capabilities'].get(key)
        if a==b:continue
        action='create' if a is None else 'remove-retain-data' if b is None else 'recreate'
        if a and b and {k:v for k,v in a.items() if k!='start'}=={k:v for k,v in b.items() if k!='start'}:action='schedule'
        import fenced_model as model
        in_place=set(model.catalog().get(key,{}).get('reconciliation',{}).get('in_place',[]))
        if a and b and in_place and {k for k in a.keys()|b.keys() if a.get(k)!=b.get(k)} <= in_place|{'start'}:
            action='initialize' if any(a.get(k)!=b.get(k) for k in in_place) else 'schedule'
        if a and b and a['mode']!=b['mode']:action='new-environment'
        import fenced_model as model
        supported = model.catalog().get(key, {}).get('reconciliation', {}).get('online', False)
        add('capabilities.'+key,[key],action,capability_impact(key,a,b),not supported or action=='new-environment',
            'Reconcile only this service; persistent data and identity retained. Unknown compatibility is breaking.' if supported else
            'Adapter requires stopped reconciliation; no online external binding/interface change is assumed.')
    return result


def online(old, new):
    return bool(changes(old,new)) and not any(c['stop_required'] for c in changes(old,new))


def template(manifest):
    # Only public manifest configuration, not resolved credentials or session env.
    return {k:manifest.get(k) for k in ('image','workspace','context','feedback','guidance','capabilities')}


def session_report(launch, target, effects):
    if launch is None:
        impact='breaking'
        return dict(impact=impact,reason='Legacy or missing launch snapshot: compatibility unknown.',retained_writable='unknown')
    before=launch['template'];old_grants=launch.get('writable_grants',before['workspace']['writable']);new_grants=target['workspace']['writable']
    retained=[v for v in old_grants if not any(v==n or v.startswith(n+'/') for n in new_grants)]
    endpoint='http://fenced-proxy:3128' if target['egress']['mode']=='proxy' else None
    breaking=launch.get('egress_endpoint')!=endpoint or before['workspace']['root']!=target['workspace']['root'] or any(e['action']=='new-environment' for e in effects) or any(capability_impact(k,v,target['capabilities'].get(k))=='breaking' for k,v in before['capabilities'].items())
    comparable=dict(before, capabilities=target['capabilities'])
    cap_stale=any(capability_impact(k,before['capabilities'].get(k),target['capabilities'].get(k))=='stale' for k in before['capabilities'].keys() | target['capabilities'].keys())
    stale=comparable!=template(target) or cap_stale
    return dict(impact='breaking' if breaking else 'stale' if stale else 'none',
                reason='Changed endpoint, identity or granted capability; compatibility unknown.' if breaking else 'Session keeps launch-time template.' if stale else '',retained_writable=retained)


def fully_stopped(snapshot, resources, sessions):
    return (not (snapshot['runtime'] or {}).get('started') and
            not any(s['active'] for s in sessions) and
            not any(r['kind']=='container' and r['status'] not in ('created','stopped','exited','dead') for r in resources))


def migration_message(name):
    return (f'legacy single-file proxy: stop the environment once with fenced stop --env {name} --sessions, '
            f'then fenced create --env {name} and fenced start --env {name} to migrate; '
            'after that rule edits apply live')
