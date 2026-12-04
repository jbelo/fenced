# openbao

Manifest Fenced is the only supported environment lifecycle. Legacy Make lifecycle,
home-installation, log/client and cleanup targets fail without touching resources.
Use `fenced create/start/stop --env NAME` and `fenced service start/stop/status --env NAME SERVICE`.
Read generated connection skills in each session. No implicit default stack is selected.

## Supported Make builds/checks

- `make -f extras/openbao/Makefile agent-openbao-build`

Use explicit image overrides where needed; these do not provision an environment.

## Manifest environments

Enable `openbao: {mode: managed}` under `capabilities`; packaged image/version
defaults are resolved into the manifest. HTTP dev mode; token `local-openbao-dev-only` is a public test fixture. No persistent data.

To make it optional use `start: on-demand` (recommended for Cassandra). On the host:

```sh
fenced create --env E
fenced start --env E
fenced service start --env E openbao
fenced service status --env E openbao
fenced shell --env E --require-service openbao
fenced service stop --env E openbao
```

Service stop leaves sessions running. Optional service failures do not block unrelated
sessions. Environment stop stops all services; the next environment start leaves
on-demand services stopped. Internal endpoint: `openbao:8200`. No host ports are
published; no upstream network, added capabilities or writable root filesystem.
Delete retains private data; `delete --purge` removes it. Recreate reuses retained
data. Version changes of persistent services require explicit migration. Existing
Make targets above remain the legacy workflow; do not mix them with these resources.

## Generated manifest guidance

The adjacent guidance descriptor selects `agent-context.md` and the declared
`skills/` directories for new manifest sessions. Service capabilities select these
automatically; tooling-only extras require `guidance.extras`. The session's
`/context/fenced/AGENTS.md` lists exactly what was selected. Legacy home copies are
shadowed read-only, not rewritten. Session variables take precedence over legacy
endpoint examples. These documents do not prove a service is currently available.

## Manifest TLS mode

Declare `openbao: {mode: managed, tls: true}`. HTTP remains the default; mode changes
recreate only the disposable OpenBao container. Existing sessions granted OpenBao
refuse the change until they exit or the host runs `fenced create --sessions`; that
flag stops only the breaking consumer cohort. Other services and sessions continue.
TLS uses https://openbao:8443, per-environment CA (10 years), server certificate
(730 days), random dev token and KV v2 at secret/. Protected host state keeps keys;
only read-only CA/token files under /run/fenced/openbao reach sessions through
BAO_CACERT/BAO_TOKEN_FILE. No token values in Docker config or generated guidance.
`create` renews a leaf with fewer than 30 days left, keeping CA/token and restarting
only OpenBao if running; environment and sessions continue. Interrupted renewal is
retried with create. Start refuses expired certificates. Expired CA requires explicit
fixture recreation, never silent trust replacement. Retained delete keeps material;
purge removes it. Renewal/restart loses OpenBao's in-memory test data/auth setup.
Callbacks use the generic FENCED_SESSION_HOST alias, no host port or bridge.
