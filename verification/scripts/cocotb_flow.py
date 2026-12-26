"""Shared helper that builds and runs cocotb tests on Verilator.

Every tb/test_*.py file has a pytest entry point that calls run_cocotb(). It
keeps the build settings for all blocks in one place:

- RTL sources come from the block's rtl/sources.f, the same list the Makefile uses.
- Builds go to <block>/build/sim/<build_name>/.
- WAVES=1 in the environment records <build folder>/dump.vcd (handled by cocotb's runner).
- COCOTB_TEST_FILTER=<regex> runs only matching tests; COCOTB_RANDOM_SEED=<n> repeats a run.
- SIM selects the simulator; only Verilator is supported for now.

Run through `make sim` (or `pytest` inside tb/ with the venv active).
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Mapping, Sequence

from cocotb_tools.runner import get_runner


def rtl_sources(block_dir: Path, filelist: str = "rtl/sources.f") -> list[Path]:
    """Return the block's RTL files in compile order, read from its file list.

    Lines starting with // and blank lines are ignored. Paths are relative to
    the block directory.
    """
    sources = []
    for line in (block_dir / filelist).read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("//"):
            sources.append(block_dir / line)
    return sources


def run_cocotb(
    block_dir: Path,
    toplevel: str,
    test_module: str,
    *,
    parameters: Mapping[str, object] | None = None,
    defines: Mapping[str, object] | None = None,
    extra_sources: Sequence[Path] = (),
    build_name: str | None = None,
    testcase: str | Sequence[str] | None = None,
) -> None:
    """Build `toplevel` with Verilator and run the cocotb tests in `test_module`.

    Under pytest, a failing cocotb test makes this call fail the pytest test.

    Args:
        block_dir: the block directory, containing rtl/sources.f and tb/.
        toplevel: HDL top-level module to simulate.
        test_module: Python module (in tb/) holding the cocotb tests.
        parameters: HDL parameter overrides for the top level.
        defines: preprocessor defines.
        extra_sources: test-only HDL files (e.g. a wrapper), compiled after the RTL.
        build_name: build folder name; give each parameter set its own.
        testcase: run only these cocotb tests (default: all in test_module).
    """
    sim = os.environ.get("SIM", "verilator")
    if sim != "verilator":
        raise ValueError(f"SIM={sim} is not supported; the project flow uses Verilator")

    block_dir = Path(block_dir).resolve()
    build_dir = block_dir / "build" / "sim" / (build_name or toplevel)
    runner = get_runner(sim)
    runner.build(
        sources=[*rtl_sources(block_dir), *extra_sources],
        hdl_toplevel=toplevel,
        parameters=dict(parameters or {}),
        defines=dict(defines or {}),
        build_dir=build_dir,
        # Warnings are reported by `make lint`; here they must not stop the build.
        build_args=["-Wno-fatal", "--assert"],
        always=True,
    )
    # The simulator runs in test_dir and writes its waves and results there, so
    # point it at the build folder, not tb/ (the source tree). The runner passes
    # this process's sys.path to the simulator as PYTHONPATH, so putting tb/ on
    # sys.path keeps the test module importable.
    tb_dir = str(block_dir / "tb")
    if tb_dir not in sys.path:
        sys.path.insert(0, tb_dir)
    runner.test(
        hdl_toplevel=toplevel,
        test_module=test_module,
        testcase=testcase,
        test_dir=build_dir,
        build_dir=build_dir,
        results_xml=str(build_dir / "results.xml"),
    )
