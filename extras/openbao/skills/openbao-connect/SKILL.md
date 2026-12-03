---
name: openbao-connect
description: Connect to the declared OpenBao service using session variables.
---
# openbao-connect

Use the session's BAO_ADDR; do not overwrite it with a legacy hostname. BAO_TOKEN,
if present, is private runtime data: never echo it, dump env, or commit it.
Read-only probe (200, 429, 472, 473 indicate a responding configured service):
```sh
test -n "$BAO_ADDR"
curl --max-time 5 -s -o /tmp/fenced-bao-health.json -w '%{{http_code}}\n' "$BAO_ADDR/v1/sys/health"
```
Use `bao status` for operator-authorized diagnosis. Keep TLS verification enabled.
No separate TLS service is implied. If unavailable, ask the host operator to start
or repair the declared service; do not provision it or initialize secrets yourself.
