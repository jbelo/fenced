---
name: foundationdb-connect
description: Check declared FoundationDB using its session cluster file.
---
# foundationdb-connect

Use FDB_CLUSTER_FILE supplied by the session; do not invent an address or copy a
legacy cluster file. The fdbcli/libfdb_c versions must match the declared server.
```sh
test -n "$FDB_CLUSTER_FILE" && test -r "$FDB_CLUSTER_FILE"
fdbcli -C "$FDB_CLUSTER_FILE" --exec 'status minimal'
```
Do not initialize/reconfigure the database or dump application data. Report missing
cluster files, tools or unavailable services to the host operator.
