# Story setup host handoff

General host-side Git worktrees and tmux setup from a reviewed JSON request. Python
3.9+, Git and tmux are host prerequisites; no agent credentials or network grants are
needed. The host tool, its tests and the request/receipt contract below stay in Fenced.
It does not prepare a workflow brief, copy templates, enter a sandbox or launch Pi.

## Workflow skills moved to memty

`story-review-setup` and `story-implementation-setup` now live in the owner's memty
repository at `meta-skills/<name>/SKILL.md` (introduced in memty e364cb6). Fenced no
longer ships or installs them. To supply them, the operator can declare the existing
read-only context folder's skill subpath in a manifest, for example:

```yaml
context:
  - name: memty
    source: /absolute/host/path/to/memty
    skills: meta-skills
```

This is an example, not a default path or authorization to change an environment.
Fenced validates/snapshots these operator-owned skills at session start and lists them
as `context:memty`. Without that context declaration, these workflows are absent.
Template copying is the workflow's responsibility; exclude `.git/` and `meta-skills/`
when copying `/context/memty` into a story. Existing imported home copies are not
removed; manifest session overlays expose only the declared skill set.

Compatibility: `guidance.extras: [story-setup]` stays valid and supplies only a short
availability fragment, **no skills**. The host-profile descriptor likewise has no
skill prerequisites and retains its host tools. Selecting this extra does not select
memty or provision anything. The host tool is available through `fenced exec story-setup`
without selecting a workflow. Live manifest changes/distribution remain owner actions.

## Host operation

The agent prepares the template/brief and a JSON request inside an existing
`<host-workspace>/stories/<workspace>/`. Review the request, then run on the host:

```sh
story-setup apply /host/workspace/stories/sc-123-example/setup.json --workspace-root /host/workspace
```

`--workspace-root PATH` is required for both `apply` and `window`; there is no default. Repository names are direct children
of that root. The request cannot supply credentials, URLs, commands, or Git options.
The host's configured `origin` and authentication are used. Repositories and their
Git configuration must be trusted host checkouts; do not grant agents write access
to their Git metadata. Run against a quiescent story directory: path validation is
not a sandbox against a concurrently malicious host process changing directories.

```json
{
  "version": 1,
  "worktrees": [{
    "repository": "kms",
    "destination": "stories/sc-123-example/branch",
    "branch": "jbelo/sc-123/example",
    "base": "main",
    "mode": "new"
  }]
}
```

`new` requires the branch absent locally and on origin; it starts at `origin/base`
and has no upstream. `existing` requires `branch == base` and an origin branch;
an existing local branch must match. Its upstream becomes `origin/base`.
Optional `expected_commit` pins the fetched commit (use PR `head_sha` for reviews).
Before handing off a review request, the agent checks registered worktrees for the
PR branch. If occupied, it reports the old location/commit and asks whether to make
a fresh review branch or arrange authorized reuse. A fresh review uses `new`, a
unique local `review/rv-...` branch, the original PR branch as `base`, and the PR
head as `expected_commit`; it leaves the old worktree unchanged and has no upstream.
Reuse is outside this command's absent-destination contract. Host collision checks
remain the final safeguard against changes after agent preflight.

Local-only branches, forks, arbitrary refspecs, and alternate existing-branch names
are not supported in this first version; use the host setup skill for those cases.

Destinations must be absent siblings of the request, under `stories/<workspace>`.
The entire request is validated before fetch; all fetched branches are checked
before any worktree creation. Fetch/prune updates remote refs even if later checks
fail. No push, reset, merge, branch deletion or automatic rollback occurs.

`setup.json.result.json` is created exclusively before fetch. It contains the request
SHA-256, state, created worktrees, commits and upstreams. Existing receipts prevent
replay. On failure, inspect the receipt and existing worktrees; do not delete the
receipt and blindly retry. Resolve partial work explicitly, using a new request
only for work that remains. Briefs and templates are never overwritten by this tool.

Git forward pointers are relative; host backlinks are retained. Host worktree
management remains supported. Container Git reads are verified in disposable tests;
container worktree creation/repair/removal is not supported. Native relative-worktree
extensions are not enabled, preserving compatibility with agent Git 2.48.

Tests: `python3 -m unittest discover -s extras/story-setup/tests`.

## Host tmux windows

New agent requests include `"tmux": {"session": "main", "window": "sc-example"}`
for implementation, or session `review` and window `rv-example` for reviews.
The existing host session and absent window name are checked before fetch or Git
changes. After Git verification the command creates a detached host tmux window
at the story directory running `/bin/bash`; it does not launch story-shell.
Session/window/pane IDs and the working directory are recorded in the receipt.
The agent must not create a duplicate window in its container tmux server.
Requests without tmux remain valid Git-only requests for compatibility.

If tmux fails after Git succeeds, the receipt has `status: tmux_failed` and
`git_status: complete`. Fix the host session/window issue, then run:

```sh
story-setup window /host/workspace/stories/sc-123-example/setup.json --workspace-root /host/workspace
```

This locks the receipt, validates the request hash and existing worktrees, and
retries only window creation. It never fetches or adds worktrees. A receipt already
recording a successful window is refused; inspect the recorded ID instead of
creating a duplicate. Existing request/receipt pairs remain intact. If interrupted
between tmux creation and receipt persistence, inspect host windows before retrying;
an occupied window is never automatically reused or removed.

### Add a window to an older completed setup

Do not edit a completed request to add tmux: its receipt pins the exact request hash.
For a Git-only request (including older receipts without git_status), run:

```sh
story-setup window /host/workspace/stories/rv-123-example/setup-review.json \
  --workspace-root /host/workspace \
  --session review --window rv-example
```

The command requires a completed Git receipt, checks the unchanged request hash and
worktree branches/commits, and records the operator-supplied settings in the receipt's
`window_request`. It leaves the request bytes unchanged and does not fetch or create
worktrees. Both flags are required together; they cannot override settings in a
request or prior migration. On a window failure, the settings remain in the receipt;
retry `story-setup window` with the same request and `--workspace-root`, without
`--session`/`--window`. A successful recorded
window cannot be duplicated. Existing occupied windows are not adopted automatically.

## Portable host profiles

Select `"extras": ["story-setup"]` in a Fenced host profile. The extra-owned
`host-profile.json` declares host tools and no agent skills; profile planning and
initialization check these before mutating Docker resources. No service, Git fetch
or tmux window is started by initialization. The reviewed `story-setup apply`
command remains an explicit host action, and the requested tmux session must exist.
Credentials and optional private templates require separate operator enrollment.
The handoff is tested with local Git fixtures on Ubuntu 24.04 ARM64 and Ubuntu
26.04 AMD64. Ubuntu 26.04 ARM64 revalidation and external authenticated fetch
remain separate validation requirements.

## Manifest-session host paths

The generated `/context/fenced/AGENTS.md` provides `Environment name`, `Host workspace
root` and `Host story-entry command`. These are host facts, not container paths.
The host root is the normalized absolute manifest workspace.root, on both Mac and VM.
A story session includes its validated absolute host story path; a workspace-wide
session includes a quoted stories/<story> template requiring substitution. Commands
are shell-quoted. Entry starts a sandbox shell, not Pi; workflow skills own subsequent
agent launch and authorization. Retired profile commands and FENCED_HOST_* variables
are not a manifest-session interface. The workflow skills are supplied only by the
explicitly declared memty context skill subpath above.

## Version 1 request/receipt contract for external workflow skills

Run the reviewed host tool (for example `fenced exec story-setup apply REQUEST
--workspace-root ROOT`), never inside an agent session. Obtain ROOT from trusted
session guide facts or the operator; do not infer it from container /workspace.
REQUEST must already exist in ROOT/stories/<workspace>/; its destinations must be
absent siblings. The request is bounded to 64 KiB, contains 1–20 worktrees and rejects
unknown/duplicate fields. Required root fields: integer version=1 and worktrees;
optional tmux={session,window}. Each worktree requires repository, destination, branch,
base and mode; optional expected_commit is a full lowercase 40- or 64-hex commit ID.
repository is a direct-child trusted checkout; destination is root-relative.
Branch/base must be valid Git branch names. Mode/new/existing semantics and tmux
preconditions are described above. No request shell command, URL or credentials.

On success stdout is the absolute REQUEST.result.json path (exit 0). Argument errors
exit 2; validation/operation errors exit 1 with stderr. A preflight failure may have
no receipt. Once created exclusively, the receipt is retained on every failure;
its presence is not proof of success. Consumers must verify version=1,
request_sha256 against the exact original bytes (not reserialized JSON), status=complete
and the entire ordered worktrees list against their request/pinned commits.
Each created row records repository, destination, branch and commit; verified rows
also include upstream (null for new, origin/base for existing) and portability.
Partial rows can be present in failed receipts. git_status=complete appears only
after all Git work succeeds. Requested tmux success includes status=complete,
session/window names, session_id/window_id/pane_id and host directory. Never equate
a host tmux window with a Fenced session or a running agent.

States are in_progress, failed, tmux_failed and complete; failures include error.
There is no automatic rollback: fetch may update refs, and already-created worktrees
remain. Never discard a failed receipt to replay. Only window recovery is built in,
with the unchanged request hash, complete Git state and branch/commit revalidation;
it never fetches or creates worktrees. See the recovery commands above. Original
checkout status is preserved (not required initially clean); new worktrees are
verified clean and their expected upstreams checked. External skills must retain
these distinctions when deciding whether to hand off or report a blocker.
