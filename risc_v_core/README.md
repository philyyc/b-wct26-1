# risc_v_core

Custom 5-stage in-order RV32IM + Zicsr + Zfinx core (SystemVerilog), machine mode only. Design: [architecture spec §5](../doc/architecture_spec.md#5-core).

- `rtl/`     – pipeline, register file, ALU, multiplier/divider, CSR/trap unit, coprocessor interface
- `rtl/fpu/` – custom Zfinx FPU (add/sub, mul, FMA, div, sqrt, convert, compare, classify, sign-inject)
- `tb/`      – cocotb + Verilator unit and core-level tests
- `formal/`  – SymbiYosys properties and riscv-formal harness

## Units

| Module | Task | Function | Verification |
|---|---|---|---|
| [`core_pkg`](rtl/core_pkg.sv) | P2.1 | Types, opcodes, ALU/branch/memory/CSR/xu encodings (reusing the instruction's own field bits), the `decoded_t` struct | — |
| [`decoder`](rtl/decoder.sv) | P2.1 | Combinational decode of RV32IM, Zicsr, ECALL/EBREAK/MRET/WFI, FENCE, and `Xtrig` (ISA rules I1–I5, DYN resolved from `frm`); legality flag. Parameter `XTRIG_OP_MASK` | [`test_decoder.py`](tb/test_decoder.py) against [`rv32_ref.py`](tb/rv32_ref.py) for three masks; [`decoder_formal.sv`](formal/decoder_formal.sv) (P1–P8) |
| [`regfile_3r1w`](rtl/regfile_3r1w.sv) | P2.1 | 32 × 32 bits, three asynchronous read ports, one write port, x0 = 0, write-first bypass | [`test_regfile_3r1w.py`](tb/test_regfile_3r1w.py); [`regfile_3r1w_formal.sv`](formal/regfile_3r1w_formal.sv) (k-induction from an arbitrary initial state) |
| [`alu`](rtl/alu.sv) | P2.1, P2.3 | The ten RV32I operations; also forms addresses, LUI/AUIPC and link values. One shared adder, and an `ext` input that passes the `xu` response through (P2.3, for timing) | [`test_alu.py`](tb/test_alu.py) |
| [`branch_unit`](rtl/branch_unit.sv) | P2.1 | Branch compare, branch/JAL/JALR target, instruction-address-misaligned flag | [`test_branch_unit.py`](tb/test_branch_unit.py) |
| [`core_top`](rtl/core_top.sv) | P2.3–P2.6 | The block's top: `core_pipeline`, `xu_router`, `mul_unit`, `div_unit` and `csr_unit`; memory ports, the two interrupt lines and the coprocessor port (`xtrig_*`). Parameter `XTRIG_OP_MASK` | [`test_core_top.py`](tb/test_core_top.py) against [`rv32_iss.py`](tb/rv32_iss.py), with `xu_stub` on the coprocessor port, for three masks |
| [`core_pipeline`](rtl/core_pipeline.sv) | P2.2–P2.6 | The 5-stage pipeline on its own: pipeline registers, stage wiring, memory, trap (exceptions, interrupts, MRET), `xu`, CSR and RVFI ports | [`test_core_pipeline.py`](tb/test_core_pipeline.py) against [`rv32_iss.py`](tb/rv32_iss.py), with a Python `xu` stub and CSR file; [`core_pipeline_formal.sv`](formal/core_pipeline_formal.sv) (P1–P11) |
| [`if_stage`](rtl/if_stage.sv) | P2.2, P2.5 | Fetch PC, next-PC select (sequential, branch target, trap vector, MRET target), instruction-memory request | through `core_pipeline` |
| [`id_stage`](rtl/id_stage.sv) | P2.2, P2.4, P2.6 | Decoder, exceptions found in ID (including CSR address and read-only checks), forwarding select, ID/EX payload. `Xtrig` legal from P2.6 | through `core_pipeline` |
| [`forward_unit`](rtl/forward_unit.sv) | P2.2 | Forwarding select for both operands, computed in ID and registered | through `core_pipeline` (formal P2) |
| [`hazard_unit`](rtl/hazard_unit.sv) | P2.2–P2.5 | Load-use stall, EX hold for the `xu` port, CSR serialisation, branch flush, trap and MRET flush, interrupt taking (victim in MEM or EX), next-PC priority | through `core_pipeline` (formal P1, P7) |
| [`xu_issue`](rtl/xu_issue.sv) | P2.3 | Core side of the `xu` port: request, operand-hold register (C9), EX hold until the response, kill | through `core_pipeline` and `core_top`, checked every cycle against the core rules (formal P9, `xu_port_props` in the core role) |
| [`ex_stage`](rtl/ex_stage.sv) | P2.2, P2.4 | Forwarding muxes, ALU, branch unit, misaligned-target exception, CSR read (through the ALU's `ext` input) | through `core_pipeline` |
| [`mem_stage`](rtl/mem_stage.sv) | P2.2, P2.4, P2.5 | Byte lanes, misaligned-access exception, data-memory request, commit point (trap and commit ports, CSR write value, MRET; no commit for an interrupt's victim) | through `core_pipeline` (formal P5, P6) |
| [`wb_stage`](rtl/wb_stage.sv) | P2.2 | Load alignment and extension, register-file write | through `core_pipeline` |
| [`core_rvfi`](rtl/core_rvfi.sv) | P2.2, P2.5 | RVFI retirement port (`NRET = 1`), a shadow of the pipeline registers; `rvfi_intr` after exceptions and interrupts; only with `RISCV_FORMAL` | through `core_pipeline` |
| [`xu_router`](rtl/xu_router.sv) | P2.3, P2.6 | Routes the `xu` request to the unit named by `xu_unit` (multiplier, divider, or the coprocessor port) and muxes its response back | through `core_top` |
| [`mul_unit`](rtl/mul_unit.sv) | P2.3 | MUL, MULH, MULHSU, MULHU on the `xu` port: four 17 × 17 signed [`mul_pipe`](../fp_lib/rtl/mul_pipe.sv) slices, latency 3 | [`test_mul_unit.py`](tb/test_mul_unit.py); [`mul_unit_formal.sv`](formal/mul_unit_formal.sv) (`xu` rules, proved) |
| [`csr_unit`](rtl/csr_unit.sv) | P2.4–P2.6 | The CSR file (machine mode): `mstatus`, `misa` (X set with a coprocessor, P2.6), `mie`/`mip`, `mtvec`, `mscratch`, `mepc`, `mcause`, `mtval`, `mcycle`/`minstret` and their user shadows, the ID CSRs, and `fcsr`/`frm`/`fflags`. Combinational read port, all changes on the commit port. The trap unit (P2.5): trap entry, MRET, the interrupt lines (`mip`) and the pending-interrupt signal | through `core_top` (`test_core_top.py`) |
| [`div_unit`](rtl/div_unit.sv) | P2.3 | DIV, DIVU, REM, REMU on the `xu` port: radix-2 restoring division, latency `WIDTH` + 3 = 35 | [`test_div_unit.py`](tb/test_div_unit.py); [`div_unit_formal.sv`](formal/div_unit_formal.sv) (`xu` rules at 32 bits, and every result at 8 bits, proved) |
| [`xu_stub`](rtl/xu_stub.sv) | P2.6 | Stub coprocessor for the core tests, not part of the core: latency (1–`L_MAX`) and request back-pressure set by inputs, a cheap function of every request field as the result | [`xu_stub_formal.sv`](formal/xu_stub_formal.sv) (`xu` rules and the programmed latency, proved); in the core tests through [`core_top_xu_tb.sv`](tb/core_top_xu_tb.sv) |

`core_top` (P2.3) is the block's top: it composes `core_pipeline` with the multi-cycle units, the CSR and trap unit (P2.4, P2.5), and exports the coprocessor port (P2.6). Every unit is instantiated under it, so its lint and synthesis cover them. `xu_stub` is listed in `sources.f` for the tests but is not under `core_top`, so it is linted and synthesised on its own. `mul_pipe` comes from [`fp_lib`](../fp_lib/README.md) (timing rule T2) and is listed in [`rtl/sources.f`](rtl/sources.f).

## Pipeline (P2.2)

```
        IF            ID                 EX                  MEM                  WB
   ┌─────────┐   ┌──────────────┐   ┌──────────────┐   ┌────────────────┐   ┌──────────────┐
   │ pc_q    │──►│ decoder      │──►│ fwd muxes    │──►│ lanes, align   │──►│ load extract │
   │ next pc │   │ regfile read │   │ ALU          │   │ dmem request   │   │ regfile write│
   └─────────┘   │ forward_unit │   │ branch_unit  │   │ commit (trap_o)│   └──────────────┘
     ▲  ▲        └──────────────┘   └──────────────┘   └────────────────┘
     │  └── target (EX redirect)           hazard_unit: load-use stall, flushes, pc_sel
     └───── trap_vector_i (MEM trap)
```

The pipeline module can be simulated and proved with no CSR, trap or multi-cycle unit attached. Later tasks connect to it through its ports and through `hazard_unit`, which is where new stall and flush sources go (EX hold for the `xu` port, CSR serialisation, interrupts, MRET).

**Ports.**

| Port | Contract |
|---|---|
| `imem_*` | Synchronous read, one cycle: `imem_rdata_i` is the word at the address of the last cycle with `imem_req_o` high, and holds while `imem_req_o` is low (a BRAM read enable). Addresses are always 4-byte aligned |
| `dmem_*` | One cycle, no wait states. Word-aligned address and byte enables; store data already on its byte lanes; read data returns in the next cycle |
| `trap_o`, `trap_intr_o`, `trap_cause_o`, `trap_pc_o`, `trap_tval_o` | High in the cycle a trap is taken. An exception (`trap_intr_o` low): the instruction at the commit point (MEM), with its cause, PC and `mtval`. An interrupt (P2.5): its victim's PC (the instruction in MEM, else in EX) |
| `trap_vector_i` | Next fetch address when `trap_o` is high (`mtvec`, 4-byte aligned) |
| `mret_o`, `mret_target_i`, `irq_i` | MRET committing (P2.5), its return address (`mepc`), and an enabled interrupt pending (from `csr_unit`) |
| `csr_addr_o`, `csr_rdata_i`, `frm_i` | CSR read for the instruction in EX (combinational), and `frm` for DYN resolution in ID (P2.4) |
| `commit_o`, `csr_we_o`, `csr_waddr_o`, `csr_wdata_o`, `fflags_o` | Commit port (P2.4): high in the cycle an instruction commits at MEM without a trap, with its CSR write (the full new value) and its `xu` exception flags |
| `rvfi_*_o` | RVFI, one retirement channel, only with `RISCV_FORMAL` ([architecture spec §5.6](../doc/architecture_spec.md#56-rvfi)) |

**Timing.** One instruction per cycle without hazards. Load-use: 2 bubbles for a reader right after the load, 1 with one instruction in between (load data is not forwarded, AD10). Taken branch or jump: 2 bubbles (resolved in EX, static not-taken). Trap: 3 bubbles (taken in MEM). These are checked exactly in simulation and bounded formally (P7).

**Design decisions (confirmed 2026-12-20).**

| # | Decision | Why |
|---|---|---|
| PD1 | `core_pipeline` is a module of its own, with the stages as combinational modules and the pipeline registers in the top | The pipeline can be verified on its own, as asked; each stage is small and readable, and later tasks add units around it instead of inside it |
| PD2 | Until their tasks, M (until P2.3), CSR instructions, MRET and `Xtrig` raise illegal-instruction. WFI and FENCE are no-ops | Every instruction word has a defined behaviour, so random programs and the ISS can include all of them. Each task removes its class from `id_stage` |
| PD3 | The trap is a port: the pipeline reports cause, PC and `mtval` at the commit point and takes the next PC from `trap_vector_i`. `mtval` is the word for illegal instructions, the PC for EBREAK, 0 for ECALL, and the target or address for misaligned ones (as Spike does) | Keeps CSR state out of the pipeline. The trap unit (P2.5) only has to write `mepc`/`mcause`/`mtval` and drive `mtvec` |
| PD4 | The instruction memory must hold its read data while `imem_req_o` is low | A stalled ID keeps its instruction with no 33-bit hold register; BRAM read enables behave this way |
| PD5 | The forwarding select is computed in ID and registered in ID/EX | Timing rule T6 (selects of wide muxes from registers). It removes the rd/rs comparators from in front of the EX muxes; results are unchanged |
| PD6 | RVFI comes from a shadow tracker (`core_rvfi`) loaded with the pipeline's own stage enables | A normal build carries none of the RVFI state, and the pipeline registers hold only what the hardware needs |

**Timing proxy result (ECP5, `make timing`).** 83.0 MHz with seed 1 (81–84 MHz over three seeds) against the 75 MHz proxy target (AD6, proposed). About 2100 LUT4 and 710 flip-flops in the wrapper. The first version forwarded load data from WB (1-bubble load-use) and reached only 66–69 MHz: BRAM output, load alignment, forwarding mux, ALU carry chain and result mux made one path deeper than timing rule T1 allows. Load data now reaches readers only through the register file ([architecture spec AD10](../doc/architecture_spec.md#12-architecture-decisions)), and `forward_unit` forwards ALU results only.

## Multiplier, divider and EX hold (P2.3)

```
   core_pipeline                                   core_top
  ┌────────────────────────────────────┐   ┌───────────────────────────────────┐
  │ EX ── xu_issue ── req (op, a, b) ──┼──►│ xu_router ──► mul_unit (L = 3)    │
  │  ▲      │  hold ◄─ wait            │   │     │     └─► div_unit (L = 35)   │
  │  └ ALU ext ◄──── rsp_data ─────────┼◄──┤ ◄───┘  response muxed by xu_unit  │
  │  hazard_unit: hold EX, stall IF/ID │   └───────────────────────────────────┘
  └────────────────────────────────────┘
```

An M instruction is decoded in ID with `xu_unit` = MUL or DIV. In its first cycle in EX, `xu_issue` puts the forwarded operands on the request bus and into the operand-hold register, and raises `req_valid`. EX then holds, and IF and ID hold behind it, until the response handshake: bubbles go to MEM, and the forwarding sources drain, which is why the request bus is driven from the hold register after the issue cycle (rule C9). In the response cycle the result enters the ALU's `ext` input, the instruction moves to MEM, and a dependent instruction takes it by normal forwarding with no extra stall. A trap at the commit point kills the operation (`kill`); from P2.5, an interrupt also kills an operation in flight.

**Timing.** EX occupancy is L + 1 cycles, so a multiply costs 3 cycles of stall and a divide 35. These gaps are checked exactly in simulation (`test_core_top`) and bounded formally (P7, with the stub's L_MAX).

**`mul_unit`.** The operands are extended to 33 bits by the operation's signedness and split as a = 2¹⁶ a_H + a_L (a_L the unsigned low 16 bits, a_H the signed high 17 bits). Four 17 × 17 signed `mul_pipe` slices (two stages each) form the partial products; a_L b_L and 2³² a_H b_H share no bits, so they are concatenated, and the two middle products are added to them with one carry-save step and one 48-bit add. MULH, MULHSU and MULHU take the high word, MUL the low one.

**`div_unit`.** One quotient bit per cycle on the magnitudes (PREP, 32 × ITER, FINISH), then the signs. Division by zero and the signed overflow come out of the same steps, with no special-case logic (the comment in [`div_unit.sv`](rtl/div_unit.sv) shows why).

**Timing proxy result (ECP5, `make timing` on `core_top`).** 83.8 MHz with seed 1 (80–86 MHz over four seeds), 4 DSP multipliers, about 2800 LUT4 and 1200 flip-flops in the wrapper. A first version selected the `xu` response with a 2:1 mux after the ALU result and reached only 67–71 MHz. Experiments showed that this mux, on the forwarding → adder → `ex_mem` path, cost about 10 MHz, and the units' extra area about 6 MHz. The ALU now shares one adder between ADD, SUB, SLT and SLTU, its sum reaches the result through a single 2:1 mux, and the `xu` response joins the other early results (logic, shifts) ahead of it ([`alu.sv`](rtl/alu.sv)). Registering the request one cycle later, to take the unit inputs off the forwarding net, gave nothing (74–76 MHz) and was not kept. The unit paths themselves are far from critical: on their own, the 17 × 17 split with a 3-input add reached 134–136 MHz.

**Design decisions (proposed, for confirmation).**

| # | Decision | Why |
|---|---|---|
| MD1 | `core_top` composes `core_pipeline` with the units; `xu_router` routes the one `xu` port by `xu_unit`. The pipeline keeps a single `xu` port | The pipeline stays verifiable against one stub (PD1, P2 of the architecture); the FPU (Phase 3) and `Xtrig` (P2.6) add a router entry, not new pipeline ports |
| MD2 | `mul_unit` uses four 17 × 17 signed `mul_pipe` slices (2 stages) and a carry-save add, latency 3. `mul_pipe` was brought forward from `fp_lib` build step 1 | Timing rules T1 and T2: each partial product fits one DSP slice on ECP5 and AMD 7-series. A single 33 × 33 product reached only 84 MHz on its own; the split reaches 134–136 MHz |
| MD3 | `div_unit` divides at 1 bit per cycle, latency fixed at 35, with no early-out for small operands | The simplest form that can be proved for every input at a reduced width; a fixed latency keeps the timing checks exact. Early-out or 2 bits per cycle can come later behind the same port if benchmarks call for it |
| MD4 | The request is issued in the instruction's first EX cycle with the forwarded operands, then driven from the operand-hold register; EX holds until the response handshake | No cycle lost at issue; the hold register is the one rule C9 already requires. Interlock on the result needs no extra hardware (architecture spec §5.1) |
| MD5 | The `xu` response enters through the ALU's `ext` input rather than a mux after the ALU, and the ALU shares one adder | Measured: the mux after the ALU cost about 10 MHz; with this structure `core_top` meets the proxy target with the same margin as P2.2 |
| MD6 | The pipeline tests and proofs use a stub on the `xu` port (a Python model in cocotb, free inputs constrained by the X rules in formal); the RTL `xu_stub` stays in P2.6 | The pipeline is verified for every latency and back-pressure the rules allow (1–12 cycles in simulation, 1–3 in BMC), not just 3 and 35 |
| MD7 | C6 and X9 apply from the second cycle of a reset (coprocessor interface v0.92) | Reset is synchronous, so the first reset cycle cannot already show the reset values. Found by the unit proofs with a reset during an operation |
| MD8 | The pipeline BMC uses Bitwuzla instead of Yices | With the `xu` port the Yices run grew from minutes to over an hour; Bitwuzla checks depth 16 in about 100 s. Depth 20 does not finish in 500 s with either Bitwuzla or Boolector |
| MD9 | `rsp_flags` from the units is not routed into the pipeline yet; riscv-formal with ALTOPS (build step 4) is left to P2.9 | Integer units return 0 flags; `fflags` accrual arrives with `fcsr` (P2.4 and Phase 3). The riscv-formal checks need the CSR and trap units of P2.4–P2.5 |

## CSRs (P2.4)

```
   core_pipeline                                               core_top
  ┌─────────────────────────────────────────────────────┐   ┌───────────────────┐
  │ ID: legal? (core_pkg csr_access_legal)  ◄── frm ────┼───┤ csr_unit          │
  │ EX: ALU ext ◄── csr_rdata ◄───────── csr_addr ──────┼──►│  read (comb.)     │
  │ MEM: commit, csr_we/waddr/wdata, fflags ────────────┼──►│  write at commit  │
  │ hazard_unit: CSR serialisation                      │   │  mcycle, minstret │
  └─────────────────────────────────────────────────────┘   └───────────────────┘
```

A CSR instruction is checked in ID: an address that does not exist, or a write to a read-only CSR (address bits [11:10] = 11), raises illegal-instruction there. It reads its CSR in EX, through the same ALU `ext` input as the `xu` response, so the old value forwards to younger instructions like any ALU result. Its operand (rs1 after forwarding, or `uimm`) travels to MEM with it, and MEM forms the new value (write, set or clear) and sends it to `csr_unit` on the commit port.

**Every CSR state change happens at the commit point**, in the cycle an instruction reaches MEM without a trap: CSR writes, the `minstret` count, and `fflags` accrual from the `xu` response flags. A squashed or trapping instruction therefore changes nothing, with no undo logic (architecture spec §5.4, v0.97).

**Serialisation** (`hazard_unit`, event 5). A CSR instruction waits in ID while EX holds an instruction, so when it reads in EX every older instruction has committed. Any instruction waits in ID while a CSR write is in EX or MEM, so it decodes after the write: `frm` (DYN rounding) and, from P2.5, `mstatus` and `mtvec` are current at decode with no forwarding. **Timing:** a CSR instruction right after another instruction costs 1 bubble, and the instruction after a CSR write 2. Both gaps are checked exactly in simulation.

**Counters.** `mcycle` counts every cycle from reset and `minstret` every committed instruction. A write to either half replaces it and suppresses that cycle's increment, so the next read sees the written value plus the increments since (as Spike does, and as the privileged spec requires for `minstret`). `cycle`/`instret` and their high halves are read-only shadows. `time`/`timeh` are not implemented and trap (there is no `mtime` in the core).

**Timing proxy result (ECP5, `make timing` on `core_top`).** 84.8 MHz with seed 1 (81–85 MHz over three seeds), about 4000 LUT4 and 1550 flip-flops. The first version formed the new CSR value in EX, behind the forwarding muxes, and the ID/EX payload's load enable included the branch flush; it reached 70–80 MHz. Two changes restored the margin: the new value is now formed in MEM from the registered old value and operand, and the ID/EX payload loads whenever ID moves on, with only the valid bit cleared by a flush, which takes the EX branch compare off the payload's wide enable.

**Design decisions (proposed, for confirmation).**

| # | Decision | Why |
|---|---|---|
| CD1 | `csr_unit` is a unit of its own in `core_top`; the pipeline reaches it through a read port (EX) and a commit port (MEM) | The same structure as PD1/PD3 and MD1: the pipeline is still verified on its own, against a model CSR file in cocotb and in formal |
| CD2 | Every CSR change (writes, `minstret`, `fflags`) at the commit point, MEM; the architecture spec said WB | MEM is where traps are decided, so commit there needs no undo and no extra stage of CSR state; WB has nothing left that can fail |
| CD3 | Serialise by waiting in ID (behind an instruction in EX, or a CSR write in EX or MEM) instead of waiting for an empty pipeline | Same guarantees (reads after every older commit, writes before every younger decode) with 1–2 bubbles instead of 3 |
| CD4 | Read in EX through the ALU `ext` input; form the new value in MEM | Reuses the `xu` result path; keeps the write-value logic off the forwarding → ALU path (timing above) |
| CD5 | CSR legality in ID from a table in `core_pkg` (`csr_exists`, `csr_access_legal`), not from `csr_unit` | A trap is known at decode, like every other illegal instruction; the ISS models the same rule independently, and `csr_address_map` checks all 4096 addresses |
| CD6 | Implemented set: the CSRs of plan task 2.4, `mscratch`, `fcsr`/`frm`/`fflags`, the counter shadows, `mstatush`, `mcountinhibit` and the `mhpm*` counters and events (read 0, writes ignored), `mvendorid`, `marchid`, `mimpid`, `mhartid`, `mconfigptr` (read 0). Direct-mode `mtvec` only; no `time` | What the privileged spec requires of an M-only hart, which riscv-arch-test and riscv-formal (P2.9) expect. `mcountinhibit` reads 0 because the counters always count |
| CD7 | `misa` = MXL 1, I, M; X is added in P2.6 when `XTRIG_OP_MASK` ≠ 0. F reads 0 (Zfinx) | `misa` reports what is implemented at each step |
| CD8 | Counter writes win over the increment and take effect in the cycle after commit | Required for `minstret` by the privileged spec; the same rule for `mcycle` matches Spike, so lock-step comparisons agree |
| CD9 | The pipeline BMC leaves the CSR read data free and checks CSR ordering through timing (P10), instead of modelling a CSR whose last committed write is fed back to the read port | The model made depth 12 take 102 s instead of 11 s and depth 16 impractical (over 30 minutes at step 14), and the CI job has 30 minutes for everything. The timing form checks the same two rules (read after every older commit, decode after the write) and fails on both serialisation mutants; the values themselves are checked in simulation against the ISS |

## Traps, MRET and interrupts (P2.5)

`csr_unit` is also the trap unit. The pipeline reports each trap on its trap port, and `csr_unit` performs trap entry in the same cycle: `mepc`, `mcause`, `mtval`, `mstatus.MPIE ← MIE`, `MIE ← 0`. It drives the trap vector from `mtvec` (direct mode; reset to the `core_top` parameter `MTVEC_RESET`).

**Exceptions** are unchanged from P2.2: raised in ID, EX or MEM, taken when the instruction reaches the commit point.

**MRET** commits in MEM like any instruction, and redirects there like a trap: `MIE ← MPIE`, `MPIE ← 1`, fetch restarts at `mepc`, and the three younger instructions are squashed (3 bubbles). It needs no serialisation of its own: a CSR write to `mepc` or `mstatus` commits before the MRET leaves ID (CSR serialisation), and its own change to `mstatus` applies to the refetched instructions.

**Interrupts.** `timer_irq_i` and `ext_irq_i` are level-sensitive and registered into `mip`. `csr_unit` raises `irq` when `mstatus.MIE` is set and an enabled line is pending; `irq` is a function of registers only. `hazard_unit` takes it on the oldest instruction not yet committed, the victim:

- the instruction in MEM;
- else the one in EX, which may be waiting for its `xu` unit. That operation is then killed, so interrupt latency does not depend on unit latency (architecture spec §5.5).

The victim does not execute: nothing it would do happens, it never retires, and its PC becomes `mepc`, so it re-executes after the handler returns. An interrupt takes priority over the victim's own exception, which is raised again when it re-executes. `mcause` is MEI (11) before MTI (7). With MEM and EX both empty, the interrupt waits for the next instruction to reach EX; this never lasts more than 2 cycles (formal P11).

**Timing.**

- An interrupt is taken in the cycle after its line rises, and the handler's first instruction retires 5 cycles after that.
- MRET costs 3 bubbles, like a trap.
- WFI stays a no-op, which the privileged spec allows: a WFI loop polls, and an interrupt is taken on the next instruction.

**Timing proxy result (ECP5, `make timing` on `core_top`).** 80.2 MHz with seed 1 (79.6–80.2 MHz over three seeds), about 3900 LUT4 and 1460 flip-flops. The wrapper no longer registers the trap port, which is now internal.

**Design decisions (proposed, for confirmation).**

| # | Decision | Why |
|---|---|---|
| TD1 | The trap unit is part of `csr_unit`, not a module of its own | Trap entry and MRET write the same registers as CSR instructions; one module keeps every CSR update in one place, and the pipeline still sees traps only through its trap port (PD3) |
| TD2 | Interrupts are taken on the oldest uncommitted instruction: the one in MEM, else the one in EX, killing a multi-cycle operation in flight; the victim never retires | Architecture spec §5.5 (AD4): latency independent of `Xtrig` latency, and no undo logic, because nothing commits before MEM and units hold no state (P8) |
| TD3 | `mip` registers the lines, and the pending signal comes from registers only | The interrupt decision fans out to every stage's flush and the next-PC mux; from registers it stays off the critical path. The cost is one cycle of latency |
| TD4 | MRET acts at the commit point (MEM) with a trap-style redirect (3 bubbles), not in EX like a jump | `mstatus` changes at commit like every other CSR change (CD2); `mepc` is current there with no forwarding; MRET is rare |
| TD5 | `mtvec` is reset to the parameter `MTVEC_RESET` (default 0) | A trap before software sets `mtvec` has a defined target; the tests point it at their handler |
| TD6 | WFI remains a no-op | Allowed by the privileged spec; there is no clock gating to exploit yet. It can stall until an interrupt pends later (power), with no ISA change |
| TD7 | The interrupt lines are level-sensitive inputs, synchronous to `clk_i`; the source keeps its line high until software clears it | The usual RISC-V convention (CLINT `mtip`, PLIC `meip`). `core_top` exports no trap port any more |
| TD8 | The pipeline BMC leaves `irq_i` free except from an interrupt to the handler's first retirement (A7, as `MIE ← 0` guarantees) | Every interleaving of interrupts with stalls, flushes and `xu` operations is checked, without a model of `mstatus` |

## Coprocessor port (P2.6)

```
   core_top                                                       test wrapper core_top_xu_tb
  ┌───────────────────────────────────────────────────────────┐  ┌──────────────────────────┐
  │ core_pipeline ── xu ──► xu_router ──► mul_unit, div_unit  │  │                          │
  │  ID: custom-0, rules I1–I5,          └─► xtrig_req_* ─────┼─►│ xu_stub                  │
  │      DYN ← frm                       ◄── xtrig_rsp_* ◄────┼──┤  latency_i, stall_i      │
  │  EX: issue, hold until the response      xtrig_kill_o ────┼─►│  (driven by the test)    │
  │  MEM: commit, flags → fflags                              │  └──────────────────────────┘
  └───────────────────────────────────────────────────────────┘
```

An `Xtrig` instruction (custom-0) goes through the pipeline exactly as an M instruction does, on the same `xu` port, with `xu_unit` = XTRIG:

- **Decode.** The decoder checks ISA rules I1–I5 against `XTRIG_OP_MASK` and resolves DYN from `frm` (AD8, since P2.1); from this task `id_stage` lets the legal ones through. An illegal `Xtrig` word raises illegal-instruction like any other, so the coprocessor sees only operations it implements, with a resolved rounding mode (rule C4). `frm` is current at decode, as any instruction waits in ID while a CSR write is in EX or MEM (P2.4).
- **Issue and hold.** `xu_issue` issues in the instruction's first EX cycle with the forwarded operands (`req_a` = rs1, `req_b` = rs2, which is x0 = 0 for the one-operand operations), `req_op` = `funct7[2:0]`, `req_rm` the resolved rounding mode. EX holds until the response handshake.
- **Writeback and interlock.** The response enters through the ALU's `ext` input and is written to rd like any EX result. A dependent instruction waits in ID while the `Xtrig` instruction holds EX (the front stall), then takes the result by normal forwarding from MEM: no bubble beyond the unit's latency.
- **Flags.** The response flags travel with the instruction and accrue into `fflags` when it commits (the commit port of P2.4). A killed or squashed operation accrues nothing.
- **Kill.** A trap at the commit point, or an interrupt (P2.5), kills an operation in flight; `kill` is shared with the internal units.

`core_top` exports the port as `xtrig_*`, named from the core's side (`xtrig_req_valid_o` drives the coprocessor's `req_valid_i`, and so on). `misa.X` (bit 23) is set when `XTRIG_OP_MASK` is not 0; with a mask of 0 every `Xtrig` word is illegal and the port stays idle.

**Timing.** EX occupancy is W + L + 1 cycles, W the cycles of request back-pressure and L the latency, as for the integer units (coprocessor_interface.md §5). At L = 1 with no back-pressure, dependent `Xtrig` instructions back to back cost one bubble each (checked exactly in simulation).

**Stub coprocessor.** [`xu_stub`](rtl/xu_stub.sv) stands in for `xtrig_top` (Phase 4) in the core tests. Its latency (clamped to 1–`L_MAX`) is sampled from `latency_i` at each request handshake, and `stall_i` holds `req_ready` low while idle, so the test chooses W and L per request and knows them exactly. Its result is `rotl(a, op + 1) + b + rm` with flags `a[4:0] ^ b[9:5] ^ {op, rm[1:0]}`: not a trigonometric function, but one in which a wrong operand, operation or rounding mode shows. The ISS ([`rv32_iss.py`](tb/rv32_iss.py), `xu_stub_result`) computes the same function. The core tests use the wrapper [`core_top_xu_tb.sv`](tb/core_top_xu_tb.sv) (core_top + `xu_stub`) as their toplevel; `core_top` itself stays the synthesis top with the port exported.

**Timing proxy result (ECP5, `make timing` on `core_top`).** 81.5 MHz with seed 1 (77.1–83.9 MHz over three seeds), about 4200 LUT4 and 1510 flip-flops; the wrapper now also registers the coprocessor port (XD8). The slowest seed's critical path is the EX hold: from the instruction at the commit point, through `xu_router`'s response-valid mux, which now selects among three units, to the hold and the ID/EX enable. It passes the 75 MHz proxy target with less margin than P2.5 (79.6–80.2 MHz); the spread over seeds is mostly placement.

**Design decisions (proposed, for confirmation).**

| # | Decision | Why |
|---|---|---|
| XD1 | The coprocessor is one more destination of `xu_router`, exported from `core_top` as `xtrig_*`; the request bus and `kill` are shared with the internal units, and `xtrig_req_valid`/`xtrig_rsp_ready` go high only for an `Xtrig` instruction | One `xu` port in the pipeline (MD1); the port needs no logic of its own, and the coprocessor sees no activity from other instructions (rule X13) |
| XD2 | `xu_stub` is synthesisable RTL whose latency and back-pressure are inputs (`latency_i`, `stall_i`), driven by the test each cycle, not generated inside it | The test picks the distribution (latency 1 and `L_MAX` favoured) and knows W and L of every request, so the retirement gap is checked exactly; in its proof the inputs are free, so every latency and back-pressure pattern is covered |
| XD3 | The stub's result is a cheap mixing function of op, rm and both operands, with non-zero flags, not a trigonometric approximation | The core tests check the port's plumbing (operands, op, rm, writeback, forwarding, flag accrual); accuracy is the coprocessor's job (Phase 4). The ISS computes the same function, so every result is checked in lock-step |
| XD4 | The stub may hold `req_ready` low while idle, so its proof does not assert X7 | It exercises the core's operand hold and C1 (interface §6.3); `xtrig_top` must still meet X7 |
| XD5 | The core tests use a test wrapper (`core_top_xu_tb`) as toplevel, and `core_top` has no stub inside or parameter for one | `core_top` is the core as the SoC will instantiate it; the SoC (Phase 5) connects `xtrig_top` to the same ports |
| XD6 | `core_top` is built and tested for three `XTRIG_OP_MASK` values: all operations, none and without asin/acos (as the decoder tests); the reduced builds run the mask test only | Shows that the mask reaches the decoder and `misa`, that an unimplemented operation traps and never reaches the port, at the cost of two extra builds |
| XD7 | The RVFI `xu` fields and the `xu_plumb` check (architecture spec §10.3) stay with riscv-formal in P2.9 | They belong with the other RVFI checks; P9 of the pipeline BMC already checks the same plumbing for M and `Xtrig` (unit, op, rm, operands, result) |
| XD8 | The timing wrapper registers the coprocessor port both ways | Models `xtrig_top`'s input and output registers (rule X3), so the proxy measures the core's own paths to and from the port |

## Decode decisions

- **FENCE** is a no-op (one hart, no caches). Its `fm`, `pred` and `succ` fields are ignored, as the ISA allows.
- **FENCE.I** is illegal: Zifencei is not in the ISA (plan D3, architecture decision AD9), which matches Spike run with `--isa=rv32im_zicsr_zfinx`.
- **SYSTEM** with `funct3 = 000` is legal only as the exact words ECALL, EBREAK, MRET and WFI. MRET is legal from P2.5 (machine mode only, so it never traps).
- **CSR** instructions: the decoder reports whether the CSR is read (`csr_read`: not for CSRRW[I] with `rd = x0`) and written (`csr_write`: not for CSRRS[I]/CSRRC[I] with `rs1`/`uimm = 0`). Whether the address exists and whether a write to a read-only CSR traps is decided in ID (P2.4, CD5).
- **M** instructions go to the multiplier or divider on the `xu` port (`xu_op = funct3[1:0]`).
- **Xtrig** legality (rules I1–I5) is decided at decode (architecture decision AD8; ISA spec v0.93, to be rechecked at G2), against `XTRIG_OP_MASK`, so the coprocessor sees only legal operations with a resolved rounding mode (interface rule C4). A mask with bit 3 set (the reserved encoding) stops `make lint` and synthesis with an elaboration error.
- **Zfinx** opcodes decode as illegal until Phase 3 (P3.6).
- An illegal instruction has every effect-causing field cleared: only its trap marker travels down the pipeline (formal property P1).

## Tests and checks

```sh
make -C risc_v_core lint sim formal synth timing
COCOTB_TEST_FILTER=xtrig_exhaustive make -C risc_v_core sim   # one test
COCOTB_TEST_FILTER=random_programs make -C risc_v_core sim    # pipeline random programs
```

| Check | Coverage |
|---|---|
| `test_decoder.py`, run for `XTRIG_OP_MASK` = all ops, none, and no asin/acos | Every instruction with 2000 random encodings each; rd/rs1 = x0 cases; 37 known-illegal encodings; 170 000 random words (uniform, and per major opcode with defined `funct7` values favoured); all 16 384 combinations of `Xtrig` `funct7` × `rm` × `frm` × (`rs2` = 0 or not) |
| `test_alu.py` | Every op on all corner pairs, every shift amount with junk upper bits, 20 000 random pairs per op, comparisons across the sign boundary; with `ext_sel_i` high, `ext_i` is the result for every op (bit 0 included for SLT/SLTU) |
| `test_branch_unit.py` | Every comparison on all corner pairs, 50 000 random branches/jumps/non-transfers, JALR bit-0 clearing, address wrap |
| `test_regfile_3r1w.py` | Write/read of every register, x0, same-cycle bypass on each port, 20 000 random cycles |
| `decoder_formal.sv` | For every 32-bit word and `frm`: illegal ⇒ no effect, x0 never written, one instruction class at most, `Xtrig` requests meet interface rule C4, integer xu ops well formed, compressed words illegal, result source matches class, `rs2_used` only where rs2 is a source |
| `regfile_3r1w_formal.sv` | x0 reads 0 and every register reads back its last write (with bypass), proved by induction from an arbitrary initial state |
| `test_core_pipeline.py` | Lock-step against [`rv32_iss.py`](tb/rv32_iss.py) on every RVFI field of every retirement (operand values after forwarding, results, next PC, memory accesses, traps), the trap port on every trap, the exact cycle gap between retirements (1; 3 for a reader right after a load, 2 one instruction later; 3 after a taken transfer; 4 after a trap), aligned fetch addresses, and the final data memory. Directed tests: forwarding at distances 1–3 on each operand, load-use for every load size and every consumer kind, at distances 1 and 2, with the stall cancelled by an overwrite in between, every branch condition taken and not taken, JAL/JALR, back-to-back transfers, a loop, every exception, a fixed trap vector with `rvfi_intr`. With the `xu` stub (P2.3): M results forwarded at every distance and into stores, branches and loads; operands held while the forwarding sources drain; back-to-back M instructions; M instructions killed by an older trap and squashed by taken transfers; every cycle of the port is checked against the core rules (C1, C3, C4, C6, C7, C9) and every request's unit, operation and operand values against the ISS. 60 random programs of 400 instructions with every instruction class, including illegal and not-yet-supported words, misaligned accesses and targets (about 22 000 retirements, 2 400 taken transfers, 1 200 traps, 200 two-bubble and 145 one-bubble load-use stalls per run), 10 % of them M instructions on a stub with random latency (1–12) and request back-pressure (about 1 700 `xu` operations, 600 back-pressure cycles and 90 kills per run). From P2.4, a model CSR file on the CSR ports: the commit port checked on every cycle (a write and `fflags` only with a commit, the stub's random response flags on the M instruction that committed), CSR reads and writes forwarded both ways and serialised (gaps exactly 2 for a CSR instruction right after another instruction and 3 after a CSR write), illegal CSR accesses trap, and 4 % CSR instructions in the random programs. From P2.5: MRET's redirect to `mepc` and the instructions it squashes; random interrupt pulses on M-heavy random programs with long stub latencies, so interrupts take the instruction in MEM or, with MEM empty, an M instruction in EX (operations killed in flight). Each interrupt is checked against the ISS (at the next instruction in program order), no instruction may commit while one is pending, and the handler's first instruction retires exactly 5 cycles after it; MRET in the random programs. From P2.6, `Xtrig` on the stub with the stub coprocessor's result function: the `Xtrig` hazard program (for each operation: forwarded operands, dependent `Xtrig` instructions back to back, the result to ALU, store, branch, M and CSR consumers, load-use, static rounding modes and DYN right after `frm` writes, DYN with `frm` = 5 and the other illegal forms trapping), every latency 1–8 with back-pressure, one bubble per dependent `Xtrig` instruction at latency 1; every request's rounding mode checked against the ISS; 4 % `Xtrig` in the random programs (about 600 operations per run) and 6 % in the interrupt programs |
| `core_pipeline_formal.sv` | BMC from reset to depth 16 for any instruction stream (P1–P8): pc continuity across stalls and flushes, register values read equal the last value written (symbolic register, so forwarding and stalls for every register), fetched words reach retirement unchanged, trap port and vector, memory accesses only from committing instructions, bounded retirement gaps, aligned fetches. Cover: load-use at distances 1 and 2, taken transfer, trap, store, forwarding at distances 1 and 2. From P2.3 the `xu` port has free inputs constrained by rules X1–X10 (latency 1–3, back-pressure up to 1 cycle), the core's rules C1, C3, C4, C6, C7 and C9 are asserted (`xu_port_props`, core role), P7 allows for the wait, and P9 checks the plumbing: only M instructions issue, to the right unit, and each retired M instruction has the operands of its request and the data of its response. Cover adds an M instruction after back-pressure, its result forwarded at distance 1, a kill, and the longest latency. Engine: Bitwuzla (MD8). From P2.4 the CSR ports are free and P10 checks the commit port (commit and CSR write exactly for the retirements that should, the write address and value for each of the six forms, `fflags` only from the committing `xu` response) and CSR ordering through timing (a CSR instruction reads in its EX cycle with no instruction committing then, its rd value is the data it read, and the next retirement after a CSR write is at least 3 cycles later; CD9). Cover adds a CSR read right after a CSR write. Depth 16 in about 3 minutes. From P2.5, `irq_i` and the MRET target are free (A7: no new interrupt before the handler's first retirement), and P11 checks that an interrupt is taken only with `irq_i`, that nothing commits while it is high, that one is taken within 3 cycles, that its PC is the next instruction in program order, that the handler follows 5 cycles later (plus an `xu` wait) with `rvfi_intr`, that P9 drops the squashed `xu` operations, and that MRET retires to `mret_target_i`. Cover adds an interrupt killing an operation in flight, an older instruction retiring as one is taken, and an MRET. Depth 16 in about 2.5 minutes. From P2.6, P9 covers `Xtrig` as well: requests go to the multiplier, divider or coprocessor, and each retired M or `Xtrig` instruction's request has its unit, operation and rounding mode (0 for M, `funct3` for a static `Xtrig` mode). Cover adds an `Xtrig` instruction with DYN and its result read at distance 1. Depth 16 still about 2.5 minutes |
| `test_mul_unit.py` | On its own `xu` port, with every cycle checked against the port rules (C1, C3, C4, C6, C7 of the driver; X1, X3–X10 of the unit), exact latency 3, X7 and zero flags: every op on all corner pairs back to back, operands around the 16/17-bit split and carry chain (6 000), 20 000 random operations with random gaps and back-pressure, random kills in every state (about 3 700 results and 1 300 kills) |
| `test_div_unit.py` | The same port checks with exact latency 35: corner pairs, division by zero and overflow for every op, quotients of every bit length, remainders at the divisor boundary, powers of two (about 1 500), 3 000 random operations, random kills in every state |
| `test_core_top.py` | The pipeline harness on the real units, with the exact gap of 3 (MUL) or 35 (DIV) cycles: every M instruction on all corner pairs with forwarded operands and results, the `xu` hazard program, kills and squashes. From P2.4 on the real `csr_unit`, against the ISS's CSR model: every writable CSR and field with write, set and clear patterns; all 4096 addresses read and written (exactly the implemented ones legal, exactly the read-only ones trapping on a write); `mcycle`/`minstret` exact through stalls, writes to each half and carries; the CSR hazard program. 40 random M- and CSR-heavy programs of 300 instructions. From P2.5 on the real trap unit, with a handler at `mtvec`: every exception through a handler that reads `mepc`, `mcause`, `mtval`, `mstatus` and `mip`; MIE/MPIE through trap entry and MRET; a second handler at a new `mtvec`, with MODE writes ignored; timer and external interrupts from a device model with random timing (both causes, MEI before MTI, masking by `mie` and `mstatus.MIE`, WFI loops, divides interrupted in flight, taken the cycle after the line rises); interrupts in the random programs. From P2.6 through the wrapper `core_top_xu_tb`, with `xu_stub` on the coprocessor port and its latency (1–8) and back-pressure driven at random each cycle, every Xtrig gap checked exactly (W + L): the `Xtrig` hazard program with `fflags` accrual read back by the ISS's CSR model, every latency, back-to-back dependent `Xtrig` at latency 1, `Xtrig` killed in flight by interrupts, 6 % `Xtrig` in the random programs (about 450 operations per run). Built for three `XTRIG_OP_MASK` values: `misa.X`, and exactly the operations in the mask executing, the others trapping |
| `mul_unit_formal.sv` | Unit rules X1, X3, X4, X6–X10 asserted with the core rules assumed (`xu_port_props`, unit role; X5 follows, C2/C5 and X12/X13 are structural), and the latency exactly 3; proved by k-induction. Cover: a response after back-pressure, a back-to-back request, a kill in flight. The product itself is checked in simulation (multipliers are outside what SAT handles well) |
| `div_unit_formal.sv` | The same unit rules and the latency exactly 35, proved at 32 bits; at 8 bits also every quotient and remainder against `/` and `%` with the M special cases, for every input (k-induction). Cover: a response after back-pressure, a back-to-back request, a kill during the iterations, division by zero and signed overflow answered |
| `xu_stub_formal.sv` | Unit rules X1, X3, X4, X6, X8–X10 asserted with the core rules assumed (`xu_port_props`, unit role; not X7, XD4), with `latency_i` and `stall_i` free: the latency is exactly the programmed one clamped to 1–`L_MAX` (P1), the response is the stub's function of the request (P2), `req_ready` exactly when idle and not stalled (P3). k-induction at `L_MAX` = 4, with two invariants on the stub's registers. Cover: back-pressure, latencies 1 and `L_MAX`, a held response, a kill in flight, a back-to-back request |
| [`fp_lib` `test_mul_pipe.py`](../fp_lib/tb/test_mul_pipe.py) | `mul_pipe` for 17 × 17 signed (the `mul_unit` slice), 24 × 24 unsigned and 25 × 18 signed: corner and 20 000 random products, exact latency, flush |

### Mutation checks

Each check below planted a bug by hand and confirmed that the named check fails (2026-12-20).

| Mutation | Caught by |
|---|---|
| CSRRS/CSRRC always write | `test_decoder` |
| `Xtrig` I5 (DYN with invalid `frm`) not checked | `test_decoder`, `decoder_formal` |
| `Xtrig` I2 (`XTRIG_OP_MASK`) not checked | `decoder_formal` |
| SRLI/SRAI accept any `funct7` | `test_decoder` |
| U-immediate loses bit 12 | `test_decoder` |
| Illegal instruction still selects an xu unit | `decoder_formal` |
| SRA computed as SRL; shift amount from the wrong bits | `test_alu` |
| JALR keeps target bit 0; misaligned only for `target[1:0] = 11` | `test_branch_unit` |
| Write-first bypass removed | `test_regfile_3r1w`, `regfile_3r1w_formal` |
| x0 read mux removed | `regfile_3r1w_formal` only: Verilator starts the array at zero, so simulation cannot see it |

Writing to the x0 storage word is an equivalent mutant (reads of x0 are forced to 0), so no check can fail on it.

Pipeline mutations (P2.2, 2026-12-20, re-run after AD10), each run against `test_core_pipeline.py`, and four of them also against `core_pipeline_formal` (BMC, depth 16):

| Mutation | Caught by |
|---|---|
| No load-use stall | `load_use`, `random_programs`, formal P2 |
| No stall for a load in MEM (distance 2 reads stale data) | `load_use`, `random_programs`, formal P2 |
| Stall for a load in MEM even when EX overwrites the register (an unnecessary stall) | `load_use`, `random_programs` (cycle-exact timing check) |
| Forwarding priority swapped (WB before MEM) | `forwarding`, `load_use`, `random_programs`, formal P2 |
| No forwarding from WB | `forwarding`, `branches_and_jumps`, `random_programs` |
| A redirect does not squash the instruction in IF | `branches_and_jumps`, `load_use`, `traps`, `random_programs` |
| A trap does not squash the instruction in EX | `traps`, `trap_handler_vector`, `random_programs` |
| A store that traps still writes memory | `traps`, `random_programs` |
| A misaligned jump also redirects (fetches a misaligned address before the trap) | `traps`, `random_programs`, formal P8. Missed before the aligned-fetch check was added |
| LH sign-extends from bit 7 | `random_programs` |
| Fetch continues during a stall (the ID instruction is lost) | `load_use`, `random_programs` |
| Load-use stall on an unused rs2 field (an unnecessary stall) | `random_programs` (cycle-exact timing check) |

Not clearing `rd_we` in ID for an instruction that traps there is an equivalent mutant: MEM clears it for every trapping instruction, and anything that could forward from it is squashed by the same trap.

Multiplier, divider and `xu` port mutations (P2.3, 2026-12-25), each run against the unit or pipeline tests named, and against the formal job where one applies:

| Mutation | Caught by |
|---|---|
| Carry-save carries not shifted left | `test_mul_unit` (every test) |
| A middle partial product zero-extended instead of sign-extended | `test_mul_unit` (every test) |
| MULHSU treats rs2 as signed | `test_mul_unit`, `test_core_top` (`m_corners`, `m_hazards`, `random_programs`) |
| Quotient negated on division by zero (no `b ≠ 0` gate) | `test_div_unit`, `div_unit_formal` prove8 |
| Remainder takes the quotient's sign | `test_div_unit`, `div_unit_formal` prove8 |
| Divider ignores `kill` | `test_div_unit` (`kills`), `div_unit_formal` prove32 |
| No operand hold: request bus always carries the forwarded values | `test_core_pipeline` (`xu_operand_hold` and the other M tests), formal (C9, P9) |
| `req_valid` not dropped in a kill cycle | `test_core_pipeline` (`xu_squashed`, `random_programs`), formal (C7) |
| IF and ID not stalled while EX waits | `test_core_pipeline` (M tests, `random_programs`), formal |
| EX keeps holding when a trap flushes it | `test_core_pipeline` (`xu_squashed`, `random_programs`), formal |
| ALU `ext` does not override ADD/SUB | `test_alu` (`ext_passthrough`), `test_core_pipeline` (M tests) |
| SLT/SLTU bit 0 overrides `ext` | `test_alu` (`ext_passthrough`), `test_core_top` (`random_programs`) |

CSR mutations (P2.4, 2026-12-26), each run against `test_core_pipeline.py` and `test_core_top.py`:

| Mutation | Caught by |
|---|---|
| CSR write not gated by commit (a trapping instruction writes) | `csr_counters`, `random_programs` |
| CSRRC computed as CSRRS | `csr_plumbing`, `csr_fields`, `csr_address_map`, `csr_hazards`, `random_programs` |
| A CSR instruction does not wait for EX | `csr_plumbing`, `csr_fields`, `csr_address_map`, `csr_counters`, `csr_hazards`, `traps`, `random_programs`, formal P10 |
| No wait behind a CSR write in MEM | `csr_plumbing`, `csr_fields`, `csr_address_map`, `csr_counters`, `csr_hazards`, `random_programs` (cycle-exact timing; the stale-`frm` effect becomes visible with `Xtrig` in P2.6), formal P10 |
| `minstret` write does not take precedence over the increment | `csr_counters`, `random_programs` |
| Writes to read-only CSRs allowed | `csr_plumbing`, `csr_address_map`, `csr_hazards`, `random_programs` |
| `fflags` overwritten instead of accrued | `csr_fields`, `csr_address_map`, `csr_hazards`, `random_programs` |

Trap and interrupt mutations (P2.5, 2026-12-26), each run against `test_core_pipeline.py` and `test_core_top.py`, and the first two also against `core_pipeline_formal`:

| Mutation | Caught by |
|---|---|
| Interrupts only on the instruction in MEM (EX never a victim) | `interrupts`, formal P11 (taken within 3 cycles) |
| `rsp_ready` not dropped in a kill cycle | `interrupts`, `random_programs`, formal C7 |
| MRET does not restore MIE from MPIE | `trap_entry`, `interrupts`, `random_programs` |
| Trap entry does not save MIE in MPIE | `trap_entry`, `interrupts`, `csr_address_map`, `random_programs` |
| An interrupt's victim in MEM still commits | `interrupts`, `random_programs` |
| Interrupt priority MTI before MEI | `interrupts`, `random_programs` |
| `mtval` not cleared on an interrupt | `random_programs` |
| `rvfi_intr` not set after an interrupt | `interrupts`, `random_programs` |
| An interrupt's victim in MEM still goes to WB | `interrupts`, `random_programs` |

Not dropping `rsp_ready` in a kill cycle was an equivalent mutant in P2.3: a kill reached EX only in the issue cycle, before the request handshake, when `rsp_ready` is low anyway. Interrupts kill operations in flight from P2.5, and the mutant is now caught (above).

Coprocessor-port mutations (P2.6, 2026-12-26), each run against the tests named (`test_core_top.py` in the full build unless stated) or the proof:

| Mutation | Caught by |
|---|---|
| `Xtrig` still decoded as illegal in ID | `traps`, `xtrig_hazards`, `xtrig_latency`, `interrupts`, `random_programs` (pipeline) |
| Rounding mode not driven to the coprocessor (always RNE) | `xtrig_hazards`, `xtrig_latency`, `xtrig_masks` |
| Coprocessor op bit 2 dropped | `xtrig_hazards`, `xtrig_latency`, `xtrig_masks`, `interrupts` |
| Coprocessor flags not routed to `fflags` | `xtrig_hazards`, `xtrig_latency`, `xtrig_masks` |
| `misa.X` never set | `csr_fields`, `csr_address_map`, `xtrig_masks` |
| `XTRIG_OP_MASK` not passed to the decoder | `xtrig_masks` (mask 0 build) |
| No wait behind a CSR write in MEM (the P2.4 mutant, now with a stale `frm`) | `xtrig_hazards`, `xtrig_latency`, `csr_plumbing`, `mret_redirect`, `interrupts`, `random_programs` (pipeline), formal P10 |
| `xu_stub`: response one cycle late | `xu_stub_formal` |
| `xu_stub`: latency not clamped to `L_MAX` | `xu_stub_formal` |
| `xu_stub`: kill ignored | `xu_stub_formal` |
| `xu_stub`: response dropped without `rsp_ready` | `xu_stub_formal` |

A further `xu_stub` mutant, loading the response registers on `req_valid` instead of the request handshake, is equivalent: rule C3 keeps `req_valid` low while an operation is outstanding.
