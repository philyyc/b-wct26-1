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

Until the pipeline top `core_top` exists (P2.2), the Makefile lints and synthesises each unit as its own top (`TOPS`, [build_system.md](../doc/build_system.md#repository-conventions)).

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
make -C risc_v_core lint sim formal synth
COCOTB_TEST_FILTER=xtrig_exhaustive make -C risc_v_core sim   # one test
```

| Check | Coverage |
|---|---|
| `test_decoder.py`, run for `XTRIG_OP_MASK` = all ops, none, and no asin/acos | Every instruction with 2000 random encodings each; rd/rs1 = x0 cases; 37 known-illegal encodings; 170 000 random words (uniform, and per major opcode with defined `funct7` values favoured); all 16 384 combinations of `Xtrig` `funct7` × `rm` × `frm` × (`rs2` = 0 or not) |
| `test_alu.py` | Every op on all corner pairs, every shift amount with junk upper bits, 20 000 random pairs per op, comparisons across the sign boundary |
| `test_branch_unit.py` | Every comparison on all corner pairs, 50 000 random branches/jumps/non-transfers, JALR bit-0 clearing, address wrap |
| `test_regfile_3r1w.py` | Write/read of every register, x0, same-cycle bypass on each port, 20 000 random cycles |
| `decoder_formal.sv` | For every 32-bit word and `frm`: illegal ⇒ no effect, x0 never written, one instruction class at most, `Xtrig` requests meet interface rule C4, integer xu ops well formed, compressed words illegal, result source matches class, `rs2_used` only where rs2 is a source |
| `regfile_3r1w_formal.sv` | x0 reads 0 and every register reads back its last write (with bypass), proved by induction from an arbitrary initial state |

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
