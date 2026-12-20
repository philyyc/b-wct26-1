"""cocotb tests for the branch unit (task P2.1), and their pytest entry point.

The branch unit is combinational. Each test drives one branch, JAL, JALR or
non-control-transfer instruction and compares taken_o, target_o and
misaligned_o with rv32_ref.branch().

Random tests are reproducible with COCOTB_RANDOM_SEED (doc/build_system.md).
"""

from __future__ import annotations

import random
from pathlib import Path

import cocotb
from cocotb.triggers import Timer

import rv32_ref as ref

KINDS = ("none", "branch", "jal", "jalr")


async def check(dut, kind: str, cmp: str, pc: int, rs1: int, rs2: int, imm: int) -> tuple[int, int, int]:
    dut.branch_i.value = int(kind == "branch")
    dut.jal_i.value = int(kind == "jal")
    dut.jalr_i.value = int(kind == "jalr")
    dut.cmp_op_i.value = ref.CMP[cmp]
    dut.pc_i.value = pc
    dut.rs1_i.value = rs1
    dut.rs2_i.value = rs2
    dut.imm_i.value = imm
    await Timer(1, unit="ns")
    got = (int(dut.taken_o.value), int(dut.target_o.value), int(dut.misaligned_o.value))
    exp = ref.branch(kind, cmp, pc, rs1, rs2, imm)
    # Not taken: the target is unused, so only taken and misaligned are compared.
    compared = (0, 1, 2) if exp[0] else (0, 2)
    assert all(got[i] == exp[i] for i in compared), (
        f"{kind} {cmp} pc={pc:#010x} rs1={rs1:#010x} rs2={rs2:#010x} imm={imm:#010x}: "
        f"got (taken, target, misaligned) = {got}, expected {exp}"
    )
    return exp


def random_imm(kind: str, rng: random.Random) -> int:
    """An immediate the decoder can produce for this kind of instruction."""
    if kind == "jal":
        return ref.sext(rng.getrandbits(20) << 1, 21)
    if kind == "jalr":
        return ref.sext(rng.getrandbits(12), 12)
    return ref.sext(rng.getrandbits(12) << 1, 13)  # branch (and "none": any value)


@cocotb.test()
async def compare_corners(dut):
    """Every comparison on every pair of corner operands, taken and not taken."""
    for cmp in ref.CMP:
        for a in ref.CORNER_WORDS:
            for b in ref.CORNER_WORDS:
                await check(dut, "branch", cmp, 0x100, a, b, 8)


@cocotb.test()
async def random_transfers(dut):
    """Random branches, jumps and non-transfers with random PCs, operands and immediates."""
    rng = random.Random(cocotb.RANDOM_SEED)
    taken = misaligned = 0
    for _ in range(50_000):
        kind = rng.choice(KINDS)
        cmp = rng.choice(list(ref.CMP))
        pc = rng.getrandbits(30) << 2
        rs1 = ref.random_word(rng)
        rs2 = rs1 if rng.random() < 0.2 else ref.random_word(rng)
        t, _, m = await check(dut, kind, cmp, pc, rs1, rs2, random_imm(kind, rng))
        taken += t
        misaligned += m
    assert taken > 10_000 and misaligned > 1_000, f"weak coverage: {taken} taken, {misaligned} misaligned"


@cocotb.test()
async def jalr_clears_bit0(dut):
    """JALR targets have bit 0 cleared; bit 1 set raises misaligned, bit 0 alone does not."""
    for rs1 in (0x1000, 0x1001, 0x1002, 0x1003, 0xFFFF_FFFF):
        for imm in (0, 1, 2, 3, 0xFFFF_FFFF, 0xFFFF_FFFE):
            await check(dut, "jalr", "EQ", 0x4000, rs1, 0, imm)


@cocotb.test()
async def target_wraps(dut):
    """Targets wrap modulo 2^32, forwards and backwards."""
    for kind in ("branch", "jal"):
        await check(dut, kind, "EQ", 0xFFFF_FFFC, 0, 0, 8)
        await check(dut, kind, "EQ", 0x0000_0004, 0, 0, ref.sext(0x1FF8, 13))
    await check(dut, "jalr", "EQ", 0, 0xFFFF_FFF0, 0, 0x7FC)


def test_branch_unit():
    """Build the branch unit with Verilator and run the cocotb tests above."""
    from cocotb_flow import run_cocotb

    run_cocotb(
        block_dir=Path(__file__).resolve().parents[1],
        toplevel="branch_unit",
        test_module="test_branch_unit",
    )
