# risc_v_core

Custom 5-stage in-order RV32IM + Zicsr + Zfinx core (SystemVerilog), machine mode only.

- `rtl/`     – pipeline, register file, ALU, multiplier/divider, CSR/trap unit, coprocessor interface
- `rtl/fpu/` – custom Zfinx FPU (add/sub, mul, FMA, div, sqrt, convert, compare, classify, sign-inject)
- `tb/`      – cocotb + Verilator unit and core-level tests
- `formal/`  – SymbiYosys properties and riscv-formal harness
