# FPGA build (Phase 6). The board and vendor flow are chosen at Gate G5
# (doc/execution_plan.md), so there is nothing to build yet. Until then,
# `make synth` at the repository root checks that the RTL synthesizes with Yosys.

include ../mk/config.mk

.PHONY: fpga clean

fpga:
	@echo "[fpga_implementation] fpga: no board selected yet (Gate G5), skipped."
	@echo "[fpga_implementation] Use 'make synth' for an open-source synthesis check."

clean:
	rm -rf build
