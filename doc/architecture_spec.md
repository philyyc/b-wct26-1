# System Architecture Specification

**Version:** 0.99 (draft for review; frozen at Gate G2)
**Task:** P1.1 of the [execution plan](execution_plan.md), together with [xtrig_isa_spec.md](xtrig_isa_spec.md)
**Scope:** the RV32IM + Zicsr + Zfinx core, its FPU, the `Xtrig` coprocessor and the rules that keep all three timeable and verifiable

The [ISA specification](xtrig_isa_spec.md) says *what* `Xtrig` computes. This document says *how* the system is built. Its main concern is that every block can be written, verified (in simulation and formally) and synthesised at a useful clock rate. Cycle-level interface timing is in [coprocessor_interface.md](coprocessor_interface.md) (P1.2), and numerical design (widths, iteration counts, coefficients) to the models of P1.3–P1.8.

---

## 1. Requirements carried into this design

| Source | Requirement |
|---|---|
| Plan D1–D5 | Custom 5-stage in-order RV32IM + Zicsr + Zfinx core, M-mode only, custom FPU |
| Plan D6, A3, A4 | Tightly-coupled coprocessor with valid/ready handshakes. The core blocks while it runs. The coprocessor has its own datapath, separate from the FPU |
| Plan D9–D11 | CORDIC and polynomial engines behind `TRIG_IMPL`, sharing the FP32 front and back end. ≤ 1 ulp over the full binary32 range. Payne-Hanek range reduction |
| Plan D13 | Verilator + cocotb, RISCOF, SymbiYosys |
| MEng finding | A shared, multiply-heavy combinational path limited every polynomial variant to 9.5 MHz. **No single stage may hold a large arithmetic path** (§9) |
| This task | The design must be feasible for one engineer working with an AI assistant: small modules, each with its own tests and proofs |

## 2. Survey of reference designs

The survey looked at how open-source RISC-V FPUs and coprocessor interfaces are organised, and which parts of them suit a small, verifiable FPGA design.

| Design | What it does | Adopted here | Not adopted, and why |
|---|---|---|---|
| **CVFPU / FPnew** (OpenHW, ETH Zürich) | Parametric multi-format FPU used by CV32E40P and CVA6. Four operation groups: ADDMUL (FMA, add, mul), DIVSQRT, NONCOMP (sign-inject, min/max, compare, classify) and CONV. Configurable pipeline registers per group (`PipeRegs`, `PipeConfig` = BEFORE/AFTER/INSIDE/DISTRIBUTED). The DIVSQRT unit is iterative and blocking. `flush_i` clears the pipeline. Valid/ready with AXI-style rules | The same four groups. **One fused FMA datapath** that also does add and multiply. Iterative div/sqrt. A synchronous flush (`kill`). The handshake rules | Multi-format, SIMD, NaN-boxing and tags. Units can complete out of order there, so results need tags. Here the core blocks, so only one operation is ever in flight |
| **VexiiRiscv FPU** (SpinalHDL) | FPGA-oriented FPU. Its FMA is pipelined about 10 stages for timing. Subnormals are handled by recoding operands, with a 2–3 cycle stall. Rounding hardware is shared. Options trade accuracy and subnormal support for area | Unpack to an internal normalised form once. Treat subnormals as a slow path. Use deep pipelining where timing needs it | Dropping subnormals: TestFloat and the RISCOF Zfinx tests need full IEEE behaviour |
| **Berkeley HardFloat** | IEEE-exact units built around a recoded format that makes subnormals regular | The idea of an internal format in which subnormals need no special datapath | The recoded format itself. Under Zfinx, operands live in `x` registers in IEEE format, so every operation would need to recode and decode |
| **CORE-V-XIF** (OpenHW; CV32E40X, CVA6) | Coprocessor interface with issue (with `accept`), register, commit (with `commit_kill`), memory and result channels. Instructions carry IDs and may be issued speculatively. Valid must not depend on ready. No combinational path through the core | The kill concept. The no-combinational-path rule. The idea of one generic port for any accelerator | IDs, speculative issue, commit, and memory channels. An in-order core that blocks in EX does not need them. The MEng design needed a wrapper to adapt to XIF, and most of XIF's complexity is in ID handling and commit ordering |
| **NEORV32** | Small RISC-V SoC with a Zfinx FPU, chosen over F to save area (no `f` register file) | Precedent that Zfinx suits a small core | — |
| **riscv-formal** (YosysHQ) | Formal ISA checks through the RVFI port. Supports RV32I/M/C, B and Zicsr. Uses `RISCV_FORMAL_ALTOPS` to replace multiply and divide with simple stand-ins, because "multiplication and division are beyond the practical capabilities" of model checkers. No F or Zfinx models | RVFI from the first pipeline commit. ALTOPS for M | Relying on it for FP or `Xtrig`. Those need their own checks (§10.3) |
| **FloPoCo fixed-point sin/cos** (de Dinechin et al., 2013) | Compares reduced-iteration CORDIC, table-based and polynomial sine/cosine on FPGAs. Reduced-iteration CORDIC is competitive up to about 32 bits | Supports the plan's view that the two engines are close competitors at FP32 precision | — |

The open-source FPUs share four patterns that this design keeps:

1. Unpack once.
2. One shared rounding and packing stage.
3. A single fused multiply-add path for add, multiply and FMA.
4. Iterative division and square root.

**Measured timing reference points.** Yosys (`synth_ecp5`) and nextpnr-ecp5 on an LFE5U-25F, with registered inputs and outputs:

| Path | Fmax |
|---|---|
| 32-bit add/sub/compare/xor with a 4:1 result mux | 152 MHz |
| 24 × 24 unsigned multiply, registered before and after | 87 MHz |
| 32 × 32 multiply followed by a 32-bit add, in one stage | 78–91 MHz |

So **a single FP32 multiply-add in one cycle would set the clock below 90 MHz on its own.** Anything longer, such as the MEng design's multiply plus reciprocal plus range reduction in one path, falls well below that. Section 9 turns this into rules.

## 3. Design principles

| # | Principle | Consequence |
|---|---|---|
| P1 | **One operation in flight per unit.** The core blocks in EX while a multi-cycle unit works | No scoreboard, no out-of-order writeback, no tags. Precise traps come almost for free. Every unit's control logic is a small FSM that can be proven formally |
| P2 | **One execution-unit port** (`xu` port, §5.3) for every multi-cycle unit: multiplier, divider, FPU and `Xtrig` | One stall path in the core, one set of handshake properties reused four times, and one stub for formal and core tests |
| P3 | **Iterative by default, unrolled by parameter** | Small datapaths. Faster configurations are parameters (`CORDIC_ITERS_PER_CYCLE`, `DIVSQRT_BITS_PER_CYCLE`, `POLY_NUM_MULT`), and each one is proven equivalent to the iterative step (§10.2) |
| P4 | **At most one heavy operation per pipeline stage** | The timing budget of §9, checked in CI |
| P5 | **The model mirrors the RTL hierarchy** | The bit-accurate model has a function for each RTL unit with the same inputs and outputs, so every unit is tested in isolation against its own model function |
| P6 | **Small modules** | Typically ≤ 300 lines, one responsibility each, one cocotb test file each, and a formal harness for each control unit. One module, with its tests, fits in one working session |
| P7 | **Decode in the core, compute in the unit** | The core decides legality (including `Xtrig` rules I1–I5) and resolves DYN rounding. Units never see an illegal or DYN request, and never raise traps |
| P8 | **Units have no architectural state** | `fflags` is accrued by the core at commit. A kill can therefore drop an operation at any cycle without undo logic |

## 4. System overview

```
┌──────────────────────────────── SoC (integration/) ─────────────────────────────────┐
│                                                                                     │
│  ┌──────────────────────── core (risc_v_core/rtl) ────────────────────────────────┐ │
│  │  IF ──► ID ──► EX ──────────► MEM (commit, CSRs, fflags) ──► WB (RVFI)       │ │
│  │         │      │  ALU, branch, AGU                                             │ │
│  │   3R1W regfile │                                                               │ │
│  │   decoder      │  xu port mux (one op in flight, kill on flush)                │ │
│  │   hazards      ├──────────┬──────────┬──────────────┐                          │ │
│  │                │ mul_unit │ div_unit │ fpu (Zfinx)  │                          │ │
│  │   CSR / trap   │ (DSP)    │ (iter.)  │ rtl/fpu      │                          │ │
│  └────────────────┼──────────┴──────────┴──────────────┴──────────────────────────┘ │
│                   │ xu port (exported: P1.2 coprocessor interface)                  │
│  ┌────────────────▼─────────────── xtrig_top (coprocessor/rtl) ─────────────────┐   │
│  │ front end ─► sequencer ─► range red. ─► engine (CORDIC|POLY) ─► back end     │   │
│  │ (unpack,       (per-op       (fast path,   + fx div/sqrt helper  (normalise, │   │
│  │  specials)      micro-steps)  Payne-Hanek)                        round, pack)│  │
│  └──────────────────────────────────────────────────────────────────────────────┘   │
│                                                                                     │
│  instr BRAM   data BRAM   bus   UART   timer (mtime/mtimecmp)                       │
└─────────────────────────────────────────────────────────────────────────────────────┘
          shared FP primitives (fp_lib/): unpack, LZC, sticky shifter, rounder, mul_pipe
```

The FP primitives are shared at **source** level: the FPU and the coprocessor each instantiate their own copies. No hardware is shared between them (plan A4), so each one's energy can be measured on its own.

## 5. Core

### 5.1 Pipeline

| Stage | Work | Notes |
|---|---|---|
| IF | Present the next PC to the instruction BRAM (synchronous read). Static not-taken prediction | No caches (A2). No C extension (A5), so every PC is 4-byte aligned |
| ID | Decode, read the register file, detect hazards, check legality (including `Xtrig` I1–I5), resolve `rm` (DYN → `frm`) | Illegal encodings become a trap marker that travels with the instruction |
| EX | Forwarding muxes, ALU, branch compare and target, address generation. Multi-cycle instructions issue on the `xu` port and **hold EX** until the response arrives | Branches and jumps resolve here, with a 2-instruction flush |
| MEM | Data BRAM access, load/store misalignment and access-fault checks. **Commit point:** a trap is taken when its instruction reaches here; an instruction that reaches here without one commits, and its CSR write, `fflags` accrual and `minstret` count happen in this cycle | Misaligned accesses trap (no hardware support), matching `RISCV_FORMAL_ALIGNED_MEM` |
| WB | Register write, RVFI output | A committed instruction cannot fail in WB, so the register write needs no further check |

Forwarding runs from EX/MEM and MEM/WB to the three EX operands. Load data is not forwarded (AD10): it reaches a dependent instruction through the register file's write-first bypass, so a dependent instruction right after a load stalls for two cycles, and one with a single instruction in between stalls for one. A multi-cycle result appears at the EX output when its unit responds, so it forwards like an ALU result. **The interlock on coprocessor results (D4) is therefore a consequence of holding EX. It needs no separate hardware.**

### 5.2 Register file

There are 32 × 32-bit registers with **three read ports and one write port**. The third read port supplies `rs3` for the Zfinx fused multiply-add instructions (`fmadd.s` and the other three), which read three `x` registers. On AMD 7-series parts a 3R1W file maps to three LUTRAM copies (a few dozen LUTs each), which is cheaper and simpler than reading `rs3` in a second cycle.

Writes at WB bypass to reads in ID in the same cycle (write-first).

### 5.3 Execution-unit (`xu`) port

Every multi-cycle unit connects to EX through the same port. **[coprocessor_interface.md](coprocessor_interface.md) defines it completely:** signals, the core-side contract, rules C1–C9 (core) and X1–X13 (unit), and timing diagrams. In summary:

| Channel | Signals (unit side) | Notes |
|---|---|---|
| Request | `req_valid_i`, `req_ready_o`, `req_op_i`, `req_rm_i[2:0]`, `req_a_i[31:0]`, `req_b_i[31:0]`, and `req_c_i[31:0]` on the FPU only | Operand **values** after forwarding. `req_rm_i` is already resolved, so it is never DYN or reserved. For `Xtrig`, `req_op_i` is `funct7[2:0]` |
| Response | `rsp_valid_o`, `rsp_ready_i`, `rsp_data_o[31:0]`, `rsp_flags_o[4:0]` | Flags in `fflags` order {NV, DZ, OF, UF, NX}. Integer units return 0 |
| Kill | `kill_i` | One-cycle pulse. While it is high the core holds `req_valid_i` and `rsp_ready_i` low |

The rules that matter for the architecture are: one operation in flight; the request is captured into registers and the response is driven from registers, so no combinational path crosses a unit; latency is bounded by a per-configuration `L_MAX`; a kill returns the unit to idle with no response; and the static flag invariants of the unit's ISA hold.

**Integer units (P2.3).** `core_top` composes `core_pipeline` with the units; `xu_router` routes the port to the unit named by the instruction's `xu_unit` and its response back. `mul_unit` multiplies in four 17 × 17 signed `mul_pipe` slices, one DSP each, with a fixed latency L = 3. `div_unit` divides by radix-2 restoring division, one bit per cycle, with a fixed L = 35 (no early-out). With EX occupancy L + 1 (coprocessor_interface.md §5), a multiply costs 3 cycles of stall and a divide 35.

The coprocessor's port is the same `xu` port, exported from the core top level. Inside the core, the multiplier, divider and FPU use it too. **So the core and its formal harness are developed against a stub unit** (`xu_stub`) with a programmable or nondeterministic latency, response data and flags. This decouples P2 from P3 and P4 (plan G2).

**Coprocessor port (P2.6).** `core_top` exports the port as `xtrig_*` (core side), and `xu_router` routes `Xtrig` instructions to it as it routes M instructions to the integer units; the request bus and `kill` are shared. An `Xtrig` instruction is legal from P2.6 (rules I1–I5 against the `XTRIG_OP_MASK` parameter, DYN resolved from `frm` at decode, AD8), issues, holds EX until the response, writes rd, and accrues its flags into `fflags` at commit; dependent instructions interlock through the EX hold and take the result by forwarding. `misa.X` is set when the mask is not 0. The core tests connect `xu_stub` (RTL, its latency and request back-pressure set by inputs, proved against the unit rules) through a test wrapper; the pipeline BMC keeps the nondeterministic stub.

### 5.4 CSRs, `fcsr` and serialisation

- The CSRs are those of plan task 2.4, plus `fcsr`, `frm` and `fflags` (Zfinx). `misa` reports I, M and X. F reads 0 under Zfinx.
- **All CSR state changes happen at the commit point (MEM)** (P2.4), for instructions that commit without a trap: CSR writes, the `minstret` count and `fflags` accrual. A trapping or squashed instruction therefore never changes a CSR, with no undo logic. The CSR unit (`csr_unit`) sits beside the pipeline in `core_top`, so the pipeline still sees CSRs only through ports.
- **CSR instructions serialise.** A CSR instruction waits in ID while EX holds an instruction, and then reads its CSR in EX (combinationally from `csr_unit`). The slot ahead of it is then a bubble, so every older instruction has committed: `fflags` reads see every older accrual. Any instruction waits in ID while a CSR write is in EX or MEM, so it decodes after the write has committed: `frm`, `mstatus` and `mtvec` writes are visible to every younger instruction at decode (DYN resolution, and from P2.5 traps), with no extra forwarding. A CSR instruction costs one bubble when it follows an instruction directly, and an instruction after a CSR write two; this is negligible in the benchmarks.
- `fflags` accrues at commit from the instruction's `rsp_flags`. Nothing else writes it except CSR instructions.
- **Counters.** `mcycle` counts every cycle from reset, `minstret` every committed instruction. A CSR write to either takes effect in the cycle after it commits (the written value is what the next read sees, without the increment of the writing cycle), as Spike does.

### 5.5 Traps, interrupts and kill

- **Exceptions:** illegal instruction (ID), `ecall`/`ebreak` (ID), instruction-address-misaligned on a jump or branch target (EX), load/store misaligned and access fault (MEM). Each is recorded with its instruction and taken at the commit point (MEM). Younger instructions in IF, ID and EX are flushed, and a multi-cycle operation in flight in EX is **killed**.
- **Interrupts** (timer, external) are taken on the oldest uncommitted instruction. If that instruction is waiting in EX for a multi-cycle unit, the unit is killed and `mepc` points to the instruction, which re-executes after `mret`. Interrupt latency therefore does not depend on `Xtrig` latency. This is safe because units have no state (P8).
- **As built (P2.5).** The trap unit is part of `csr_unit`: trap entry (`mepc`, `mcause`, `mtval`, `MPIE ← MIE`, `MIE ← 0`) happens in the cycle the pipeline takes the trap, and the vector is `mtvec` (direct mode, reset to a parameter). The oldest uncommitted instruction is the one in MEM, or, when MEM is empty, the one in EX. It does not execute and never retires, and the interrupt takes priority over its own exception. The interrupt lines are level-sensitive and registered into `mip`, and the pending signal is computed from registers only: an interrupt is taken in the cycle after its line rises, and the handler's first instruction retires 5 cycles later. MEI has priority over MTI.
- **`mret`** acts at the commit point, like a trap: `MIE ← MPIE`, `MPIE ← 1`, and fetch restarts at `mepc`, with the younger instructions squashed. WFI is a no-op.
- Floating-point exceptions never trap. They only set flags.

### 5.6 RVFI

The core has an RVFI port at WB from the start (P2.2), behind `` `ifdef RISCV_FORMAL ``, with one retirement channel (`NRET = 1`). Multi-cycle instructions report `rd_wdata` like any other instruction. How FP and `Xtrig` instructions are checked is described in §10.3.

## 6. FPU (Zfinx)

`fpu_top` connects to the `xu` port and sends each operation to one of four units. Only one unit is active at a time (P1). Each unit has its own instance of the shared rounder.

| Unit | Operations | Structure | Target latency |
|---|---|---|---|
| `fpu_fma` | `fadd`, `fsub`, `fmul`, `fmadd`, `fmsub`, `fnmadd`, `fnmsub` | **Single fused path:** add is `a × 1 + c`, multiply is `a × b + 0`. Stages: unpack and exponent compute; 24 × 24 product in `mul_pipe` while the addend is aligned (coarse then fine shift with sticky); wide add; LZC; normalise; round and pack | ≈ 6–8 cycles, set by the §9 budget |
| `fpu_divsqrt` | `fdiv`, `fsqrt` | Pre-normalise subnormals, then radix-2 digit recurrence (non-restoring) shared by divide and square root, `DIVSQRT_BITS_PER_CYCLE` ∈ {1, 2}, then round | ≈ 30 cycles (1 bit/cycle), ≈ 17 (2 bits/cycle) |
| `fpu_noncomp` | `fsgnj*`, `fmin`/`fmax`, `feq`/`flt`/`fle`, `fclass` | Purely combinational between registered input and output | 1–2 cycles |
| `fpu_conv` | `fcvt.w[u].s`, `fcvt.s.w[u]` | LZC and shift, round, saturate (float to int) | 2–3 cycles |

- **Subnormals** are fully supported. The FMA path does not pre-normalise. Its final LZC and normalise stage accepts unnormalised products, as in FPnew. Only `fpu_divsqrt` pre-normalises, in an extra cycle.
- **NaN results** are canonical (`0x7FC00000`), and NaN payloads are not propagated.
- **Rounding** goes through `fp_round` (§8) for every unit, so the rounding logic is written and verified once.

**Consequence of P1 for the `libm` baseline.** The core blocks on each FP instruction, so a chain of independent FP operations runs at one operation per FMA latency (≈ 6–8 cycles) instead of one per cycle. This makes the software baseline slower than it would be on a core that issues independent FP operations back to back. The evaluation reports FPU latencies next to the speed-up figures, and the backlog item "non-blocking coprocessor with a scoreboard" applies equally to the FPU.

## 7. Trigonometric coprocessor

### 7.1 Structure

`xtrig_top` connects to the `xu` port. Internally it is a chain of units joined by valid/ready, driven by a sequencer:

```
req ─► xtrig_frontend ──special/small──────────────────────────────────────────┐
            │ normal                                                           │
            ▼                                                                  ▼
       xtrig_seq ── micro-step table per op ─┐                          xtrig_backend ─► rsp
            │                                │                          (reconstruct,
            ├─► xtrig_rr  (range reduction)  │                           normalise,
            ├─► engine    (cordic_engine | poly_engine, chosen by TRIG_IMPL)  round, pack,
            └─► fx_divsqrt (shared helper)   │                           flags)
                                             └──────────────────────────────────┘
```

| Unit | Role | Shared by engines |
|---|---|---|
| `xtrig_frontend` | Unpack both operands (sign, exponent, normalised mantissa, class). Resolve every case in ISA spec §4.5 (NaN, ±∞, ±0, \|x\| > 1 for asin/acos, the atan2 table) and the small-argument rule (§4.6, `\|x\|` < 2⁻¹²) without the engine. Exact results go straight to the output; constants (π/2, π, …) and small-argument values go to `xtrig_backend` as a 62-bit `z`, so that `fp_round` rounds them correctly in every mode | Yes |
| `xtrig_seq` | Table-driven FSM: for each operation, the list of steps (e.g. `tan` = reduce → engine sin/cos → divide → back end). Owns the kill and bounded-latency behaviour | Yes |
| `xtrig_rr` | Range reduction for sin/cos/tan, in quarter turns (`x · 2/π = n + f`, `\|f\|` ≤ ½). **Payne-Hanek as a multi-cycle serial multiply:** a 96-bit window of 2/π, pre-aligned per exponent in a synchronous ROM (129 × 96 bits), is multiplied by the 24-bit mantissa one 32-bit word per cycle with accumulation (3 cycles). Fast path for `\|x\|` < π/4: `n` = 0 and 64 bits of 2/π (2 cycles). Outputs the quadrant (2 bits) and `\|f\|` as a normalised mantissa plus exponent, so tiny reduced arguments (down to 2⁻³⁰) keep relative precision. [range_reduction.md](range_reduction.md) | Yes |
| `cordic_engine` | Rotation mode (sin, cos; angles in quarter turns) and vectoring mode (atan, atan2; radians). **Exponent-scaled:** for an angle or ratio of about 2⁻ᵏ it starts at iteration `k − 1` and holds the small registers scaled by 2ᵏ, so every result keeps relative precision with a fixed iteration count. X/Y/Z registers of `W` = 36 fraction bits; 30 rotation and 32 vectoring iterations. Angle and inverse-gain constants in generated `localparam` ROMs indexed by iteration and start index. `CORDIC_ITERS_PER_CYCLE` ∈ {1, 2, 4} unrolls the step. [cordic_model.md](cordic_model.md) | — |
| `poly_engine` | Segment select from the top bits of the argument. **One packed ROM word per segment** holding all coefficients (synchronous read): SIN 32 × 114 bits, COS 64 × 107, ATAN 32 × 130. Segment 0 uses the odd/even form `x · P(x²)` or `P(x²)` for relative precision near 0. Estrin evaluation, fixed level by level, scheduled over `POLY_NUM_MULT` instances of `mul_pipe` (36 × 36 bits). [poly_model.md](poly_model.md) | — |
| `fx_divsqrt` | Fixed-point digit-recurrence division and square root (`F` = 36 bits, `DIVSQRT_BITS_PER_CYCLE` bits per cycle) for `tan` (sin/cos, or −cos/sin in odd quadrants), asin/acos (√((1−x)(1+x)), per G1), and the polynomial engine's atan (y/x after the octant fold), and the `atan2` small-ratio rule (ISA spec §4.6: a zero remainder of y/x for x > 0 marks an exact quotient). Same algorithm as `fpu_divsqrt`, at the internal width. [tan_method.md](tan_method.md), [asin_acos_method.md](asin_acos_method.md) | Yes |
| `xtrig_backend` | Reconstruction (quadrant, sign, π/2 − θ and π − θ offsets, as fixed-point constant adds), then LZC, normalise, `fp_round` with the operation's `rm`, pack, and flags (NX and UF per ISA spec §4.4 and §4.6) | Yes |

Only the engine differs between `TRIG_IMPL = "CORDIC"` and `"POLY"`. `TRIG_IMPL = "NONE"` removes the coprocessor and sets `XTRIG_OP_MASK = 0` in the core decoder, which is the `libm` baseline build.

### 7.2 Parameters

| Parameter | Values | Set by |
|---|---|---|
| `TRIG_IMPL` | `"CORDIC"`, `"POLY"`, `"NONE"` | Build configuration |
| `XTRIG_OP_MASK` | 8-bit mask over `funct7` values | Derived from `TRIG_IMPL` and G1. Read by the core decoder (ISA rule I2) |
| `CORDIC_ITERS_PER_CYCLE` | 1, 2, 4 | Design-space sweep (P7.6) |
| `POLY_NUM_MULT` | 1, 2, 4 | Design-space sweep |
| `DIVSQRT_BITS_PER_CYCLE` | 1, 2 | Applies to both `fx_divsqrt` and `fpu_divsqrt` |
| Internal width, iteration count, segment count and degree, ROM sizes | — | Generated from the models (P1.4–P1.8) into `*_pkg.sv` files |

### 7.3 Expected timing behaviour

- `CORDIC_ITERS_PER_CYCLE = 4` chains four W-bit add/subtract stages with variable shifts. On the measurements in §2 this is likely to lower Fmax, and the trade-off between latency and Fmax is what the sweep measures. The step is written so that synthesis sees `k` copies of one clean adder stage.
- The Payne-Hanek multiplier is a `mul_pipe` instance like any other, so range reduction adds latency (a few cycles), not logic depth. This answers the MEng finding that range reduction limited Fmax.
- The packed polynomial ROM is read synchronously, so it maps to BRAM or LUTRAM with an output register.

## 8. Shared FP primitives (`fp_lib/`)

These are small, generic modules with no project-specific state, used by both the FPU and the coprocessor. A new top-level HDL block `fp_lib/` (with `rtl/`, `tb/` and `formal/`, following [build_system.md](build_system.md)) holds them, so they are verified once, before either user.

| Module | Function | Verification |
|---|---|---|
| `fp_pkg` | Types (`fp32_t`, unpacked struct, class enum), constants, `rm` and flag encodings | — |
| `fp_unpack` | binary32 → sign, biased exponent, mantissa with hidden bit, class (zero, subnormal, normal, inf, qNaN, sNaN) | Formal: exhaustive equivalence with a behavioural reference |
| `lzc` | Parameterised leading-zero count | Formal: equivalence with a loop reference, all widths used |
| `shift_right_sticky` | Right shift that ORs the shifted-out bits into a sticky bit | Formal: equivalence with a reference |
| `fp_round` | Normalised mantissa with guard and sticky + exponent + sign + `rm` → binary32 + {OF, UF, NX}. Handles subnormal results, tininess after rounding, overflow to ∞ or MAXFLOAT per `rm` | Formal: equivalence with an independent behavioural rounder. Sim: SoftFloat-derived vectors |
| `mul_pipe` | Unsigned or signed `A_W × B_W` multiplier with `STAGES` (≥ 2) registers placed for DSP inference. **The only module allowed to use `*` on signals** (§9) | Sim against Python. Formal: handshake and latency only (multipliers are outside what SAT handles well) |

## 9. Timing rules

The design target is **100 MHz on an AMD 7-series device (speed grade −1)**. Until a board is chosen (G5) and Vivado is available, timing is checked through a proxy.

| # | Rule |
|---|---|
| T1 | **One heavy operation per stage.** A stage may contain at most one of: an adder or comparator wider than 32 bits; a variable shift over more than 32 bits or by more than 5 select bits; an LZC over more than 32 bits; a ROM read; one `mul_pipe` stage. Operations of 32 bits or less may chain at most two deep (e.g. an add then a 4:1 mux) |
| T2 | **`*` on non-constant operands appears only inside `mul_pipe`**, which has `STAGES ≥ 2` so that synthesis can use the DSP's internal registers. A lint script enforces this |
| T3 | **ROMs are synchronous** (registered output). There are no combinational ROM look-ups in datapaths |
| T4 | **Every unit's response is registered** (X3), and the only combinational path through a unit boundary is a ready signal |
| T5 | **Iterative by default** (P3). Unrolling is a parameter, and its timing cost is measured rather than assumed |
| T6 | Control signals with high fan-out (stage enables, mux selects for wide datapaths) come from registers, not from deep decode logic |

**Proxy check (`make timing`, added in P2.2).** For each block's top level it runs Yosys `synth_ecp5` and `nextpnr-ecp5` (both in the installed OSS CAD Suite) and reports Fmax and the critical path. ECP5 fabric is slower than Artix-7, so the proxy target starts at **≥ 75 MHz** and is recalibrated once Vivado results exist. CI runs it and fails a block that falls below the target. This catches the MEng failure mode, one long path that limits the whole design, on the commit that introduces it.

First result (P2.2, 2026-12-20): with load data forwarded from WB to EX (a 1-cycle load-use penalty), `core_pipeline` reached 67.8 MHz on ECP5. The critical path ran from the BRAM output through load alignment, the forwarding mux, the ALU carry chain and the result mux, which is deeper than T1 allows. With load data taken off the forwarding path (AD10) it reaches 81–84 MHz over three placement seeds, and CI runs the check from P2.2 on.

P2.3 (2026-12-25): the check moved to `core_top`, so the multiplier and divider are timed with the pipeline. A first version selected the `xu` response in a 2:1 mux after the ALU result and reached only 67–71 MHz: the extra LUT level and its routing sat on the forwarding → adder → `ex_mem` path. The ALU now has one adder shared by ADD, SUB, SLT and SLTU, its sum reaches the output through a single 2:1 mux, and the `xu` response joins the other early results (logic, shifts) ahead of it. `core_top` reaches 80–86 MHz over four seeds (83.8 MHz with seed 1), with 4 of the ECP5's DSP multipliers.

## 10. Verification architecture

The plan checks at two independent levels: RTL ≡ bit-accurate model, bit for bit, and model vs mpmath in ulp. This section fixes how that is organised and where formal proofs fit.

### 10.1 Models

| Model | Language | Used by |
|---|---|---|
| Golden reference (`reference.py`) | Python + mpmath, high precision, rounded to binary32 per `rm`, with ulp and faithful-rounding checks | Accuracy sweeps, special-value tables |
| **Bit-accurate model** (`coprocessor/model/`) | **C, with a thin Python wrapper** (ctypes) | Exhaustive 2³² sweeps (P1.9), cocotb tests (via the wrapper), and the Spike `Xtrig` extension (P5.4), which needs C anyway. A single source avoids three copies that could drift |
| Generators | Python + Sollya | Coefficients, ROM packages (`*_pkg.sv`), directed vector files |

The bit-accurate model has one function per RTL unit, with the same fixed-point widths and inputs and outputs (P5). Each unit test compares one RTL unit with its own function. The end-to-end test compares `xtrig_top` with the composed model.

### 10.2 Unit-level formal (SymbiYosys)

Formal proofs cover what SAT solvers can do well: control logic, handshakes, small combinational datapaths, and equivalence between unrolled and iterative forms of adder and shift logic. Multipliers are cut out with Yosys `cutpoint`, or left to simulation.

| Property class | Applies to | Example |
|---|---|---|
| `xu` rules C1–C9 and X1–X13 ([coprocessor_interface.md §8](coprocessor_interface.md#8-verification-of-the-interface)) | Every unit on the port: `mul_unit`, `div_unit`, `fpu_top`, `xtrig_top`, `xu_stub` | One harness, `xu_port_props.sv`, instantiated four times |
| Exhaustive equivalence with a behavioural reference | `fp_unpack`, `lzc`, `shift_right_sticky`, `fp_round`, `fpu_noncomp` (classify, compare, min/max, sign-inject) | The reference is written in the harness in a different style (loops, wide integers), never copied from the RTL |
| Unroll ≡ iterate | `cordic_engine` step for k ∈ {2, 4} against k applications of the single step; `fx_divsqrt` and `fpu_divsqrt` with 2 bits/cycle against 2 × 1 bit | Proves every faster configuration correct from the verified 1-step design |
| ISA special values | `xtrig_frontend`, and `xtrig_top` with the engine cut | For every NaN, ±∞ and ±0 operand (all 2³² or 2⁶⁴ patterns, symbolically): result and flags equal the ISA spec §4.5 table. Never DZ or OF. UF ⇒ NX. NX = 0 exactly on the §4.4 exact cases |
| Liveness | `xtrig_seq`, `fpu_top` | Bounded latency (interface rule X6), with `L_MAX` per configuration |

### 10.3 Core-level formal

- **riscv-formal** runs on the core in `RISCV_FORMAL` mode with `RISCV_FORMAL_ALTOPS`, so the multiplier and divider use the stand-in operations. It covers RV32IM, Zicsr and traps: insn, reg, pc_fwd/pc_bwd, causal, liveness, unique, csrw and csr_ill checks.
- riscv-formal has no F, Zfinx or custom-instruction models. **FP and `Xtrig` instructions are checked with a project-specific RVFI check, `xu_plumb`.** The FPU and coprocessor are replaced by `xu_stub` instances that return unconstrained data and flags. The check asserts that for every retired instruction routed to an `xu` unit:
  - the operands the unit received equal the RVFI `rs1/rs2/rs3_rdata`;
  - `rd_wdata` equals the unit's response;
  - `fflags` accrues exactly the returned flags;
  - illegal `Xtrig` and FP encodings trap instead of issuing.

  Together with the standard checks (which must still pass when FP and `Xtrig` instructions are mixed in), this proves the core's forwarding, interlock, kill and writeback for these instructions. What the units compute is proven or tested separately.

### 10.4 Simulation

| Level | Checks |
|---|---|
| `fp_lib` units | cocotb against Python and SoftFloat-derived vectors |
| FPU units and `fpu_top` | Berkeley TestFloat vectors for every operation and rounding mode, through cocotb (P3.7) |
| Coprocessor units | Each against its bit-accurate model function, with constrained-random, targeted (segment boundaries, Payne-Hanek worst cases, `T_f` thresholds) and directed (ISA spec §4.5 tables) vectors, and functional coverage |
| `xtrig_top` | Bit-exact against the composed model. Millions of random vectors per operation and rounding mode, plus all special-value and edge sets |
| Core | Per-instruction directed tests, random instruction streams with `xu_stub` back-pressure and random latencies, RISCOF (RV32IM, Zicsr, Zfinx where riscv-arch-test provides it) |
| System | C programs in Verilator, lock-step against Spike with the `Xtrig` extension built from the C model |

## 11. Module list and build order

The list is ordered so that each step depends only on verified earlier steps. Each entry is meant to take one working session or a few.

| Step | Block | Modules | Done when |
|---|---|---|---|
| 1 | `fp_lib` | `fp_pkg`, `fp_unpack`, `lzc`, `shift_right_sticky`, `fp_round`, `mul_pipe` | Formal equivalences pass, `make timing` passes |
| 2 | core | `core_pkg`, decoder, `regfile_3r1w`, ALU, branch, `xu_stub`, `xu_port_props` | Unit tests, stub props proven |
| 3 | core | Pipeline with forwarding, hazards, RVFI, CSR, traps, kill | riscv-formal RV32I + Zicsr, `xu_plumb` with stubs |
| 4 | core | `mul_unit`, `div_unit` | riscv-formal with ALTOPS, unit tests, RISCOF RV32IM |
| 5 | FPU | `fpu_noncomp`, `fpu_conv`, `fpu_fma`, `fpu_divsqrt`, `fpu_top` | TestFloat for all operations and modes, RISCOF Zfinx |
| 6 | coprocessor | `xtrig_frontend`, `xtrig_backend`, `xtrig_seq` | Special-value proofs, model equivalence |
| 7 | coprocessor | `xtrig_rr`, `fx_divsqrt`, `cordic_engine` | Bit-exact against the model, unroll proofs |
| 8 | coprocessor | `poly_engine` with generated ROM | Bit-exact against the model |

Steps 2–5 (core) and 6–8 (coprocessor) can run in parallel after G2, as the plan intends, because the core is built against `xu_stub`.

## 12. Architecture decisions

AD1, AD2, AD3 and AD5 were confirmed on 2026-12-13, and AD8, AD9 and AD10 on 2026-12-20. AD4, AD6 and AD7 are proposed and are confirmed or changed at G2.

| # | Decision | Status | Alternative | Why this one |
|---|---|---|---|---|
| AD1 | The core blocks on every multi-cycle unit, the FPU included (P1) | **Confirmed** for the MVP. Efficiency (a scoreboard and pipelined issue) is revisited once the MVP works | Pipelined FPU with a scoreboard | Much simpler control and proofs. The cost, a slower `libm` baseline, is reported openly (§6) |
| AD2 | Bit-accurate model in C (a C simulation model, as in industrial C-model flows), with a Python wrapper | **Confirmed** | Python only | Exhaustive sweeps and the Spike extension need C speed or C code anyway. One source avoids drift |
| AD3 | ≤ 1 ulp (faithful) is guaranteed in RNE and RMM. Directed modes have the documented exceptions E1 and E2, and any region whose bound is not yet proven (R1–R6) is listed (ISA spec §4.2) | **Confirmed**, on condition that the exceptions are stated explicitly, which ISA spec §4.2.3–§4.2.4 and §6 do | Guarantee faithful rounding in every mode | Faithful directed rounding would need either correct rounding or a one-sided error bound, at significant cost. D10 is met in the default mode |
| AD4 | Interrupts kill and restart an `Xtrig` or FP operation in flight | Proposed | Let the operation finish first | Uses the flush path that exceptions already need, and keeps interrupt latency independent of `Xtrig` |
| AD5 | New top-level `fp_lib/` block | **Confirmed**. The block skeleton exists | Keep primitives in `coprocessor/rtl/common/` | Both the FPU and the coprocessor use them, and they are verified before either |
| AD6 | Timing target 100 MHz on 7-series −1, with an ECP5 proxy check at ≥ 75 MHz in CI | Proposed | No timing check until G5 | Long paths are found on the commit that adds them, not months later |
| AD7 | The core decodes `Xtrig` legality from `XTRIG_OP_MASK` (no `accept` handshake) | Proposed | XIF-style `accept` from the coprocessor | Keeps every trap in ID and removes a combinational path across the interface |
| AD8 | The core decoder handles `custom-0` from P2.1: ISA rules I1–I5 against `XTRIG_OP_MASK`, and DYN resolved from `frm` at decode. It follows ISA spec v0.93 and AD7. If G2 changes the encodings, the rules or AD7, the decoder, its reference model (`risc_v_core/tb/rv32_ref.py`) and its tests change with it | **Confirmed** 2026-12-20 | Decode `custom-0` only in P2.6, with the coprocessor port | The rules are fixed at the ISA level and cost a few gates. Verifying them with the rest of the decoder, exhaustively over `funct7` × `rm` × `frm` and formally for interface rule C4, leaves P2.6 with issue, hold and writeback only |
| AD9 | FENCE.I is an illegal instruction: Zifencei is not implemented. FENCE is a no-op | **Confirmed** 2026-12-20 | Implement FENCE.I as a pipeline flush | Plan D3 does not include Zifencei, and there are no caches and no self-modifying code. It matches Spike run with `--isa=rv32im_zicsr_zfinx`, the reference for RISCOF and co-simulation, so the two cannot disagree. Adding Zifencei later is a decoder change plus a flush |
| AD10 | Load data is never forwarded. A load result reaches later instructions only through the register-file bypass: 2 bubbles for a dependent instruction right after the load, 1 with one instruction in between | **Confirmed** 2026-12-20 | Forward load data from WB to EX (1-bubble load-use) | With a synchronous data memory, forwarding puts BRAM output, load alignment, the forwarding mux and the ALU carry chain in one cycle, breaking T1. Measured on the ECP5 proxy: 66–69 MHz with forwarding, 81–84 MHz without, while the extra bubble costs only dependent instructions that a compiler can usually schedule apart |

## 13. References

- F. Mach, F. Schuiki, F. Zaruba, L. Benini, "FPnew: An Open-Source Multiformat Floating-Point Unit Architecture for Energy-Proportional Transprecision Computing", IEEE TVLSI, 2021. [arXiv:2007.01530](https://arxiv.org/abs/2007.01530)
- OpenHW Group, CVFPU documentation. [github.com/openhwgroup/cvfpu](https://github.com/openhwgroup/cvfpu/blob/develop/docs/README.md)
- OpenHW Group, CORE-V eXtension Interface (CV-X-IF). [github.com/openhwgroup/core-v-xif](https://github.com/openhwgroup/core-v-xif); CV32E40X user manual, [eXtension interface](https://cv32e40x-user-manual.readthedocs.io/en/latest/x_ext.html)
- SpinalHDL, VexiiRiscv [FPU documentation](https://spinalhdl.github.io/VexiiRiscv-RTD/master/VexiiRiscv/Execute/fpu.html)
- J. Hauser, [Berkeley HardFloat](https://jhauser.us/arithmetic/HardFloat.html)
- YosysHQ, [riscv-formal documentation](https://yosyshq.readthedocs.io/projects/riscv-formal/en/latest/) (RVFI, configuration, ALTOPS)
- S. Nolting, [NEORV32](https://github.com/stnolting/neorv32)
- F. de Dinechin, M. Istoan, G. Sergent, "Fixed-Point Trigonometric Functions on FPGAs", HEART 2013. [HAL ensl-00802777](https://hal-ens-lyon.archives-ouvertes.fr/ensl-00802777)
- RISC-V International, [Zfinx specification](https://docs.riscv.org/reference/isa/unpriv/zfinx.html)
- IEEE Std 754-2019, §9.2 (recommended operations, including atan2 special cases)

## 14. Revision history

| Version | Date | Change |
|---|---|---|
| 0.9 | 2026-12-13 | First draft for review (P1.1) |
| 0.91 | 2026-12-13 | AD1, AD2, AD3 and AD5 confirmed. `fp_lib/` block created |
| 0.92 | 2026-12-13 | §5.3 now summarises the `xu` port and refers to coprocessor_interface.md for its rules |
| 0.93 | 2026-12-19 | §7.1 units updated with the Phase 1 model results: quarter-turn range reduction with a fast path, exponent-scaled CORDIC, polynomial ROM sizes and segment-0 form, `fx_divsqrt` uses, front-end constants and small arguments rounded by `fp_round`; `atan2` small-ratio rule in `fx_divsqrt`; asin/acos method fixed at G1 |
| 0.94 | 2026-12-20 | §12: AD8 (`Xtrig` decode in the core decoder from P2.1) and AD9 (FENCE.I illegal, no Zifencei) added and confirmed |
| 0.95 | 2026-12-20 | §5.1 and §12: AD10 (no load-data forwarding, 2-cycle load-use) added and confirmed. §9: first `make timing` results |
| 0.96 | 2026-12-25 | §5.3: integer units of P2.3 (`core_top`, `xu_router`, multiplier and divider latencies). §9: `make timing` on `core_top`, and the ALU result-mux structure it led to |
| 0.97 | 2026-12-26 | §4, §5.1 and §5.4 (P2.4): CSR writes, `fflags` accrual and `minstret` at the commit point (MEM) instead of WB; CSR serialisation by waiting in ID while EX holds an instruction or a CSR write is in EX or MEM, instead of waiting for an empty pipeline; counter write semantics |
| 0.98 | 2026-12-26 | §5.5 (P2.5): traps and interrupts as built (trap unit in `csr_unit`, the victim in MEM or EX, registered interrupt lines, `mret` at the commit point, WFI a no-op) |
| 0.99 | 2026-12-26 | §5.3 (P2.6): the coprocessor port as built (exported from `core_top`, routed by `xu_router`, `misa.X`), and the RTL `xu_stub` |
