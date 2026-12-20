# RV32IM + Zicsr + Zfinx core (Phases 2 and 3). Rules: mk/hdl.mk, doc/build_system.md.
#
# Until the pipeline top (core_top, P2.2) instantiates them, the P2.1 units are
# linted and synthesised as separate tops.

BLOCK       := risc_v_core
TOP         := core_top
TOPS        := decoder regfile_3r1w alu branch_unit
FORMAL_TOPS := decoder_formal regfile_3r1w_formal
FORMAL_SRCS := formal/decoder_formal.sv formal/regfile_3r1w_formal.sv

include ../mk/hdl.mk
