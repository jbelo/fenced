ROOT_DIR := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))/../..)
EXTRA_DIR := $(ROOT_DIR)/extras/xks-test-proxy

XKS_PROXY_BASE_IMAGE ?= registry.internal.exoscale.ch/exoscale/kms-xks-proxy:015d4d11ba534da18cbc5e24cef2727e2209d0c1
XKS_PROXY_IMAGE ?= go-agent-xks-test-proxy
XKS_PROXY_RUNTIME_IMAGE ?= $(XKS_PROXY_IMAGE)-runtime
XKS_PROXY_SSH_DIR ?= $(EXTRA_DIR)/.local/ssh
XKS_PROXY_CONTAINER ?= go-agent-xks-test-proxy
XKS_PROXY_HOSTNAME ?= xks-proxy.test
XKS_PROXY_DATA_VOLUME ?= go-agent-xks-test-proxy-data
XKS_PROXY_TLS_DIR ?= $(EXTRA_DIR)/.local/tls
XKS_PROXY_SETTINGS ?= $(EXTRA_DIR)/settings.toml
XKS_PROXY_DOCKER_RUN_EXTRA ?=
AGENT_INTERNAL_NETWORK ?= go-agent-internal-net
AGENT_IMAGE ?= go-agent
AGENTHOME ?= agenthome
AGENT_HOME ?= /home/agent
AGENT_UID ?= $(shell id -u)
AGENT_GID ?= $(shell id -g)

.DEFAULT_GOAL := help
.PHONY: xks-test-proxy-build xks-test-proxy-ssh-setup xks-test-proxy-install-ssh
.PHONY: help xks-test-proxy-tls xks-test-proxy-check xks-test-proxy-up xks-test-proxy-ready xks-test-proxy-install-ca xks-test-proxy-status xks-test-proxy-logs xks-test-proxy-down

xks-test-proxy-check:
	docker run --rm --network none --read-only --tmpfs /tmp:rw,mode=1777 --entrypoint /bin/sh "$(XKS_PROXY_IMAGE)" -ec 'test -x /usr/sbin/xks-proxy; command -v softhsm2-util; command -v openssl; command -v curl'


# Install only the public trust anchor, never server/CA private keys or settings.
xks-test-proxy-build:
	docker build --build-arg "BASE_IMAGE=$(XKS_PROXY_BASE_IMAGE)" -t "$(XKS_PROXY_IMAGE)" "$(EXTRA_DIR)"



.DEFAULT_GOAL := help
.PHONY: help xks-test-proxy-tls xks-test-proxy-up xks-test-proxy-ready xks-test-proxy-install-ca xks-test-proxy-status xks-test-proxy-logs xks-test-proxy-down xks-test-proxy-ssh-setup xks-test-proxy-install-ssh
help:
	@printf "%s\n" "Make: builds, checks and Public API caches only." "Supported targets: xks-test-proxy-check, xks-test-proxy-build" "Lifecycle: fenced --help; retired targets fail without touching resources."

xks-test-proxy-tls:
	@printf "%s\n" "xks-test-proxy-tls is retired. Select a manifest explicitly: fenced create/start/stop --env NAME or fenced service start/stop/status --env NAME SERVICE. No legacy resource is touched." >&2; exit 2

xks-test-proxy-up:
	@printf "%s\n" "xks-test-proxy-up is retired. Select a manifest explicitly: fenced create/start/stop --env NAME or fenced service start/stop/status --env NAME SERVICE. No legacy resource is touched." >&2; exit 2

xks-test-proxy-ready:
	@printf "%s\n" "xks-test-proxy-ready is retired. Select a manifest explicitly: fenced create/start/stop --env NAME or fenced service start/stop/status --env NAME SERVICE. No legacy resource is touched." >&2; exit 2

xks-test-proxy-install-ca:
	@printf "%s\n" "xks-test-proxy-install-ca is retired. Select a manifest explicitly: fenced create/start/stop --env NAME or fenced service start/stop/status --env NAME SERVICE. No legacy resource is touched." >&2; exit 2

xks-test-proxy-status:
	@printf "%s\n" "xks-test-proxy-status is retired. Select a manifest explicitly: fenced create/start/stop --env NAME or fenced service start/stop/status --env NAME SERVICE. No legacy resource is touched." >&2; exit 2

xks-test-proxy-logs:
	@printf "%s\n" "xks-test-proxy-logs is retired. Legacy default-resource logs are retired. fenced plan --env NAME and fenced service status --env NAME provide diagnostics, not log streaming." >&2; exit 2

xks-test-proxy-down:
	@printf "%s\n" "xks-test-proxy-down is retired. Select a manifest explicitly: fenced create/start/stop --env NAME or fenced service start/stop/status --env NAME SERVICE. No legacy resource is touched." >&2; exit 2

xks-test-proxy-ssh-setup:
	@printf "%s\n" "xks-test-proxy-ssh-setup is retired. XKS SSH is retired. Use the generated XKS skill in fenced shell --env NAME; no log command replacement is assumed." >&2; exit 2

xks-test-proxy-install-ssh:
	@printf "%s\n" "xks-test-proxy-install-ssh is retired. XKS SSH is retired. Use the generated XKS skill in fenced shell --env NAME; no log command replacement is assumed." >&2; exit 2
