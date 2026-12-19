# Shared build configuration, included by every Makefile in the repository.
#
# Tools are found on PATH (see doc/setup.md). Each can be overridden on the
# command line, e.g. `make lint VERILATOR=/path/to/verilator`.
#
# Kept compatible with GNU make 3.81, the version macOS ships as /usr/bin/make.

REPO_ROOT := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))/..)

# ---- Python virtual environment ---------------------------------------------
# If the repository's .venv exists, put it first on PATH for every recipe.
# cocotb's generated Verilator makefiles call `python3` by name, so the venv's
# interpreter must win over any other Python on PATH.
VENV ?= $(REPO_ROOT)/.venv
# PYTHON names the venv's interpreter directly: make runs a recipe without
# shell syntax through its own PATH lookup, which ignores the export below.
ifneq ($(wildcard $(VENV)/bin/python3),)
  export PATH := $(VENV)/bin:$(PATH)
  export VIRTUAL_ENV := $(VENV)
  PYTHON ?= $(VENV)/bin/python3
endif
PYTHON ?= python3

# ---- HDL tools ----------------------------------------------------------------
VERILATOR ?= verilator
YOSYS     ?= yosys
SBY       ?= sby
SV2V      ?= sv2v

# Verilator lint: every warning on, and warnings are errors. Project-wide
# waivers live in mk/verilator_lint.vlt (see doc/coding_style.md).
VERILATOR_LINT_FLAGS ?= --lint-only -Wall $(REPO_ROOT)/mk/verilator_lint.vlt

# ---- RISC-V software tools ----------------------------------------------------
RISCV_PREFIX ?= riscv32-unknown-elf-
SPIKE        ?= spike
MARCH        ?= rv32im_zicsr_zfinx
MABI         ?= ilp32
SPIKE_ISA    ?= $(MARCH)
