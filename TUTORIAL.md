# Fenced tutorial

This tutorial takes you from nothing to an agent working safely in a story folder. It
takes about an hour, most of it building images. Each step says what to run, what you
should see, and why it matters.

You need a Mac with Colima, or an Ubuntu 26.04 machine (ARM64 or AMD64) with Docker. You
should be comfortable with a terminal and Git. You don't need to know Docker networking.

## 1. What Fenced does

A coding agent is useful, but you don't want it to have your whole machine. Fenced runs
agents in Docker containers that can see your code without being able to damage it:

- the workspace is mounted **read-only**, except for the folders you choose (usually one
  story folder);
- the network goes through a **proxy with an allow list**, or there is no network at all;
- the agent has its own **private home**, not yours, and no Docker socket;
- extra folders you want it to read (notes, specs) are mounted **read-only** at `/context`;
- services it needs (databases, queues) run next to it, controlled only by you.

Three words are used everywhere, so learn them first:

| Word | What it is | Where it lives |
|---|---|---|
| **Manifest** | A file that says what you want: workspace, image, allow list, services. | `~/.config/fenced/environments/<name>.yaml` |
| **Environment** | What Fenced builds from a manifest: proxy, networks, home volume, services. | Docker, plus state in `~/.local/state/fenced/` |
| **Session** | One agent container using an environment. You can run several at once. | Docker; gone when you exit |

The name of the manifest file is the name of the environment: `project.yaml` gives the
environment `project`.

An environment goes through these states, and `fenced plan` always tells you which one
it is in:

```text
absent --create--> created --start--> running --stop--> stopped
                                         ^                 |
                                         +------start------+
running/stopped --delete--> retained (data kept) --delete --purge--> absent
```

## 2. Install Fenced

Fenced is installed from a Git checkout you have reviewed, into a protected folder that
no agent can write to. The checkout uses [Nix](https://nixos.org/download/) for its own
tools, so install Nix first and open a new terminal.

```sh
git clone https://github.com/jbelo/fenced.git "$HOME/fenced-source"
cd "$HOME/fenced-source"
git log --oneline -1          # the revision you are about to trust
./fenced install --workspace "$HOME/workspace"
```

`--workspace` names every folder that agents will see, so the installer can make sure it
never installs into one of them. Repeat it for each such folder.

The result is printed as JSON; `revision` is what you installed. Put the installed copy on
your `PATH` (add this line to your shell profile):

```sh
export PATH="$HOME/.local/share/fenced:$PATH"
fenced --help
```

To upgrade later, pull and review in `~/fenced-source`, then run `./fenced install`
there again. Running `fenced install` from the installed copy is refused on purpose.

On a fresh Ubuntu machine, Docker can be installed for you; read the plan before applying
it ([details](host/README.md#prepare-a-fresh-ubuntu-vm)):

```sh
bash host/bootstrap-ubuntu.sh --grant-docker-access          # shows the plan
bash host/bootstrap-ubuntu.sh --apply --grant-docker-access  # does it; then log in again
```

## 3. Prepare a workspace

Agents work in one workspace folder. Repositories sit at its top level and are
read-only to agents; each piece of work gets a folder under `stories/`, which you make
writable.

```sh
mkdir -p "$HOME/workspace/stories"
mkdir -p "$HOME/.config/fenced" "$HOME/.local/state/fenced"
chmod 700 "$HOME/.config/fenced" "$HOME/.local/state/fenced"
git clone <your-repo> "$HOME/workspace/my-repo"
```

Check that the machine is ready. Use `colima` on a Mac and usually `default` on Linux
(`docker context ls` shows the names):

```sh
fenced doctor --context colima --workspace "$HOME/workspace" --writable stories
```

Every line should pass. Doctor only looks; it never changes anything.

Keep Fenced itself, your manifests and any credentials **outside** the workspace. Fenced
refuses to use a manifest stored inside a folder an agent can see.

## 4. Build the images

Fenced never downloads images by itself: you build them once, and every environment says
which ones it uses. You need an **agent image** (the tools the agent gets) and a
**proxy image** (Squid). From your checkout:

```sh
python3 host/build-images.py --context colima \
  --agent-tag fenced-agent:local --proxy-tag fenced-proxy:local \
  --debian-image debian:13-slim \
  --output "$HOME/fenced-build-evidence"
```

That prints the plan. Add `--apply` to build. `--debian-image debian:13-slim` gives
the proxy Squid 6; Fenced refuses the Squid 5.7 build on Linux because it reports its
configuration incorrectly. The output folder keeps a receipt of exactly what was built.

Check the images exist:

```sh
docker image ls fenced-agent:local
docker image ls fenced-proxy:local
```

(If you already have agent images, for example `go-agent-all:latest`, use those names
below instead.)

## 5. Create your first environment

### Write the manifest

`fenced init` writes a manifest for you. It never creates containers and never
overwrites an existing manifest.

```sh
mkdir -p "$HOME/project-notes" && echo "Use small commits." > "$HOME/project-notes/conventions.md"

fenced init --env project \
  --workspace "$HOME/workspace" --writable stories \
  --context colima \
  --image fenced-agent:local \
  --proxy-image fenced-proxy:local \
  --allow .anthropic.com --allow .openai.com \
  --context-folder notes="$HOME/project-notes" \
  --without-gateway
```

What each option means:

- `--writable stories`: agents may write only under `stories/`. Everything else in the
  workspace is read-only.
- `--allow`: hosts the agent may reach through the proxy. A leading dot means the domain
  and all its subdomains. Add the model providers your agent needs, and nothing else yet.
- `--context-folder notes=PATH`: a folder the agent reads at `/context/notes`. The folder
  must exist. Your edits to it show up in sessions straight away.
- `--without-gateway`: no access to GitHub or Shortcut through the agent gateway. Section
  11 explains the gateway; leave it out for now.

Open `~/.config/fenced/environments/project.yaml`. `init` writes it as JSON, which is
valid YAML, so you can keep it like that or rewrite it in YAML style. Either way it looks
like this:

```yaml
version: 1
runtime: {context: colima}
workspace:
  root: /Users/you/workspace
  writable: [stories]
image: {reference: fenced-agent:local, tools: []}
storage: {agenthome: private, gomodcache: private}
egress:
  mode: proxy
  image: fenced-proxy:local
  allow: [.anthropic.com, .openai.com]
  tcp: []
capabilities: {}
context:
  - {name: notes, source: /Users/you/project-notes}
```

This file is the source of truth. From now on you change the environment by editing it
and letting Fenced apply the difference.

### Check it, then build it

```sh
fenced validate --env project      # exit 0 means the manifest is valid
fenced plan --env project
```

`plan` never changes anything. For a new environment it says:

```text
- project [absent]: * (new-environment)
- Actions/blockers: run create, then start (or shell); *: create [environment]; sessions none
```

Now create and start it:

```sh
fenced create --env project
fenced start --env project
fenced plan --env project
```

`create` makes the networks, the proxy, a private home volume (with Pi and tmux
installed) and a Go module cache, all stopped. `start` brings them up and checks they are
ready. The plan now says `project [running]: no manifest changes`.

If you have one manifest only, you can leave out `--env`; you can also set
`FENCED_ENV=project`.

## 6. Open sessions

### A workspace session

```sh
fenced shell --env project
```

You are now inside a container, in tmux, in `/workspace`. Try:

```sh
whoami                          # agent-<your uid>, not you
ls /workspace                   # your repos and stories/
touch /workspace/my-repo/x      # Read-only file system
cat /context/notes/conventions.md
ls /context/fenced              # guidance Fenced generated for the agent
exit
```

`/context/fenced/AGENTS.md` is written for the agent: it describes its mounts, allow list
and services, so you don't have to explain them in every prompt.

### A story session

A story session makes **one** story folder writable and starts there. This is the normal
way to give an agent a task.

```sh
mkdir -p "$HOME/workspace/stories/sc-first-task"
fenced shell --env project --story sc-first-task
```

Inside:

```sh
pwd                             # /workspace/stories/sc-first-task
echo hello > note.txt           # works, and appears on your machine at once
touch /workspace/stories/x      # refused: only this story is writable
```

`--story` takes a name under `stories/` (a trailing slash from tab completion is fine) or
a path. It cannot reach outside `stories/` or the writable folders, even through symlinks.

Useful variations:

```sh
fenced shell --env project --story sc-first-task --no-tmux     # plain shell
fenced shell --env project --story sc-first-task -- make test  # run one command, then exit
```

Start your agent inside the session as you would anywhere else (`claude`, `codex`, `pi`,
...). Its login and settings live in the environment's private home, so you log in once
per environment, not once per session. All sessions of an environment share that home.

## 7. Control the network

### See what is allowed

Inside a session:

```sh
curl -sS -o /dev/null -w '%{http_code}\n' https://api.anthropic.com   # reaches it
curl -sS -o /dev/null -w '%{http_code}\n' https://github.com          # 000: refused
```

Requests go through the proxy (`https_proxy` is set for you). There is no way around it:
the session's network has no route to the internet except through the proxy.

From your own terminal, `fenced check` tests the rules properly:

```sh
fenced check --env project
```

```text
PASS isolation: Owned resources and internal network configuration match the manifest
PASS policy: Active proxy access program matches the manifest generation
PASS denied-connect: Proxy rejected unlisted CONNECT
SKIP wildcard:.anthropic.com: Supply --url for a concrete permitted HTTPS host
```

A `SKIP` for a wildcard rule means "give me a real address to try":
`fenced check --env project --url https://api.anthropic.com/`. If your agent writes Go,
add `--go` once you have allowed `proxy.golang.org`, `sum.golang.org` and
`storage.googleapis.com`.

### Change the allow list

Edit the manifest, preview, apply:

```sh
# add github.com to egress.allow in project.yaml, then:
fenced plan --env project
fenced create --env project
```

The plan says the change is applied in place (`egress (in-place)`) and that sessions
keep running. `create` on an existing environment means "make it match the manifest".
New rules work at once in open sessions. Removed rules also cut connections that are
already open.

If you want no network at all, use `egress: {mode: none}` (or `init --egress none`).

## 8. Day-to-day commands

```sh
fenced plan --env project                 # where am I, what would change
fenced stop --env project                 # stops services; refuses if sessions are open
fenced stop --env project --sessions      # also ends open sessions
fenced start --env project                # back up; home and caches are kept
```

What survives what:

| Action | Sessions | Home and Go cache | Service data |
|---|---|---|---|
| exit a session | that one ends | kept | kept |
| `stop` | refused, or ended with `--sessions` | kept | kept |
| `delete` | refused, or ended with `--sessions` | **kept** (state `retained`) | kept |
| `delete --purge` | refused, or ended with `--sessions` | **removed** | **removed** |

After a plain `delete`, `fenced create --env project` brings the environment back with
the same home. Only `--purge` destroys data, and it refuses if agents left feedback you
haven't collected (section 10).

When you change the image, image tools, writable folders or context folders, run
`fenced create --env project` again. Sessions already open keep what they started with;
new sessions get the change. Changing capabilities or the proxy image needs a `stop`
first, and `plan` tells you so.

## 9. Add services

Agents often need a database or a queue. Declare it under `capabilities` and Fenced runs
it on the environment's private network, with no ports on your machine. The bundled
services are OpenBao, Redpanda, Cassandra, FoundationDB and an XKS test proxy:

```yaml
capabilities:
  redpanda: {mode: managed}
  cassandra: {mode: managed, start: on-demand}
```

Because this adds capabilities, stop first:

```sh
fenced stop --env project --sessions
fenced plan --env project
fenced create --env project
fenced start --env project
```

`start` brings up automatic services. On-demand ones stay stopped until you ask:

```sh
fenced service status --env project
fenced service start --env project cassandra
fenced shell --env project --story sc-first-task --require-service cassandra
fenced service stop --env project cassandra       # sessions keep running
```

Agents can't start or stop services: only you can, from the host. The generated guide in
`/context/fenced` tells the agent which services exist and how to reach them.

## 10. Let agents propose work (feedback outbox)

An agent sometimes finds something worth a ticket. It can't write to your ticket folder,
but you can give it an outbox:

```yaml
feedback: outbox
```

Apply it with `fenced create --env project`. New sessions then have a writable `/outbox`.
An agent writes a Markdown file there with a small header:

```markdown
---
story: Add retries to the export job
priority: low
---
# Add retries to the export job

## Problem
...
```

On your machine, say where proposals should land in `~/.config/fenced/hub.yaml`:

```yaml
version: 1
workspace: /Users/you/workspace
remotes: []
```

Then collect:

```sh
fenced collect            # files drafts into <workspace>/inbox/ with provenance
fenced collect --status   # what happened last time
```

Collected drafts become files in `inbox/` with `status: inbox` and a record of which
environment, session and story they came from. Invalid drafts are kept aside with a
reason. Nothing an agent writes is ever run, and you decide what becomes a real ticket.
To collect from other machines too, see
[remote pull](host/INSTALL.md#remote-pull-and-forced-command).

## 11. GitHub and Shortcut through the gateway (optional)

Agents have no tokens. If they need to read pull requests or stories, you run
agent-gateway, a separate project: it holds the tokens and answers
only the requests your policy allows. The environment declares it:

```yaml
image: {reference: fenced-agent:local, tools: [agentctl]}
capabilities:
  gateway: {mode: external, endpoint: 'http://agent-gateway:8080'}
```

Inside a session the agent then runs, for example:

```sh
agentctl github pr list --repo your-org/your-repo
agentctl shortcut story get --workspace your-workspace --id 1234
```

Setting the gateway up (helpers, policy, tokens) is a separate job: see
[gateway helpers](host/INSTALL.md#point-gateway-helpers-at-the-installed-library) and the
agent-gateway documentation. Create the environment with
`fenced create --env project --gateway-credentials dedicated` (asks for tokens once) or
`shared` (reuses token files you already have).

## 12. Move an existing agent home

If you already have a Docker volume with an agent's home (logins, settings, history),
copy it into a new environment instead of starting fresh. Close everything that uses the
old volume first.

```sh
fenced create --env project --for-import
fenced import-home --env project --source-volume OLD_HOME_VOLUME
fenced start --env project
```

The old volume is only read, so it stays as your fallback. The import happens once,
into an empty home; it never merges.

## 13. When something goes wrong

| Message | Meaning | Fix |
|---|---|---|
| `manifest already exists; init never overwrites it` | `init` found a manifest with that name. | Edit the file, or pick another name. |
| `invalid/inaccessible manifest or runtime input` | A path in your command or manifest doesn't exist or isn't usable (often a context folder). | Check every path exists; run `fenced validate`. |
| `story not found: stories/NAME` | No such story folder. | `mkdir -p ~/workspace/stories/NAME`, or check the spelling. |
| `generation options belong to init` | You passed `--allow`, `--image`, etc. to a command other than `init`. | Edit the manifest instead, then `create`. |
| `stop` refuses | Sessions are open. | Close them, or add `--sessions`. |
| `uncollected feedback in outbox; collect before purge` | Drafts are waiting. | `fenced collect`, then purge. |
| `proxy acknowledgement is not valid UTF-8` | The proxy image is a Squid 5.7 build that misreports its configuration. | Rebuild the proxy with `--debian-image debian:13-slim`. |
| `home reserved for import; run import-home` | Created with `--for-import`. | Run `import-home`, then `start`. |

`fenced plan --env project` is the first thing to run when unsure: it shows the state,
what is blocked and what to do next. `fenced plan --env project --json` gives every detail.

## Cheat sheet

```sh
fenced init --env NAME --workspace DIR --writable stories --context CTX \
  --image IMG --proxy-image PROXY --allow HOST [--context-folder N=DIR] [--without-gateway]
fenced validate --env NAME
fenced plan --env NAME [--json]
fenced create --env NAME            # build, or apply manifest edits
fenced start --env NAME
fenced shell --env NAME [--story S] [--no-tmux] [--require-service SVC] [-- CMD...]
fenced check --env NAME [--url URL] [--go]
fenced service start|stop|status --env NAME [SVC]
fenced stop --env NAME [--sessions]
fenced delete --env NAME [--purge]
fenced create --env NAME --for-import; fenced import-home --env NAME --source-volume VOL
fenced collect [--status]
fenced doctor --context CTX --workspace DIR --writable stories
```

Next: the [install guide](host/INSTALL.md) for the details of each operation, and the
[specification](host/SPEC.md) for exact guarantees.
