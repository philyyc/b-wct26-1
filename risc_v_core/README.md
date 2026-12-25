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
| [`alu`](rtl/alu.sv) | P2.1 | The ten RV32I operations; also forms addresses, LUI/AUIPC and link values | [`test_alu.py`](tb/test_alu.py) |
| [`branch_unit`](rtl/branch_unit.sv) | P2.1 | Branch compare, branch/JAL/JALR target, instruction-address-misaligned flag | [`test_branch_unit.py`](tb/test_branch_unit.py) |
| [`core_pipeline`](rtl/core_pipeline.sv) | P2.2 | The 5-stage pipeline on its own: pipeline registers, stage wiring, memory, trap and RVFI ports | [`test_core_pipeline.py`](tb/test_core_pipeline.py) against [`rv32_iss.py`](tb/rv32_iss.py); [`core_pipeline_formal.sv`](formal/core_pipeline_formal.sv) (P1–P8) |
| [`if_stage`](rtl/if_stage.sv) | P2.2 | Fetch PC, next-PC select (sequential, branch target, trap vector), instruction-memory request | through `core_pipeline` |
| [`id_stage`](rtl/id_stage.sv) | P2.2 | Decoder, exceptions found in ID, forwarding select, ID/EX payload | through `core_pipeline` |
| [`forward_unit`](rtl/forward_unit.sv) | P2.2 | Forwarding select for both operands, computed in ID and registered | through `core_pipeline` (formal P2) |
| [`hazard_unit`](rtl/hazard_unit.sv) | P2.2 | Load-use stall, branch flush, trap flush and next-PC priority | through `core_pipeline` (formal P1, P7) |
| [`ex_stage`](rtl/ex_stage.sv) | P2.2 | Forwarding muxes, ALU, branch unit, misaligned-target exception | through `core_pipeline` |
| [`mem_stage`](rtl/mem_stage.sv) | P2.2 | Byte lanes, misaligned-access exception, data-memory request, commit point (trap port) | through `core_pipeline` (formal P5, P6) |
| [`wb_stage`](rtl/wb_stage.sv) | P2.2 | Load alignment and extension, register-file write | through `core_pipeline` |
| [`core_rvfi`](rtl/core_rvfi.sv) | P2.2 | RVFI retirement port (`NRET = 1`), a shadow of the pipeline registers; only with `RISCV_FORMAL` | through `core_pipeline` |

`core_pipeline` is the block's top until `core_top` composes it with the CSR, trap and multi-cycle units (P2.3–P2.6). The P2.1 units are instantiated in it, so its lint and synthesis cover them.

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
| `trap_o`, `trap_cause_o`, `trap_pc_o`, `trap_tval_o` | High in the cycle an instruction with an exception is at the commit point (MEM), with `mcause`, `mepc` and `mtval` values for the trap unit (P2.5) |
| `trap_vector_i` | Next fetch address when `trap_o` is high (`mtvec`, 4-byte aligned) |
| `rvfi_*_o` | RVFI, one retirement channel, only with `RISCV_FORMAL` ([architecture spec §5.6](../doc/architecture_spec.md#56-rvfi)) |

**Timing.** One instruction per cycle without hazards. Load-use: 2 bubbles for a reader right after the load, 1 with one instruction in between (load data is not forwarded, AD10). Taken branch or jump: 2 bubbles (resolved in EX, static not-taken). Trap: 3 bubbles (taken in MEM). These are checked exactly in simulation and bounded formally (P7).

**Design decisions (confirmed 2026-12-20).**

| # | Decision | Why |
|---|---|---|
| PD1 | `core_pipeline` is a module of its own, with the stages as combinational modules and the pipeline registers in the top | The pipeline can be verified on its own, as asked; each stage is small and readable, and later tasks add units around it instead of inside it |
| PD2 | Until their tasks, M, CSR instructions, MRET and `Xtrig` raise illegal-instruction. WFI and FENCE are no-ops | Every instruction word has a defined behaviour, so random programs and the ISS can include all of them. Each task removes its class from `id_stage` |
| PD3 | The trap is a port: the pipeline reports cause, PC and `mtval` at the commit point and takes the next PC from `trap_vector_i`. `mtval` is the word for illegal instructions, the PC for EBREAK, 0 for ECALL, and the target or address for misaligned ones (as Spike does) | Keeps CSR state out of the pipeline. The trap unit (P2.5) only has to write `mepc`/`mcause`/`mtval` and drive `mtvec` |
| PD4 | The instruction memory must hold its read data while `imem_req_o` is low | A stalled ID keeps its instruction with no 33-bit hold register; BRAM read enables behave this way |
| PD5 | The forwarding select is computed in ID and registered in ID/EX | Timing rule T6 (selects of wide muxes from registers). It removes the rd/rs comparators from in front of the EX muxes; results are unchanged |
| PD6 | RVFI comes from a shadow tracker (`core_rvfi`) loaded with the pipeline's own stage enables | A normal build carries none of the RVFI state, and the pipeline registers hold only what the hardware needs |

**Timing proxy result (ECP5, `make timing`).** 83.0 MHz with seed 1 (81–84 MHz over three seeds) against the 75 MHz proxy target (AD6, proposed). About 2100 LUT4 and 710 flip-flops in the wrapper. The first version forwarded load data from WB (1-bubble load-use) and reached only 66–69 MHz: BRAM output, load alignment, forwarding mux, ALU carry chain and result mux made one path deeper than timing rule T1 allows. Load data now reaches readers only through the register file ([architecture spec AD10](../doc/architecture_spec.md#12-architecture-decisions)), and `forward_unit` forwards ALU results only.

## Decode decisions

- **FENCE** is a no-op (one hart, no caches). Its `fm`, `pred` and `succ` fields are ignored, as the ISA allows.
- **FENCE.I** is illegal: Zifencei is not in the ISA (plan D3, architecture decision AD9), which matches Spike run with `--isa=rv32im_zicsr_zfinx`.
- **SYSTEM** with `funct3 = 000` is legal only as the exact words ECALL, EBREAK, MRET and WFI.
- **CSR** instructions: the decoder reports whether the CSR is read (`csr_read`: not for CSRRW[I] with `rd = x0`) and written (`csr_write`: not for CSRRS[I]/CSRRC[I] with `rs1`/`uimm = 0`). Whether the address exists and whether a write to a read-only CSR traps is decided by the CSR unit (P2.4).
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
| `test_alu.py` | Every op on all corner pairs, every shift amount with junk upper bits, 20 000 random pairs per op, comparisons across the sign boundary |
| `test_branch_unit.py` | Every comparison on all corner pairs, 50 000 random branches/jumps/non-transfers, JALR bit-0 clearing, address wrap |
| `test_regfile_3r1w.py` | Write/read of every register, x0, same-cycle bypass on each port, 20 000 random cycles |
| `decoder_formal.sv` | For every 32-bit word and `frm`: illegal ⇒ no effect, x0 never written, one instruction class at most, `Xtrig` requests meet interface rule C4, integer xu ops well formed, compressed words illegal, result source matches class, `rs2_used` only where rs2 is a source |
| `regfile_3r1w_formal.sv` | x0 reads 0 and every register reads back its last write (with bypass), proved by induction from an arbitrary initial state |
| `test_core_pipeline.py` | Lock-step against [`rv32_iss.py`](tb/rv32_iss.py) on every RVFI field of every retirement (operand values after forwarding, results, next PC, memory accesses, traps), the trap port on every trap, the exact cycle gap between retirements (1; 3 for a reader right after a load, 2 one instruction later; 3 after a taken transfer; 4 after a trap), aligned fetch addresses, and the final data memory. Directed tests: forwarding at distances 1–3 on each operand, load-use for every load size and every consumer kind, at distances 1 and 2, with the stall cancelled by an overwrite in between, every branch condition taken and not taken, JAL/JALR, back-to-back transfers, a loop, every exception, a fixed trap vector with `rvfi_intr`. 60 random programs of 400 instructions with every instruction class, including illegal and not-yet-supported words, misaligned accesses and targets (about 22 000 retirements, 2 400 taken transfers, 1 200 traps, 200 two-bubble and 145 one-bubble load-use stalls per run) |
| `core_pipeline_formal.sv` | BMC from reset to depth 16 for any instruction stream (P1–P8): pc continuity across stalls and flushes, register values read equal the last value written (symbolic register, so forwarding and stalls for every register), fetched words reach retirement unchanged, trap port and vector, memory accesses only from committing instructions, bounded retirement gaps, aligned fetches. Cover: load-use at distances 1 and 2, taken transfer, trap, store, forwarding at distances 1 and 2 |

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
