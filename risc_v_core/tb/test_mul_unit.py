"""cocotb tests for the multiplier mul_unit (task P2.3), and their pytest entry point.

The unit is driven on its own xu port by xu_port.XuDriver (the core's side)
and checked every cycle by xu_port.XuProtocolChecker: rules C1, C3, C4, C6,
C7 of the driver and X1, X3-X10 of the unit, with the exact latency (3), X7
(ready whenever idle) and zero flags. Every response is compared with
rv32_ref.muldiv, which forms the product exactly on Python integers.

  corners            every operation on all pairs of corner operands,
                     back to back (a new request in the cycle after each response)
  partial_products   operands that stress the 16/17-bit split and the
                     carry-save sum: ±2^k ± 1, halves of all ones, alternating bits
  random_traffic     20 000 random operations with random request gaps and
                     random response back-pressure
  kills              random kill cycles in every state: a killed operation
                     never responds, the next one is unaffected

Random tests are reproducible with COCOTB_RANDOM_SEED (doc/build_system.md).
"""

from __future__ import annotations

import itertools
import random
from pathlib import Path

import cocotb

import rv32_ref as ref
from xu_port import XuDriver, XuProtocolChecker, XuRequest, XuSignals, run_unit

LATENCY = 3
OPS = ref.MUL_OPS          # index = mul_op_e = funct3[1:0]


def checker() -> XuProtocolChecker:
    return XuProtocolChecker(l_max=LATENCY, latency=LATENCY, check_x7=True, int_unit=True,
                             op_ok=lambda op: 0 <= op < 4, name="mul_unit")


def check_results(driver: XuDriver, expected_count: int | None = None) -> None:
    for r in driver.results:
        name = OPS[r.req.op]
        exp = ref.muldiv(name, r.req.a, r.req.b)
        assert r.data == exp, (f"{name} {r.req.a:#010x}, {r.req.b:#010x}: got {r.data:#010x}, "
                               f"expected {exp:#010x}")
        assert r.latency == LATENCY
    if expected_count is not None:
        assert len(driver.results) == expected_count, (len(driver.results), expected_count)


async def run(dut, requests: list[XuRequest], rng: random.Random, **kw) -> XuDriver:
    d = XuDriver(XuSignals.unit(dut), rng, **kw)
    d.queue = list(requests)
    c = checker()
    await run_unit(dut, d, c)
    check_results(d)
    assert len(d.results) + len(d.killed) == len(requests)
    dut._log.info(f"{len(d.results)} results, {len(d.killed)} killed; port: {c.stats}")
    return d


@cocotb.test()
async def corners(dut):
    """Every operation on all pairs of corner operands, back to back."""
    rng = random.Random(cocotb.RANDOM_SEED)
    reqs = [XuRequest(op, a, b) for op in range(4)
            for a, b in itertools.product(ref.CORNER_WORDS, repeat=2)]
    d = await run(dut, reqs, rng)
    check_results(d, len(reqs))


def split_stress_words() -> list[int]:
    words = set()
    for k in range(32):
        for v in (1 << k, (1 << k) - 1, (1 << k) + 1, -(1 << k), -(1 << k) - 1):
            words.add(v & ref.MASK32)
    words |= {0x0000_FFFF, 0xFFFF_0000, 0x0001_0000, 0x0000_8000, 0xFFFF_8000, 0x7FFF_8000,
              0x0001_FFFF, 0xFFFE_FFFF, 0x5555_5555, 0xAAAA_AAAA, 0x3333_3333, 0xCCCC_CCCC}
    return sorted(words)


@cocotb.test()
async def partial_products(dut):
    """Operands around the 16/17-bit split, the sign bits and the carry chain."""
    rng = random.Random(cocotb.RANDOM_SEED)
    words = split_stress_words()
    reqs = [XuRequest(op, rng.choice(words), rng.choice(words)) for op in range(4)
            for _ in range(1500)]
    d = await run(dut, reqs, rng)
    check_results(d, len(reqs))


@cocotb.test()
async def random_traffic(dut):
    """Random operations with random gaps and response back-pressure."""
    rng = random.Random(cocotb.RANDOM_SEED)
    reqs = [XuRequest(rng.randrange(4), ref.random_word(rng), ref.random_word(rng))
            for _ in range(20_000)]
    d = await run(dut, reqs, rng, p_issue=0.6, p_ready=0.5)
    check_results(d, len(reqs))


@cocotb.test()
async def kills(dut):
    """Kill cycles at random points, including while an operation is in flight."""
    rng = random.Random(cocotb.RANDOM_SEED)
    reqs = [XuRequest(rng.randrange(4), ref.random_word(rng), ref.random_word(rng))
            for _ in range(5000)]
    d = await run(dut, reqs, rng, p_issue=0.7, p_ready=0.6, p_kill=0.08)
    assert len(d.killed) > 200 and len(d.results) > 2000, (len(d.killed), len(d.results))


def test_mul_unit():
    """Build mul_unit on Verilator and run the cocotb tests above."""
    from cocotb_flow import run_cocotb

    run_cocotb(
        block_dir=Path(__file__).resolve().parents[1],
        toplevel="mul_unit",
        test_module="test_mul_unit",
    )
