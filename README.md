# Fenced — reproducible environments for development agents

Fenced runs development agents in isolated Docker sessions. A manifest declares a
workspace, writable story folders, optional read-only context, private home storage,
egress policy and services. An environment owns reusable resources; sessions use them.
The host operator controls infrastructure. Agents have no Docker socket or host
service-start capability.

## Start a project

Install reviewed host code outside agent workspaces, prepare local images and, when
used, configure the external gateway. See [installation](host/INSTALL.md) and
[host preparation](host/README.md).

```sh
fenced init --env project --workspace "$HOME/workspace" --writable stories \
  --context colima --image go-agent-all:latest \
  --proxy-image go-agent-egress-proxy-image:latest --allow .openai.com \
  --gateway-endpoint http://agent-gateway:8080 \
  --context-folder notes="$HOME/project-notes"
# Review ~/.config/fenced/environments/project.yaml and declared capabilities.
fenced create --env project
fenced start --env project
fenced shell --env project
fenced shell --env project --story my-story
```

`init` writes only a manifest. `create` provisions resources stopped and prepares new private homes with Pi and tmux.
Use `create --for-import` to reserve an empty import target instead. `shell` starts
an existing stopped environment when necessary. In a story session only the selected
story subtree is writable; the rest of the workspace is read-only. A host edit to a
context file is visible at `/context/notes`; agents cannot write that mount.

## Host operations

- `fenced import-home --env project --source-volume SOURCE`: one-time copy from a
  quiesced existing volume into a new, empty private home, before first start. Source
  stays read-only and unchanged; retries use a protected journal. No incremental merge.
- `fenced service start|stop|status --env project NAME`: host-only service control.
  On-demand services stay stopped until explicitly started. Service stop leaves agent
  sessions alone; `shell --require-service NAME` gates dependent sessions.
- `fenced stop --env project`: stop services, refusing active sessions unless the
  operator explicitly adds `--sessions`.
- `fenced delete --env project`: retain private volumes and identity. `--purge` removes
  private data. Shared cache pools and gateway providers are separate resources.
- `fenced plan --env project`: short change/action/skill summary without mutation.
  Use `fenced plan --env project --json` for machine-readable output. `model plan --live` exposes
  the complete observation envelope.
- `fenced host-shell`, `exec`, `doctor`, `install`: host tools and protected installation.

JSON-profile commands and selectors are retired with actionable errors; no automatic
conversion runs. Replace `meta` with `shell --env NAME`, `story` with
`shell --env NAME --story PATH`, and `template` with manifest context folders. Existing
Makefile launchers remain a separate legacy workflow pending their retirement.

## Isolation and services

Sessions use a read-only root filesystem, a private writable home, explicitly writable
workspace paths, and an internal network. Proxy egress is an explicit allow list;
`egress: {mode: none}` grants no external egress. Managed services have no host ports,
upstream attachment, host mounts or added capabilities. Gateway connectivity is
per environment. Shared agent homes are forbidden; cache pools hold only Go modules.

Packaged managed-service plugins include OpenBao, Redpanda, Cassandra, XKS test proxy
and FoundationDB. Optional Cassandra can use `start: on-demand`. FoundationDB retains
cluster identity and version-aligned clients; external FoundationDB remains deferred.
XKS is a test TLS/SoftHSM fixture, without SSH in manifest environments.

## Documentation

- [Tutorial: your first environment, step by step](TUTORIAL.md)
- [Install and operate](host/INSTALL.md)
- [Host preparation and builds](host/README.md)
- [Lifecycle and plugin contract](host/SPEC.md)
- [Extras](extras/README.md)
- [Agent connection overview](extras/AGENT.md)

## Container log retention

New Fenced session, egress proxy and managed service containers use Docker's
`json-file` driver with `max-size=10m` and `max-file=3` (about 30 MB per
container, allowing for record boundaries). Old output rotates away; logs are
not an unlimited session transcript. `docker logs` and `fenced shell -- CMD`
output remain available. The retained `bin/run-shell` launcher and OpenBao TLS
service use the same cap. Short-lived helpers and probes are unchanged; the
credential-volume probe continues to disable logging.

Existing containers keep their current log settings until **recreated**; restart
alone does not change them. Log settings do not cause plan/reconcile drift or
automatic recreation. This does not change host Docker daemon configuration.

Emergency recovery is an **operator-only** action, never performed by Fenced:
identify the exact affected container, verify its driver with
`docker inspect --format '{{.HostConfig.LogConfig.Type}}' CONTAINER`, and obtain
its log path with `docker inspect --format '{{.LogPath}}' CONTAINER`. Only for a
confirmed oversized `json-file` log, the operator may run
`sudo truncate -s 0 <exact-json-log-path>` on the Docker host (inside the Colima
VM on macOS). This discards that log's contents. Docker owns these files and
warns that external modification can interfere with logging; normal retention
uses Docker rotation. Never truncate a guessed path or a directory glob.

## Agent CLI home installations

Manifest sessions start a non-blocking first-install worker as the session user.
When missing, it installs native Claude Code and standalone Codex into the shared
private home. It uses a non-blocking home lock, a timeout and one bounded log at
`~/.local/state/fenced/agent-clis/install.log`. It does not update installed copies,
start daemons, change authentication files or wait for the network before opening
the session. A short command session can finish before installation; a later
session retries missing copies. Existing/imported installs are left alone.

The image keeps Claude 2.1.322 and Codex 0.167.2 as fallback. Home-first PATH is
unchanged. `/usr/local/bin/claude` and `/usr/local/bin/codex` also hand over to the
home executable on every call, so a Bash cached image path still uses the home
copy after installation. Native home links remain owned by the upstream installers.
The wrappers do not test versions or repair broken home installations. While a
home executable is missing, ordinary invocations use the image with a notice;
`update` refuses with installation guidance instead of running the image updater.
Images built before this support need an image rebuild; old running sessions
keep their existing image and startup script.

Inside the session, `claude update` and `codex update` use the CLIs' own update
mechanisms, without root. Claude's native updater remains enabled. Codex supports
explicit updates and conditional managed-daemon automatic updates; Fenced does
not start that daemon or schedule updates. Versions are unpinned after the first
install and shared by every session using that environment home.

On the host, `fenced check --env E --agent-clis [--json]` reports each executable's
path, version and source (`home` or `image`). It mounts the home read-only in a
networkless helper, never installs, and does not start services. An unavailable
version fails the check; a working image fallback is a successful check.

Keep the manifest's desired egress permissions explicit. Claude native downloads
use `downloads.claude.ai` (the shell installer itself uses `claude.ai`). Codex uses
`chatgpt.com/codex/install.sh` and `releases.openai.com`; upstream GitHub fallback
may also require `api.github.com`, `github.com` and
`release-assets.githubusercontent.com`. Fenced never broadens the manifest.
Blocked/offline installation leaves the session usable with the pinned copy and
records the failure in the install log. No login is needed for installation.

To reset an installation, the **operator**, inside the intended session, removes
only that CLI's installation directory and its home launcher:

```sh
# Claude installation only; do not remove ~/.claude or ~/.claude.json.
rm -rf -- "$HOME/.local/share/claude"
rm -f -- "$HOME/.local/bin/claude"
# Codex standalone installation only; do not remove ~/.codex itself.
rm -rf -- "$HOME/.codex/packages/standalone"
rm -f -- "$HOME/.local/bin/codex"
```

Remove `~/.local/bin/codex-code-mode-host` only if it is the standalone installer's
link into that removed directory. Do this with the relevant CLI processes exited;
other sessions share these files. Existing shell caches of a removed home path
may need `hash -r`. The next session attempts a fresh install; until it completes,
the image wrapper uses its pinned fallback. Credentials, settings and histories
are separate and must not be deleted to reset an installation.

Upstream references: [Claude setup](https://code.claude.com/docs/en/setup),
[Claude network hosts](https://code.claude.com/docs/en/network-config),
[Codex installation](https://learn.chatgpt.com/docs/codex/cli), and
[Codex commands](https://learn.chatgpt.com/docs/developer-commands?surface=cli).
