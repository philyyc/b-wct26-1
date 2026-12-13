# hello_world

A small design that runs the whole HDL flow end to end: lint, cocotb simulation, a SymbiYosys proof and Yosys synthesis (task P0.5 of the [execution plan](../../doc/execution_plan.md)). It stays in the repository as a regression test for the flow, and as the reference example for [coding_style.md](../../doc/coding_style.md) and [build_system.md](../../doc/build_system.md).

## Design

`hello_stage` is a one-entry valid/ready pipeline stage that appends an even-parity bit to each 8-bit word.

| File | Contents |
|---|---|
| [`rtl/hello_pkg.sv`](rtl/hello_pkg.sv) | `DATA_W`, `data_t`, the packed struct `payload_t` (`{data, parity}`) and the function `even_parity()` |
| [`rtl/hello_stage.sv`](rtl/hello_stage.sv) | The stage. It imports the package in its header and uses `payload_t` as a port type |
| [`rtl/sources.f`](rtl/sources.f) | Compile order |
| [`tb/test_hello_stage.py`](tb/test_hello_stage.py) | cocotb tests and the pytest entry point |
| [`formal/hello_stage_formal.sv`](formal/hello_stage_formal.sv) | Formal harness: assumptions, reference model, assertions, covers |
| [`formal/hello_stage.sby`](formal/hello_stage.sby) | SymbiYosys job with `prove` and `cover` tasks |

The stage accepts a word when it is empty or when its current word leaves in the same cycle (`in_ready = !valid || out_ready`), so it sustains one word per cycle. Only the valid bit is reset; the payload register loads only on a transfer.

## Running

```sh
make -C verification/hello_world lint sim formal synth   # this block only
make lint sim formal synth                               # every block, from the repository root
```

## What is checked

**Lint.** Verilator `-Wall` on the RTL, and on the RTL plus harness with `-DFORMAL`. No warnings.

**Simulation** (three cocotb tests):

| Test | Checks |
|---|---|
| `full_throughput` | All 256 data values pass in order with correct parity, at one word per cycle (257 cycles including the one-cycle latency) |
| `random_backpressure` | 1,200 random words under four valid/ready probability mixes (0.9/0.3, 0.3/0.9, 0.6/0.6, 1.0/0.1). Every word arrives once, in order, with correct parity. A stalled output keeps `valid` high and its payload stable |
| `reset_clears_output` | Reset discards a word held in the stage, and `out_valid` goes low |

**Formal** (`hello_stage.sby`), proved by k-induction at depth 4:

| Property | Statement |
|---|---|
| P1 | `out_valid` is low in the cycle after reset |
| P2 | A stalled output (`valid && !ready`) keeps `valid` high and its payload stable in the next cycle |
| P3 | The parity bit of a valid output is correct |
| P4 | No word is lost, duplicated or invented: the number of words inside the stage equals `out_valid` |
| P5 | The word at the output is the last word accepted |

The `cover` task reaches C1 (a word enters while another leaves, i.e. full throughput) at step 2, and C2 (a stalled output released) at step 4. This shows that the assumptions do not rule out the interesting behaviour.

**Synthesis.** Yosys generic synthesis through yosys-slang gives 19 cells: 9 enable flip-flops for the payload (8 data bits and parity), 1 flip-flop with synchronous reset for `valid`, 7 XOR/XNOR gates for the parity tree and 2 gates for the handshake.

## Mutation checks

To show that the tests and proofs can fail, four bugs were put into copies of `hello_stage.sv` by hand, and both the simulation and the formal job were run against each copy. Each bug was caught by both (2026-12-13):

| Mutation | Formal `prove` | Formal `cover` | Failing cocotb tests |
|---|---|---|---|
| `in_ready_o = !valid_q` (stage never drains while full) | FAIL | FAIL (C1 unreachable) | `full_throughput`, `random_backpressure` |
| Payload register loads every cycle, not only on a transfer | FAIL | pass | `random_backpressure` |
| `valid_q <= in_valid_i` without the `in_ready_o` enable (drops a stalled word) | FAIL | pass | `random_backpressure` |
| Parity bit inverted | FAIL | pass | all three |

Repeat this kind of check whenever a new property or test is written.
