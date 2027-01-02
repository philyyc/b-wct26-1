# B-WCT26-1 Execution Plan

**Project:** Energy-efficient RISC-V ISA Extension for Trigonometric Functions
**Status:** Baseline, reviewed 2026-12-13
**Last updated:** 2027-01-02

The plan is organised into phases with **exit criteria** and **decision gates (G#)**. It has no fixed dates. Work is done by one person with AI assistance, so each task is sized to finish and verify in one or a few sessions. Later phases can overlap earlier ones where the dependency graph below allows it.

**Guiding principles**

- **Start from scratch.** No RTL, tests or data from the earlier MEng project ([summary](meng_project_summary.md)) are reused. Its findings are used as evidence, and the design is re-derived from first principles, so the alternatives that would have done better can be found and justified.
- **Design and software first, hardware last.** All RTL, verification and software is finished and characterised in simulation before any FPGA board or measurement equipment is chosen or bought.

---

## 1. Decisions

| # | Topic | Decision |
|---|---|---|
| D1 | Base core | Custom core written from scratch |
| D2 | HDL | SystemVerilog |
| D3 | Core ISA | RV32IM + Zicsr + Zfinx, M-mode only. No Zifencei: FENCE.I is illegal (architecture decision AD9) |
| D4 | Microarchitecture | Classic 5-stage in-order (IF/ID/EX/MEM/WB) with forwarding, and an interlock on coprocessor results |
| D5 | FPU | Custom, written from scratch (Zfinx) |
| D6 | Trig unit attachment | Tightly-coupled coprocessor on custom-0, using a valid/ready handshake |
| D7 | Number format | IEEE-754 binary32 at the ISA level. The internal fixed-point width comes from the error analysis |
| D8 | Functions | sin, cos, tan, atan, atan2, asin, acos (no hyperbolic or sqrt for now) |
| D9 | Engines | **Equal candidates** behind `TRIG_IMPL`, sharing the FP32 front and back end. The winner is decided by measured energy per op |
| D9a | CORDIC engine | Iterative, using only the iterations FP32 needs, not 40: 30 rotation and 32 vectoring iterations, set by the P1.5 error analysis ([cordic_model.md](cordic_model.md)) and confirmed on 2026-12-19. `CORDIC_ITERS_PER_CYCLE` ∈ {1, 2, 4} trades latency against area |
| D9b | Polynomial engine | **Batched Estrin** only. A segment's coefficients are packed into **one wide ROM word**, so the ports do not scale with degree. Segmented minimax coefficients. `POLY_NUM_MULT` sets how many multipliers are shared |
| D10 | Accuracy | ≤ 1 ulp (faithful) across the full FP32 range in RNE/RMM, IEEE-754 special values handled. Directed rounding modes have documented exceptions (E1, E2) and any unproven region is listed: [xtrig_isa_spec.md §4.2](xtrig_isa_spec.md#42-rounding-and-accuracy) |
| D11 | Range reduction | Payne-Hanek, correct over the full FP32 range, with a fast path for small arguments |
| D12 | Encoding | custom-0, R-type. `funct7` selects the op, `funct3` = `rm` (the F-extension convention), and unary ops use `rs2 = x0`. See the README |
| D13 | Verification | Verilator + cocotb, RISCOF (Sail/Spike), SymbiYosys |
| D14 | Software | Stock GCC with a `.insn`-based intrinsics header. C programs, not hand-written hex |
| D15 | SoC | BRAM, UART, timer, M-mode traps and interrupts |
| D16 | Energy metrics | Reported separately: **(1) coprocessor-isolated dynamic energy per op**, **(2) system-level energy per op** for C benchmarks |
| D17 | Clocking for comparisons | Every result at a **common clock** and with each design at **its own Fmax** |
| D18 | Baseline | Software `libm` (`sinf`, `atan2f`, …) on the same core, using the Zfinx FPU |
| D19 | FPGA / equipment | No board, equipment or budget yet. The board and measurement kit are chosen at **G5**, once Phases 0–5 are complete. Measuring core-rail (VCCINT) power is a hard requirement |
| D20 | Demo | UART benchmark console, plus logic-analyzer (e.g. ILA) readout of results |

### Assumptions (confirmed)

- **A1.** Zicsr is in scope. It is required for traps and interrupts and for `fcsr` (Zfinx). The `mcycle`/`minstret` counters are included because the benchmarks need them.
- **A2.** Single-hart, M-mode only, no MMU, no caches. Instructions and data are in on-chip BRAM.
- **A3.** The core **blocks** in EX while any multi-cycle operation runs: the coprocessor, the FPU, the multiplier and the divider (architecture decision AD1, confirmed for the MVP). Non-blocking issue with a scoreboard is revisited after the MVP (backlog).
- **A4.** The coprocessor has its own datapath and does **not** share the core FPU, so the two engines can be compared fairly.
- **A5.** The C extension (compressed instructions) is out of scope.
- **A6.** Results are faithfully rounded (≤ 1 ulp) in RNE/RMM but **not** guaranteed to be correctly rounded. `rm` is applied to the final rounding of the internal wider result, so the directed modes have the exceptions documented in the ISA spec (AD3).

---

## 2. Findings from the MEng project and how this plan uses them

| Earlier finding | Plan response | Where |
|---|---|---|
| Energy per op tracked latency, because static board power (≈ 1 W) dwarfed the differences between designs (< 0.07 W) | Tune both engines for latency, measure isolated dynamic energy, and report at a common clock and at Fmax | D9a/b, P1.10, P7 |
| CORDIC latency (47 cycles) set its energy | Choose the iteration count from the FP32 error analysis, and allow several iterations per cycle | P1.5, P4.3 |
| All polynomial variants shared a 9.5 MHz Fmax, which points to the common range-reduction logic | Range reduction runs over multiple cycles or pipelined. Report the critical path per stage | P4.2, P6.3 |
| Batched fetch used one memory instance per coefficient (24 BRAM36) | Pack each segment into one wide ROM word in distributed or block ROM | P1.8, P4.7 |
| Fixed-point truncation and a one-step reciprocal limited `atan2` accuracy | Bit-accurate models with a proved error budget, correct rounding in the datapath, ulp-based tests | P1.3–P1.9 |
| Accuracy was defined as an absolute tolerance over the fixed-point input range | ulp metric, all special values, full FP32 range, exhaustive sweeps of the models | P1.9, P4.5 |
| Board-level power (±0.12 W) could not resolve differences between designs (< 0.07 W) | Power estimation driven by simulation activity, differential measurement, core-rail current measurement | P7, G5 |
| Programs were scheduled by hand around coprocessor results | The core's hazard unit interlocks on coprocessor results. Programs are written in C | P2.6 |
| Open-source synthesis front ends support only part of SystemVerilog | Check that the chosen tools accept the RTL in Phase 0, and keep to a SystemVerilog subset that Verilator, Yosys (with the slang or sv2v front end) and Vivado all accept | P0.3, P0.5 |

---

## 3. Phase overview

```
P0 Infrastructure ──► P1 Spec, models & energy model ──┬──► P2 Core (RV32IM+Zicsr) ──► P3 FPU (Zfinx) ──┐
                                                       │                                                ├──► P5 SoC + software ──► P6 FPGA ──► P7 Evaluation ──► P8 Write-up & demo
                                                       └──► P4 Trig coprocessor (both engines) ─────────┘
```

P2/P3 and P4 can proceed in parallel once the coprocessor interface is frozen (G2). The coprocessor is verified standalone before it is integrated.

---

## 4. Phases

### Phase 0: Project infrastructure

| ID | Task | Output |
|---|---|---|
| 0.1 | Install the toolchain and write `doc/setup.md`: Verilator, cocotb, Yosys + slang/sv2v, SymbiYosys and solvers, RISC-V GCC (rv32 + Zfinx support), Spike, Sail, RISCOF, Python (mpmath, numpy), Sollya | Setup doc, version-pinned list |
| 0.2 | Top-level `Makefile` with targets `lint`, `sim`, `formal`, `sw`, and `fpga`, plus per-directory makefiles | Build system |
| 0.3 | SystemVerilog style guide, including the tool-compatible subset, and a lint config (Verilator `-Wall`, Verible optional) | `doc/coding_style.md` |
| 0.4 | CI (e.g. GitHub Actions) that runs lint and fast unit tests on each push | CI workflow |
| 0.5 | Hello-world check: an SV module that uses a package, with a cocotb test, a SymbiYosys proof and a Yosys synthesis, run end to end | Working flow |

**Exit criteria:** `make lint sim formal` passes on the hello-world design, locally and in CI.

**Progress (2026-12-13):**

| ID | Status | Where |
|---|---|---|
| 0.1 | Done, except Sail (deferred; Spike is the reference model until then) | [setup.md](setup.md) |
| 0.2 | Done: `make lint sim formal synth sw sw-run fpga compat check-env` | [build_system.md](build_system.md), [`Makefile`](../Makefile), [`mk/`](../mk/) |
| 0.3 | Done: style guide, with the tool-compatible subset tested in `verification/sv_subset/`. Verible not adopted | [coding_style.md](coding_style.md) |
| 0.4 | Done: the workflow passed on GitHub on its first run (lint, sim, formal, synth, subset report) | [`.github/workflows/ci.yml`](../.github/workflows/ci.yml) |
| 0.5 | Done: lint, cocotb, SymbiYosys proof and Yosys synthesis pass, with mutation checks | [`verification/hello_world/`](../verification/hello_world/) |

Exit criteria: met, locally and in CI. **Phase 0 is complete**, apart from the deferred Sail install.

### Phase 1: Specification, reference models and energy model

| ID | Task | Output |
|---|---|---|
| 1.1 | **Xtrig ISA spec:** encodings (D12), semantics, `rm`, `fflags`, special values (±0, ±∞, NaN, subnormals), illegal-instruction cases. **System architecture spec:** core, FPU and coprocessor structure, timing rules, verification architecture | `doc/xtrig_isa_spec.md`, `doc/architecture_spec.md` |
| 1.2 | **Coprocessor interface spec:** issue channel (op, rs1, rs2, rm, valid/ready), result channel (data, fflags, valid/ready), flush/kill, timing diagrams | `doc/coprocessor_interface.md` |
| 1.3 | **Golden reference model** in Python using mpmath at high precision, rounded to binary32, plus ulp-error utilities | `coprocessor/model/reference.py` |
| 1.4 | **Payne-Hanek study:** number of bits of 2/π needed, reduction-result width, a fast-path threshold, and the worst-case inputs to use as test vectors | Design note + vector list |
| 1.5 | **Bit-accurate CORDIC model:** internal width, iteration count, guard bits, and the small-argument path (sin x ≈ x). Prove ≤ 1 ulp | `coprocessor/model/` (C, decision AD2) + error report |
| 1.6 | **asin/acos method:** compare (1−x)(1+x) followed by sqrt with double-iteration arcsine CORDIC, including accuracy near ±1 and whether sqrt is internal | Design note, **G1** |
| 1.7 | **tan method:** a sin/cos divide (internal divider) vs alternatives, and the accuracy cost | Design note |
| 1.8 | **Bit-accurate polynomial model:** segmentation, degree, minimax coefficients (Sollya), and the packed ROM layout (word width, depth, distributed vs block ROM). Estrin evaluation for 1–N shared multipliers. Prove ≤ 1 ulp | `coprocessor/model/` (C, decision AD2) + ROM layout note |
| 1.9 | **Exhaustive model sweeps:** all 2³² inputs and all rounding modes for the single-input functions, run on the C model, plus large random and edge sets for atan2. Faithfulness in RNE/RMM, and the rate of exceptions E1/E2 in the directed modes | Accuracy report, ISA spec §6 |
| 1.10 | **Early energy model:** for each engine configuration, estimate latency, operation counts (adds, shifts, multiplies, ROM reads) and a first-order energy per op. This narrows the configurations to build | `doc/energy_model.md` |
| 1.11 | Freeze the encodings and the interface | **G2** |

**Progress (2026-12-19):**

| ID | Status | Where |
|---|---|---|
| 1.1 | Draft for review: `Xtrig` ISA spec, plus a system architecture spec (core, FPU, coprocessor, timing rules, verification architecture). AD1, AD2, AD3 and AD5 confirmed; AD4, AD6 and AD7 to confirm at G2. `fp_lib/` block created (AD5) | [xtrig_isa_spec.md](xtrig_isa_spec.md), [architecture_spec.md](architecture_spec.md) |
| 1.2 | Draft for review: signals, core-side contract (operand fetch, forwarding and hold, `rm` resolution, writeback and `fflags`), rules C1–C9 and X1–X13, kill, latency, timing diagrams, formal and cocotb checkers | [coprocessor_interface.md](coprocessor_interface.md) |
| 1.3 | Done: correctly rounded golden reference (mpmath with Ziv's strategy) for all seven operations and five rounding modes, exact binary32 rounding with flags, and a conformance checker that classifies results as correct, faithful, E1 or E2 under ISA spec §4.2. 646 tests in `make model` and CI. ISA spec v0.92 restates E1/E2 precisely | [`coprocessor/model/`](../coprocessor/model/README.md) |
| 1.4 | Done: exhaustive search over all inputs ≥ π/4. Worst case `0x6F79BE45`, reduced argument 2⁻²⁹·⁸⁶ quarter turns; 96 bits of 2/π per product (relative error ≤ 2⁻⁴⁰); fast path below π/4; pre-aligned 2/π ROM of 129 × 96 bits; 64 worst-case vectors. OF can never occur | [range_reduction.md](range_reduction.md), [`vectors/`](../coprocessor/model/vectors/) |
| 1.5 | Done: C model of the shared datapath and an exponent-scaled CORDIC (relative precision for tiny angles and ratios at a fixed iteration count). W = 36, N = 30 rotation and 32 vectoring iterations, `T_f` = 2⁻¹². Error budget below ¼ for every function | [cordic_model.md](cordic_model.md), [`coprocessor/model/c/`](../coprocessor/model/c/) |
| 1.6 | Done, **G1 decided 2026-12-19**: method A (√((1−x)(1+x)) + atan2) in both engines, square root internal in `fx_divsqrt`; double-iteration arcsine CORDIC measured at up to 2.2 · 10⁴ ulp near ±1 and rejected; asin polynomial (method C) recorded as a later option | [asin_acos_method.md](asin_acos_method.md) |
| 1.7 | Done: sin/cos through the shared divider, −cos/sin in odd quadrants (no amplification near the poles); alternatives compared | [tan_method.md](tan_method.md) |
| 1.8 | Done: Sollya fixed-point minimax tables (SIN 32 × deg 3, COS 64 × deg 3, ATAN 32 × deg 4), segment 0 in odd/even form, per-coefficient LSBs, one packed ROM word per segment (14.7 kbit in all), Estrin defined level by level for 1–4 multipliers, P = 36 | [poly_model.md](poly_model.md) |
| 1.9 | Done: all 2³² inputs × 5 modes for the six single-input functions, 400 M random and 2.1 M edge pairs for atan2, and the Payne-Hanek worst cases, on both engines against an MPFR oracle. **No failures**; ε ≤ 2⁻⁴·⁵⁴ everywhere; E1+E2 0.001–0.63 % of directed results. One finding, fixed: atan2 with an exact tiny ratio now follows a small-ratio rule (ISA spec §4.6), which cut its directed-mode E1+E2 rate to 0.065 % (CORDIC) and 0.009 % (POLY) | [accuracy_report.md](accuracy_report.md), [ISA spec §6](xtrig_isa_spec.md#6-accuracy-summary) |
| 1.10 | Done: latency and first-order energy for 12 configurations, with a sensitivity analysis. Shortlist: CORDIC k ∈ {2, 4} and POLY m ∈ {1, 2}, each with a 2-bit-per-cycle divider | [energy_model.md](energy_model.md) |

**G1:** asin/acos approach (decided 2026-12-19: √((1−x)(1+x)) followed by atan2, [asin_acos_method.md](asin_acos_method.md)). **G2:** spec freeze, after which P2–P4 can run in parallel.
**Exit criteria:** both bit-accurate models meet ≤ 1 ulp in the sweeps, the specs are reviewed, and the energy model has shortlisted the configurations.

### Phase 2: RV32IM + Zicsr core

| ID | Task | Output |
|---|---|---|
| 2.1 | Package and types, decoder, register file, ALU, branch unit | RTL + unit tests |
| 2.2 | 5-stage pipeline with forwarding, load-use stall and branch flush | RTL |
| 2.3 | Multiplier and iterative divider, with the stall interface | RTL + tests |
| 2.4 | Zicsr: `mstatus`, `mtvec`, `mepc`, `mcause`, `mtval`, `mie`/`mip`, `mcycle`/`minstret`, `misa`, `mhartid` | RTL |
| 2.5 | Traps: illegal instruction, misaligned access, ecall/ebreak, `mret`, timer and external interrupts | RTL |
| 2.6 | **Coprocessor port:** decode custom-0, issue, hold EX until the result arrives, write back to rd, and interlock dependent instructions. Use a stub coprocessor with programmable latency for testing | RTL |
| 2.7 | cocotb directed and random tests: per-instruction, hazards, traps, coprocessor back-pressure | `risc_v_core/tb/` |
| 2.8 | RISCOF against Sail/Spike for RV32I, M and Zicsr | Compliance report |
| 2.9 | riscv-formal with SymbiYosys (RVFI port), plus pipeline/handshake assertions | `risc_v_core/formal/` |

**Exit criteria:** riscv-arch-test passes for RV32IM and the privileged tests in scope, the riscv-formal checks pass to the chosen depth, and a C "hello world" runs in simulation.

**Progress (2027-01-02):**

| ID | Status | Where |
|---|---|---|
| 2.1 | Done: `core_pkg`, `decoder`, `regfile_3r1w`, `alu`, `branch_unit`. The decoder covers RV32IM, Zicsr, ECALL/EBREAK/MRET/WFI and FENCE (FENCE.I illegal: no Zifencei), and already decodes custom-0 with `Xtrig` rules I1–I5 and DYN resolution (ISA spec v0.93, ahead of P2.6; AD8); Zfinx decode follows in P3.6. cocotb tests against an independent mask/match reference model (≈ 1.2 M vectors, three `XTRIG_OP_MASK` builds); SymbiYosys proofs of the decoder invariants (all 2³² words) and of the register file (k-induction); mutation checks recorded. Lint and synthesis clean. `mk/hdl.mk` gained `TOPS`/`FORMAL_TOPS` so the units are checked separately until `core_top` (P2.2). **Confirmed 2026-12-20:** AD8 and AD9 ([architecture spec §12](architecture_spec.md#12-architecture-decisions)), `TOPS`/`FORMAL_TOPS` ([build_system.md](build_system.md#repository-conventions)), and one `UNUSEDPARAM` lint waiver per package ([coding_style.md](coding_style.md#lint)). Tool issue TI1 found and recorded: yosys-slang does not support `anyconst`, so formal harnesses use an assumed-constant input ([`verification/tool_issues/`](../verification/tool_issues/README.md)) | [`risc_v_core/`](../risc_v_core/README.md) |
| 2.2 | Done: `core_pipeline`, the 5-stage pipeline as a module of its own (stages `if_stage` … `wb_stage`, `forward_unit`, `hazard_unit`, RVFI tracker `core_rvfi`), so it is verified without the CSR, trap and multi-cycle units. Forwarding of ALU results from MEM and WB (select computed in ID and registered, rule T6); load data reaches readers through the register file only, so load-use stalls 2 cycles (1 with an instruction in between); branches and jumps resolved in EX with a 2-instruction flush, exceptions carried to the commit point (MEM) and reported on a trap port. M, CSR, MRET and `Xtrig` raise illegal-instruction until their tasks. Verified by cocotb in lock-step with a new Python ISS on every RVFI field, with cycle-exact stall and flush timing (directed tests and 60 random programs), and by a SymbiYosys BMC (depth 16) of pc continuity, register values after forwarding, fetch, trap and memory side effects, and liveness; mutation checks recorded. `make timing` (ECP5 proxy) added and run in CI: 81–84 MHz against the 75 MHz proxy target (66–69 MHz with load data forwarded, which led to AD10). **Confirmed 2026-12-20:** PD1–PD6 ([core README](../risc_v_core/README.md#pipeline-p22)) and AD10, the 2-cycle load-use ([architecture spec §12](architecture_spec.md#12-architecture-decisions)) | [`risc_v_core/`](../risc_v_core/README.md) |
| 2.3 | Done: `mul_unit` (four 17 × 17 signed `mul_pipe` slices and a carry-save add, latency 3; `mul_pipe` brought forward from `fp_lib` with its own tests), `div_unit` (radix-2 restoring, latency 35), and the stall interface: `xu_issue` (issue with forwarded operands, operand-hold register, EX hold until the response, kill), the EX hold in `hazard_unit`, `xu_router`, and `core_top` as the block's top. M instructions are legal from this task. `xu_port_props` (rules C* and X* for either side of the port) written ahead of build step 2: proved around both units (k-induction; every 8-bit division result too) and asserted on the core in the pipeline BMC with a nondeterministic stub, plus P9 for the M plumbing; the pipeline BMC moved to Bitwuzla. cocotb: unit tests on their own port with a protocol checker, the pipeline against a Python stub with random latency and back-pressure, and `core_top` on the real units with exact stall timing; mutation checks recorded. `make timing` on `core_top`: 80–86 MHz after the ALU result mux was restructured (67–71 MHz before). Interface spec v0.92: C6/X9 under a synchronous reset. **Confirmed 2027-01-02:** MD1–MD9 ([core README](../risc_v_core/README.md#multiplier-divider-and-ex-hold-p23)) | [`risc_v_core/`](../risc_v_core/README.md#multiplier-divider-and-ex-hold-p23) |
| 2.4 | Done (PR #3): `csr_unit` in `core_top` with the CSRs of this task plus `mscratch`, `fcsr`/`frm`/`fflags`, the counter shadows and the read-zero CSRs an M-only hart needs; CSR legality (address map, read-only writes) checked in ID. Every CSR change (writes, `minstret`, `fflags` accrual) happens at the commit point (MEM), and CSR instructions serialise by waiting in ID (1 bubble before a CSR instruction, 2 after a CSR write) instead of draining the pipeline (architecture spec v0.97). The ISS gained a CSR model; cocotb checks the pipeline against a model CSR file on the new ports and `core_top` on the real unit (every field, all 4096 addresses, exact counters, random programs); the pipeline BMC gained P10 (commit port and CSR ordering); mutation checks recorded. `make timing` on `core_top`: 81–85 MHz after the new-value logic moved to MEM and the ID/EX payload enable dropped the flush (70–80 MHz before). **Confirmed 2027-01-02:** CD1–CD9 ([core README](../risc_v_core/README.md#csrs-p24)) | [`risc_v_core/`](../risc_v_core/README.md#csrs-p24) |
| 2.5 | Done (PR #4): the trap unit in `csr_unit` (trap entry, MRET, `mtvec` reset to a parameter), MRET legal and taken at the commit point, and timer and external interrupts (`core_top` inputs, registered into `mip`), taken on the oldest uncommitted instruction: the one in MEM or, with MEM empty, the one in EX, killing a multi-cycle operation in flight (architecture spec v0.98). The ISS gained trap entry, MRET and interrupts; cocotb checks every interrupt against the ISS (allowed, at the right instruction, none missed, exact handler timing) in the pipeline with random interrupt pulses and in `core_top` with a device model and real handlers; the pipeline BMC gained P11; mutation checks recorded, including the `rsp_ready`-in-kill mutant that P2.3 could not observe. `make timing` on `core_top`: 79.6–80.2 MHz. **Confirmed 2027-01-02:** TD1–TD8 ([core README](../risc_v_core/README.md#traps-mret-and-interrupts-p25)) | [`risc_v_core/`](../risc_v_core/README.md#traps-mret-and-interrupts-p25) |
| 2.6 | Done (PR #5): `Xtrig` instructions legal (decode and DYN resolution as in P2.1, against the `XTRIG_OP_MASK` parameter now passed from `core_top`), issued on the `xu` port, EX held until the result, written to rd, flags accrued into `fflags` at commit; dependent instructions interlock through the EX hold. `core_top` exports the coprocessor port (`xtrig_*`, routed by `xu_router`) and sets `misa.X` (architecture spec v0.99). The RTL stub coprocessor `xu_stub`, with its latency (1–`L_MAX`) and request back-pressure set per cycle by the test, proved against the unit rules and its programmed latency (k-induction). The ISS executes `Xtrig` with the stub's result function; cocotb checks the pipeline against the Python stub and `core_top` with `xu_stub` through a test wrapper (hazards, every latency, DYN after `frm` writes, illegal forms, `fflags` accrual, kills by interrupts, three masks), the pipeline BMC's P9 now covers `Xtrig` (unit, op, rounding mode); mutation checks recorded. `make timing` on `core_top`: 77.1–83.9 MHz. **Confirmed 2027-01-02:** XD1–XD8 ([core README](../risc_v_core/README.md#coprocessor-port-p26)) | [`risc_v_core/`](../risc_v_core/README.md#coprocessor-port-p26) |

The architecture spec's build step 2 is complete: `xu_port_props` was done in P2.3, the RTL `xu_stub` in P2.6.

### Phase 3: Zfinx FPU

| ID | Task | Output |
|---|---|---|
| 3.1 | FP32 unpack/pack, classify, sign-inject, min/max, compare | RTL + tests |
| 3.2 | Add/sub, with all rounding modes and flags | RTL |
| 3.3 | Multiply and FMA (fmadd/fmsub/fnmadd/fnmsub) | RTL |
| 3.4 | Divide and sqrt (iterative digit recurrence) | RTL |
| 3.5 | Conversions int↔float (`fcvt.*`) | RTL |
| 3.6 | `fcsr`/`frm`/`fflags`, Zfinx register-file integration, multi-cycle stalls | RTL |
| 3.7 | Verification: Berkeley TestFloat vectors through cocotb for every op and rounding mode, then RISCOF Zfinx tests | Reports |

**Exit criteria:** TestFloat passes for all ops and modes, the RISCOF Zfinx suite passes, and the software `libm` baseline (`sinf`, `atan2f`, …) runs correctly.

### Phase 4: Trig coprocessor

| ID | Task | Output |
|---|---|---|
| 4.1 | Interface wrapper, FP32 front end (unpack, special-value bypass) and back end (normalise, round per `rm`, flags), shared by both engines | `coprocessor/rtl/common/` |
| 4.2 | Payne-Hanek range reduction, multi-cycle or pipelined so it is **not** the Fmax limiter, plus the small-argument fast path | RTL + tests against model 1.4 |
| 4.3 | **CORDIC engine:** rotation and vectoring modes, arctan ROM, gain compensation, `CORDIC_ITERS_PER_CYCLE` | `coprocessor/rtl/cordic/` |
| 4.4 | tan, asin and acos sequencing (per G1 and 1.7), including the internal divide/sqrt helpers | RTL |
| 4.5 | cocotb tests: bit-exact against the bit-accurate models, ulp checks against mpmath, all special values, Payne-Hanek worst cases, millions of random vectors, coverage closure | `coprocessor/tb/` |
| 4.6 | Formal: handshake protocol properties, no deadlock, special-value outputs | `coprocessor/formal/` |
| 4.7 | **Batched Estrin engine:** packed wide-word coefficient ROM (one read per segment), Estrin tree with `POLY_NUM_MULT`, verified with the same testbench | `coprocessor/rtl/poly/` |
| 4.8 | Early metrics for every configuration: cycles per op, Yosys/Vivado area, critical path, and a toggle-count energy proxy | Interim report |

**Exit criteria:** both engines match their bit-accurate models bit for bit, meet ≤ 1 ulp on all test sets, and pass the formal properties.

### Phase 5: SoC integration and software

| ID | Task | Output |
|---|---|---|
| 5.1 | SoC top: core, coprocessor, instruction/data BRAM, simple bus, UART, timer (`mtime`/`mtimecmp`) | `integration/rtl/` |
| 5.2 | Software base: crt0, linker script, UART printf, trap handler | `software/lib/` |
| 5.3 | `xtrig.h` intrinsics using `.insn`, plus a trap-handler fallback that emulates `Xtrig` with `libm` | `software/include/` |
| 5.4 | Spike extension implementing `Xtrig` by linking the C bit-accurate model, for lock-step co-simulation | `verification/spike/` |
| 5.5 | Full-system Verilator simulation that runs benchmarks and compares against Spike | `integration/tb/` |
| 5.6 | Benchmarks: per-function microbenchmarks, plus kernels such as a rotation/Park–Clarke transform, FFT twiddle generation and atan2 over an array. Each runs as HW `Xtrig` and as `libm` on the Zfinx FPU | `software/benchmarks/` |

**Exit criteria:** all benchmarks run in full-system simulation, the results match Spike, and the cycle counts are recorded.

### Phase 6: FPGA implementation

| ID | Task | Output |
|---|---|---|
| 6.1 | **G5, board and measurement-kit selection**, once Phases 0–5 are complete and using their results. The hard requirement is that core-rail (VCCINT) current can be measured precisely, via on-board monitors or an accessible rail with an external precision meter. Other criteria: Vivado ILA support, the resources the configurations need, and budget | Decision note + purchase list |
| 6.2 | Board wrapper (clock/PLL, reset sync, UART pins), constraints, scripted (non-GUI) build flow | `fpga_implementation/` |
| 6.3 | Timing closure. Find Fmax per configuration by scripted sweeps, and analyse the critical path | Reports |
| 6.4 | Program loading: BRAM init at synthesis first, then an optional UART bootloader | Working flow |
| 6.5 | On-hardware debug: ILA (or equivalent) on the coprocessor interface, cross-checked against simulation | `fpga_implementation/debug/` |
| 6.6 | UART benchmark console demo | Demo |

**Exit criteria:** all shortlisted configurations run all benchmarks on the board, with results identical to simulation.

### Phase 7: Evaluation

Every metric is reported at a **common clock** and at **each design's Fmax**.

| ID | Task | Output |
|---|---|---|
| 7.1 | Accuracy: final ulp statistics per function and engine | Tables and plots |
| 7.2 | Performance: latency, throughput, and speed-up over software `libm` | Tables |
| 7.3 | Area: LUT/FF/DSP/BRAM, split into core, FPU and coprocessor | Tables |
| 7.4 | **Coprocessor-isolated energy:** (a) vendor power estimation with per-hierarchy breakdown, driven by simulation activity (SAIF) for each benchmark; (b) differential on-board core-rail measurement (a tight loop of the op minus the same loop with the op replaced, over long runs); (c) a cycle × activity proxy | Energy per op tables, with an agreement analysis |
| 7.5 | **System-level energy:** energy for each C benchmark, HW `Xtrig` vs `libm`, from the core-rail measurement and vendor estimation | Tables |
| 7.6 | Design-space sweep: `CORDIC_ITERS_PER_CYCLE`, `POLY_NUM_MULT`, segment count and degree, against energy, latency and area | Plots |
| 7.7 | Comparison with the MEng results, with the caveats about the differences in methodology | Discussion |

### Phase 8: Documentation and demonstration

- Final report in `doc/`: architecture, design decisions, verification evidence, results, and the comparison with the MEng project.
- An updated README with reproducible build and run instructions.
- A demo script for the FPGA, and optionally a short video.

---

## 5. Verification strategy summary

| Level | Method | Tools |
|---|---|---|
| Algorithm | Exhaustive or extensive sweeps of the bit-accurate models against mpmath | Python / C |
| Unit RTL | Directed, constrained-random and targeted-random tests, bit-exact against the models, with functional coverage | Verilator + cocotb (+ cocotb-coverage) |
| FPU | TestFloat vectors | cocotb + SoftFloat/TestFloat |
| ISA | Architectural compliance | RISCOF + riscv-arch-test, Sail/Spike |
| Core | Formal ISA conformance and pipeline properties | riscv-formal, SymbiYosys |
| Coprocessor | Protocol and special-value properties | SymbiYosys |
| System | Lock-step co-simulation of C programs | Verilator + Spike (with Xtrig extension) |
| Hardware | Results compared with simulation, probes | UART console, ILA |

The MEng project used Python `math` rather than a full model, to avoid a model and the DUT sharing the same mistake. This plan keeps that idea by checking at **two independent levels**:
- RTL ≡ bit-accurate model, bit for bit.
- Model vs mpmath, in ulp.

---

## 6. Risks and mitigations

| Risk | Impact | Mitigation |
|---|---|---|
| A custom FPU from scratch is a large effort | Delays integration | Run P4 in parallel with P3. Prioritise the ops that `libm` and the benchmarks need. TestFloat finds bugs early |
| ≤ 1 ulp is hard (small arguments, asin/acos near ±1, tan near poles, segment boundaries) | Accuracy target missed | Settle the error budget in the bit-accurate models first (P1). Use special-case paths |
| Payne-Hanek costs area, energy and latency | Hurts both engines equally | A fast path for small arguments. Report the energy of each path |
| Exhaustive RTL simulation is slow | Gaps in verification | Exhaustive checks on the models. RTL ≡ model on many targeted and random vectors. Formal equivalence on sub-blocks |
| GCC/Spike/Sail Zfinx support versions | Toolchain friction | Pin versions in P0 and verify Zfinx support early |
| No measurement equipment or budget yet | Weak energy evidence, or a late hardware phase | Make simulation-based power estimation the primary evidence, so the conclusions hold without hardware. Core-rail measurement is a hard G5 requirement |
| Isolated coprocessor energy is small relative to the board | Differences below the noise | Differential, long-duration measurements and per-hierarchy power estimation. Report uncertainty |
| Scope creep | Never finishes | A fixed backlog, and exit criteria for each phase |

---

## 7. Backlog / stretch goals

- Non-blocking issue with a scoreboard for the coprocessor and the FPU, after the MVP (AD1).
- A `sincos` instruction with two results.
- Hyperbolic functions and sqrt via hyperbolic CORDIC.
- Extra baselines: soft-float RV32IM, and a latency-matched dummy coprocessor.
- An open-PDK ASIC power estimate (OpenROAD + SkyWater/GF180).
- Binutils mnemonics for `Xtrig`.
- A visual demo or a real control-loop kernel.

---

## 8. Open items

- **License:** not chosen yet, so all rights are reserved for now. Revisit before inviting outside contributions. Apache-2.0, or Solderpad Hardware License v2.1 for the RTL, are the usual options for open hardware.
- **G1, G2, G5:** the decision gates above.
