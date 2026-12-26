# RV32IM + Zicsr + Zfinx core (Phases 2 and 3). Rules: mk/hdl.mk, doc/build_system.md.
#
# core_top (P2.3) is the top: the pipeline with the multiplier and divider,
# and from later tasks the CSR, trap and coprocessor-port units. Every unit is
# instantiated under it, so lint and synthesis of core_top cover them. core_rvfi is instantiated only
# with RISCV_FORMAL, so it is linted on its own as well; the formal harnesses
# are linted with RISCV_FORMAL, which covers the pipeline's RVFI wiring.

BLOCK          := risc_v_core
TOP            := core_top
TOPS           := core_top core_rvfi
FORMAL_TOPS    := decoder_formal regfile_3r1w_formal core_pipeline_formal \
                  mul_unit_formal div_unit_formal
FORMAL_SRCS    := formal/decoder_formal.sv formal/regfile_3r1w_formal.sv \
                  formal/xu_port_props.sv formal/core_pipeline_formal.sv \
                  formal/mul_unit_formal.sv formal/div_unit_formal.sv
FORMAL_DEFINES := -DRISCV_FORMAL
TIMING_TOPS    := core_top_timing
TIMING_SRCS    := timing/core_top_timing.sv

include ../mk/hdl.mk
