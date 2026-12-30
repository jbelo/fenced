# Fenced host specification

The [manifest model](#manifest-and-environment-model-version-1) below is the
authoritative model. The portable profile sections are historical implementation
notes: their public CLI is retired by the slice-6 contract below. Legacy Makefile
launchers remain separate, not an alternative manifest schema.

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
JSON-profile CLI commands are now retired with actionable errors. No implicit
profile conversion occurs. Offline model tools remain read-only; lifecycle commands
use the explicit manifest contract below.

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
| `storage.agenthome` | `private` only |
| `storage.gomodcache` | `private` or `shared:<pool-name>` |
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
Only Go module caches may use `shared:<name>`. Agent homes must stay private: a
shared home lets one environment plant shell startup files or executable tools that
run in another environment. Pool names derive the separate `pool-gomodcache` volume
role; environments explicitly selecting the same pool resolve the same cache volume.
Pools have independent UUIDs and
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
and exactly one resource with role `pool-gomodcache`. Names must match the deterministic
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

`delete` stops/removes owned containers and unneeded networks but retains private
volumes and the UUID record as `retained`. Gateway-enabled environments also retain
the detached, empty internal network so their enrollment stays valid. Recreate of the same name reuses retained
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

## Environment lifecycle contract — accepted (2026-11-30)

**Status: accepted by the owner on 2026-11-30.** Task 2 implements only the
read-only state/locking/observation foundations and additive `model plan --live`.
Lifecycle execution remains future work; existing commands keep their behavior.
Persistent resource ownership follows the version 1 model above.

### Delivery and compatibility boundary

Deliver in this order: contract; additive read-only observation foundations;
new manifest environments end to end; deletion and remaining pool/external-service
management; explicit legacy migration and deprecation. Existing commands retain
current semantics during the first two stages. New entry points live under
`fenced model ...`; the existing offline `model validate|plan` remains available.
Public command dispatch changes only when manifest generation, create, start,
stop and sessions work together with isolation and compatibility tests.

Recommend explicit environment-kind dispatch during coexistence:

- `--profile PATH --state-dir PATH` selects legacy execution; both are required.
- `--env NAME` or `--manifest PATH` selects manifest execution, using the accepted
  model selection rules. Mixing profile and manifest selectors is an error.
- For ordinary environment commands, `FENCED_ENV` explicitly selects a manifest
  when no CLI selector is supplied. An explicit profile overrides it, with a
  diagnostic identifying the selected kind. An invalid explicit selection never
  falls back to another kind.
- Without explicit selection, one configured legacy default and no registered
  manifests selects legacy; manifests and no legacy default use model selection.
  Both kinds present, multiple candidates, or neither configured produce an
  actionable selection error. Never choose by cwd or resource names. Errors
  list names/paths only, not configuration contents or credentials.
- `init` requires explicit CLI manifest selection for a new identity. `shell` uses
  `--env`, then `FENCED_ENV`, then the sole manifest; `host-shell` means host tools.

The slice-6 command table supersedes the earlier temporary coexistence policy.

| Command | Current behavior |
| --- | --- |
| `configure` | Error: use `init --env NAME`, then `create` |
| `init` | Generate manifest only; explicit `--env NEW` or `--manifest NEW_PATH` |
| `create` | Allocate identity and instantiate stopped resources |
| `import-home` | Explicit one-time home import before first start |
| `start` | Start automatic services and establish readiness |
| `stop [--sessions]` | Refuse active sessions unless explicitly selected; stop services |
| `delete [--purge] [--sessions]` | Verified removal with retention/purge and session protection |
| `list [--json]` | Read-only local manifest/record inventory, planner state, active sessions and needs-create; row diagnostics do not fail enumeration |
| `plan`, `validate` | Manifest plan/validation; missing selection points to manifest setup |
| `meta`, `launch` | Error: use `shell --env NAME` |
| `story` | Error: use `shell --env NAME --story PATH` |
| `shell` | Explicit manifest agent session; auto-start created/stopped environment |
| `host-shell` | Host tools only |
| `exec`, `doctor`, `install` | Host tools/checks/protected installation, unchanged |
| `upgrade-agent`, `refresh-service` | Error: edit manifest, stop, reconcile with create |
| `template` | Error: use manifest context folders |
| `--profile`, `--state-dir` | Error: JSON profiles retired, no conversion |
| `model`, `pool`, `service` | Existing manifest model/storage/service interfaces |

No profile file or receipt is read by a retired command. Legacy Make targets/direct
Makefile launchers are unchanged pending their separate retirement, never redirected
silently into manifest environments.

### Manifest generation and a concrete flow

`init --env NAME` creates `~/.config/fenced/environments/NAME.yaml` exclusively;
`init --manifest PATH` uses that explicit protected destination and its basename.
They reject `--profile`, existing files (even identical ones), symlinks, unsafe
ancestors, invalid names and agent-visible locations. Creation is atomic without
replacement. Invalid inputs leave no manifest. Creating protected configuration
parents is allowed; generating state records, UUIDs or Docker resources is not.
Require workspace, runtime context, image and capability inputs sufficient for
model validation; do not silently infer a remote runtime or available credentials.
Defaults use private storage, restrictive proxy egress and the accepted external
gateway capability. A missing gateway endpoint requires operator input; there is
no invented endpoint. Explicitly opting out allows a gateway-free manifest, and
`egress: none` requires omitting all external capabilities. Generated policy is
shown/documented; it cannot silently grant all destinations. No network probes,
image pulls, credential enrollment or automatic legacy conversion occur in init.

For example, generate a protected `dev.yaml` for `/srv/work`, validate it, then
`fenced create --env dev` creates stopped resources. `fenced start --env dev`
checks readiness; `fenced shell --env dev --story feature-a` launches an agent with
only `/srv/work/stories/feature-a` writable within the workspace, subject to the
manifest grant. `fenced stop --env dev` refuses while that session is active;
`fenced stop --env dev --sessions` explicitly ends sessions and stops services,
retaining resources;
`fenced delete --env dev` retains private data and the identity record. A later
create reuses that verified data. This example describes future behavior only.

### Protected state, locking and observation

Recommend `~/.local/state/fenced/environments/<name>/` for protected environment
state: `record.json` in the accepted model format, `operation.json` for a durable
create/delete/purge journal and a minimal `runtime.json` start-permission marker.
These are executor metadata, never added to the model's version 1 resource record.
There is no sessions registry and no session-launch journal.
The executor metadata contract is defined below; version 1 model records remain unchanged.
No receipt conversion, implicit UUID allocation or directory creation in plan.
Use operator-owned directories mode 0700 and files mode 0600; apply the model's
path/ownership/link checks and all current/historical agent mount boundaries.
Reject unsafe existing paths rather than chmod/chowning them. Use atomic durable
replacement (temporary sibling, file sync, rename, parent sync) for updates.
Protect opened paths against substitution; revalidate before each mutation.

Use one host-local exclusive operation lock per environment name, covering UUID
allocation, selection revalidation, observation, mutations and durable updates.
Session launch participates until its labelled container has been inspected and
started; it does not hold the lock throughout an interactive session. Concurrent
stop therefore cannot miss an admitted session. Lock contention returns busy (4),
without mutation; kernel-held locks release on process exit. A journal is not a
lock and never authorizes deleting a supposedly stale lock file. Pool operations
use independent locks; any multi-lock operation acquires pool names in sorted
order before the environment lock and revalidates its inputs after acquisition.
Final lock primitive/location must work on macOS and Linux and must not require
creating state just to run read-only observation. Recommend locking existing state
for readers when present, with an optimistic double-checked snapshot when absent.

Records bind the environment name, UUID, normalized applied manifest and every
private physical resource ID. Names do not establish ownership. Docker container
and network IDs are physical identities; volumes require a creation UUID label
bound to the protected record, not just their reusable name. Recommend namespaced
labels `io.fenced.environment-id`, `io.fenced.pool-id`, `io.fenced.role`,
`io.fenced.session-id`, and `io.fenced.volume-id`; translate these to model logical
keys. Persistent resources still require record, physical ID and matching labels,
never names alone. Sessions are identified by environment UUID, session UUID, role
`session` and the matching derived container name, without a separate record.
Only the trusted host operator can create Docker containers; agents have no Docker
socket. Forged labels by that operator are outside this threat model. Inspect and
act on the current container ID to avoid a name replacement race.

A complete observation inventories desired names, recorded resources, all resources
labelled for the environment UUID, sessions and selected/recorded pools. Inspect
stopped containers too. Inspect foreign occupants of desired names and report
conflicts rather than filtering them out. Verify context resolves to a local Unix
socket, reject conflicting runtime overrides, and bind the snapshot to daemon
identity as well as context for diagnostics. A changed daemon ID is a warning,
not a blocker: recreating Colima can legitimately change it. Reobserve resources
normally; changed/missing persistent physical IDs still trigger the accepted model's
ownership/recovery rules. A daemon warning cannot bypass those rules.
Do not expose credentials from raw Docker inspect output in plans or diagnostics.

Only confirmed absence is absence. Permission failures, daemon errors, malformed
responses, unsupported states or changing inventory invalidate the snapshot.
Re-list and compare resource identities/statuses to detect concurrent changes;
retry a bounded number of times, then fail incomplete. Task 2 must not present
incomplete data as `complete: true`. Live `model plan --live` is recommended as an
explicit additive option, mutually exclusive with supplied observation snapshots.
It does no writes, image pulls, helper launches or probes requiring containers.
Offline plan and validate remain unchanged. Mutation commands reobserve under lock;
a previously successful plan never authorizes execution.

For infrastructure, Docker created/running/exited containers map to
created/running/stopped. Paused, restarting, dead or removal-in-progress
infrastructure containers produce a blocking diagnostic, not an invented healthy
state. Session states are handled separately by the explicit session-stop rules. Networks/volumes use the model's created status;
retained volumes require durable retention evidence, never inference from names.
The version 1 model does not represent session inventory or journals and rejects
unexpected labelled resources. The adapter must enumerate these separately and
validate session ownership, not discard them to obtain a clean plan. A versioned
adapter envelope may carry daemon identity, sessions, journal and readiness beside
the unmodified model input/output. Any necessary model interface extension needs
explicit specification and regression coverage before implementation, not a second
planner or silent weakening of unexpected-resource checks.

### Executor metadata and live-plan boundary

Keep executor metadata minimal. All files use strict version/type/unknown-field
validation, protected JSON loading and bounded inputs. No credentials or raw Docker
inspect documents belong in state. UUIDs are canonical; digests are SHA-256.

| Document | Required data |
| --- | --- |
| `runtime.json` | `version: 1`, `environment_id`, `daemon_id` (last observed, diagnostic only), `started` (boolean); no generation counter or session registry |
| `operation.json` (only when create/delete/purge is pending) | `version: 1`, `environment_id`, `operation_id`, `verb` (create/delete/purge), `target_digest`, `target_manifest`, `phase` (pending/failed), ordered `steps`, optional `source_manifest` for in-place reconciliation; each step has action, role, kind, name, intended creation UUID or null, prior physical ID or null, resulting physical ID or null, and status (pending/complete) |

Create initializes `started: false`. Start sets it false before attempting service
startup and true only after all readiness checks succeed. Stop/delete set it false
only after the active-session refusal check passes, before any stop/removal. A
failed or interrupted start/stop therefore leaves new session launches disabled.
Missing runtime metadata also disables launches; an explicit successful start can
restore the marker after normal identity checks. Read-only tools never create or
repair it. The marker is necessary even when no service containers exist, but it is
never sufficient: every session launch rechecks current readiness, applied-versus-
desired configuration, ownership and absence of a pending operation under the lock.
There is no start/stop/session journal. Start and stop retry from observed state.
A refused stop/delete leaves the marker and resources unchanged.

Create/delete/purge hold the lock across journal and record updates. These files
are not assumed atomically updated together: the journal permits recovery of an
interrupted persistent-resource mutation. A create no-op on an unchanged running
environment preserves the marker; reconciliation of changed configuration clears it.

`model plan --live` returns a versioned envelope containing the unchanged model
plan plus `runtime` (context/daemon ID), observed `sessions`, `pending_operation`,
`readiness` (not-assessed for inspection-only checks), `warnings`, `conflicts` and
`executable: false`. Include observation completeness explicitly. On incomplete
inspection return runtime failure with no purported complete model plan. Daemon-ID
changes appear in warnings and alone do not change a successful exit status.
Complete observations with ownership conflicts return conflict status even if the
inner model would otherwise succeed. Resource derivation/change classification
still come from `fenced_model.py`; this is not a second planner.

Complete raw inventory must survive classification. Separate session containers
from infrastructure input only when their environment UUID matches the selected
record, their canonical session UUID and `session` role labels are valid, and the
name equals `resource_name(environment, 'session', session_uuid)`. Identify them
from Docker, not sessions.json or a launch journal. Duplicate session UUIDs or
malformed session identity are conflicts. All other unexpected labelled objects
remain blocking conflicts. Foreign occupants whose metadata cannot satisfy the
model observation validator are reported as adapter conflicts; never falsely
declare them absent or emit a clean plan. Extra namespaced lifecycle labels are
checked and projected to the model's exact logical label fields without erasing
persistent ownership mismatches. Offline observation-file behavior is unchanged.

Task 2 implements only observation/read paths and locking foundations. Production
record/journal/marker writes belong to the later executor slice; tests of writer
primitives, if prepared earlier, use isolated fixture state. No task 2 command may
create lock files or directories merely to inspect an absent environment.

### State and transition contract

Keep the model's resource states `absent`, `created`, `running`, `stopped`,
`partial`, `retained`; `unknown` means insufficient observation, never success.
Readiness and the last operation outcome are separate from aggregate resource
state. An environment without service containers can remain model-state `created`
after start: record `started: true` separately. Sessions require that marker plus
current readiness. Once the session refusal check passes, stop clears the marker
before stopping anything, including in this no-service case.

Before mutation: validate selected manifest and protected state, acquire locks,
verify runtime and complete ownership, compare changes, check applicable image/tool
and capability prerequisites; journal intent only for create/delete/purge. Fail
before mutation for foreign ownership, missing records, identity-breaking change
or unsupported capability.
No lifecycle command automatically adopts a resource or changes another environment.

| Operation / starting condition | Result and repeat behavior |
| --- | --- |
| `create`: absent, no record | Allocate UUID once under lock; persist identity/intent before Docker creation; create resources in dependency order, never start services or sessions |
| `create`: retained | Reuse matching recorded private volume IDs/labels, the same UUID, and any retained gateway-bound internal network; create missing resources stopped |
| `create`: complete created/stopped/running, unchanged manifest | Verify and succeed without restart, replacement or data writes; running stays running |
| `create`: partial | Resume the same journaled create after verifying every completed step; unjournaled missing data or changed physical IDs block repair |
| `start`: created/stopped | Start in dependency order; wait for policy and service readiness; admit sessions only on full success |
| `start`: running, unchanged manifest | Revalidate readiness, no restart; failed readiness returns failure and closes new session admission |
| `start`: absent/retained | Error directing to create; never implicitly provision |
| `start`: partial | Reobserve; if all required resources exist with verified ownership, start only stopped services and recheck readiness; missing/conflicting resources require recovery |
| `shell`: created/stopped | Owner decision 2026-12-01: run the same start/readiness checks, then launch; failed start leaves new sessions disabled |
| `shell`: absent/retained/incomplete | Error directing to create/recovery; never provision resources implicitly |
| `shell`: running | Recheck applied configuration and readiness before launching; no implicit restart |
| `stop`: created/running/stopped | Refuse active sessions unless `--sessions`; after that check clear started marker, stop any explicitly selected sessions then services in reverse dependency order; preserve networks/data; repeats verify and succeed |
| `stop`: absent/retained | Verified no-op; do not allocate identity or touch retained data |
| `stop`: partial | Apply the same session refusal/--sessions rule; stop only verified recorded survivors with complete conflict-free inventory; report unresolved damage, never claim repaired |
| `delete`: created/running/stopped | Refuse active sessions unless `--sessions`; clear started marker and perform stop; remove owned session/service containers then unneeded networks; retain private volumes, UUID record, and detached empty internal network when gateway-enabled |
| `delete`: retained | Verify retained ownership and succeed without recreation |
| `delete`: absent | Verified no-op; no new state |
| `delete`: partial | Apply session refusal/--sessions rule even on retry; resume matching deletion journal, otherwise require explicit recovery assessment |
| `delete --purge`: any recorded state | Same session refusal/--sessions and stop/removal protocol, then remove verified private volumes; retire record only after complete confirmed removal |
| `delete --purge`: absent, no record | Verified no-op; named or labelled leftovers without ownership record are conflicts, not purge targets |
| Any operation: unknown/incomplete inventory or ownership conflict | Fail closed, report observations needed; no mutation |

The session check applies to every stop/delete/purge, including partial-state
recovery and retries, and precedes marker/journal writes or Docker mutation. Under
the lock, list owned active sessions by container name/ID and session UUID. Without
`--sessions`, refuse with conflict code 3 and show the same command with `--sessions`,
explaining that it terminates running agents/tmux and may lose unsaved work. The
operator may instead exit those sessions and retry. A session present in an
otherwise absent/retained inventory must not be hidden by a nominal no-op.

With `--sessions`, gracefully stop those sessions with a 30-second grace period,
then terminate the same inspected containers if necessary and report escalation.
If one cannot be stopped, fail before stopping supporting services or removing
networks. Never silently detach or act on legacy/foreign sessions. Confirm exit
before removing ephemeral session containers; leave workspace and persistent
volumes untouched. No session registry is written. Include created-but-not-started,
running, paused and restarting sessions as active; only confirmed exited/dead
sessions are inactive. Unsupported session states fail closed. Paused/restarting
sessions may be stopped through this explicit protocol; unsupported infrastructure
states retain the blocking rules above.

A changed manifest does not authorize replacement of running resources. Recommend
requiring zero active sessions and an explicit stop before applying any in-place
change; `create` then reconciles stopped non-data resources under a journal and
`start` enables launches after fresh readiness checks. Preserve removed capability
data in the record. Data-format migrations are never inferred from an image change. Unsupported
reconciliation returns an actionable error, not a fallback to legacy Make targets.
Identity-breaking changes always require a new environment. Stop/delete use the
last applied manifest for safe teardown even when current desired configuration
has changed, but require the selected manifest to remain valid and protected;
missing/invalid manifests require explicit operator recovery, not bypass flags.

### Interruptions, retained data and recovery

For create/delete/purge only, persist operation UUID, verb, target manifest digest,
resource role/name, intended creation UUID where applicable and step status before
each persistent-resource side effect; then persist the observed physical ID and
completion. Crashes between Docker creation and record update require reconciliation
against that exact journaled intent and labels. A name alone is never recovery
evidence. If persistent identity cannot be proven, report conflict; do not recreate,
relabel or remove the object. Model observations alone do not establish recovery
authority. Session stop/removal within deletion is reobserved, not separately journaled.

On error preserve completed work and journal evidence; never automatically roll
back by deleting data. Retry the same operation/digest from fresh observation.
A different mutation while create/delete/purge is pending is rejected with the
resume command, except stop with its normal session refusal/--sessions behavior.
Stop preserves the pending journal, clears the started marker after passing the
session check, and halts verified survivors. Resumed create does not enable sessions;
an explicit successful start is required after the pending operation completes.

Start/stop have no operation journal: each retry reobserves verified resources,
starts/stops only what remains necessary and repeats readiness checks. An interrupted
start leaves the started marker false; an interrupted stop likewise prevents new
launches. Neither operation recreates missing persistent resources. Session launch
has no journal: if interrupted, Docker labels expose any remaining container to
later inspection/stop. Retry allocates a fresh session UUID and does not silently
resume or adopt the earlier interactive process. Report existing active sessions
so the operator can decide whether another session is wanted. Do not auto-start
after crashes.

Failed start may leave some services running, but permits no new sessions. Failed
stop/delete/purge retains identity and recovery metadata and reports remaining
resources. Purge retires the UUID only after private resources are confirmed absent;
repeating an interrupted purge uses the original UUID. External services and pools
are never deletion targets. Check references across recorded environments/sessions
before pool retirement (sessions are observed, not registered); an environment
operation cannot retire a pool.

Ordinary delete records retained private volume identities and, for gateway-enabled
environments, the detached empty internal network identity, including data from
removed capabilities, before dropping non-data records. Same-name recreation uses
that UUID and revalidates every volume. A different physical volume with the same
name blocks reuse. Missing retained data is not replaced with an empty volume.
After successful purge, a fresh create gets a new UUID and cannot adopt leftovers.

Orphan adoption/purge assessment is a separate explicit recovery workflow, not an
implicit `create` option in the first release. Recommend initially returning an
actionable diagnostic with resource identity evidence and requiring a separately
specified recovery command before `--adopt-retained` is implemented. Legacy receipts
never qualify as model records. Adoption must verify data/identity and persist a
new record under lock; this draft does not authorize that operator action.

### Sessions, policy and capability readiness

Recommend `shell --env NAME` for workspace sessions and
`shell --env NAME --story VALUE` for story sessions (`--manifest` may substitute).
A bare story name resolves only to `<workspace.root>/stories/<name>`; values with
path separators resolve relative to the caller, and absolute paths remain absolute.
Use `./name` to disambiguate a cwd-relative path. Require an existing canonical
directory strictly below `workspace.root/stories`, never that tree itself, and
wholly within an explicitly writable manifest subtree. Reject symlink escapes.
A nested directory grants only that selected directory, not its parent story.
No basename search, story creation or ancestor guessing. Missing `--story` value
is an error; omission means workspace session, not implicit cwd story selection.

Workspace sessions receive exactly the manifest's writable subtrees. Story sessions
receive only the selected subtree writable within the workspace; other workspace
paths remain read-only. Persistent home/cache are separately declared mounts.
Neither environment variables nor direct-launcher defaults may widen these grants.
Check historical/unregistered mounts against protected policy/state storage and
verify image/tool compatibility before launch. Preserve read-only container root,
dropped capabilities, no-new-privileges and no host Docker socket/provider credentials.

Allocate a fresh session UUID under the environment lock, verify readiness, create
the labelled container, inspect its identity and start it before releasing the lock.
Do not persist a session registry or launch journal.
No new session is admitted during a lifecycle transition or pending recovery.
Two concurrent sessions for the same story get distinct UUIDs; this is not file
write isolation, and callers still need separate worktrees when appropriate.

Create generates egress configuration from the normalized manifest into protected
state with a digest bound to the applied manifest. Start verifies the actual
internal/upstream attachments and policy before admitting sessions. Proxy mode
implements exact/suffix hostname rules and explicit TCP destinations without an
open fallback; none has no external route. Policy checks must include allowed and
denied traffic through the actual agent path in isolated integration tests.
Do not use the static legacy squid.conf as authority for manifest environments.

Resolve images to IDs, check local socket and host/daemon/image architecture, probe
required tool/library versions and managed service compatibility. Missing images
or tooling produce explicit acquisition guidance; no automatic pulls. Start may
use explicitly documented transient owned readiness probes; task 2 read-only plan
may not. Keep such probes in the observed session namespace with valid session identity
labels; inspect and clean up their actual container IDs without a launch journal.
Interrupted probes remain discoverable by the same session rules.

External references grant neither network attachment nor permission to mutate the
provider. Require a separately agreed route for each environment and prove endpoint
readiness from the session network. Default external gateway routing is required
in the end-to-end slice, not deferred past it. The existing gateway's fixed network
is not proof of reachability. Provider-owned attachment changes require provider
agreement; this draft makes no such agreement. Keep mechanics in the owning extra.
Unsupported modes/routes fail before resource mutation where detectable, otherwise
start fails with admission closed. Existing pool consumption likewise requires
verified independent records/physical volumes before create; provisioning can follow.

### Acceptance scenarios and owner decision register

Implementation must demonstrate the following with isolated fixtures and disposable
owned resources; spec review alone is not runtime evidence:

1. Retired JSON-profile commands/selectors return actionable errors without reading
   profiles or mutating resources. Multiple manifests, invalid selectors and reused
   bare names follow the current dispatch table without silent fallback.
2. Init produces model-valid YAML without Docker access, overwrite or UUID/state
   allocation. Unsafe policy paths and ambiguous destinations fail without writes.
3. Live planning includes stopped sessions, foreign name collisions, orphan labels,
   pooled volumes and daemon-change warnings; daemon change alone does not block,
   but persistent ID mismatches do. Failed inspection never becomes absence.
4. Concurrent creates allocate one UUID; concurrent launch/stop cannot leave an
   undiscoverable admitted session. Readers detect concurrent inventory changes.
   Lock contention returns 4, distinct from conflict/recovery-required 3.
5. Create never starts services; start checks readiness before launch, including
   no-service environments. Repeat operations preserve resource IDs and data.
6. Interrupt create/delete/purge around Docker side effects and record updates;
   journal recovery proves persistent ownership or reports conflict without data
   loss. Interrupt start/stop and session launch: observation and the started marker
   support safe retry without operation journals or a sessions registry.
7. Stop/delete/purge without --sessions refuse and list active owned sessions
   without mutation; with --sessions they stop sessions first, report timeout
   escalation and fail honestly on termination failure. Data and legacy sessions
   remain untouched. Retrying never bypasses the explicit session opt-in.
8. Delete/recreate preserves verified retained data; purge leaves pools/external
   services untouched. Changed/missing volume identity blocks reuse or deletion.
9. Story resolution rejects escapes and parent-tree writes; environment overrides
   cannot widen grants. Sessions get unique IDs and correct image/tool requirements.
10. Egress allow/deny and external routing/readiness are verified from the real
    session network; readiness failure prevents new sessions. No live installations
    are used for migration or cleanup without separate operator authorization.

The owner accepted the following decisions on 2026-11-30, including the requested
session, metadata and exit-code revisions. Gateway routing agreement remains a
separate dependency for the end-to-end slice.

| Decision | Contract / recommendation | Review status |
| --- | --- | --- |
| Command dispatch and reused names | Explicit new identity for init; shell uses --env, FENCED_ENV, sole manifest; JSON-profile CLI retired with errors, no conversion | Updated by owner slice-6 decision |
| Session names and story resolution | shell/--story and host-shell, deterministic name/path resolution and no implicit cwd story | Accepted, unchanged |
| Active sessions on stop/delete | Refuse and list active owned sessions unless --sessions; explicit opt-in permits 30-second graceful stop then termination, never silent detach | Accepted |
| Reconciliation and recovery | Stopped, session-free environments for in-place changes; journal create/delete/purge only; retry start/stop from observation and preserve persistent identity checks | Accepted |
| State/observation interface | Metadata fields above: minimal started marker, no generation/session registry; sessions identified by labels and derived name; no launch journal; daemon mismatch warning only | Accepted |
| Lock behavior | Host-local per-name locks, immediate busy error, ordered pool locks; read-only observation never creates state | Accepted |
| Retained-data recovery | Accepted retention/purge; diagnose orphans and defer adoption execution to an explicit reviewed recovery workflow | Accepted, unchanged |
| External integration and pool scope | Routing/readiness for every supported external capability in the end-to-end slice, preprovisioned pools; request provider agreement for per-environment gateway routing without host bridge | Accepted; agreement request required, not agreement |
| Runtime reporting | Offline model codes unchanged; lifecycle 0 success, 2 invalid input/selection, 3 conflict/recovery required (including active-session refusal), 4 lock busy, 1 runtime failure; launched session propagates agent exit status | Accepted |

The owner accepted the revised gateway provisioning/access interface on 2026-12-01.
The provider confirmed the access-response schema on 2026-12-01; joint real-helper
isolation validation is tracked in the task checkpoint. Acceptance does not authorize live changes,
migration, deployment, cleanup, merging to master or pushing.

### Read-only foundations interface

`fenced model plan --live` uses the selected manifest and its protected
`~/.local/state/fenced/environments/<name>/` metadata. It rejects `--record`,
`--observed` and `validate --live`. Offline commands are unchanged. The envelope
includes `complete`, `observations`, `plan`, observed sessions, pending operation,
runtime, warnings, conflicts, `readiness: not-assessed` and `executable: false`.
If a foreign object cannot be represented in the model schema, `observations` and
`plan` are null and adapter conflicts explain why; it is never reported absent.
Failed/incomplete inspection emits no envelope. Exit codes are 0 success,
1 inspection failure/concurrent input change, 2 invalid or unsafe input,
3 conflict/recovery required and 4 lock contention.

The environment directory itself is the lock inode (`flock`, nonblocking exclusive,
read-only descriptor on macOS/Linux). Future writers must use the same lock and
must never replace the directory while holding it. Readers do not create an absent
directory or a lock file; they verify it remains absent after observation. They
reload protected inputs and compare complete Docker inventories to detect changes.

Executor state uses strict JSON, mode 0600 and a mode 0700 environment directory.
Journal step fields are `action` (create/remove/retain), `role`, `kind`, `name`,
`creation_id` (UUID or null), `prior_id`, `result_id` (physical IDs or null), and
`status` (pending/complete). The target digest is SHA-256 of normalized manifest JSON
with sorted keys and compact separators. A completed delete is represented by a
volume-only record with no pending journal; matching volumes can then be observed
as retained. A gateway-enabled retained record may also contain its empty internal
network; its volume retention evidence establishes the aggregate retained state.
Pending operations never establish retention merely from resource names.

The adapter uses only context inspection, daemon info, lists and resource inspection.
It performs no readiness probes, image pulls, writes, helpers or resource operations.
It compares identity/status/labels across bounded scans; unrelated inspect fields
(including credentials) are discarded and never printed. This is inspection of
observed ownership, not proof of service readiness or permission to mutate resources.

### Manifest executor (slice 3)

Implemented path: init/create/start/shell/stop for private storage and none/proxy
egress, plus stopped in-place reconciliation through `create`. Identity-breaking
edits remain errors. Managed FoundationDB, other capability executors, pools and
delete/purge remain unavailable. Existing profile execution and bare init/shell
meanings remain unchanged.

Gateway integration uses the agreed provider-owned provision/access helpers (see
`extras/agent-gateway/README.md`). Fenced stores only non-secret request/binding
metadata beside its protected state; external resources never enter its ownership
record. Ensure runs during create; start inspects/attaches without provisioning or
restarting the provider, and checks its exact IP/DNS/HTTP readiness from the session
network. Session launch repeats readiness. Stop detaches only after session consent
and service shutdown. Missing/incomplete/conflicting helper results close admission.
The access response schema is confirmed by the provider handoff. Fake-helper tests
cover admission and failure cases; live integration evidence is tracked in the task
checkpoint.

Apply edits with `stop [--sessions]`, edit the manifest, `create`, then `start` or
`shell`. Capability and proxy mode/image edits still refuse reconciliation while the started
marker, running services, or active sessions remain. The accepted partial-reconciliation
section below supersedes this for proxy rule edits and image/tools/writable templates: apply
those with `create` while sessions and other services remain running. Proxy/none transitions add/remove only stopped non-data
resources. Egress edits preserve the internal network, environment UUID and private volume IDs.
First gateway enrollment of a base environment may recreate its stopped internal
network/proxy with explicit IPv4 IPAM; environment UUID and data volumes remain.
Exited ephemeral sessions are removed without force before that network replacement.
An existing gateway enrollment always retains its exact bound network identity.
The create journal optionally records `source_manifest` for removal/replacement
recovery after the old resource leaves the record. Each removal records its prior
physical ID before effects; name-only replacements and uncertain inspections block.
The applied manifest advances only after the target resources and extras succeed.

`init --env NEW --workspace PATH --context CONTEXT --image IMAGE` writes a protected
manifest only, with exclusive publication (no overwrite). Declare each writable
subtree using `--writable PATH`. Proxy mode additionally requires `--proxy-image`
and explicit `--allow HOST` entries; empty grants deny all. Use `--without-gateway`
to omit gateway enrollment. `--egress none --without-gateway` creates
an environment with no upstream network. Generated JSON is valid YAML. Generation
does not allocate Docker resources, environment UUID or executor state.

Create resolves existing image IDs and checks architecture, journals private
resource creation, generates Squid policy and leaves service containers stopped.
Retry recovers only objects matching the saved creation intent and labels; unrelated
objects or changed physical IDs block before further resource creation. Start
initializes only empty private home/cache volumes, probes base tools and the actual
proxy path, then marks the environment started. No image pulls, Fenced credential handling, legacy
Make lifecycle targets or recursive data ownership changes are used.

Session root filesystems and the workspace root are read-only; only declared
workspace subtrees (or the chosen story subtree) and private home/cache are writable.
The Docker socket and host provider credentials are absent. Sessions carry UUID
labels, use the internal-only network and drop capabilities. `shell --env NAME
--story VALUE` auto-starts stopped environments; `--no-tmux` opens plain Bash and
`-- COMMAND ...` executes an explicit command in the session. Attachment releases
the environment lock, so stop can inspect and act on the session. `stop` refuses
active sessions; `stop --sessions` permits their explicit termination with a
30-second grace period. Persistent volumes remain.

Squid policy is generated per manifest: hostname/suffix grants allow web ports 80
and 443; each tcp destination permits CONNECT only to its declared host/port pair.
All other traffic is denied. Startup verifies isolation/configuration and a denied
request from a transient agent probe; successful allowed-host connectivity is
covered by the isolated smoke test rather than assuming an external site is always
available during every start.

Docker inventory inspection is batched per kind. Both offline and live pool registry
files follow the model's existing protection rule: operator-owned regular files,
no aliases/hardlinks, no group/world writes and protected ancestry/mount boundaries.
Executor records/runtime/journals remain strictly mode 0600 in a 0700 directory.

The proxy runs as its image's `proxy` user with a read-only root, all capabilities
dropped, and tmpfs at `/var/log/squid`, `/var/spool/squid`, and `/run`. Its generated
policy sets `shutdown_lifetime 1 seconds`; session grace remains 30 seconds. Shell
and stop may race to remove a completed session: confirmed absence of the exact
inspected container ID succeeds, while failed inspection alone never means absence.
For an explicit shell command removed by stop before Docker yields its exit status,
shell returns 0 (external removal completed); otherwise it propagates the command's
exit status.


### Gateway host-library contract (v1)

This is the cross-repository interface consumed by agent-gateway's host helpers
(`gateway_host.py`, initially revision `199929d`). Keep it compatible or coordinate
an interface revision before changing it. Fenced's `test_gateway_contract.py` exercises
this surface with an executor-generated record; it must fail in Fenced first when
these guarantees change. It requires Python with PyYAML, macOS or Linux, and the same
host operator UID/context as Fenced. It performs no Docker actions itself.

The operator config `fenced_lib` names the real installed directory
`~/.local/share/fenced/host/lib` (expanded to an absolute path). Gateway validates it
and both module files as operator-owned, without symlink components, outside all
agent mounts, and not group/world writable. Both imports must resolve to that exact
directory. Install copies the entire committed runtime rather than just two modules,
so model capability descriptors and extra adapters remain available. No provider
credential or environment state is bundled with installed code.

| Export | Consumer guarantee |
| --- | --- |
| `fenced_model.workspace_boundaries(directory=None, writable=(), selected=None)` | Read-only inventory of every registered `*.yaml` workspace, additional absolute mount roots and optional selected manifest; includes lexical/canonical boundaries. Missing registry is empty. Invalid/unsafe registered policy fails closed; no file/directory creation. Gateway passes `directory` and `writable` explicitly. |
| `fenced_state.check_path(path, writable=(), directory=False)` | Read-only validation, returning stat information for an existing path or `None` for absence. Reject symlinks, mount overlap, unsafe ancestry/ownership. State directory must be operator-owned 0700; state files regular, single-link, operator-owned 0600. Root-owned sticky temporary ancestors are allowed. |
| `fenced_state.read_json(path, writable=())` | Same protected-file checks; dictionary on success, `None` for confirmed absence. Bound input to 1 MiB; reject duplicate keys, non-finite constants, malformed/non-object JSON. Recheck identity/stamps while reading; uncertain reads are errors, never absence. |
| `fenced_state.environment_lock(directory, writable=())` | Context manager using nonblocking exclusive `flock` on the existing stable directory inode, opened without symlink following. Never creates a lock file or state directory. Rechecks inode on entry/exit. Absence is an optimistic observation only; if it appears during the context, report change. Provider mutations require the directory to exist first. |
| `fenced_state.Busy`, `fenced_state.Changed`, `fenced_model.Error` | Busy means lock contention (helper exit 4); Changed means invalidated observation (runtime failure, exit 1). Invalid/unsafe input raises Error, a ValueError subclass (helper exit 2). Ordinary OS/inspection errors are not evidence of absence. |

Gateway reads `<fenced_state_root>/<env>/record.json`, written by explicit Fenced
create with `version: 1`. Its required projection is `name` (selected environment
name), `environment_id` (canonical UUID), `manifest.workspace.root` (canonical absolute
applied workspace), `manifest.runtime.context` (local Docker context), and `resources`
containing the internal network with `role: internal`, `kind: network`, `id` (Docker's
physical ID). Other record fields remain Fenced-owned; gateway does not write them.
The network entry must be durable **before** calling provider ensure. Gateway also
checks the actual internal bridge and labels `io.fenced.environment-id` and
`io.fenced.role=internal`; names alone never establish ownership. Binding remains
external and is not added as a Fenced resource.

The consumer inventories registered/explicit roots, reads the protected record, adds
its applied/historical workspace root, then rechecks the state directory and its own
code/config paths against that complete boundary. It checks environment name/UUID and
context, and rereads the full record and boundary inventory after locking; any change
requires retry. Missing state is an error for provider mutation, not permission to
initialize Fenced state. The directory inode must not be replaced while registered.

Lock order is environment directory, then provider instance directory. Manual helper
calls acquire `environment_lock`; Fenced calls the helper with `--invoked-by-fenced`
only while already holding that same lock, so the child does not reacquire it. This
flag is a trusted host calling convention, not a permission grant or inherited lock
handle. The provider does not depend on Fenced's operation journal/runtime marker or
session registry and must not introduce a separate environment lock.


### Slice 4 teardown execution

`delete [--sessions]` now verifies complete ownership, refuses active sessions before
any write unless explicitly selected, journals non-data removal and retained data,
stops owned services, confirms external release, and removes only recorded containers
and unneeded networks. Gateway-enabled environments retain the empty internal network
after confirmed detach; purge removes it. Teardown uses the last applied manifest/context even if desired policy
has changed. Retained UUID/private volume IDs remain; base `create` reuses them.
Interrupted removal resumes only matching prior IDs and journal intent. Missing data,
foreign replacement, failed inspection, or a different pending operation blocks it.
No external provider resource is removed. Gateway retained recreation preserves the
enrolled physical network ID and reuses the existing ensure/attach helpers. Both live
and stopped container references must be absent before retention is declared; foreign
endpoints block completion and reuse. No gateway interface change is needed. The extra descriptor declares
`retain_internal_network: true`; generic observation/planning uses that declaration
rather than a capability-name special case.


`delete --purge` extends teardown to verified private volumes, using their recorded
creation UUID labels and names only after ownership checks. Pools and provider data
are never purge targets. Completed removal is confirmed before retiring the record.
The purge journal may then contain `retirement_record`, an exact copy of the old
record, only with completed removal steps for every private resource. This durable
evidence survives record/runtime unlink until the journal is removed last; interrupted
retirement restores that logical record for purge retry and blocks other mutations.
The stable environment directory is not replaced or removed. Fresh create after
completed purge allocates a new UUID. Gateway binding/request references are archived
as `retired-<UUID>-gateway-*.json` for explicit provider retirement; provider resources
remain external. Generated active policy/metadata is removed, not private workspace data.

### Explicit pool commands

`fenced pool create NAME --context CONTEXT` provisions one `pool-gomodcache` volume, without starting an environment. `pool list` reads the
independent registry without creating state; `pool remove NAME` removes an
unreferenced pool. A retained environment still holds its references: purge all
referencing environment records before removing a pool. Container mounts (including
foreign containers) independently block removal. No force removal or name adoption.

Registry: `~/.local/state/fenced/pools/NAME.json`; recoverable create/remove intent:
`NAME.operation.json`. The cache volume UUID is durably allocated before creation.
Retries require exact pool UUID, volume UUID, creation label, role and derived name.
Missing registered volumes without a pending operation require operator assessment.
Environment records contain pool names, never pool-owned resources. Environment
purge cannot remove pool volumes. Shared cache initialization uses the pool UUID, allowing multiple environments to use the same initialized cache. Private homes always use their environment UUID.

Stable per-pool directory locks live under `pools/.locks/NAME/`; acquire environment
lock first, then pool locks in sorted order. Pool removal takes only its pool lock
and checks all protected environment records and pending operations for references.
Observation takes existing locks without creating directories. Busy exits 4.
Pool registry mode checks are identical offline and live: operator-owned regular
files, outside workspace mounts, not group/world writable; executor journals are
0600. Pools and environment state must belong to this operator on this host.

### Managed capability execution

Managed FoundationDB is implemented by its extra adapter: private data, hostname
coordinators for new databases (legacy IP pins retained), persistent cluster identity,
single-node initialization recovery, version-aligned images and agent-path database readiness. It never uses the proxy
or exposes a host port. See `extras/foundationdb/README.md` for the supported 7.3.x
contract and failure behavior. External FoundationDB remains refused (owner deferred
it to a separate ticket). Container-specific create/configuration checks, tool
verification and session setup are adapter hooks; ownership and deletion stay in the
executor. Removed capabilities retain their private data records until purge.

## Managed-service plugins and on-demand control (accepted 2026-12-02)

Descriptors and optional `lifecycle.py` hooks load only from the executing Fenced
checkout or installed package. There is no manifest/workspace plugin search path.
Before executing a hook, validate the descriptor and hook as protected host inputs,
outside every configured agent workspace. Installing or editing a plugin is a host
operator action; a manifest can select a packaged capability, never supply code.

A descriptor keeps `id`, `modes`, `tools`, `data`, `versioned` and may add `service`:

```yaml
service:
  schema: 1
  image: cassandra:4.1.10
  version: "4.1.10"
  alias: cassandra
  ports: {cql: 9042}              # internal connection metadata, not published ports
  user: "999:999"
  entrypoint: [/bin/sh]          # zero or one executable; empty uses image default
  command: [-ec, "..."]         # argv; empty uses image default
  environment: {}               # service environment
  data:                         # present exactly when descriptor data is true
    mount: /var/lib/cassandra
    uid: 999
    gid: 999
  tmpfs: [{path: /tmp, mode: "1777", size_mb: 256}]
  readiness:
    exec: [cqlsh, "{alias}", "{port.cql}", -e, "SELECT release_version FROM system.local;"]
    run_in: service              # service or isolated agent-network probe
    timeout_seconds: 10
    interval_seconds: 2
    attempts: 60
  session:
    environment: {CASSANDRA_HOST: "{alias}"}
```

Only `{alias}`, `{port.NAME}` and `{environment_id}` substitutions are supported.
Unknown keys, unsafe/overlapping mount paths and arbitrary launch flags are rejected.
No generic files, config volumes, public-files export or file templating in schema 1.
XKS's packaged hook owns its TLS/settings and public CA handoff. It excludes SSH,
uses only generated test certificates and public test credentials, and preserves its
private SoftHSM fixture data. FoundationDB keeps its protocol-specific adapter.

Core creates services on the environment's internal network only, with read-only
root, all capabilities dropped and no-new-privileges. No published ports, host bind
mounts, devices, privileged mode, added capabilities or upstream attachment. Private
service volumes retain on delete and are removed only by purge. They never use pools.
Images must already exist locally; no implicit image pull or registry authentication.
Image/version defaults resolve into the normalized manifest. Explicit overrides are
allowed; changing a persistent service's version requires explicit migration.

```yaml
capabilities:
  cassandra:
    mode: managed
    start: on-demand             # default: with-environment
```

`start` is accepted only for managed capabilities, including FoundationDB. Explicit
`with-environment` canonicalizes to the omitted default, preserving older records.
Create provisions all declared containers stopped. Environment start starts automatic
services only; repeated start preserves an already-running on-demand service.
Environment stop stops all services; a subsequent start leaves on-demand ones stopped.
A stopped optional container does not imply a failed/incomplete environment.

Host commands (no sandbox-triggered service helper):

```text
fenced service start --env E NAME
fenced service stop --env E NAME
fenced service status --env E [NAME]
fenced shell --env E --require-service NAME [--require-service OTHER] -- COMMAND...
```

Service start requires an already-created, started environment and waits for readiness;
it never starts the environment implicitly. Service stop is idempotent, preserves data,
never touches sessions, never refuses because sessions exist, and has no `--sessions`
flag. Existing clients may see connection errors. Environment stop/delete retain their
existing session protection. Every service operation uses the environment lock.

Admission checks automatic services. An unhealthy, failed or stopped on-demand service
never blocks an unrelated session or clears the environment's admission marker.
`--require-service` checks the named service and refuses with an actionable host command
if unavailable; it never auto-starts it. Status and the session summary report optional
service health. This is an explicit admission gate, not interception of arbitrary client
retry loops. Readiness failures never report success. Lock contention exits 4;
conflict/not-started/required-service-unavailable exits 3; Docker/readiness failure exits
1; invalid input exits 2. Status reports per-service readiness in JSON.

## Session context folders and one-time home import (2026-12-02)

Optional manifest `context: [{source: PATH, name: NAME}]` declares live read-only
session mounts at `/context/NAME`. `init --context-folder NAME=PATH` is repeatable.
Relative sources resolve against the manifest directory; `~` expands on the host.
Names use the manifest's simple-name grammar and must be unique. Sources must be
existing operator-owned directories without symlink components, group/world write
permission or untrusted ancestors. Reject overlap (in either direction) with writable
workspace subtrees, the executing host-code tree, the manifest, protected system
paths and host configuration/state/credential directories (`~/.config`, `~/.local`,
`~/.ssh`, `~/.aws`, `~/.gnupg`, `~/.kube`, `~/.docker`, `~/.agents`, `~/.codex`,
`~/.claude`). Other registered writable workspace mounts are considered too.

Each session revalidates the selected policy and mounts sources read-only with nested
bind mounts disabled. Context creates no Docker resources, never enters the writable
home and never supplies host plugin code. Adding/removing/changing context is classified
`new-sessions-only`, excluded from resource-manifest equality: no create/reconcile is
needed. Existing sessions keep their mounts; host file changes remain visible live.
Recorded context is historical metadata and is not required to exist during record
validation. Resource ownership and gateway contracts are unchanged.

`fenced import-home --env E --source-volume VOLUME` is an explicit host operation.
Require an existing complete, stopped environment, no active sessions, a private empty
agenthome, and a distinct existing local Docker volume without driver options. Require
all containers using either source or target to be stopped. The operator keeps the
source quiescent throughout import. The source is mounted read-only with volume copy-up
disabled, on a helper with no network, read-only root and only the capabilities needed
for reading and assigning ownership. File contents are never printed or logged.

The protected `home-import.json` records environment UUID, target volume UUID, source
name/inspection fingerprint, operation UUID and phase (`copying`, `publishing`,
`complete`). Docker exposes no opaque volume ID; the source fingerprint includes its
inspected creation time, labels and driver/mountpoint metadata. Refuse changed identity
on recovery. Do not equate name reuse with the original source.

Before journaling, check target emptiness read-only. Copy into the operation's private
staging directory inside that volume, preserving files, directory structure and
symlinks, assigning the session UID/GID. Source `.fenced-owner` is executor metadata
and is excluded; create the target's own UUID marker. Reserved `.fenced-import-*`
entries are refused. No source path is removed, chowned or mounted writable.

A copy-phase retry may discard only that operation's staged copy, after checking no
other target entries exist. Publication resumes without overwriting already published
entries; only after completion may start/session admission proceed. A repeated completed
import from the same source is a no-op while stopped; another source is refused. A
nonempty target without this import journal is always refused. Delete retains the
receipt with the home; purge removes it. Read-only live planning reports a pending
import as a conflict. Interrupted active helpers are discoverable owned sessions:
explicit `stop --sessions`, then repeat import-home, permits recovery. No copy of an
already running home, incremental merge, overwrite or automatic conversion is provided.

## JSON-profile command retirement (2026-12-02)

The public launcher no longer dispatches to JSON profiles. `--profile`/`--state-dir`,
`configure`, `meta`, `story`, `launch`, `template`, `upgrade-agent`, `refresh-service`
and bare init fail with actionable manifest commands (exit 2). Init requires an
explicit new name (--env or --manifest), even with FENCED_ENV or a sole manifest.
Shell follows --env, FENCED_ENV, then sole manifest selection; ambiguous selection
is an error. Bare shell/plan/validate/start/stop retain manifest selection when a manifest is available;
otherwise they explain retirement and `init --env NAME`. Explicit manifest commands
and `host-shell`, `exec`, `doctor`, `install`, `model`, `pool`, `service` remain.
`exec` passes downstream arguments unchanged. Direct profile harness/upgrade/template
CLI entry points also refuse. Internal legacy helpers and Makefile launchers remain
for the separate Makefile retirement task; no existing profile is read or converted
by the retired public commands.

### Session proxy variable ownership

Core owns session HTTP_PROXY/HTTPS_PROXY and NO_PROXY (both cases). With proxy
egress, bypass is the deduplicated union of localhost, 127.0.0.1 and every enabled
capability internal alias, including on-demand services. Adapters expose
internal_aliases(); core filters proxy variables from session_environment(), including
ALL_PROXY and NODE_USE_ENV_PROXY, so later adapter arguments cannot override policy.

### Session shell, locale and terminal

Every manifest session, with proxy or no egress, receives `SHELL=/bin/bash`,
`LANG=C.UTF-8`, `LC_CTYPE=C.UTF-8`, `TERM=xterm-256color` and
`COLORTERM=truecolor`. These core-owned defaults provide UTF-8 character handling,
256-colour terminal support and truecolor detection for tmux and terminal applications.
The agent image must supply xterm-256color terminfo; these fixed defaults are not
inherited from the host. Core filters adapter
`session_environment()` entries for these names, including bare names, so later
Docker `--env` arguments cannot replace them. This applies to newly created sessions;
existing sessions are unchanged.

## Agent feedback outbox v1 — accepted (2026-12-03)

The owner accepted this contract with the decisions recorded on 2026-12-03. It does not authorize
agent writes to the hub, network access, credentials, installation or deployment.
Agent feedback is untrusted ticket input, never an instruction to the collector.

### Selection, session mount and provenance

Manifest `feedback: off | outbox` defaults to `off` (including existing manifests).
Changing it affects new sessions only and does not recreate environment resources.
`outbox` adds one writable, non-recursive bind mount at `/outbox` from
`<state>/environments/<env>/outbox/<session-uuid>/`. No other session directory,
collector metadata, pending/rejected directory or hub path is mounted. No capability,
Docker socket, credential or egress grant is added. Session removal leaves drafts;
stop/delete retain drafts and collector receipts. Purge refuses while uncollected
collectable outbox or pending data exists; it removes rejected and already-collected
source data. Ignored `.tmp` staging entries do not block purge and are removed by it.
Hub deduplication receipts and filed inbox tickets are not environment resources.
Opting out does not discard or prevent collection of older drafts.

Before session creation, core allocates its existing session UUID and persists a
protected provenance record outside the mount. It contains schema version, persistent
source-host UUID, environment UUID and name, session UUID, session creation UTC time,
workspace root and nullable story path relative to that workspace. A meta session
has null story. Paths come from the validated session selection, never draft text.
Only the selected leaf is writable by the session UID; protected ancestors and
metadata remain host-owned and satisfy existing state trust checks. Failed session
creation retains an identifiable unused record for explicit recovery, not adoption.
During collection, an empty outbox and its session provenance record are removed
only after read-only Docker checks in the applied environment context confirm that
neither the derived container name nor the session UUID label exists (including
stopped containers). Unavailable/failed Docker checks skip cleanup; collection does
not start anything. Unfinished capture jobs retain the record for recovery. Pending
snapshots and rejected intents keep their embedded provenance independently. Cleanup
holds the environment lock, uses rmdir only, and leaves nonempty outboxes untouched.
Read-only status does not perform this housekeeping or contact Docker.

Source-host UUID is allocated once in host state, independent of hostname, Docker
ID and environment recreation. Hostnames and hub remote names are display labels.
Do not silently regenerate missing provenance for existing drafts.

**Accepted intake caps (no hard quota in v1):** accept at most 16 draft
files / 4 MiB per session per collection, each at most 256 KiB (raw UTF-8 bytes).
Bound every read before allocation, including frontmatter (16 KiB, scalar depth 1),
filenames and rejection diagnostics. Batches globally contain at most 256 drafts /
16 MiB decoded content; rotate a persistent cursor to avoid starving later sessions.
Overflow files remain for subsequent bounded collection; oversized files are rejected
without reading their full contents. Reject nonregular entries and nested directories
without traversing them. A session directory is not recursively scanned.

These are intake/processing caps, **not an agent-writable disk quota**. A plain bind
mount cannot enforce portable byte/inode limits. The owner accepted this limitation for v1; agents can already fill their writable
story folders and homes. Do not represent collector limits as protection from agent
disk exhaustion. Hard storage quotas are outside v1.

### Draft format and validation

Agents write a temporary `.tmp` file, then rename it to a ready name matching
`[a-z0-9][a-z0-9-]{0,79}.md`. Temporary names are ignored, never exported. No path
separators, dot segments, links, devices, FIFOs or sockets; ready files must be regular
files with one link. Access is descriptor-relative/no-follow, with ancestry and file
identity checks; refuse unsafe state rather than following substituted paths.

A draft is UTF-8 Markdown without NUL, with one YAML frontmatter mapping. Required:
`story` (nonempty string, <=200 characters). Optional: `priority` (low/medium/high/
critical, default medium), `project` (simple slug, <=64 characters). Reject unknown
keys, duplicate YAML keys, aliases/tags, nested values, invalid encodings and invalid
types. In particular agents may not supply status, provenance, IDs, dates or paths.
Only a nonempty body is required. Agent guidance recommends an H1 matching story,
H2 Problem, Goal, Scope, Implementation Notes and Acceptance Criteria, plus unchecked
criteria, but validation does not require these headings. Body text is retained as inert Markdown,
never evaluated, interpolated into shell commands or automatically curated. Rendering
Markdown is outside collector authority; the owner reviews links and embedded text.

Example draft:

```markdown
---
story: Improve timeout diagnostics
priority: medium
project: fenced
---
# Improve timeout diagnostics
## Problem
A timeout does not identify the failed check.
## Goal
Make the failing check visible.
## Scope
Host diagnostics only.
## Implementation Notes
Include the check name without secrets.
## Acceptance Criteria
- [ ] A timeout names the failed check.
```

Hub serialization creates `type: ticket`, `status: inbox`, validated priority/story/
project and `created` from hub local filing date. It adds `feedback` metadata:
`version`, `id`, `source_host_id`, `source_label`, `environment_id`, `environment`,
`session_id`, `workspace`, nullable `story_path`, `session_created_at`, `captured_at`,
`collected_at`, `source_filename`, `content_sha256`. All timestamps except the date
are RFC3339 UTC. Remote provenance is host-generated but remains an assertion by the
configured remote, not cryptographic proof that a session was trustworthy. Do not
log draft text, credentials, arbitrary remote stderr or config secrets.

### Capture, identity and retention

A per-source collect lock serializes capture/export/ack and local collection. Move
ready entries atomically into a private capture area on the same filesystem; the
agent loses pathname access. Rename does not revoke an already-open agent descriptor:
copy through a bounded no-follow descriptor into a new private snapshot, verify file
identity/size/stat stability, then validate/hash that snapshot. Retry unstable captures
without acknowledging or discarding them. A private snapshot is the immutable unit;
never export the moved agent inode itself. Crash recovery resumes private captures.

ID format: `fb1-<64 lowercase hex>`, SHA-256 of UTF-8 canonical JSON
`[1, source_host_uuid, environment_uuid, session_uuid, source_filename, content_sha256]`
(compact separators, no ASCII escaping). Content hash covers exact captured bytes,
not normalized YAML. Same source name and bytes resend the same ID; changed content
is a new proposal. Identical text under a new filename/session is deliberately a new
proposal. This is delivery deduplication, not semantic duplicate-ticket detection.

Pending immutable snapshots and metadata live outside all mounts in protected source
collector state. Preserve them until an authenticated hub acknowledgement is applied.
Invalid local captures go to protected `rejected/` with a bounded reason and provenance.
For oversized/unsafe entries, retain the quarantined entry and metadata without copying
or traversing its contents. No automatic expiry of rejections; explicit environment purge removes them once
no uncollected drafts remain.
Source collection can continue after environment deletion from retained provenance;
missing registered policy/state is reported as an error, never reconstructed from
names or agent files. Collection never launches sessions or changes Docker resources.

### Hub configuration and durable filing

Protected `~/.config/fenced/hub.yaml` is the authoritative hub configuration:

```yaml
version: 1
workspace: /absolute/path/to/hub-workspace
remotes:
  - name: vm-one
    target: fenced-feedback-vm-one
```

`workspace` is the existing absolute canonical hub workspace root; destination is
always its `inbox/`, never an agent-supplied path. Require host ownership, protected
config/ancestors and no symlink substitution. Reject a hub inbox writable by a session
according to registered manifest write boundaries. No cwd inference or implicit real
workspace default. `--hub-config PATH` permits an explicit protected test/config file;
no separate `--workspace` override in v1. Export-only remote hosts need no hub.yaml.
Local manifests provide environment/workspace context, never the hub destination.
Remote `name` is a unique simple label; `target` is a single restricted SSH host alias
or user@host token (no leading dash, whitespace or shell syntax). Operator SSH config
holds identity file/port/host verification; no secrets or shell fragments in hub.yaml.

`fenced collect` collects local enabled/retained outboxes and each configured remote.
Use argument arrays, BatchMode, strict host-key checking and bounded timeouts. One
unreachable remote does not prevent other sources; report partial failure and retry
later. Never create SSH keys or accept unknown host keys automatically.

Output filename is `<created>-<safe-story-slug>.md`, with `-2`, `-3`, ... on collision.
No overwrite. Persist a private transaction intent and destination candidate first,
write/fsync staged bytes, publish atomically without replacement, fsync the directory,
then durably mark the receipt filed before acknowledging. Receipt key is the full ID.
Recover a crash after publication by matching the embedded ID and expected bytes;
never allocate a second filename blindly. If publication is ambiguous (e.g. owner moved
or edited the file before recovery), report recovery-required and hold acknowledgement
until reconciled. A committed receipt remains authoritative even if the owner later
moves, edits or deletes the ticket; collection must not resurrect it. Distinct content
presented under an existing ID is a protocol conflict, not a duplicate.

Use the same capture, validation, receipt and acknowledgement path for local and
remote sources. Hub keeps bounded metadata receipts indefinitely; no automatic ledger
pruning. Local source data is removed only after a committed filed receipt. Rejections
are durable decisions, not successful inbox filing; preserve their reason and bytes
in protected rejected storage, not inbox. Rejecting one draft does not reject a batch.

### Export/ack wire protocol v1

One `ssh <target> fenced collect --export` invocation is a bidirectional, bounded
JSON Lines exchange: source stdout exports, hub stdin acknowledges. This keeps the
SSH forced command exactly `fenced collect --export`; it must ignore/reject original
SSH command substitution and expose no general shell or separate unrestricted ack
command. Dedicated per-remote keys and `restrict` are operator setup, not v1 collect
side effects. Export performs no recursive remote pulls.

UTF-8, one JSON object per line, no duplicate keys, no unknown message types, no
NaN, maximum 512 KiB per line, 256 draft messages / 16 MiB decoded payload per batch.
Base64 encodes exact Markdown bytes; reject noncanonical encoding and hash mismatch.
No archive paths, tar extraction, executable content or peer-provided output paths.

Source sends hello, drafts, then batch_end, flushes stdout and waits for ack plus EOF:

```json
{"type":"hello","version":1,"source_host_id":"<uuid>","batch_id":"<uuid>"}
{"type":"draft","id":"fb1-<hash>","provenance":{"environment_id":"<uuid>","environment":"dev","session_id":"<uuid>","workspace":"/source/workspace","story_path":null,"session_created_at":"2026-12-03T12:00:00Z","captured_at":"2026-12-03T12:10:00Z","source_filename":"timeout.md","content_sha256":"<hash>"},"content_base64":"<base64>"}
{"type":"batch_end","batch_id":"<uuid>","count":1,"remaining":0}
```

Hub recomputes IDs/hashes and validates provenance field types, draft schema and
limits. Pin observed source-host UUID to the configured remote on first successful
exchange in protected hub state; subsequent changes require explicit operator review.
After durable filing or duplicate receipt lookup, hub sends one ack object and closes
stdin. Each decision refers only to an ID offered in this batch:

```json
{"type":"ack","version":1,"batch_id":"<uuid>","decisions":[{"id":"fb1-<hash>","outcome":"filed"}]}
```

Alternative outcome: `rejected`, with a fixed `reason_code` (format, size, unsafe-entry,
invalid-provenance, invalid-content) and optional bounded plain-text `reason` <=512
characters. Hub durably quarantines validly framed rejected data and records that
decision before sending it. Source applies `filed` by removing only that pending
snapshot; applies `rejected` by moving it to source rejected storage with the reason,
not deleting it. Acknowledgements never contain a deletion path. Unknown IDs, duplicate
contradictory decisions or mismatched batch IDs abort ack application; validate the
entire ack before any changes. Changes are journaled for repeat/crash recovery.
Malformed framing/oversized wire messages abort the transport with no acknowledgement;
the source keeps its pending data. Omitted decisions mean retry, not rejection.

Source finally sends `ack_result` with batch ID and applied filed/rejected counts.
Lost connection/ack/result is safe: absent committed ack, source resends; hub returns
the stored decision without refiling. Receiver acknowledges only its completed durable
decisions; a source failure before applying them causes duplicates on the wire, never
additional tickets. Protocol diagnostics go to bounded stderr, never mixed with stdout.

### Locking, status and future timer

Host-local collector metadata/locks live under `<state>/feedback/`, not inside mounts.
Use the existing macOS/Linux lock primitive, nonblocking and crash-releasable. Order:
hub collect lock, source collect lock, then brief per-environment locks for capture/
provenance interaction; release environment locks before network operations. Remote
export takes only its source lock. One source exporter at a time; no reciprocal pulls.
A separate hub lock prevents on-demand/timer overlap across the whole run. Lock paths
are fixed by state root, not config filename, so alternate configs cannot race.
A remote idle timeout releases its export lock while retaining unacknowledged snapshots.

`fenced collect --status [--hub-config PATH]` is read-only JSON: version, hub workspace,
last attempt/success times, running/busy indicator, per-source last result and counts
(pending, rejected, filed, duplicate, deferred, unknown where inventory is incomplete),
last bounded error code/message, and timer state (not-installed/installed/unknown).
No SSH, Docker, collection, source mutation or state-directory creation. Cached remote
counts include observed_at and are explicitly stale. Missing state returns uninitialized,
not a fabricated successful run. Status uses atomic snapshots and is available while
collect is busy; an instantaneous running indicator is advisory.

Collect stdout is a versioned JSON summary with per-source results and aggregate counts.
Exit 0: all attempted sources complete (including explicitly reported rejected drafts);
1: operational/transport partial failure; 2: invalid invocation/configuration;
3: conflict/recovery-required; 4: busy. Conflict outranks partial failure; otherwise
busy outranks partial failure if a source was skipped for contention. Valid --status
returns 0 even if its cached last run failed; invalid config returns 2, unreadable state
returns 1. Export uses these codes plus its wire stream; it never files hub tickets.

A later launchd timer invokes exactly on-demand collect and shares its lock, status and
retry behavior. Timer installation/removal, forced-key setup and remote VM validation
are later tasks; this proposal does not perform them. Recommended test evidence:
per-session isolation; bounded hostile entries; final inbox schema; collision handling;
crash at capture/publication/receipt/ack; dropped ack dedup; reject persistence;
concurrent collects; read-only status; synthetic local/fake-SSH end-to-end before any
separately authorized remote live check.

Agent context documents optional `/outbox`, the minimal draft format, recommended
headings and `.tmp`-then-rename submission. Absence of `/outbox` means feedback is off;
agents must not create alternative host paths or request egress to submit feedback.

## Generated session guidance v1 — accepted (2026-12-03)

Generate an immutable bundle for every new manifest session from trusted installed
Fenced sources and the selected manifest/session scope. Mount it read-only at
`/context/fenced`: `AGENTS.md` (brief core + capability index), `skills/<name>/SKILL.md`
and explicitly listed supporting files. Reserve context name `fenced`; reject a
collision. Store the bundle in protected per-session state, record source/content
hashes, and remove it only after confirmed session-container absence. Never mutate
an existing session's bundle; no Docker health observations or secrets enter the text.

Core describes `/workspace`, the session's actual writable subtrees, `/context/<name>`
mounts, egress mode/allow-list and internal bypass, and outbox submission only when
`feedback: outbox`. Context folder names are not extra capabilities. Each enabled
capability adds a few lines: declared mode/version, endpoint or session variable,
start policy, read-only health-check guidance and skill link. On-demand means “ask
the host operator to start it”; do not assert running/ready or supply provisioning
instructions. Workspace AGENTS.md keeps workflow conventions and should point to
`/context/fenced/AGENTS.md`; do not rewrite workspace files automatically.

### Fragment and selection contract

An optional `guidance` entry in a capability descriptor declares
`{"fragment":"agent-context.md","skills":["skills/openbao-connect"]}`. Paths resolve
beneath that installed extra only. Require regular files, safe ancestry, no symlinks,
unique skill names, and explicit `resources.list` entries; reject unknown paths,
missing required fragments and malformed SKILL.md name/description. Every shipped
capability must declare guidance. Skills are instruction/reference content, not host
setup scripts. Bound fragments to 4 KiB, generated index to 16 KiB and bundle to 2 MiB.

Render only allowlisted tokens `{alias}`, `{port.<name>}`, `{version}`, `{mode}`,
`{start}`, `{session_variables}` from descriptor/normalized manifest or a trusted
specialized adapter's public facts (gateway/FoundationDB). `session_variables` lists
names, never their values. Tokens unavailable for that extra are errors. No arbitrary
environment lookup, file inclusion, expressions, command execution or secret-bearing
settings. Literal braces use `{{` and `}}`; apply rendering only to declared fragment
and skill Markdown templates, never executable resources. Validate/escape inserted
text as Markdown data, not a second template pass.

Capability selection is exactly the manifest's capabilities, including on-demand
ones. For non-service tooling, optional manifest
`guidance: {extras: [agent-public-api, agent-public-api-runtime]}` (default empty,
new-sessions-only). These entries select trusted `agent-guidance.json` descriptors
beside those extras; they never create resources or imply a service is available.
No inference from image names, installed legacy skills, or another extra's dependencies.
Core adds its `fenced-outbox` skill only when feedback is enabled; it writes the accepted minimal
frontmatter/body to `/outbox` using `.tmp` then rename, never workspace inbox/_TODO.

### Discovery and imported-home handling

Use the canonical bundle plus read-only session-only projections at standard agent
locations; do not depend on a model spontaneously finding `/context/fenced`:

| Agent | Generated instruction projection | Generated skill projection |
| --- | --- | --- |
| Codex | `$HOME/.codex/AGENTS.override.md` | `$HOME/.agents/skills` |
| Pi | `$HOME/.pi/agent/AGENTS.md` and `AGENTS.override.md` | `$HOME/.agents/skills` (empty read-only legacy `.pi/agent/skills`) |
| Claude Code | `$HOME/.claude/CLAUDE.md` | `$HOME/.claude/skills` |

Project instruction/skill discovery remains agent-controlled; the generated guide is
not a security boundary or a promise to override user/project instructions. Validate
supported image CLI versions/discovery before implementation rollout. Custom agent
home/discovery configuration requires explicit supported mapping, not changing auth
or session-storage directories to force discovery. Do not mount entire `.codex`,
`.claude` or `.pi/agent` directories read-only.

To suppress stale harness copies, overlay `$HOME/.go-agent-harness.md` and
`$HOME/.go-agent-harness/extras/AGENT.md` with short pointers to the canonical guide;
overlay the skill discovery directories above (and legacy `$HOME/.codex/skills`)
with the generated selection; legacy `.codex/skills` and `.pi/agent/skills` use empty
read-only directories to avoid duplicate discovery. Never delete or rewrite stored contents.
This deliberately hides **all** imported skills in those directories, including owner
custom skills, for this session. The owner accepted this tradeoff; preserve
all original bytes for use outside these mounts and an explicit later migration.
Do not silently copy home content into the trusted bundle. Unexpected file types or
symlinked mount targets require an actionable refusal, never replacement/deletion.
Overrides also shadow personal global instruction files at the listed paths; their
stored contents remain unchanged. Preserve unrelated config, credentials and history.
Project/package-configured extra search paths may still expose stale skills: report
these as unsupported/conflicting discovery rather than claiming universal suppression.

Implementation evidence must cover enabled/disabled extras, feedback and context
variants, restricted tokens, read-only mount targets, preservation of imported data,
and discovery in Pi/Claude/Codex using a synthetic home. Live acceptance uses only a
scratch environment, a service check via its generated skill, and verified cleanup.

Context entries may declare `skills: <relative subpath>` (`.` selects the whole folder).
Snapshot those skill directories at session start, while the context mount remains live.
Require operator ownership, no symlinks or overlap with writable mounts, bounded regular
files and valid SKILL.md name/description. Merge with generated skills in the same
read-only projections; name clashes refuse the session and all Fenced names are reserved,
even when their extras are disabled. The manifest is the single declaration of this
managed set; plan and the generated index list the resulting names and sources. Owner
content remains owner-trusted, not certified by Fenced. Repository-discovered skills
are outside this contract. The owner's `backlog-ticket` is not Fenced-owned: it may be
selected from a context folder, but the guide directs feedback to `fenced-outbox` when
feedback is enabled. No owner skill is silently rewritten or deleted.

Owner skill directories must match the SKILL.md name (lowercase letters/digits/hyphens,
up to 64 characters). Reject nested skill roots, hard links and special files. Bound
each source file to 256 KiB and each complete bundle to 1024 files/2 MiB. Context
skill snapshots copy supporting regular files without templating owner content.

Session HOME and supported agent discovery-root variables are core-owned; adapters
cannot redirect them. Custom invocation/configuration search paths remain unsupported.
Client-bundled built-in skills are outside the manifest-managed selection. Codex
0.169.0 logs that its automatic system-skill installation cannot write the read-only
legacy skill directory; native discovery and thread initialization still succeed.
Reclaim abandoned bundles at next shell/stop/purge only after successful Docker
inventory confirms their session names are absent; unavailable Docker preserves them.

An explicit context `skills:` declaration may select the skill leaf at or below
`~/.agents/skills`, `~/.codex/skills`, or `~/.claude/skills`; their parent agent config
directories remain forbidden context sources. All skill validation still applies.

## Plan presentation

`fenced plan` defaults to three human-readable bullets: observed state and changes
with their model classes; conflicts/warnings and required operator actions; resulting
managed skill names. Per-change impacts identify affected components and session cohorts. Unsupported
online changes explicitly require stopping the environment and sessions first. This does not assess readiness or authorize
mutation. `fenced plan --json` returns the full existing live envelope with unchanged
exit codes. Machine readers must use `--json`; `fenced model plan [--live]` and
`validate` retain their existing JSON output.

Collector CLI validation/conflict diagnostics include collector-owned reasons and
known safe schema/path-validation explanations. Do not echo raw parser exceptions,
input values, draft text, credentials, paths embedded in exceptions, or remote errors.
Local per-source diagnostics carry the same safe reasons without changing the export
wire format or existing exit codes.

Collected tickets emit `created` as an unquoted YAML date in the hub's local timezone.
If the draft body has no Markdown H1, prepend `# <story>` and a blank line. Preserve
the body otherwise, including an existing H1; headings inside fenced/indented code
are not ticket titles. Prepared publication receipts retain their original bytes for
crash recovery rather than being reformatted on retry.

## Fresh private home preparation

Only a newly created agenthome resource with journaled `home_setup: fresh` intent
receives automatic Pi/tmux setup. `scripts/pi-version` is the single default (also
read by legacy Make); bumping it requires `host/checks/pi-pin-check` native Pi discovery verification. Existing,
retained and imported homes are unchanged. The pin initializes a home; it does not
lock Pi against later in-home updates.

Create runs the existing installer scripts in owned, labelled transient containers:
root initialization/tmux on network none, Pi as the session UID on the host-managed
bridge. No workspace/credentials are mounted, no ports published, and no agent-session
network policy changes. Scripts/config come from trusted installed Fenced and are copied into protected
environment state for Docker bind mounts (Colima need not share the host Nix store). Setup state
is bound to environment UUID plus recorded home physical ID. Pending create blocks
start/shell; retry resumes the recorded intent/version, preserving completed setup.

`create --for-import` records import intent, leaves the volume empty and skips setup;
then `import-home --source-volume NAME` must complete before start/shell. A prepared
home cannot be imported into. The existing empty-target rule remains strict. Old homes
without setup metadata gain no automatic setup authority. Purge removes setup metadata.

All sessions share the private home. The owner updates Pi inside a session when desired;
no host upgrade command is provided. No automatic upgrade occurs on start, shell,
repeated create or pin changes.

## OpenBao test TLS and session callback names — accepted 2026-12-03

These generic facilities keep KMS conventions only in the selected `kms` guidance extra.

### OpenBao TLS mode

Recommend `capabilities.openbao: {mode: managed, tls: true}` (existing image/version
and start-policy fields still apply). Omitted/false keeps the current HTTP dev mode
and compatibility. One plugin and one internal alias, `openbao`; TLS selects
`https://openbao:8443` with no parallel HTTP listener. Changing TLS mode requires a
stopped environment with no active sessions and recreates the disposable OpenBao
container; plan must report loss of its in-memory data. No implicit conversion.
Use a descriptor-declared, validated boolean option rather than generic templates
or a core OpenBao special case; packaged lifecycle code owns TLS configuration.

Create generates a unique environment CA, server certificate (DNS SAN `openbao`),
and random test-only dev root token under protected host state. Bind identity to the
environment UUID; validate chain, SAN, expiry and record before use. Journal/retry
must reuse completed material, never silently replace partial or mismatched state.
Keep CA key, server key and token out of Docker arguments/environment metadata,
generated guidance, plan output and collected logs. Mount only required files into
the service; capture token-bearing dev startup output privately. This is in-memory
test OpenBao with `secret/` KV v2, not a persistent production secret store.

Sessions receive only read-only files `/run/fenced/openbao/ca.crt` (0644) and
`/run/fenced/openbao/token` (0600, session UID), with `BAO_ADDR`, `BAO_CACERT` and
`BAO_TOKEN_FILE` pointing to them. `BAO_TOKEN_FILE` is a Fenced path convention, not a
promise that the bao CLI consumes it; clients explicitly read it into their own
process. No TLS-mode token value in session Docker env, no keys or home writes.
Service readiness verifies TLS and KV v2 without printing credentials. On-demand
readiness/admission semantics remain unchanged.

Use a 10-year CA and approximately two-year (730-day) server certificate. Explicit
`create` renews an expired or soon-expiring leaf (within 30 days), keeping the CA and
token and restarting only OpenBao if running. Environment and sessions need not stop;
they continue trusting the same CA. Renewal is retryable and does not change mounts
or container identity. Start refuses expired material clearly and directs the operator
to create. No automatic CA/token rotation; expired CA requires explicit fixture
recreation. Retained delete preserves material; purge removes it.

### Generic session callback address

Each manifest session gets internal DNS alias `session-<session UUID without hyphens>`
and core-owned `FENCED_SESSION_HOST`. Reserve/check aliases against the complete
internal-network endpoint inventory under the environment lock; collisions or failed
inspection refuse admission. Adapters cannot override the variable. Add the exact
alias to core-owned `NO_PROXY`/`no_proxy` once. No user alias, published port, host
bridge or new network is introduced. Session container removal releases the alias;
repeat removal tolerates that exact container already being absent.

Any member of that environment's internal network can reach a listener bound to
its session interface, including other sessions and attached gateway/proxy members.
This is not per-service firewall isolation. No new route is provided to other
environments or the host; Docker/host administrators retain their existing access.
The application owns its listener port, authorization and lifetime. Same port in
different sessions is valid; two listeners in one session must choose different ports.

### KMS guidance boundary and acceptance

Only `guidance.extras: [kms]` adds the KMS test recipe in its fragment and `kms-run`
skill. Generic core/plugins do not export `OPENBAO_*`, `FDB_USE_EXTERNAL` or
`XKS_PROXY_*`. The recipe validates all four declared external prerequisites and
ships a small `kms-test-env` helper as a `kms-run` skill resource. The helper checks
all four prerequisites and sets command-scoped variables, including SSL_CERT_FILE
for XKS; missing prerequisites fail before tests, not fall back to Docker. It reads
the disposable token only inside the command with tracing disabled.
Generic OpenBao guidance describes TLS/file use without KMS conventions.

Acceptance: copy the read-only KMS reference into scratch; from a `smoketest*` session
run `go test ./test/...` with managed TLS OpenBao, FoundationDB, Redpanda and XKS all
external to the test process, no Docker socket. Verify callback reachability, trusted
TLS, wrong-CA rejection, concurrent session-name uniqueness, absence of exposed keys
or Docker-env tokens, mode-change/retry/retention behavior and complete cleanup.
No owner home/environment, legacy stack, installation, merge or push is involved.

## Session image PATH across Bash login shells

Fenced reads PATH from the resolved agent image (Docker's Linux default if absent),
prepends /home/agent/.local/bin once, and sets core-owned container PATH. Adapters
cannot override it. A generated read-only /etc/profile.d/zz-fenced-path.sh restores
that value after the supported Debian image's system login PATH reset. Bash -lc,
non-login shells and default tmux login panes therefore retain image tools such as
Go and Java without installing or editing home dotfiles or tmux configuration.
The root filesystem stays read-only; the snippet lives with the session bundle and
is cleaned up with it. An explicit user dotfile that later changes PATH still has
normal shell precedence; Fenced does not rewrite it. Images with different login
startup rules must source /etc/profile.d for this contract.

## Per-component reconciliation — accepted (2026-12-04)


**Delivery:** slice 1 implements shared impact/launch metadata, online proxy rules
and future-session templates. Slice 2 implements managed service settings/add/remove
and exact affected-session consent. Proxy mode/image transitions and unsupported
external adapter transitions remain stopped-only; plan reports those boundaries.
New FoundationDB databases use hostname coordinators and can be added online without
shared-network replacement. Existing version-1 IP identities remain pinned and
supported; retained re-add/recreation preserves their address/subnet constraints.
No shared network is replaced beneath running services or sessions. The earlier
stop-first exception is superseded for new databases by the owner-approved hostname
scope (2026-12-06); no existing database migration is performed.

Slice 1 wire additions: offline/live `plan.impact[]` contains `field`, `components`,
`action`, `session_impact` (`none`, `stale`, `breaking`), `stop_required` and `reason`.
The live envelope adds `session_impact[]` with session UUID/name, impact/reason and
`retained_writable` (paths or `unknown`). Unknown launch metadata is reported breaking;
this never licenses altering a legacy session. Provably session-independent proxy
rule edits and future-session-only template edits may still proceed without touching
it. Legacy grants remain unknown and are never claimed revoked.

Version-1 `launch.json` stores environment/session UUIDs, resolved image ID, public
manifest template and its digest, **actual** writable grants (including story narrowing),
required services, guidance source digest and proxy endpoint; the container label
`io.fenced.launch-digest` is its canonical JSON SHA-256. Capability public configuration
in the template is the conservative launch contract until slice-2 adapter declarations.
It contains no resolved environment/credentials. Cleanup follows the guide bundle.

Slice 1 uses the existing version-1 record's manifest as component projections: commit
`manifest.egress` only after acknowledgement; commit the full session template last.
The create journal's `online.version=1` stores source/target, exact proxy identity,
immutable image IDs,
run intent, restrictive flag and prepared/fenced/published/installed/verified/committed
phases. Retry must restore the same resolved images and target. Pending operations
remain a recovery conflict in plan and close new-session admission. Stop/delete first
check session consent, then finish the pending policy in stopped form; never restart
the old broader policy.

**Legacy layout migration (owner decision, 2026-12-04):** `create` automatically replaces
an existing single-file proxy with the directory layout when the environment is fully
stopped: started marker clear, no running services and no active sessions. No flag or
extra command, and no manifest edit, is required. Only the proxy is replaced; environment
UUID, networks and volumes/data remain. Its address may change because nothing is
running. Migration uses ordinary create removal/creation steps plus the durable
`proxy_policy_migration: true` flag; every retry rechecks the fully stopped condition,
even when source and target manifests are identical. Exact old ID and creation UUID
checks continue to govern crash recovery; unrelated occupants are never adopted.

Online rule edits against the legacy mount still refuse before mutation. `plan` and the
error direct the operator to stop once (`fenced stop --env NAME --sessions`), run
`fenced create --env NAME`, then `fenced start --env NAME`; subsequent rule edits apply
live. A stopped live plan includes a `proxy.policy_layout` / `migrate-policy-layout`
step even for an unchanged manifest. After migration that step disappears.


The supported single-worker Squid runs foreground as PID 1: additive reload sends
SIGHUP to the exact container (Squid's `-k` command rejects PID 1). A loopback-only
manager request compares the target marker, complete ordered access program and all
its ACL definitions, accepting only known-equivalent normalized forms. An explicit
logformat avoids Squid 5.7 bug 5344 in its configuration report. A failed reload or
unproved acknowledgement falls back to SIGKILL/restart of that proxy alone. A failed
restart acknowledgement leaves it stopped with pending intent. This is not a
zero-disconnection guarantee. Policy generations stay protected until purge.

Extend `create` to reconcile while started; do not add `apply`. Preserve identity
rules (runtime, storage, workspace root, existing capability mode). Plan and executor
share a generic component-impact model, with packaged adapters declaring validated
resource dependencies, launch-contract fingerprints and compatibility. Unknown
compatibility is breaking, never guessed from a service name. Existing persistent
data/version migration restrictions remain authoritative.

### Impact and operator interface

| Manifest change | Component action | Existing session impact |
| --- | --- | --- |
| runtime, storage, workspace.root, capability.mode | Refuse; new environment | No mutation |
| image.reference / image.tools | Update future session template; verify tools when needed | Stale; keep old image/toolchain |
| workspace.writable | Future session mounts only | Stale; removed grants remain in old sessions until they exit; explicitly report this |
| context, guidance, feedback | Future session bundle/mounts only | Stale; preserve old snapshots/outboxes until ordinary cleanup |
| Add managed capability | Create its resources; start iff environment started and with-environment | Stale for sessions lacking new variables/mounts; not broken |
| Capability configuration/image/version | Adapter reload/restart/recreate only its dependency closure | None if launch contract remains compatible; stale if old contract still works; breaking if old endpoint/trust/mount/client contract no longer works |
| Capability start policy | Update scheduling; on-demand → automatic starts that service if environment started; reverse does not stop a running service | None; live required-service admission still checked |
| Remove capability | Stop/remove only owned service, detach external binding, retain private data/identity | Breaking for potential consumers of the removed contract |
| egress.allow / egress.tcp, additive | Publish policy generation; reload only proxy | None; existing sessions immediately use updated proxy policy after acknowledgement |
| egress.allow / egress.tcp, any removal or uncertain containment | Fence and restart only proxy with target policy | None to launch contract; explicit warning: connections/tunnels reset, brief egress outage |
| egress.image / backend configuration | Replace only proxy; verify target policy before opening access | None if same session endpoint contract; otherwise breaking |
| egress.mode | Reconcile proxy resources and future session environment | Breaking for sessions with changed proxy contract; explicit affected-session termination required |

“None” describes launch compatibility, not zero interruption: plan separately reports
service downtime, connection resets and disposable-data loss. HTTP → HTTPS is
**breaking** for sessions with the old HTTP endpoint. Same-CA leaf renewal has no
launch impact and retains its accepted online service-only restart behavior.

`plan` keeps the human default/`--json` envelope and adds per-field component actions,
affected session IDs/names, impact/reason, retained data and outage warnings. Offline
planning reports unknown session membership; live planning lists actual sessions.
Stale sessions warn but do not block (exit 0). Breaking impact refuses create before
mutation (exit 3); `create --sessions` explicitly terminates only the listed breaking
sessions using the existing grace/termination policy. Recompute under lock; if the
set changed, display the current set before acting. No unrelated session is stopped.
`--sessions` does not silently terminate stale sessions: revoking old writable grants
requires their explicit exit. Busy remains 4; validation/inspection errors retain
existing codes. Sessions never get rewritten variables, mounts or home files.

### Egress publication and revocation boundary

Use a protected directory bind for immutable generated policy files plus an atomic
current-file replacement. The one-time legacy single-file migration follows the fully
stopped contract above; it never replaces the endpoint beneath running clients.
Pure additions are proven conservatively by normalized rule-set inclusion (old allow
entries and exact TCP host/port pairs remain present). Any deletion, mode/image change
or uncertain comparison takes the restrictive path; no optimistic wildcard reasoning.

For additions: syntax-check target using the selected proxy image with no external
network; journal target digest, publish, request reload, then verify the active policy
generation and readiness before committing. A successful signal command or on-disk
hash alone is not acknowledgement. Recommend local-only Cache Manager inspection of
the effective ACL configuration on a validated single-worker backend. If the supported
image cannot prove active generation within a deadline, restart that proxy under the
same fencing procedure; do not claim reload success. Old policy during an additive
transition is a subset of target, so retry/failure cannot grant beyond target.

For removals: persist restrictive intent; forcibly terminate the exact owned proxy
process/container (no graceful drain), verify it cannot forward and all its tunnels
are gone, then publish target. Keep proxy restart policy disabled. Start only with
verified target bytes/mounts/image, check active target configuration, commit its
component record, and clear the fence. No old broader generation is restored after
the fence, even on failure. After confirmed fencing, failure leaves egress unavailable
and recovery-required; other services/sessions remain running. If Docker cannot
confirm initial quiescence, report revocation unconfirmed (old policy still applied),
not an invented deny-all state or successful cutover. Explicit recovery may
complete target or an equally/more restrictive policy, never automatic rollback.

The enforceable cutover boundary is confirmed proxy quiescence. Desired-file edits
and preflight do not themselves apply policy: old policy remains authoritative before
that boundary; after it, forwarding is either denied entirely or governed by target.
Never announce target applied before that boundary. Already transmitted/in-flight
bytes cannot be recalled. If “new policy” must instead take effect at file-save time,
that requires a different continuously enforcing architecture; this proposal does
not promise that. Validate that proxy is the sole governed egress route; separately
managed external capability routes are listed and are not silently changed by proxy
rules. Pending restrictive intent blocks start/session/proxy restart paths from
reviving old policy. An old proxy that never quiesces means cutover failed, not applied.

### Launch snapshots and partial-state recovery

Write a protected immutable `launch.json` beside each session bundle before Docker
create. Fields: schema version, environment/session UUIDs, resolved image ID, session
template digest, public launch-contract fingerprints per granted capability, required
services, effective mount grants/context/skill digests and egress endpoint contract.
No credential values, private keys or whole environment dumps. A digest label binds
container to snapshot; labels + UUID + derived name still determine session ownership,
not this file. No session-launch operation journal or global sessions registry.
Crash before container creation leaves an orphan snapshot cleaned only after complete
inventory confirms absence; crash after creation is recoverable from labels/digest.
Plan remains read-only. Missing/legacy snapshots mean unknown/breaking compatibility;
never infer their grants or claim they have been revoked. Session-independent updates
leave those sessions untouched and report the uncertainty.

Granted capability ≠ proven actual use. Treat every session launched with a contract
as a potential consumer, even without `--require-service`; do not infer safety from
idle sockets. Snapshot fingerprints distinguish old cohorts. Stale means the old
contract remains usable, not merely that the process is still alive.

Extend the existing create journal, not a second transaction system. Store target,
source effective component projections/digests, exact old/new physical IDs, dependency
DAG, intended run state and idempotent phases (prepared, fenced/stopped, installed,
verified, committed). Before effects, record intent. Commit each component's applied
config/resource IDs atomically in the protected record; publish the fully-applied
manifest/session template only after all steps verify. Schema-version this component
record; old records derive a baseline without read-only writes. Stop/delete follow
effective component records plus pending journal survivors, not the desired manifest
or one obsolete all-or-nothing snapshot. Preserve the environment's started intent;
report degraded/pending components separately. Block new sessions during an unfinished
transaction; existing unaffected sessions continue. Retry same target resumes; reject
changed targets except explicit fail-closed recovery. Inspection failure is never absence.

Remove services in reverse dependency order after affected consumers are handled;
retain volumes, TLS/cluster identity and required provenance until explicit purge.
Re-add reuses retained state only under existing version/identity checks. On-demand
services stay stopped unless already running or explicitly started. External adapters
use only existing detach/ensure interfaces; network/subnet changes incompatible with
live members are reported unsupported and refused, never broadened or silently forced.

### Slice 2 executor and adapter wire additions

Packaged capability descriptors may declare `reconciliation: {online: true,
compatibility: {start: none}}`. Compatibility values are `none`, `stale` or `breaking`,
per changed configuration field; undeclared fields are breaking. Absent online support
means stopped-only. Current managed adapters declare only start policy compatible;
HTTP/TLS, image and unknown setting changes conservatively break granted consumers.
Mode changes still require a new environment. Start-policy-only edits update scheduling
without replacing the container; switching to on-demand does not stop a running service.

Live plan adds `service_cohorts[]` with `session_id`, `name`, `impact`, `components`.
Cohorts use immutable slice-1 launch records, considering only changed services.
Missing/legacy records cannot establish non-consumption and are breaking. The human
plan lists selective `create --sessions` consent when needed. `create` reports stale
cohorts; it never terminates them. Per-service readiness, not whole-environment
readiness, gates completion; new session admission remains closed while intent exists.

Create journals optionally contain `services: {version: 1, phase, running, sessions,
images}`. `running` is the intended run flag per affected capability; `sessions` holds
only exact physical IDs, UUIDs and names authorized for termination; `images` pins
resolved IDs. Phases: prepared, sessions-stopped, resources, ready, committed. Existing
remove/create steps record prior IDs and creation UUIDs. Intent precedes stop/removal;
only exact journal creations may be adopted after a crash. Unrelated services, networks
and volumes never enter the replacement set. Repeated recovery rechecks ownership,
consent and per-service readiness. Each ready component updates the applied capability
projection atomically; started intent remains set. Combined egress/template edits then
use the slice-1 journal against this projection, so retry never reapplies completed
services. Stop/delete first check their ordinary session consent, finish the pending
resource shape without starting affected services, then act on verified survivors.

The record optionally stores `retained_capabilities`, mapping removed names to their
last normalized settings. These are inactive: current client tools/egress need not
support them. Re-add preserves data version/mode restrictions; service removal retains
private data and protected TLS/cluster identity. Purge retires them. No tokens, private
keys, resolved environment variables or draft contents enter these new journal fields.
Same-CA OpenBao leaf renewal remains its existing service-only, no-session-stop path.

## Optional managed-service initialization

A packaged adapter may snapshot validated initialization input during create and run
its idempotent init hook after transport readiness on host start/service start.
Session admission only checks completion. `fenced service init SERVICE --env E`
retries explicitly on a running owned service. Init-only edits prepare state without
recreating the service; an already-running service requires explicit init.
Cassandra's `init: {schema: idstore|public-api, source: /absolute/directory}` uses the
Public API extra's bounded additive CQL subset and ordered presets, described in
`extras/agent-public-api-runtime/SETUP.md`. No implicit checkout reads. Protected
snapshots and volume-bound receipts precede DDL; retries verify existing definitions.
Changed hashes after initialization began refuse. Removing init retains data/receipt;
purge removes both. No arbitrary migrations or agent-triggered initialization.

## Selected-environment diagnostic check

`fenced check --env E [--go] [--url URL] [--json]` follows normal environment selection.
It requires applied, started, owned resources with no pending operation. It holds the
environment lock; no lifecycle mutation, policy broadening or automatic recovery.
Only disposable labeled probes are created and removed, with read-only roots, tmpfs
caches and no persistent mounts. Checks cover isolation, active proxy policy, explicit
unlisted CONNECT denial, bounded exact allowed HTTPS targets and direct bypass.
Wildcards without a concrete allowed URL and non-HTTPS TCP rules are explicitly skipped.
Unavailable targets are inconclusive; transport errors never establish proxy denial.
`--go` uses a fixed public module and isolated cache/configuration. Human output lists
PASS/FAIL/SKIP/INCONCLUSIVE; JSON version 1 includes name, checks and summary, without
response bodies. Exit 0/1/2/3/4 means applicable checks pass, failed/inconclusive, invalid
input, lifecycle/ownership conflict, busy. See INSTALL.md for probe limits.

## FoundationDB hostname identities (2026-12-06)

New protected FoundationDB identities use version 2: the existing environment/volume
UUIDs, cluster reservation UUID, server version and initialization flags, plus
`coordinator: foundationdb:4500`, without address/subnet fields. Connection description
and key still derive from the protected reservation. The server uses auto public
address on the owned internal network, no static Docker IP or subnet reservation.
New first add therefore uses normal service-only online reconciliation; existing
sessions are stale and need a new session for the newly granted capability.

Read version 1 without conversion. Its pin, subnet, connection and startup command
remain unchanged through create/start/retained recreation. No migration operation,
journal or rollback command is introduced. Native coordinator edits outside Fenced
remain unexpected identity changes. V2 startup accepts a bounded, single canonical
connection with native comments/outer whitespace; it must exactly match protected
identity. Missing files beside data or changed keys never authorize initialization.

Only explicit owner-approved purge/recreation creates a new hostname identity for
disposable legacy data. Existing purge is environment-wide and removes all private
volumes, including agenthome; retained delete keeps the old identity. No selective
FoundationDB reset is implied. See the extra README for scope and alternatives.

## Proxy policy projection on Linux and macOS (2026-12-07)

The operator-owned 0700 environment directory contains an isolated non-secret
`egress-policies/` consumer projection: directory 0755, published regular single-link
policy files 0444. Generic executor state remains 0700/0600. A dedicated validator
and atomic publisher enforce ownership, ancestry, content and modes; publication
stages outside the mounted subtree, behind the private environment parent. The
proxy remains user `proxy`, CapDrop ALL, read-only root and read-only directory bind.

Read-only plan reports old 0700/0600 projection permissions. Explicit create/start
validates applied bytes and upgrades the active projection in place, preserving the
mounted directory and container identities. Permission-only preparation needs no
restart/reload; safe interrupted transitions retry idempotently. Unused legacy
generations are not recursively chmodded. Legacy single-file mounts keep their
existing fully-stopped layout migration requirement. Installing code alone changes
no environment. Restrictive edits still fence the proxy before target publication;
acknowledgement/fallback and no-broader-policy recovery remain unchanged.

### Host story-entry facts in generated guidance

Each manifest session's `/context/fenced/AGENTS.md` includes `Environment name`,
`Host workspace root` and `Host story-entry command (run on the host, not in this
session)`. The name is the selected manifest name; the root is its normalized
absolute workspace.root on the executing host (Mac or Linux). A selected story uses
the already validated resolved host story path. The fenced shell --env NAME --story
PATH command is shell-quoted, opens a sandbox shell, and does not launch Pi.
Workspace-wide sessions instead show host-root/stories/<story> and explicitly require
replacing <story>; this is a template, not an existing story. Existing stories and
writable-subtree admission checks remain authoritative. `/workspace` maps to the
host root; workflow skills must not guess host paths or rely on retired metadata vars.

### List known environments

`fenced list [--json]` is read-only and needs no environment selector. It lists the
sorted union of `~/.config/fenced/environments/*.yaml` and directories under
`~/.local/state/fenced/environments/`. No files, locks or resources are created.
The table columns are NAME, MANIFEST, RECORD, STATE, SESSIONS, NEEDS-CREATE, NOTES.
RECORD means `record.json` is present; an empty state directory is still listed.
State and active sessions use the existing planner/observer (not readiness probes).
An orphan record uses its validated manifest snapshot for observation only.

JSON version 1 is `{ "version": 1, "environments": [...] }`. Each row has `name`
(string), `manifest_present` and `record_present` (booleans), `state` (planner state
or `unknown`), `active_sessions` (integer or null), `needs_create` (boolean or null),
`session_impact` (counts `stale`, `breaking`, `unknown`, or null), and `diagnostics`
(an array of `{ "code": string, "message": string }`). Unknown values render `?`.
`needs_create` uses exactly the plan summary's “run create to apply affected
components” branch: applicable changes, existing non-retained environment, no
conflicts/new-environment requirement/stop-first impact. It does not describe an
unfinished operation; those appear as `unfinished_create`, `unfinished_delete`
or `unfinished_purge` diagnostics. Orphans have null `needs_create`.
`stop_required` identifies edits needing a stop before create; identity-breaking
edits instead report `requires_new_environment`, matching plan summary precedence.
Neither changes the NEEDS-CREATE predicate. Missing manifests report `orphan_record`
only when record.json exists; empty leftover state directories report `orphan_state`.
Legacy sessions without launch evidence count as unknown, not current.

Invalid entries, lock contention and incomplete/unavailable Docker inspection are
row diagnostics; inspection failure never means absence or zero sessions. No raw
parser excerpts or draft/config contents appear in diagnostics. Exit 0 means the
disk inventory was enumerated (even with bad rows or Docker unavailable); exit 1
means enumeration failed; exit 2 means invalid CLI arguments. This is not a
lifecycle permission or health check.

### Interactive attachment startup

Default `fenced shell` and `--no-tmux` create the session under the environment
operation lock, then spawn `docker start --attach --interactive ID` inheriting the
terminal. Startup is confirmed by inspecting that exact container (running or
already exited); the lock is held for at most a 30-second startup observation
budget, plus bounded failure cleanup. The interactive child is waited for after
the lock is released, so stop can proceed. Post-exit removal briefly reacquires
the same lock, waiting outside it (up to 30 seconds) when a concurrent stop owns
cleanup; confirmed absence succeeds without a competing remove. Optional-services
notices are printed before attached-start begins. Once the attached start begins,
Fenced prints no status messages into that terminal. Failure/timeout reaps the child
and removes only its exact container ID; cleanup failure is reported rather than
treated as absence.

Docker connects the terminal before starting the inner tmux client, allowing its
initial terminal setup/query exchange to reach the caller. `new-session -A`, the
post-tmux shell, TERM/COLORTERM and extended-key settings are unchanged. `-- CMD`
continues to start immediately, follow logs without stdin, and return its exit code.

Docker Ctrl-P Ctrl-Q may leave the session running. Raw `docker attach` reattachment
is unsupported for terminal reinitialization: if paste/features are wrong after
reattaching, use the inner tmux prefix then `d`, and run `tmux attach` in the resulting
container shell. This replaces the client while keeping pane programs running.
Fenced provides no new attach command and does not automatically replace clients.

## Declared agent home layout

Before creating each session container, Fenced reconciles home-relative folders
and directory mountpoints from the actual core guidance and extra `session_mounts`
projections, plus packaged declarations. File mounts contribute parent folders and
file-target type checks; their contents are never opened. Outside-home mounts do
not contribute entries. The home volume root remains owned by existing volume
initialization, not this reconciler. Projected source contents/ownership are not
changed.

Core declarations live in `host/home-layout.json` (`version: 1`, `entries: []`).
Extras may add an optional top-level `home_layout` array to their
`model-capability.json`, selected through capabilities or `guidance.extras`:

```json
{"path":".local/bin","kind":"folder","owner":"session","mode":"0700"}
```

Entries contain only those four fields. Paths are canonical home-relative paths
(no traversal, symlinks, control characters or empty components); at most 16
components, 1024 characters, 256 total layout/file-target entries, and 64 KiB
serialized layout. Kind is
`folder` or `folder-mountpoint`; the latter must match a directory mount. Owner is
always `session`, resolved to the session's actual uid/gid. Mode is four octal
permission digits without special bits and with owner rwx; it applies only on
creation. Ancestors default to 0700. Explicit modes override synthesized defaults;
conflicting declarations, duplicate destinations, file/folder collisions and
entries beneath a projected directory refuse before home mutation. No scripts or
file contents can be declared.

The normal path replaces the old guidance target check with one networkless helper
as the session user, all capabilities dropped, mounting only the verified home
volume. It checks metadata and creates missing folders before session creation.
Existing modes and file contents stay unchanged; symlinks, wrong types and
unwritable existing real folders refuse with paths. Folder mountpoints are different:
only verify that an existing target is a real directory, not a symlink, and create
it if missing. Its underlying owner/mode is irrelevant beneath the projection;
never require ownership, repair it or block session launch because of its owner.
For mountpoints, the reported owner/mode describe creation only. The helper uses
descriptor-relative no-follow directory traversal rather than following home symlinks.

Root-owned real folder entries (not folder mountpoints) are repaired automatically
only after a fresh complete inventory proves no environment session is running (paused/restarting also block).
Fenced never stops those sessions: the error lists paths and tells the operator to
exit sessions and retry. A separate root helper adds CHOWN only; DAC_READ_SEARCH
is added when private ancestors require metadata traversal, or after a traversal
failure proves it necessary. It changes directory ownership only, never recursive
ownership or modes, then the unprivileged helper rechecks. Other non-root owners
or a mismatched non-root group refuse with an exact, narrowly scoped host repair
command. No SETUID/SETGID is granted. Session container capabilities and read-only
guidance projections are unchanged. The environment lock serializes Fenced
launches, not arbitrary concurrent changes by running agents.

`fenced check --env E --home-layout [--json]` shows the computed layout only:
path, kind, numeric owner, new-directory mode and origins. It does not inspect or
repair home contents, run a helper, or persist a receipt; it cannot be combined
with `--go`/`--url`. JSON has `version: 1`, `environment`, `computed_only: true`
and `entries`. Successful reporting exits 0; existing check error codes apply.
Session start prints one line with created/repaired counts before attached startup,
and reports specific paths on refusal. No reconciliation state file is written.


## User-owned agent CLI installations

New supported images retain pinned image executables and use image entry-point
wrappers that prefer `~/.local/bin/claude` / `~/.local/bin/codex`, forwarding argv
and exit status. Home-first PATH and native home launchers are unchanged. Wrappers
perform no version probes; missing home `update` requests refuse with installation
guidance. They neither repair nor replace an existing home installation.

Session startup schedules one unprivileged background first-install attempt for
missing native Claude/standalone Codex, with a non-blocking per-home lock, bounded
runtime and one bounded install log. There is no foreground network wait, no
installer output in the attached terminal, no host update schedule, and no Fenced
invocation of updates or daemon startup. Declared home layout owns fixed directory
creation; provider installers own their installation content. Egress policy and
credential files are untouched. Failure leaves image fallback available.

`fenced check --env E --agent-clis [--json]` is exclusive with other check modes.
It uses a networkless helper with read-only home volumes and bounded version
commands, without starting services or installing anything. JSON version 1 has
`name` and `clis`, each with `tool`, `path`, `source` (`home`/`image`) and `version`
(string, or null when unavailable). Exit 0 means both versions were obtained,
including usable image fallbacks; exit 1 means a version is unavailable. Existing
configuration/conflict/lock exit codes remain 2/3/4.
