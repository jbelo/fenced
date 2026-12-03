---
name: redpanda-connect
description: Inspect declared Kafka/Redpanda using KAFKA_BROKERS.
---
# redpanda-connect

Use session-provided KAFKA_BROKERS; do not overwrite it with a legacy hostname.
```sh
test -n "$KAFKA_BROKERS"
rpk cluster info -X brokers="$KAFKA_BROKERS"
```
This is a read-only check, not authorization to create topics or alter retention.
Application code must use the same bootstrap brokers. Ask the host operator about
missing tools, unavailable/on-demand services or required topics; no Docker access.
