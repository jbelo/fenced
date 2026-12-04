# cassandra

Manifest Fenced is the only supported environment lifecycle. Legacy Make lifecycle,
home-installation, log/client and cleanup targets fail without touching resources.
Use `fenced create/start/stop --env NAME` and `fenced service start/stop/status --env NAME SERVICE`.
Read generated connection skills in each session. No implicit default stack is selected.

## Manifest environments

Enable `cassandra: {mode: managed}` under `capabilities`; packaged image/version
defaults are resolved into the manifest. Single-node Cassandra with private retained data. Configuration/logs use tmpfs; JVM native extraction uses the private data volume, preserving read-only root and noexec tmpfs.

To make it optional use `start: on-demand` (recommended for Cassandra). On the host:

```sh
fenced create --env E
fenced start --env E
fenced service start --env E cassandra
fenced service status --env E cassandra
fenced shell --env E --require-service cassandra
fenced service stop --env E cassandra
```

Service stop leaves sessions running. Optional service failures do not block unrelated
sessions. Environment stop stops all services; the next environment start leaves
on-demand services stopped. Internal endpoint: `cassandra:9042`. No host ports are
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

## Optional initialization

`capabilities.cassandra.init` selects a protected Public API schema snapshot. See
[the host setup contract](../agent-public-api-runtime/SETUP.md). Without this option,
Cassandra starts empty and Fenced never initializes application schemas.
