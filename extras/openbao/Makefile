ROOT_DIR := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))/../..)
OPENBAO_VERSION ?= 2.7.1
OPENBAO_IMAGE ?= quay.io/openbao/openbao:$(OPENBAO_VERSION)
OPENBAO_CONTAINER ?= go-agent-openbao
AGENT_INTERNAL_NETWORK ?= go-agent-internal-net
AGENT_IMAGE ?= go-agent
AGENT_OPENBAO_IMAGE ?= go-agent-openbao

.PHONY: help openbao-up openbao-down openbao-ready openbao-logs agent-openbao-build
agent-openbao-build:
	docker build --build-arg BASE_IMAGE=$(AGENT_IMAGE) \
		--build-arg OPENBAO_IMAGE=$(OPENBAO_IMAGE) -t $(AGENT_OPENBAO_IMAGE) \
		-f $(ROOT_DIR)/extras/openbao/Dockerfile $(ROOT_DIR)/extras/openbao

# Separate TLS test instance; preserves the existing plain-HTTP service.
.PHONY: openbao-tls-up openbao-tls-install openbao-tls-ready openbao-tls-down openbao-tls-clean
export AGENT_IMAGE OPENBAO_IMAGE AGENT_INTERNAL_NETWORK

.DEFAULT_GOAL := help
.PHONY: help openbao-up openbao-down openbao-ready openbao-logs openbao-tls-up openbao-tls-install openbao-tls-ready openbao-tls-down openbao-tls-clean
help:
	@printf "%s\n" "Make: builds, checks and Public API caches only." "Supported targets: agent-openbao-build" "Lifecycle: fenced --help; retired targets fail without touching resources."

openbao-up:
	@printf "%s\n" "openbao-up is retired. Select a manifest explicitly: fenced create/start/stop --env NAME or fenced service start/stop/status --env NAME SERVICE. No legacy resource is touched." >&2; exit 2

openbao-down:
	@printf "%s\n" "openbao-down is retired. Select a manifest explicitly: fenced create/start/stop --env NAME or fenced service start/stop/status --env NAME SERVICE. No legacy resource is touched." >&2; exit 2

openbao-ready:
	@printf "%s\n" "openbao-ready is retired. Select a manifest explicitly: fenced create/start/stop --env NAME or fenced service start/stop/status --env NAME SERVICE. No legacy resource is touched." >&2; exit 2

openbao-logs:
	@printf "%s\n" "openbao-logs is retired. Legacy default-resource logs are retired. fenced plan --env NAME and fenced service status --env NAME provide diagnostics, not log streaming." >&2; exit 2

openbao-tls-up:
	@printf "%s\n" "openbao-tls-up is retired. Select a manifest explicitly: fenced create/start/stop --env NAME or fenced service start/stop/status --env NAME SERVICE. No legacy resource is touched." >&2; exit 2

openbao-tls-install:
	@printf "%s\n" "openbao-tls-install is retired. Select a manifest explicitly: fenced create/start/stop --env NAME or fenced service start/stop/status --env NAME SERVICE. No legacy resource is touched." >&2; exit 2

openbao-tls-ready:
	@printf "%s\n" "openbao-tls-ready is retired. Select a manifest explicitly: fenced create/start/stop --env NAME or fenced service start/stop/status --env NAME SERVICE. No legacy resource is touched." >&2; exit 2

openbao-tls-down:
	@printf "%s\n" "openbao-tls-down is retired. Select a manifest explicitly: fenced create/start/stop --env NAME or fenced service start/stop/status --env NAME SERVICE. No legacy resource is touched." >&2; exit 2

openbao-tls-clean:
	@printf "%s\n" "openbao-tls-clean is retired. Review fenced plan --env NAME; explicit fenced delete --env NAME --purge retires private environment data. Shared caches use fenced pool." >&2; exit 2
