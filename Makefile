# Builds/checks only. Environment lifecycle belongs to manifest Fenced.
REPO_DIR := $(abspath $(dir $(lastword $(MAKEFILE_LIST))))
AGENT_IMAGE ?= go-agent
EGRESS_PROXY_IMAGE ?= go-agent-egress-proxy-image
PROXY_DOCKERFILE := $(REPO_DIR)/Dockerfile.squid
PI_VERSION ?= $(shell cat "$(REPO_DIR)/scripts/pi-version")
.PHONY: build egress-proxy-build

build:
	docker build -t $(AGENT_IMAGE) .

egress-proxy-build:
	docker build -t $(EGRESS_PROXY_IMAGE) -f $(PROXY_DOCKERFILE) $(REPO_DIR)

.PHONY: egress-go-verify

.DEFAULT_GOAL := help
.PHONY: help volumes init-volumes install-agent-pi migrate-agent-pi install-agent-tmux install-agent-context install networks egress-proxy-up egress-proxy-down egress-proxy-logs egress-init egress-verify egress-go-verify clean
help:
	@printf "%s\n" "Make: builds, checks and Public API caches only." "Supported targets: build, egress-proxy-build" "Lifecycle: fenced --help; retired targets fail without touching resources."

volumes:
	@printf "%s\n" "volumes is retired. Select a manifest explicitly: fenced create/start/stop --env NAME or fenced service start/stop/status --env NAME SERVICE. No legacy resource is touched." >&2; exit 2

init-volumes:
	@printf "%s\n" "init-volumes is retired. Select a manifest explicitly: fenced create/start/stop --env NAME or fenced service start/stop/status --env NAME SERVICE. No legacy resource is touched." >&2; exit 2

install-agent-pi:
	@printf "%s\n" "install-agent-pi is retired. New private homes are prepared by fenced create --env NAME. Existing homes are updated explicitly inside their session; no home is changed here." >&2; exit 2

migrate-agent-pi:
	@printf "%s\n" "migrate-agent-pi is retired. New private homes are prepared by fenced create --env NAME. Existing homes are updated explicitly inside their session; no home is changed here." >&2; exit 2

install-agent-tmux:
	@printf "%s\n" "install-agent-tmux is retired. New private homes are prepared by fenced create --env NAME. Existing homes are updated explicitly inside their session; no home is changed here." >&2; exit 2

install-agent-context:
	@printf "%s\n" "install-agent-context is retired. Guidance is generated at fenced shell --env NAME from the manifest." >&2; exit 2

install:
	@printf "%s\n" "install is retired. Run ./fenced install from the reviewed checkout." >&2; exit 2

networks:
	@printf "%s\n" "networks is retired. Select a manifest explicitly: fenced create/start/stop --env NAME or fenced service start/stop/status --env NAME SERVICE. No legacy resource is touched." >&2; exit 2

egress-proxy-up:
	@printf "%s\n" "egress-proxy-up is retired. Select a manifest explicitly: fenced create/start/stop --env NAME or fenced service start/stop/status --env NAME SERVICE. No legacy resource is touched." >&2; exit 2

egress-proxy-down:
	@printf "%s\n" "egress-proxy-down is retired. Select a manifest explicitly: fenced create/start/stop --env NAME or fenced service start/stop/status --env NAME SERVICE. No legacy resource is touched." >&2; exit 2

egress-proxy-logs:
	@printf "%s\n" "egress-proxy-logs is retired. Legacy default-resource logs are retired. fenced plan --env NAME and fenced service status --env NAME provide diagnostics, not log streaming." >&2; exit 2

egress-init:
	@printf "%s\n" "egress-init is retired. Select a manifest explicitly: fenced create/start/stop --env NAME or fenced service start/stop/status --env NAME SERVICE. No legacy resource is touched." >&2; exit 2

egress-verify:
	@printf "%s\n" "egress-verify is retired. Run fenced check --env NAME." >&2; exit 2

egress-go-verify:
	@printf "%s\n" "egress-go-verify is retired. Run fenced check --env NAME --go." >&2; exit 2

clean:
	@printf "%s\n" "clean is retired. Review fenced plan --env NAME; explicit fenced delete --env NAME --purge retires private environment data. Shared caches use fenced pool." >&2; exit 2
