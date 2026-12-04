ROOT_DIR := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))/../..)
INSTALL_DIR ?= $(HOME)/.local/bin

.PHONY: help memty-install


.DEFAULT_GOAL := help
.PHONY: help memty-install
help:
	@printf "%s\n" "Make: builds, checks and Public API caches only." "Supported targets: " "Lifecycle: fenced --help; retired targets fail without touching resources."

memty-install:
	@printf "%s\n" "memty-install is retired. Declare context folders/skills in the manifest; generated guidance replaces legacy home installation." >&2; exit 2
