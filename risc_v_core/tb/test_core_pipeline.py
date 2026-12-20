"""cocotb tests for the 5-stage pipeline core_pipeline (task P2.2), and their pytest entry point.

The pipeline is tested on its own, with no CSR, trap or multi-cycle unit:

  - The testbench models the instruction and data memories (synchronous,
    one-cycle read latency, instruction data held while imem_req_o is low) and
    the trap unit: trap_vector_i is either a fixed handler address or, in
    "skip" mode, the trapping instruction's PC + 4, so random programs can
    continue past any exception.
  - The core is built with RISCV_FORMAL. Every retirement on RVFI is checked in
    lock-step against rv32_iss.Rv32Iss: all RVFI fields, so register values
    after forwarding (rs1/rs2_rdata), results, next PC, memory accesses and
    traps. Every trap_o pulse is checked against the ISS (cause, PC, mtval).
  - Timing is checked exactly: the number of cycles between two retirements
    must be 1; 3 for a reader right after a load and 2 for a reader one
    instruction later (load data reaches readers through the register file,
    AD10); 3 after a taken branch or jump (2 bubbles); 4 after a trap (3
    bubbles). An unnecessary stall or a missing one fails the test.
  - Every fetch address is 4-byte aligned, also on a squashed (wrong) path.
  - At the end, the data memory seen by the core equals the ISS's.

Random tests are reproducible with COCOTB_RANDOM_SEED (doc/build_system.md).
"""

from __future__ import annotations

import random
from collections import Counter
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ReadOnly, RisingEdge, Timer

import rv32_ref as ref
from rv32_iss import (EBREAK, ECALL, FENCE, HALT_WORD, MRET, WFI, Asm, Memory, Retire, Rv32Iss,
                      reads_for_stall)

CLK_PERIOD_NS = 10
RESET_PC = 0x0000_0000
TRAP_HANDLER = 0x0000_8000     # fixed-vector mode
DATA_BASE = 0x0001_0000        # data region (never executed)
DATA_WORDS = 1024
DATA_REG = 31                  # random programs keep the data base here
JALR_REG = 30                  # and use this one only as a JALR base


# ---- Harness ------------------------------------------------------------------------------


class Harness:
    def __init__(self, dut, program: list[int], *, trap_mode: str = "skip",
                 handler: list[int] | None = None, data_seed: int = 1) -> None:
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

    def vector(self, trap_pc: int) -> int:
        return (trap_pc + 4) & ref.MASK32 if self.trap_mode == "skip" else TRAP_HANDLER

    async def reset(self) -> None:
        dut = self.dut
        cocotb.start_soon(Clock(dut.clk_i, CLK_PERIOD_NS, unit="ns").start())
        dut.rst_i.value = 1
        dut.imem_rdata_i.value = 0
        dut.dmem_rdata_i.value = 0
        dut.trap_vector_i.value = 0
        for _ in range(3):
            await RisingEdge(dut.clk_i)
        dut.rst_i.value = 0

    async def run(self, max_cycles: int = 100_000) -> list[Retire]:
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
            # Memories respond after the edge; the trap unit drives the vector
            # from the (registered) PC of the instruction now in MEM.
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
        self.check_memory()
        return self.retired

    pending_traps: list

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

        self.check_timing(exp, where)
        self.retired.append(exp)
        return exp.insn == HALT_WORD

    def check_timing(self, exp: Retire, where: str) -> None:
        """Check the cycles since the previous retirement against the pipeline's timing.

        Load data is never forwarded (AD10): a reader waits in ID until the
        load is in WB. Right after the load that is 2 bubbles; with one
        instruction in between, 1 bubble, unless that instruction stalled
        itself (the load is then already in WB) or overwrote the register
        (its value is forwarded instead).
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
            assert gap in allowed, (
                f"{where}: {gap} cycles after the previous retirement ({prev.name} at "
                f"{prev.pc_rdata:#010x}), expected {sorted(allowed)} ({kind})")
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
    h.pending_traps = []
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


# ---- Directed tests ----------------------------------------------------------------------


@cocotb.test()
async def forwarding(dut):
    """Results forwarded from MEM and WB, and through the register file, to both operands."""
    rng = random.Random(cocotb.RANDOM_SEED)
    a = Asm()
    init_regs(a, rng, range(1, 16))
    for op in ("add", "sub", "xor", "sll", "sra", "slt", "sltu"):
        # distance 1, 2 and 3 on rs1, rs2 and both
        a.r(op, 5, 1, 2)
        a.r(op, 6, 5, 3)          # rs1 from MEM
        a.r(op, 7, 4, 5)          # rs2 from WB
        a.r(op, 8, 5, 5)          # both from the register file (distance 3)
        a.r(op, 9, 8, 7)          # rs1 from MEM, rs2 from WB
        a.i("addi", 10, 9, 0x7FF)
        a.r(op, 11, 10, 10)       # both from MEM
    # Two producers in flight: the newer (MEM) wins over the older (WB)
    a.addi(12, 0, 1)
    a.addi(12, 0, 2)
    a.r("add", 13, 12, 0)
    # x0 is never forwarded
    a.addi(0, 1, 123)
    a.r("add", 14, 0, 0)
    a.addi(0, 1, 5)
    a.nop()
    a.r("or", 15, 0, 1)
    # Store data and address forwarded
    a.li(DATA_REG, DATA_BASE)
    a.addi(5, 0, 0x55)
    a.store("sw", 5, DATA_REG, 0)
    a.addi(6, DATA_REG, 8)
    a.store("sw", 1, 6, 4)
    a.load("lw", 7, DATA_REG, 12)
    a.halt()
    h = await run_program(dut, a.assemble())
    assert h.stats["seq"] == len(h.retired) - 1, f"unexpected stalls: {h.stats}"
    dist = forwarding_distances(h.retired)
    assert dist[1] and dist[2] and dist[3], f"forwarding distances not all covered: {dist}"


@cocotb.test()
async def load_use(dut):
    """Load data reaches readers through the register file (AD10): exact stalls for every case."""
    rng = random.Random(cocotb.RANDOM_SEED)
    a = Asm()
    init_regs(a, rng, range(1, 31))
    a.li(DATA_REG, DATA_BASE)
    for name in ("lw", "lh", "lhu", "lb", "lbu"):
        off = {"lw": 4, "lh": 6, "lhu": 2, "lb": 3, "lbu": 1}[name]
        a.load(name, 5, DATA_REG, off)
        a.r("add", 6, 5, 1)       # rs1 depends: 2 bubbles
        a.load(name, 5, DATA_REG, off)
        a.r("add", 6, 1, 5)       # rs2 depends: 2 bubbles
        a.load(name, 5, DATA_REG, off)
        a.nop()
        a.r("add", 6, 5, 5)       # one instruction between: 1 bubble
    a.load("lw", 5, DATA_REG, 0)
    a.store("sw", 5, DATA_REG, 16)   # store data depends: 2 bubbles
    a.li(21, DATA_BASE + 64)
    a.store("sw", 21, DATA_REG, 40)
    a.load("lw", 22, DATA_REG, 40)
    a.load("lw", 23, 22, 0)          # address depends on the load: 2 bubbles
    a.load("lw", 7, DATA_REG, 0)
    a.i("andi", 7, 7, 0x7FC)         # ALU depends: 2 bubbles
    a.r("add", 7, 7, DATA_REG)
    a.load("lw", 10, 7, 0)           # address from an ALU result: no stall
    a.load("lw", 0, DATA_REG, 0)     # load to x0: never stalls
    a.r("add", 13, 0, 0)
    a.load("lw", 14, DATA_REG, 0)
    a.lui(15, 14 << 15)              # LUI's immediate bits look like rs1 = x14: no stall
    a.load("lw", 17, DATA_REG, 24)
    a.branch("beq", 17, 17, "next")  # branch on a loaded value: 2 bubbles, then taken
    a.nop()
    a.label("next")
    a.load("lw", 18, DATA_REG, 28)
    a.load("lw", 19, DATA_REG, 32)   # back-to-back independent loads: no stall
    a.r("add", 20, 18, 19)           # x19 right before: 2 bubbles (x18 then from the register file)
    a.load("lw", 24, DATA_REG, 36)
    a.addi(24, 0, 5)                 # overwrites x24 ...
    a.r("add", 25, 24, 24)           # ... so its value is forwarded: no stall
    a.load("lw", 26, DATA_REG, 40)
    a.r("add", 27, 26, 26)           # 2 bubbles
    a.r("add", 28, 26, 27)           # the load is already in WB: no stall
    a.load("lw", 29, DATA_REG, 44)
    a.nop()
    a.nop()
    a.r("add", 30, 29, 29)           # two instructions between: no stall
    a.halt()
    h = await run_program(dut, a.assemble())
    assert (h.stats["load_use_1"], h.stats["load_use_2"]) == (16, 5), f"load-use stalls: {h.stats}"


@cocotb.test()
async def branches_and_jumps(dut):
    """Every branch condition taken and not taken, JAL, JALR, back-to-back transfers, a loop."""
    a = Asm()
    zero_regs(a)
    vals = [0, 1, 0x7FFF_FFFF, 0x8000_0000, 0xFFFF_FFFF, 5]
    for n, v in enumerate(vals, start=1):
        a.li(n, v)
    for name in ("beq", "bne", "blt", "bge", "bltu", "bgeu"):
        for x in range(1, 7):
            for y in (1, 3, 4, 5):
                lab = f"{name}_{x}_{y}"
                a.branch(name, x, y, lab)
                a.addi(10, 10, 1)        # skipped when taken
                a.addi(11, 11, 1)
                a.label(lab)
    # Back-to-back transfers: the second is squashed when the first is taken
    a.branch("beq", 0, 0, "b2b")
    a.branch("beq", 0, 0, "bad")
    a.label("b2b")
    a.branch("bne", 0, 0, "bad")         # not taken
    a.branch("beq", 0, 0, "b2b_2")       # taken right after a not-taken branch
    a.label("bad")
    a.addi(12, 12, 1)
    a.label("b2b_2")
    # JAL forward and backward, link register used immediately (forwarded)
    a.jal(1, "fwd")
    a.addi(12, 12, 1)
    a.label("back")
    a.jal(0, "after_back")
    a.label("fwd")
    a.r("add", 13, 1, 0)
    a.jal(2, "back")
    a.label("after_back")
    # JALR through a register computed just before (forwarded from MEM), with bit 0 set
    a.auipc(3, 0)
    a.jalr(4, 3, 17)                     # target = auipc pc + 16 (bit 0 cleared)
    a.addi(12, 12, 1)
    a.addi(12, 12, 1)
    a.r("add", 14, 4, 0)
    # Counted backward loop
    a.addi(5, 0, 10)
    a.label("loop")
    a.addi(5, 5, -1)
    a.addi(6, 6, 3)
    a.branch("bne", 5, 0, "loop")
    a.halt()
    h = await run_program(dut, a.assemble())
    assert h.iss.regs[12] == 0, "a squashed instruction executed"
    assert h.stats["taken"] >= 70, f"too few taken transfers: {h.stats}"


@cocotb.test()
async def traps(dut):
    """Every exception the pipeline raises, with cause, PC and mtval on the trap port."""
    rng = random.Random(cocotb.RANDOM_SEED)
    a = Asm()
    init_regs(a, rng, range(1, 31))
    a.li(DATA_REG, DATA_BASE)
    a.word(0xFFFF_FFFF)                       # illegal
    a.word(0x0000_0000)                       # illegal (compressed space)
    a.word(ECALL)
    a.word(EBREAK)
    a.word(MRET)                              # not yet supported: illegal
    a.r("add", 5, 1, 2)
    a.word(0x0220_8033)                       # mul x0? (mul x0,x1,x2): illegal for now
    a.word(0x3420_2573)                       # csrrs a0, mcause, x0: illegal for now
    a.word(0x0000_850B)                       # trig.sin a0, ra: illegal for now
    a.word(WFI)                               # no-op
    a.word(FENCE)                             # no-op
    for name, off in (("lh", 1), ("lhu", 3), ("lw", 1), ("lw", 2), ("lw", 3)):
        a.load(name, 6, DATA_REG, off)        # misaligned loads
        a.r("add", 7, 6, 6)                   # dependent: never sees the load's rd
    for name, off in (("sh", 1), ("sw", 2), ("sw", 3)):
        a.store(name, 1, DATA_REG, off)       # misaligned stores: no write
    a.addi(8, 0, 2)
    a.jalr(9, 8, 0)                           # target 2: misaligned, rd not written
    a.branch("beq", 0, 0, a.pc + 6)           # misaligned branch target (taken)
    a.branch("bne", 0, 0, a.pc + 6)           # not taken: no trap
    a.jal(10, a.pc + 2)                       # misaligned JAL target
    # A trap squashes the younger instructions, including a store and a branch
    a.word(ECALL)
    a.store("sw", 1, DATA_REG, 0)
    a.branch("beq", 0, 0, "end")
    a.addi(11, 0, 1)
    # Load-use stall coinciding with a trap in MEM
    a.load("lw", 12, DATA_REG, 1)
    a.r("add", 13, 12, 12)
    a.label("end")
    a.halt()
    h = await run_program(dut, a.assemble())
    causes = Counter(r.cause for r in h.retired if r.trap)
    assert set(causes) == {0, 2, 3, 4, 6, 11}, f"exception causes reached: {causes}"


@cocotb.test()
async def trap_handler_vector(dut):
    """Fixed trap vector: the handler's first instruction reports rvfi_intr."""
    a = Asm()
    zero_regs(a)
    a.addi(1, 0, 7)
    a.word(ECALL)
    a.addi(1, 0, 9)                       # squashed
    a.halt()
    handler = Asm(base=TRAP_HANDLER)
    handler.r("add", 2, 1, 1)
    handler.halt()
    h = await run_program(dut, a.assemble(), trap_mode="fixed", handler=handler.assemble())
    base = 4 * 31  # after zero_regs
    got = [(r.pc_rdata, r.trap, r.intr) for r in h.retired[31:]]
    exp = [(base, 0, 0), (base + 4, 1, 0), (TRAP_HANDLER, 0, 1), (TRAP_HANDLER + 4, 0, 0)]
    assert got == exp, got


# ---- Random programs -----------------------------------------------------------------------

POOL = [1, 2, 3, 4, 5, 6, 7, 8]
R_OPS = ["add", "sub", "sll", "slt", "sltu", "xor", "srl", "sra", "or", "and"]
I_OPS = ["addi", "slti", "sltiu", "xori", "ori", "andi", "slli", "srli", "srai"]
TRAP_WORDS = [ECALL, EBREAK, MRET, 0x0220_8033, 0x0251_5033, 0x3420_2573, 0x0000_850B,
              0x0000_0000, 0xFFFF_FFFF]


def random_program(rng: random.Random, length: int) -> list[int]:
    """A random program that ends: every branch and jump goes forward."""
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


@cocotb.test()
async def random_programs(dut):
    """60 random programs of 400 instructions: every hazard mixed, lock-step with the ISS."""
    rng = random.Random(cocotb.RANDOM_SEED)
    totals: Counter = Counter()
    dist: Counter = Counter()
    causes: Counter = Counter()
    for n in range(60):
        h = await run_program(dut, random_program(rng, 400), data_seed=rng.getrandbits(32))
        totals.update(h.stats)
        dist.update(forwarding_distances(h.retired))
        causes.update(r.cause for r in h.retired if r.trap)
    dut._log.info(f"gaps: {dict(totals)}; forwarding distances: {dict(dist)}; traps: {dict(causes)}")
    for kind in ("seq", "taken", "load_use_1", "load_use_2", "trap"):
        assert totals[kind] > 100, f"too few '{kind}' cases: {totals}"
    assert all(dist[d] > 250 for d in (1, 2, 3)), f"forwarding distances: {dist}"
    assert set(causes) >= {0, 2, 3, 4, 6, 11}, f"exception causes: {causes}"


def test_core_pipeline():
    """Build core_pipeline with RVFI on Verilator and run the cocotb tests above."""
    from cocotb_flow import run_cocotb

    run_cocotb(
        block_dir=Path(__file__).resolve().parents[1],
        toplevel="core_pipeline",
        test_module="test_core_pipeline",
        defines={"RISCV_FORMAL": 1},
    )
