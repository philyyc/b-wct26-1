// risc_v_core RTL, in compile order (packages first).
// mul_pipe comes from fp_lib (architecture spec §8): the one module allowed to
// use `*` on signals (timing rule T2).
rtl/core_pkg.sv
../fp_lib/rtl/mul_pipe.sv
rtl/decoder.sv
rtl/regfile_3r1w.sv
rtl/alu.sv
rtl/branch_unit.sv
rtl/forward_unit.sv
rtl/hazard_unit.sv
rtl/if_stage.sv
rtl/id_stage.sv
rtl/ex_stage.sv
rtl/xu_issue.sv
rtl/mem_stage.sv
rtl/wb_stage.sv
rtl/core_rvfi.sv
rtl/core_pipeline.sv
rtl/mul_unit.sv
rtl/div_unit.sv
rtl/xu_router.sv
rtl/csr_unit.sv
rtl/core_top.sv
// Not part of the core: the stub coprocessor the core tests connect to core_top.
rtl/xu_stub.sv
