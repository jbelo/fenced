"""Bounded diagnostics against an explicitly selected, already-started environment."""
import re
import ipaddress
import shlex
from urllib.parse import urlsplit
import fenced_model as m
import fenced_observe as observer
from fenced_environment import require
from fenced_reconcile import acknowledged


def allowed(host, rules):
    return any(host == rule.lstrip('.') or (rule.startswith('.') and host.endswith(rule)) for rule in rules)


def url(value, rules):
    try:
        parsed = urlsplit(value)
        valid = (parsed.scheme == 'https' and parsed.hostname and parsed.port in (None, 443)
                 and not parsed.username and not parsed.password and not parsed.query and not parsed.fragment)
    except ValueError:
        valid = False
    m.require(valid and re.fullmatch(r'[A-Za-z0-9./:_~%+@!$&()*=,;?-]+', value or '') is not None,
              '--url must be HTTPS without credentials, query, fragment or a non-443 port')
    m.require(allowed(parsed.hostname.lower(), rules), '--url host is not allowed by the manifest')
    return value


def curl(env, target, proxy=True, address=None):
    # Ignore image/home curl configuration and all inherited proxy variables. Never print bodies.
    resolve = ''
    if address:
        address = str(ipaddress.IPv4Address(address))
        resolve = ' --resolve '+shlex.quote(urlsplit(target).hostname+':443:'+address)
    script = ("export HOME=/tmp; command -v curl >/dev/null || { echo '000 000 0.000 127'; exit 0; }; rc=0; result=$(curl -q -s --connect-timeout 4 --max-time 12 "
              '--noproxy '+shlex.quote('' if proxy else '*')+' --proxy '+shlex.quote('http://fenced-proxy:3128' if proxy else '')+
              resolve+" --proto '=https' -o /dev/null -w '%{http_connect} %{http_code} %{time_connect}' "+shlex.quote(target)+
              ") || rc=$?; printf '%s %s\\n' \"$result\" \"$rc\"")
    value = env.ephemeral(script, network=env.resource('internal')['name']).strip()
    if re.fullmatch(r'\d{3} \d{3} \d+\.\d+ \d{1,3}', value) is None:
        raise observer.InspectionError('probe returned an invalid status')
    connect, code, connected, rc = value.split()
    return int(connect), int(code), int(rc), float(connected)


def public_address(env, host):
    """Resolve on the proxy: the internal network deliberately lacks external DNS."""
    try:
        output=env.docker.call('container','exec',env.resource('egress')['id'],
                               'timeout','4','getent','ahostsv4',host)
    except observer.InspectionError: return None
    for line in output.splitlines()[:32]:
        try: address=ipaddress.IPv4Address(line.split()[0])
        except (ValueError,IndexError): continue
        if address.is_global: return str(address)
    return None


def run(env, go=False, target=None):
    rules = env.manifest['egress'].get('allow', [])
    if target: target = url(target, rules)
    require(env.record is not None, 'environment absent; run fenced create and start first')
    require(not env.snapshot['operation'], 'pending operation; resume recovery before checking')
    require(m.resource_manifest(env.record['manifest']) == m.resource_manifest(env.manifest),
            'manifest changed; reconcile with fenced create first')
    require(env.snapshot['runtime'] and env.snapshot['runtime']['started'], 'environment is stopped; run fenced start first')
    env.preflight()
    observed, sessions, plan = env.observation()
    env.check_config()
    checks = []
    def add(name, status, reason): checks.append(dict(check=name, status=status, reason=reason))
    add('isolation', 'PASS', 'Owned resources and internal network configuration match the manifest')
    if env.manifest['egress']['mode'] == 'none':
        add('proxy', 'SKIP', 'egress:none; no proxy or allowed external destinations')
        if go: add('go', 'INCONCLUSIVE', '--go requires proxy egress and allowed public Go destinations')
    else:
        proxy = env.resource('egress')
        require(any(r['role']=='egress' and r['status']=='running' for r in observed['resources']), 'proxy is stopped; run fenced start first')
        raw = env.docker.inspect('container', [proxy['id']])[0]
        if any(v.get('Destination') == '/etc/fenced-egress' for v in raw['Mounts']):
            acknowledged(env, proxy['id'], env.manifest)
            add('policy', 'PASS', 'Active proxy access program matches the manifest generation')
        else:
            add('policy', 'INCONCLUSIVE', 'Legacy proxy cannot acknowledge active policy; stop, create and start once to migrate')
        # Reserved .invalid never needs DNS: only an actual CONNECT rejection passes.
        denied = next('fenced-denied-'+str(i)+'.invalid' for i in range(len(rules)+1)
                      if not allowed('fenced-denied-'+str(i)+'.invalid', rules)) if '.invalid' not in rules else None
        if denied:
            connect, code, rc, connected = curl(env, 'https://'+denied+'/')
            add('denied-connect', 'PASS' if connect == 403 else 'FAIL',
                'Proxy rejected unlisted CONNECT' if connect == 403 else 'Unlisted CONNECT was not explicitly denied')
        else: add('denied-connect', 'INCONCLUSIVE', 'Allow rules include the reserved denial-test domain')
        targets = ([target] if target else []) + ['https://'+r+'/' for r in rules if not r.startswith('.')]
        targets = list(dict.fromkeys(targets))
        for rule in rules:
            if rule.startswith('.') and not (target and allowed(urlsplit(target).hostname, [rule])):
                add('wildcard:'+rule, 'SKIP', 'Supply --url for a concrete permitted HTTPS host')
        if len(targets)>8: add('allow-coverage', 'SKIP', 'Only the first eight exact targets are sampled')
        for destination in targets[:8]:
            host = urlsplit(destination).hostname
            connect, code, rc, connected = curl(env, destination)
            if connect == 200 and rc == 0 and code:
                add('allow:'+host, 'PASS', 'HTTPS origin responded through the allowed CONNECT tunnel')
                address=public_address(env,host)
                if address is None:
                    add('direct:'+host,'INCONCLUSIVE','No public IPv4 address resolved on the proxy; bypass not established')
                    continue
                direct_connect, direct_code, direct_rc, direct_connected = curl(env, destination, proxy=False,address=address)
                # DNS/tool/TLS errors cannot establish isolation. A connection refusal/timeout
                # to the same successfully proxied target is the bounded bypass check.
                if direct_rc in (7, 28) and not direct_code and direct_connected == 0:
                    add('direct:'+host, 'PASS', 'Direct connection refused or timed out; proxy path succeeded')
                elif direct_rc == 6:
                    add('direct:'+host, 'INCONCLUSIVE', 'Direct DNS resolution failed; bypass not established')
                else:
                    add('direct:'+host, 'FAIL', 'Direct path reached the destination or failed after connection')
            else:
                add('allow:'+host, 'FAIL' if connect == 403 else 'INCONCLUSIVE',
                    'Allowed CONNECT was denied' if connect == 403 else 'No complete HTTPS origin response; connectivity is inconclusive')
                add('direct:'+host, 'SKIP', 'No reachable proxy target for comparison')
        if not targets: add('allow-coverage', 'SKIP', 'No concrete allowed HTTPS hosts to sample')
        for entry in env.manifest['egress']['tcp']:
            add('tcp:'+entry['host']+':'+str(entry['port']), 'SKIP', 'Non-HTTPS TCP application protocol is not probed')
        if go:
            endpoints = ['proxy.golang.org', 'sum.golang.org', 'storage.googleapis.com']
            if not all(allowed(h,rules) for h in endpoints):
                add('go', 'INCONCLUSIVE', 'Manifest must allow proxy.golang.org, sum.golang.org and storage.googleapis.com; no policy changed')
            else:
                script = '''export HOME=/tmp/home GOPATH=/tmp/go GOMODCACHE=/tmp/mod GOCACHE=/tmp/cache
export GOTOOLCHAIN=local GOPROXY=https://proxy.golang.org GOSUMDB=sum.golang.org
export GOPRIVATE= GONOPROXY= GONOSUMDB= GOENV=off GOWORK=off GOFLAGS=
export HTTP_PROXY=http://fenced-proxy:3128 HTTPS_PROXY=http://fenced-proxy:3128
export http_proxy=$HTTP_PROXY https_proxy=$HTTPS_PROXY NO_PROXY= no_proxy= ALL_PROXY= all_proxy=
mkdir -p "$HOME"; cd /tmp
if timeout 75 go mod download golang.org/x/text@v0.14.0 >/dev/null 2>&1; then echo PASS; else echo INCONCLUSIVE; fi'''
                result = env.ephemeral(script, network=env.resource('internal')['name'])
                add('go', 'PASS' if result.strip()=='PASS' else 'INCONCLUSIVE',
                    'Fixed public module download with disposable caches' if result.strip()=='PASS' else 'Public module download failed; no private credentials or persistent caches used')
    summary = {k:sum(c['status']==k for c in checks) for k in ('PASS','FAIL','SKIP','INCONCLUSIVE')}
    return dict(version=1, name=env.name, checks=checks, summary=summary)


def exit_code(result): return 1 if result['summary']['FAIL'] or result['summary']['INCONCLUSIVE'] else 0


def human(result):
    return '\n'.join(c['status']+' '+c['check']+': '+c['reason'] for c in result['checks'])
