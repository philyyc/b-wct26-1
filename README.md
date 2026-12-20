# B-WCT26-1: Energy-efficient RISC-V ISA Extension for Trigonometric Functions

> **Status:** Phase 0 (infrastructure) complete. Phase 1 (specification and models) nearly complete: ISA, architecture and interface specs drafted; golden reference and bit-accurate C models of both engines, swept exhaustively; energy model and shortlist done. Gate G1 (asin/acos method) is decided; G2 (spec freeze) is next. Phase 2 (core) has started: decoder, register file, ALU and branch unit (P2.1) and the 5-stage pipeline with forwarding, load-use stall and branch flush (P2.2) are done. See [doc/execution_plan.md](doc/execution_plan.md).

## Overview

This project designs a custom RISC-V processor with a **trigonometric coprocessor** exposed through a custom ISA extension (`Xtrig`). It aims to compute single-precision (FP32) trigonometric functions with **less energy per operation** than a software math library on the same core. The design is verified with open-source tools and implemented on an FPGA for testing and demonstration.

### Goals

1. A custom, from-scratch **RV32IM + Zicsr + Zfinx** 5-stage in-order core written in SystemVerilog, including a custom FPU.
2. A **tightly-coupled trigonometric coprocessor** that executes custom-opcode instructions on FP32 values held in integer registers (Zfinx).
3. Two engines that compete on equal terms, selected by the `TRIG_IMPL` parameter and sharing the same FP32 front and back end:
   - **CORDIC**, iterative, with a configurable number of iterations per cycle.
   - **Polynomial**, using Estrin's scheme with batched coefficient fetch from compact, segmented coefficient tables.

   Measured energy per operation picks the winner. Neither engine is assumed to be better.
4. **≤ 1 ulp** accuracy over the **full FP32 input range**, with IEEE-754 special values handled and Payne-Hanek range reduction for sin/cos/tan.
5. Verification with open-source tools: Verilator + cocotb, RISCOF (Sail/Spike), SymbiYosys.
6. An FPGA implementation, with energy reported two ways:
   - **coprocessor-isolated** dynamic energy per operation
   - **system-level** energy per operation for C benchmarks, compared with software `libm` on the same core

## Background: the MEng project

This project is a from-scratch redesign of an earlier MEng project, summarised in [doc/meng_project_summary.md](doc/meng_project_summary.md). That project built a trigonometric coprocessor for `sin`, `cos` and `atan2` with an internal Q3.34 fixed-point datapath. It was attached to the OpenHW CV32E40X core through the eXtension Interface (XIF) and verified with Verilator and cocotb. Five variants were compared on an AMD Artix-7 FPGA:

| Design | Latency (cycles) | Fmax (MHz) | LUTs | DSPs | BRAM36 | Effective energy per op (nJ) |
|---|---|---|---|---|---|---|
| Sequential Horner | 26 | 9.5 | 5036 | 56 | 5 | 241 ± 75 |
| Batched Horner | 17 | 9.5 | 5046 | 56 | 24 | 157 ± 61 |
| Sequential Estrin | 25 | 9.5 | 6502 | 92 | 5 | 233 ± 73 |
| **Batched Estrin** | **16** | 9.5 | 5741 | 72 | 24 | **134 ± 59** |
| CORDIC | 47 | **35.0** | **2163** | **8** | **0** | 451 ± 104 |

**How the earlier findings shape this design**

- **Latency dominated energy.** Static board power (about 1 W) was much larger than the differences between designs (under 0.07 W), so energy per operation followed execution time. Here, both engines are designed for low latency: CORDIC uses only the iterations FP32 precision needs and can do several per cycle.
- **Coprocessor energy needs to be isolated.** Board-level measurement covers the whole system. This design adds per-hierarchy power estimation, differential measurement and core-rail current measurement.
- **Accuracy targets are made explicit.** The earlier work used absolute-error tolerances over a limited input range. This design targets ≤ 1 ulp over the full FP32 range, including special values, backed by an error analysis of bit-accurate models.
- **Range reduction is the timing-critical stage.** All polynomial variants shared one Fmax, which points to the common range-reduction logic. Here, range reduction runs over multiple cycles or is pipelined.
- **Coefficient storage can be compact.** The batched-fetch ROM is reorganised as one wide word per segment, so the number of memory ports does not grow with the polynomial degree.
- **Integration should need no hand scheduling.** A custom core lets dependent instructions interlock on coprocessor results, so software can be written in C.

## Supported functions and encoding

| Function | Mnemonic | `funct7` | Operands | CORDIC method |
|---|---|---|---|---|
| sin x | `trig.sin` | `0000000` | rs1 (rs2 = x0) | Range reduction → rotation mode |
| cos x | `trig.cos` | `0000001` | rs1 (rs2 = x0) | Range reduction → rotation mode |
| tan x | `trig.tan` | `0000010` | rs1 (rs2 = x0) | Rotation mode → sin/cos divide |
| atan x | `trig.atan` | `0000100` | rs1 (rs2 = x0) | Vectoring mode |
| atan2(y, x) | `trig.atan2` | `0000101` | rs1 = y, rs2 = x | Vectoring mode + quadrant fix-up |
| asin x | `trig.asin` | `0000110` | rs1 (rs2 = x0) | atan2(x, √(1−x²)) |
| acos x | `trig.acos` | `0000111` | rs1 (rs2 = x0) | atan2(√(1−x²), x) |

All angles are in radians. Hyperbolic functions and sqrt are out of scope for now.

```
 31      25 24  20 19  15 14  12 11   7 6       0
[ funct7  ][ rs2 ][ rs1 ][ rm  ][ rd  ][0001011]   custom-0, R-type
```

The encoding follows the conventions of the standard F extension, as Zfinx code does:
- `funct7` selects the operation.
- Unary operations put `rs2 = x0`, as `fsqrt.s` does.
- `funct3` carries the rounding mode `rm`, applied to the final rounding of the internal extended-precision result. `DYN` uses `fcsr.frm`, and the reserved values `101`/`110` raise an illegal-instruction trap.
- Exception flags (NV, OF, UF, NX) accumulate in `fcsr.fflags`.

The full specification is in [doc/xtrig_isa_spec.md](doc/xtrig_isa_spec.md) (draft, frozen at Gate G2), and the system architecture in [doc/architecture_spec.md](doc/architecture_spec.md). Software uses a stock RISC-V GCC with `.insn` wrappers in `software/include/xtrig.h`, for example `float y = xtrig_sin(x);`.

## Architecture

```
            ┌──────────────────────── SoC (integration/) ─────────────────────────┐
            │                                                                     │
            │  ┌──────────── RV32IM+Zicsr+Zfinx core (risc_v_core/) ───────────┐  │
            │  │ IF → ID → EX → MEM → WB      (forwarding, hazard unit)        │  │
            │  │            │  ├─ ALU / MUL / DIV                              │  │
            │  │            │  ├─ Zfinx FPU (rtl/fpu)                          │  │
            │  │            │  └─ CSR + M-mode traps / interrupts              │  │
            │  └────────────┼───────────────────────────────────────────────────┘  │
            │      issue/   │ result (valid/ready, rs1, rs2, rm, op → rd, fflags)  │
            │  ┌────────────▼──── Trig coprocessor (coprocessor/) ───────────┐     │
            │  │ FP unpack → range reduction → [CORDIC | POLY] → round/pack  │     │
            │  └─────────────────────────────────────────────────────────────┘     │
            │   BRAM (instr/data)     UART     timer (mtime/mtimecmp)              │
            └─────────────────────────────────────────────────────────────────────┘
```

The core stalls in EX while a coprocessor operation runs, and its hazard unit interlocks on the result, so no manual NOP scheduling is needed. An unimplemented `Xtrig` operation raises an illegal-instruction trap, so software can fall back to its own implementation.

## Repository layout

| Directory | Contents |
|---|---|
| [risc_v_core/](risc_v_core/) | 5-stage pipeline, CSR/trap unit, custom Zfinx FPU, core tests and formal |
| [fp_lib/](fp_lib/) | Shared FP32 primitives (unpack, leading-zero count, sticky shifter, rounder, pipelined multiplier), used by the FPU and the coprocessor |
| [coprocessor/](coprocessor/) | Trig coprocessor: common FP front/back-end, CORDIC and polynomial engines, golden reference and bit-accurate C models |
| [integration/](integration/) | SoC top level: core + coprocessor + BRAM + UART + timer |
| [software/](software/) | `xtrig.h` intrinsics, crt0/linker script, drivers, benchmarks |
| [verification/](verification/) | RISCOF, Spike `Xtrig` extension, TestFloat, regression scripts |
| [fpga_implementation/](fpga_implementation/) | Board wrappers, constraints, build scripts, logic-analyzer debug |
| [doc/](doc/) | Execution plan, setup, build system, coding style, specifications, design notes, results, summary of the earlier MEng project |
| [mk/](mk/) | Shared make rules, tool configuration and lint waivers |
| [.github/workflows/](.github/workflows/) | CI: lint, simulation, formal and synthesis on every push |

## Toolchain

| Purpose | Tool |
|---|---|
| HDL | SystemVerilog |
| Simulation | Verilator, cocotb (Python), mpmath/numpy for reference models |
| ISA compliance | RISCOF + riscv-arch-test, Sail and Spike reference models |
| FPU reference | Berkeley SoftFloat / TestFloat |
| Formal | SymbiYosys (Yosys), riscv-formal |
| Software | `riscv32-unknown-elf-gcc` / `riscv64-unknown-elf-gcc` (`-march=rv32im_zicsr_zfinx -mabi=ilp32`) |

Installed versions are pinned in [doc/setup.md](doc/setup.md).
| FPGA | Chosen once the RTL and software are complete (Gate G5). The board must allow core-rail power measurement. AMD Vivado + ILA is preferred for on-hardware debug |

## Getting started

1. Install the toolchain as described in [doc/setup.md](doc/setup.md), and create the Python environment:
   ```sh
   python3.12 -m venv .venv
   .venv/bin/python -m pip install -r requirements.txt
   ```
2. Check the tools are found, then run the checks CI runs:
   ```sh
   make check-env
   make all          # model tests, lint, sim, formal, synth
   make sw-run       # build the bare-metal programs and run them on Spike
   ```
3. Read [doc/build_system.md](doc/build_system.md) for the targets and conventions, and [doc/coding_style.md](doc/coding_style.md) before writing RTL. [verification/hello_world/](verification/hello_world/) is a complete example of a block.

## Evaluation metrics

- **Accuracy:** ulp error against an mpmath reference (max, mean, histogram), plus special values (±0, ±∞, NaN, subnormals).
- **Performance:** latency (cycles per operation), throughput, and speed-up over software `libm` on the same core.
- **Cost:** LUT, FF, DSP and BRAM use, and Fmax.
- **Energy:**
  - Coprocessor-isolated dynamic energy per operation, from vendor power estimation driven by simulation activity, a differential on-board measurement, and a cycle × activity proxy.
  - System-level energy per operation for C benchmarks against software `libm`.

  Every comparison is reported at a common clock frequency and with each design at its own Fmax.

## License

No license has been chosen yet, so all rights are reserved for now.
