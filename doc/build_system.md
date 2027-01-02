# Build system and CI

This page describes how the repository is built and checked: the `make` targets, the conventions each block follows, and the continuous-integration workflow (tasks P0.2 and P0.4 of the [execution plan](execution_plan.md)). Installing the tools is covered in [setup.md](setup.md), and the rules for the RTL itself in [coding_style.md](coding_style.md).

## Quick start

From the repository root, in a terminal where the tools are on `PATH` (a new terminal after [setup](setup.md)):

```sh
make check-env   # list the tools found, with their versions
make all         # model, lint, sim, formal, synth: the checks CI runs
make sw-run      # build the bare-metal programs and run them on Spike
make help        # every target
```

The Makefiles put the repository's `.venv` first on `PATH` themselves, so `make` works without activating the venv first. They work with the GNU make 3.81 that macOS ships as `/usr/bin/make`, and with newer versions.

## Targets

| Target | What it runs | Output (per block) |
|---|---|---|
| `make model` | Builds the C bit-accurate model's library, then runs pytest on the models in [`coprocessor/model/`](../coprocessor/model/README.md) (golden reference, conformance checker, C model against mpmath). No simulator needed. The exhaustive accuracy sweeps are run separately (`coprocessor/model/c/run_sweeps.sh`, hours) | `coprocessor/build/model/junit.xml`, `libxtrig.so` |
| `make lint` | Verilator `--lint-only -Wall` on each block's RTL, then on its formal harness with `-DFORMAL`. Any warning fails | none |
| `make sim` | Each block's cocotb tests on Verilator, through pytest | `build/sim/<top>/` (Verilator build, `results.xml`, `dump.vcd` with `WAVES=1`), `build/sim/junit.xml` |
| `make formal` | Each block's SymbiYosys jobs (`formal/*.sby`) | `build/formal/<job>_<task>/` (logs, counterexample and cover traces) |
| `make synth` | Yosys generic synthesis of each block's top through yosys-slang, with `check -assert` | `build/synth/<top>_stat.txt` (cell counts), `build/synth/<top>.log` |
| `make timing` | ECP5 timing proxy (architecture spec §9): Yosys `synth_ecp5` and `nextpnr-ecp5` out of context on each block's timing wrappers, then [`mk/timing_report.py`](../mk/timing_report.py) prints Fmax, logic used and the critical path, and fails if Fmax is below `TIMING_MHZ` (75 by default). Run in CI; not part of `make all` | `build/timing/<top>_report.json`, `<top>.pnr.log`, `<top>.synth.log` |
| `make all` | `model lint sim formal synth` | |
| `make sw` | Builds each program in `software/tests/<name>/` for Spike | `software/build/<name>.elf`, `<name>.dump` (disassembly) |
| `make sw-run` | `sw`, then runs each program on Spike. A non-zero exit status fails | |
| `make fpga` | FPGA build. No board is chosen until Gate G5, so it prints a notice and succeeds | |
| `make compat` | The SystemVerilog subset suite through Verilator, yosys-slang and sv2v ([coding_style.md](coding_style.md#supported-subset)), then the reproducers of known tool issues ([`verification/tool_issues/`](../verification/tool_issues/README.md)) | `verification/sv_subset/build/` (one log per case and tool), `verification/tool_issues/build/` |
| `make check-env` | Lists tool versions. Fails if a tool needed by `make all` is missing | |
| `make clean` | Deletes every `build/` folder | |

`lint`, `sim`, `formal` and `synth` visit the HDL blocks in the order of `HDL_DIRS` in the top-level [`Makefile`](../Makefile), and stop at the first failure. A block with no RTL, tests or proofs yet prints `skipped` and succeeds. To work on one block only:

```sh
make -C verification/hello_world sim
make -C coprocessor lint
```

Every file a build writes goes to a `build/` folder inside the block, which git ignores. The source tree is never written to.

## Repository conventions

```
Makefile                 top level: runs a target in every block
mk/
  config.mk              tool names, flags, venv PATH; included by every Makefile
  hdl.mk                 lint/sim/formal/synth rules shared by every HDL block
  verilator_lint.vlt     project-wide Verilator lint waivers (none yet)
  check_env.sh           tool version report (make check-env)
pytest.ini               lets every test import verification/scripts/ and coprocessor/model/
verification/scripts/
  cocotb_flow.py         shared cocotb runner used by every testbench
  xu_port.py             xu port protocol checker, driver and stub unit (P2.3)
<block>/                 fp_lib, risc_v_core, coprocessor, integration, verification/hello_world
  Makefile               sets BLOCK, TOP (or TOPS), FORMAL_TOP(S), FORMAL_SRCS, and optionally
                         FORMAL_DEFINES, TIMING_TOPS, TIMING_SRCS; includes mk/hdl.mk
  rtl/sources.f          RTL files in compile order, packages first
  rtl/*.sv
  tb/test_<module>.py    cocotb tests and their pytest entry point
  formal/<module>.sby    SymbiYosys job
  formal/<module>_formal.sv
  timing/<top>_timing.sv timing wrapper with registered inputs and outputs (make timing)
  build/                 generated, ignored by git
```

The block Makefile names its tops:

```make
BLOCK       := hello_world                   # name used in messages
TOP         := hello_stage                   # lint and synthesis top
FORMAL_TOP  := hello_stage_formal            # formal harness, linted with -DFORMAL
FORMAL_SRCS := formal/hello_stage_formal.sv

include ../../mk/hdl.mk
```

A block whose units are not yet instantiated under one top sets `TOPS` (and `FORMAL_TOPS`) to a list instead. Each module is then linted and synthesised on its own, with a cell report per module (convention confirmed 2026-12-20). [`risc_v_core/Makefile`](../risc_v_core/Makefile) used it for the P2.1 units; from P2.2 it lists the pipeline and the RVFI tracker, which is only instantiated with `RISCV_FORMAL`:

```make
TOP            := core_pipeline
TOPS           := core_pipeline core_rvfi
FORMAL_TOPS    := decoder_formal regfile_3r1w_formal core_pipeline_formal
FORMAL_DEFINES := -DRISCV_FORMAL         # harness lint also covers the RVFI wiring
TIMING_TOPS    := core_pipeline_timing
TIMING_SRCS    := timing/core_pipeline_timing.sv
```

A timing wrapper registers every input and output of the design, so each measured path starts and ends at a flip-flop as it would in the SoC (memory outputs come from BRAM registers). The target is set by `TIMING_MHZ`, the device by `TIMING_DEVICE` and `TIMING_PACKAGE`, and the placement seed by `TIMING_SEED`, all in `mk/config.mk`.

`rtl/sources.f` is the single list of RTL files. `mk/hdl.mk` reads it for lint and synthesis, and `cocotb_flow.py` reads it for simulation. Lines starting with `//` are comments. Paths are relative to the block folder. A block that uses another block's module at source level lists that file with a relative path (`risc_v_core` lists `../fp_lib/rtl/mul_pipe.sv`); the owning block keeps it in its own list and tests it there. The one exception is a SymbiYosys job: its `[files]` section must list the same files again, because SymbiYosys copies them into its work folder. Each `.sby` file says so in its header.

### Adding RTL to a block

1. Write the RTL in `rtl/`, following [coding_style.md](coding_style.md).
2. List the files in `rtl/sources.f`, packages first.
3. Set `TOP` in the block's Makefile (the placeholder names `fp_lib_top`, `core_top`, `trig_coproc` and `soc_top` can change).
4. Add `tb/test_<module>.py` with cocotb tests and a pytest entry point (copy the pattern from [`test_hello_stage.py`](../verification/hello_world/tb/test_hello_stage.py)).
5. Add a formal harness and `.sby` job where the block has protocol or invariant properties, and set `FORMAL_TOP` and `FORMAL_SRCS`.
6. Run `make -C <block> lint sim formal synth`.

### Adding a block

Create the folder with the layout above, write a Makefile that sets `BLOCK` and `TOP` and includes `mk/hdl.mk`, and add the folder to `HDL_DIRS` in the top-level Makefile.

## Simulation

`make sim` runs `python -m pytest` in each block's `tb/`. Each `test_<module>.py` holds the cocotb tests (async functions run inside the simulator) and one pytest function, `test_<module>()`, which calls `cocotb_flow.run_cocotb()`. The helper:

- reads `rtl/sources.f`;
- builds with Verilator into `build/sim/<top>/`, passing `--assert -Wno-fatal` (warnings are already enforced by `make lint`);
- runs the tests with the build folder as the working directory, so waves and results never land in the source tree;
- fails the pytest test if any cocotb test fails.

Options, set in the environment:

| Variable | Effect |
|---|---|
| `WAVES=1` | Records `build/sim/<top>/dump.vcd` |
| `COCOTB_TEST_FILTER=<regex>` | Runs only the matching cocotb tests, e.g. `COCOTB_TEST_FILTER=random_backpressure` |
| `COCOTB_RANDOM_SEED=<n>` | Repeats a run. cocotb prints the seed at the start of every log and in every failure message |
| `PYTEST_FLAGS=-s` | Shows cocotb's log as it runs (pytest captures it by default and shows it only on failure) |

Example: `COCOTB_TEST_FILTER=random_backpressure WAVES=1 make -C verification/hello_world sim`.

Parameterised designs pass `parameters={...}` and a distinct `build_name` to `run_cocotb()`, so each configuration builds in its own folder. Use `@pytest.mark.parametrize` to sweep configurations such as `TRIG_IMPL`. A configuration that needs only some of the module's tests passes their names as `testcase=`. A test-only wrapper (a toplevel that connects the design to a model, such as `risc_v_core/tb/core_top_xu_tb.sv`) is passed as `extra_sources=[...]`.

## Formal

`make formal` runs every `formal/*.sby` job from the block's `formal/` folder (SymbiYosys resolves `[files]` paths against the current directory). Work folders go to `build/formal/<job>_<task>/`. A failing proof leaves a counterexample in `engine_0/trace.vcd` (base case) or `engine_0/trace_induct.vcd` (induction step; the failing state may be unreachable, which usually means a missing invariant assertion). A `cover` task leaves one trace per cover statement reached.

Jobs read the design through yosys-slang:

```
[script]
read_slang -D FORMAL <files> --top <harness>
prep -top <harness>
```

The engine is `smtbmc yices`. z3, Boolector and Bitwuzla are also installed for jobs where yices is slow.

## Synthesis

`make synth` is a portability and sanity check, not an FPGA implementation. It reads the RTL through yosys-slang, runs Yosys's technology-independent `synth`, and fails if `check -assert` finds a problem: multiple drivers, combinational loops, undriven signals or similar. The cell report in `build/synth/<top>_stat.txt` is a quick size indicator. FPGA resource and timing numbers come from the vendor flow after Gate G5.

## Software

`software/Makefile` builds every `software/tests/<name>/` folder holding a `main.c` into one ELF, using:

- `riscv32-unknown-elf-gcc -march=rv32im_zicsr_zfinx -mabi=ilp32 -O2 -ffreestanding`, with `-Wall -Wextra -Werror`;
- [`lib/spike/crt0.S`](../software/lib/spike/crt0.S) (stack, `.bss` clearing, call `main`, report the exit status through Spike's `tohost`) and [`lib/spike/link.ld`](../software/lib/spike/link.ld) (256 KiB at `0x80000000`);
- `-nostdlib` with `-lgcc`. The test programs do not use newlib.

`make sw-run` runs each program with `spike --isa=rv32im_zicsr_zfinx`. The program's return value from `main` becomes Spike's exit status, and anything but 0 fails the target. [`tests/zfinx_smoke`](../software/tests/zfinx_smoke/main.c) checks FP32 add, multiply, divide, fused multiply-add, conversion and comparison on integer registers.

`MARCH`, `MABI`, `SPIKE_ISA` and `RISCV_PREFIX` can be overridden, e.g. `make sw MARCH=rv32im_zicsr` for the integer-only library. The SoC's own crt0, linker script and drivers (Phase 5) will sit beside `lib/spike/`.

## CI

[`.github/workflows/ci.yml`](../.github/workflows/ci.yml) runs on every push and pull request, and can be started by hand (`workflow_dispatch`). One job on `ubuntu-24.04`:

| Step | Detail |
|---|---|
| Tools | OSS CAD Suite `2026-12-13` (Linux x64), cached between runs by `actions/cache`, and sv2v `v0.0.13`. The same versions as [setup.md](setup.md) |
| Python | Python 3.12 from `actions/setup-python`, then `.venv` from `requirements.txt`, the same layout as a local checkout |
| Checks | `make check-env`, `make model`, `make lint`, `make sim`, `make formal`, `make synth`, `make timing` |
| Report | `make compat`. Its tables (subset and tool issues) are added to the run's summary page |
| Artifacts | model, cocotb and JUnit results, formal logs and traces, synthesis and timing reports and compatibility logs, kept for 14 days, uploaded even when a step fails |

Runs of the same branch cancel older ones still in progress. The job has read-only access to the repository.

Not in CI yet:

- **`make sw-run`.** It needs RISC-V GCC with Zfinx libraries, and Spike. Ubuntu's packaged cross-compiler does not ship Zfinx libraries, and building the toolchain takes about an hour. Adding them means building once and caching the result, or publishing a toolchain container. This is worth doing when the software becomes part of the regression (Phase 5).
- **Linux GDB, Sollya, SoftFloat.** Not needed by any CI check yet.

To change a tool version, update it in `doc/setup.md`, `~/tools/env.sh` on each machine, and the `env:` block of the workflow, together. The cache key includes the OSS CAD Suite date, so a new date downloads the new release.

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `verilator_includer` fails with `PYTHONPATH points to a site-packages dir for Python 3.12 but you are running Python 3.x` | Another `python3` came first on `PATH`. The Makefiles prevent this when `.venv` exists. When running `pytest` directly, activate the venv first |
| Spike: `Failed to run dtc` | Homebrew's `bin` is not on `PATH`. Open a new terminal so `~/.zprofile` runs |
| SymbiYosys: `FileNotFoundError` for a source file | A path in the `.sby` `[files]` section is wrong. Paths are relative to the block's `formal/` folder |
| A proof passes but should not | Check that its `cover` task reaches the interesting states, and that sv2v (if used) was run with `--exclude=Assert` |
| `make` reports a missing tool | Run `make check-env`, and see [setup.md](setup.md) |
