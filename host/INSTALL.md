# Install protected host code

Use a trusted, clean, committed Fenced checkout to build images and install host code.
Production commands and the gateway helper must execute code outside every agent
workspace. A checkout can remain a development entry point, but is not a protected
installation when agents can write its parent workspace.

## Install a reviewed revision

Install Nix and open a new login shell. Clone/select the revision using host Git:

```sh
git clone https://github.com/jbelo/fenced.git "$HOME/fenced-source"
git -C "$HOME/fenced-source" checkout --detach <reviewed-commit-or-tag>
"$HOME/fenced-source/fenced" install --workspace "$HOME/personal/workspace"
```

`install` archives Git HEAD, not untracked files or runtime state, and refuses tracked
edits. It copies the complete committed source needed by host commands, pinned Nix
inputs, legacy launchers and extra adapters into `~/.local/share/fenced`. This is a
regular operator-owned tree (root 0700, code directories 0755, files 0644/0755), not a
symlink into the checkout or a root-owned Nix package. The installed command still
uses the locked Nix host environment; initial dependency downloads may take time.
It preserves the caller's directory and arguments and never updates flake.lock.
No configuration, credentials, Docker resources, shell profiles or agent homes are
changed by installation. No automatic download/update of Fenced source occurs.

The default destination avoids the old hand-copied `~/.local/lib/fenced` library.
Use `--destination /absolute/protected/path` to choose another location. Registered
manifest workspaces, historical applied record roots, default legacy profiles/settings,
and the source checkout are excluded. Repeat `--workspace PATH` for **every additional
unregistered/legacy agent mount**, including a parent workspace containing the source.
Filesystem modes cannot establish that an unregistered path is not mounted in an agent.
Unsafe/symlinked/writable ancestry and an existing unmanaged destination are refused.

Run the installed copy directly, or put it first on PATH in your own shell setup:

```sh
"$HOME/.local/share/fenced/fenced" --help
export PATH="$HOME/.local/share/fenced:$PATH"
command -v fenced
```

Replace old checkout aliases/symlinks in your shell configuration yourself; an alias
can take precedence over PATH. The installer does not overwrite `~/.local/bin/fenced`.
The checkout may be moved or removed after installation. Keep a separate trusted
checkout for upgrades and builds; run `./fenced install` there after selecting the
next reviewed commit. Running `fenced install` from PATH when it resolves to the
installed copy is refused before invoking Nix or changing the installation. Changing
your working directory does not select a source checkout: invoke that checkout’s
`./fenced install` explicitly. Do not install while Fenced commands or gateway helpers are
running: publication replaces the tree, and imports already in progress are not an
upgrade transaction. The installer serializes competing installs. On repeat, it
preserves the previous tree under `.fenced-previous-<uuid>` beside the destination;
the JSON result reports this path and revision. After successful publication it
keeps only the most recent managed previous copy and removes older verified copies.
Unrecognized or unsafe backup paths are preserved and listed in
`preserved_unverified_paths`; they are not deletion authority. Unpublished staging files created by a failed install are cleaned up;
if interrupted between renames, the previous tree remains at that backup path.

## Point gateway helpers at the installed library

After review, the operator updates only `fenced_lib` in their protected gateway
operator JSON (use the actual absolute home path, not a literal `~`):

```json
{"fenced_lib": "/Users/operator/.local/share/fenced/host/lib"}
```

Keep the other existing operator fields unchanged. The installer prints `fenced_lib`
and refreshes this same path on every install. Do not point it at the workspace,
a symlink or the Nix store. Helpers need Python with PyYAML; use the installed
`fenced exec python3 ...` or its pinned host shell for helper invocations when needed.
The shared interface is [Gateway host-library contract](SPEC.md#gateway-host-library-contract-v1).
The owner performs real installation/configuration after review; tests use isolated HOME.

## Prepare the host and workspace

On a fresh Ubuntu 26.04 ARM64/AMD64 VM, follow [host preparation](README.md#prepare-a-fresh-ubuntu-vm)
to install Docker explicitly; reconnect after changing Docker group membership.
On macOS/ARM64, keep the existing Colima installation and choose its local context.

```sh
mkdir -p "$HOME/workspace/stories"
mkdir -p "$HOME/.config/fenced" "$HOME/.local/state/fenced"
chmod 700 "$HOME/.config/fenced" "$HOME/.local/state/fenced"
"$HOME/.local/share/fenced/fenced" doctor --context default \
  --workspace "$HOME/workspace" --writable stories
```

Clone development repositories as direct children of `~/workspace`, using host Git
authentication. Gateway provider tokens do not authenticate host Git clones or coding
agent logins. The root checkout is read-only to the agent; `stories` contains writable
review/implementation worktrees. Keep Fenced's installation outside this workspace.

## Create a manifest environment

Images must already exist locally. Use the reviewed image build instructions in
[host preparation](README.md#build-base-images-on-a-fresh-host); no lifecycle command
pulls images implicitly. Keep manifests outside every agent-writable workspace.

```sh
fenced init --env project --workspace "$HOME/workspace" --writable stories \
  --context colima --image go-agent-all:latest \
  --proxy-image go-agent-egress-proxy-image:latest --allow .openai.com \
  --gateway-endpoint http://agent-gateway:8080 \
  --context-folder notes="$HOME/project-notes"
fenced create --env project
fenced start --env project
fenced shell --env project
fenced shell --env project --story my-story
```

Use the actual local Docker context (`default` on many Linux hosts). Gateway-enabled
environments require the protected operator/helper configuration described above;
use `--without-gateway` only when intentionally creating a gateway-free environment.
Review the manifest's image tools, egress allow list and capabilities before create.

Context folders are general per-environment policy, not a global template setting.
They appear read-only at `/context/<name>`, reflect live host edits, and cannot overlap
protected host paths or writable workspace subtrees. Context edits apply to new
sessions without recreating services. Keep notes separate from credentials/config.

## Import an existing home explicitly

Use this only for a trusted home source the operator has selected. Save agent/tmux
work and stop all writers to the source before copying; leave it quiescent throughout.
The target must have been created but never started or otherwise populated:

```sh
fenced create --env project --for-import
fenced import-home --env project --source-volume SOURCE_VOLUME
fenced start --env project
fenced shell --env project
```

The named source is mounted read-only and unchanged. The new private home receives
its content and session-user ownership, not its old executor UUID. Imports never
merge into a nonempty home. Declare --for-import at create time to skip Pi/tmux preparation and keep the target
empty; start/shell refuses until import completes. Ordinary create prepares the home
and is therefore not an import target. A completed same-source retry while stopped is a
no-op. A different source is refused.

Copy failures leave a protected journal and keep admission closed. After a process
interruption, use `fenced plan --env project`; if an owned copy helper is still active,
explicitly stop it with `fenced stop --env project --sessions`, then repeat the same
import command. Do not edit the journal, empty the volume manually or switch sources.
Delete retains the imported home; purge is destructive and never needed for switchover.

Import may carry old agent-home connection files. Use the manifest session's supplied
service endpoints/FDB cluster file/XKS CA; verify application configuration before
using the new stack. Do not overwrite credentials or retire the original home as part
of initial migration. This operation imports only the home, not database volumes.

## Commands after JSON-profile retirement

`configure`, `meta`, `story`, `launch`, `template`, `upgrade-agent`, `refresh-service`
and `--profile`/`--state-dir` now return guidance without reading or converting profiles.
Use `init` → `create` (with `--for-import` if importing) → optional `import-home` → `start` → `shell --env NAME`.
Use `shell --env NAME --story PATH` for a story and `host-shell` for host tools.
Image/tools and writable-grant edits use the manifest followed by `fenced create`;
existing sessions keep their original image and mounts, including removed writable
grants. Proxy allow/TCP rule edits also apply through `create` while sessions run.
Rule removals cut existing proxy connections at confirmed proxy quiescence.
Capability edits and proxy mode/image changes still require stop before create.
Use `fenced plan` to preview affected components, sessions and retained grants.

Legacy proxy policy layout is upgraded automatically by `create` once the environment
is fully stopped. Run `fenced stop --env NAME --sessions`, `fenced create --env NAME`,
then `fenced start --env NAME` once. This preserves the environment identity and data;
the stopped proxy address may change. Afterward allow/TCP rule edits apply live.
`exec`, `doctor` and `install` remain available. Existing Makefile launchers are
unchanged until their separate retirement; do not mix their resources with manifests.

## Service, storage and inspection commands

```sh
fenced plan --env project             # short human summary
fenced plan --env project --json      # full envelope for scripts
fenced model plan --live --env project
fenced service status --env project
fenced service start --env project cassandra
fenced shell --env project --require-service cassandra
fenced service stop --env project cassandra
fenced stop --env project                # refuses active sessions
fenced stop --env project --sessions     # explicitly terminates them
fenced delete --env project              # retains private data
```

On-demand service stop leaves sessions running. Private home storage is mandatory;
only Go module caches may use explicit pools. A shared home would allow one environment
to plant startup code in another. See [the lifecycle contract](SPEC.md) for pool,
retention/purge, service readiness, gateway and FoundationDB details.

## Maintain the installation

Commit and review changes before installing. The owner performs real install and
updates the protected gateway operator library path; implementation agents do not.
Install retains only the last previous copy. It does not update running environments
or refresh their agent-home context. Guidance and skills are generated from the manifest at each new session; no Make
home-refresh step is supported.

```sh
fenced host-shell
# Pinned host tools are on PATH; exit returns to the original host shell.
```

## Optional feedback collection (host operator)

Enable `feedback: outbox` in each manifest where agents may submit feedback. It is
`off` by default, changes only new sessions, and does not add egress. `/outbox` is
per-session; collection has intake limits, **not a hard disk quota**. Agent guidance
is in `agent-context.md`; refresh only the intended home after reviewing that source.

Create a protected `~/.config/fenced/hub.yaml` (operator-owned, not writable by agents):

```yaml
version: 1
workspace: /absolute/path/to/your/hub-workspace
remotes: []
```

The workspace must already exist. Collection writes only its `inbox/`; no path is
inferred from cwd. Use `--hub-config /scratch/config.yaml` for isolated tests.
Run `fenced collect` on demand, then `fenced collect --status` for read-only cached
results. Status never contacts Docker/SSH or creates state. Remote inventory carries
its observation timestamp; it is not live health. Rejected proposals are reported,
not auto-promoted. Status exit 0 does not mean the last collection succeeded.

During collection, empty session outboxes and their session metadata are pruned only
when read-only Docker checks confirm the session container no longer exists. Stopped
containers, nonempty outboxes and interrupted capture jobs retain their metadata.
If Docker is unavailable, collection still works and housekeeping is skipped. Pending
and rejected items retain their embedded provenance; `--status` never runs cleanup.

Collector state is under `~/.local/state/fenced/feedback/`; per-environment snapshots,
provenance and rejections are under that environment's `feedback/`. Do not edit these
while collecting. Interrupted deliveries retry using IDs. If a publication is marked
ambiguous, preserve the private receipt and inbox file, stop concurrent curation and
review the recorded destination/content before repair; do not delete the receipt to
force a new ticket. Normal curation after a completed receipt may move/edit/delete the
ticket without it being filed again. `delete --purge` refuses collectable outbox/pending drafts (ignored `.tmp` staging
entries do not block purge and are removed);
collect them first. Purge removes rejected/collected source data, not hub tickets or
hub dedup receipts. Rejected storage has no automatic expiry.

### Remote pull and forced command

On the hub, add a unique `name` and SSH `target` alias to hub.yaml. Use a dedicated key
per remote and an operator-managed SSH config alias containing HostName, User,
IdentityFile and IdentitiesOnly yes. Verify the host key independently and record it
before collecting: collect uses BatchMode and StrictHostKeyChecking=yes. It never
creates keys, accepts new host keys or asks agents for credentials.

The remote needs the reviewed, installed Fenced plus manifest environments. The
operator restricts the dedicated public key in authorized_keys, for example:

```text
restrict,command="/home/operator/.local/share/fenced/fenced collect --export" ssh-ed25519 <dedicated-public-key>
```

Use the actual absolute installed launcher path, outside every agent-writable
workspace. Do not interpolate SSH_ORIGINAL_COMMAND into a shell; the forced command
is fixed and the exporter ignores that variable. `restrict` disables PTY, forwarding
and agent forwarding. The hub invokes `ssh <alias> 'fenced collect --export'`; the
forced command governs execution. Remote export needs no hub.yaml and does not pull
other remotes. Acknowledgements arrive on stdin of that same process; do not grant
another unrestricted command or a remote write path. JSONL stdout is protocol only;
configure the SSH account so login startup scripts do not print banners to stdout.

The first successful exchange pins the source-host UUID and target under protected
hub state. A changed identity/target requires operator review; never automatically
reset pins on connection failure. Unreachable remotes are reported and retried; other
sources still collect. Fake-transport tests are not evidence of remote VM readiness.

### Optional macOS timer

Only after on-demand collection succeeds, explicitly install a timer from a reviewed
installed launcher (not from a workspace checkout):

```sh
fenced collect --timer install --launcher "$HOME/.local/share/fenced/fenced" --interval 300
fenced collect --status
fenced collect --timer remove
```

Installation creates `~/Library/LaunchAgents/dev.fenced.feedback.collect.plist`,
loads it using launchctl, and records its exact content for safe repeat/removal.
`StartInterval` invokes only on-demand collect; RunAtLoad is false. Logs go to
`~/Library/Logs/FencedFeedback/`. The same hub lock prevents overlap. No shell is used
in ProgramArguments. This timer requires macOS and a logged-in GUI domain. Changes to
the timer config require remove then install; unmanaged/modified files are refused.
Removal unloads this exact managed label and removes its plist/receipt; it preserves
logs, drafts and tickets. Status reports recorded timer state without invoking
launchctl, so external manual launchctl changes may make that cached state stale.

## Fresh homes and Pi updates

Ordinary `create` prepares a newly allocated private home using the pinned default in
`scripts/pi-version` and the existing tmux-config installer. Host-owned preparation
containers download Pi; agent-session egress is unchanged. Existing, retained and
imported homes are never refreshed automatically, even after a pin bump. The pin is
only a fresh-home starting point; Pi may subsequently update itself in its writable home.

All sessions of an environment share the home. Update Pi inside a session when desired;
there is no host upgrade command and no need to stop other sessions for that workflow.

### Bumping the Pi pin

From the checkout, edit `scripts/pi-version`, run the check, then commit:

```sh
host/checks/pi-pin-check
```

Uses the checkout’s pinned Nix host tools (including Python/PyYAML). Requires
Docker/Colima and an existing `go-agent-all:latest` image; Pi preparation needs registry network access. The script creates a unique
`smoketest-pi-pin-*` environment and synthetic HOME/workspace, installs the pin plus
tmux config, and verifies native Pi instruction loading and CLI RPC discovery of
`kms-connect` and `kms-run`. It purges its resources and removes its fixture even
on a failed check; cleanup failure preserves the scratch state and prints its path.
It never reads an agent home or modifies another environment. `--context` and
`--image` select another explicitly chosen scratch runtime/image. This is a checkout
check, not an installed lifecycle command. A changed Pi discovery API fails the check
and must be reviewed before accepting a new pin.

## Make responsibilities and selected-environment checks

Make retains image builds, isolated image checks and Public API dependency caches.
Legacy lifecycle, logs/client, schema-init, home install, KMS-container and XKS SSH
targets are failure-only compatibility stubs. Root `make install` and `make clean`
also refuse. They never delegate to Fenced or touch default legacy resources.
Update external scripts explicitly; the repository cannot enumerate private callers.
Use checkout `./fenced install` for installation, explicit manifest lifecycle commands
for resources, and host-approved cleanup for obsolete legacy state.

```sh
fenced check --env E
fenced check --env E --url https://concrete.allowed.example/ --go --json
```

Check requires an already-started, reconciled environment. It verifies ownership,
internal network configuration and acknowledged proxy policy, then probes unlisted
CONNECT denial, bounded exact allowed HTTPS hosts and direct bypass against each
reachable target. Direct probes use a public IPv4 address resolved on the proxy,
so absent external DNS on the internal network does not mask a bypass. No public
IPv4 address means INCONCLUSIVE. Probes have read-only roots, temporary caches and no home, workspace
or credential mounts. They are removed by exact ID. It never starts services or
changes egress policy. Origin HTTP errors still prove a completed TLS connection;
proxy denial, DNS failures and timeouts are reported separately. An unavailable
allowed origin is inconclusive, never proof that policy works.

Only eight exact targets are sampled. Wildcard rules need an explicit allowed HTTPS
`--url` (no credentials/query/fragment/custom port); uncovered wildcard and non-HTTPS
TCP rules are SKIP. `egress:none` checks isolation and skips proxy probes.
`--go` downloads fixed public `golang.org/x/text@v0.14.0` with disposable caches,
GOTOOLCHAIN=local and no private module configuration. The manifest must permit
proxy.golang.org, sum.golang.org and storage.googleapis.com; no access is added.
PASS/FAIL/SKIP/INCONCLUSIVE results have bounded reasons, without bodies or secrets.
JSON is `{version: 1, name, checks: [{check, status, reason}], summary}`. Exit codes:
0 applicable checks passed (inspect SKIPs), 1 failure/inconclusive, 2 invalid input,
3 lifecycle/ownership conflict, 4 busy. This is diagnostic sampling, not certification.

Optional Cassandra initialization is documented in the
[Public API setup guide](../extras/agent-public-api-runtime/SETUP.md).

## Proxy policy permission compatibility

After installing this Linux policy-access fix, directory-mounted proxies in existing
environments need no replacement or session stop. The next explicit `fenced create
--env E` or `fenced start --env E` validates and prepares the policy-only readable
projection; with no manifest edit, permissions alone do not restart/reload the proxy.
`fenced plan --env E` reports this preparation without changing files. Do not chmod
state manually or change umask: executor state stays private, and only the read-only
consumer projection receives 0755/0444 modes. Installation alone changes no environment.
Older single-file proxies still need their existing one-time stopped layout migration.

The proxy image must return valid UTF-8 from Squid's active-config manager endpoint.
The VM's existing Squid 5.7 validation image returned malformed bytes in scratch
checks; Fenced refuses the acknowledgement and keeps the proxy fenced. A disposable
Debian 13/Squid 6.13 image passed the same checks. This change does not replace any
installed image: verify a compatible proxy image before rolling out live policy edits.

## Extended keys in existing homes

Fresh homes receive the shipped tmux config with `extended-keys on` and the
`xterm*:extkeys` and `tmux*:extkeys` terminal features. `on` forwards extended keys
when applications request them; it is deliberately not `always`.
Existing/imported homes retain their own `~/.tmux.conf`; installation does not
rewrite them. The owner may run this one-line fix **inside the affected agent
session** to persist both features and load them into its current tmux server:

```sh
printf '%s\n' "set -as terminal-features 'xterm*:extkeys'" "set -as terminal-features 'tmux*:extkeys'" >> ~/.tmux.conf && tmux set -as terminal-features 'xterm*:extkeys' && tmux set -as terminal-features 'tmux*:extkeys'
```

Detach and reattach the inner tmux client afterward; features are determined on
attach. Retain `set -s extended-keys on` in custom configs (not `always`). This
allows both the current forced xterm terminal type and a future tmux terminal type.
The outer terminal/host tmux must also support extended keys, and the application
must request them. Check the reattached client with
`tmux display-message -p '#{client_termfeatures}'` for `extkeys`.

To discover this machine's declared and recorded environments, run `fenced list`
(or `fenced list --json` for the version 1 format documented in SPEC.md). This
read-only inventory writes no state and lists disk names even without Docker.
Row diagnostics do not change its successful exit code; unknown state is not
proof that resources are absent. NEEDS-CREATE reports applicable planner changes,
not an unfinished operation journal (which appears in NOTES).
