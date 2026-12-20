# Tool issues

A record of tool behaviour that differs from what the project relies on, with a runnable reproducer for each issue and the workaround in use. [`run_tool_issues.sh`](run_tool_issues.sh) reruns every reproducer, and `make compat` (and so CI) reports the results after the SystemVerilog subset table:

```sh
make compat                                          # from the repository root
verification/tool_issues/run_tool_issues.sh          # these checks only; logs in tool_issues/build/
```

Each reproducer is a small SymbiYosys BMC check that should pass. It runs through yosys-slang, the project's formal front end ([build_system.md](../../doc/build_system.md#formal)), and through Yosys's built-in reader as a control. Rerun the checks whenever a tool version changes ([setup.md](../../doc/setup.md)). When a reproducer starts to pass with slang, mark the issue fixed here, with the version, and decide whether to keep the workaround.

## Issue log

| # | Tool | Versions | Found | Status | Workaround |
|---|---|---|---|---|---|
| TI1 | yosys-slang | Yosys 0.71+243, OSS CAD Suite 2026-12-13 | 2026-12-20, P2.1 | Open | Free input with `assume (x == $past(x))` |

### TI1: yosys-slang does not support symbolic constants (`anyconst`)

**Found** while writing the register-file proof for P2.1 ([`regfile_3r1w_formal.sv`](../../risc_v_core/formal/regfile_3r1w_formal.sv)). The proof watches one arbitrary register, chosen by a symbolic constant `f_addr`. With `(* anyconst *) reg_addr_t f_addr;` the base case failed at once: in the counterexample the observed register was not the one the assertions referred to.

**Behaviour**

| Construct | Yosys + slang | Yosys built-in reader |
|---|---|---|
| `(* anyconst *) logic [3:0] f_k;` | Accepted **without a warning**, but the value is **not held constant**: it can change every cycle, like an unconstrained input | Constant for the whole trace, as intended |
| `assign f_k = $anyconst;` | Rejected: `unknown system name '$anyconst'` | Constant for the whole trace |

The attribute case is the dangerous one. Nothing reports the problem: a property that needs the constant either fails for a spurious reason (as here) or, worse, holds or is covered for the wrong reason. `(* anyseq *)` and `$anyseq` were not tested, and are not used in the project.

**Reproducers** in [`cases/`](cases/):

| Case | Checks | slang result while open |
|---|---|---|
| [`ti1_anyconst_attr.sv`](cases/ti1_anyconst_attr.sv) | An `(* anyconst *)` signal equals its value in the previous cycle | FAIL |
| [`ti1_anyconst_func.sv`](cases/ti1_anyconst_func.sv) | The same, declared with `$anyconst` | ERROR (elaboration) |
| [`ti1_assume_past.sv`](cases/ti1_assume_past.sv) | The workaround below | PASS |

**Workaround.** Make the symbolic constant an input of the formal harness, and assume it never changes:

```systemverilog
input logic [4:0] f_addr,   // harness port: chosen freely by the solver
...
always @(posedge clk_i) begin
  if (f_past_valid) assume (f_addr == $past(f_addr));
end
```

This uses only the immediate assertions and `$past` of the supported subset, so it works the same with every front end. [coding_style.md](../../doc/coding_style.md#formal-properties) makes it the project rule, and `regfile_3r1w_formal.sv` uses it.
