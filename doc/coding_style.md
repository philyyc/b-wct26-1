# SystemVerilog coding style

This guide sets the rules for all RTL in the repository (task P0.3 of the [execution plan](execution_plan.md)). It has three goals:

1. **Portability.** All RTL must work in every tool in the flow, so the code keeps to a tested subset of SystemVerilog (see [Supported subset](#supported-subset)).
2. **Readability.** Anyone reading a module, a waveform or a netlist can tell what each signal is from its name.
3. **Checkability.** Lint is clean under Verilator `-Wall`, and the code is written so that cocotb, SymbiYosys and Yosys can all use the same sources.

The rules use **must** for requirements that `make lint` or review enforces, and **should** for strong defaults that can be broken with a comment explaining why. The [hello-world design](../verification/hello_world/) follows every rule and is the reference example.

## Tools the code must work in

| Tool | Version (doc/setup.md) | Role |
|---|---|---|
| Verilator | 5.055 | Lint (`make lint`) and simulation with cocotb (`make sim`) |
| Yosys + yosys-slang | 0.71+243 | Synthesis checks (`make synth`) and formal (`make formal`, through SymbiYosys) |
| sv2v | 0.0.13 | Fallback converter to Verilog-2005, for tools that cannot read SystemVerilog |
| AMD Vivado | chosen at Gate G5 | FPGA implementation. Not installed yet, so not tested. Every construct in the subset is standard IEEE 1800 and widely supported by Vivado; the subset is rechecked when Vivado is added |

## Supported subset

The subset comes from evidence, not assumption. [`verification/sv_subset/`](../verification/sv_subset/) holds one small file per construct. `make compat` runs each file through four checks:

1. Verilator lint with `-Wall`.
2. Yosys reading the file through yosys-slang, then `synth` (or `prep` for formal code) and `check -assert`.
3. sv2v conversion.
4. Yosys's own Verilog reader on sv2v's output, then the same synthesis checks as step 2.

Result with the tool versions above (2026-12-13):

| Case | Construct | Verilator | Yosys + slang | sv2v | sv2v → Yosys | Verdict |
|---|---|---|---|---|---|---|
| c01 | Package (localparam, typedef, function) imported in the module header | pass | pass | pass | pass | **Use** |
| c02 | `typedef enum logic [N:0]` FSM state, `unique case` | pass | pass | pass | pass | **Use** |
| c03 | Packed struct from a package as a port type; field assignment | pass | pass | pass | pass | **Use** |
| c04 | Typed parameters, `$clog2`, `$bits`, derived localparams | pass | pass | pass | pass | **Use** |
| c05 | Labelled generate `for` / `if`, parameterised instances | pass | pass | pass | pass | **Use** |
| c06 | Constant ROM as a `localparam` array | pass | pass | pass | pass | **Use** (preferred for ROMs) |
| c07 | ROM loaded with `$readmemh` | pass | pass | pass | pass | Allowed, see [ROMs](#roms-and-lookup-tables) |
| c08 | Automatic function with a `for` loop, called from `always_comb` | pass | pass | pass | pass | **Use** |
| c09 | Assignment patterns `'{field: …}`, `'{default: '0}`, `'0`, `'1` | pass | pass | pass | pass | **Use** |
| c10 | `inside` and `case … inside` with wildcards | pass | pass | pass | pass | **Use** |
| c11 | Signed arithmetic, size casts, `>>>` | pass | pass | pass | pass | **Use** |
| c12 | `interface` with modports | pass | pass | pass | pass | **Do not use** (policy, see below) |
| c13 | Packed `union` | pass | pass | pass | pass | Avoid (policy) |
| c14 | Multi-dimensional packed arrays, unpacked register arrays | pass | pass | pass | pass | **Use** |
| c15 | Size and typedef casts, streaming operator `{<<{…}}` | pass | pass | pass | pass | **Use** (streaming: sparingly) |
| c16 | Formal code: `` `ifdef FORMAL ``, immediate `assert`/`assume`/`cover`, `$past` | pass | pass | pass\* | pass | **Use** for all properties |
| c17 | Concurrent SVA: `assert property (@(posedge clk) a \|=> b)` | pass | **fail** | pass\* | **fail** | **Do not use** |
| c18 | Type parameter `parameter type T` | pass | pass | pass | pass | **Use** (sparingly) |

\* **sv2v deletes assertions by default**, so a proof run on sv2v output would pass with nothing checked. The suite runs sv2v with `--exclude=Assert` on formal code and fails any case whose output has no assertion left. Use the same option whenever sv2v output is used for formal work.

"pass" means the tool accepted the construct and produced a netlist that passes `check -assert`. It does not prove that two tools give the same result. Simulation against models, and formal checks, cover behaviour.

### Constructs outside the subset

| Construct | Why |
|---|---|
| Concurrent SVA (`assert property`, sequences, `\|->`, `\|=>`, `disable iff`) | Open-source Yosys front ends reject it (c17). It needs the commercial Verific parser. Write properties with immediate assertions and `$past` instead, see [Formal properties](#formal-properties) |
| `interface` and modports | All tools accept them (c12), but cocotb drives only plain ports at the top level, the formal harnesses check designs through plain ports, and plain ports keep hierarchy visible in netlists and waveforms. Use packed structs to group signals |
| Packed `union` | Accepted (c13), but rarely needed and hard to read in waveforms. Use a struct or explicit slices |
| Classes, dynamic or associative arrays, queues, `string` in RTL | Not synthesizable. Testbenches are written in Python (cocotb), so RTL never needs them |
| `#` delays, `fork`/`join`, `wait`, `force`/`release`, `initial` blocks in RTL | Simulation-only. Exceptions: `initial` in formal code (`f_past_valid`) and for `$readmemh` |
| `always_latch`, any inferred latch | Latches are not used. Verilator reports an inferred latch as `LATCH` and fails lint |
| `.*` and positional port connections | Use named connections `.port(signal)` so connections can be reviewed and searched |
| `` `define `` macros for constants | Use package `localparam`s. Macros are global and leak between files |

## Files and layout

- One module or package per file. The file is named after it: `hello_stage.sv`, `hello_pkg.sv`. Verilator checks this (`DECLFILENAME`).
- RTL files use the `.sv` extension and live in the block's `rtl/` folder (or its subfolders, e.g. `coprocessor/rtl/cordic/`).
- Every block lists its RTL in `rtl/sources.f`, in compile order with packages first. The Makefiles and the cocotb runner both read this list ([build system](build_system.md)).
- A module file starts with `` `default_nettype none `` and ends with `` `default_nettype wire ``. The first catches undeclared nets. The second restores the default, so files compiled afterwards are not affected. Packages do not need either.
- Every file starts with a comment that says what the unit does, its interface rules (handshake, latency, reset behaviour) and the meaning of each parameter.

## Naming

| Item | Convention | Example |
|---|---|---|
| Module, package, file | `lower_snake_case` | `trig_frontend`, `fpu_pkg` |
| Package | suffix `_pkg` | `hello_pkg` |
| Signal, variable, function | `lower_snake_case` | `mant_shifted`, `even_parity()` |
| Input / output port | suffix `_i` / `_o` | `in_valid_i`, `out_payload_o` |
| Register output / next value | suffix `_q` / `_d` | `state_q`, `state_d` |
| Active-low signal | suffix `_n` (port: `_ni`, `_no`) | `rst_ni` (not used: resets are active high) |
| Parameter, localparam | `UPPER_SNAKE_CASE` | `DATA_W`, `TRIG_IMPL`, `CORDIC_ITERS_PER_CYCLE` |
| Type | suffix `_t`; enum types `_e` | `payload_t`, `state_e` |
| Enum value | `UPPER_SNAKE_CASE` | `IDLE`, `RUN` |
| Instance | prefix `u_` | `u_dut`, `u_cordic` |
| Generate block | prefix `g_` | `g_lane`, `g_inv` |
| Formal-only signal | prefix `f_` | `f_past_valid`, `f_count` |
| Clock / reset | `clk_i` / `rst_i` | |

Width parameters end in `_W` (`DATA_W`), depths in `_DEPTH`, counts in `NUM_` (`POLY_NUM_MULT` follows the plan's existing name).

## Clocks and resets

- One clock domain (assumption A2 in the plan). Every flip-flop is clocked by `clk_i` on the rising edge, in an `always_ff @(posedge clk_i)` block.
- **Reset is synchronous and active high**, named `rst_i`. Xilinx FPGAs, the likely target, recommend synchronous active-high resets: they map onto flip-flop set/reset pins without extra logic and do not constrain timing. Synchronous resets are also simple to model in formal.
- **Reset only control state** (valid bits, FSM state, counters, CSRs). Datapath registers are not reset and are loaded only when their data is consumed. This saves routing and logic on wide datapaths. The rule is safe because a valid bit always guards the data: no output depends on an unreset register unless its valid bit is set. [`hello_stage.sv`](../verification/hello_world/rtl/hello_stage.sv) shows the split.
- No clock gating, generated clocks or asynchronous logic in RTL. Use enables.

## Sequential and combinational logic

- Sequential logic uses `always_ff` with non-blocking assignments (`<=`) only.
- Combinational logic uses `assign` for simple expressions, and `always_comb` with blocking assignments (`=`) for anything else. `always @*` is not used.
- In `always_comb`, give every output a default value at the top so no path infers a latch:
  ```systemverilog
  always_comb begin
    state_d = state_q;
    unique case (state_q)
      IDLE:    if (go_i) state_d = RUN;
      RUN:     state_d = DONE;
      default: state_d = IDLE;
    endcase
  end
  ```
- `case` statements use `unique case` with a `default` branch. Use `priority`, or an `if` chain, only when the order of the conditions matters.
- A signal is assigned in one block only (Verilator `MULTIDRIVEN`).
- Every `if`, `else`, `for` and `case` branch with more than one statement uses `begin … end`. Branches with one statement may leave it out.

## Widths, arithmetic and literals

- Literals are sized (`4'd9`, `8'hA5`) except the fills `'0`, `'1` and `'{default: '0}`.
- Width changes are explicit: use size casts `N'(x)`, typedef casts `half_t'(x)`, concatenation or slicing. Implicit extension or truncation fails lint (Verilator `WIDTHEXPAND`, `WIDTHTRUNC`).
- Signed arithmetic declares the signals `signed`, or uses `$signed()`/`$unsigned()`. Never rely on mixed signed/unsigned expressions: SystemVerilog then treats the whole expression as unsigned.
- Use `$clog2` and `$bits` instead of hard-coded widths.
- Fixed-point signals name their format in a comment at the declaration, e.g. `// Q2.30, signed`.

## Packages, parameters and types

- Constants, types and small helper functions shared by more than one module go in a package. Import it in the module header (`import hello_pkg::*;` before the port list), not at file scope.
- Parameters are typed: `parameter int unsigned DEPTH = 16`, `parameter bit INVERT = 1'b1`. Strings select implementations only where the plan says so (`TRIG_IMPL = "CORDIC"`).
- Packed structs group related signals, including at ports (c03). cocotb sees a packed struct port as one vector, with the first field in the most significant bits.
- Type parameters (c18) are allowed for generic blocks such as FIFOs. Prefer a width parameter where it is enough.

## Handshakes

All block-to-block streams, including the core-to-coprocessor interface (decision D6), use valid/ready handshakes:

1. A transfer happens on a rising clock edge where `valid` and `ready` are both high.
2. Once a source raises `valid`, it keeps `valid` high and its data stable until the transfer.
3. `valid` must not depend combinationally on `ready`. `ready` may depend on `valid`.
4. Sinks may hold `ready` high or low whenever they like.

These are the same rules as AMBA AXI. They are checked formally in [`hello_stage_formal.sv`](../verification/hello_world/formal/hello_stage_formal.sv) (property P2) and in simulation by the hello-world testbench. New blocks reuse those checks.

## ROMs and lookup tables

- Prefer constant tables as `localparam` arrays (c06), generated by the Python models (e.g. `coprocessor/model/`) into a package such as `cordic_rom_pkg.sv` and committed to the repository. The generated file starts with a comment naming the script that wrote it and saying not to edit it by hand. Every tool reads it the same way, and a review shows the values.
- `$readmemh` (c07) is allowed when a table is too large for a source file. Its path is relative to each tool's working directory, which differs between Verilator, Yosys and Vivado, so pass the path in as a parameter from the build scripts.

## Formal properties

- Write properties in a separate harness `formal/<module>_formal.sv`, which instantiates the design and checks it through its ports. Internal invariants that need internal signals may go inside the RTL under `` `ifdef FORMAL ``.
- Use **immediate** assertions only: `assert`, `assume` and `cover` inside `always_comb` or `always @(posedge clk_i)`, with `$past()` for earlier cycles. Concurrent SVA is outside the subset (c17).
- Guard `$past()` with a register that is low only in the first cycle. Write it exactly like this. Verilator rejects the alternatives (`PROCASSINIT` for a declaration initialiser, `MULTIDRIVEN` for `always_ff` plus `initial`):
  ```systemverilog
  logic f_past_valid;
  initial f_past_valid = 1'b0;
  always @(posedge clk_i) f_past_valid <= 1'b1;   // plain always, not always_ff
  ```
- Assume reset in the first cycle (`if (!f_past_valid) assume (rst_i);`), and assume only what the environment really guarantees (e.g. the input handshake rules).
- For a symbolic constant (for example "an arbitrary register" in a register-file proof), make it a harness input and assume it never changes: `if (f_past_valid) assume (f_sel == $past(f_sel));`. Do not use `(* anyconst *)` or `$anyconst`: yosys-slang accepts the attribute silently but does not hold the value constant, and rejects the function (tool issue [TI1](../verification/tool_issues/README.md#ti1-yosys-slang-does-not-support-symbolic-constants-anyconst), with reproducers). [`regfile_3r1w_formal.sv`](../risc_v_core/formal/regfile_3r1w_formal.sv) shows the pattern.
- Every proof job also has a `cover` task that reaches the interesting cases, so a proof cannot pass vacuously because its assumptions rule everything out.
- Check that a new property can fail: introduce a bug by hand, and see the proof fail. The [hello-world README](../verification/hello_world/README.md#mutation-checks) records such checks.
- Name each property in a comment (P1, P2, …) and list them in the harness header.

## Lint

- `make lint` runs Verilator with `-Wall` on each block's RTL, and on its formal harness with `-DFORMAL`. **Any warning fails the build.**
- Fix the code rather than waive a warning. A waiver that cannot be avoided goes in [`mk/verilator_lint.vlt`](../mk/verilator_lint.vlt), scoped to one file (and signal or line where possible), with a comment that says why. Inline `/* verilator lint_off RULE */ … /* verilator lint_on RULE */` around a single line is acceptable when the reason is local to that line, again with a comment.
- **Packages:** every module that imports a package uses only some of its constants, and Verilator reports the rest as `UNUSEDPARAM` in each importer. Each package file therefore gets one `UNUSEDPARAM` waiver in `mk/verilator_lint.vlt`, scoped to that file (as for `core_pkg.sv`). It covers package constants only: unused signals and module parameters are still reported. Add the waiver together with the package (confirmed 2026-12-20).
- Verible (`verible-verilog-lint`, `verible-verilog-format`) is optional in the plan and not installed. If it is added later, its rule configuration goes in `mk/` and the formatting rules below are encoded there.

## Formatting

- Indent with 2 spaces. No tabs.
- Lines are at most 100 characters.
- One declaration per line. Port lists put one port per line, grouped by interface with a comment heading, as in `hello_stage.sv`.
- Align port directions, types and names in columns where it helps reading.
- `begin` stays on the line of its `if`, `else`, `always_ff` or `for`. `end` is on its own line, followed by `else` on the same line where there is one.
- Named port connections, one per line, for instances with more than two ports.

## Testbenches

Testbenches are cocotb tests written in Python ([build system](build_system.md#simulation)):

- One `tb/test_<module>.py` per design under test, with a pytest entry point `test_<module>()` that calls `cocotb_flow.run_cocotb()`.
- cocotb test functions describe what they check (`random_backpressure`, not `test2`) and start with a docstring.
- Sample handshake signals in the `ReadOnly()` phase before the clock edge, and drive inputs after the edge.
- Random tests use `random.Random(cocotb.RANDOM_SEED)`, so a failing run can be repeated with `COCOTB_RANDOM_SEED`.
- Check results against an independent reference model, never against a copy of the RTL's own logic.
