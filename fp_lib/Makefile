# Shared FP32 primitives used by the FPU and the coprocessor (architecture spec §8).
# Rules: mk/hdl.mk, doc/build_system.md. Set TOP once rtl/sources.f exists; until then
# every target is skipped. TOP is a lint/synthesis wrapper that instantiates every
# primitive, because a library has no single top module of its own.

BLOCK := fp_lib
TOP   := fp_lib_top
# Until fp_lib_top exists (with the other primitives, before the FPU), the one
# module so far is linted and synthesised on its own. mul_pipe was brought
# forward from build step 1 for the multiplier (P2.3).
TOPS  := mul_pipe

include ../mk/hdl.mk
