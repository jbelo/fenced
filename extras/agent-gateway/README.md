# Agent gateway integration

Installs the gateway-delivered `agentctl` CLI and endpoint configuration into agent
images. The already deployed gateway is managed by its operator, not this extra.
The ARM64 deployment uses **live GitHub and Shortcut providers** as of 2026-11-04.
No provider credentials are installed or agent egress rules changed.

For fresh hosts, use the [portable source and image build](portable/README.md).
It avoids the legacy Mac-cache dependency and preserves the delivered API.

## Build and use

The local ARM64 gateway image below must already exist in Docker. This is not a
published/multi-architecture release; AMD64 builds deliberately fail. Obtain a
verified matching handoff before changing the source image or CLI checksum.

```sh
make -f extras/agent-gateway/Makefile agent-gateway-build
make -f extras/all/Makefile agent-all-build
story-shell --image go-agent-all
```

The standalone image is `go-agent-gateway`. Both it and `go-agent-all` contain
`/usr/local/bin/agentctl`, root-owned `/etc/agentctl/config.json`, and
`AGENTCTL_CONFIG=/etc/agentctl/config.json`. Normal harness containers have a
read-only root filesystem. The endpoint is `http://agent-gateway:8080`, currently
at `172.22.255.10` on `go-agent-internal-net`. The CLI bypasses ambient HTTP proxy
variables itself. No launcher wrapper or writable home binary is needed.

generated manifest session guidance installs the supplied `agent-gateway` skill. In this
live deployment the allowed targets are `exoscale/kms` (verified PR 539) and
workspace alias `exoscale` (verified story 184613). Follow the skill for the read commands, including PR feedback, pagination,
and error handling. Missing services/configuration are reported to the operator.
Endpoint configuration is public client configuration, not gateway policy or
credentials. The image must not receive gateway configuration, policy or secrets.

## Local attachment update (2026-11-24)

The local service and shared-home CLI use gateway revision
`abc0718ca1c7bfb499c8795a8ca42c9ac7a29e15`. Existing agent images and the historical
portable delivery below remain at their previous revisions. Use
`$HOME/.local/bin/agentctl` explicitly in existing containers to select this update.

```sh
$HOME/.local/bin/agentctl github pr attachment --repo exoscale/kms --number 551 \
  --asset-id UUID_FROM_CURRENT_DESCRIPTION --output ./new-attachment.png
```

`--output` is mandatory and must name a new file; existing files and symlinks are
refused. Private GitHub-rendered PR-description PNG/JPEG/GIF/WebP images are supported
up to 4 MiB (6 MiB response envelope for this operation). Comments, public/legacy
URLs and other formats are unsupported. Authorization verifies the reference in the
allowed PR, not the original uploading repository. See the installed skill for
usage and error handling. This local development update needs no service restart
or credential changes; rebuilding agent images is separate.

## Historical mock verification

The following verifier requires a separate mock deployment; do not run it against
the current live gateway.

```sh
make -f extras/agent-gateway/Makefile agent-gateway-check
```

The host-side verifier uses disposable instances of the actual agent image,
checks the running mock gateway, and cleans up its own containers and networks. It exercises
six operations, policy denial, invalid cursor, proxy bypass, protected client
files, absent server files/socket, direct-provider restrictions, and direct vs
delegated access removal. It does not stop or reconfigure the deployed gateway.
An isolated clone of the delivered image is also checked with two internal
network interfaces: the intended listener works, the other interface refuses
connections, and HTTPS CONNECT forwarding is rejected. This is not a test of a
live external-network attachment or packet-level routing attacks. Live-provider,
AMD64 and active-request shutdown verification remain gateway release follow-through;
mock checks do not certify live behavior.

The successful 2026-10-31 run and exact image IDs are recorded in
[verification.json](verification.json). All temporary test resources were removed.

## Historical delivery provenance

- Gateway worktree HEAD: `8d745c5a1d8bbc228ca86ffc3a14dcaf8ebd947d`.
  The delivery includes uncommitted implementation; HEAD alone is not its revision.
- Reviewed SPEC SHA-256: `658849fb9fc7108b4d4fb2223aad82fb201235da51dc8c97db3ad2c2a3eb4db6`.
- Local mock image ID: `sha256:0e986137eb422012efad5325c145360723bc54e371025711b69000a58ba9da50`.
- CLI SHA-256: `680c303326d8e9b35ae4ccb511b3b72e0d85955d3f061b5e4d0e1d481fecb0b6`.
- Supplied skill SHA-256: `dcb2b4afec7c5f196bb3ec303aea33c8f3732949bef1a2368277a0aa73cbd732`.
  The installed skill adds Fenced endpoint and live target guidance.

Delivery details and operator management commands remain in gateway's
`progress/MOCK-DEPLOYMENT.md`; integration results are recorded in its
`progress/EXCHANGE.md` Mock delivery topic. Live deployment now uses the updated `deploy/compose.live.yaml` and maintained
`runtime-stage`/`runtime-check` helpers. Host source credentials remain operator-owned
0400; `agent-gateway-live-credentials` stores Linux UID 10001 credentials at 0400
and is mounted read-only only in the gateway. Agents receive no credentials.
The live candidate image is
`sha256:329fc0d902d09c12f61535fd65d964ff47b6c2fa5ffc3f537e9dbc5055bd87c8`.
The installed CLI checksum is unchanged. See [live-verification.json](live-verification.json)
for sanitized live results and explicit remaining verification gaps.

## Existing containers without agentctl

For an already-running read-only-root container, the operator can install the
gateway-delivered CLI at `$HOME/.local/lib/agent-gateway/agentctl`, copy the
nonsecret agentctl.json to that directory as config.json, and install home-agentctl
as `$HOME/.local/bin/agentctl`. The launcher supplies the fallback configuration
when AGENTCTL_CONFIG is unset and always uses the operator-updated home binary.
Older image CLIs are bypassed by this home launcher.
No provider credentials or server configuration are installed. Shared agenthome
means the fallback is visible to other containers using that volume; it is writable
home state, not the image-protected installation. Existing processes without the
home bin directory on PATH must invoke the launcher by its absolute home path.

## PR feedback delivery (2026-11-09)

The current gateway/client build uses the supplied PR feedback source snapshot,
not the historical Git HEAD alone (source changes were uncommitted).

- Source base: `ebff15fdca815a46c43e566c61a3c7db889bb0cf`.
- Source manifest SHA-256: `1124ede0ed55b639730d57e69c19b4e1d5d357e06a3db08e0a50cf512409a9b6`.
- Snapshot SHA-256: `0511e56f774d806a2db21a27cd3e9c77741b1e28ed98b7599bbb36867f4f1268`.
- Gateway image: `sha256:421c381f611379447bfc0ecc77469ffa69a3234fa26c55cdb3c9c14ab8af9a3d`.
- ARM64 gateway SHA-256: `de40864cd513ceb13a134038da107f87a4e7523ec8aeaf9fb44ab06eaf0cdca3`.
- ARM64 CLI SHA-256: `b41301ae9176288f8d7ee3368de4e264e97a462b19c2f5a503dfb4adb14cdd2b`.
- Supplied skill SHA-256: `cf4112f95c6a6aff899b33e363078bc6a97cb8b80923180d576a24d7f97c296a`;
  installed skill adds Fenced endpoint/home fallback guidance.

The gateway image was built with the supplied snapshot Dockerfile and
`GO_IMAGE=golang@sha256:972b4110ba0f47539a975c31e52c64765e1ff19f2d74469ae4a595c6676e80a5`,
`TARGETARCH=arm64`. Every image binary matched the supplied artifact checksum.
Update service and CLI together; no new credentials or config keys are needed.
Rebuilding images does not replace a running container's image-installed binary.
The shared-home fallback is refreshed separately for older images. Existing agents
can invoke `$HOME/.local/bin/agentctl` explicitly to bypass a stale image CLI.

Host verification: `make -f extras/agent-gateway/Makefile agent-gateway-feedback-check`.
It performs read-only live collection of exoscale/kms PR 566, complete pagination,
refresh, smaller-page traversal and policy denial using a disposable agent client.
Bodies and cursors remain in process memory; only sanitized summaries are saved.
See feedback-verification.json for actual results and limits. Historical mock
verification is not the release check for this delivery.

Live verification completed on 2026-11-09: PR 566 returned 2 reviews, 1 discussion
comment and 14 inline comments in 14 threads. The full refresh matched; limit 4
completed in five pages. No live replies were present; an isolated executable
fixture verified cross-page root/reply merging. resolved/outdated remain unknown.
A separate compatibility issue is open: PR 566 diff returned upstream_unavailable
twice while PR 539 diff and other legacy operations passed. This does not prevent
feedback collection; no cause or feature regression is claimed.

## Fenced container name

The live container is `go-agent-gateway`; the client DNS alias remains
`agent-gateway`, so endpoint configuration does not change. Use the Fenced override
on every deployment/recreation, after the gateway-owned live Compose file:

```sh
docker-compose -p agent-gateway-live \
  -f /path/to/gateway/deploy/compose.live.yaml \
  -f /path/to/fenced/extras/agent-gateway/compose.fenced.yaml up -d
```

Supply the same GATEWAY_IMAGE, GATEWAY_RUNTIME_DIR, GATEWAY_SECRETS_VOLUME,
GATEWAY_AGENT_IP and AGENT_NETWORK settings as the existing deployment.
GATEWAY_CONTAINER_NAME overrides the name when explicitly needed; pass the same
name to verify-feedback.py --gateway. This is Fenced deployment configuration;
the upstream generic Compose artifact remains unchanged.

## Host-profile lifecycle

The portable host harness can manage a gateway service. Build a native portable
server and matching client/all image first; this path never pulls or builds images.
Use a new profile, state directory and resource names when adding the service to
an existing installation. Existing profiles and legacy Make targets are unchanged.

Select `"agent-gateway"` in `extras`, add an unused private IPv4 `network.subnet`
(`/16` through `/28`), and add this top-level section:

```json
"services": {
  "agent-gateway": {
    "container": "my-profile-gateway",
    "image": "fenced-amd64-gateway:validation",
    "address": "172.28.240.10",
    "config": "/absolute/private-runtime/config.json",
    "policy": "/absolute/private-runtime/policy.json",
    "secrets": {}
  }
}
```

For this example, use `"subnet": "172.28.240.0/24"` in `network`, after checking
it does not overlap other networks. Keep `internal` and `upstream` names there.
The agent image must contain executable `/usr/local/bin/agentctl` and the matching
`AGENTCTL_CONFIG=/etc/agentctl/config.json` pointing to `http://agent-gateway:8080`.
The hostname is a network alias; the container name remains profile-specific.

Supply gateway config/policy matching the delivered gateway schema. Config must
bind `172.28.240.10:8080` (the chosen internal address), with policy path
`/etc/agent-gateway/policy.json`. It must not bind all interfaces. In live mode,
reference an already staged, dedicated Docker credential volume:

```json
"secrets": {
  "volume": "my-profile-credentials",
  "helper_image": "fenced-amd64-all:validation"
}
```

The helper must be a trusted local native image with `/bin/sh`, `stat`, `find`,
`wc` and `cat`. Fenced resolves its immutable image ID. Mock mode uses `secrets: {}`.
Direct host credential paths are no longer accepted; existing bind-based profiles
require explicit migration to a fresh profile/state/resource set. Ordinary base
profiles and the existing local Compose deployment are unaffected.

Use the gateway's maintained `runtime-stage` / `runtime-check` workflow before
initializing the profile. Host source tokens stay **operator-owned, mode 0400**
in a private runtime directory. Staging copies them through stdin into a dedicated
volume labeled `agent-gateway.credentials=true`, with Linux UID/GID 10001 and
mode 0400; its directory is 10001:10001, mode 0700. No host `chown 10001` is needed.
Do not select an agent-home/cache volume or an existing unrelated volume.

From the maintained gateway checkout:

```sh
export RUNTIME_DIR="$HOME/.config/my-profile-gateway"
export GATEWAY_SECRETS_VOLUME=my-profile-credentials
export CREDENTIAL_HELPER_IMAGE=fenced-amd64-all:validation
export DOCKER_CONTEXT=default
make runtime-stage
make runtime-check
```

On a fresh host the verified portable source archive also includes the unchanged
`scripts/provision-runtime.py` and `scripts/credential_volume.py`. After extracting
the verified archive into a private operator tooling directory, use
`python3 scripts/provision-runtime.py stage` and `check` there with the same
variables. These tools expect `RUNTIME_DIR/config/{config,policy}.json` and
`RUNTIME_DIR/secrets/` containing exactly the selected providers' source files.
Prepare the desired provider configuration/policy and enroll credentials privately;
never supply token values as command arguments or in a host profile.

Profile config/policy paths must be outside the agent workspace, without symlinks
or hard links, operator-owned mode **0444**, each directly inside an operator-owned
**0700** directory. Credential source paths do not appear in the profile. The
adapter checks the external volume's label, driver/options and identity, and
rejects a missing, unlabeled or incompatible volume without creating/adopting it.

Before init/start/launch, an ephemeral helper mounts the volume read-only, with
no network, dropped capabilities and Docker logging disabled. As UID 10001 it
checks the exact filenames, ownership, permissions, type and bounded size, then
reads/discards bytes without emitting contents. The gateway alone receives the
persistent `/run/secrets` mount, read-only with copy-up disabled. Interactive agent
containers receive neither credentials nor server configuration. Plans/receipts
contain volume metadata and image identities, never tokens or token hashes.

Rotation remains an operator action: stop the profile, use the maintained rotation
or staging/check tools, then explicitly start it. The same volume and gateway
container can be reused. Repeated init never restarts a healthy service or stages
credentials; a running gateway keeps its loaded credentials until stopped/started.
The receipt tracks volume identity, not credential contents: staging into the same
volume does not require profile migration, while replacing the volume does.

Use the same `--profile`, `--source` and `--state-dir` for each command:

```sh
fenced-harness plan   --profile profile.json --source "$PWD" --state-dir "$HOME/my-profile-state"
fenced-harness init  --profile profile.json --source "$PWD" --state-dir "$HOME/my-profile-state" --apply
fenced-harness launch --profile profile.json --source "$PWD" --state-dir "$HOME/my-profile-state"
fenced-harness stop  --profile profile.json --source "$PWD" --state-dir "$HOME/my-profile-state" --apply
fenced-harness start --profile profile.json --source "$PWD" --state-dir "$HOME/my-profile-state" --apply
```

`init` checks the client image, creates receipt-owned resources and waits for
service readiness. Repeated initialization preserves healthy container identity
and uptime. `launch` requires a complete, running profile and ready gateway.
`stop` stops only the receipt-owned gateway and proxy; it retains volumes, networks,
files and containers, and does not terminate agent sessions. `start` reuses those
containers and checks readiness; it can also resume an interrupted initialization.
`init` does not implicitly restart an explicitly stopped profile. Interrupted
start/stop operations can be retried explicitly. Incomplete failed setup can be
stopped without deleting evidence. Failed readiness never marks init complete.

Containers run with read-only roots, dropped capabilities, no privilege escalation,
forwarding disabled and no published ports. The gateway uses the profile's upstream
network for provider requests and listens only on the internal network. Stop/start
rechecks ownership, identity, mounts, topology and configuration. Changed images or profile settings require explicit migration;
existing config/policy file contents can use the explicit refresh procedure below; no automatic replacement,
credential enrollment/rotation, adoption of unrelated containers, or destructive cleanup is
provided. Retain the original inputs when operating a profile; if they are lost or
changed, inspect its receipt and arrange operator-led repair.

### Read-only live validation

After explicitly enrolling credentials and initializing a fresh live profile,
choose an allowed repository and PR. Run the host-side check with that profile's
Docker context, internal network, gateway container and client image:

```sh
python3 extras/agent-gateway/scripts/verify-feedback.py \
  --context default --network my-profile-internal \
  --gateway my-profile-gateway --image fenced-amd64-all:validation \
  --repo OWNER/REPOSITORY --number PR_NUMBER \
  --output /path/to/private-validation-summary.json
```

This checks repeated feedback reads, pagination and denial of `forbidden/project`
(which must not be allowed by the selected policy). It creates a temporary client
on the specified network and removes it afterward. Provider bodies and cursors
stay in memory; the saved summary contains counts, head/image identities and
check results. It does not enroll credentials, create policy or start the gateway.
Omitted options retain the legacy verification defaults.


### Update an existing gateway policy

Back up the current policy and ownership receipt privately. Replace the policy at
its existing path with operator-owned mode 0444, retaining the parent directory's
0700 mode. Preserve its schema and existing entries; add exact repository names.
Then run on the host:

```sh
fenced refresh-service --service agent-gateway
fenced plan
```

Use `--profile` and `--state-dir` together when selecting a non-default environment.
The command verifies ownership and replaces only the gateway container, retaining
its configured address, alias, image, mounts and credential volume. Agent sessions,
proxy, networks, home and cache remain intact. Gateway requests are briefly
interrupted and existing pagination cursors may become invalid.

Only changes to existing non-secret service files are allowed. Other input changes
are rejected. Infrastructure keeps its original ownership fingerprint; the gateway
gets its own configuration fingerprint. Ordinary commands still reject unapproved
drift. An interrupted refresh is journaled: retain the candidate files and rerun
the same command to resume. Inspect startup failures before retrying; do not delete
receipts. Automatic rollback is not provided. Keep the candidate available until
refresh completes; after completion, reverting the policy is another explicit refresh.

## Manifest model planning

`model-capability.json` exposes `gateway` as an optional external endpoint with
an `agentctl` image requirement in the new offline model. See the authoritative
[host manifest model](../../host/SPEC.md#manifest-and-environment-model-version-1).
This does not change the legacy profile adapter, deployment or agent usage bundle;
managed gateway manifests are not yet supported.

## Manifest environment enrollment

Manifest environments use a separate gateway instance per environment through
provider-owned executables `~/.local/libexec/agent-gateway-provision` and
`~/.local/libexec/agent-gateway-access`. Install these and protected gateway operator
configuration separately. Declare the external gateway endpoint
`http://agent-gateway:8080`, proxy egress, and an image with `agentctl`. This adapter
does not attach the legacy gateway or reuse its service container.

`fenced create --env NAME` calls `ensure` after creating the internal network. The
provider may start the newly provisioned gateway; Fenced-owned services stay stopped.
Shared staged tokens are the default, copied by the provider into each instance's
private credential volume. `--gateway-credentials dedicated` opts into separately
staged credentials. Shared tokens couple revocation and provider quotas; explicit
provider rotation must stage/restart every consumer before revocation. No tokens
enter the manifest, Fenced state or helper arguments. Missing tokens are prompted
by the provider through the controlling terminal; Fenced does not capture input.
On repeat create an omitted choice uses the existing enrollment; a conflicting
explicit choice fails. No automatic image pulls or provider repair occur.

Gateway-enabled internal networks use an explicit free /24 in `10.245.0.0/16`,
checked against all Docker network subnets; exhaustion fails rather than overlapping.
Docker requires explicit IPAM for the gateway fixed address. First enrollment of a
stopped base environment recreates its internal network/proxy under the create
journal, retaining environment UUID and private data volumes. Re-enabling a retained
binding keeps its original physical network; it never silently re-enrolls.

The protected `gateway-request.json` persists the environment UUID, internal network
physical ID and selected IPv4 before provisioning. `gateway-binding.json` persists
the non-secret enrollment receipt except credential selection, which remains in
provider enrollment. It has version 1, environment/enrollment/instance IDs, container
and internal/outbound network IDs, address and endpoint. Both use 0600 under the
0700 environment state directory. External resources are never recorded as Fenced
owned. A replacement network or instance requires explicit re-enrollment.

Start inspects the binding, refuses maintenance/unavailability, attaches the enrolled
pair, checks labels and exact network memberships, then probes DNS and `/readyz`
directly from the actual session network before admission. Every session repeats
these checks. No host bridge is used. Stop first resolves active-session consent,
stops supporting services, then detaches the gateway. It retains the binding and
all provider resources. Removing the capability while stopped also detaches and
retains that binding; it does not retire the instance. Failures leave admission
closed with state available for retry/inspection.

The adapter uses the agreed ensure arguments and bounded JSON stdout (64 KiB),
absolute executable paths, inherited diagnostics and no shell. Helper busy maps to
exit 4, identity/configuration conflict to 3, missing prerequisite to 2, runtime or
inspection failure to 1. Fenced holds the environment directory lock while invoking
helpers with `--invoked-by-fenced`; helpers take their instance lock. Manual provider
invocations take environment then instance lock.

Validation: fake-helper lifecycle, receipt identity, retry, busy, maintenance,
readiness and detach failures. The access JSON shape matches the delivered provider helpers. Live consumer and
two-environment isolation evidence is tracked in the story checkpoint.
This does not claim live provider or credential verification.


Manifest `delete` confirms detach and retains the empty consumer internal network
alongside private Fenced data/UUID, preserving the enrolled network ID. Foreign or
stopped container references block declaring that network retained. `delete --purge` removes the retained network and only Fenced-owned data
and retires that UUID. Both preserve gateway containers, outbound networks and provider
credentials. Purge archives non-secret request/binding files under
`retired-<environment-uuid>-gateway-*.json` in Fenced state so their external identity
is not lost. Provider retirement remains a separate explicit operator workflow.
Retained `create`/`start` reuse the same binding and helpers. A fresh create after
purge gets a new environment UUID and enrollment; old provider resources still
require separate explicit retirement.

Manifest sessions receive proxy variables from Fenced core. The bypass list includes
all enabled internal service aliases, including gateway and on-demand services; the
gateway adapter does not replace it.

## Generated manifest guidance

The adjacent guidance descriptor selects `agent-context.md` and the declared
`skills/` directories for new manifest sessions. Service capabilities select these
automatically; tooling-only extras require `guidance.extras`. The session's
`/context/fenced/AGENTS.md` lists exactly what was selected. Legacy home copies are
shadowed read-only, not rewritten. Session variables take precedence over legacy
endpoint examples. These documents do not prove a service is currently available.
