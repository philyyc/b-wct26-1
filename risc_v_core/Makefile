# RV32IM + Zicsr + Zfinx core (Phases 2 and 3). Rules: mk/hdl.mk, doc/build_system.md.
#
# core_pipeline (P2.2) is the top until core_top composes it with the CSR,
# trap and multi-cycle units. The P2.1 units are instantiated in it, so lint
# and synthesis of core_pipeline cover them. core_rvfi is instantiated only
# with RISCV_FORMAL, so it is linted on its own as well; the formal harnesses
# are linted with RISCV_FORMAL, which covers the pipeline's RVFI wiring.

BLOCK          := risc_v_core
TOP            := core_pipeline
TOPS           := core_pipeline core_rvfi
FORMAL_TOPS    := decoder_formal regfile_3r1w_formal core_pipeline_formal
FORMAL_SRCS    := formal/decoder_formal.sv formal/regfile_3r1w_formal.sv \
                  formal/core_pipeline_formal.sv
FORMAL_DEFINES := -DRISCV_FORMAL
TIMING_TOPS    := core_pipeline_timing
TIMING_SRCS    := timing/core_pipeline_timing.sv

include ../mk/hdl.mk
