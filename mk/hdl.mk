# Shared rules for an HDL block (a directory with rtl/, tb/ and formal/).
#
# A block Makefile sets these variables, then includes this file:
#
#   BLOCK        short name used in messages                      (required)
#   TOP          top-level module for lint and synthesis          (required once rtl/ has code)
#   TOPS         several tops, each linted and synthesised on its own
#                (optional, defaults to TOP): for a block whose units are not
#                yet instantiated under one top
#   FORMAL_TOP   formal wrapper module, linted with -DFORMAL      (optional)
#   FORMAL_TOPS  several formal wrappers (optional, defaults to FORMAL_TOP)
#   FORMAL_SRCS  formal wrapper source files                      (optional)
#   FORMAL_DEFINES  extra defines for linting the formal wrappers, e.g.
#                -DRISCV_FORMAL (optional; the .sby files set their own)
#   TIMING_TOPS  timing wrappers for `make timing` (optional)
#   TIMING_SRCS  their source files, compiled after rtl/sources.f  (optional)
#
# Conventions (doc/build_system.md):
#   rtl/sources.f   ordered list of RTL files, packages first, one per line,
#                   relative to the block directory; `//` starts a comment line.
#                   The cocotb runner (verification/scripts/cocotb_flow.py) reads
#                   the same file, so the list is kept in one place.
#   tb/test_*.py    cocotb tests, each with a pytest entry point.
#   formal/*.sby    SymbiYosys jobs.
#
# Targets: lint sim formal synth timing clean. Every output goes to build/.
# A block with no RTL, tests or proofs yet skips the step and succeeds.

include $(dir $(lastword $(MAKEFILE_LIST)))config.mk

BLOCK_DIR  := $(CURDIR)
BUILD_DIR  ?= $(BLOCK_DIR)/build
FILELIST   ?= rtl/sources.f
TB_DIR     ?= tb
FORMAL_DIR ?= formal

TOPS        ?= $(TOP)
FORMAL_TOPS ?= $(FORMAL_TOP)

RTL_SRCS  := $(if $(wildcard $(FILELIST)),$(addprefix $(BLOCK_DIR)/,$(shell grep -v -e '^//' -e '^[[:space:]]*$$' $(FILELIST))))
TB_TESTS  := $(wildcard $(TB_DIR)/test_*.py)
SBY_FILES := $(wildcard $(FORMAL_DIR)/*.sby)

.PHONY: lint sim formal synth timing clean

lint:
ifeq ($(strip $(RTL_SRCS)),)
	@echo "[$(BLOCK)] lint: no RTL yet, skipped"
else
	@for t in $(TOPS); do \
	  echo "[$(BLOCK)] lint: $$t"; \
	  $(VERILATOR) $(VERILATOR_LINT_FLAGS) --top-module $$t $(RTL_SRCS) || exit 1; \
	done
	@for t in $(FORMAL_TOPS); do \
	  echo "[$(BLOCK)] lint: $$t (-DFORMAL $(FORMAL_DEFINES))"; \
	  $(VERILATOR) $(VERILATOR_LINT_FLAGS) -DFORMAL $(FORMAL_DEFINES) --top-module $$t $(RTL_SRCS) $(addprefix $(BLOCK_DIR)/,$(FORMAL_SRCS)) || exit 1; \
	done
endif

sim:
ifeq ($(strip $(TB_TESTS)),)
	@echo "[$(BLOCK)] sim: no cocotb tests yet, skipped"
else
	@echo "[$(BLOCK)] sim: $(notdir $(TB_TESTS))"
	@mkdir -p $(BUILD_DIR)/sim
	cd $(TB_DIR) && $(PYTHON) -m pytest $(PYTEST_FLAGS) --junitxml=$(BUILD_DIR)/sim/junit.xml $(notdir $(TB_TESTS))
endif

formal:
ifeq ($(strip $(SBY_FILES)),)
	@echo "[$(BLOCK)] formal: no SymbiYosys jobs yet, skipped"
else
	@mkdir -p $(BUILD_DIR)/formal
	@# sby resolves [files] paths against the current directory, so run it from formal/.
	@for f in $(SBY_FILES); do \
	  n=$$(basename $$f .sby); \
	  echo "[$(BLOCK)] formal: $$n"; \
	  (cd $(FORMAL_DIR) && $(SBY) -f --prefix $(BUILD_DIR)/formal/$$n $$n.sby) || exit 1; \
	done
endif

synth:
ifeq ($(strip $(RTL_SRCS)),)
	@echo "[$(BLOCK)] synth: no RTL yet, skipped"
else
	@mkdir -p $(BUILD_DIR)/synth
	@for t in $(TOPS); do \
	  echo "[$(BLOCK)] synth: $$t (Yosys generic synthesis via slang)"; \
	  $(YOSYS) -q -m slang -l $(BUILD_DIR)/synth/$$t.log \
	    -p "read_slang $(RTL_SRCS) --top $$t; synth -top $$t; check -assert; tee -q -o $(BUILD_DIR)/synth/$${t}_stat.txt stat" || exit 1; \
	  echo "[$(BLOCK)] synth: cell report in $(BUILD_DIR)/synth/$${t}_stat.txt"; \
	done
endif

# ECP5 proxy timing check (architecture spec §9, AD6): synth_ecp5, then
# nextpnr-ecp5 out of context; fails if Fmax is below TIMING_MHZ.
timing:
ifeq ($(strip $(TIMING_TOPS)),)
	@echo "[$(BLOCK)] timing: no timing wrappers yet, skipped"
else
	@mkdir -p $(BUILD_DIR)/timing
	@for t in $(TIMING_TOPS); do \
	  echo "[$(BLOCK)] timing: $$t (ECP5 $(TIMING_DEVICE), target $(TIMING_MHZ) MHz)"; \
	  $(YOSYS) -q -m slang -l $(BUILD_DIR)/timing/$$t.synth.log \
	    -p "read_slang $(RTL_SRCS) $(addprefix $(BLOCK_DIR)/,$(TIMING_SRCS)) --top $$t; synth_ecp5 -top $$t -json $(BUILD_DIR)/timing/$$t.json" || exit 1; \
	  $(NEXTPNR_ECP5) --$(TIMING_DEVICE) --package $(TIMING_PACKAGE) --out-of-context \
	    --freq $(TIMING_MHZ) --seed $(TIMING_SEED) --timing-allow-fail \
	    --json $(BUILD_DIR)/timing/$$t.json --report $(BUILD_DIR)/timing/$${t}_report.json \
	    -l $(BUILD_DIR)/timing/$$t.pnr.log > /dev/null 2>&1 || exit 1; \
	  $(PYTHON) $(REPO_ROOT)/mk/timing_report.py $(BUILD_DIR)/timing/$${t}_report.json \
	    $(BUILD_DIR)/timing/$$t.pnr.log $(TIMING_MHZ) || exit 1; \
	done
endif

clean:
	rm -rf $(BUILD_DIR)
