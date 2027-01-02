"""Lock-step harness for the core's pipeline tests (tasks P2.2-P2.6).

Used by test_core_pipeline.py (core_pipeline with a Python xu stub) and by
test_core_top.py (core_top, with the real multiplier and divider, and the
stub coprocessor rtl/xu_stub.sv on its coprocessor port: the toplevel is
the wrapper tb/core_top_xu_tb.sv):

  - The harness models the instruction and data memories (synchronous,
    one-cycle read latency, instruction data held while imem_req_o is low).
    With core_pipeline it also plays the trap unit: trap_vector_i is either a
    fixed handler address or, in "skip" mode, the trapping instruction's
    PC + 4, so random programs can continue past any exception; for an
    interrupt it is the victim's own PC (it re-executes at once), and
    mret_target_i is the model CSR file's mepc. With core_top the trap unit
    is csr_unit: mtvec resets to TRAP_HANDLER, where the harness loads a
    handler that skips the trapping instruction (mepc + 4) or, for an
    interrupt, returns to the victim, preserving every register.
  - Interrupts (P2.5): with core_pipeline, irq_i is pulsed at random; with
    core_top, a device model raises timer_irq_i and ext_irq_i at random and
    lowers a line when its interrupt is taken (the acknowledge a handler
    would do at the source). Each interrupt taken is checked against the ISS
    (allowed by MIE, mie and the lines as mip saw them; MEI before MTI; at
    the victim's PC, the next instruction in program order), no instruction
    may commit while the ISS says an interrupt is pending and enabled, and
    the handler's first instruction retires exactly 5 cycles after it is
    taken (plus its xu wait).
  - The core is built with RISCV_FORMAL. Every retirement on RVFI is checked in
    lock-step against rv32_iss.Rv32Iss: all RVFI fields, so register values
    after forwarding (rs1/rs2_rdata), results, next PC, memory accesses and
    traps. Every trap_o pulse is checked against the ISS (cause, PC, mtval).
  - CSRs (P2.4): with core_top the ISS models the machine-mode CSRs
    (rv32_iss.MachineCsrs), so every CSR read is checked against the spec,
    counters included (mcycle exactly, from the cycle of EX). With
    core_pipeline, a CsrResponder answers the CSR port (read in EX, write at
    commit) with plain 32-bit registers, and the ISS uses the same model. The
    stub then returns random exception flags, and every commit is checked to
    report exactly its instruction's flags for fflags accrual (0 for any
    instruction not on the xu port).
  - The xu port is checked every cycle by xu_port.XuProtocolChecker (rules
    C1-C9 of the core, X1-X10 of the unit). With core_pipeline, an XuStub
    answers it with random request back-pressure and latency; with core_top,
    the checker watches the port inside the core, and the test drives the
    RTL stub coprocessor's latency and back-pressure at random each cycle.
  - Xtrig (P2.6): the stub coprocessor's result (rv32_iss.xu_stub_result)
    is what the ISS expects in rd, so a wrong operand, op or rounding mode,
    or a result written to the wrong place, fails the lock-step check. With
    core_pipeline the decoder's frm_i is the CsrResponder's frm; with
    core_top, fflags accrual is checked by every read of fflags/fcsr.
  - Timing is checked exactly: the number of cycles between two retirements
    must be 1; 3 for a reader right after a load and 2 for a reader one
    instruction later (load data reaches readers through the register file,
    AD10); 3 after a taken branch or jump (2 bubbles); 4 after a trap (3
    bubbles); for a CSR instruction at least 2 (it waits for EX to empty), and
    3 after a CSR write (the next instruction waits for its commit); 4 after
    MRET; 5 from an interrupt being taken; plus,
    for an instruction on the xu port, the cycles the unit
    kept it waiting: W + L, the cycles of request back-pressure and the
    latency (for core_top, L = 3 for a multiply and 35 for a divide, W = 0;
    for Xtrig, W and L as the test drove the stub).
    An unnecessary stall or a missing one fails the test.
  - Each request on the xu port is checked against the ISS: the unit, the
    operation, the rounding mode (resolved) and the operand values of the
    instruction that retires.
  - Every fetch address is 4-byte aligned, also on a squashed (wrong) path.
  - At the end, the data memory seen by the core equals the ISS's.

Random tests are reproducible with COCOTB_RANDOM_SEED (doc/build_system.md).
"""

from __future__ import annotations

import os
import random
from collections import Counter

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ReadOnly, RisingEdge, Timer

import rv32_ref as ref
from rv32_iss import (CSR, EBREAK, ECALL, FENCE, HALT_WORD, IRQ_MEI, IRQ_MTI, MRET, WFI, Asm,
                      MachineCsrs, Memory, PlainCsrs, Retire, Rv32Iss, reads_for_stall,
                      xu_stub_result)
from xu_port import XuProtocolChecker, XuSignals, XuStub

CLK_PERIOD_NS = 10
RESET_PC = 0x0000_0000
TRAP_HANDLER = 0x0000_8000     # fixed-vector mode; core_top's MTVEC_RESET
DATA_BASE = 0x0001_0000        # data region (never executed)
DATA_WORDS = 1024
DATA_REG = 31                  # random programs keep the data base here
JALR_REG = 30                  # and use this one only as a JALR base

# Latency of the real units in core_top (mul_unit.sv, div_unit.sv).
UNIT_LATENCY = {ref.XU["MUL"]: 3, ref.XU["DIV"]: 35}
XU_L_MAX = max(UNIT_LATENCY.values())
XTRIG = ref.XU["XTRIG"]
STUB_L_MAX = 8                 # core_top_xu_tb's STUB_L_MAX (xu_stub's L_MAX)


def xu_compute(unit: int, op: int, a: int, b: int, rm: int) -> tuple[int, int]:
    """What a correct unit returns: the M result, or the stub coprocessor's."""
    if unit == XTRIG:
        return xu_stub_result(op, rm, a, b)
    names = {ref.XU["MUL"]: ref.MUL_OPS, ref.XU["DIV"]: ref.DIV_OPS}
    if unit not in names or op >= 4 or rm != 0:
        raise AssertionError(f"xu request to unit {unit} with op {op}, rm {rm}")
    return ref.muldiv(names[unit][op], a, b), 0


def xtrig_mask_from_env() -> int:
    """The XTRIG_OP_MASK the core under test was built with (pytest sets it)."""
    return int(os.environ.get("XTRIG_OP_MASK", str(ref.XTRIG_MASK_ALL)))


def pick_latency(rng: random.Random, l_max: int) -> int:
    """A stub latency, favouring the extremes: 1 (back-to-back) and l_max."""
    k = rng.random()
    if k < 0.3:
        return 1
    if k < 0.45:
        return l_max
    return rng.randint(1, l_max)


def skip_handler() -> list[int]:
    """The default trap handler for core_top: resume after the trapping
    instruction, or at the victim of an interrupt. x1 is saved in mscratch."""
    h = Asm(base=TRAP_HANDLER)
    h.csr("csrrw", 1, "mscratch", 1)
    h.csr("csrrs", 1, "mcause", 0)
    h.branch("blt", 1, 0, "return")        # interrupt (mcause bit 31): return to mepc
    h.csr("csrrs", 1, "mepc", 0)
    h.addi(1, 1, 4)
    h.csr("csrrw", 0, "mepc", 1)
    h.label("return")
    h.csr("csrrw", 1, "mscratch", 1)
    h.word(MRET)
    return h.assemble()


# ---- CSR port responder (core_pipeline) ----------------------------------------------------


class CsrResponder:
    """Answers core_pipeline's CSR port with plain registers (rv32_iss.PlainCsrs).

    The read data follows csr_addr_o (a register output) combinationally; a
    write on the commit port takes effect at the clock edge.
    """

    def __init__(self, dut) -> None:
        self.dut = dut
        self.csrs = PlainCsrs()
        self.pending: tuple[int, int] | None = None
        self.commit_flags: list[int] = []      # fflags_o of each commit, in order

    def reset(self) -> None:
        self.dut.csr_rdata_i.value = 0
        self.dut.frm_i.value = 0

    def sample(self) -> None:
        dut = self.dut
        self.pending = None
        if int(dut.csr_we_o.value):
            self.pending = (int(dut.csr_waddr_o.value), int(dut.csr_wdata_o.value))
        if int(dut.commit_o.value):
            self.commit_flags.append(int(dut.fflags_o.value))
        else:
            assert int(dut.fflags_o.value) == 0, "fflags_o without a commit"

    def drive(self) -> None:
        if self.pending is not None:
            self.csrs.write(*self.pending, None)
        self.dut.csr_rdata_i.value = self.csrs.read(int(self.dut.csr_addr_o.value), None)
        self.dut.frm_i.value = self.csrs.frm()


# ---- Stub coprocessor controls (core_top) ---------------------------------------------------


class RtlStubDriver:
    """Drives core_top_xu_tb's stub controls and records, for each Xtrig
    request, the cycles it waited for req_ready (W) and its latency (L).

    Each cycle the stub gets a random latency for a request accepted in that
    cycle, and, with probability p_busy, request back-pressure, but never for
    more than max_req_wait cycles of one request in a row.
    """

    def __init__(self, dut, rng: random.Random, *, l_max: int = STUB_L_MAX,
                 p_busy: float = 0.3, max_req_wait: int = 3) -> None:
        self.dut, self.rng = dut, rng
        self.l_max, self.p_busy, self.max_req_wait = l_max, p_busy, max_req_wait
        self.latency = 1
        self.req_wait = 0
        self.done: list[tuple[int, int]] = []     # (W, L) of each Xtrig request handshake

    def reset(self) -> None:
        self.dut.stub_latency_i.value = 1
        self.dut.stub_stall_i.value = 0
        self.req_wait = 0

    def sample(self, s) -> None:
        if s.rst or s.kill:
            self.req_wait = 0
            return
        if s.unit != XTRIG:
            return
        if s.req_valid and not s.req_ready:
            self.req_wait += 1
        if s.req_fire:
            self.done.append((self.req_wait, self.latency))
            self.req_wait = 0

    def drive(self) -> None:
        self.latency = pick_latency(self.rng, self.l_max)
        stall = self.req_wait < self.max_req_wait and self.rng.random() < self.p_busy
        self.dut.stub_latency_i.value = self.latency
        self.dut.stub_stall_i.value = int(stall)


# ---- Harness ------------------------------------------------------------------------------


class Harness:
    """One program run on the core.

    Args:
        program:    words at RESET_PC.
        trap_mode:  core_pipeline: "skip" (vector = trapping PC + 4) or "fixed"
                    (TRAP_HANDLER). core_top: mtvec (reset to TRAP_HANDLER).
        handler:    words at TRAP_HANDLER (core_top default: skip_handler()).
        p_irq:      per cycle, the probability of an irq_i pulse (core_pipeline)
                    or of raising each low interrupt line (core_top).
        xu:         "stub" (core_pipeline: XuStub on the xu port) or "units"
                    (core_top_xu_tb: the real units and the RTL stub
                    coprocessor, the port watched inside the core).
        stub_kw:    XuStub or RtlStubDriver options (l_max, p_busy,
                    max_req_wait); RtlStubDriver's l_max is at most STUB_L_MAX.
        xtrig_mask: the core's XTRIG_OP_MASK (the ISS's legality rules);
                    default: the XTRIG_OP_MASK environment variable, which
                    the pytest entry points set for each build, else all.
    """

    def __init__(self, dut, program: list[int], *, trap_mode: str = "skip",
                 handler: list[int] | None = None, data_seed: int = 1, xu: str = "stub",
                 stub_kw: dict | None = None, p_irq: float = 0.0,
                 xtrig_mask: int | None = None) -> None:
        if xtrig_mask is None:
            xtrig_mask = xtrig_mask_from_env()
        self.dut = dut
        self.units = xu == "units"
        self.mem = Memory()
        self.mem.load_program(RESET_PC, program)
        drng = random.Random(data_seed)
        self.mem.load_program(DATA_BASE, [drng.getrandbits(32) for _ in range(DATA_WORDS)])
        if handler is None and self.units:
            handler = skip_handler()
        if handler is not None:
            self.mem.load_program(TRAP_HANDLER, handler)
        self.trap_mode = trap_mode
        self.csr_port = CsrResponder(dut) if xu == "stub" else None
        # Interrupt lines: the value driven in each cycle (core_top: mip bits;
        # core_pipeline: irq_i).
        self.p_irq = p_irq
        self.irq_rng = random.Random(data_seed ^ 0x1A7)
        self.irq_lines = 0
        self.irq_hist: list[int] = []
        self.irq_raised: dict[int, int] = {}     # line -> cycle it went high
        self.irq_ack = 0
        self.intr_cycle: int | None = None       # an interrupt taken since the last retirement
        self.intr_latency: list[tuple[int, int]] = []   # (cycles from the line rising, victim pc)
        self.pipe = dut.u_core_top.u_core_pipeline if self.units else dut
        self.tp = self.pipe                                     # trap port
        if self.units:
            self.iss = Rv32Iss(self.mem.copy(), RESET_PC, None,
                               MachineCsrs(mtvec=TRAP_HANDLER, mip_at=self.mip_at,
                                           xtrig=xtrig_mask != 0), xtrig_mask)
        else:
            self.iss = Rv32Iss(self.mem.copy(), RESET_PC, self.vector, PlainCsrs(), xtrig_mask)
        self.retired: list[Retire] = []
        self.cycle = 0
        self.last_retire_cycle: int | None = None
        self.gaps: list[int | None] = []
        self.stats: Counter = Counter()
        self.pending_traps: list = []
        self.xu_mode = xu
        self.xu_requests: list = []      # (unit, op, rm, a, b) of each request handshake, in order
        kw = {"l_max": 6, "p_busy": 0.3, "max_req_wait": 3, **(stub_kw or {})}
        if xu == "stub":
            self.xu_sig = XuSignals.core(dut)
            frng = random.Random(data_seed ^ 0xF1A6)

            def compute(unit, op, a_, b_, rm):     # M: the result, with random flags
                data, flags = xu_compute(unit, op, a_, b_, rm)
                return data, flags if unit == XTRIG else frng.getrandbits(5)

            self.stub = XuStub(self.xu_sig, random.Random(data_seed ^ 0x5EED), compute, **kw)
            self.rtl_stub = None
            l_max = kw["l_max"]
        else:
            self.xu_sig = XuSignals.core(self.pipe, rst=dut.rst_i)
            self.stub = None
            kw["l_max"] = min(kw["l_max"], STUB_L_MAX)
            self.rtl_stub = RtlStubDriver(dut, random.Random(data_seed ^ 0x5EED), **kw)
            l_max = max(XU_L_MAX, STUB_L_MAX)
        m_ok = (lambda op: 0 <= op < 4, self.units)            # integer units: no flags (X8)
        x_ok = (lambda op: 0 <= op < 8 and xtrig_mask >> op & 1, False)
        self.xu_check = XuProtocolChecker(l_max=l_max, check_c9=True, name="xu port",
                                          per_unit={ref.XU["MUL"]: m_ok, ref.XU["DIV"]: m_ok,
                                                    XTRIG: x_ok})

    def vector(self, trap_pc: int) -> int:
        return (trap_pc + 4) & ref.MASK32 if self.trap_mode == "skip" else TRAP_HANDLER

    def mip_at(self, cycle: int) -> int:
        """mip in a cycle (core_top): the lines of the cycle before (registered)."""
        return self.irq_hist[cycle - 1] if 1 <= cycle <= len(self.irq_hist) else 0

    def irq_pending(self, cycle: int) -> bool:
        """An enabled interrupt is pending in `cycle`, by the ISS's CSR state."""
        if self.units:
            return self.iss.csrs.irq_cause(self.mip_at(cycle)) is not None
        return 0 <= cycle < len(self.irq_hist) and self.irq_hist[cycle] != 0

    def drive_irq(self) -> None:
        """After a clock edge: the interrupt lines for the new cycle."""
        rng, dut = self.irq_rng, self.dut
        if self.units:
            for line in (IRQ_MTI, IRQ_MEI):
                bit = 1 << line
                if self.irq_ack == line:
                    self.irq_lines &= ~bit
                elif not self.irq_lines & bit and rng.random() < self.p_irq:
                    self.irq_lines |= bit
                    self.irq_raised[line] = self.cycle
            self.irq_ack = 0
            dut.timer_irq_i.value = self.irq_lines >> IRQ_MTI & 1
            dut.ext_irq_i.value = self.irq_lines >> IRQ_MEI & 1
        else:
            # As csr_unit clears mstatus.MIE on trap entry: no new interrupt
            # until the handler's first instruction has retired.
            self.irq_lines = int(self.intr_cycle is None and rng.random() < self.p_irq)
            dut.irq_i.value = self.irq_lines

    def take_interrupt(self) -> None:
        """The core takes an interrupt in this cycle: check it and enter it in the ISS."""
        t, iss = self.cycle, self.iss
        pc = int(self.tp.trap_pc_o.value)
        assert pc == iss.pc, (f"cycle {t}: interrupt taken at pc {pc:#x}; the next "
                              f"instruction in program order is at {iss.pc:#x}")
        if self.units:
            cause = iss.csrs.irq_cause(self.mip_at(t))
            assert cause is not None, f"cycle {t}: interrupt taken with none pending and enabled"
            mip = self.mip_at(t)
            if mip >> IRQ_MTI & 1 and mip >> IRQ_MEI & 1 and iss.csrs.mtie and iss.csrs.meie:
                self.stats["intr_both"] += 1             # priority: MEI first
            iss.interrupt(cause)
            self.irq_ack = cause
            self.intr_latency.append((t - self.irq_raised[cause], pc))
            self.stats[f"intr_{cause}"] += 1
        else:
            assert self.irq_hist[t], f"cycle {t}: interrupt taken without irq_i"
            iss.interrupt(IRQ_MEI, vector=pc)
            self.stats["intr"] += 1
        # Every instruction not yet retired is squashed: so are its xu operation
        # (killed if in flight) and its response, if any.
        self.xu_requests.clear()
        if self.stub is not None:
            self.stub.done.clear()
        if self.rtl_stub is not None:
            self.rtl_stub.done.clear()
        self.intr_cycle = t

    async def reset(self) -> None:
        dut = self.dut
        cocotb.start_soon(Clock(dut.clk_i, CLK_PERIOD_NS, unit="ns").start())
        dut.rst_i.value = 1
        dut.imem_rdata_i.value = 0
        dut.dmem_rdata_i.value = 0
        if self.units:
            dut.timer_irq_i.value = 0
            dut.ext_irq_i.value = 0
        else:
            dut.trap_vector_i.value = 0
            dut.mret_target_i.value = 0
            dut.irq_i.value = 0
        if self.stub is not None:
            self.stub.reset()
        if self.rtl_stub is not None:
            self.rtl_stub.reset()
        if self.csr_port is not None:
            self.csr_port.reset()
        for _ in range(3):
            await RisingEdge(dut.clk_i)
        await Timer(1, unit="ns")
        dut.rst_i.value = 0

    async def run(self, max_cycles: int = 200_000) -> list[Retire]:
        """Run until the program's halt instruction retires; check every cycle."""
        await self.reset()
        dut = self.dut
        while True:
            await ReadOnly()
            imem_req = int(dut.imem_req_o.value)
            imem_addr = int(dut.imem_addr_o.value)
            dmem_req = int(dut.dmem_req_o.value)
            dmem = (int(dut.dmem_we_o.value), int(dut.dmem_be_o.value),
                    int(dut.dmem_addr_o.value), int(dut.dmem_wdata_o.value))
            xs = self.xu_sig.read()
            self.xu_check.check(xs)
            if xs.req_fire:
                self.xu_requests.append((xs.unit, xs.req_op, xs.req_rm, xs.req_a, xs.req_b))
            if self.stub is not None:
                self.stub.sample(xs)
            if self.rtl_stub is not None:
                self.rtl_stub.sample(xs)
            if self.csr_port is not None:
                self.csr_port.sample()
            self.irq_hist.append(self.irq_lines)
            # The instruction in WB retires before the one raising trap_o in MEM
            # (or taken by an interrupt in MEM or EX).
            done = self.check_retirement()
            if int(self.tp.trap_o.value) and int(self.tp.trap_intr_o.value):
                self.take_interrupt()
            else:
                trap = self.sample_trap()
                if trap is not None:
                    self.pending_traps.append(trap)
            await RisingEdge(dut.clk_i)
            self.cycle += 1
            if done:
                break
            if self.cycle >= max_cycles:
                tail = [(hex(r.pc_rdata), r.name, r.trap) for r in self.retired[-8:]]
                raise AssertionError(f"no halt after {max_cycles} cycles; last retired: {tail}")
            # Memories and the stub respond after the edge; the trap unit drives
            # the vector from the (registered) PC of the instruction now in MEM.
            await Timer(1, unit="ns")
            if imem_req:
                assert imem_addr % 4 == 0, f"fetch from misaligned address {imem_addr:#x}"
                dut.imem_rdata_i.value = self.mem.read(imem_addr)
            if dmem_req:
                we, be, addr, wdata = dmem
                assert addr % 4 == 0, f"dmem address {addr:#x} not word-aligned"
                if we:
                    self.mem.write(addr, wdata, be)
                else:
                    dut.dmem_rdata_i.value = self.mem.read(addr)
            self.drive_irq()
            if self.stub is not None:
                self.stub.drive()
            if self.rtl_stub is not None:
                self.rtl_stub.drive()
            if self.csr_port is not None:
                self.csr_port.drive()
                # The trap unit: trap_pc_o comes from registers. With irq_i high,
                # a trap taken now is an interrupt: its victim re-executes.
                trap_pc = int(dut.trap_pc_o.value)
                dut.trap_vector_i.value = trap_pc if self.irq_lines else self.vector(trap_pc)
                dut.mret_target_i.value = self.csr_port.csrs.mret()
        assert not self.xu_requests, f"xu requests with no retirement: {self.xu_requests}"
        # Kinds without the "+csr" suffix: every gap of that kind.
        for kind, n in list(self.stats.items()):
            if kind.endswith("+csr"):
                self.stats[kind[:-4] + "_all"] += n
        for kind in ("seq", "taken", "trap", "load_use_1", "load_use_2", "after_csr_write",
                     "mret"):
            self.stats[kind + "_all"] += self.stats[kind]
        self.check_memory()
        return self.retired

    def sample_trap(self):
        tp = self.tp
        if int(tp.trap_o.value):
            return (int(tp.trap_cause_o.value), int(tp.trap_pc_o.value),
                    int(tp.trap_tval_o.value))
        return None

    def check_retirement(self) -> bool:
        dut = self.dut
        if not int(dut.rvfi_valid_o.value):
            return False
        # It committed in the previous cycle: no interrupt may have been pending.
        assert not self.irq_pending(self.cycle - 1), (
            f"cycle {self.cycle - 1}: an instruction committed (pc {self.iss.pc:#x}) while an "
            f"enabled interrupt was pending")
        # The retiring instruction was in EX two cycles ago (a CSR instruction
        # is never held in EX).
        exp = self.iss.step(ex_cycle=self.cycle - 2)
        got = {f: int(getattr(dut, f"rvfi_{f}_o").value) for f in Retire.RVFI_FIELDS}
        where = f"retirement {len(self.retired)} (pc {exp.pc_rdata:#010x}, {exp.name})"
        diffs = [f"{f}: got {got[f]:#x}, expected {getattr(exp, f):#x}"
                 for f in Retire.RVFI_FIELDS if got[f] != getattr(exp, f)]
        assert not diffs, f"{where}: " + "; ".join(diffs)
        assert int(dut.rvfi_order_o.value) == len(self.retired), f"{where}: rvfi_order"

        # A trap is reported on trap_o the cycle before it retires.
        if exp.trap:
            assert self.pending_traps, f"{where}: retired as trapped without trap_o"
            got_trap = self.pending_traps.pop(0)
            assert got_trap == (exp.cause, exp.pc_rdata, exp.tval), (
                f"{where}: trap port (cause, pc, tval) = {got_trap}, expected "
                f"{(exp.cause, exp.pc_rdata, exp.tval)}")
        assert not self.pending_traps, f"{where}: trap_o raised for an instruction that did not trap"

        extra, flags = self.check_xu(exp, where)
        if self.csr_port is not None and not exp.trap:
            assert self.csr_port.commit_flags, f"{where}: retired without a commit"
            got_flags = self.csr_port.commit_flags.pop(0)
            assert got_flags == flags, f"{where}: committed fflags {got_flags:#x}, expected {flags:#x}"
        self.check_timing(exp, where, extra)
        self.retired.append(exp)
        return exp.insn == HALT_WORD

    def check_xu(self, exp: Retire, where: str) -> tuple[int, int]:
        """Match an xu instruction with its request; return the cycles it waited in
        EX and the exception flags of its response."""
        # Requests are matched in order; one made for an instruction that does
        # not retire (squashed) mismatches the next xu retirement or is left
        # over at the end of the run.
        if exp.xu is None:
            return 0, 0
        assert self.xu_requests, f"{where}: retired without an xu request"
        unit, op, rm, a, b = self.xu_requests.pop(0)
        rs1 = self.iss_operand(exp, 1)
        rs2 = self.iss_operand(exp, 2)
        assert (unit, op, rm, a, b) == (*exp.xu, exp.xu_rm, rs1, rs2), (
            f"{where}: xu request (unit, op, rm, a, b) = {(unit, op, rm, hex(a), hex(b))}, "
            f"expected {(*exp.xu, exp.xu_rm, hex(rs1), hex(rs2))}")
        self.stats[f"xu_{unit}"] += 1
        if self.stub is not None:
            done = self.stub.done.pop(0)
            assert done.rsp_wait == 0, f"{where}: the core held rsp_ready low"
            self.stats["xu_req_wait"] += done.req_wait
            if unit == XTRIG:
                assert done.flags == exp.flags, f"{where}: stub flags differ from the ISS's"
                self.stats[f"xtrig_lat_{done.latency}"] += 1
            return done.req_wait + done.latency, done.flags
        if unit == XTRIG:
            assert self.rtl_stub.done, f"{where}: no Xtrig request recorded"
            wait, lat = self.rtl_stub.done.pop(0)
            self.stats["xu_req_wait"] += wait
            self.stats[f"xtrig_lat_{lat}"] += 1
            return wait + lat, exp.flags
        return UNIT_LATENCY[unit], 0

    @staticmethod
    def iss_operand(exp: Retire, n: int) -> int:
        return exp.rs1_rdata if n == 1 else exp.rs2_rdata

    def check_timing(self, exp: Retire, where: str, extra: int = 0) -> None:
        """Check the cycles since the previous retirement against the pipeline's timing.

        Load data is never forwarded (AD10): a reader waits in ID until the
        load is in WB. Right after the load that is 2 bubbles; with one
        instruction in between, 1 bubble, unless that instruction stalled
        itself (the load is then already in WB) or overwrote the register
        (its value is forwarded instead). An xu instruction adds `extra`
        cycles: those it waited in EX for its unit.
        """
        gap = None if self.last_retire_cycle is None else self.cycle - self.last_retire_cycle
        if self.intr_cycle is not None:
            # The handler's first instruction, fetched after the interrupt.
            gap = self.cycle - self.intr_cycle
            self.intr_cycle = None
            self.stats["intr_gap"] += 1
            assert gap == 5 + extra, (f"{where}: {gap} cycles after the interrupt was taken, "
                                      f"expected {5 + extra}")
        elif gap is not None:
            prev = self.retired[-1]
            prev2 = self.retired[-2] if len(self.retired) >= 2 else None
            regs, exact = reads_for_stall(exp.insn)
            near = prev.load_rd                                   # load right before
            far = 0                                               # load two before
            if prev2 is not None and prev2.load_rd and self.gaps[-1] == 1 \
                    and prev.rd_addr != prev2.load_rd:
                far = prev2.load_rd
            if prev.trap:
                allowed, kind = {4}, "trap"
            elif prev.mret:
                allowed, kind = {4}, "mret"
            elif prev.redirect:
                allowed, kind = {3}, "taken"
            elif not exact and (near or far):
                allowed, kind = ({1, 2, 3} if near else {1, 2}), "load_then_illegal"
            elif near and near in regs:
                allowed, kind = {3}, "load_use_1"
            elif far and far in regs:
                allowed, kind = {2}, "load_use_2"
            else:
                allowed, kind = {1}, "seq"
            if prev.csr_wr and not prev.trap:
                allowed, kind = {3}, "after_csr_write"
            if exp.is_csr:
                allowed, kind = {max(g, 2) for g in allowed}, kind + "+csr"
            self.stats[kind] += 1
            if extra:
                self.stats["xu_wait"] += 1
            allowed = {g + extra for g in allowed}
            assert gap in allowed, (
                f"{where}: {gap} cycles after the previous retirement ({prev.name} at "
                f"{prev.pc_rdata:#010x}), expected {sorted(allowed)} ({kind}"
                f"{f', with {extra} xu cycles' if extra else ''})")
        self.gaps.append(gap)
        self.last_retire_cycle = self.cycle

    def check_memory(self) -> None:
        for i in range(DATA_WORDS):
            addr = DATA_BASE + 4 * i
            assert self.mem.read(addr) == self.iss.mem.read(addr), (
                f"data memory at {addr:#x}: core wrote {self.mem.read(addr):#010x}, "
                f"ISS has {self.iss.mem.read(addr):#010x}")


async def run_program(dut, program: list[int], **kwargs) -> Harness:
    h = Harness(dut, program, **kwargs)
    await h.run()
    return h


def init_regs(a: Asm, rng: random.Random, regs=range(1, 32)) -> None:
    """Give registers known values. The register file is not reset, so every
    program writes each register before it reads it (the ISS starts at 0)."""
    for r in regs:
        a.li(r, rng.getrandbits(32))


def zero_regs(a: Asm) -> None:
    for r in range(1, 32):
        a.addi(r, 0, 0)


def forwarding_distances(retired: list[Retire]) -> Counter:
    """How far back (in retirements) each source's producer was: 1, 2, 3 or more."""
    c: Counter = Counter()
    last_write: dict[int, int] = {}
    for n, r in enumerate(retired):
        for rs in {r.rs1_addr, r.rs2_addr} - {0}:
            if rs in last_write:
                c[min(n - last_write[rs], 4)] += 1
        if r.rd_addr:
            last_write[r.rd_addr] = n
        if r.trap or r.redirect:
            last_write = {k: v - 10 for k, v in last_write.items()}  # flush breaks adjacency
    return c


def xu_forwarding(retired: list[Retire]) -> Counter:
    """Uses of an xu result at distance 1, 2, 3 (by the next retirements), and
    xu instructions whose operands came from distance 1 or 2."""
    c: Counter = Counter()
    last_write: dict[int, tuple[int, bool]] = {}
    for n, r in enumerate(retired):
        for rs in {r.rs1_addr, r.rs2_addr} - {0}:
            if rs in last_write:
                at, from_xu = last_write[rs]
                d = n - at
                if from_xu and d <= 3:
                    c[f"result_d{d}"] += 1
                if r.xu is not None and d <= 2:
                    c[f"operand_d{d}"] += 1
        if r.rd_addr:
            last_write[r.rd_addr] = (n, r.xu is not None)
        if r.trap or r.redirect:
            last_write = {k: (v - 10, x) for k, (v, x) in last_write.items()}
    return c


# ---- Programs -------------------------------------------------------------------------------


def xu_hazard_program(rng: random.Random) -> Asm:
    """M instructions against every hazard the pipeline handles."""
    a = Asm()
    init_regs(a, rng, range(1, 31))
    a.li(DATA_REG, DATA_BASE)
    for op in ("mul", "mulh", "mulhsu", "mulhu", "div", "divu", "rem", "remu"):
        # Operands forwarded at issue: from MEM (distance 1) and WB (distance 2)
        a.addi(5, 1, 3)
        a.addi(6, 2, -7)
        a.r(op, 7, 5, 6)              # rs1 from WB, rs2 from MEM
        a.r(op, 8, 7, 5)              # rs1 = the previous M result (from MEM)
        # The result to every kind of consumer, at distance 1, 2 and 3
        a.r("add", 9, 8, 7)           # ALU, distance 1 and 2
        a.r(op, 10, 3, 4)
        a.store("sw", 10, DATA_REG, 4)    # store data, distance 1
        a.r(op, 11, 3, 4)
        a.i("andi", 11, 11, 0x3FC)
        a.r("add", 11, 11, DATA_REG)
        a.r(op, 12, 1, 2)
        a.load("lw", 13, 11, 0)       # address from an ALU result (no M dependence)
        a.branch("beq", 12, 12, a.pc + 8)  # branch on the M result: taken
        a.nop()
        # Load-use into an M instruction: 2 bubbles, then issue
        a.load("lw", 14, DATA_REG, 8)
        a.r(op, 15, 14, 3)
        a.load("lw", 16, DATA_REG, 12)
        a.nop()
        a.r(op, 17, 4, 16)
        # Back-to-back, independent and dependent; to x0; a multiply then a divide
        a.r(op, 18, 1, 2)
        a.r(op, 19, 3, 4)
        a.r(op, 0, 18, 19)
        a.r("mul", 20, 18, 19)
        a.r("div", 21, 20, 19)
        a.r("add", 22, 21, 20)        # distance 1 and 2, both M results
        # Division special cases with forwarded operands
        a.addi(23, 0, 0)
        a.r(op, 24, 1, 23)            # by zero
        a.li(25, 0x8000_0000)
        a.addi(26, 0, -1)
        a.r(op, 27, 25, 26)           # signed overflow
    a.halt()
    return a


def xtrig_hazard_program(rng: random.Random, halt: bool = True) -> Asm:
    """Xtrig instructions (P2.6) against every hazard the pipeline handles.

    For each operation: operands forwarded into the request, dependent Xtrig
    instructions back to back (the interlock: each waits in ID until the
    previous result can be forwarded from MEM), the result forwarded to ALU,
    store, branch, M and CSR consumers, load-use into an Xtrig instruction,
    and the rounding mode: static, and DYN right after a write to frm (it
    waits in ID until the write commits, then decodes with the new frm),
    with frm = 5 (DYN illegal, rule I5). Illegal forms: a reserved rm,
    rs2 != 0 on a one-operand op, a reserved op. The flags accrued into
    fflags are read and cleared after each operation (core_top).
    """
    a = Asm()
    init_regs(a, rng, range(1, 31))
    a.li(DATA_REG, DATA_BASE)
    a.csr("csrrwi", 0, "frm", 0)
    a.csr("csrrwi", 0, "fflags", 0)
    a.csr("csrrw", 0, "mscratch", 0)      # not reset by the core
    for op in ref.XTRIG_OPS:
        def b(r: int) -> int:             # rs2: only atan2 has a second operand
            return r if op == 5 else 0
        a.addi(5, 1, 3)
        a.addi(6, 2, -7)
        a.xtrig(op, 7, 5, b(6))           # rs1 from WB, rs2 from MEM
        a.xtrig(op, 8, 7, b(5))           # rs1 = the previous Xtrig result
        a.xtrig(op, 9, 8, b(8))           # and again
        a.r("add", 10, 9, 8)              # distance 1 and 2
        a.xtrig(op, 11, 3, b(4), rm=1)
        a.store("sw", 11, DATA_REG, 4)    # store data, distance 1
        a.xtrig(op, 12, 1, b(2), rm=4)
        a.branch("beq", 12, 12, a.pc + 8) # taken, on the result
        a.nop()
        a.load("lw", 14, DATA_REG, 8)
        a.xtrig(op, 15, 14, b(3))         # load-use
        a.xtrig(op, 16, 1, b(2), rm=3)
        a.r("mul", 17, 16, 16)            # Xtrig -> M
        a.r("div", 18, 17, 3)
        a.xtrig(op, 19, 18, b(18))        # M -> Xtrig
        a.xtrig(op, 0, 19, b(1))          # to x0
        a.csr("csrrw", 20, "mscratch", 19)    # the result as a CSR write operand
        a.csr("csrrwi", 0, "frm", rng.randint(1, 4))
        a.xtrig(op, 21, 20, b(1))         # DYN with the new frm
        a.csr("csrrwi", 0, "frm", 5)
        a.xtrig(op, 22, 21, b(1))         # DYN with frm = 5: illegal
        a.xtrig(op, 23, 21, b(1), rm=2)   # static: legal
        a.csr("csrrwi", 0, "frm", 0)
        a.csr("csrrs", 24, "fflags", 0)   # flags accrued so far
        a.csr("csrrwi", 0, "fflags", 0)
        a.xtrig(op, 25, 1, b(2), rm=5)    # reserved rm: illegal
        if op != 5:
            a.xtrig(op, 26, 1, 2)         # rs2 != 0 on a one-operand op: illegal
    a.xtrig(3, 27, 1, 0)                  # reserved op: illegal
    if halt:
        a.halt()
    return a


def csr_hazard_program(rng: random.Random, csrs=("mscratch", "mtval")) -> Asm:
    """CSR instructions against every hazard the pipeline handles.

    Each CSR instruction serialises (it waits for EX to empty) and a CSR write
    holds the next instruction until it has committed; the harness checks the
    exact gaps. The values go through forwarding both ways: a CSR write
    operand from MEM, WB, a load and an M result; a CSR result to ALU, M,
    store and CSR consumers.
    """
    a = Asm()
    init_regs(a, rng, range(1, 31))
    a.li(DATA_REG, DATA_BASE)
    for name in CSR_INIT:
        a.csr("csrrw", 0, name, rng.randint(1, 29))
    for csr in csrs:
        a.addi(5, 1, 7)
        a.csr("csrrw", 6, csr, 5)          # right after an ALU instruction; rs1 from MEM
        a.csr("csrrs", 7, csr, 0)          # read right after the write
        a.r("add", 8, 7, 6)                # CSR results at distance 1 and 2
        a.load("lw", 9, DATA_REG, 0)
        a.csr("csrrw", 10, csr, 9)         # load-use into a CSR write
        a.csr("csrrc", 11, csr, 1)
        a.csr("csrrs", 12, csr, 2)
        a.csr("csrrwi", 13, csr, 21)
        a.csr("csrrsi", 0, csr, 5)
        a.csr("csrrci", 14, csr, 0)        # uimm = 0: reads only
        a.r("mul", 15, 14, 13)             # CSR results into an M instruction
        a.csr("csrrw", 16, csr, 15)        # the M result into a CSR write
        a.store("sw", 16, DATA_REG, 4)     # a CSR result as store data
        a.branch("beq", 16, 16, a.pc + 8)  # taken: the CSR write behind it is squashed
        a.csr("csrrw", 0, csr, 1)
        a.csr("csrrs", 17, csr, 0)
        a.word(0xF145_1573)                # csrrw a0, mhartid, a0: illegal (read-only)
        a.csr("csrrs", 18, "mhartid", 0)   # reading a read-only CSR is legal
        a.csr("csrrw", 19, csr, 18)
        a.csr("csrrw", 20, csr, 19)        # back-to-back writes
        a.csr("csrrw", 21, csr, 20)
    a.halt()
    return a


# ---- Random programs -----------------------------------------------------------------------

POOL = [1, 2, 3, 4, 5, 6, 7, 8]
R_OPS = ["add", "sub", "sll", "slt", "sltu", "xor", "srl", "sra", "or", "and"]
I_OPS = ["addi", "slti", "sltiu", "xori", "ori", "andi", "slli", "srli", "srai"]
# Words that trap: ECALL, EBREAK, Xtrig with a reserved op (funct7 = 3, rule
# I1), a write to a read-only CSR (csrrw a0, mhartid, a0), an access to a CSR
# that does not exist (csrr a0, 0x7C0), and illegal words.
TRAP_WORDS = [ECALL, EBREAK, 0xF145_1573, 0x7C00_2573, 0x0600_850B, 0x0000_0000, 0xFFFF_FFFF]

# CSRs the random programs access: the writable ones (initialised first, as
# the core does not reset them), counters, read-only ones (a write traps), a
# read-zero counter, and a CSR that does not exist (traps). mtvec is only
# read: with core_top it holds the trap handler's address (reset value).
CSR_INIT = ["mscratch", "mepc", "mcause", "mtval"]
CSR_POOL = (["mscratch", "mepc", "mcause", "mtval", "mtvec", "fflags", "frm", "fcsr",
             "mstatus", "mie", "mip", "misa", "mstatush", "mcountinhibit",
             "mcycle", "mcycleh", "minstret", "minstreth", "cycle", "instret", "cycleh",
             "instreth", "mhartid", "mvendorid"] + [0xB05, 0x7C0])
CSR_OPS = ["csrrw", "csrrs", "csrrc", "csrrwi", "csrrsi", "csrrci"]


def random_csr(a: Asm, rng: random.Random, reg) -> None:
    """One random CSR instruction (rs1/uimm = 0 sometimes, so some only read)."""
    name = rng.choice(CSR_OPS)
    src = 0 if rng.random() < 0.25 else (rng.randint(1, 31) if name.endswith("i") else reg())
    csr = rng.choice(CSR_POOL)
    if csr == "mtvec":
        name, src = "csrrs", 0
    a.csr(name, reg(), csr, src)


def random_xtrig(a: Asm, rng: random.Random, reg, legal_only: bool = False) -> None:
    """One random Xtrig instruction: mostly legal (an op of the full set, a
    static rounding mode or DYN, rs2 = 0 on a one-operand op), else with a
    reserved op or rm, or rs2 != 0 on a one-operand op (illegal, rules I1-I4;
    an op the core's XTRIG_OP_MASK leaves out is illegal too). DYN is legal
    only while frm <= 4 (I5), which the random frm/fcsr writes change."""
    k = 1.0 if legal_only else rng.random()
    op = rng.choice(list(ref.XTRIG_OPS)) if k > 0.04 else 3
    rm = rng.choice([0, 1, 2, 3, 4, 7, 7, 7]) if k > 0.02 else rng.choice([5, 6])
    two = op == 5
    rs2 = reg() if two or k < 0.06 else 0
    a.xtrig(op, reg(), reg(), rs2, rm)


def enable_interrupts(a: Asm) -> None:
    """mie.MTIE, mie.MEIE and mstatus.MIE set (uses x1)."""
    a.li(1, 1 << IRQ_MTI | 1 << IRQ_MEI)
    a.csr("csrrw", 0, "mie", 1)
    a.csr("csrrsi", 0, "mstatus", 8)


def random_program(rng: random.Random, length: int, *, p_mul: float = 0.0,
                   p_div: float = 0.0, p_csr: float = 0.0, p_xtrig: float = 0.0,
                   irq: bool = False) -> list[int]:
    """A random program that ends: every branch and jump goes forward.

    p_mul, p_div, p_csr and p_xtrig are the probabilities of a multiply, a
    divide, a CSR instruction and an Xtrig instruction (random_xtrig) instead
    of the RV32I mix at each instruction. With irq,
    interrupts are enabled first (core_top). MRET appears in a sequence that
    sets mepc to a forward target (with mstatus.MIE cleared, so an interrupt
    cannot overwrite mepc before the MRET).
    """
    a = Asm()
    init_regs(a, rng, range(1, 30))
    if p_csr or irq:
        for name in CSR_INIT:
            a.csr("csrrw", 0, name, rng.randint(1, 29))
    if irq:
        enable_interrupts(a)
    a.li(DATA_REG, DATA_BASE)
    a.li(JALR_REG, 0)
    start = len(a.words)

    def reg() -> int:
        return rng.choice(POOL) if rng.random() < 0.85 else rng.randint(0, 29)

    targets: set[int] = set()   # every branch/jump target, so none lands inside an AUIPC/JALR pair

    def fwd_target(max_skip: int = 6) -> int:
        t = a.pc + 4 * rng.randint(1, max_skip)
        targets.add(t)
        return t

    while len(a.words) - start < length:
        m = rng.random()
        if m < p_mul:
            a.r(rng.choice(ref.MUL_OPS), reg(), reg(), reg())
            continue
        if m < p_mul + p_div:
            a.r(rng.choice(ref.DIV_OPS), reg(), reg(), reg())
            continue
        if m < p_mul + p_div + p_csr:
            random_csr(a, rng, reg)
            continue
        if m < p_mul + p_div + p_csr + p_xtrig:
            random_xtrig(a, rng, reg)
            continue
        k = rng.random()
        if k < 0.22:
            a.r(rng.choice(R_OPS), reg(), reg(), reg())
        elif k < 0.40:
            a.i(rng.choice(I_OPS), reg(), reg(), rng.randint(-2048, 2047))
        elif k < 0.44:
            (a.lui if rng.random() < 0.5 else a.auipc)(reg(), rng.getrandbits(32))
        elif k < 0.58:
            name = rng.choice(list(ref.LOAD_OF))
            size = {"lb": 1, "lbu": 1, "lh": 2, "lhu": 2, "lw": 4}[name]
            off = rng.randrange(0, 2040, size) + (rng.randint(1, 3) if rng.random() < 0.05 else 0)
            a.load(name, reg(), DATA_REG, off)
        elif k < 0.68:
            name = rng.choice(["sb", "sh", "sw"])
            size = {"sb": 1, "sh": 2, "sw": 4}[name]
            off = rng.randrange(0, 2040, size) + (rng.randint(1, 3) if rng.random() < 0.05 else 0)
            a.store(name, reg(), DATA_REG, off)
        elif k < 0.82:
            target = fwd_target() + (2 if rng.random() < 0.04 else 0)
            a.branch(rng.choice(["beq", "bne", "blt", "bge", "bltu", "bgeu"]), reg(), reg(), target)
        elif k < 0.86:
            a.jal(reg(), fwd_target() + (2 if rng.random() < 0.04 else 0))
        elif k < 0.90:
            while a.pc + 4 in targets:  # a jump onto the JALR would skip its AUIPC
                a.nop()
            auipc_pc = a.pc
            a.auipc(JALR_REG, 0)
            # Offset from the AUIPC: 8 or more, so the JALR never jumps to itself.
            off = 4 * rng.randint(2, 7)
            targets.add(auipc_pc + off)
            a.jalr(reg(), JALR_REG, off + rng.choice([0, 0, 0, 1, 2]))
        elif k < 0.935:
            a.word(rng.choice(TRAP_WORDS))
        elif k < 0.95:
            # No target may land inside the sequence (mepc would be stale).
            while any(t in targets for t in range(a.pc + 4, a.pc + 20, 4)):
                a.nop()
            skip = 20 + 4 * rng.randint(0, 3)
            target = a.pc + skip
            a.auipc(JALR_REG, 0)
            a.addi(JALR_REG, JALR_REG, skip)
            a.csr("csrrci", 0, "mstatus", 8)
            a.csr("csrrw", 0, "mepc", JALR_REG)
            a.word(MRET)
            targets.add(target)
        else:
            a.word(rng.choice([WFI, FENCE]))
    # Forward targets past the end land on padding, then the halt.
    for _ in range(8):
        a.nop()
    a.halt()
    return a.assemble()
