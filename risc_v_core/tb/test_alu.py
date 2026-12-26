"""cocotb tests for the ALU (tasks P2.1, P2.3), and their pytest entry point.

The ALU is combinational. Each test drives op_i, a_i and b_i, waits for the
output to settle and compares result_o with rv32_ref.alu(), which computes
each operation with Python integers. ext_sel_i is low, except in
ext_passthrough, which checks that ext_i is the result whatever op_i and the
operands are (the xu response path, P2.3).

Random tests are reproducible with COCOTB_RANDOM_SEED (doc/build_system.md).
"""

from __future__ import annotations

import random
from pathlib import Path

import cocotb
from cocotb.triggers import Timer

import rv32_ref as ref


async def check(dut, op: str, a: int, b: int) -> None:
    dut.ext_sel_i.value = 0
    dut.ext_i.value = 0
    dut.op_i.value = ref.ALU[op]
    dut.a_i.value = a
    dut.b_i.value = b
    await Timer(1, unit="ns")
    got = int(dut.result_o.value)
    exp = ref.alu(op, a, b)
    assert got == exp, f"{op} a={a:#010x} b={b:#010x}: got {got:#010x}, expected {exp:#010x}"


@cocotb.test()
async def corner_operands(dut):
    """Every operation on every pair of corner values (0, ±1, extremes, alternating bits, shift edges)."""
    for op in ref.ALU:
        for a in ref.CORNER_WORDS:
            for b in ref.CORNER_WORDS:
                await check(dut, op, a, b)


@cocotb.test()
async def every_shift_amount(dut):
    """Shifts by 0-31, with random upper bits in b that must be ignored."""
    rng = random.Random(cocotb.RANDOM_SEED)
    for op in ("SLL", "SRL", "SRA"):
        for a in (0x8000_0001, 0x7FFF_FFFF, 0xFFFF_FFFF, rng.getrandbits(32)):
            for shamt in range(32):
                await check(dut, op, a, shamt)
                await check(dut, op, a, (rng.getrandbits(27) << 5) | shamt)


@cocotb.test()
async def random_operands(dut):
    """20 000 random operand pairs per operation, biased towards corners and small values."""
    rng = random.Random(cocotb.RANDOM_SEED)
    for op in ref.ALU:
        for _ in range(20_000):
            await check(dut, op, ref.random_word(rng), ref.random_word(rng))


@cocotb.test()
async def compare_near_boundaries(dut):
    """SLT/SLTU/SUB on operands that differ by -1, 0 or +1, across the sign boundary."""
    rng = random.Random(cocotb.RANDOM_SEED)
    bases = [0, 0x7FFF_FFFF, 0x8000_0000, 0xFFFF_FFFF] + [rng.getrandbits(32) for _ in range(200)]
    for a in bases:
        for delta in (-1, 0, 1):
            b = (a + delta) & ref.MASK32
            for op in ("SLT", "SLTU", "SUB"):
                await check(dut, op, a, b)
                await check(dut, op, b, a)


@cocotb.test()
async def ext_passthrough(dut):
    """With ext_sel_i high, result_o = ext_i for every op, operands and ext value."""
    rng = random.Random(cocotb.RANDOM_SEED)
    for op in ref.ALU:
        for _ in range(2000):
            a, b, ext = (ref.random_word(rng) for _ in range(3))
            dut.op_i.value = ref.ALU[op]
            dut.a_i.value = a
            dut.b_i.value = b
            dut.ext_i.value = ext
            dut.ext_sel_i.value = 1
            await Timer(1, unit="ns")
            got = int(dut.result_o.value)
            assert got == ext, f"ext {op} a={a:#010x} b={b:#010x}: got {got:#010x}, expected {ext:#010x}"
        for a in ref.CORNER_WORDS:            # SLT/SLTU must not override bit 0
            for ext in (0, 1, 0xFFFF_FFFE, 0xFFFF_FFFF):
                dut.a_i.value = a
                dut.b_i.value = a ^ 0x8000_0000
                dut.ext_i.value = ext
                await Timer(1, unit="ns")
                assert int(dut.result_o.value) == ext, f"ext {op} a={a:#010x} ext={ext:#x}"


def test_alu():
    """Build the ALU with Verilator and run the cocotb tests above."""
    from cocotb_flow import run_cocotb

    run_cocotb(
        block_dir=Path(__file__).resolve().parents[1],
        toplevel="alu",
        test_module="test_alu",
    )
