---
name: openbao-connect
description: Connect to the declared OpenBao service using session variables and explicit TLS trust.
---
# Connect to OpenBao

Read BAO_ADDR from this session. With TLS, use BAO_CACERT and the read-only
BAO_TOKEN_FILE; that file variable is a Fenced convention, not a bao CLI option.
Never print credentials, trace commands, dump env, or copy tokens into the home.

```sh
# TLS readiness; verifies chain and hostname, needs no token.
curl --fail --silent --show-error --max-time 5 --cacert "$BAO_CACERT" "$BAO_ADDR/v1/sys/health"
# Authorized read-only token diagnosis, scoped to this process:
(set +x; export BAO_TOKEN="$(cat "$BAO_TOKEN_FILE")"; bao token lookup -field=policies)
```

HTTP mode remains available and supplies BAO_TOKEN; only use it when the session
explicitly declares HTTP. Do not downgrade TLS or bypass verification. No CA/server
private keys are supplied. This is disposable dev OpenBao; state is in-memory and
service restart loses secrets/auth setup. Report missing/expired trust or readiness
to the host operator; no service setup or credential discovery is authorized here.
A callback listener may advertise FENCED_SESSION_HOST with an explicit port and
must authenticate callers; all members of this environment's internal network can
reach it. The application owns that listener, not OpenBao.
