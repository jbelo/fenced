ROOT_DIR := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))/../..)

REDPANDA_VERSION ?= v26.1.6
REDPANDA_IMAGE ?= docker.redpanda.com/redpandadata/redpanda:$(REDPANDA_VERSION)
REDPANDA_CONTAINER ?= go-agent-redpanda
REDPANDA_DATA_VOLUME ?= go-agent-redpanda-data
REDPANDA_PORT ?= 9092
REDPANDA_DOCKER_RUN_EXTRA ?=
REDPANDA_MEMORY ?= 512M
REDPANDA_SMP ?= 1

AGENT_INTERNAL_NETWORK ?= go-agent-internal-net
AGENT_IMAGE ?= go-agent
AGENT_REDPANDA_IMAGE ?= go-agent-redpanda
AGENT_REDPANDA_DOCKERFILE ?= $(ROOT_DIR)/extras/redpanda/Dockerfile

.PHONY: help networks redpanda-up redpanda-down redpanda-logs redpanda-rpk redpanda-ready redpanda-clean-data agent-redpanda-build

agent-redpanda-build:
	docker build \
		--build-arg BASE_IMAGE=$(AGENT_IMAGE) \
		--build-arg REDPANDA_VERSION=$(REDPANDA_VERSION) \
		-t $(AGENT_REDPANDA_IMAGE) \
		-f $(AGENT_REDPANDA_DOCKERFILE) \
		$(ROOT_DIR)/extras/redpanda

.DEFAULT_GOAL := help
.PHONY: help networks redpanda-up redpanda-down redpanda-logs redpanda-rpk redpanda-ready redpanda-clean-data
help:
	@printf "%s\n" "Make: builds, checks and Public API caches only." "Supported targets: agent-redpanda-build" "Lifecycle: fenced --help; retired targets fail without touching resources."

networks:
	@printf "%s\n" "networks is retired. Select a manifest explicitly: fenced create/start/stop --env NAME or fenced service start/stop/status --env NAME SERVICE. No legacy resource is touched." >&2; exit 2

redpanda-up:
	@printf "%s\n" "redpanda-up is retired. Select a manifest explicitly: fenced create/start/stop --env NAME or fenced service start/stop/status --env NAME SERVICE. No legacy resource is touched." >&2; exit 2

redpanda-down:
	@printf "%s\n" "redpanda-down is retired. Select a manifest explicitly: fenced create/start/stop --env NAME or fenced service start/stop/status --env NAME SERVICE. No legacy resource is touched." >&2; exit 2

redpanda-logs:
	@printf "%s\n" "redpanda-logs is retired. Legacy default-resource logs are retired. fenced plan --env NAME and fenced service status --env NAME provide diagnostics, not log streaming." >&2; exit 2

redpanda-rpk:
	@printf "%s\n" "redpanda-rpk is retired. Use the generated connection skill/client environment in fenced shell --env NAME." >&2; exit 2

redpanda-ready:
	@printf "%s\n" "redpanda-ready is retired. Select a manifest explicitly: fenced create/start/stop --env NAME or fenced service start/stop/status --env NAME SERVICE. No legacy resource is touched." >&2; exit 2

redpanda-clean-data:
	@printf "%s\n" "redpanda-clean-data is retired. Review fenced plan --env NAME; explicit fenced delete --env NAME --purge retires private environment data. Shared caches use fenced pool." >&2; exit 2
