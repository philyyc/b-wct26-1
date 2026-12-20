"""cocotb tests for the instruction decoder (task P2.1), and their pytest entry point.

The decoder is combinational. Each test drives `inst_i` and `frm_i`, waits for
the outputs to settle, and compares `dec_o` with the reference decoder in
rv32_ref.py, which recognises instructions by (mask, match) pairs, independently
of the RTL. For a legal instruction every field of core_pkg::decoded_t is
compared; for an illegal one, `illegal` and every effect-causing field.

The tests run once per XTRIG_OP_MASK value in MASKS below (a full coprocessor,
a build without one, and one without asin/acos), passed to the tests through
the XTRIG_OP_MASK environment variable.

Random tests are reproducible with COCOTB_RANDOM_SEED (doc/build_system.md).
"""

from __future__ import annotations

import os
import random
from pathlib import Path

import cocotb
import pytest
from cocotb.triggers import Timer

import rv32_ref as ref

MASKS = {"all": 0b1111_0111, "none": 0b0000_0000, "no_asin_acos": 0b0011_0111}


def xtrig_mask() -> int:
    return int(os.environ.get("XTRIG_OP_MASK", str(ref.XTRIG_MASK_ALL)))


def describe(word: int) -> str:
    insn = ref.lookup(word)
    return f"{word:#010x} ({insn.name if insn else 'no match'})"


async def check(dut, word: int, frm: int = 0) -> bool:
    """Drive one instruction, compare the decoder output, return its `illegal` flag."""
    dut.inst_i.value = word
    dut.frm_i.value = frm
    await Timer(1, unit="ns")
    raw = dut.dec_o.value
    assert len(raw) == ref.DECODED_W, f"dec_o is {len(raw)} bits, rv32_ref expects {ref.DECODED_W}"
    got = ref.unpack_decoded(int(raw))
    exp = ref.decode(word, frm, xtrig_mask())
    names = ("illegal", *ref.EFFECT_FIELDS) if exp["illegal"] else [n for n, _ in ref.DECODED_FIELDS]
    diffs = [f"{n}: got {got[n]:#x}, expected {exp[n]:#x}" for n in names if got[n] != exp[n]]
    assert not diffs, f"{describe(word)} frm={frm}: " + "; ".join(diffs)
    return bool(got["illegal"])


def instance(insn: ref.Insn, rng: random.Random) -> int:
    """A random encoding of `insn`: its fixed bits, random everywhere else."""
    return insn.match | (rng.getrandbits(32) & ~insn.mask & ref.MASK32)


# ---- Tests ----------------------------------------------------------------------


@cocotb.test()
async def every_instruction(dut):
    """Every instruction of the table, 2000 random encodings each (registers, immediates, frm)."""
    rng = random.Random(cocotb.RANDOM_SEED)
    for insn in ref.INSNS:
        for _ in range(2000):
            await check(dut, instance(insn, rng), rng.getrandbits(3))


@cocotb.test()
async def register_zero_fields(dut):
    """rd = x0 never writes; rs1 = x0 / uimm = 0 suppresses CSR writes; rd = x0 suppresses CSRRW reads."""
    rng = random.Random(cocotb.RANDOM_SEED)
    fields = (0x1F << 7) | (0x1F << 15)
    for insn in ref.INSNS:
        if insn.mask & fields:
            continue  # ECALL, EBREAK, MRET, WFI fix these fields
        for rd, rs1 in [(0, 0), (0, 5), (5, 0), (31, 31)]:
            for _ in range(10):
                word = (instance(insn, rng) & ~fields) | (rd << 7) | (rs1 << 15)
                await check(dut, word, rng.getrandbits(3))


@cocotb.test()
async def known_illegal_words(dut):
    """Encodings that must trap: all-zeros, all-ones, compressed, FENCE.I, other privileged and FP opcodes."""
    words = [
        0x0000_0000, 0xFFFF_FFFF,
        0x0000_4501, 0x0000_8082,          # c.li, c.ret (compressed)
        0x0000_100F,                       # fence.i (no Zifencei)
        0x1020_0073, 0x0020_0073,          # sret, uret
        0x7B20_0073,                       # dret
        0x1200_0073,                       # sfence.vma x0, x0
        0x0000_4073,                       # SYSTEM funct3 = 100
        0x0010_0074,                       # opcode 1110100
        0x0000_2007, 0x0000_2027,          # flw, fsw (F, not Zfinx)
        0x0020_F053,                       # fadd.s (Zfinx, Phase 3)
        0x0000_7067,                       # jalr funct3 = 111
        0x0000_2063, 0x0000_3063,          # branch funct3 = 010, 011
        0x0000_3003, 0x0000_6003, 0x0000_7003,  # load funct3 = 011, 110, 111
        0x0000_3023, 0x0000_4023,          # store funct3 = 011, 100
        0x0200_1013, 0x4000_1013, 0x0200_5013,  # slli/srli with bad funct7 (incl. shamt[5])
        0x4000_1033, 0x4000_7033, 0x2000_0033,  # sll/and with funct7 0100000, bad funct7
        0x0600_000B,                       # Xtrig funct7 = 0000011 (reserved, I1)
        0x1000_000B, 0xFE00_000B,          # Xtrig funct7 = 0001000, 1111111 (I1)
        0x0010_000B,                       # trig.sin with rs2 = x1 (I3)
        0x0000_500B, 0x0000_600B,          # trig.sin with rm = 101, 110 (I4)
    ]
    for word in words:
        illegal = await check(dut, word)
        assert illegal, f"{describe(word)} decoded as legal"
    # DYN with an invalid frm (I5)
    for frm in (0b101, 0b110, 0b111):
        assert await check(dut, 0x0000_700B, frm), f"trig.sin, rm = DYN, frm = {frm:03b} decoded as legal"


@cocotb.test()
async def random_words(dut):
    """Uniformly random words, and random words with each major opcode."""
    rng = random.Random(cocotb.RANDOM_SEED)
    opcodes = [0x03, 0x0B, 0x0F, 0x13, 0x17, 0x23, 0x33, 0x37, 0x63, 0x67, 0x6F, 0x73]
    for _ in range(50_000):
        await check(dut, rng.getrandbits(32), rng.getrandbits(3))
    for opcode in opcodes:
        for _ in range(10_000):
            word = (rng.getrandbits(32) & ~0x7F) | opcode
            if rng.random() < 0.5:  # bias funct7 towards the values that are defined
                word = (word & 0x01FF_FFFF) | (rng.choice([0x00, 0x01, 0x20, 0x05, 0x07]) << 25)
            await check(dut, word, rng.getrandbits(3))


@cocotb.test()
async def xtrig_exhaustive(dut):
    """Every funct7 x rm x frm, with rs2 = x0 and rs2 != x0: rules I1-I5 and rm resolution."""
    rng = random.Random(cocotb.RANDOM_SEED)
    legal = 0
    for funct7 in range(128):
        for rm in range(8):
            for frm in range(8):
                for rs2 in (0, rng.randint(1, 31)):
                    word = ref.enc_r(0x0B, rng.getrandbits(5), rm, rng.getrandbits(5), rs2, funct7)
                    legal += not await check(dut, word, frm)
    # Per implemented op: 5 static rm x 8 frm + DYN x 5 valid frm = 45, times
    # the rs2 cases (both for atan2, rs2 = x0 only for the unary ops).
    mask = xtrig_mask()
    expected = sum(45 * (2 if op == 5 else 1) for op in range(8) if (mask >> op) & 1)
    assert legal == expected, f"{legal} legal Xtrig encodings, expected {expected}"


# ---- pytest entry point -----------------------------------------------------------


@pytest.mark.parametrize("mask_name", list(MASKS))
def test_decoder(mask_name, monkeypatch):
    """Build the decoder with Verilator for one XTRIG_OP_MASK and run the cocotb tests above."""
    from cocotb_flow import run_cocotb

    mask = MASKS[mask_name]
    monkeypatch.setenv("XTRIG_OP_MASK", str(mask))
    run_cocotb(
        block_dir=Path(__file__).resolve().parents[1],
        toplevel="decoder",
        test_module="test_decoder",
        parameters={"XTRIG_OP_MASK": f"8'd{mask}"},
        build_name=f"decoder_{mask_name}",
    )
