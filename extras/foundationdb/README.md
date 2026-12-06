# foundationdb

Manifest Fenced is the only supported environment lifecycle. Legacy Make lifecycle,
home-installation, log/client and cleanup targets fail without touching resources.
Use `fenced create/start/stop --env NAME` and `fenced service start/stop/status --env NAME SERVICE`.
Read generated connection skills in each session. No implicit default stack is selected.

## Supported Make builds/checks

- `make -f extras/foundationdb/Makefile fdb-image-build-source`
- `make -f extras/foundationdb/Makefile agent-fdb-build`

Use explicit image overrides where needed; these do not provision an environment.

## 1. Build the FoundationDB server image on macOS ARM

The upstream FoundationDB project provides Docker packaging assets. Use an even release tag.

Example:

```sh
git clone https://github.com/apple/foundationdb.git
cd foundationdb
git checkout 7.3.68
cd packaging/docker
docker build \
  --platform linux/arm64 \
  --build-arg FDB_VERSION=7.3.68 \
  --target foundationdb \
  -t foundationdb/foundationdb:7.3.68 \
  .
```

You can also use the helper target in this folder if you already have a FoundationDB source checkout:

```sh
make -f extras/foundationdb/Makefile fdb-image-build-source \
  FDB_SOURCE=/path/to/foundationdb \
  FDB_VERSION=7.3.68
```


## Managed manifest environments

The manifest lifecycle supports a single-node development database using matching
7.3.x server and agent-client images already available to Docker:

```yaml
image:
  reference: go-agent-all:latest
  tools: ["fdbcli:7.3.68", "libfdb_c:7.3.68"]
capabilities:
  foundationdb:
    mode: managed
    image: foundationdb/foundationdb:7.3.68
    version: "7.3.68"
```

Run the normal host `fenced create`, `start`, `shell`, `stop`, and `delete` commands.
Creation is stopped. Start verifies actual fdbcli and libfdb_c versions from the
agent image; the service verifies its server/CLI versions before opening data.
Readiness queries the real database from the agent's internal network. Unsupported
versions, external mode, missing metadata, changed ownership or configuration fail
closed. Version upgrades require a separate explicit database migration; changing
an image at the same version replaces only that service container (breaking consumers
require explicit `create --sessions` while started).

The server has a read-only root, no Linux capabilities, no host port, no upstream
network and one private `foundationdb-data` volume. New databases use protected
version-2 metadata with `foundationdb:4500`, a reserved cluster ID and volume UUID.
The server uses `-p auto:4500 -l 0.0.0.0:4500`, without `--ip` or a declared subnet.
The hostname cluster file and data persist across service IP changes. A first add
to an already-started environment creates only the service/data volume on the
existing network; other services and existing sessions are not restarted. Existing
sessions lack the newly added capability; use a new session to consume it.

Existing version-1 IP-based databases remain supported **unchanged**: their reserved
address/subnet, cluster ID, initialization receipt and startup command are retained
on create/start and retained recreation. Occupied legacy subnets/addresses are still
conflicts; Fenced never moves that data or rewrites its cluster file automatically.
New v2 files accept native comment headers/outer whitespace but must contain exactly
one canonical connection matching the protected identity. Missing or changed identity
never grants permission to adopt or initialize data.

First start initializes only the newly reserved volume/cluster, after recording an
initialization attempt durably, using `configure new single ssd`. Native `new`
refuses an already configured database; Fenced never falls back to `configure` or
`FORCE`. A pending first initialization can resume with the same cluster identity:
if status already shows availability, it skips initialization; otherwise only the
same guarded `new` operation may retry. This is necessary because 7.3 fdbcli's JSON
status path may time out before the database is configured. A timeout is never
readiness evidence. The first successful version-checked readiness is recorded
before any session is admitted. After that receipt exists, initialization is never
run again, even if the database becomes unavailable or loses configuration.

The volume's initial cluster file is atomically published only into an empty
reserved volume (or its own interrupted temporary-file write). A missing cluster
file beside database files is a recovery error. Repeated start never resets data.
This is a single-node development database, not a replicated production deployment.

Sessions receive `FDB_CLUSTER_FILE=/tmp/fenced-foundationdb.cluster`, written for
that session, never into a shared home. Use this environment variable; do not
replace it with a legacy `$HOME/.fdb.cluster`. Stop preserves data. Delete retains
the data volume and cluster identity; create reuses both. Removing the capability
removes its service but retains its data for re-enabling or
explicit environment purge. `delete --purge` removes the verified data volume before
retiring cluster metadata. External FoundationDB remains deferred and refused.

Legacy Make lifecycle targets refuse without touching resources; only the listed build targets remain supported.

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

First addition of a new hostname-backed database is online on the existing internal
network. Retained version-1 data keeps its legacy pin and existing safety restrictions.

### Getting hostname coordinators for disposable legacy data

There is no migration command or automatic conversion. For explicitly disposable
data, use an **owner-approved purge and recreation** to allocate a new identity.
The current `fenced delete --env E --purge` is environment-wide: it deletes all private
data, including agenthome, not just FoundationDB. Only use it when the owner approves
that entire reset and has preserved anything needed. Then create/start afresh.
If the other environment data must remain, use a new environment instead; this
change does not introduce selective database purge. A retained delete alone keeps
the old identity and therefore keeps IP coordinators. Never edit `foundationdb.json`
or cluster files to convert an existing database; native coordinator changes also
change the connection key and are outside the supported lifecycle here.
