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
