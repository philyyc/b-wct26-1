"""cocotb tests for the core top level core_top (tasks P2.3-P2.6), and their pytest entry point.

core_top is the pipeline with its multi-cycle units, the multiplier (latency
3) and the divider (latency 35) behind xu_router, the CSR file and trap
unit csr_unit (built with MTVEC_RESET = TRAP_HANDLER, where the harness puts
a handler), and the coprocessor port, to which the toplevel wrapper
tb/core_top_xu_tb.sv connects the stub coprocessor rtl/xu_stub.sv, whose
latency (1-8) and request back-pressure the harness sets at random each
cycle. The same lock-step harness as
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
  trap_entry       every exception through a handler that reads mepc,
                   mcause, mtval, mstatus and mip; MIE/MPIE through trap entry
                   and MRET; a second handler at a new mtvec, and mtvec's
                   MODE field (direct mode only)
  interrupts       timer and external interrupts with random line timing:
                   both causes and their priority, masking by mie and
                   mstatus.MIE, WFI, and a divide interrupted in flight (the
                   interrupt does not wait for the divider)
  xtrig_hazards    Xtrig instructions (P2.6) against every hazard, DYN after
                   frm writes, illegal forms, and fflags accrual read back
  xtrig_latency    every stub latency with back-pressure, and dependent Xtrig
                   instructions back to back at latency 1
  xtrig_masks      misa.X and the Xtrig operations the core implements: runs
                   in the full build and in builds with XTRIG_OP_MASK = 0 (no
                   coprocessor: every Xtrig word is illegal) and without
                   asin/acos
  random_programs  40 random programs of 300 instructions with every
                   instruction class, M, CSR and Xtrig heavy, with interrupts

The pytest entry point builds core_top_xu_tb once per XTRIG_OP_MASK in MASKS
(passed to the harness in the XTRIG_OP_MASK environment variable); the
builds with a reduced mask run only xtrig_masks.

Random tests are reproducible with COCOTB_RANDOM_SEED (doc/build_system.md).
"""

from __future__ import annotations

import itertools
import random
from collections import Counter
from pathlib import Path

import cocotb
import pytest

import rv32_ref as ref
from core_tb import (CSR_INIT, DATA_BASE, DATA_REG, TRAP_HANDLER, XTRIG, csr_hazard_program,
                     forwarding_distances, init_regs, random_program, random_xtrig, run_program,
                     xtrig_hazard_program, xtrig_mask_from_env, xu_forwarding, xu_hazard_program)
from rv32_iss import CSR, CSR_ADDRS, EBREAK, ECALL, IRQ_MEI, IRQ_MTI, MRET, WFI, Asm, csr_legal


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
        start = a.pc
        for addr in range(1024 * chunk, 1024 * (chunk + 1)):
            if addr in counters:
                continue                           # the counters have their own test
            a.csr("csrrs", 10, addr, 0)            # read only
            # mtvec keeps the handler's address: the illegal accesses trap to it.
            a.li(1, TRAP_HANDLER if addr == CSR["mtvec"] else rng.getrandbits(32))
            a.csr("csrrw", 11, addr, 1)            # write
            a.csr("csrrci", 12, addr, 3)           # read-modify-write with uimm
        a.halt()
        assert a.pc < TRAP_HANDLER
        h = await run_program(dut, a.assemble(), xu="units")
        traps.update((r.trap, r.name) for r in h.retired
                     if r.is_csr and start <= r.pc_rdata < TRAP_HANDLER)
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


# ---- Traps and interrupts (P2.5) ----------------------------------------------------------


SECOND_HANDLER = TRAP_HANDLER + 0x400


def trap_handler(base: int) -> Asm:
    """A handler that reads every trap CSR (each value checked by the ISS), skips
    the trapping instruction or returns to an interrupt's victim, and counts
    interrupts in x20. x1 is saved in mscratch; x20 and x21 belong to it."""
    h = Asm(base=base)
    h.csr("csrrw", 1, "mscratch", 1)
    h.csr("csrrs", 1, "mtval", 0)
    h.csr("csrrs", 1, "mstatus", 0)           # MPIE = MIE before the trap, MIE = 0
    h.csr("csrrs", 1, "mip", 0)
    h.csr("csrrs", 21, "mcause", 0)
    h.branch("blt", 21, 0, "intr")
    h.csr("csrrs", 1, "mepc", 0)
    h.addi(1, 1, 4)
    h.csr("csrrw", 0, "mepc", 1)
    h.jal(0, "return")
    h.label("intr")
    h.addi(20, 20, 1)
    h.label("return")
    h.csr("csrrw", 1, "mscratch", 1)
    h.word(MRET)
    return h


@cocotb.test()
async def trap_entry(dut):
    """Every exception through the trap unit: mepc, mcause, mtval, MIE/MPIE, MRET, mtvec."""
    rng = random.Random(cocotb.RANDOM_SEED)
    a = Asm()
    init_regs(a, rng, range(1, 31))
    init_csrs(a, rng)
    a.li(DATA_REG, DATA_BASE)

    def exceptions() -> None:
        a.word(0xFFFF_FFFF)                        # illegal: mtval = the word
        a.word(ECALL)
        a.word(EBREAK)                             # mtval = pc
        a.word(0xF145_1573)                        # write to a read-only CSR
        a.load("lw", 5, DATA_REG, 2)               # misaligned load: mtval = address
        a.store("sh", 5, DATA_REG, 1)
        a.addi(6, 0, 2)
        a.jalr(7, 6, 0)                            # misaligned target: mtval = target
        a.r("div", 8, 1, 2)
        a.word(ECALL)                              # traps while the divide's result forwards
        a.csr("csrrs", 9, "mstatus", 0)            # MIE restored by MRET, MPIE = 1

    for mie in (0, 1):                             # no interrupt line is raised
        a.csr("csrrsi" if mie else "csrrci", 0, "mstatus", 8)
        exceptions()
    # MRET with MPIE = 0: MIE <- 0, MPIE <- 1
    a.li(5, 1 << 3)
    a.csr("csrrw", 0, "mstatus", 5)                # MIE = 1, MPIE = 0
    a.auipc(5, 0)
    a.addi(5, 5, 16)
    a.csr("csrrw", 0, "mepc", 5)
    a.word(MRET)
    a.csr("csrrs", 9, "mstatus", 0)
    # A second handler at a new mtvec; MODE bits written as 1 read 0 (direct)
    a.li(5, SECOND_HANDLER | 1)
    a.csr("csrrw", 10, "mtvec", 5)
    a.csr("csrrs", 11, "mtvec", 0)
    exceptions()
    a.li(5, TRAP_HANDLER)
    a.csr("csrrw", 0, "mtvec", 5)
    a.word(ECALL)
    a.halt()
    first = trap_handler(TRAP_HANDLER).assemble()
    gap = (SECOND_HANDLER - TRAP_HANDLER) // 4 - len(first)
    handlers = first + [0] * gap + trap_handler(SECOND_HANDLER).assemble()
    h = await run_program(dut, a.assemble(), handler=handlers, xu="units")
    causes = Counter(r.cause for r in h.retired if r.trap)
    assert set(causes) == {0, 2, 3, 4, 6, 11}, causes
    assert sum(causes.values()) == 3 * 8 + 1, causes
    assert sum(1 for r in h.retired if r.pc_rdata == SECOND_HANDLER) == 8, "second handler"


@cocotb.test()
async def interrupts(dut):
    """Timer and external interrupts with random line timing, masking, WFI and divides."""
    rng = random.Random(cocotb.RANDOM_SEED)
    a = Asm()
    init_regs(a, rng, range(1, 20))
    init_csrs(a, rng)
    a.li(20, 0)                                    # interrupts taken (handler)
    a.li(DATA_REG, DATA_BASE)
    a.li(5, 1 << IRQ_MTI | 1 << IRQ_MEI)
    a.csr("csrrw", 0, "mie", 5)
    a.csr("csrrsi", 0, "mstatus", 8)
    # Work with long divides, multiplies, loads and WFI, interrupts enabled.
    for _ in range(150):
        a.r("div", 6, 1, 2)
        a.r("add", 7, 6, 3)
        a.r("mul", 8, 7, 4)
        a.xtrig(rng.choice([0, 1, 2, 4]), 11, 8)       # killed in flight by some interrupts
        a.load("lw", 9, DATA_REG, 4 * rng.randrange(64))
        a.store("sw", 8, DATA_REG, 4 * rng.randrange(64))
        a.word(WFI)
        a.csr("csrrs", 10, "mip", 0)
    # Only the timer enabled: external interrupts stay pending.
    a.li(5, 1 << IRQ_MTI)
    a.csr("csrrw", 0, "mie", 5)
    for _ in range(60):
        a.r("rem", 6, 1, 2)
        a.csr("csrrs", 10, "mip", 0)
    # Globally disabled: none taken.
    a.csr("csrrci", 0, "mstatus", 8)
    for _ in range(60):
        a.r("divu", 6, 1, 2)
        a.csr("csrrs", 10, "mip", 0)
    # Both enabled again: wait in a WFI loop for 20 more.
    a.li(5, 1 << IRQ_MTI | 1 << IRQ_MEI)
    a.csr("csrrw", 0, "mie", 5)
    a.addi(22, 20, 20)
    a.csr("csrrsi", 0, "mstatus", 8)
    a.label("wait")
    a.word(WFI)
    a.branch("blt", 20, 22, "wait")
    a.halt()
    h = await run_program(dut, a.assemble(), handler=trap_handler(TRAP_HANDLER).assemble(),
                          xu="units", p_irq=0.01, data_seed=rng.getrandbits(32))
    dut._log.info(f"stats: {dict(h.stats)}; port: {dict(h.xu_check.stats)}")
    assert h.stats[f"intr_{IRQ_MTI}"] > 20 and h.stats[f"intr_{IRQ_MEI}"] > 20, h.stats
    assert h.stats["intr_both"] > 0, h.stats
    assert h.xu_check.stats["kill_in_flight"] > 5, h.xu_check.stats
    # A divide waiting in EX is interrupted at once: the interrupt is taken the
    # cycle after the line rises (mip is registered), not after the divide.
    assert sum(1 for lat, _ in h.intr_latency if lat == 1) > 10, h.intr_latency


@cocotb.test()
async def random_programs(dut):
    """40 random programs of 300 instructions, M and CSR heavy, on the real units."""
    rng = random.Random(cocotb.RANDOM_SEED)
    totals: Counter = Counter()
    dist: Counter = Counter()
    xu_fwd: Counter = Counter()
    port: Counter = Counter()
    for _ in range(40):
        h = await run_program(dut, random_program(rng, 300, p_mul=0.10, p_div=0.05, p_csr=0.06,
                                                  p_xtrig=0.06, irq=True),
                              data_seed=rng.getrandbits(32), xu="units", p_irq=0.005)
        totals.update(h.stats)
        dist.update(forwarding_distances(h.retired))
        xu_fwd.update(xu_forwarding(h.retired))
        port.update(h.xu_check.stats)
    dut._log.info(f"gaps: {dict(totals)}; forwarding distances: {dict(dist)}; "
                  f"xu forwarding: {dict(xu_fwd)}; port: {dict(port)}")
    assert totals["xu_1"] > 800 and totals["xu_2"] > 400, totals
    for kind in ("seq_all", "taken_all", "load_use_1_all", "trap_all", "after_csr_write_all",
                 "seq+csr"):
        assert totals[kind] > 50, f"too few '{kind}' cases: {totals}"
    assert all(xu_fwd[k] > 60 for k in ("result_d1", "result_d2", "result_d3",
                                         "operand_d1", "operand_d2")), xu_fwd
    assert port["kill"] > 10, port
    assert totals[f"intr_{IRQ_MTI}"] + totals[f"intr_{IRQ_MEI}"] > 100, totals
    assert totals["mret_all"] > 100, totals
    assert totals[f"xu_{XTRIG}"] > 350, totals


# ---- Coprocessor port (P2.6) ------------------------------------------------------------


@cocotb.test()
async def xtrig_hazards(dut):
    """Xtrig with every hazard, DYN after frm writes, illegal forms, fflags read back."""
    rng = random.Random(cocotb.RANDOM_SEED)
    h = await run_program(dut, xtrig_hazard_program(rng).assemble(),
                          data_seed=rng.getrandbits(32), xu="units")
    n_ops = len(ref.XTRIG_OPS)
    assert h.stats[f"xu_{XTRIG}"] == 11 * n_ops, h.stats
    flags = [r.rd_wdata for r in h.retired if r.is_csr and (r.insn >> 20) == 0x001
             and r.rd_addr == 24]
    assert len(flags) == n_ops and all(flags), f"fflags read after each op: {flags}"


@cocotb.test()
async def xtrig_latency(dut):
    """Every stub latency with back-pressure; latency 1 without: one bubble per Xtrig."""
    rng = random.Random(cocotb.RANDOM_SEED)
    h = await run_program(dut, xtrig_hazard_program(rng).assemble(), xu="units",
                          data_seed=rng.getrandbits(32), stub_kw={"l_max": 8, "p_busy": 0.4})
    assert all(h.stats[f"xtrig_lat_{k}"] > 0 for k in range(1, 9)), h.stats
    assert h.stats["xu_req_wait"] > 20, h.stats
    a = Asm()
    init_regs(a, rng, range(1, 9))
    for _ in range(20):
        a.xtrig(0, 5, 1)
        a.xtrig(1, 6, 5)                  # dependent, back to back
        a.xtrig(5, 7, 6, 5)
        a.r("add", 8, 7, 6)
    a.halt()
    h = await run_program(dut, a.assemble(), xu="units", stub_kw={"p_busy": 0.0, "l_max": 1})
    gaps = [g for g, r in zip(h.gaps, h.retired) if r.xu is not None]
    assert set(gaps) == {2}, f"gaps of Xtrig instructions: {sorted(set(gaps))}"


@cocotb.test()
async def xtrig_masks(dut):
    """misa.X and which Xtrig operations are legal, for the core's XTRIG_OP_MASK."""
    rng = random.Random(cocotb.RANDOM_SEED)
    mask = xtrig_mask_from_env()
    a = xtrig_hazard_program(rng, halt=False)
    a.csr("csrrs", 1, "misa", 0)
    init_regs(a, rng, range(1, 31))
    for _ in range(200):
        random_xtrig(a, rng, lambda: rng.randint(0, 31))
    a.halt()
    h = await run_program(dut, a.assemble(), xu="units", data_seed=rng.getrandbits(32))
    misa = next(r.rd_wdata for r in h.retired if r.is_csr and r.insn >> 20 == 0x301)
    assert misa >> 23 & 1 == int(mask != 0), f"misa = {misa:#x}"
    ops = Counter(r.xu[1] for r in h.retired if r.xu is not None and r.xu[0] == XTRIG)
    expected = {op for op in ref.XTRIG_OPS if mask >> op & 1}
    assert set(ops) == expected, f"Xtrig ops executed: {dict(ops)}, mask {mask:#04x}"
    trapped = sum(1 for r in h.retired if r.trap and r.insn & 0x7F == 0x0B)
    assert trapped > (0 if mask else 100), trapped


# The core's XTRIG_OP_MASK in each build: a full coprocessor, none, and one
# without asin and acos (as test_decoder.py).
MASKS = {"all": ref.XTRIG_MASK_ALL, "none": 0b0000_0000, "no_asin_acos": 0b0011_0111}


@pytest.mark.parametrize("mask_name", list(MASKS))
def test_core_top(mask_name, monkeypatch):
    """Build core_top (in core_top_xu_tb) with RVFI on Verilator and run the cocotb tests above."""
    from cocotb_flow import run_cocotb

    block_dir = Path(__file__).resolve().parents[1]
    mask = MASKS[mask_name]
    monkeypatch.setenv("XTRIG_OP_MASK", str(mask))
    run_cocotb(
        block_dir=block_dir,
        toplevel="core_top_xu_tb",
        test_module="test_core_top",
        defines={"RISCV_FORMAL": 1},
        parameters={"MTVEC_RESET": TRAP_HANDLER, "XTRIG_OP_MASK": f"8'd{mask}"},
        extra_sources=[block_dir / "tb" / "core_top_xu_tb.sv"],
        build_name=f"core_top_{mask_name}",
        testcase=None if mask_name == "all" else "xtrig_masks",
    )
