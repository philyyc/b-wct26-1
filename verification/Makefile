# Cross-cutting verification. See README.md and doc/build_system.md.
#   compat       run the SystemVerilog subset suite (sv_subset/) through every
#                front end, then the tool-issue reproducers (tool_issues/)
#   tool-issues  the tool-issue reproducers only

include ../mk/config.mk

.PHONY: compat tool-issues clean

compat:
	VERILATOR=$(VERILATOR) YOSYS=$(YOSYS) SV2V=$(SV2V) sv_subset/run_compat.sh $(CURDIR)/sv_subset/build
	@echo
	@echo "### Tool issues (verification/tool_issues/README.md)"
	@echo
	@$(MAKE) --no-print-directory tool-issues

tool-issues:
	@SBY=$(SBY) tool_issues/run_tool_issues.sh $(CURDIR)/tool_issues/build

clean:
	rm -rf sv_subset/build tool_issues/build
	$(MAKE) -C hello_world clean
