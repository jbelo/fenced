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
next reviewed commit. Do not install while Fenced commands or gateway helpers are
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

## Prepare images and a profile

Images must exist locally before initialization. For a fresh host, start with the
[recorded-input base build](README.md#build-base-images-on-a-fresh-host). Run it through
the launcher, using absolute script/input paths when outside the Fenced checkout:

```sh
"$HOME/.local/share/fenced/fenced" exec python3 "$HOME/fenced/host/build-images.py" \
  --context default --inputs "$HOME/fenced/host/image-inputs.json" \
  --agent-tag fenced-agent:local --proxy-tag fenced-proxy:local \
  --output "$HOME/.local/state/fenced/base-build"
```

This shows a plan; add `--apply` to build. Output directories and output tags must
be unused. For the combined development image and gateway, follow the
[combined image instructions](../extras/all/README.md#portable-build-from-recorded-inputs) and
[gateway guide](../extras/agent-gateway/README.md). Run their host commands through
`fenced exec`, or use `fenced shell` for a sequence of commands. Existing verified
native images can be referenced by immutable image ID; rebuilding is not required
for every profile. No image is pulled or service replaced by this launcher itself.

## Configure once

For a fresh base/story environment, specify the workspace and desired capabilities:

```sh
~/fenced/fenced configure --workspace "$HOME/workspace" --extra story-setup \
  --image fenced-agent:local --proxy-image fenced-proxy:local
```

Images must already exist. Omit image flags to use the legacy local names
`go-agent-all` and `go-agent-egress-proxy-image`. The default Docker context is the
current context; use `--context` to choose another local one. Configuration detects
the host platform, generates distinct Docker names, and lets Docker allocate the
base internal network subnet. It does not start services or pull images.

Your choices are recorded in `~/.config/fenced/settings.json`; the generated
infrastructure profile and ownership records stay under `~/.local/state/fenced/`.
Do not edit generated state. Reconfiguration of an existing environment remains
an explicit migration: `configure` refuses to overwrite it and changed settings
are rejected rather than silently recreating resources.

Service extras such as the gateway still require their separately enrolled
configuration, policy and credentials. See the [gateway setup guide](../extras/agent-gateway/README.md#host-profile-lifecycle)
for that one-time operator setup; `configure --extra agent-gateway` does not invent
or enroll those settings. Existing `~/.config/fenced/development.json` profiles,
including an enrolled gateway, are used automatically without rewriting their
receipts or moving resources. This supports the already initialized development
VM. The simplified interface does not migrate legacy Mac environments automatically.

## Everyday commands

```sh
~/fenced/fenced plan       # Read-only checks
~/fenced/fenced init       # Initialize and start supporting services
~/fenced/fenced meta       # Open the workspace-level agent container
~/fenced/fenced story "$HOME/workspace/stories/rv-example"
~/fenced/fenced stop       # Stop supporting services; retain data
~/fenced/fenced start      # Restart supporting services
```

`story` defaults to the current directory, which must be below `workspace/stories`.
Only the selected directory is writable in that session; the rest of the workspace
remains read-only. `meta` has the configured writable workspace subdirectories.
Both use the same environment's image, networks, home and cache. Add `--no-tmux`
for a plain container shell. `launch` remains an alias for `meta`.

No manual Nix shell, profile/state arguments or `--apply` is needed for these
commands. `init`, `start` and `stop` already express intent; `plan` never changes
resources. The lower-level `fenced-harness` command retains `--apply` for existing
automation, and the checkout launcher supplies it. Initial configuration never
happens implicitly during a launch. Starting a container does not log in a coding
agent, start a code review or install private templates.

Advanced users can select another environment explicitly:

```sh
~/fenced/fenced meta --profile /path/to/profile.json --state-dir /path/to/state
```

An explicit profile requires its state directory; it never defaults to development
state. The [profile schema](SPEC.md#setup-inputs) remains supported for custom
images, service enrollment and multiple isolated environments. Existing ownership,
conflict, mount and credential checks still apply.

For a review, give meta the Shortcut story and PR references. Select the copied private workspace template once with
`~/fenced/fenced template "$HOME/memty"` (on Mac, use its actual path, such as
`$HOME/personal/memty`). New sessions mount it read-only at `$HOME/memty` in the
container. The requested host tmux session must also exist. Review its generated request and
run the returned host-side command through the launcher:

```sh
~/fenced/fenced exec story-setup apply /absolute/path/to/request.json \
  --workspace-root "$HOME/workspace"
```

Follow the [story-setup guide](../extras/story-setup/README.md) for request review
and handoff. After host setup completes, use `fenced story` at the story directory.
Gateway feedback access does not require a successful full aggregate PR diff;
compute full diffs from the local Git repository when needed.

## Maintain the installation

Keep the selected commit and flake.lock. Do not auto-pull before launches. For an
upgrade, review the new revision and profile compatibility first; changing source
references or service configuration may need an explicit migration. Keep the old
checkout/profile until the new setup is verified. Credentials and agent data stay
outside Git and Nix's store.

For Fenced development or an interactive sequence of host commands:

```sh
"$HOME/.local/share/fenced/fenced" shell
# Pinned host tools are now on PATH. Leave with:
exit
```

## Offline YAML model preview

`fenced model validate --env NAME` and `fenced model plan --manifest /host/NAME.yaml`
inspect the new manifest model without resource changes. These are additive;
existing profile commands retain their behavior. See [the schema, protected-path
requirements and examples](SPEC.md#manifest-and-environment-model-version-1).
Workspaces from every manifest in `~/.config/fenced/environments` are protected
automatically. Supply `--agent-writable /absolute/mount` for additional agent mounts. Optional
`--record` and `--observed` accept protected offline snapshots, not legacy receipts.
Pool ownership is read independently from `~/.local/state/fenced/pools/<name>.json`
(or `--pool-directory`); environment records only reference pool names. Exit 2
means invalid input; exit 3 emits a valid plan requiring conflict/identity resolution.
Without observations the reported state is unknown. This preview does not migrate
configuration or implement the new lifecycle commands.

## Manifest environments

Use existing native agent/proxy images and a local Docker context. Manifest generation
does not build/pull images or enroll credentials. Store manifests outside all agent
workspaces at `~/.config/fenced/environments/<name>.yaml`. Use the explicit lifecycle
shown in [README](../README.md#manifest-environments); `model plan --live` inspects
resources without changing them. The executor requires private storage. Use `--without-gateway` for base environments,
or `--gateway-endpoint http://agent-gateway:8080` with an image containing `agentctl`
and the [gateway host helpers](../extras/agent-gateway/README.md#manifest-environment-enrollment).
Managed FoundationDB and other service capabilities fail with explicit diagnostics.
Legacy profiles/settings/receipts are preserved and are never silently converted.

`create` leaves supporting containers stopped; `start` or `shell --env NAME` verifies
readiness. Shell auto-start never creates a missing environment. Stop retains volumes
and refuses active sessions unless `--sessions` explicitly authorizes termination.
Delete retains private data; `delete --purge` explicitly removes verified private
volumes and retires the UUID. Pools and gateway provider resources are never environment
deletion targets. Pool provisioning and live migration remain later work.

To apply supported manifest edits: stop (explicit `--sessions` if needed), edit,
create, then start or shell. Egress policy changes recreate the stopped proxy while
preserving private data and the internal network; new grants take effect on start.
Runtime, storage ownership, workspace root and capability mode changes require a
new environment. Create/start never pull missing images automatically.

Shared storage is explicit:

```sh
fenced pool create devcache --context colima
fenced pool list
# Set storage.gomodcache: shared:devcache; agenthome must remain private
# in a new environment manifest, then create/start that environment.
fenced pool remove devcache
```

Remove refuses while any environment record (including retained data) references
that pool, or while any Docker container mounts it. Purge referencing environments
first. Pool creation/removal retries resume journaled identities; they never adopt
an unrelated volume with the same name. Environment delete/purge leaves pools alone.

Gateway-enabled delete also retains its detached, empty internal network, preserving
its enrollment for create/start. Purge removes that network. Foreign endpoints or
stopped container references prevent retention/reuse until explicitly released.

Pools contain only Go module cache data. Shared `agenthome` is refused: sharing a
home would let one environment plant rc files or tools that execute in another.
Each environment keeps its own private home and startup configuration.
