"""cocotb tests for the core top level core_top (tasks P2.3, P2.4), and their pytest entry point.

core_top is the pipeline with its multi-cycle units, the multiplier (latency
3) and the divider (latency 35) behind xu_router, and the CSR file csr_unit. The same lock-step harness as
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
  csr_fields       every writable CSR and field with write/set/clear patterns,
                   register and immediate forms; read-only CSRs read
  csr_address_map  all 4096 addresses read, written and read-modify-written:
                   exactly the implemented CSRs are legal, writes to
                   read-only ones trap
  csr_counters     mcycle and minstret exactly (ISS counter model), through
                   stalls, writes to each half, the carry and the 64-bit wrap
  csr_hazards      the CSR hazard program on the real CSR file
  random_programs  40 random programs of 300 instructions with every
                   instruction class, M and CSR heavy

Random tests are reproducible with COCOTB_RANDOM_SEED (doc/build_system.md).
"""

from __future__ import annotations

import itertools
import random
from collections import Counter
from pathlib import Path

import cocotb

import rv32_ref as ref
from core_tb import (CSR_INIT, DATA_BASE, DATA_REG, csr_hazard_program, forwarding_distances,
                     init_regs, random_program, run_program, xu_forwarding, xu_hazard_program)
from rv32_iss import CSR, CSR_ADDRS, ECALL, Asm, csr_legal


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


# ---- CSRs (P2.4) ----------------------------------------------------------------------


def init_csrs(a: Asm, rng: random.Random) -> None:
    """Write the CSRs the core does not reset (the ISS starts them at 0)."""
    for name in CSR_INIT:
        a.li(1, rng.getrandbits(32))
        a.csr("csrrw", 0, name, 1)


@cocotb.test()
async def csr_fields(dut):
    """Every writable CSR and field: write, set and clear patterns, read back by the ISS rules."""
    rng = random.Random(cocotb.RANDOM_SEED)
    a = Asm()
    init_csrs(a, rng)
    names = ["fflags", "frm", "fcsr", "mstatus", "mie", "mtvec", "mscratch", "mepc", "mcause",
             "mtval", "misa", "mip", "mstatush", "mcountinhibit", 0xB03, 0xB9F, 0x323, 0x33F]
    values = [0, 0xFFFF_FFFF, 0xAAAA_AAAA, 0x5555_5555] + [rng.getrandbits(32) for _ in range(4)]
    for csr in names:
        for v in values:
            a.li(1, v)
            a.csr("csrrw", 2, csr, 1)
            a.csr("csrrs", 3, csr, 0)
            a.csr("csrrc", 4, csr, 1)
            a.csr("csrrs", 5, csr, 1)
            a.csr("csrrwi", 6, csr, v & 31)
            a.csr("csrrsi", 7, csr, v >> 5 & 31)
            a.csr("csrrci", 8, csr, v >> 10 & 31)
            a.csr("csrrw", 0, csr, 1)
            a.csr("csrrs", 9, csr, 0)
    for csr in ("mhartid", "mvendorid", "marchid", "mimpid", "mconfigptr", 0xC03, 0xC9F):
        a.csr("csrrs", 10, csr, 0)                 # read-only: reads are legal
        a.csr("csrrsi", 11, csr, 0)
    a.halt()
    h = await run_program(dut, a.assemble(), xu="units")
    assert not any(r.trap for r in h.retired), "a legal CSR access trapped"


@cocotb.test()
async def csr_address_map(dut):
    """All 4096 CSR addresses, read and written: exactly the implemented ones are legal."""
    rng = random.Random(cocotb.RANDOM_SEED)
    counters = {CSR["mcycle"], CSR["mcycleh"], CSR["minstret"], CSR["minstreth"]}
    traps: Counter = Counter()
    for chunk in range(4):                         # 1024 addresses per program (code size)
        a = Asm()
        init_csrs(a, rng)
        for addr in range(1024 * chunk, 1024 * (chunk + 1)):
            if addr in counters:
                continue                           # the counters have their own test
            a.csr("csrrs", 10, addr, 0)            # read only
            a.li(1, rng.getrandbits(32))
            a.csr("csrrw", 11, addr, 1)            # write
            a.csr("csrrci", 12, addr, 3)           # read-modify-write with uimm
        a.halt()
        assert a.pc < DATA_BASE
        h = await run_program(dut, a.assemble(), xu="units")
        traps.update((r.trap, r.name) for r in h.retired[len(CSR_INIT) * 3:] if r.is_csr)
    n_ro = sum(1 for x in CSR_ADDRS - counters if not csr_legal(x, True))
    n_legal = len(CSR_ADDRS - counters)
    assert traps[(0, "csrrs")] == n_legal and traps[(1, "csrrs")] == 4092 - n_legal, traps
    assert traps[(1, "csrrw")] == 4092 - n_legal + n_ro, traps
    assert traps[(1, "csrrci")] == 4092 - n_legal + n_ro, traps


@cocotb.test()
async def csr_counters(dut):
    """mcycle and minstret: exact values through stalls, writes to each half, carries."""
    rng = random.Random(cocotb.RANDOM_SEED)
    a = Asm()
    init_regs(a, rng, range(1, 31))
    for csr in ("mcycle", "minstret", "cycle", "instret", "mcycleh", "minstreth"):
        a.csr("csrrs", 5, csr, 0)
    a.r("div", 6, 1, 2)                            # 35 cycles in EX
    a.csr("csrrs", 7, "mcycle", 0)
    a.csr("csrrs", 8, "minstret", 0)
    a.load("lw", 9, 0, 0)
    a.r("add", 9, 9, 9)                            # a load-use stall
    a.csr("csrrs", 10, "cycle", 0)
    for half in ("mcycle", "minstret"):
        a.li(1, 0xFFFF_FFF0)
        a.csr("csrrw", 11, half, 1)                # the low word just before a carry
        for _ in range(12):
            a.csr("csrrs", 12, half + "h", 0)      # the carry into the high word
            a.csr("csrrs", 13, half, 0)
        a.li(1, 0x1234_5678)
        a.csr("csrrw", 14, half + "h", 1)
        a.csr("csrrs", 15, half + "h", 0)
        a.csr("csrrs", 16, half, 2)                # read-modify-write: the write wins
        a.csr("csrrs", 17, half, 0)
        a.li(1, 0xFFFF_FFFF)
        a.csr("csrrw", 0, half + "h", 1)
        a.csr("csrrw", 0, half, 1)                 # 64-bit wrap to 0
        a.nop()
        a.csr("csrrs", 18, half + "h", 0)
    a.halt()
    await run_program(dut, a.assemble(), xu="units")


@cocotb.test()
async def csr_hazards(dut):
    """The CSR hazard program on the real CSR file (mscratch, fcsr, mtval)."""
    rng = random.Random(cocotb.RANDOM_SEED)
    h = await run_program(dut, csr_hazard_program(rng, ("mscratch", "fcsr", "mtval")).assemble(),
                          data_seed=rng.getrandbits(32), xu="units")
    assert h.stats["after_csr_write_all"] >= 30, h.stats


@cocotb.test()
async def random_programs(dut):
    """40 random programs of 300 instructions, M and CSR heavy, on the real units."""
    rng = random.Random(cocotb.RANDOM_SEED)
    totals: Counter = Counter()
    dist: Counter = Counter()
    xu_fwd: Counter = Counter()
    port: Counter = Counter()
    for _ in range(40):
        h = await run_program(dut, random_program(rng, 300, p_mul=0.12, p_div=0.06, p_csr=0.06),
                              data_seed=rng.getrandbits(32), xu="units")
        totals.update(h.stats)
        dist.update(forwarding_distances(h.retired))
        xu_fwd.update(xu_forwarding(h.retired))
        port.update(h.xu_check.stats)
    dut._log.info(f"gaps: {dict(totals)}; forwarding distances: {dict(dist)}; "
                  f"xu forwarding: {dict(xu_fwd)}; port: {dict(port)}")
    assert totals["xu_1"] > 1000 and totals["xu_2"] > 500, totals
    for kind in ("seq_all", "taken_all", "load_use_1_all", "trap_all", "after_csr_write_all",
                 "seq+csr"):
        assert totals[kind] > 50, f"too few '{kind}' cases: {totals}"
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
