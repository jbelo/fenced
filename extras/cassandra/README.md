# Cassandra

Agent-side usage: [`cassandra-connect` skill](skills/cassandra-connect/SKILL.md), installed by
`make install-agent-context` at `$HOME/.agents/skills/cassandra-connect/SKILL.md`.

Run Cassandra beside the agent on `go-agent-internal-net`, using the default
`cassandra:4.1.10` image. This extra manages the database lifecycle and readiness;
application schemas and seed data are managed separately.
The node uses one token, matching its fixed initial token, so recreating the
container with an existing data volume keeps a consistent token count.

## Start and check readiness

Run these commands on the Docker host, from the harness repository:

```sh
make -f extras/cassandra/Makefile cassandra-up
make -f extras/cassandra/Makefile cassandra-ready
```

Readiness uses bounded CQL probes and requires no application checkout.
The extra does not create application keyspaces, tables, or identities.

## Connect from an agent

Use `go-agent-cassandra` on port `9042` and the keyspace prepared for your
application. Agent containers already join `go-agent-internal-net`; no host port
or HTTP proxy is required. No agent image rebuild is needed.

Open a CQL shell from the host using the client included in the database image:

```sh
make -f extras/cassandra/Makefile cassandra-cqlsh
```

## Lifecycle and storage

```sh
make -f extras/cassandra/Makefile cassandra-ready
make -f extras/cassandra/Makefile cassandra-status
make -f extras/cassandra/Makefile cassandra-logs
make -f extras/cassandra/Makefile cassandra-down
```

`cassandra-up` creates or starts the named container. It does not replace an
existing container or automatically import schemas. `cassandra-down` stops it
gracefully and removes only the container. Data stays in
`go-agent-cassandra-data`, mounted at `/var/lib/cassandra`, independently of the
agent home volume. Run `down` followed by `up` to apply changed container options.

To permanently delete the database, first stop/remove the container, then:

```sh
make -f extras/cassandra/Makefile cassandra-clean-data \
  CONFIRM_DELETE=go-agent-cassandra-data
```

## Overrides

| Variable | Default |
| --- | --- |
| `CASSANDRA_VERSION` | `4.1.10` |
| `CASSANDRA_IMAGE` | `cassandra:$(CASSANDRA_VERSION)` |
| `CASSANDRA_CONTAINER` | `go-agent-cassandra` |
| `CASSANDRA_DATA_VOLUME` | `go-agent-cassandra-data` |
| `CASSANDRA_HEAP` | `1G` (both minimum and maximum JVM heap) |
| `CASSANDRA_WAIT_ATTEMPTS` | `60`, with two seconds between failed probes |
| `AGENT_INTERNAL_NETWORK` | `go-agent-internal-net` |
| `CASSANDRA_DOCKER_RUN_EXTRA` | Empty |

The JVM needs memory beyond its heap. Increase readiness attempts if your Docker
VM starts slowly. Startup inherits the image's architecture selection.

Host ports are not published by default. For a host-side client, optionally
publish CQL on loopback when creating the container:

```sh
make -f extras/cassandra/Makefile cassandra-up \
  CASSANDRA_DOCKER_RUN_EXTRA='-p 127.0.0.1:9042:9042'
```

Use different container and volume names for independent databases. Carry the
same container overrides when applying application schemas and during lifecycle
commands. The historical cluster name `public_api` is retained for compatibility
with existing data volumes; it does not imply an application dependency.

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
