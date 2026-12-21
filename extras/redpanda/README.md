# redpanda

Manifest Fenced is the only supported environment lifecycle. Legacy Make lifecycle,
home-installation, log/client and cleanup targets fail without touching resources.
Use `fenced create/start/stop --env NAME` and `fenced service start/stop/status --env NAME SERVICE`.
Read generated connection skills in each session. No implicit default stack is selected.

## Supported Make builds/checks

- `make -f extras/redpanda/Makefile agent-redpanda-build`

Use explicit image overrides where needed; these do not provision an environment.

## Manifest environments

Enable `redpanda: {mode: managed}` under `capabilities`; packaged image/version
defaults are resolved into the manifest. Single-node Kafka-compatible broker with a private retained data volume.

To make it optional use `start: on-demand` (recommended for Cassandra). On the host:

```sh
fenced create --env E
fenced start --env E
fenced service start --env E redpanda
fenced service status --env E redpanda
fenced shell --env E --require-service redpanda
fenced service stop --env E redpanda
```

Service stop leaves sessions running. Optional service failures do not block unrelated
sessions. Environment stop stops all services; the next environment start leaves
on-demand services stopped. Internal endpoint: `redpanda:9092`. No host ports are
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

## Small-topic disk usage

Managed Redpanda sets the cluster property `segment_fallocation_step=4096` after
transport readiness. The default 32 MiB preallocation per partition wastes disk
for the many empty or small topics common in development. This reduces the
allocation step to 4 KiB; actual topic usage includes indexes and other overhead.
It does not delete topics or reclaim allocations made by existing segments.

New and existing environments receive the setting on their next `fenced start`
or `fenced service start --env E redpanda`, including repeat starts. Initialization
reads the current value, writes only when needed, and verifies read-back with
bounded retries. Failure fails the command; retrying is safe. The cluster setting
is retained with the data volume and survives service restarts.

To apply immediately to an already-running service, run on the host:

```sh
fenced service init --env E redpanda
```

Create reconciliation also initializes a service when it starts/changes it.
Unchanged-manifest `fenced create`, status, plan and session admission do not change
cluster configuration. A stopped service is not started implicitly by create.
