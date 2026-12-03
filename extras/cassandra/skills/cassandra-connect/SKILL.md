---
name: cassandra-connect
description: Connect to declared Cassandra using CASSANDRA_HOST and CASSANDRA_PORT.
---
# cassandra-connect

Use CASSANDRA_HOST and CASSANDRA_PORT from the session; do not use a legacy alias.
```sh
test -n "$CASSANDRA_HOST" && test -n "$CASSANDRA_PORT"
cqlsh "$CASSANDRA_HOST" "$CASSANDRA_PORT" -e 'SELECT release_version FROM system.local;'
```
This does not prove a project keyspace/schema exists. Read project configuration
and report missing prerequisites. Never create/migrate schemas as a connectivity
check. If the service is stopped/on-demand, ask the host operator to start it.
