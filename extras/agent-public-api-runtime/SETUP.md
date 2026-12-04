# Local Public API setup

Build on the host; run in the agent container. Host prerequisites: Java 25 JDK,
Clojure CLI, Git, Make, OpenSSL, and configured Maven/Git dependency access.

## 1. Prepare Cassandra

Declare an optional schema bundle on the managed service:

```yaml
capabilities:
  cassandra:
    mode: managed
    init:
      schema: public-api # or idstore
      source: /absolute/protected/schema-bundle
```

The source directory directly contains `idstore.cql`; `public-api` additionally
requires `dnsstore.cql`, `jobstore.cql`, `quotastore.cql`, `resourcelockstore.cql`,
`resourcelockstore-v2.cql`, `bucketstore.cql`, `inventorystore.cql`, `eventstore.cql`
and `authstore.cql`, in that order. Export the desired revision's `doc/*.cql` files
there yourself. Fenced never finds an application checkout implicitly. The source
must be operator-owned, without symlinks or agent-writable overlap (64 KiB/file,
128 KiB total). `fenced create --env E` validates and snapshots it into protected
state. `fenced start --env E` initializes after Cassandra readiness; on-demand
services initialize on explicit `fenced service start cassandra --env E`.

The supported additive subset is CREATE KEYSPACE, CREATE TABLE, named CREATE INDEX
and USE, with lower-case unquoted or double-quoted identifiers. Quoted names preserve
case, whitespace and escaped double quotes in statements and schema comparisons;
reserved words such as `"token"` must remain quoted. Tables support composite keys,
collection types and CLUSTERING ORDER. Other table options, UDT declarations,
arbitrary ALTER/DML, DROP and TRUNCATE refuse before execution. CREATE statements
are normalized to IF NOT EXISTS (including bucketstore). Existing replication,
columns, keys, types and indexes must match; this is not a migration engine.

A receipt binds the bundle hash to the private data volume. Partial failures are
retryable with `fenced service init cassandra --env E`; repeat runs verify schema
without replaying DDL. Adding init to a running service prepares its snapshot but
requires this explicit command. Agent sessions never initialize. A different hash
once initialization began refuses, including comment-only source changes. Removing
the option does not drop data or clear the receipt; purge clears both. No automatic
reset or schema migration is performed. Keep the protected source available for
future create operations; start/retry use the snapshot.

## 2. Use supplied credentials and seed only when authorized

Identity/database provisioning is a separate host-side action, not a consequence
of copying credentials or launching Public API. Use the developer-supplied
`EXO_KEY`, `EXO_SECRET`, `EXO_ORG_ID`, and `ZONE`; do not generate replacement keys.
Read `.local/credentials.env` only after inspecting its assignment-only shell
format. Parse supplied EDN as data and document its actual field mapping instead
of sourcing it. Keep generated runtime files under `<checkout>/.local/`, ignored
by Git, preserve existing files, and set credential files to mode `0600` (use
`umask 077` before creation and shell-safe quoting for env assignments).

For explicitly requested identity seeding:

1. Resolve Cassandra from Public API's effective configuration, including nested
   dependencies. Through both setup and application connection paths query
   `SELECT host_id FROM system.local;`. Host IDs identify nodes: check cluster
   membership, keyspaces, and contact points before treating a mismatch as a
   different cluster.
2. Inspect the selected checkout's README, idstore schema, and identity/policy
   fixtures. Check for an existing `idstore.access_key` row for the supplied key
   without displaying its secret. Verify organization, policy, and suspension.
3. Prepare the record using the supplied key, secret, organization UUID, and
   developer-supplied organization metadata. The current README documents
   `access_key`, `secret_key`, `organization_id`, `organization`,
   `organization_longid`, `cloudstack_user_id`, `policy`, `is_root`, and
   `suspended`. Preserve the repository-supported policy representation; do not
   invent a permissive policy or assume every scenario works with `policy: null`.
4. On the host, use the repository's supported seeding tooling or `cqlsh` against
   the verified local Cassandra, with `INSERT INTO idstore.access_key JSON ...
   IF NOT EXISTS`. Serialize JSON and escape CQL literals correctly; do not
   interpolate unescaped credentials into shell/CQL text. Keep any prepared
   input under `.local/` with mode `0600`, and do not log secrets. Existing-row
   changes need separate authorization; an ignored insert does not align a
   mismatched secret. Additional IAM fixtures may require organization/role rows.
5. Verify a signed read-only request with the supplied credentials. Report a
   mismatch rather than silently replacing the identity or changing policy.

## 3. Create certificates and build

From the Public API checkout:

```sh
cd "$PUBLIC_API_SOURCE"
umask 077
make prepare-tls
make build
```

`prepare-tls` **overwrites existing local certificates and keys** under
`modules/backend/config/tls/`. Keep private keys untracked.
The build produces `modules/backend/target/public-api.jar`.

## 4. Configure local services

Prepare `.local/config.edn` using the checkout's full application configuration,
preserving its Aero includes and references. Set:

- `[:cassandra :contact-points]` to `["cassandra"]`.
- `[:client :kms :server]` to `the address of your native session KMS process`.
- TLS paths to `config/tls/ca.pem`, `config/tls/cert.pem`, and `config/tls/key.pk8`.
- Other required clients to local services/test doubles; remove remote defaults
  through the application's supported configuration.

Apply Cassandra/KMS settings directly in the chosen config: the stock `dev`
profile does not take them from `CASSANDRA_URL`/`KMS_URL`.
See the [KMS guide](../kms/README.md) to prepare KMS and FoundationDB.
The complete runtime config remains application-specific.

## 5. Run and check

Launch from the host:

```sh
fenced shell --env E
```

Inside the agent, ask it to use the `public-api-run` skill, or run:

```sh
cd /workspace/public-api/modules/backend
source ../../.local/credentials.env
java -jar target/public-api.jar --file ../../.local/config.edn --profile dev
```

From another pane:

```sh
curl --noproxy '*' --fail http://localhost:8040/v2/ping
```

Use the saved `EXO_KEY`/`EXO_SECRET` for signed requests to the local API.
Verify the operation under test as well as the ping. Stop Public API before
rebuilding its JAR, then restart it.
