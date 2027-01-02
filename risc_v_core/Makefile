# RV32IM + Zicsr + Zfinx core (Phases 2 and 3). Rules: mk/hdl.mk, doc/build_system.md.
#
# core_top (P2.3) is the top: the pipeline with the multiplier and divider,
# the CSR and trap unit, and the exported coprocessor port. Every unit is
# instantiated under it, so lint and synthesis of core_top cover them.
# core_rvfi is instantiated only with RISCV_FORMAL, and xu_stub (the stub
# coprocessor of the core tests, P2.6) is not part of the core, so each is
# linted on its own as well; the formal harnesses are linted with
# RISCV_FORMAL, which covers the pipeline's RVFI wiring.

BLOCK          := risc_v_core
TOP            := core_top
TOPS           := core_top core_rvfi xu_stub
FORMAL_TOPS    := decoder_formal regfile_3r1w_formal core_pipeline_formal \
                  mul_unit_formal div_unit_formal xu_stub_formal
FORMAL_SRCS    := formal/decoder_formal.sv formal/regfile_3r1w_formal.sv \
                  formal/xu_port_props.sv formal/core_pipeline_formal.sv \
                  formal/mul_unit_formal.sv formal/div_unit_formal.sv \
                  formal/xu_stub_formal.sv
FORMAL_DEFINES := -DRISCV_FORMAL
TIMING_TOPS    := core_top_timing
TIMING_SRCS    := timing/core_top_timing.sv

include ../mk/hdl.mk
