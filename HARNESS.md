# Fenced workflow

Make owns image builds, checks and Public API dependency caches. Manifest Fenced owns
all environment resources, sessions, service lifecycle, initialization and guidance.
See [installation and commands](host/INSTALL.md) and [the contract](host/SPEC.md).

```sh
make build
make egress-proxy-build
make -f extras/all/Makefile agent-all-build agent-all-check
./fenced init --env NAME --workspace /absolute/workspace --without-gateway
./fenced create --env NAME
./fenced start --env NAME
./fenced shell --env NAME
```

Select the intended manifest; inspect `fenced plan --env NAME` before changes.
`fenced service start/stop/status --env NAME SERVICE` controls a managed service.
`fenced check --env NAME` checks selected-environment egress without starting or
reconfiguring resources; `--go` requests a temporary public Go download probe.
Cassandra can opt into additive schema initialization through its manifest init option.

Fresh private homes receive pinned Pi and tmux setup. Imported/existing homes are not
overwritten. Guidance and selected skills are generated read-only at session start;
there is no Make home refresh. Update Pi explicitly inside the selected session.
Host installation is `./fenced install` from a reviewed checkout, performed by the owner.

Retired Make names remain failure-only compatibility stubs. They have no lifecycle
prerequisites and never delegate to a default environment, even with old variable
overrides. Repository callers are migrated; unknown personal/external callers must be
updated explicitly. No installed wrapper or existing legacy resource is modified by
this repository change. Legacy stack retirement is a separate owner operation.

`make clean` no longer deletes volumes. Environment deletion/purge and pool retirement
require explicit Fenced selection. Legacy logs/client targets are retired; current
service status and plan are diagnostics, not invented log-streaming replacements.
See each extra README and `make -f extras/EXTRA/Makefile help` for supported builds/checks.
