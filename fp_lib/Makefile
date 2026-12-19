# Shared FP32 primitives used by the FPU and the coprocessor (architecture spec §8).
# Rules: mk/hdl.mk, doc/build_system.md. Set TOP once rtl/sources.f exists; until then
# every target is skipped. TOP is a lint/synthesis wrapper that instantiates every
# primitive, because a library has no single top module of its own.

BLOCK := fp_lib
TOP   := fp_lib_top

include ../mk/hdl.mk
