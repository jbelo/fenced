"""Read-only CLI version/path report with an isolated, networkless helper."""
import json
from pathlib import Path
import shlex

from fenced_environment import require


def report(env):
    require(env.record is not None, 'environment absent; run fenced create first')
    env.preflight()
    env.observation()
    env.check_config()
    base = Path(__file__).resolve().parent
    source = base/'agent-cli-home.py'
    if not source.exists(): source = base.parent.parent/'scripts/agent-cli-home.py'
    script = 'export HOME=/home/agent; python3 -c '+shlex.quote(source.read_text())+' report'
    clis = json.loads(env.ephemeral(script, volumes=True, readonly_volumes=True, network='none'))
    require(isinstance(clis,list) and len(clis)==2, 'invalid CLI report')
    return dict(version=1, name=env.name, clis=clis)


def human(result):
    return '\n'.join(c['tool']+': '+c['path']+' ['+c['source']+'] '+(c['version'] or 'version unavailable') for c in result['clis'])
