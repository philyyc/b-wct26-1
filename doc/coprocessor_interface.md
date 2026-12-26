# Coprocessor Interface Specification

**Version:** 0.92 (draft for review; frozen at Gate G2)
**Task:** P1.2 of the [execution plan](execution_plan.md)
**Related:** [xtrig_isa_spec.md](xtrig_isa_spec.md) (what the instructions do), [architecture_spec.md](architecture_spec.md) §5 (core) and §7 (coprocessor)

This document defines the signal-level interface between the RV32IM + Zicsr + Zfinx core and the `Xtrig` coprocessor (`xtrig_top`). It covers the signals, who drives them and from where, the handshake and kill rules, the cycle-level timing, and the properties that formal and simulation check on each side.

The interface is an instance of the core's generic **execution-unit (`xu`) port** (architecture spec §5.3). The multiplier, divider and FPU inside the core use the same port. Everything here applies to them too, except where a section says it is specific to `Xtrig`.

---

## 1. Design summary

| Property | Choice | Reason |
|---|---|---|
| Coupling | Tightly coupled, in the core's EX stage. The core **blocks** in EX until the response arrives (AD1) | One operation in flight: no IDs, no reordering, no scoreboard |
| What the core sends | Operation, resolved rounding mode, and the **values** of `rs1` and `rs2` after forwarding | The coprocessor has no access to the register file, the CSRs or the instruction word, and needs none |
| What the coprocessor returns | 32-bit result and 5 exception flags | The core writes `rd` and accrues `fflags`. The coprocessor holds no architectural state (P8) |
| Decoding and legality | Done entirely in the core (AD7). The coprocessor only ever sees legal operations with a resolved rounding mode | All traps are raised in one place (ID). There is no accept/reject path across the interface |
| Handshakes | Valid/ready on request and response, with the project rules ([coding_style.md](coding_style.md#handshakes)) | Same rules and checkers as every other block |
| Cancellation | One-cycle `kill_i` | Lets the core abandon an operation to take an interrupt (AD4) |
| Timing | The coprocessor registers the request on acceptance and drives the response from registers | No combinational path through the coprocessor. The interface adds no logic depth to either side |

Compared with CORE-V-XIF (architecture spec §2), this interface keeps the valid/ready rules and the idea of a kill. It drops instruction offload with `accept`, the register channel, the commit channel, IDs and memory access, because an in-order core that blocks in EX does not need them.

## 2. Signals

### 2.1 Coprocessor port (`xtrig_top`)

Directions are seen from the coprocessor. All signals are synchronous to `clk_i`.

| Signal | Dir | Width | Meaning |
|---|---|---|---|
| `clk_i` | in | 1 | Clock, rising edge |
| `rst_i` | in | 1 | Synchronous, active-high reset ([coding_style.md](coding_style.md#clocks-and-resets)) |
| **Request channel** | | | |
| `req_valid_i` | in | 1 | The core presents an operation |
| `req_ready_o` | out | 1 | The coprocessor can accept an operation |
| `req_op_i` | in | 3 | Operation: `funct7[2:0]` of the instruction (§2.3) |
| `req_rm_i` | in | 3 | Rounding mode, already resolved: RNE `000`, RTZ `001`, RDN `010`, RUP `011` or RMM `100`. Never DYN, never reserved |
| `req_a_i` | in | 32 | Value of `x[rs1]`, a binary32 bit pattern. For `trig.atan2` this is **y** |
| `req_b_i` | in | 32 | Value of `x[rs2]`. For `trig.atan2` this is **x**. For unary operations it is `x[x0]` = 0 and must be ignored |
| **Response channel** | | | |
| `rsp_valid_o` | out | 1 | The coprocessor presents a result |
| `rsp_ready_i` | in | 1 | The core accepts the result |
| `rsp_data_o` | out | 32 | Result, binary32 bit pattern |
| `rsp_flags_o` | out | 5 | Exception flags in `fflags` order: `[4]` NV, `[3]` DZ, `[2]` OF, `[1]` UF, `[0]` NX |
| **Control** | | | |
| `kill_i` | in | 1 | Abandon any operation in progress (§4.4) |

Total: 73 inputs and 39 outputs, plus clock and reset.

### 2.2 Generic `xu` port

The core's other units use the same port with two differences:

| Item | `Xtrig` | Generic `xu` |
|---|---|---|
| `req_op_i` width | 3 | `OP_W`, per unit (the FPU needs 5) |
| Third operand `req_c_i[31:0]` (`x[rs3]`) | absent | Present only on the FPU, for `fmadd.s`, `fmsub.s`, `fnmsub.s` and `fnmadd.s` |
| `rsp_flags_o` | as above | The multiplier and divider return 0 |

`req_rm_i`'s encoding and `rsp_flags_o`'s layout come from `fp_pkg` (`fp_lib/`), which both the core and the coprocessor import. The core does not import any coprocessor package (§2.4).

### 2.3 Operation encoding

`req_op_i` carries `funct7[2:0]` unchanged. The core has already checked that `funct7[6:3] = 0000` and that the operation is implemented (ISA rules I1, I2).

| `req_op_i` | Operation | Uses `req_b_i` |
|---|---|---|
| `000` | sin | no |
| `001` | cos | no |
| `010` | tan | no |
| `011` | reserved. The core never sends it | — |
| `100` | atan | no |
| `101` | atan2 (y = `req_a_i`, x = `req_b_i`) | **yes** |
| `110` | asin | no |
| `111` | acos | no |

`xtrig_pkg` defines this as `xtrig_op_e`. Passing the `funct7` bits directly means the core needs no translation table, and a waveform shows the same value as the instruction.

### 2.4 Static configuration

There is one elaboration-time link between the two sides. No run-time configuration signal exists.

| Parameter | Owner | Consumer | Meaning |
|---|---|---|---|
| `XTRIG_OP_MASK[7:0]` | `xtrig_pkg::op_mask(TRIG_IMPL)` | Core decoder (parameter of the core top level) | Bit *n* set means `funct7 = 000_0nnn` is implemented. Bit 3 must be 0, which an elaboration-time assertion checks. `TRIG_IMPL = "NONE"` gives 0 |
| `XTRIG_L_MAX` | `xtrig_pkg` | Core formal harness, testbenches | Upper bound on the latency of any operation in this configuration (§5) |

The SoC top level (`integration/`) reads both from `xtrig_pkg` and passes them to the core as parameters. The core also sets `misa.X` when `XTRIG_OP_MASK ≠ 0`.

## 3. What the core does for each `Xtrig` instruction

The coprocessor needs only values, so the core does all instruction handling. This section is the core-side contract, and task P2.6 implements it (`core_top` exports the port as `xtrig_*`, named from the core's side; [core README](../risc_v_core/README.md#coprocessor-port-p26)).

| Stage | Core action |
|---|---|
| **ID** | Decode `custom-0`. Check ISA rules I1–I5 against `XTRIG_OP_MASK`, the `rs2` field and `rm`. An illegal instruction gets a trap marker and never issues. Resolve `rm`: DYN takes `fcsr.frm`, which is stable because CSR instructions serialise (architecture spec §5.4). Read `rs1` and `rs2` from the register file. For unary operations `rs2` is `x0`, which reads 0 and never causes a hazard. Detect hazards as for any R-type instruction: forwarding covers ALU, multi-cycle and `Xtrig` results; load data is not forwarded, so a dependent instruction right after a load stalls two cycles (architecture spec AD10) |
| **EX, issue cycle** | Select the operand values through the normal forwarding muxes (the latest values in program order). Drive them onto `req_a_i` and `req_b_i`, drive `req_op_i` and `req_rm_i`, raise `req_valid_i` (unless `kill_i`, C7), and **capture the forwarded operands into an operand-hold register** |
| **EX, waiting** | Hold IF, ID and EX. Send bubbles into MEM. Drive the request fields from the operand-hold register, because the forwarding sources in MEM and WB drain while EX waits. Keep `req_valid_i` high until the request handshake, then low. Hold `rsp_ready_i` high |
| **EX, response cycle** | On the response handshake, put `rsp_data_o` into the EX/MEM register as the instruction's result, together with `rsp_flags_o`. EX is released, and the next instruction enters EX in the following cycle. A dependent instruction gets the result through EX/MEM forwarding, with no extra stall |
| **MEM** | Pass the instruction through. It has no memory access and cannot fault |
| **WB** | Write `rd` unless it is `x0`. Set `fcsr.fflags \|= flags`, even when `rd = x0`. Increment `minstret`. Report on RVFI (§7) |

**The core never sends:** the instruction word, `rd`, the PC, `frm`, `fflags`, any ID or tag, or a hart ID. The coprocessor needs none of them. `rd` and the PC stay in the core's EX pipeline register while the operation runs.

**Operand bus sharing.** The core drives one operand bus (`a`, `b` and, for the FPU, `c`) to all units, and raises `req_valid_i` only for the unit that the decoded instruction selects. Units ignore their data inputs when `req_valid_i` is low (§4.5).

## 4. Protocol rules

The rules use **must** for both sides. A rule labelled C*n* is an obligation of the **core** and an assumption when the coprocessor is verified on its own. A rule labelled X*n* is an obligation of the **coprocessor** (or any unit) and an assumption when the core is verified against a stub.

### 4.1 Request channel

| # | Rule |
|---|---|
| C1 | Once `req_valid_i` is high, it stays high, and `req_op_i`, `req_rm_i`, `req_a_i` and `req_b_i` stay stable, until the request handshake, **unless** `kill_i` is high (§4.4) |
| C2 | `req_valid_i` does not depend combinationally on `req_ready_o` |
| C3 | `req_valid_i` is not raised while an operation is outstanding, i.e. from a request handshake until the matching response handshake or a kill |
| C4 | `req_rm_i ∈ {000 … 100}` and `req_op_i` is an implemented operation (its bit in `XTRIG_OP_MASK` is set) whenever `req_valid_i` is high |
| X1 | `req_ready_o` may depend combinationally on `req_valid_i` but on nothing else from the core, and must be low while an operation is outstanding |
| X2 | On a request handshake, the coprocessor captures everything it needs from the request into registers. After the handshake it does not depend on the request inputs again |
| X7 *(performance)* | The coprocessor should be ready (`req_ready_o = 1`) in the cycle after a response handshake or a kill, and whenever it is idle. The core works if it is not, but loses cycles |

### 4.2 Response channel

| # | Rule |
|---|---|
| X3 | `rsp_valid_o`, `rsp_data_o` and `rsp_flags_o` come directly from registers. No combinational path exists from any input to them. The earliest response is therefore one cycle after the request handshake |
| X4 | Once `rsp_valid_o` is high, it stays high and `rsp_data_o`/`rsp_flags_o` stay stable until the response handshake, **unless** `kill_i` is high |
| X5 | Exactly one response is produced for each accepted request that is not killed, and no response is produced otherwise |
| X6 | **Bounded latency:** unless a kill intervenes, `rsp_valid_o` rises within `XTRIG_L_MAX` cycles after the request handshake. Back-pressure delays only the response handshake, not `rsp_valid_o` |
| X8 | Flag invariants from the ISA spec §4.7: DZ = 0 and OF = 0 always, UF implies NX, and a NaN result is exactly `0x7FC00000` |
| C5 | `rsp_ready_i` does not depend combinationally on `rsp_valid_o` |

C5 is stricter than the general handshake rule, which allows ready to depend on valid. It keeps the stall-release path short: the core computes `rsp_ready_i` from its own state ("EX is waiting, and MEM can take an instruction"), not from the response.

### 4.3 Reset

| # | Rule |
|---|---|
| X9 | While `rst_i` is high, and in the first cycle after it, `rsp_valid_o` is low. After reset the coprocessor is idle |
| C6 | `req_valid_i` is low while `rst_i` is high |

Reset is synchronous (coding style), so a registered output only takes its reset value at the first clock edge with `rst_i` high. C6 and X9 therefore apply from the second cycle of a reset onwards: in the first cycle in which `rst_i` is high, `req_valid_i` and `rsp_valid_o` may still show the state from before the reset. The checkers (§8) encode the rules this way, and a reset may start at any cycle, including during an operation.

### 4.4 Kill

`kill_i` is a single-cycle pulse that abandons whatever the coprocessor is doing.

| # | Rule |
|---|---|
| C7 | In a cycle where `kill_i` is high, the core holds `req_valid_i` **and** `rsp_ready_i` low. No handshake can therefore happen in a kill cycle, and the operation in flight, if any, is unambiguously dropped |
| C8 | After a kill, the core may change or drop the request fields freely. C1 restarts with the next request |
| X10 | From the cycle after `kill_i` is high, the coprocessor is idle: `rsp_valid_o` is low, and no response for the killed operation ever appears |
| X11 | A kill while idle has no effect |

**When the core kills.** A kill means the instruction in EX is being flushed:

- **Exceptions** are taken at the commit point (MEM) on an *older* instruction. That instruction is in MEM only during the first EX cycle of the `Xtrig` instruction, the issue cycle. C7 then holds `req_valid_i` low, so an exception never reaches the coprocessor with an operation in flight.
- **Interrupts** (AD4) are taken on the oldest uncommitted instruction. While an `Xtrig` instruction waits in EX, MEM and WB hold only bubbles, so the `Xtrig` instruction is the oldest. The kill abandons its operation, `mepc` points to it, and it re-executes after `mret`.

So, while an operation is in flight, **interrupts are the only cause of a kill**. If AD4 is rejected at G2 (operations finish before an interrupt is taken), `kill_i` is tied to 0 at the coprocessor port. The port keeps the signal, and every rule above still holds.

### 4.5 Activity isolation (energy)

The plan measures the coprocessor's dynamic energy on its own (D16), so the interface must not make it toggle when it is not in use.

| # | Rule |
|---|---|
| X12 | Request inputs feed only the coprocessor's capture registers (which load only on a request handshake) and, for `req_ready_o`, nothing at all. No other logic in the coprocessor sees `req_*_i` |
| X13 | While idle, the coprocessor's registers do not change. Datapath registers load only when an operation is in progress |
| C9 | The shared operand bus carries the forwarded values only in the issue cycle of a multi-cycle instruction. In every other cycle it carries the operand-hold register, which changes only at issue. So the bus does not toggle with ALU instructions. This reuses the hold mux of §3, so it costs no extra logic |

With X12 and X13, an idle coprocessor's switching activity is limited to its input wiring and clock load. That makes the "op minus no-op" differential measurement of plan task P7.4 meaningful.

## 5. Latency

**Definitions.** For an operation whose request handshake happens in cycle *t*₀ and whose response handshake happens in cycle *t*₁:

- coprocessor latency L = *t*₁ − *t*₀ without back-pressure (L ≥ 1 by X3);
- EX occupancy of the instruction = L + 1 cycles (issue cycle *t*₀ through *t*₁);
- the instruction's cost compared with a single-cycle ALU instruction is L cycles of stall.

Latency may depend on the data. Special values and small arguments are answered by the front end in a few cycles. Arguments that need Payne-Hanek reduction take longer than the fast path. `XTRIG_L_MAX` bounds every case in a configuration.

| Path | Expected latency | Source |
|---|---|---|
| Special value or small argument (front-end bypass) | 2–3 cycles | Architecture spec §7.1 |
| Normal argument, fast range reduction | Engine-dependent: CORDIC ≈ (iterations ÷ `CORDIC_ITERS_PER_CYCLE`) + overheads; POLY ≈ Estrin depth × `mul_pipe` latency + overheads | P1.10 energy model fills in the numbers |
| Payne-Hanek path | Fast path + a few cycles of serial multiply | P1.4 |
| `tan`, `asin`, `acos`, POLY `atan`/`atan2` | Add the fixed-point div/sqrt helper (≈ internal width ÷ `DIVSQRT_BITS_PER_CYCLE` cycles) | P1.6, P1.7 |

## 6. Timing diagrams

Each diagram is a table: one row per signal, one column per clock cycle. A value in a column holds for that whole cycle and is sampled at the cycle's closing rising edge. **Bold** marks a handshake (valid and ready both high). "–" means don't care.

### 6.1 Single operation (L = 3)

`trig.sin a1, a0` followed by an independent `add`:

| Cycle | 0 | 1 | 2 | 3 | 4 |
|---|---|---|---|---|---|
| EX holds | sin (issue) | sin (wait) | sin (wait) | sin (done) | add |
| MEM holds | older | bubble | bubble | bubble | sin |
| `req_valid_i` | **1** | 0 | 0 | 0 | 0 |
| `req_ready_o` | **1** | 0 | 0 | 0 | 1 |
| `req_op_i`, `req_rm_i`, `req_a_i` | sin, rm, x[a0] | – | – | – | – |
| `rsp_valid_o` | 0 | 0 | 0 | **1** | 0 |
| `rsp_data_o`, `rsp_flags_o` | – | – | – | sin(x), flags | – |
| `rsp_ready_i` | – | 1 | 1 | **1** | – |

EX occupancy is 4 cycles (L + 1). In cycle 4 the result is in EX/MEM, and it reaches WB in cycle 5.

### 6.2 Dependent `Xtrig` instructions

`trig.sin a1, a0` then `trig.cos a2, a1`. The `cos` waits in ID while `sin` holds EX, then takes `a1` from EX/MEM forwarding in its issue cycle. No bubble is added beyond the `sin` latency:

| Cycle | 0 | 1 | 2 | 3 | 4 | 5 |
|---|---|---|---|---|---|---|
| ID holds | cos | cos | cos | cos | next | next |
| EX holds | sin (issue) | sin | sin | sin (done) | cos (issue) | cos |
| `req_valid_i` | **1** | 0 | 0 | 0 | **1** | 0 |
| `req_a_i` | x[a0] | – | – | – | sin result (forwarded from EX/MEM) | – |
| `rsp_valid_o` | 0 | 0 | 0 | **1** | 0 | 0 |

### 6.3 Operand hold while waiting for `req_ready_o`

X7 makes this case rare, but the core supports it. In cycle 0, `a0` is forwarded from an instruction in MEM. That instruction has left the pipeline by cycle 1, so the core drives `req_a_i` from the operand-hold register:

| Cycle | 0 | 1 | 2 |
|---|---|---|---|
| `req_valid_i` | 1 | **1** | 0 |
| `req_ready_o` | 0 | **1** | 0 |
| `req_a_i` | x[a0] (forwarded) | x[a0] (held) | – |

### 6.4 Response back-pressure

`rsp_ready_i` falls only if MEM cannot take an instruction. The BRAM-based SoC never stalls MEM, but the coprocessor must still handle it, and the testbenches exercise it:

| Cycle | 3 | 4 | 5 | 6 |
|---|---|---|---|---|
| `rsp_valid_o` | 1 | 1 | **1** | 0 |
| `rsp_data_o` | r | r | r | – |
| `rsp_ready_i` | 0 | 0 | **1** | – |

### 6.5 Interrupt during an operation

An interrupt is taken in cycle 2. The operation is abandoned, the core redirects to `mtvec`, and `trig.sin` re-executes after `mret`:

| Cycle | 0 | 1 | 2 | 3 | 4 |
|---|---|---|---|---|---|
| EX holds | sin (issue) | sin | sin (flushed) | bubble | bubble |
| IF | – | – | fetch `mtvec` | handler | handler |
| `req_valid_i` | **1** | 0 | 0 | 0 | 0 |
| `kill_i` | 0 | 0 | 1 | 0 | 0 |
| `rsp_valid_o` | 0 | 0 | 0 or 1 (dropped) | 0 | 0 |
| `rsp_ready_i` | – | 1 | 0 (C7) | – | – |
| `req_ready_o` | **1** | 0 | 0 | 1 (X7) | 1 |

### 6.6 Exception on an older instruction in the issue cycle

A load in MEM faults in the cycle when `trig.sin` would issue. The core flushes EX and holds `req_valid_i` low (C7), so the coprocessor sees nothing:

| Cycle | 0 | 1 |
|---|---|---|
| MEM holds | `lw` (misaligned → trap) | bubble |
| EX holds | sin (flushed) | bubble |
| `kill_i` | 1 | 0 |
| `req_valid_i` | 0 | 0 |

## 7. Observability for verification and debug

### 7.1 RVFI extension

When `RISCV_FORMAL` is defined, the core adds these fields to its RVFI output at WB. They support the `xu_plumb` check (architecture spec §10.3):

| Signal | Width | Meaning |
|---|---|---|
| `rvfi_xu_valid` | 1 | The retiring instruction used an `xu` unit |
| `rvfi_xu_unit` | 2 | Which unit: MUL, DIV, FPU or XTRIG |
| `rvfi_xu_op`, `rvfi_xu_rm` | `OP_W`, 3 | The request's operation and resolved rounding mode |
| `rvfi_xu_a`, `rvfi_xu_b`, `rvfi_xu_c` | 32 each | The operand values sent |
| `rvfi_xu_data`, `rvfi_xu_flags` | 32, 5 | The response received |

`xu_plumb` checks that `rvfi_xu_a/b/c` equal the standard `rvfi_rs1/rs2/rs3_rdata`, that `rvfi_rd_wdata` equals `rvfi_xu_data` (when `rd ≠ x0`), and that `fflags` changed by exactly `rvfi_xu_flags`. With `xu_stub` returning unconstrained data, this proves the core's plumbing for every `xu` instruction without modelling what the unit computes.

### 7.2 Debug probes

The port is the natural probe point for on-hardware debug (plan task P6.5). An ILA on `req_valid_i`, `req_ready_o`, `req_op_i`, `req_rm_i`, `req_a_i`, `req_b_i`, `rsp_valid_o`, `rsp_data_o`, `rsp_flags_o` and `kill_i` (111 bits) captures every operation, and each capture can be replayed against the C model.

## 8. Verification of the interface

### 8.1 Formal

One harness, `xu_port_props.sv`, encodes rules C1–C9 and X1–X13. It has a parameter `ROLE`:

| `ROLE` | Instantiated around | C rules are | X rules are |
|---|---|---|---|
| `UNIT` | `xtrig_top` (and the other units), with the engine cut out as in architecture spec §10.2 | `assume` | `assert` |
| `CORE` | The core, connected to `xu_stub` | `assert` | `assume` (the stub satisfies them by construction, and a separate `UNIT` proof of the stub confirms it) |

Liveness rule X6 is proven as a bounded property: a counter started at the request handshake must not exceed `XTRIG_L_MAX` before `rsp_valid_o` rises, unless a kill intervenes. Cover properties check that each diagram of §6 is reachable, so the proofs cannot pass vacuously.

### 8.2 Simulation

`verification/scripts/` gains a reusable cocotb component set for the `xu` port:

| Component | Role |
|---|---|
| `XuDriver` | Core-side driver: issues requests with random gaps, drives random `rsp_ready_i` back-pressure, and injects kills at random cycles (with C7 respected) |
| `XuMonitor` | Records each request/response pair and passes it to the scoreboard (the C model) |
| `XuProtocolChecker` | Checks C1–C9 and X1–X13 every cycle in simulation, the same rules the formal harness encodes |

Every unit testbench (multiplier, divider, FPU, coprocessor) uses these components. The core testbench uses the core-side counterparts with `xu_stub`.

## 9. What is deliberately not on the interface

| Not included | Why |
|---|---|
| Instruction word, `accept` | The core decodes and checks legality (AD7). The coprocessor cannot reject an instruction |
| `rd`, PC, IDs or tags | One operation in flight, so the core keeps them itself |
| `frm`, `fflags`, any CSR access | `rm` is resolved by the core. Flags are returned, and the core accrues them |
| Register-file or memory access | Every operand is a register value, read and forwarded by the core |
| Exception or error output | `Xtrig` cannot trap after issue. Its floating-point exceptions are flags |
| Commit channel | Issue is never speculative: the core issues only when the instruction is in EX and cannot be flushed except by a kill |
| Busy/idle status, clock enable | Not needed by the core. No clock gating in RTL (coding style). Idle activity is controlled by X12 and X13 |
| A third operand | No `Xtrig` operation needs one. The generic port has `req_c_i` only on the FPU |

A non-blocking core (backlog, after the MVP) would need IDs and probably a commit or kill per ID. That would be a new revision of this interface. It is not designed in now.

## 10. Revision history

| Version | Date | Change |
|---|---|---|
| 0.9 | 2026-12-13 | First draft for review (P1.2) |
| 0.91 | 2026-12-20 | §3, ID row: a load-use dependency stalls two cycles (architecture spec AD10) |
| 0.92 | 2026-12-25 | §4.3: C6 and X9 apply from the second cycle of a reset, as a synchronous reset requires (found by the P2.3 unit proofs with a reset during an operation) |
