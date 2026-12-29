# Optional extras

- [Story setup](story-setup/README.md): host-side JSON-to-worktree request/receipt contract (explicit workspace root); workflow skills are supplied by the owner’s memty context.

Each extra keeps its setup commands, configuration, and documentation in its
own directory. Run its Makefile from the harness repository; consult its README
for dependencies and available overrides.

Extras that build an image use a plain `Dockerfile` in their directory.

For use inside an agent container, start with the [extras overview](AGENT.md),
then read the relevant installed skill for connection and usage instructions.
Manifest guidance descriptors select fragments and skills for each session.
Fenced snapshots them into a protected bundle and projects native discovery paths
read-only, including `$HOME/.agents/skills/<name>/`. Optional `resources.list`
files enumerate supporting regular files. Host setup READMEs stay in the checkout.
New sessions receive fresh snapshots; imported legacy copies are shadowed without
rewriting owner homes. There is no Make refresh/install target. The legacy
`agent-docs.list`/`agent-skills.list` registries remain for source validation.

- [Agent gateway](agent-gateway/README.md): ARM64 `agentctl` for live read-only GitHub/Shortcut access, PR feedback and private PR-description image downloads, protected client configuration, per-manifest enrollment adapter and gateway usage skill.
- [Cassandra](cassandra/README.md): persistent database service, lifecycle, and readiness checks.
- [OpenBao](openbao/README.md): disposable OpenBao 2.7.1 HTTP/TLS services, agent trust/credentials, TokenReview callback routing and optional `bao` CLI.
- [Memty](memty/README.md): reference folders via manifest `/context/<name>`; legacy template installation is retired.
- [Public API agent tooling](agent-public-api/README.md): Java 25, Clojure CLI, host-prepared repo-local dependency caches and offline resolution checks.
- [Public API runtime agent extension](agent-public-api-runtime/README.md): Java 25 only, for running host-built Public API uberjars from the shared checkout.
  Its [local host setup guide](agent-public-api-runtime/SETUP.md) covers schemas, fixed local test credentials, certificates, and build/run steps.
- [FoundationDB](foundationdb/README.md): managed database with persistent private data and aligned clients. New databases use hostname coordinators; existing IP identities remain supported.
- [Redpanda](redpanda/README.md): broker service and agent CLI.
- [KMS](kms/README.md): native agent-process startup guidance; container lifecycle targets are retired.
- [XKS test proxy](xks-test-proxy/README.md): Managed TLS/SigV4 proxy with SoftHSM test keys; no SSH in manifest environments.
- [SSH support](ssh/README.md): historical image-layer sources; XKS SSH setup targets are retired.
- [OpenSSL agent extension](agent-openssl/README.md): agent development libraries.
- [Terraform agent extension](terraform/README.md): Terraform 1.11.4 CLI and the `terraform-exoscale-run` skill for local Exoscale provider testing.
- [Combined agent image](all/README.md): OpenSSL, FoundationDB, Redpanda, Terraform, OpenBao and gateway tooling, plus the Java 25 runtime.

Database service containers and their data volumes are separate from the agent
home volume. Follow each extra's lifecycle instructions to manage them.

The [gateway host-profile lifecycle](agent-gateway/README.md#host-profile-lifecycle)
supports explicit enrollment, readiness and receipt-owned start/stop.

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

For example, add these fields to a manifest (the skill folder must be outside all
agent-writable paths):

```yaml
guidance:
  extras: [kms]
context:
  - name: personal-skills
    source: ~/.agents/skills
    skills: .
feedback: outbox
```

Each owner skill needs a matching folder/name, frontmatter `name` and `description`,
and a nonempty SKILL.md body. Supporting files are copied with it. Symlinks, special
files, writable overlap, unsafe ownership/modes and duplicate/reserved names refuse
the session. Plan output lists skill names and sources without creating a bundle.

Manifest [OpenBao](openbao/README.md) supports test TLS; [KMS](kms/README.md)
guidance includes a command-scoped integration-test helper for external fixtures.

Managed manifest services support service-only reconciliation through host `fenced
create`; `plan` previews compatibility cohorts and `create --sessions` authorizes
only breaking consumers. Packaged `model-capability.json` reconciliation declarations
are conservative: undeclared compatibility is breaking, undeclared online support
is stopped-only. Read the extra's host README for retained data/version restrictions.
Agent connection guides and generated session snapshots remain launch-time views.

Extra descriptors may declare home folders with `home_layout` (path, kind, owner
`session`, mode for new directories). This is structural metadata only, not a
script or content installer. Home destinations in `session_mounts` automatically
contribute mountpoints/parents. See [the host layout contract](../host/SPEC.md#declared-agent-home-layout).
