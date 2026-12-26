# verification

Cross-cutting verification infrastructure.

- `hello_world/` – small design that runs the full flow (lint, cocotb, SymbiYosys, Yosys); the reference example for new blocks
- `sv_subset/`   – one file per SystemVerilog construct, run through Verilator, yosys-slang and sv2v (`make compat`); the evidence for the subset in `doc/coding_style.md`
- `tool_issues/` – log of tool bugs that affect the project, each with a runnable reproducer and its workaround (reported by `make compat`)
- `scripts/`     – shared helpers: `cocotb_flow.py` (cocotb runner used by every testbench), `xu_port.py` (`xu` port protocol checker, driver and stub unit for cocotb, P2.3); later, regression runners, coverage and report generation
- `riscof/`      – RISCOF configuration for riscv-arch-test (RV32IM, Zicsr, Zfinx) against Spike, and Sail once it is installed
- `spike/`       – Spike extension implementing `Xtrig` for co-simulation of custom instructions
- `testfloat/`   – Berkeley TestFloat/SoftFloat vectors for FPU verification

Build targets and conventions: `doc/build_system.md`.
