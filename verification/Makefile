# Cross-cutting verification. See README.md and doc/build_system.md.
#   compat  run the SystemVerilog subset suite (sv_subset/) through every front end

include ../mk/config.mk

.PHONY: compat clean

compat:
	VERILATOR=$(VERILATOR) YOSYS=$(YOSYS) SV2V=$(SV2V) sv_subset/run_compat.sh $(CURDIR)/sv_subset/build

clean:
	rm -rf sv_subset/build
	$(MAKE) -C hello_world clean
