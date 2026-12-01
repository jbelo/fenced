---
name: foundationdb-connect
description: Connect to the local harness FoundationDB and diagnose cluster-file or connectivity problems from an agent container.
---

# Connect to FoundationDB

Use the developer's overrides when supplied; these are local harness defaults, not live service status. Report missing services, tools, schemas, or credentials to the developer. Container provisioning and persistent-state cleanup remain host responsibilities.

Managed manifest sessions already set `FDB_CLUSTER_FILE` to a session-local file
under `/tmp`. Preserve that setting. Check status with the command below and report
unavailable service or client/version errors to the developer. Do not initialize
or reconfigure a database.

For legacy environments without that variable, use the actual cluster file, normally
`$HOME/.fdb.cluster`, installed separately by the host. A hostname alone is not
a complete FoundationDB connection string. When no variable is set and that file exists:

```sh
: "${FDB_CLUSTER_FILE:=$HOME/.fdb.cluster}"
export FDB_CLUSTER_FILE
```

If the cluster file is missing or points to an unreachable coordinator, report
that to the developer. When `fdbcli` is available, inspect connectivity with:

```sh
fdbcli -C "$FDB_CLUSTER_FILE" --exec 'status minimal'
```
