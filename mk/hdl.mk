# Shared rules for an HDL block (a directory with rtl/, tb/ and formal/).
#
# A block Makefile sets these variables, then includes this file:
#
#   BLOCK        short name used in messages                      (required)
#   TOP          top-level module for lint and synthesis          (required once rtl/ has code)
#   FORMAL_TOP   formal wrapper module, linted with -DFORMAL      (optional)
#   FORMAL_SRCS  formal wrapper source files                      (optional)
#
# Conventions (doc/build_system.md):
#   rtl/sources.f   ordered list of RTL files, packages first, one per line,
#                   relative to the block directory; `//` starts a comment line.
#                   The cocotb runner (verification/scripts/cocotb_flow.py) reads
#                   the same file, so the list is kept in one place.
#   tb/test_*.py    cocotb tests, each with a pytest entry point.
#   formal/*.sby    SymbiYosys jobs.
#
# Targets: lint sim formal synth clean. Every output goes to build/.
# A block with no RTL, tests or proofs yet skips the step and succeeds.

include $(dir $(lastword $(MAKEFILE_LIST)))config.mk

BLOCK_DIR  := $(CURDIR)
BUILD_DIR  ?= $(BLOCK_DIR)/build
FILELIST   ?= rtl/sources.f
TB_DIR     ?= tb
FORMAL_DIR ?= formal

RTL_SRCS  := $(if $(wildcard $(FILELIST)),$(addprefix $(BLOCK_DIR)/,$(shell grep -v -e '^//' -e '^[[:space:]]*$$' $(FILELIST))))
TB_TESTS  := $(wildcard $(TB_DIR)/test_*.py)
SBY_FILES := $(wildcard $(FORMAL_DIR)/*.sby)

.PHONY: lint sim formal synth clean

lint:
ifeq ($(strip $(RTL_SRCS)),)
	@echo "[$(BLOCK)] lint: no RTL yet, skipped"
else
	@echo "[$(BLOCK)] lint: $(TOP)"
	$(VERILATOR) $(VERILATOR_LINT_FLAGS) --top-module $(TOP) $(RTL_SRCS)
ifneq ($(strip $(FORMAL_TOP)),)
	@echo "[$(BLOCK)] lint: $(FORMAL_TOP) (-DFORMAL)"
	$(VERILATOR) $(VERILATOR_LINT_FLAGS) -DFORMAL --top-module $(FORMAL_TOP) $(RTL_SRCS) $(addprefix $(BLOCK_DIR)/,$(FORMAL_SRCS))
endif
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
	@echo "[$(BLOCK)] synth: $(TOP) (Yosys generic synthesis via slang)"
	@mkdir -p $(BUILD_DIR)/synth
	$(YOSYS) -q -m slang -l $(BUILD_DIR)/synth/$(TOP).log \
	  -p "read_slang $(RTL_SRCS) --top $(TOP); synth -top $(TOP); check -assert; tee -q -o $(BUILD_DIR)/synth/$(TOP)_stat.txt stat"
	@echo "[$(BLOCK)] synth: cell report in $(BUILD_DIR)/synth/$(TOP)_stat.txt"
endif

clean:
	rm -rf $(BUILD_DIR)
