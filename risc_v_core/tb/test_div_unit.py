"""cocotb tests for the divider div_unit (task P2.3), and their pytest entry point.

The unit is driven on its own xu port by xu_port.XuDriver (the core's side)
and checked every cycle by xu_port.XuProtocolChecker: rules C1, C3, C4, C6,
C7 of the driver and X1, X3-X10 of the unit, with the exact latency
(WIDTH + 3 = 35), X7 (ready whenever idle) and zero flags. Every response is
compared with rv32_ref.muldiv, written from the ISA manual's definitions.

  corners          every operation on all pairs of corner operands, back to back
  special_cases    division by zero and the signed overflow for every operation
                   and many dividends; quotients of every bit length; dividend
                   below, equal to and just above the divisor; powers of two
  random_traffic   3000 random operations with random request gaps and
                   response back-pressure
  kills            random kill cycles in every state (PREP, ITER, FINISH, DONE)

The formal harness (formal/div_unit_formal.sv) checks every input of an
8-bit divider; these tests check the 32-bit one the core uses.

Random tests are reproducible with COCOTB_RANDOM_SEED (doc/build_system.md).
"""

from __future__ import annotations

import itertools
import random
from pathlib import Path

import cocotb

import rv32_ref as ref
from xu_port import XuDriver, XuProtocolChecker, XuRequest, XuSignals, run_unit

WIDTH = 32
LATENCY = WIDTH + 3
OPS = ref.DIV_OPS          # index = div_op_e = funct3[1:0]
M = ref.MASK32


def checker() -> XuProtocolChecker:
    return XuProtocolChecker(l_max=LATENCY, latency=LATENCY, check_x7=True, int_unit=True,
                             op_ok=lambda op: 0 <= op < 4, name="div_unit")


def check_results(driver: XuDriver) -> None:
    for r in driver.results:
        name = OPS[r.req.op]
        exp = ref.muldiv(name, r.req.a, r.req.b)
        assert r.data == exp, (f"{name} {r.req.a:#010x}, {r.req.b:#010x}: got {r.data:#010x}, "
                               f"expected {exp:#010x}")
        assert r.latency == LATENCY


async def run(dut, requests: list[XuRequest], rng: random.Random, **kw) -> XuDriver:
    d = XuDriver(XuSignals.unit(dut), rng, **kw)
    d.queue = list(requests)
    c = checker()
    await run_unit(dut, d, c)
    check_results(d)
    assert len(d.results) + len(d.killed) == len(requests)
    if not kw.get("p_kill"):
        assert len(d.results) == len(requests)
    dut._log.info(f"{len(d.results)} results, {len(d.killed)} killed; port: {c.stats}")
    return d


@cocotb.test()
async def corners(dut):
    """Every operation on all pairs of corner operands, back to back."""
    rng = random.Random(cocotb.RANDOM_SEED)
    reqs = [XuRequest(op, a, b) for op in range(4)
            for a, b in itertools.product(ref.CORNER_WORDS, repeat=2)]
    await run(dut, reqs, rng)


@cocotb.test()
async def special_cases(dut):
    """Division by zero, overflow, quotient lengths and boundary remainders."""
    rng = random.Random(cocotb.RANDOM_SEED)
    reqs = []
    for op in range(4):
        for _ in range(40):
            reqs.append(XuRequest(op, ref.random_word(rng), 0))              # by zero
        reqs.append(XuRequest(op, 0x8000_0000, M))                           # overflow (signed)
        reqs.append(XuRequest(op, 0x8000_0000, 1))
        for k in range(WIDTH):                                               # every quotient length
            b = rng.getrandbits(WIDTH - k) | 1
            reqs.append(XuRequest(op, rng.getrandbits(32), b))
            reqs.append(XuRequest(op, 1 << k, 1))
            reqs.append(XuRequest(op, M, 1 << k))
            reqs.append(XuRequest(op, (-(1 << k)) & M, 1 << k))
        for _ in range(40):                                                  # a vs b near equal
            b = ref.random_word(rng) or 1
            for a in (b, (b - 1) & M, (b + 1) & M, (-b) & M, (2 * b) & M):
                reqs.append(XuRequest(op, a, b))
    rng.shuffle(reqs)
    await run(dut, reqs, rng)


@cocotb.test()
async def random_traffic(dut):
    """Random operations with random gaps and response back-pressure."""
    rng = random.Random(cocotb.RANDOM_SEED)
    reqs = [XuRequest(rng.randrange(4), ref.random_word(rng), ref.random_word(rng))
            for _ in range(3000)]
    await run(dut, reqs, rng, p_issue=0.6, p_ready=0.5)


@cocotb.test()
async def kills(dut):
    """Kill cycles at random points, including in every state of an operation."""
    rng = random.Random(cocotb.RANDOM_SEED)
    reqs = [XuRequest(rng.randrange(4), ref.random_word(rng), ref.random_word(rng))
            for _ in range(1500)]
    d = await run(dut, reqs, rng, p_issue=0.7, p_ready=0.5, p_kill=0.015)
    assert len(d.killed) > 300 and len(d.results) > 500, (len(d.killed), len(d.results))


def test_div_unit():
    """Build div_unit on Verilator and run the cocotb tests above."""
    from cocotb_flow import run_cocotb

    run_cocotb(
        block_dir=Path(__file__).resolve().parents[1],
        toplevel="div_unit",
        test_module="test_div_unit",
    )
