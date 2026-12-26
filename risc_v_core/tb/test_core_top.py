"""cocotb tests for the core top level core_top (task P2.3), and their pytest entry point.

core_top is the pipeline with its multi-cycle units: the multiplier (latency 3)
and the divider (latency 35) behind xu_router. The same lock-step harness as
the pipeline tests (core_tb.Harness) checks every retirement against the ISS,
every retirement gap exactly (an M instruction waits exactly its unit's
latency in EX), and the xu port inside the core every cycle against the
protocol rules, so the real units' handshakes are checked in the core too.

  m_corners        every M instruction on all pairs of corner operands,
                   with the operands forwarded into the unit and the result
                   forwarded out of it
  m_hazards        the pipeline's xu hazard program on the real units
  m_squashed       M instructions killed in their issue cycle by an older trap
                   and squashed by taken transfers
  random_programs  40 random programs of 300 instructions with every
                   instruction class, M heavy

Random tests are reproducible with COCOTB_RANDOM_SEED (doc/build_system.md).
"""

from __future__ import annotations

import itertools
import random
from collections import Counter
from pathlib import Path

import cocotb

import rv32_ref as ref
from core_tb import (DATA_BASE, DATA_REG, forwarding_distances, init_regs, random_program,
                     run_program, xu_forwarding, xu_hazard_program)
from rv32_iss import ECALL, Asm


@cocotb.test()
async def m_corners(dut):
    """Every M instruction on all pairs of corner operands, through the pipeline."""
    a = Asm()
    for x, y in itertools.product(ref.CORNER_WORDS, repeat=2):
        a.li(1, x)
        a.li(2, y)                                     # rs2 forwarded from MEM, rs1 from WB
        for op in ref.MUL_OPS + ref.DIV_OPS:
            a.r(op, 3, 1, 2)
            a.r("xor", 4, 4, 3)                        # the result forwarded from MEM
    a.halt()
    h = await run_program(dut, a.assemble(), xu="units")
    n = len(ref.CORNER_WORDS) ** 2 * 4
    assert (h.stats["xu_1"], h.stats["xu_2"]) == (n, n), h.stats


@cocotb.test()
async def m_hazards(dut):
    """M instructions with forwarding, load-use and dependent consumers."""
    rng = random.Random(cocotb.RANDOM_SEED)
    h = await run_program(dut, xu_hazard_program(rng).assemble(), data_seed=rng.getrandbits(32),
                          xu="units")
    fwd = xu_forwarding(h.retired)
    for k in ("result_d1", "result_d2", "result_d3", "operand_d1", "operand_d2"):
        assert fwd[k] >= 8, f"xu forwarding case {k} not covered: {fwd}"


@cocotb.test()
async def m_squashed(dut):
    """Kills in the issue cycle and squashes by taken transfers, on the real units."""
    rng = random.Random(cocotb.RANDOM_SEED)
    a = Asm()
    init_regs(a, rng, range(1, 31))
    a.li(DATA_REG, DATA_BASE)
    for op in ("mulhsu", "rem"):
        a.load("lw", 5, DATA_REG, 1)        # misaligned: the next M is killed
        a.r(op, 6, 1, 2)
        a.word(ECALL)
        a.r(op, 7, 6, 2)                    # killed, then executed
        a.r(op, 8, 7, 7)
        a.branch("bne", 0, 1, a.pc + 12)    # taken: the next two never issue
        a.r(op, 9, 1, 2)
        a.r(op, 10, 1, 2)
        a.r(op, 11, 8, 6)
    a.halt()
    h = await run_program(dut, a.assemble(), xu="units")
    assert h.xu_check.stats["kill"] == 4, h.xu_check.stats


@cocotb.test()
async def random_programs(dut):
    """40 random programs of 300 instructions, M heavy, on the real units."""
    rng = random.Random(cocotb.RANDOM_SEED)
    totals: Counter = Counter()
    dist: Counter = Counter()
    xu_fwd: Counter = Counter()
    port: Counter = Counter()
    for _ in range(40):
        h = await run_program(dut, random_program(rng, 300, p_mul=0.12, p_div=0.06),
                              data_seed=rng.getrandbits(32), xu="units")
        totals.update(h.stats)
        dist.update(forwarding_distances(h.retired))
        xu_fwd.update(xu_forwarding(h.retired))
        port.update(h.xu_check.stats)
    dut._log.info(f"gaps: {dict(totals)}; forwarding distances: {dict(dist)}; "
                  f"xu forwarding: {dict(xu_fwd)}; port: {dict(port)}")
    assert totals["xu_1"] > 1000 and totals["xu_2"] > 500, totals
    for kind in ("seq", "taken", "load_use_1", "trap"):
        assert totals[kind] > 100, f"too few '{kind}' cases: {totals}"
    assert all(xu_fwd[k] > 60 for k in ("result_d1", "result_d2", "result_d3",
                                         "operand_d1", "operand_d2")), xu_fwd
    assert port["kill"] > 10, port


def test_core_top():
    """Build core_top with RVFI on Verilator and run the cocotb tests above."""
    from cocotb_flow import run_cocotb

    run_cocotb(
        block_dir=Path(__file__).resolve().parents[1],
        toplevel="core_top",
        test_module="test_core_top",
        defines={"RISCV_FORMAL": 1},
    )
