# B-WCT26-1 top-level build. Run `make help` for the targets.
# How it works and how to add a block: doc/build_system.md.

include mk/config.mk

# HDL blocks, in the order they are checked. Each has a Makefile built on mk/hdl.mk.
HDL_DIRS := verification/hello_world fp_lib risc_v_core coprocessor integration

MAKEFLAGS += --no-print-directory

.PHONY: help all model lint sim formal synth timing sw sw-run fpga compat check-env clean

help:
	@echo "B-WCT26-1 build targets"
	@echo ""
	@echo "  make model      model tests: golden reference, checker, C bit-accurate model"
	@echo "  make lint       Verilator -Wall lint of every HDL block"
	@echo "  make sim        cocotb tests on Verilator (WAVES=1 records a VCD)"
	@echo "  make formal     SymbiYosys proofs and cover checks"
	@echo "  make synth      Yosys synthesis check (generic cells) via yosys-slang"
	@echo "  make timing     ECP5 place-and-route proxy: Fmax against TIMING_MHZ"
	@echo "  make all        model, lint, sim, formal and synth: the checks CI runs"
	@echo "  make sw         build the bare-metal programs in software/tests"
	@echo "  make sw-run     build them and run each on Spike"
	@echo "  make fpga       FPGA build (no board until Gate G5)"
	@echo "  make compat     SystemVerilog subset suite across Verilator, slang and sv2v"
	@echo "  make check-env  list the tools found on PATH and their versions"
	@echo "  make clean      remove every build/ folder"
	@echo ""
	@echo "HDL blocks: $(HDL_DIRS)"
	@echo "Run one block only with, e.g.: make -C verification/hello_world sim"

all: model lint sim formal synth

# Model tests: builds the C bit-accurate model's library, then plain pytest, no
# simulator (coprocessor/model/README.md). The exhaustive sweeps are separate
# (coprocessor/model/c/run_sweeps.sh): they take hours.
MODEL_TESTS := coprocessor/model/tests
model:
	@echo "[model] C model library"
	@$(MAKE) --no-print-directory -C coprocessor/model/c lib
	@echo "[model] pytest $(MODEL_TESTS)"
	@mkdir -p coprocessor/build/model
	$(PYTHON) -m pytest $(PYTEST_FLAGS) --junitxml=coprocessor/build/model/junit.xml $(MODEL_TESTS)

lint sim formal synth timing:
	@for d in $(HDL_DIRS); do $(MAKE) -C $$d $@ || exit 1; done

sw sw-run:
	@$(MAKE) -C software $@

fpga:
	@$(MAKE) -C fpga_implementation $@

compat:
	@$(MAKE) -C verification compat

check-env:
	@mk/check_env.sh

clean:
	@for d in $(HDL_DIRS) software fpga_implementation verification; do $(MAKE) -C $$d clean || exit 1; done
