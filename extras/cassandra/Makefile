ROOT_DIR := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))/../..)
EXTRA_DIR := $(ROOT_DIR)/extras/cassandra

CASSANDRA_VERSION ?= 4.1.10
CASSANDRA_IMAGE ?= cassandra:$(CASSANDRA_VERSION)
CASSANDRA_CONTAINER ?= go-agent-cassandra
CASSANDRA_DATA_VOLUME ?= go-agent-cassandra-data
CASSANDRA_HEAP ?= 1G
CASSANDRA_WAIT_ATTEMPTS ?= 60
CASSANDRA_DOCKER_RUN_EXTRA ?=
AGENT_INTERNAL_NETWORK ?= go-agent-internal-net

.DEFAULT_GOAL := help
.PHONY: help networks cassandra-up cassandra-ready cassandra-cqlsh cassandra-logs cassandra-status cassandra-down cassandra-clean-data


.DEFAULT_GOAL := help
.PHONY: help networks cassandra-up cassandra-down cassandra-ready cassandra-cqlsh cassandra-logs cassandra-status cassandra-clean-data
help:
	@printf "%s\n" "Make: builds, checks and Public API caches only." "Supported targets: " "Lifecycle: fenced --help; retired targets fail without touching resources."

networks:
	@printf "%s\n" "networks is retired. Select a manifest explicitly: fenced create/start/stop --env NAME or fenced service start/stop/status --env NAME SERVICE. No legacy resource is touched." >&2; exit 2

cassandra-up:
	@printf "%s\n" "cassandra-up is retired. Select a manifest explicitly: fenced create/start/stop --env NAME or fenced service start/stop/status --env NAME SERVICE. No legacy resource is touched." >&2; exit 2

cassandra-down:
	@printf "%s\n" "cassandra-down is retired. Select a manifest explicitly: fenced create/start/stop --env NAME or fenced service start/stop/status --env NAME SERVICE. No legacy resource is touched." >&2; exit 2

cassandra-ready:
	@printf "%s\n" "cassandra-ready is retired. Select a manifest explicitly: fenced create/start/stop --env NAME or fenced service start/stop/status --env NAME SERVICE. No legacy resource is touched." >&2; exit 2

cassandra-cqlsh:
	@printf "%s\n" "cassandra-cqlsh is retired. Use the generated connection skill/client environment in fenced shell --env NAME." >&2; exit 2

cassandra-logs:
	@printf "%s\n" "cassandra-logs is retired. Legacy default-resource logs are retired. fenced plan --env NAME and fenced service status --env NAME provide diagnostics, not log streaming." >&2; exit 2

cassandra-status:
	@printf "%s\n" "cassandra-status is retired. Select a manifest explicitly: fenced create/start/stop --env NAME or fenced service start/stop/status --env NAME SERVICE. No legacy resource is touched." >&2; exit 2

cassandra-clean-data:
	@printf "%s\n" "cassandra-clean-data is retired. Review fenced plan --env NAME; explicit fenced delete --env NAME --purge retires private environment data. Shared caches use fenced pool." >&2; exit 2
