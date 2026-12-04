# FoundationDB addon

Agent-side usage: [`foundationdb-connect` skill](skills/foundationdb-connect/SKILL.md), installed by
`make install-agent-context` at `$HOME/.agents/skills/foundationdb-connect/SKILL.md`.

This folder contains optional tooling for running a FoundationDB container alongside the coding harness and, when needed, building an agent image with FoundationDB client libraries.

The main harness stays generic. FoundationDB support is kept here as an opt-in addon.

## What this addon provides

- instructions for building an arm64 FoundationDB server image from upstream source
- Make targets to run FoundationDB on the harness's internal Docker network
- a helper Dockerfile for building an optional `go-agent-fdb` image with FoundationDB client libraries

## Network model

The FoundationDB container is intended to join:

- `go-agent-internal-net`

This lets agent shells reach the database by container name while keeping the database off the host network by default.

Suggested hostname from the agent shell:

```text
go-agent-fdb:4500
```

## Prerequisite

Create the main harness networks first:

```sh
make networks
```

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

## 2. Start FoundationDB on the internal agent network

```sh
make -f extras/foundationdb/Makefile fdb-up FDB_VERSION=7.3.68
```

This starts a container named:

```text
go-agent-fdb
```

with a persistent Docker volume for data, attached to `go-agent-internal-net`.

By default the container is not exposed on the host.

If you want to publish the port for local debugging, pass extra Docker flags explicitly:

```sh
make -f extras/foundationdb/Makefile fdb-up \
  FDB_VERSION=7.3.68 \
  FDB_DOCKER_RUN_EXTRA='-p 4500:4500'
```

## 3. Initialize the database (first time only)

```sh
make -f extras/foundationdb/Makefile fdb-init
```

This runs:

```sh
fdbcli --exec "configure new single memory"
```

inside the running container.

## 4. Make the cluster file available to the agent shell

The FoundationDB client tools need a cluster file. In this setup the server-side cluster file lives at `/var/fdb/fdb.cluster`. You can inspect it with:

```sh
make -f extras/foundationdb/Makefile fdb-cluster-show
```

To install that cluster file into the persistent `agenthome` volume for the agent user:

```sh
make -f extras/foundationdb/Makefile fdb-cluster-install-agenthome
```

This writes the file to:

```text
/home/agent/.fdb.cluster
```

Inside the agent shell, point `fdbcli` at it:

```sh
export FDB_CLUSTER_FILE=$HOME/.fdb.cluster
fdbcli
```

## 5. Open `fdbcli` inside the database container

```sh
make -f extras/foundationdb/Makefile fdb-cli
```

## 6. Tail database logs

```sh
make -f extras/foundationdb/Makefile fdb-logs
```

## 7. Build an agent image with FoundationDB client libraries

If your tests require FoundationDB client libraries inside the agent container, build the derived image with the desired FoundationDB version:

```sh
make -f extras/foundationdb/Makefile agent-fdb-build FDB_VERSION=7.3.68
```

The derived Dockerfile downloads the matching FoundationDB client package directly from the upstream GitHub release for that version.

This creates:

```text
go-agent-fdb
```

which extends the main `go-agent` image.

Run a shell with it:

```sh
story-shell --image go-agent-fdb
```

or, with the low-level launcher:

```sh
run-shell --image go-agent-fdb --host-root .
```

## Expected runtime wiring

- proxy: `go-agent-egress-proxy`
- database: `go-agent-fdb`
- internal network: `go-agent-internal-net`

From inside the agent shell, your tests should point at:

```text
go-agent-fdb:4500
```

## Common workflow

```sh
make networks
make -f extras/foundationdb/Makefile fdb-up FDB_VERSION=7.3.68
make -f extras/foundationdb/Makefile fdb-init
make -f extras/foundationdb/Makefile fdb-cluster-install-agenthome
make -f extras/foundationdb/Makefile agent-fdb-build FDB_VERSION=7.3.68
story-shell --image go-agent-fdb
# inside the shell:
export FDB_CLUSTER_FILE=$HOME/.fdb.cluster
fdbcli
```

## Cleanup

Stop and remove the FoundationDB container:

```sh
make -f extras/foundationdb/Makefile fdb-down
```

Remove the persistent FoundationDB data volume:

```sh
make -f extras/foundationdb/Makefile fdb-clean-data
```

## Notes

- Keep the FoundationDB server version and client library version aligned.
- `agent-fdb-build` downloads the client package from the FoundationDB GitHub release matching `FDB_VERSION`.
- This addon is intentionally separate from the main harness so non-FoundationDB users do not pay the complexity cost.
- If you do not need client libraries in the agent image, you can skip `agent-fdb-build` and just run the database container for integration tests.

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
an image at the same version replaces only the stopped service container.

The server has a read-only root, no Linux capabilities, no host port, no upstream
network and one private `foundationdb-data` volume. Its fixed internal IPv4 address,
subnet, cluster ID, volume UUID and initialization receipt are protected in the
environment's `foundationdb.json`. The cluster file and database files persist in
the private volume. New environments reserve a non-overlapping /24 in 10.246.0.0/16;
existing externally bound internal networks retain their subnet. Retained recreation
must reuse the address/subnet; occupation by an unrelated network is a conflict,
never a reason to redirect existing data. Adding this extra to a stopped base
environment replaces its implicit-IPAM network once to enable a fixed address.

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
from a stopped manifest removes its service but retains its data for re-enabling or
explicit environment purge. `delete --purge` removes the verified data volume before
retiring cluster metadata. External FoundationDB remains deferred and refused.

The legacy Make targets above remain unchanged and do not manage manifest records.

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

First addition to an auto-IPAM network requires stopped network preparation;
Fenced refuses before mutation while services or sessions run. Retained re-add and
settings edits use the existing reserved address, volume and cluster identity.
