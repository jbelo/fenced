# kms

Manifest Fenced is the only supported environment lifecycle. Legacy Make lifecycle,
home-installation, log/client and cleanup targets fail without touching resources.
Use `fenced create/start/stop --env NAME` and `fenced service start/stop/status --env NAME SERVICE`.
Read generated connection skills in each session. No implicit default stack is selected.

Run KMS zones as native session/tmux processes with the `kms-run` skill. Container targets, including `kms-check`, are retired.

## Generated manifest guidance

The adjacent guidance descriptor selects `agent-context.md` and the declared
`skills/` directories for new manifest sessions. Service capabilities select these
automatically; tooling-only extras require `guidance.extras`. The session's
`/context/fenced/AGENTS.md` lists exactly what was selected. Legacy home copies are
shadowed read-only, not rewritten. Session variables take precedence over legacy
endpoint examples. These documents do not prove a service is currently available.

## Manifest integration-test helper

Selecting guidance.extras: [kms] includes kms-run/kms-test-env (invoke with bash).
It checks TLS OpenBao, FoundationDB, Redpanda and XKS then sets command-scoped KMS
external configuration and XKS trust. The owner authorizes test-owned fixture
provisioning by requesting the test run; the helper does not create containers or
services. Use scratch test resources. The KMS TokenReview callback uses the unique
session alias and port 18443. Public XKS fixture credentials match the packaged
proxy; no owner credentials are read. See the skill for invocation and constraints.
