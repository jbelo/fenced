ROOT_DIR := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))/../..)

FDB_VERSION ?= 7.3.68
FDB_IMAGE ?= foundationdb/foundationdb:$(FDB_VERSION)
FDB_CONTAINER ?= go-agent-fdb
FDB_DATA_VOLUME ?= go-agent-fdb-data
FDB_PORT ?= 4500
FDB_SOURCE ?=
FDB_DOCKER_RUN_EXTRA ?=
FDB_CLUSTER_SOURCE ?= /var/fdb/fdb.cluster

AGENT_INTERNAL_NETWORK ?= go-agent-internal-net
AGENT_IMAGE ?= go-agent
AGENTHOME ?= agenthome
AGENT_HOME ?= /home/agent
FDB_CLUSTER_DEST ?= $(AGENT_HOME)/.fdb.cluster
AGENT_FDB_IMAGE ?= go-agent-fdb
AGENT_FDB_DOCKERFILE ?= $(ROOT_DIR)/extras/foundationdb/Dockerfile

.PHONY: help networks fdb-image-build-source fdb-up fdb-down fdb-init fdb-cli fdb-logs fdb-cluster-show fdb-cluster-install-agenthome fdb-clean-data agent-fdb-build

fdb-image-build-source:
	@test -n "$(FDB_SOURCE)" || (echo "error: set FDB_SOURCE=/path/to/foundationdb" >&2; exit 1)
	docker build \
		--platform linux/arm64 \
		--build-arg FDB_VERSION=$(FDB_VERSION) \
		--target foundationdb \
		-t $(FDB_IMAGE) \
		$(FDB_SOURCE)/packaging/docker

agent-fdb-build:
	docker build \
		--build-arg BASE_IMAGE=$(AGENT_IMAGE) \
		--build-arg FDB_VERSION=$(FDB_VERSION) \
		-t $(AGENT_FDB_IMAGE) \
		-f $(AGENT_FDB_DOCKERFILE) \
		$(ROOT_DIR)/extras/foundationdb

.DEFAULT_GOAL := help
.PHONY: help networks fdb-up fdb-down fdb-init fdb-cli fdb-logs fdb-cluster-show fdb-cluster-install-agenthome fdb-clean-data
help:
	@printf "%s\n" "Make: builds, checks and Public API caches only." "Supported targets: fdb-image-build-source, agent-fdb-build" "Lifecycle: fenced --help; retired targets fail without touching resources."

networks:
	@printf "%s\n" "networks is retired. Select a manifest explicitly: fenced create/start/stop --env NAME or fenced service start/stop/status --env NAME SERVICE. No legacy resource is touched." >&2; exit 2

fdb-up:
	@printf "%s\n" "fdb-up is retired. Select a manifest explicitly: fenced create/start/stop --env NAME or fenced service start/stop/status --env NAME SERVICE. No legacy resource is touched." >&2; exit 2

fdb-down:
	@printf "%s\n" "fdb-down is retired. Select a manifest explicitly: fenced create/start/stop --env NAME or fenced service start/stop/status --env NAME SERVICE. No legacy resource is touched." >&2; exit 2

fdb-init:
	@printf "%s\n" "fdb-init is retired. Select a manifest explicitly: fenced create/start/stop --env NAME or fenced service start/stop/status --env NAME SERVICE. No legacy resource is touched." >&2; exit 2

fdb-cli:
	@printf "%s\n" "fdb-cli is retired. Use the generated connection skill/client environment in fenced shell --env NAME." >&2; exit 2

fdb-logs:
	@printf "%s\n" "fdb-logs is retired. Legacy default-resource logs are retired. fenced plan --env NAME and fenced service status --env NAME provide diagnostics, not log streaming." >&2; exit 2

fdb-cluster-show:
	@printf "%s\n" "fdb-cluster-show is retired. Use the generated connection skill/client environment in fenced shell --env NAME." >&2; exit 2

fdb-cluster-install-agenthome:
	@printf "%s\n" "fdb-cluster-install-agenthome is retired. Use the generated connection skill/client environment in fenced shell --env NAME." >&2; exit 2

fdb-clean-data:
	@printf "%s\n" "fdb-clean-data is retired. Review fenced plan --env NAME; explicit fenced delete --env NAME --purge retires private environment data. Shared caches use fenced pool." >&2; exit 2
