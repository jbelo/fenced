"""Nonsecret immutable launch snapshots; labels remain session ownership authority."""
import fenced_impact as impact
import fenced_state as state
import fenced_model as model


def write(env, directory, sid, required, prepared, writes):
    from fenced_environment import atomic, require
    value=dict(version=1,environment_id=env.record['environment_id'],session_id=sid,
               writable_grants=sorted(str(p.relative_to(env.manifest['workspace']['root'])) for p in writes),
               image_id=env.images['agent'],template=impact.template(env.manifest),
               template_digest=impact.digest(impact.template(env.manifest)),required_services=sorted(required),
               guidance_digest=impact.digest(prepared['source_hashes']),
               egress_endpoint='http://fenced-proxy:3128' if env.manifest['egress']['mode']=='proxy' else None)
    require(not (directory/'launch.json').exists(),'launch snapshot already exists')
    atomic(directory/'launch.json',value)
    return impact.digest(value)


def read(directory, roots, session):
    value=state.read_json(directory/'guidance'/session['session_id']/'launch.json',roots)
    if value is None:return None
    model.fields(value,('version','environment_id','session_id','writable_grants','image_id','template','template_digest','required_services','guidance_digest','egress_endpoint'))
    model.require(value['version']==1 and value['environment_id']==session['environment_id'] and value['session_id']==session['session_id'], 'launch snapshot identity mismatch')
    model.require(impact.digest(value)==session.get('launch_digest') and impact.digest(value['template'])==value['template_digest'], 'launch snapshot digest mismatch')
    return value


def reports(directory, roots, sessions, target, effects):
    return [dict(session_id=s['session_id'],name=s['name'],**impact.session_report(read(directory,roots,s),target,effects))
            for s in sessions if s['active']]
