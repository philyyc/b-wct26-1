"""Lock-step harness for the core's pipeline tests (tasks P2.2, P2.3).

Used by test_core_pipeline.py (core_pipeline with a Python xu stub) and by
test_core_top.py (core_top, with the real multiplier and divider):

  - The harness models the instruction and data memories (synchronous,
    one-cycle read latency, instruction data held while imem_req_o is low) and
    the trap unit: trap_vector_i is either a fixed handler address or, in
    "skip" mode, the trapping instruction's PC + 4, so random programs can
    continue past any exception.
  - The core is built with RISCV_FORMAL. Every retirement on RVFI is checked in
    lock-step against rv32_iss.Rv32Iss: all RVFI fields, so register values
    after forwarding (rs1/rs2_rdata), results, next PC, memory accesses and
    traps. Every trap_o pulse is checked against the ISS (cause, PC, mtval).
  - The xu port is checked every cycle by xu_port.XuProtocolChecker (rules
    C1-C9 of the core, X1-X10 of the unit). With core_pipeline, an XuStub
    answers it with random request back-pressure and latency; with core_top,
    the checker watches the port inside the core.
  - Timing is checked exactly: the number of cycles between two retirements
    must be 1; 3 for a reader right after a load and 2 for a reader one
    instruction later (load data reaches readers through the register file,
    AD10); 3 after a taken branch or jump (2 bubbles); 4 after a trap (3
    bubbles); plus, for an instruction on the xu port, the cycles the unit
    kept it waiting: W + L, the cycles of request back-pressure and the
    latency (for core_top, L = 3 for a multiply and 35 for a divide, W = 0).
    An unnecessary stall or a missing one fails the test.
  - Each request on the xu port is checked against the ISS: the unit, the
    operation and the operand values of the instruction that retires.
  - Every fetch address is 4-byte aligned, also on a squashed (wrong) path.
  - At the end, the data memory seen by the core equals the ISS's.

Random tests are reproducible with COCOTB_RANDOM_SEED (doc/build_system.md).
"""

from __future__ import annotations

import random
from collections import Counter

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ReadOnly, RisingEdge, Timer

import rv32_ref as ref
from rv32_iss import (EBREAK, ECALL, FENCE, HALT_WORD, MRET, WFI, Asm, Memory, Retire, Rv32Iss,
                      reads_for_stall)
from xu_port import XuProtocolChecker, XuSignals, XuStub

CLK_PERIOD_NS = 10
RESET_PC = 0x0000_0000
TRAP_HANDLER = 0x0000_8000     # fixed-vector mode
DATA_BASE = 0x0001_0000        # data region (never executed)
DATA_WORDS = 1024
DATA_REG = 31                  # random programs keep the data base here
JALR_REG = 30                  # and use this one only as a JALR base

# Latency of the real units in core_top (mul_unit.sv, div_unit.sv).
UNIT_LATENCY = {ref.XU["MUL"]: 3, ref.XU["DIV"]: 35}
XU_L_MAX = max(UNIT_LATENCY.values())


def xu_compute(unit: int, op: int, a: int, b: int, rm: int) -> tuple[int, int]:
    """What a correct integer unit returns: used by the stub."""
    names = {ref.XU["MUL"]: ref.MUL_OPS, ref.XU["DIV"]: ref.DIV_OPS}
    if unit not in names or op >= 4 or rm != 0:
        raise AssertionError(f"xu request to unit {unit} with op {op}, rm {rm}")
    return ref.muldiv(names[unit][op], a, b), 0


# ---- Harness ------------------------------------------------------------------------------


class Harness:
    """One program run on the core.

    Args:
        program:    words at RESET_PC.
        trap_mode:  "skip" (vector = trapping PC + 4) or "fixed" (TRAP_HANDLER).
        handler:    words at TRAP_HANDLER.
        xu:         "stub" (core_pipeline: XuStub on the xu port) or "units"
                    (core_top: the real units, the port watched inside).
        stub_kw:    XuStub options (l_max, p_busy, max_req_wait).
    """

    def __init__(self, dut, program: list[int], *, trap_mode: str = "skip",
                 handler: list[int] | None = None, data_seed: int = 1, xu: str = "stub",
                 stub_kw: dict | None = None) -> None:
        self.dut = dut
        self.mem = Memory()
        self.mem.load_program(RESET_PC, program)
        drng = random.Random(data_seed)
        self.mem.load_program(DATA_BASE, [drng.getrandbits(32) for _ in range(DATA_WORDS)])
        if handler is not None:
            self.mem.load_program(TRAP_HANDLER, handler)
        self.trap_mode = trap_mode
        self.iss = Rv32Iss(self.mem.copy(), RESET_PC, self.vector)
        self.retired: list[Retire] = []
        self.cycle = 0
        self.last_retire_cycle: int | None = None
        self.gaps: list[int | None] = []
        self.stats: Counter = Counter()
        self.pending_traps: list = []
        self.xu_mode = xu
        self.xu_requests: list = []      # (unit, op, a, b) of each request handshake, in order
        if xu == "stub":
            self.xu_sig = XuSignals.core(dut)
            kw = {"l_max": 6, "p_busy": 0.3, "max_req_wait": 3, **(stub_kw or {})}
            self.stub = XuStub(self.xu_sig, random.Random(data_seed ^ 0x5EED), xu_compute, **kw)
            l_max = kw["l_max"]
        else:
            self.xu_sig = XuSignals.core(dut.u_core_pipeline, rst=dut.rst_i)
            self.stub = None
            l_max = XU_L_MAX
        self.xu_check = XuProtocolChecker(l_max=l_max, int_unit=True, check_c9=True,
                                          op_ok=lambda op: 0 <= op < 4, name="xu port")

    def vector(self, trap_pc: int) -> int:
        return (trap_pc + 4) & ref.MASK32 if self.trap_mode == "skip" else TRAP_HANDLER

    async def reset(self) -> None:
        dut = self.dut
        cocotb.start_soon(Clock(dut.clk_i, CLK_PERIOD_NS, unit="ns").start())
        dut.rst_i.value = 1
        dut.imem_rdata_i.value = 0
        dut.dmem_rdata_i.value = 0
        dut.trap_vector_i.value = 0
        if self.stub is not None:
            self.stub.reset()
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
                self.xu_requests.append((xs.unit, xs.req_op, xs.req_a, xs.req_b))
            if self.stub is not None:
                self.stub.sample(xs)
            # The instruction in WB retires before the one raising trap_o in MEM.
            done = self.check_retirement()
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
            dut.trap_vector_i.value = self.vector(int(dut.trap_pc_o.value))
            if self.stub is not None:
                self.stub.drive()
        assert not self.xu_requests, f"xu requests with no retirement: {self.xu_requests}"
        self.check_memory()
        return self.retired

    def sample_trap(self):
        if int(self.dut.trap_o.value):
            return (int(self.dut.trap_cause_o.value), int(self.dut.trap_pc_o.value),
                    int(self.dut.trap_tval_o.value))
        return None

    def check_retirement(self) -> bool:
        dut = self.dut
        if not int(dut.rvfi_valid_o.value):
            return False
        exp = self.iss.step()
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

        extra = self.check_xu(exp, where)
        self.check_timing(exp, where, extra)
        self.retired.append(exp)
        return exp.insn == HALT_WORD

    def check_xu(self, exp: Retire, where: str) -> int:
        """Match an xu instruction with its request; return the cycles it waited in EX."""
        # Requests are matched in order; one made for an instruction that does
        # not retire (squashed) mismatches the next xu retirement or is left
        # over at the end of the run.
        if exp.xu is None:
            return 0
        assert self.xu_requests, f"{where}: retired without an xu request"
        unit, op, a, b = self.xu_requests.pop(0)
        rs1 = self.iss_operand(exp, 1)
        rs2 = self.iss_operand(exp, 2)
        assert (unit, op, a, b) == (*exp.xu, rs1, rs2), (
            f"{where}: xu request (unit, op, a, b) = {(unit, op, hex(a), hex(b))}, expected "
            f"{(*exp.xu, hex(rs1), hex(rs2))}")
        self.stats[f"xu_{unit}"] += 1
        if self.stub is not None:
            done = self.stub.done.pop(0)
            assert done.rsp_wait == 0, f"{where}: the core held rsp_ready low"
            self.stats["xu_req_wait"] += done.req_wait
            return done.req_wait + done.latency
        return UNIT_LATENCY[unit]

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
        if gap is not None:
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


# ---- Random programs -----------------------------------------------------------------------

POOL = [1, 2, 3, 4, 5, 6, 7, 8]
R_OPS = ["add", "sub", "sll", "slt", "sltu", "xor", "srl", "sra", "or", "and"]
I_OPS = ["addi", "slti", "sltiu", "xori", "ori", "andi", "slli", "srli", "srai"]
# Words that trap: ECALL, EBREAK, not-yet-supported MRET, CSR and Xtrig, and illegal words.
TRAP_WORDS = [ECALL, EBREAK, MRET, 0x3420_2573, 0x0000_850B, 0x0000_0000, 0xFFFF_FFFF]


def random_program(rng: random.Random, length: int, *, p_mul: float = 0.0,
                   p_div: float = 0.0) -> list[int]:
    """A random program that ends: every branch and jump goes forward.

    p_mul and p_div are the probabilities of a multiply and of a divide
    (instead of the RV32I mix) at each instruction.
    """
    a = Asm()
    init_regs(a, rng, range(1, 30))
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
        elif k < 0.95:
            a.word(rng.choice(TRAP_WORDS))
        else:
            a.word(rng.choice([WFI, FENCE]))
    # Forward targets past the end land on padding, then the halt.
    for _ in range(8):
        a.nop()
    a.halt()
    return a.assemble()
