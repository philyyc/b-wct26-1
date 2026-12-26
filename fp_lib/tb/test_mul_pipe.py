"""cocotb tests for the pipelined multiplier mul_pipe, and their pytest entry point.

mul_pipe (architecture spec §8) is built for three parameter sets: the
17 × 17 signed, 2-stage instance that mul_unit uses (P2.3), a 24 × 24
unsigned, 3-stage one (FP32 mantissas), and a 25 × 18 signed, 4-stage one
(a full AMD 7-series DSP slice). Each test checks:

  - every product, exactly, against Python integers;
  - the latency: a pair entering with valid_i appears with valid_o exactly
    STAGES cycles later, also with a new pair every cycle;
  - flush_i: no pair that entered before it (or with it) ever appears.

Random tests are reproducible with COCOTB_RANDOM_SEED (doc/build_system.md).
"""

from __future__ import annotations

import os
import random
from pathlib import Path

import cocotb
import pytest
from cocotb.clock import Clock
from cocotb.triggers import ReadOnly, RisingEdge, Timer

CONFIGS = {
    "s17x17_2": dict(A_W=17, B_W=17, SIGNED=1, STAGES=2),
    "u24x24_3": dict(A_W=24, B_W=24, SIGNED=0, STAGES=3),
    "s25x18_4": dict(A_W=25, B_W=18, SIGNED=1, STAGES=4),
}


def params() -> dict:
    return {k: int(os.environ[f"MUL_PIPE_{k}"]) for k in ("A_W", "B_W", "SIGNED", "STAGES")}


def to_int(v: int, w: int, signed: bool) -> int:
    return v - (1 << w) if signed and v >> (w - 1) else v


def corners(w: int) -> list[int]:
    m = (1 << w) - 1
    return [0, 1, 2, m, m - 1, 1 << (w - 1), (1 << (w - 1)) - 1, (1 << (w - 1)) + 1]


async def run(dut, pairs, rng, p_valid: float, p_flush: float) -> int:
    """Feed (a, b) pairs; return the number of products checked."""
    p = params()
    pw = p["A_W"] + p["B_W"]
    cocotb.start_soon(Clock(dut.clk_i, 10, unit="ns").start())
    dut.rst_i.value = 1
    dut.flush_i.value = 0
    dut.valid_i.value = 0
    dut.a_i.value = 0
    dut.b_i.value = 0
    await RisingEdge(dut.clk_i)
    await RisingEdge(dut.clk_i)
    await Timer(1, unit="ns")
    dut.rst_i.value = 0
    inflight: list[tuple[int, int] | None] = [None] * p["STAGES"]   # by age
    queue = list(pairs)
    checked = 0
    while queue or any(x is not None for x in inflight):
        flush = rng.random() < p_flush
        entering = None
        if queue and rng.random() < p_valid:
            entering = queue.pop(0)
            dut.a_i.value, dut.b_i.value = entering
        dut.valid_i.value = int(entering is not None)
        dut.flush_i.value = int(flush)
        await ReadOnly()
        out = inflight[-1]
        assert int(dut.valid_o.value) == int(out is not None), "valid_o"
        if out is not None:
            a, b = out
            exp = (to_int(a, p["A_W"], p["SIGNED"]) * to_int(b, p["B_W"], p["SIGNED"])) % (1 << pw)
            got = int(dut.p_o.value)
            assert got == exp, f"{a:#x} * {b:#x}: got {got:#x}, expected {exp:#x}"
            checked += 1
        inflight = [None] * p["STAGES"] if flush else [entering] + inflight[:-1]
        await RisingEdge(dut.clk_i)
        await Timer(1, unit="ns")
    return checked


@cocotb.test()
async def products(dut):
    """Corner and random operands, a new pair in most cycles."""
    rng = random.Random(cocotb.RANDOM_SEED)
    p = params()
    pairs = [(a, b) for a in corners(p["A_W"]) for b in corners(p["B_W"])]
    pairs += [(rng.getrandbits(p["A_W"]), rng.getrandbits(p["B_W"])) for _ in range(20_000)]
    n = await run(dut, pairs, rng, p_valid=0.8, p_flush=0.0)
    assert n == len(pairs)


@cocotb.test()
async def flushes(dut):
    """Random flushes: the products in flight are dropped, later ones are right."""
    rng = random.Random(cocotb.RANDOM_SEED)
    p = params()
    pairs = [(rng.getrandbits(p["A_W"]), rng.getrandbits(p["B_W"])) for _ in range(5000)]
    n = await run(dut, pairs, rng, p_valid=0.9, p_flush=0.1)
    assert 1000 < n < len(pairs), n


@pytest.mark.parametrize("name", list(CONFIGS))
def test_mul_pipe(name):
    """Build mul_pipe for each parameter set on Verilator and run the tests above."""
    from cocotb_flow import run_cocotb

    cfg = CONFIGS[name]
    for k, v in cfg.items():
        os.environ[f"MUL_PIPE_{k}"] = str(v)
    run_cocotb(
        block_dir=Path(__file__).resolve().parents[1],
        toplevel="mul_pipe",
        test_module="test_mul_pipe",
        parameters=cfg,
        build_name=f"mul_pipe_{name}",
    )
