"""Read-only Docker inventory adapter. Never pulls images or changes resources."""
import json
import os
from pathlib import Path
import stat
import subprocess

import fenced_model as model

PREFIX = 'io.fenced.'


class InspectionError(Exception):
    pass


class Docker:
    def __init__(self, context, runner=subprocess.run):
        self.context = context
        self.runner = runner

    def run(self, *args, json_output=True):
        try:
            result = self.runner(['docker', '--context', self.context, *args], capture_output=True,
                                 text=True, timeout=30, check=False)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise InspectionError('Docker inspection unavailable or timed out') from exc
        # Docker stderr/inspect fields can contain credentials; never echo them.
        if result.returncode or len(result.stdout) > 16 * 1024 * 1024:
            raise InspectionError('Docker inspection failed; no complete observation')
        if not json_output:
            values = result.stdout.splitlines()
            if any(not value or any(c.isspace() for c in value) for value in values) or len(values) != len(set(values)):
                raise InspectionError('invalid Docker resource listing')
            return sorted(values)
        try:
            return json.loads(result.stdout)
        except (ValueError, TypeError) as exc:
            raise InspectionError('invalid Docker inspection response') from exc

    def runtime(self):
        if os.environ.get('DOCKER_HOST') or os.environ.get('DOCKER_CONTEXT', self.context) != self.context or \
                os.environ.get('DOCKER_TLS_VERIFY') or os.environ.get('DOCKER_CERT_PATH'):
            raise model.Error('conflicting Docker runtime overrides; select the manifest context explicitly')
        endpoint = self.run('context', 'inspect', self.context, '--format', '{{json .Endpoints.docker.Host}}')
        if not isinstance(endpoint, str) or not endpoint.startswith('unix:///'):
            raise model.Error('manifest runtime must resolve to a local Unix socket')
        try:
            is_socket = stat.S_ISSOCK(Path(endpoint[7:]).stat().st_mode)
        except OSError as exc:
            raise InspectionError('Docker local socket is inaccessible') from exc
        if not is_socket:
            raise model.Error('Docker endpoint is not a local socket')
        daemon = self.run('info', '--format', '{{json .ID}}')
        if not isinstance(daemon, str) or not daemon:
            raise InspectionError('Docker daemon identity is unavailable')
        return {'context': self.context, 'daemon_id': daemon}

    def scan(self):
        """Inspect all listing IDs, including stopped containers; never guess absence.

        A resource disappearing after list is a failed snapshot, not absence. Two
        complete scans are compared by observe() before any result is published.
        """
        result = []
        for kind in ('container', 'network', 'volume'):
            args = [kind, 'ls', '--quiet']
            if kind == 'container':
                args += ['--all', '--no-trunc']
            elif kind == 'network':
                args += ['--no-trunc']
            ids = self.run(*args, json_output=False)
            if not ids:
                continue
            values = self.run(kind, 'inspect', *ids)
            if type(values) is not list or len(values) != len(ids) or any(type(v) is not dict for v in values):
                raise InspectionError('malformed batched Docker inspection')
            indexed = {}
            for raw in values:
                identifier = raw.get('Name') if kind == 'volume' else raw.get('Id')
                if not isinstance(identifier, str) or identifier in indexed:
                    raise InspectionError('duplicate or invalid Docker inspection identity')
                indexed[identifier] = raw
            if set(indexed) != set(ids):
                raise InspectionError('Docker inspection does not match complete listing')
            for identifier in ids:
                raw = indexed[identifier]
                try:
                    resource_id = raw['Name'] if kind == 'volume' else raw['Id']
                    name = raw['Name'].lstrip('/') if kind == 'container' else raw['Name']
                    labels = raw['Config']['Labels'] if kind == 'container' else raw['Labels']
                    status = raw['State']['Status'] if kind == 'container' else 'created'
                    if resource_id != identifier or not isinstance(name, str) or not name or \
                            (labels is not None and (type(labels) is not dict or
                             any(type(k) is not str or type(v) is not str for k, v in labels.items()))) or \
                            type(status) is not str:
                        raise ValueError()
                except (KeyError, TypeError, ValueError, AttributeError) as exc:
                    raise InspectionError('malformed Docker resource identity') from exc
                # Retain only identity and the nonsecret proxy layout discriminator.
                result.append({'kind': kind, 'name': name, 'docker_id': resource_id,
                               'labels': labels or {}, 'status': status})
                if kind=='container' and (labels or {}).get(PREFIX+'role')=='egress':
                    result[-1]['policy_layout']='legacy' if any(v.get('Destination')=='/etc/squid/squid.conf' for v in raw.get('Mounts',[])) else 'directory'
        return sorted(result, key=lambda r: (r['kind'], r['name'], r['docker_id']))


def observe(environment, manifest, state, pools, docker=None):
    docker = docker or Docker(manifest['runtime']['context'])
    runtime = docker.runtime()
    previous = docker.scan()
    for _ in range(3):
        current = docker.scan()
        if current == previous:
            break
        previous = current
    else:
        raise InspectionError('Docker inventory kept changing; retry observation')
    if docker.runtime() != runtime:
        raise InspectionError('Docker runtime changed during inspection; retry')
    record = state['record']
    env_id = record['environment_id'] if record else None
    expected = {(r['kind'], r['name']): r for r in model.desired(environment, manifest)}
    recorded = {(r['kind'], r['name']): r for r in record['resources']} if record else {}
    targets = dict(expected)
    targets.update(recorded)
    pool_ids = {}
    for name, pool in pools.items():
        pool_ids[pool['pool_id']] = name
        for resource in pool['resources']:
            targets[(resource['kind'], resource['name'])] = resource
    resources, sessions, conflicts = [], [], []
    invalid_projection = False
    session_ids, seen = set(), set()
    for raw in current:
        kind, name, labels = raw['kind'], raw['name'], raw['labels']
        key = (kind, name)
        role = labels.get(PREFIX + 'role')
        owner_id = labels.get(PREFIX + 'environment-id')
        pool_id = labels.get(PREFIX + 'pool-id')
        session_id = labels.get(PREFIX + 'session-id')
        derived = False
        try:
            derived = name == model.resource_name(environment, role, session_id if role == 'session' else None)
        except (model.Error, ValueError, TypeError, AttributeError):
            pass
        if not (key in targets or (env_id is not None and owner_id == env_id) or
                (pool_id in pool_ids) or (owner_id and derived)):
            continue
        if owner_id and env_id is None:
            conflicts.append(name + ': environment-labelled resource without a record; recovery required')
        if key in seen:
            raise InspectionError('duplicate Docker resource identity')
        seen.add(key)
        if role == 'session' and kind == 'container':
            try:
                model.identifier(session_id)
                model.require(env_id is not None and owner_id == env_id and derived and not pool_id and
                              session_id not in session_ids and key not in targets, 'invalid session ownership')
                model.require(raw['status'] in ('created', 'running', 'paused', 'restarting', 'exited', 'dead'),
                              'unsupported session status')
                session_ids.add(session_id)
                sessions.append({'session_id': session_id, 'environment_id': owner_id,
                                 'name': name, 'id': raw['docker_id'], 'role': role, 'status': raw['status'],
                                 'launch_digest': labels.get(PREFIX + 'launch-digest'),
                                 'active': raw['status'] not in ('exited', 'dead')})
            except (model.Error, ValueError, TypeError, AttributeError):
                conflicts.append(name + ': invalid or unowned session identity')
                invalid_projection = True
            continue
        try:
            model.require(not session_id and bool(owner_id) != bool(pool_id), 'ambiguous resource ownership')
            model.identifier(owner_id or pool_id)
            model.resource_name(environment, role)  # validates role syntax
            status = raw['status']
            if kind == 'container':
                model.require(status in ('created', 'running', 'exited'), 'unsupported infrastructure status')
                status = {'created': 'created', 'running': 'running', 'exited': 'stopped'}[status]
            resource_id = raw['docker_id']
            if kind == 'volume':
                resource_id = model.identifier(labels.get(PREFIX + 'volume-id'))
            if pool_id:
                pool = pool_ids.get(pool_id)
                if pool is None and key in targets and targets[key]['owner'].startswith('pool:'):
                    pool = targets[key]['owner'][5:]
                model.require(pool is not None and kind == 'volume', 'unknown pool ownership')
                owner, logical = 'pool:' + pool, {'pool_id': pool_id, 'role': role}
            else:
                owner, logical = 'environment', {'environment_id': owner_id, 'role': role}
            resources.append({'kind': kind, 'name': name, 'role': role, 'owner': owner,
                              'id': resource_id, 'labels': logical, 'status': status})
        except (model.Error, ValueError, TypeError, AttributeError):
            conflicts.append(name + ': foreign occupant or invalid ownership/status; operator resolution required')
            invalid_projection = True
    # A completed delete retains volumes and optionally a gateway-bound internal
    # network; pending create/delete is not
    # retention evidence. Never infer retained data merely from Docker names.
    if model.retained_record(record) and not state['operation']:
        for resource in resources:
            saved = recorded.get((resource['kind'], resource['name']))
            if resource['kind'] == 'volume' and saved and resource['id'] == saved['id'] and \
                    resource['labels'] == {'environment_id': env_id, 'role': saved['role']}:
                resource['status'] = 'retained'
    # Pool-labelled extras must not disappear from the model's requested-pool loop.
    pool_resources = {(r['kind'], r['name']) for p in pools.values() for r in p['resources']}
    for resource in resources:
        if resource['owner'].startswith('pool:') and (resource['kind'], resource['name']) not in pool_resources:
            conflicts.append(resource['name'] + ': pool-labelled resource missing from independent registry')
    warnings = []
    if record:
        from fenced_impact import changes
        if any(c['action'] in ('reload','fence-restart') for c in changes(record['manifest'],manifest)) and any(
                r.get('policy_layout')=='legacy' and r['labels'].get(PREFIX+'environment-id')==env_id for r in current):
            warnings.append('legacy single-file proxy: online policy migration blocked; operator decision required; policy unchanged')
    if state['runtime'] and state['runtime']['daemon_id'] != runtime['daemon_id']:
        warnings.append('Docker daemon identity changed; persistent resource ownership was rechecked')
    observations = {'version': 1, 'runtime': manifest['runtime'], 'complete': True, 'resources': resources}
    # A foreign object with no model-compatible identity cannot be represented as
    # absent. Suppress the inner plan entirely, retaining the adapter conflicts.
    return runtime, None if invalid_projection else observations, sessions, conflicts, warnings
