ROOT_DIR := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))/../..)
KMS_EXTRA_DIR := $(ROOT_DIR)/extras/kms

KMS_SOURCE ?= $(ROOT_DIR)/branch-kms
KMS_IMAGE ?= kms
KMS_FDB_VERSION ?= 7.3.68
KMS_FDB_ARCH ?= aarch64
KMS_GVA_CONTAINER ?= go-agent-kms-gva2
KMS_FRA_CONTAINER ?= go-agent-kms-fra1
KMS_CONFIG_DIR ?= $(KMS_EXTRA_DIR)/config
KMS_SECRETS_DIR ?= $(KMS_SOURCE)/secrets
KMS_FDB_CLUSTER_FILE ?= $(KMS_EXTRA_DIR)/.local/fdb.cluster
KMS_ROOT_KEY_ID ?= 5383347d-35c9-4e56-86a2-d504e540c2f1
FDB_CONTAINER ?= go-agent-fdb
FDB_CLUSTER_SOURCE ?= /var/fdb/fdb.cluster
AGENT_INTERNAL_NETWORK ?= go-agent-internal-net
KMS_GVA_DOCKER_RUN_EXTRA ?=
KMS_FRA_DOCKER_RUN_EXTRA ?=

.PHONY: help kms-image-build kms-cluster-sync kms-check kms-gva-up kms-fra-up kms-up kms-gva-down kms-fra-down kms-down kms-gva-logs kms-fra-logs kms-status


.DEFAULT_GOAL := help
.PHONY: help kms-image-build kms-cluster-sync kms-check kms-gva-up kms-fra-up kms-up kms-gva-down kms-fra-down kms-down kms-gva-logs kms-fra-logs kms-status
help:
	@printf "%s\n" "Make: builds, checks and Public API caches only." "Supported targets: " "Lifecycle: fenced --help; retired targets fail without touching resources."

kms-image-build:
	@printf "%s\n" "kms-image-build is retired. Use the kms-run skill and native processes inside fenced shell --env NAME; no KMS container lifecycle remains." >&2; exit 2

kms-cluster-sync:
	@printf "%s\n" "kms-cluster-sync is retired. Use the kms-run skill and native processes inside fenced shell --env NAME; no KMS container lifecycle remains." >&2; exit 2

kms-check:
	@printf "%s\n" "kms-check is retired. Use the kms-run skill and native processes inside fenced shell --env NAME; no KMS container lifecycle remains." >&2; exit 2

kms-gva-up:
	@printf "%s\n" "kms-gva-up is retired. Use the kms-run skill and native processes inside fenced shell --env NAME; no KMS container lifecycle remains." >&2; exit 2

kms-fra-up:
	@printf "%s\n" "kms-fra-up is retired. Use the kms-run skill and native processes inside fenced shell --env NAME; no KMS container lifecycle remains." >&2; exit 2

kms-up:
	@printf "%s\n" "kms-up is retired. Use the kms-run skill and native processes inside fenced shell --env NAME; no KMS container lifecycle remains." >&2; exit 2

kms-gva-down:
	@printf "%s\n" "kms-gva-down is retired. Use the kms-run skill and native processes inside fenced shell --env NAME; no KMS container lifecycle remains." >&2; exit 2

kms-fra-down:
	@printf "%s\n" "kms-fra-down is retired. Use the kms-run skill and native processes inside fenced shell --env NAME; no KMS container lifecycle remains." >&2; exit 2

kms-down:
	@printf "%s\n" "kms-down is retired. Use the kms-run skill and native processes inside fenced shell --env NAME; no KMS container lifecycle remains." >&2; exit 2

kms-gva-logs:
	@printf "%s\n" "kms-gva-logs is retired. Use the kms-run skill and native processes inside fenced shell --env NAME; no KMS container lifecycle remains." >&2; exit 2

kms-fra-logs:
	@printf "%s\n" "kms-fra-logs is retired. Use the kms-run skill and native processes inside fenced shell --env NAME; no KMS container lifecycle remains." >&2; exit 2

kms-status:
	@printf "%s\n" "kms-status is retired. Use the kms-run skill and native processes inside fenced shell --env NAME; no KMS container lifecycle remains." >&2; exit 2
