ROOT_DIR := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))/../..)

OBSIDIAN_DV_TASKS_SKILL_NAME ?= obsidian-dataview-tasks
OBSIDIAN_DV_TASKS_SKILL_SOURCE ?= $(ROOT_DIR)/extras/obsidian-dataview-tasks/skills/$(OBSIDIAN_DV_TASKS_SKILL_NAME)
CODEX_SKILLS_DIR ?= $(HOME)/.codex/skills

.PHONY: help obsidian-dv-tasks-skill-install


.DEFAULT_GOAL := help
.PHONY: help obsidian-dv-tasks-skill-install
help:
	@printf "%s\n" "Make: builds, checks and Public API caches only." "Supported targets: " "Lifecycle: fenced --help; retired targets fail without touching resources."

obsidian-dv-tasks-skill-install:
	@printf "%s\n" "obsidian-dv-tasks-skill-install is retired. Declare context folders/skills in the manifest; generated guidance replaces legacy home installation." >&2; exit 2
