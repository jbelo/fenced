# Fenced host specification

The [manifest model](#manifest-and-environment-model-version-1) below is the
authoritative new model. The portable profile sections describe the unchanged
legacy runtime, not an alternative manifest schema.

## Legacy portable host setup

Fenced should provide the same Docker-based agent environment on a Mac or Linux
VM, with reproducible host tools and repeatable setup that preserves existing
work. Nix selects host tools; Docker isolates agents.

This specification guides the portable setup implementation. Baseline readiness
checks and Ubuntu bootstrap are described in [host preparation](README.md).
Profile loading and base initialization are implemented; story-setup is the first
selected host capability. Other extra lifecycle adapters remain planned.
For the development shell, see [Nix host tools](NIX.md).

## Where Fenced runs

| Host | Runtime | Purpose |
| --- | --- | --- |
| macOS/ARM64 | Existing Colima | Preserve the current local workflow |
| Ubuntu 26.04 LTS/ARM64 | Docker Engine in a separate local VM | Test Linux setup and behavior on the Mac |
| Ubuntu 26.04 LTS/AMD64 | Docker Engine in a remote VM | Validate native AMD64 operation |

On either Linux VM, connect over SSH and run Fenced inside the guest. Its
workspace, Git credentials, tmux sessions and Docker storage belong to that VM.
The local test VM must be separate from the existing Colima harness.

Bind mounts require paths available to the Docker daemon. Portable setup must
accept only a local Unix-socket endpoint, reject conflicting Docker context/host
settings, and check host, daemon and image architectures. It must not assume Mac
paths exist on a remote daemon or force AMD64 images on ARM64 hosts.

These are implementation targets, not claims of completed validation. Other
platforms, rootless Docker, VM creation and fleet management are outside this
milestone. ARM64 Linux tests do not replace native AMD64 validation.

## What each part owns

| Part | Responsibilities |
| --- | --- |
| Host operator | OS and Nix installation, Docker access, credentials, migrations and cleanup |
| Nix host shell | Host tools and launchers; no service startup or global tool replacement |
| Fenced host setup | Workspace mounts, images, networks, proxy, persistent volumes and managed context files |
| Host story setup | Git authentication, worktree creation, host tmux windows and request/result receipts |
| Agent harness | Container toolchains, interactive shell/tmux, and work inside explicitly writable paths |
| Extras | Their artifacts, service configuration, lifecycle and usage documentation under `extras/` |

Keep existing launcher defaults, CLI/environment precedence and `make install`
working. Preserve numeric UID/GID handling, relative Git worktree access and the
host story-setup handoff. Keep application `.local/host` and `.local/harness`
settings separate; provisioning must not rewrite either environment.

Agents retain a read-only root filesystem, dropped capabilities,
no-new-privileges, explicit writable mounts and proxy-controlled egress. They
receive neither the Docker socket nor host provider credentials. Credentials,
mutable workspaces and runtime profiles stay outside images and the Nix store.
The Nix shell itself retains the operator's host access.

## Setup inputs

Portable commands take an explicit, nonsecret JSON profile. Version 1 contains:

| Fields | Meaning |
| --- | --- |
| `version`, `platform` | Integer `1`; `macos-arm64`, `ubuntu-26.04-arm64` or `ubuntu-26.04-amd64` |
| `runtime.context` | Docker context resolving to a local socket and matching daemon architecture |
| `workspace.root`, `workspace.writable` | Existing root and explicitly writable subdirectories |
| `image.reference` | Agent image tag or digest; verify architecture and report its resolved ID |
| `state.agenthome`, `state.gomodcache` | Distinct named volumes for persistent agent state and Go modules |
| `network.internal`, `network.upstream` | Distinct internal-only agent and proxy upstream networks |
| `proxy.image`, `proxy.container` | Architecture-matched proxy image and container name; derive its URL using port 3128 |
| `extras` | Unique identifiers of explicitly selected extras |
| `services` | Optional extra-owned service configuration; required exactly for selected service extras |

The base fields are required; `services` is optional unless a service extra is
selected. Service profiles also require an explicit private IPv4 `network.subnet`.
Resolve a relative workspace root against the profile's
location and writable paths against that root. Canonicalize paths and reject
symlink escapes. Whole-workspace writes require a separate explicit action.

Validate the entire profile before mutation: reject unknown or duplicate fields,
invalid types, unsupported versions/platforms and inconsistent settings. Profiles
are data, never executable shell code. They contain no credentials, arbitrary
Docker arguments or embedded service configuration.

Profile values control the portable commands; do not auto-discover profiles or
merge conflicting environment overrides. Derive UID/GID from the operator.
Pass the chosen image explicitly to meta-shell and require its writable `stories`
directory. Missing images or extras must produce a clear error, not a fallback.
Legacy direct launcher behavior remains unchanged.

## Setup and repeated runs

The setup path has three stages:

1. **Check readiness.** Inspect tools, platform, runtime, images, workspace access,
   resource configuration and storage. Report missing prerequisites with nonzero
   status. Do not pull images, start containers, change files or enroll credentials.
2. **Show the plan.** Identify missing resources, conflicts and required changes
   before applying them. Keep privileged bootstrap and credential enrollment separate.
3. **Apply and record.** Recheck assumptions, create only selected missing resources,
   and record completed steps in a host-side receipt so interrupted work can resume.

Repeated initialization must preserve repositories, credentials, caches, service
data and agent-authored changes. Verify ownership and configuration before reusing
resources; matching names alone do not establish ownership.

Set ownership only on newly created empty volumes. Seed missing managed files;
update an existing file only if its hash matches the last installed version.
Report user-modified files as conflicts. Preserve tmux configuration and installed
home programs, including Pi. Do not restart a running proxy, recreate networks,
rotate credentials or delete existing state during ordinary initialization.
Migrations and destructive cleanup are separate explicit operations.

Reuse Make targets selectively: `init-volumes` recursively changes ownership and
refreshes context; `egress-init` recreates the proxy; `egress-verify` calls
`egress-init`. They cannot serve as read-only checks or unconditional repeat-init
steps. Preserve their legacy behavior while adding portable orchestration.

## Artifacts and validation

Every selected image or binary must be obtainable on a fresh host from documented
inputs, with its architecture, source revision and digest/checksum recorded.
A local image cache is insufficient, even for another ARM64 machine. Gateway
artifacts come through the existing gateway exchange; extra-specific build and
acquisition instructions stay under `extras/`. Private templates require separate
operator enrollment.

Validate the local ARM64 Linux VM first, then the remote AMD64 VM, and retain Mac
regression coverage. Use separate test images, volumes, networks, workspaces and
launcher installation paths. Completion requires evidence that:

- The locked host shell runs natively on all three targets and reports tool paths
  and versions; exiting preserves the caller's environment.
- Fresh setup reaches meta-shell and completes the host Git/tmux handoff.
- Invalid profiles and incompatible resources fail before mutation.
- Allowed writes and proxy traffic succeed; other writes, direct/provider egress,
  host credentials and Docker socket access remain restricted.
- Repeated init and container recreation preserve data, permissions and user edits.
- The existing Mac workflow still works, and cleanup removes only test-owned resources.

Record actual revisions, results and limitations for each platform. Argument
checks, cross-compilation and emulation do not establish native runtime behavior.

## Target revision — 2026-11-12

Owner selected Ubuntu 26.04 for Linux validation. Ubuntu 24.04 profile/bootstrap
compatibility remains for existing installations. Earlier ARM64 evidence used
24.04 and does not validate 26.04. Local ARM64 and Mac rechecks are explicitly
deferred while remote AMD64 validation proceeds.

## Service lifecycle

The gateway adapter validates its own enrollment under extras/agent-gateway.
The host manages receipt-owned containers with explicit `init`, `start`, `stop`
and launch readiness checks. Repeated init preserves running service identity;
explicitly stopped profiles require start. Stop retains resources and agent
sessions. Failed service readiness leaves initialization incomplete. Interrupted
initialization/start/stop is resumable; unowned resources and changed enrollment
require explicit operator action. Credential contents never enter plans, receipts,
agent homes or images. See the gateway README for exact runtime-file permissions
and migration limits. This does not imply readiness adapters for other services.

The gateway credential adapter now references a dedicated, externally staged
Docker volume. Maintained gateway tools own staging and rotation; the host lifecycle
never creates or deletes credential volumes. Host sources retain operator ownership.
Read-only helper probes verify gateway UID access, and the service mounts the
volume read-only. Receipts bind volume identity, not token contents; explicit
stop/stage/check/start activates rotation without automatic restarts. Direct-host
credential mounts require migration to a fresh volume-backed profile.


### Explicit service-file refresh

`refresh-service --service NAME --apply` accepts changed identities/checksums of
existing non-secret files for one service only. The profile, operator, daemon,
images, mounts, networks and external credential volume identity must match the
receipt. It verifies existing ownership before replacement, retains infrastructure
labels, records a service-specific configuration label and journals interruptions.
Ordinary lifecycle calls reject incomplete refreshes. Retrying the same refresh
resumes it; unrelated resources and active agent sessions are preserved.

## Manifest and environment model (version 1)

Implemented by `host/lib/fenced_model.py` and the additive `fenced model
validate|plan` interface. This model supersedes earlier manifest proposals;
legacy JSON profile commands above retain their existing behavior. No implicit
profile conversion, lifecycle operation, manifest generation or deployment occurs.
`fenced plan`, `init`, `start`, `stop`, `meta`, `story` and `shell` are unchanged.

### Vocabulary, identity and selection

A **manifest** declares desired setup. An **environment** is its realization;
**environment state** records observed resources and lifecycle state. A **session**
is a workspace- or story-scoped agent container. A **capability** is user-selected
functionality; “extra” remains internal packaging. There is no reusable instance
parameter: one named manifest identifies one environment.

Store manifests at `~/.config/fenced/environments/<name>.yaml`. The basename is
the environment name; no `name` field exists. Names are 1–48 lowercase ASCII
letters, digits or hyphens, starting with a letter or digit. Selection is:

1. `--env NAME`;
2. `FENCED_ENV`;
3. the sole `.yaml` manifest in that directory;
4. otherwise an error listing available names.

`--manifest PATH` overrides discovery and `FENCED_ENV`; combining it with `--env`
is an error. Relative explicit paths resolve from the caller's directory. There
is no cwd or ancestor discovery and no fallback when an explicit selection fails.
Alternative paths with the same basename refer to the same identity, not clones.
Changing a filename means a new environment and does not transfer resource ownership.

The lifecycle implementation must allocate a UUID once, under a lock, on explicit
create, storing it in a protected host state record. Repeated create uses that
recorded UUID, including after retained-data deletion. Planning never allocates
or persists an ID. Names are deterministic readability aids, independent of UUID:
`fenced-<name-prefix>-<role-prefix>-<20-hex-SHA256>`. The digest covers the full
name, role and optional session UUID as a JSON tuple. Prefixes are at most 16
characters each; names fit 63 characters. Resource roles distinguish namespaces,
including pooled volumes. All derived names must be collision-checked. Session
names include a fresh canonical UUID supplied by the caller; session containers
must additionally carry environment and session UUID labels. Concurrent sessions
need distinct UUIDs, even when their story path is the same.

### Trust boundary and schema

Manifests are host policy, never agent-writable. The loader rejects symlink path
components, multiple hard links, non-regular files, wrong operator ownership,
group/world-writable files and untrusted writable ancestors. Root-owned sticky
ancestors are allowed (for protected temporary test directories). It rejects a
manifest anywhere in its declared workspace, including currently read-only areas,
and in the workspaces of **every** `.yaml` manifest in
`~/.config/fenced/environments`, even for an explicit `--manifest` elsewhere.
The loader collects lexical and canonical workspace roots, then checks every
registered manifest and the selected manifest against the combined boundaries.
Malformed workspace declarations, unsafe registered manifests and unreadable
inventory directories fail closed. Boundary errors identify the offending manifest
path without echoing its YAML contents. Roots need not still exist to remain protected.
Additional `--agent-writable ABSOLUTE_PATH` arguments extend this default inventory;
they do not replace it. The previous workspace in a supplied state record is also
protected. Filesystem permission bits alone cannot prove an agent with the operator's
UID lacks write access. The host caller must supply unregistered/historical mounts
not represented by these manifests or the state record, and keep the manifest
inventory host-controlled. A manifest cannot certify its own external write boundary.

State, pool registry and observation files receive the same protection checks. Lifecycle must
recheck paths, ownership, mounts and inputs immediately before mutation under its
own lock; an offline plan is neither authorization nor protection from TOCTOU races.
Credentials, Docker arguments, arbitrary environment variables and embedded service
configuration have no fields in this schema. Endpoint userinfo, queries and paths
are rejected. Unknown/duplicate keys, aliases, executable YAML tags, multiple YAML
documents, invalid scalar types and files over 1 MiB are rejected. Do not put secret
values even in otherwise non-secret fields. Parser diagnostics never echo YAML text.

All top-level fields are required:

| Field | Contract |
| --- | --- |
| `version` | Integer `1`, not boolean |
| `runtime.context` | Explicit local Docker context name; change breaks identity |
| `workspace.root` | Existing directory, relative to manifest or absolute |
| `workspace.writable` | List of existing subdirectories, relative to root or absolute; canonical escapes and whole-root writes rejected; empty is allowed |
| `image.reference` | Agent image tag/digest; images are always shared |
| `image.tools` | Unique tool declarations; required capability tools must be present |
| `storage.agenthome`, `storage.gomodcache` | `private` or `shared:<pool-name>` |
| `egress` | Required restrictive baseline, described below |
| `capabilities` | Mapping of supported capability IDs to mode/configuration; empty is allowed |

Workspace normalization returns absolute root and sorted relative writable paths.
Separate resource identities do not isolate source checkouts: concurrent independent
work should use separate checkouts/worktrees and explicit write boundaries. Session
launch must preserve the existing workspace/story access restrictions and must not
turn this model's broader desired write set into automatic story-wide access.

### Capability composition and networking

Egress cannot be omitted, disabled or open. `egress: {mode: none}` grants no external
egress, and rejects every external capability, including gateway. `proxy` requires
`image`, `allow` (unique lowercase hostname/domain rules) and
`tcp` (unique `{host, port}` destinations with integer ports 1–65535). Empty lists
are valid. No wildcards or arbitrary forwarding arguments exist. These declarations
are desired restrictions; lifecycle must generate/enforce proxy policy and explicit
TCP forwarding and verify it before declaring readiness. Internal network isolation
remains mandatory. Proxy mode derives internal/upstream networks and proxy container;
none derives only the internal network. No host gateway bridge is part of this model.

An allow rule without a leading dot matches exactly that hostname. A rule such as
`.anthropic.com` matches the apex `anthropic.com` and its subdomains on a DNS-label
boundary, never `notanthropic.com` or `anthropic.com.evil.example`. This is the
leading-dot `dstdomain` form used by the checked-in Squid configuration. Both exact and suffix
rules require at least two valid DNS labels and an alphabetic TLD of 2–63 letters.
Bare TLDs/single-label hosts, IP literals, wildcard/regex syntax, URLs and uppercase
are rejected. This lexical check is not a
public-suffix database: operators must scope suffixes to domains they intend to
trust, not multi-label public suffixes such as `.co.uk`.

Examples mirror the current Squid domains for Anthropic/Claude, OpenAI/ChatGPT,
npm, Pi and Sentry, plus exact Go hosts `proxy.golang.org`, `sum.golang.org` and
`storage.googleapis.com` for module ZIP redirects. Suffix grants include all
subdomains; trim providers you do not use. CONNECT hostname filtering cannot
restrict Google storage to a particular bucket or URL path. These declarations
are realistic policy examples, not live connectivity verification.

Descriptors in `extras/*/model-capability.json` declare supported modes, data and
agent tool requirements. Nix installs them generically. Implemented descriptors:

| Capability | Modes and required configuration | Agent requirements |
| --- | --- | --- |
| `gateway` | `external`, `endpoint` | `agentctl` |
| `foundationdb` | `managed` + `image` + quoted `version`, or `external` + `endpoint` + quoted `version` | `fdbcli:<version>`, `libfdb_c:<version>` |

Endpoints use `http`, `https` or `tcp`, explicit host and port, without credentials,
path (except `/`), query or fragment. A service declaration never substitutes for
agent tooling. Tool lists are declarations, not proof: lifecycle must resolve image
IDs, check architecture and probe tool/library versions and service compatibility.
FoundationDB version alignment is explicit; image tags alone are not evidence.
External endpoints are references, not permission to attach another environment's
network, open direct provider egress or mutate external services. Lifecycle must
explicitly arrange and validate routing or authorized attachment of each external
service to each environment's internal network under its egress policy. The current
gateway sits on one fixed internal network; an endpoint string does not make it
reachable from newly derived per-environment networks. This is a lifecycle integration
requirement, not an implicit shared-network grant. Proxy mode is necessary for
external capabilities but does not by itself prove routing or readiness.

Gateway is opt-in here and must be included in the future `init` default manifest.
Managed gateway is rejected with guidance; the old profile gateway adapter still
works under the legacy runtime. External references add no managed containers or
data volumes. Managed FoundationDB derives a container and private data volume,
with dependencies on that volume and the internal network. Resource arrays are
in dependency order; session requirements depend on all desired resources and
external service readiness. Other capabilities fail explicitly until described.

### Ownership, pools and retained data

Containers, networks and writable volumes are private by default. Services and
networks cannot be shared; use external capability references. Images are shared.
Home and cache pooling requires `shared:<name>`. Home sharing also shares credentials
inside that home; it is never automatic. Pool names derive separate volume roles
(`pool-agenthome`, `pool-gomodcache`); different environments explicitly selecting
the same role/pool resolve the same volume name. Pools have independent UUIDs and
managed records. An environment only references them and must never delete them,
even during environment purge. Pool creation/retirement is separate explicit work.

State record schema (offline input via `--record`): `version: 1`, `name`,
`environment_id` (canonical UUID), `manifest` (normalized previous manifest),
`resources` (private resource list), optional `pools` (unique pool-name references,
for example `[company]`; never UUIDs or pool resource records). Every resource
entry has `role`, `kind` (`network`, `container`, `volume`), `name`, `owner`
(`environment` in environment records) and stable observed `id`. Volume IDs must represent
creation identity, not just their reusable Docker name (e.g. a lifecycle-managed
creation UUID bound to the record). Records retain removed data resources.

Independent pool records are read from `~/.local/state/fenced/pools/<name>.json`
(or an explicit `--pool-directory`). Each record contains `version: 1`, `name`,
`pool_id` (canonical UUID), `runtime: {context: ...}` and `resources`. Pool resources
use the same resource fields, but require `owner: pool:<name>`, `kind: volume`,
and role `pool-agenthome` or `pool-gomodcache`. Names must match the deterministic
pool/role naming rule; IDs identify physical volumes. The registry's runtime must
match the consuming environment. The pool's owner provisions and maintains these
protected records separately from any environment.

The planner loads records for selected pools and recorded pool references. A new
environment with no state record can reuse an observed pool when the registry's
UUID, physical ID, role, owner, name and labels match. Environment records cannot
supply substitute pool ownership. Missing/mismatched pool records or missing
registered volumes produce pool-owner repair conflicts, never environment adoption
or purge advice. Shared volumes never enter environment `retained` or
`removed_resources` lists. Their existence alone does not make a new environment
created or retained: its private resources remain absent.

Observation schema (`--observed`): `version: 1`, `runtime: {context: ...}`,
`complete: true`, and `resources`. Entries contain the record fields plus `labels`
and `status`. Labels are `{environment_id: UUID, role: ROLE}` for environment-owned
resources, or `{pool_id: UUID, role: ROLE}` for pools. The future Docker adapter maps
these logical keys to namespaced Docker labels. Status is `created`, `running`,
`stopped` or (volumes only) `retained`. The inventory must include every desired
name, recorded resource, session and resource labelled for the environment; omit
only resources confirmed absent. Failed or incomplete inspection is never absence.

Matching names are insufficient: record identity, physical resource ID, kind,
role, owner and labels must all match. Unexpected environment-labelled resources,
foreign ownership or missing records produce conflicts, including removed resources.
Orphan private retained volumes require an explicit lifecycle `--adopt-retained` or purge
assessment; these are diagnostic suggestions, not implemented planner flags or
permission to act. Adoption must establish a verified new record after inspecting
identity/data; it must not trust a name. Changed IDs require operator resolution.

Future `delete` stops/removes owned containers and networks but retains private
volumes and the UUID record as `retained`. Recreate of the same name reuses retained
volumes only with matching record and labels. `delete --purge` removes all private
owned resources and retires their record; it preserves external services and pools.
A new UUID after purge does not authorize adopting anything left over. These are
model semantics only; this task executes none of them.

### State, changes and interfaces

The manifest is desired state; record and observation snapshots describe observed
state independently. No snapshot yields `unknown` (a planning knowledge marker,
not a persisted lifecycle state). Complete absence yields `absent`; only remaining
volumes explicitly marked retained yields `retained`; missing expected resources or mixed container statuses
or ownership conflicts yield `partial`. A complete set with no containers or all
created containers yields `created`; all running/stopped containers yields
`running`/`stopped`. Lifecycle must separately assess readiness and active sessions;
these aggregate resource states do not establish readiness or successful transitions.

Changes to egress, workspace writes, agent image or capabilities are in-place
proposals for new sessions/restarted services. Removing a capability explicitly
retains its data. Workspace root, runtime context, storage sharing/pool changes and managed/external
capability mode changes require a new environment. The planner reports this rather
than migrating anything. In-place classification is not permission for an executor
to skip safety checks, readiness, session handling or data migration safeguards.

Public Python interfaces:

- `select(env, manifest, directory, environ)` resolves selection only.
- `workspace_boundaries(directory, writable, selected)` inventories all registered
  workspaces plus the selected manifest and additional mount boundaries.
- `load_manifest(filename, writable, directory, descriptors)` returns validated
  normalized desired config with automatic workspace-inventory protection.
- `load_pool_registry(names, writable, directory)` reads protected independent pool
  records; missing records are omitted for the planner to report as conflicts.
- `desired(name, manifest, descriptors)` returns ordered resources with `depends_on`, ownership
  and persistence attributes. It does not invoke resource adapters.
- `resource_name(name, role, session)` derives resource/session names.
- `changes(before, after)` classifies normalized snapshots.
- `plan(name, manifest, record, observations, session, pool_registry, descriptors)` validates offline identity
  evidence and returns JSON-compatible resources, conflicts, changes, retained and
  removed resources, pool and agent requirements, external references and session
  dependencies. Inputs must have passed schema validation; CLI validates snapshots without
  requiring historical workspace directories to still exist. The optional descriptor
  mapping is used consistently for resource dependencies and agent requirements,
  without catalog reads when supplied. `pool_registry` maps pool names to records.

Both CLI actions validate and emit the same full inspection JSON. Exit 0 means the
model has no ownership conflicts or identity-breaking change; **2** means invalid
input (diagnostic on stderr, no JSON); **3** means a valid plan with conflicts or a
required new identity (full JSON on stdout). Every plan has `executable: false`. A successful
plan is not runtime validation. `--apply` and lifecycle operations are unsupported.
Read-only commands do not create files, contact Docker, probe images, start helpers
or allocate UUIDs. YAML uses PyYAML in the locked Nix host shell.

Examples: [Fenced development](examples/environments/fenced-dev.yaml) and
[company services](examples/environments/company-services.yaml). Copy to protected
host storage and replace workspace/image/endpoint values with local choices before
validation; do not run these example paths as live configuration. Their filenames
produce independent private resources; the company cache is deliberately pooled
and requires a separately provisioned company pool registry record before its
plan can succeed without conflicts.

### Delivery boundaries

The existing **manifest/environment lifecycle ticket** consumes these interfaces
for manifest generation, local socket/architecture checks, protected state storage,
locking, complete Docker observations, UUID/label mapping, image and tool probes,
network-policy enforcement, external readiness, transitions and session CLI changes.
It owns compatibility and explicit migration from JSON profiles/receipts. It must
revalidate complete observations before adoption, reuse, deletion or purge. No legacy
receipt is silently accepted as a version 1 model record.

The existing **Makefile responsibilities ticket** consumes resource names, roles,
dependencies and validated configuration to consolidate each resource operation
once. Existing destructive root/extra targets are not safe planner executors.
Extra mechanics and detailed service configuration stay under their extra; orchestration
validates identity and orders operations. Neither this module nor its descriptors
introduces a second resource-operation implementation. Pool lifecycle and external
routing details remain explicit lifecycle work, not an implicit host bridge.
