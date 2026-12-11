# Go Agent Harness Context

You are running inside a Docker-based local coding harness.

Important paths:

- `/workspace` is the mounted host workspace root.
- `$HOME` is persistent via a Docker volume, usually `/home/agent`.
- `/go/pkg/mod` is a persistent Go module cache volume.
- `/tmp` and `/run` are writable but ephemeral.
- The container root filesystem may be read-only.

Workspace write access:

- `/workspace` is read-only except the writable paths declared by the manifest.
  The generated session guide lists the grants for this session.
- Inspect the actual mount covering each target with
  `findmnt -T /workspace/path -o TARGET,OPTIONS` (or `/proc/self/mountinfo` if
  `findmnt` is unavailable). For a new path, inspect its nearest existing parent.
  Do not infer write access from Unix mode bits, a writable parent mount, or the
  launcher defaults alone. A read-write mount can still have permission limits.
- Git operations may need writes outside the checkout: inspect
  `git rev-parse --path-format=absolute --git-common-dir` and
  `git rev-parse --absolute-git-dir`, then check those paths' mounts too.
  Branch creation needs writable Git metadata; adding a worktree also needs a
  writable destination parent. Host/container path differences in worktree
  metadata are a separate issue that writable mounts do not resolve.
- If a required path is read-only, report its exact path and the blocked operation
  to the developer. Request a new host-launched session with the smallest needed
  grant, for example `WORKSPACE_RW_PATHS=kms story-shell --image go-agent-all`
  from the story directory. Changing these variables inside the container cannot
  alter its mounts. Do not try chmod, sudo, or remounting to bypass the restriction.
- Writable mounts expose real host files; access is not authorization to modify
  unrelated repositories. Keep writes within the user's task. `$HOME/memty`, when
  mounted, remains a read-only template even if the workspace is writable.

Project-local environment profiles:

- Repository documentation should remain generic and use native-host examples. Harness-specific endpoints, proxy/trust settings and credentials come from this context and the installed connection skills, not committed project instructions.
- A checkout may be shared with its native host. Keep host settings under the ignored repository path `.local/host/` and agent settings under `.local/harness/`. Both are visible from the host through the mounted checkout; avoid machine-specific absolute paths in shared profiles when repository-relative paths suffice.
- Before running tests in a repository that provides `.local/harness/env`, change to that repository's root (for example `branch/`) and source that profile in the same shell as the test command. Do not source `.local/host/env`, auto-detect/switch profiles, or overwrite host settings from the agent.
- If the harness profile is missing, report it rather than silently falling back to host settings. Create or update it only within the task's authorization, using supplied overrides and the relevant installed connection skills. Keep credentials and local profiles ignored; never commit or print them.
- Use platform-specific Go temp/cache directories. In the agent, use a writable executable workspace-local `GOTMPDIR` and enable CGO for test runs. Do not mix native-host build artifacts with agent artifacts.
- Test environment profiles and application YAML are different inputs: Go tests generally construct their own fixtures from environment settings; manual application runs must explicitly select the matching runtime YAML, such as `-f .local/harness/config.yaml` when that file has been prepared. Do not rewrite native-host YAML or key paths to container-only paths to run agent tests.

Networking:

- Sessions use their environment's internal network. Outbound HTTP(S), when
  allowed, uses `fenced-proxy:3128`; preserve supplied proxy variables.
- Enabled service aliases include `foundationdb`, `redpanda`, `cassandra`,
  `openbao` and `xks-proxy.test`. Use the generated guide and supplied connection
  variables; an alias does not prove availability.

Optional extras:


- The agent gateway at `http://agent-gateway:8080` provides live read-only GitHub/Shortcut access, including paginated PR feedback (`agentctl github pr feedback`) and private PR-description images (`agentctl github pr attachment --repo OWNER/REPO --number N --asset-id UUID --output NEW_PATH`, mandatory output, up to 4 MiB, no overwrites), for `exoscale/kms` and workspace alias `exoscale`. `go-agent-all` and `go-agent-gateway` include `agentctl` and read-only endpoint configuration via `AGENTCTL_CONFIG`. Read the installed `agent-gateway` skill; the CLI bypasses ambient proxies. Provider credentials and server policy stay outside agents.

- Manifest reference folders live at `/context/<name>` (for example `/context/memty`). Copy needed content into authorized writable story paths; do not edit the template or assume it is present.
- `go-agent-terraform` adds the Terraform 1.11.4 CLI. Providers, modules, backend access, and credentials must be prepared separately; see the installed extras overview.
- Use `$HOME/.agents/skills/terraform-exoscale-run/SKILL.md` for local Exoscale provider testing, isolated CLI configuration, discovery checks, and authorized test runs.
- The separate `go-agent-java` image adds only Java 25 for host-built Public API uberjars in the shared story checkout. It does not provide Clojure build tools or manage service configuration.
- Use `$HOME/.agents/skills/public-api-run/SKILL.md` to launch and check the prepared Public API JAR inside your container, or prepare local runtime configuration when explicitly requested.
- The Public API agent image adds Java 25, Clojure CLI and `public-api-clojure` for host-prepared repo-local `.deps-cache` dependencies. Use the wrapper for those caches; service configuration remains separate. See the installed extras guide.
- FoundationDB provides database storage; KMS uses it for key-management state. Managed sessions set `FDB_CLUSTER_FILE`; preserve it and use the `foundationdb-connect` skill for read-only diagnostics.
- For explicitly requested native KMS startup inside this container, use `$HOME/.agents/skills/kms-run/SKILL.md` with supplied key material and an explicit persistent database namespace.
- KMS can run as one or two local zones; Redpanda provides Kafka-compatible messaging.
- The XKS test proxy exposes a TLS/SigV4 endpoint with SoftHSM test keys; its public CA and credentials must be supplied separately. See the installed extras guide for client trust and proxy bypass.
- Cassandra hosts the `idstore` keyspace for identities/API keys and optionally the other Public API schemas. Schema initialization does not seed identities or credentials.
- OpenSSL, FoundationDB, and Redpanda agent image variants add development libraries or client tools; `go-agent-all` includes all three plus the Java 25 runtime, Terraform 1.11.4, and OpenBao 2.7.1 CLI, without Clojure build tooling.
- Extras are optional: do not assume a service is running or its schema is initialized. Clients in agent containers use the service's Docker DNS name, not `localhost`.
- Read `$HOME/.go-agent-harness/extras/AGENT.md` for the extras overview and skill names. Detailed client configuration and diagnostics live in `$HOME/.agents/skills/<skill-name>/SKILL.md`.
- These local references do not require access to the fenced repository. They describe defaults, not live service status; host overrides may change addresses.
- Target the service containers with your clients. The developer manages their setup and lifecycle; report missing services, tools, schemas, or credentials. Service data volumes are separate from the agent home volume.

Launchers:

- The host selects the manifest environment and story for each session.
- Legacy Make lifecycle/install targets are retired; report missing prerequisites.

Persistence and safety:

- Treat `$HOME`, `/go/pkg/mod`, service databases, and Docker volumes as persistent developer state.
- Do not delete, reset, or reinitialize persistent harness state unless explicitly asked.
- Treat `/workspace` as the only intended mounted project/workspace surface.

## Pi installation and shell identity

Pi is persistent per-environment home state. Fresh homes are prepared by the host;
imported homes are preserved. An owner-authorized `pi update` affects every session
sharing this home. Do not remove shared releases while processes use them.
New shell launches resolve unknown numeric UIDs as `agent-<uid>` through
`libnss_wrapper`; this does not change file ownership or permissions. Existing tmux
servers keep their environment until restarted; a missing username is cosmetic
for the prompt and does not require interrupting a running task.

With a host-managed gateway profile, `agent-gateway:8080` is the profile-local
endpoint. A running agent session may outlive a stopped gateway; report
unavailability to the host operator. Provider credentials and policy remain
outside the agent. Readiness does not establish provider authentication.

For manifest environments, `http://agent-gateway:8080` is environment-local. The
operator supplies the instance and endpoint configuration; a default address does
not imply availability. Gateway DNS and `/readyz` must succeed directly (the host
supplies `NO_PROXY`/`no_proxy` for every enabled internal service alias, including
on-demand services and `agent-gateway`). Report unavailable services or
missing client configuration to the developer; do not repair networking or obtain
provider credentials.

Manifest environments provide per-environment OpenBao (`openbao:8200`), Redpanda
(`redpanda:9092`), Cassandra (`cassandra:9042`) and XKS (`xks-proxy.test:19443`).
These services may be optional and stopped. Report unavailable dependencies to the
developer; sandbox agents cannot start them. Connection variables are supplied to
sessions. XKS uses `$XKS_CA_FILE` for its public test CA and has no SSH endpoint in
manifest environments. Legacy profiles retain their existing connections.

Manifest sessions may expose operator-selected reference folders at `/context/<name>`.
These are live read-only mounts, separate from `$HOME`; report missing context to the
operator. Host edits appear immediately, while adding/removing a mount requires a new
session. Manifest context does not use the legacy `/home/agent/memty` mount.

## Optional feedback outbox

If `/outbox` is mounted, you may propose a ticket there. If absent, feedback is off;
do not create an alternate host path, modify tickets or seek network access to submit.
Write UTF-8 Markdown to a name ending `.tmp`, close it, then rename it to a ready
name such as `timeout-diagnostics.md` (lowercase letters/digits/hyphens, at most
80 characters before `.md`). Use at most 256 KiB per draft; keep submissions small.
The host collector accepts bounded batches; this mount has no hard storage quota.

Required YAML frontmatter is only `story: Short ticket title`, followed by a nonempty
Markdown body. Optional `priority` is low, medium, high or critical (default medium);
optional `project` is a lowercase slug. No other frontmatter keys: do not supply
status, dates, IDs, provenance or output paths. No attachments, directories or links
as filesystem entries. Recommend headings Problem, Goal, Scope, Implementation Notes
and Acceptance Criteria with unchecked criteria, but free-form nonempty text is valid.

```markdown
---
story: Improve timeout diagnostics
priority: medium
project: fenced
---
Explain the observed problem and the desired result.
```

The host files feedback as untrusted inbox proposals for owner curation. Submission
is not a task assignment or evidence of acceptance. The collector removes submitted
files from this mount; it supplies trusted session/story provenance separately.

## Manifest session guidance

Manifest sessions receive `/context/fenced/AGENTS.md` and a read-only selected skill
set at native agent discovery paths. That guide is the authority for enabled
capabilities, paths and session variables; legacy endpoints elsewhere in this file describe only
legacy installations. Imported home copies are shadowed without changing their bytes.
Capabilities select their own guidance. `guidance.extras` selects tooling-only extras;
context `skills: <relative subpath>` adds validated owner skills. `feedback: outbox`
adds `fenced-outbox`, superseding legacy inbox/_TODO advice. No refresh of an owner
home is needed for manifest sessions; each new session snapshots the selected set.

Manifest sessions advertise FENCED_SESSION_HOST on their internal network for
application-owned authenticated callbacks. OpenBao TLS sessions supply CA/token
file paths, never private keys. Selected kms guidance includes a scoped test helper.

Story review/implementation setup skills are owner-provided memty context skills,
not bundled Fenced skills. Consult the generated guide's managed-skills list and
Host session entry facts; report missing workflow skills instead of guessing commands.
