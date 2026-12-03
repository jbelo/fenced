# Extras overview for agents

Optional services share `go-agent-internal-net` with your agent container.
The developer manages their setup; report missing services, tools, schemas, or
credentials. Defaults below may be overridden and do not imply a running service.
Use Docker DNS for sibling containers; `localhost` is your agent container.

Read the relevant skill at `$HOME/.agents/skills/<skill-name>/SKILL.md`.
These installed files are self-contained; access to the fenced checkout is not needed.

| Extra | Purpose / default endpoint | Skill |
| --- | --- | --- |
| Story setup | Prepare story briefs and JSON requests under `/workspace/stories`; await host Git and tmux setup receipts | `story-implementation-setup`, `story-review-setup` |
| Agent gateway | Live GitHub/Shortcut reads including PR feedback and private PR-description images (`github pr attachment`, mandatory `--output`, 4 MiB, no overwrites; `exoscale/kms`, workspace `exoscale`); `http://agent-gateway:8080`; `agentctl` in gateway/all images | `agent-gateway` |
| Cassandra | Identities/API keys in `idstore`; `go-agent-cassandra:9042` | `cassandra-connect` |
| OpenBao | Disposable secrets API: HTTP `go-agent-openbao:8200`; separate verified TLS `go-agent-openbao-tls:8443`, CA/token in `$HOME/.openbao-test/` | `openbao-connect` |
| FoundationDB | Database storage; preserve `FDB_CLUSTER_FILE` in managed sessions; legacy default `$HOME/.fdb.cluster` | `foundationdb-connect` |
| KMS | GVA: `http://go-agent-kms-gva2:8080`; FRA: `http://go-agent-kms-fra1:8080` | `kms-connect` |
| Native KMS | Requested process startup with supplied binary/material and explicit FDB namespace | `kms-run` |
| Terraform | Local provider testing, SDK discovery, authorized plans and test runs | `terraform-exoscale-run` |
| Redpanda | Kafka-compatible broker; `go-agent-redpanda:9092` | `redpanda-connect` |
| XKS test proxy | TLS/SigV4 test keystore; `https://xks-proxy.test:19443`; authorized root SSH | `xks-test-proxy-use` |
| Public API runtime | Run a host-built JAR; prepare local config when explicitly requested | `public-api-run` |
| Public API tooling | Clojure CLI with host-prepared repo-local dependency caches | `public-api-clojure` |

Image additions are separate from services: OpenSSL adds development libraries,
FoundationDB adds clients, and Redpanda adds `rpk`. `go-agent-java` adds Java 25;
`go-agent-all` combines these tools with the Java runtime, Terraform 1.11.4, and OpenBao 2.7.1 `bao`, without Clojure tooling.
Check tool availability before assuming it exists.
Manifest sessions may expose a Memty reference folder at `/context/memty` when the operator declares that name. Legacy Makefile launchers instead use read-only `$HOME/memty`.
Read its guidance and copy only needed template content into an authorized
writable story directory, preserving existing files. It contains project-specific
references and skills, not just empty templates. Report a missing mount to the
developer; it is optional and its nested skills are not installed globally.
`go-agent-terraform` adds Terraform 1.11.4 (`terraform version`). Providers,
modules, backend access, and credentials are project-specific prerequisites;
the default egress proxy does not allow Terraform registry/release downloads.
Report missing prerequisites to the developer.

Service data and the agent home are persistent state. Do not reset them unless
asked. This overview and installed skills are refreshed from repository sources;
keep personal notes elsewhere.

With a host-managed gateway profile, `agent-gateway:8080` is the profile-local
endpoint. A running agent session may outlive a stopped gateway; report
unavailability to the host operator. Provider credentials and policy remain
outside the agent. Readiness does not establish provider authentication.

Story setup sessions expose `FENCED_HOST_WORKSPACE` and, for profile launches,
`FENCED_HOST_CHECKOUT` as host-path metadata for exact host handoff commands.
These paths do not grant host access; follow the installed story setup skill.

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

## Manifest session guidance

Manifest sessions receive `/context/fenced/AGENTS.md` and a read-only selected skill
set at native agent discovery paths. That guide is the authority for enabled
capabilities, paths and session variables; legacy endpoints elsewhere in this file describe only
legacy installations. Imported home copies are shadowed without changing their bytes.
Capabilities select their own guidance. `guidance.extras` selects tooling-only extras;
context `skills: <relative subpath>` adds validated owner skills. `feedback: outbox`
adds `fenced-outbox`, superseding legacy inbox/_TODO advice. No refresh of an owner
home is needed for manifest sessions; each new session snapshots the selected set.

Manifest OpenBao optionally uses TLS and read-only CA/token files. The selected
kms-run skill provides a scoped helper for requested four-dependency test runs;
FENCED_SESSION_HOST identifies callbacks inside this environment only.
