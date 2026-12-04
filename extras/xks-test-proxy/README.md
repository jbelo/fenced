# xks-test-proxy

Manifest Fenced is the only supported environment lifecycle. Legacy Make lifecycle,
home-installation, log/client and cleanup targets fail without touching resources.
Use `fenced create/start/stop --env NAME` and `fenced service start/stop/status --env NAME SERVICE`.
Read generated connection skills in each session. No implicit default stack is selected.

## Supported Make builds/checks

- `make -f extras/xks-test-proxy/Makefile xks-test-proxy-build`
- `make -f extras/xks-test-proxy/Makefile xks-test-proxy-check`

Use explicit image overrides where needed; these do not provision an environment.

The retained build/check use the runtime image only, without an SSH layer, keys or legacy TLS-directory prerequisites. Manifest lifecycle generates per-environment TLS and data.

## Manifest environments

Enable `xks-test-proxy: {mode: managed}` under `capabilities`; packaged image/version
defaults are resolved into the manifest. TLS/SigV4 test fixture. The hook generates per-environment test TLS, passes only the public CA into sessions as `$XKS_CA_FILE`, and preserves SoftHSM fixture tokens. SSH is excluded. No registry login; the configured image must already exist locally.

To make it optional use `start: on-demand` (recommended for Cassandra). On the host:

```sh
fenced create --env E
fenced start --env E
fenced service start --env E xks-test-proxy
fenced service status --env E xks-test-proxy
fenced shell --env E --require-service xks-test-proxy
fenced service stop --env E xks-test-proxy
```

Service stop leaves sessions running. Optional service failures do not block unrelated
sessions. Environment stop stops all services; the next environment start leaves
on-demand services stopped. Internal endpoint: `xks-proxy.test:19443`. No host ports are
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

### Manifest reconciliation

Host `fenced plan` reports service actions and session cohorts. `fenced create`
reconciles this managed service without restarting unrelated services. Unknown
configuration compatibility is breaking for sessions granted the capability:
exit those sessions or explicitly use `create --sessions` to stop only that cohort.
Start-policy changes do not replace the container. Removal retains private data
and identity until purge; re-add keeps existing version/migration restrictions.
