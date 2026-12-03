---
name: kms-connect
description: Connect to KMS only through explicitly supplied project endpoints.
---
# kms-connect

This tooling selection does not provision KMS servers or declare endpoint values.
Read the selected project's configuration and use only owner-supplied zone endpoints;
never invent go-agent hostnames. Keep TLS checks enabled. Probe the documented
/internal/health endpoint only after confirming the intended target and authorization.
The manifest guide lists actual dependencies; BAO_ADDR, KAFKA_BROKERS and
FDB_CLUSTER_FILE are available only when their capabilities are enabled. Missing
services, schemas or credentials must be reported, not silently created.
