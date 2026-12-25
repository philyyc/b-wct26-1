"""Instruction-set simulator and assembler for the pipeline tests (tasks P2.2, P2.3).

The ISS executes one instruction per `step()` and returns what the core must
report on RVFI when it retires that instruction. It is written independently
of the RTL: instructions are recognised by mnemonic through rv32_ref's
(mask, match) table, and each mnemonic's effect is written out directly.

ISA profile of the pipeline (core_pipeline.sv, id_stage.sv):
  - RV32IM, with FENCE and WFI as no-ops. M results come from rv32_ref.muldiv.
  - CSR instructions, MRET and Xtrig raise illegal-instruction until the tasks
    that add their units (P2.4-P2.6).
  - Exceptions: illegal instruction (mtval = word), ECALL (0), EBREAK (pc),
    instruction-address-misaligned on a taken jump/branch (target),
    load/store-address-misaligned (address). A trapping instruction writes
    nothing; the next PC is `trap_vector(pc)`, supplied by the test (the
    pipeline's trap_vector_i comes from outside).

The assembler builds test programs with labels resolved at the end.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

import rv32_ref as ref
from rv32_ref import MASK32, sext, to_signed

# mcause exception codes (core_pkg::exc_cause_e)
EXC_INSN_MISALIGNED = 0
EXC_ILLEGAL_INSN = 2
EXC_BREAKPOINT = 3
EXC_LOAD_MISALIGNED = 4
EXC_STORE_MISALIGNED = 6
EXC_ECALL_M = 11

# Classes decoded as illegal until their units exist.
NOT_YET_SUPPORTED = {
    "csrrw", "csrrs", "csrrc", "csrrwi", "csrrsi", "csrrci", "mret"} | {
    f"trig.{n}" for n in ref.XTRIG_OPS.values()}

# Instructions executed on the xu port: name -> (unit, op), as core_pkg encodes them.
XU_OF = {**{n: (ref.XU["MUL"], i) for i, n in enumerate(ref.MUL_OPS)},
         **{n: (ref.XU["DIV"], i) for i, n in enumerate(ref.DIV_OPS)}}

LOADS = {"lb": (1, True), "lh": (2, True), "lw": (4, False), "lbu": (1, False), "lhu": (2, False)}
STORES = {"sb": 1, "sh": 2, "sw": 4}
BRANCHES = {"beq", "bne", "blt", "bge", "bltu", "bgeu"}


# ---- Memory --------------------------------------------------------------------------


class Memory:
    """Sparse word-addressed memory. Unwritten words read as 0."""

    def __init__(self) -> None:
        self.words: dict[int, int] = {}

    def copy(self) -> "Memory":
        m = Memory()
        m.words = dict(self.words)
        return m

    def read(self, addr: int) -> int:
        return self.words.get(addr & ~3 & MASK32, 0)

    def write(self, addr: int, data: int, be: int) -> None:
        a = addr & ~3 & MASK32
        old = self.words.get(a, 0)
        mask = 0
        for lane in range(4):
            if be >> lane & 1:
                mask |= 0xFF << (8 * lane)
        self.words[a] = (old & ~mask) | (data & mask)

    def load_program(self, base: int, words: list[int]) -> None:
        for i, w in enumerate(words):
            self.words[base + 4 * i] = w & MASK32


# ---- Retirement record -------------------------------------------------------------------


@dataclass
class Retire:
    """One retired instruction: the RVFI fields, plus facts the tests use."""

    pc_rdata: int
    insn: int
    pc_wdata: int = 0
    trap: int = 0
    intr: int = 0
    rs1_addr: int = 0
    rs2_addr: int = 0
    rs1_rdata: int = 0
    rs2_rdata: int = 0
    rd_addr: int = 0
    rd_wdata: int = 0
    mem_addr: int = 0
    mem_rmask: int = 0
    mem_wmask: int = 0
    mem_rdata: int = 0
    mem_wdata: int = 0
    # Not on RVFI
    name: str = "illegal"
    cause: int | None = None
    tval: int = 0
    redirect: bool = False          # taken branch/jump without an exception
    load_rd: int = 0                # rd of a load that wrote it (load-use source)
    xu: tuple[int, int] | None = None   # (unit, op) for an instruction on the xu port

    RVFI_FIELDS = ("pc_rdata", "insn", "pc_wdata", "trap", "intr", "rs1_addr", "rs2_addr",
                   "rs1_rdata", "rs2_rdata", "rd_addr", "rd_wdata", "mem_addr", "mem_rmask",
                   "mem_wmask", "mem_rdata", "mem_wdata")


def reads_for_stall(word: int) -> tuple[set[int], bool]:
    """Registers the RTL decoder marks as read by `word` (for the load-use stall).

    Returns (registers, exact). For an illegal word the decoder's use flags are
    unspecified (rv32_ref leaves them out), so `exact` is False.
    """
    d = ref.decode(word)
    if d["illegal"]:
        return set(), False
    regs = set()
    if d["rs1_used"]:
        regs.add(d["rs1"])
    if d["rs2_used"]:
        regs.add(d["rs2"])
    return regs, True


# ---- ISS -------------------------------------------------------------------------------------


class Rv32Iss:
    def __init__(self, mem: Memory, pc: int, trap_vector: Callable[[int], int]) -> None:
        self.mem = mem
        self.pc = pc
        self.regs = [0] * 32
        self.trap_vector = trap_vector
        self.in_handler = False

    def _x(self, r: int) -> int:
        return 0 if r == 0 else self.regs[r]

    def _trap(self, r: Retire, cause: int, tval: int) -> Retire:
        r.trap, r.cause, r.tval = 1, cause, tval & MASK32
        r.rd_addr = r.rd_wdata = 0
        r.mem_addr = r.mem_rmask = r.mem_wmask = r.mem_rdata = r.mem_wdata = 0
        r.redirect = False
        r.load_rd = 0
        r.pc_wdata = self.trap_vector(r.pc_rdata) & MASK32
        return r

    def step(self) -> Retire:
        pc = self.pc
        word = self.mem.read(pc)
        r = Retire(pc_rdata=pc, insn=word, intr=int(self.in_handler))
        r = self._execute(r, word)
        self.in_handler = bool(r.trap)
        if r.rd_addr:
            self.regs[r.rd_addr] = r.rd_wdata
        self.pc = r.pc_wdata
        return r

    def _execute(self, r: Retire, word: int) -> Retire:
        pc = r.pc_rdata
        insn = ref.lookup(word)
        if insn is None or insn.name in NOT_YET_SUPPORTED:
            return self._trap(r, EXC_ILLEGAL_INSN, word)
        name = insn.name
        r.name = name
        if name == "ecall":
            return self._trap(r, EXC_ECALL_M, 0)
        if name == "ebreak":
            return self._trap(r, EXC_BREAKPOINT, pc)

        rd = (word >> 7) & 31
        rs1 = (word >> 15) & 31
        rs2 = (word >> 20) & 31
        f = ref.decode(word)
        if f["rs1_used"]:
            r.rs1_addr, r.rs1_rdata = rs1, self._x(rs1)
        if f["rs2_used"]:
            r.rs2_addr, r.rs2_rdata = rs2, self._x(rs2)
        a, b = self._x(rs1), self._x(rs2)
        imm_i = sext(word >> 20, 12)
        next_pc = (pc + 4) & MASK32
        result = None

        if name == "lui":
            result = word & 0xFFFF_F000
        elif name == "auipc":
            result = (pc + (word & 0xFFFF_F000)) & MASK32
        elif name in ("jal", "jalr") or name in BRANCHES:
            if name == "jal":
                taken, target = True, (pc + f["imm"]) & MASK32
            elif name == "jalr":
                taken, target = True, (a + imm_i) & MASK32 & ~1
            else:
                cond = {"beq": a == b, "bne": a != b,
                        "blt": to_signed(a) < to_signed(b), "bge": to_signed(a) >= to_signed(b),
                        "bltu": a < b, "bgeu": a >= b}[name]
                taken, target = cond, (pc + f["imm"]) & MASK32
            if taken and target % 4:
                return self._trap(r, EXC_INSN_MISALIGNED, target)
            if taken:
                next_pc, r.redirect = target, True
            if name in ("jal", "jalr"):
                result = (pc + 4) & MASK32
        elif name in LOADS:
            size, signed = LOADS[name]
            addr = (a + imm_i) & MASK32
            if addr % size:
                return self._trap(r, EXC_LOAD_MISALIGNED, addr)
            off = addr & 3
            data = self.mem.read(addr)
            val = (data >> (8 * off)) & ((1 << (8 * size)) - 1)
            result = sext(val, 8 * size) if signed else val
            r.mem_addr, r.mem_rmask, r.mem_rdata = addr & ~3, ((1 << size) - 1) << off, data
            r.load_rd = rd
        elif name in STORES:
            size = STORES[name]
            addr = (a + f["imm"]) & MASK32
            if addr % size:
                return self._trap(r, EXC_STORE_MISALIGNED, addr)
            off = addr & 3
            be = ((1 << size) - 1) << off
            wdata = (b << (8 * off)) & MASK32
            self.mem.write(addr, wdata, be)
            r.mem_addr, r.mem_wmask, r.mem_wdata = addr & ~3, be, wdata
        elif name in ref.ALU_OF:
            op = ref.ALU_OF[name]
            operand_b = imm_i if f["op_b_sel"] == ref.OPB["IMM"] else b
            result = ref.alu(op, a, operand_b)
        elif name in XU_OF:
            r.xu = XU_OF[name]
            result = ref.muldiv(name, a, b)
        elif name in ("fence", "wfi"):
            pass
        else:
            raise AssertionError(f"ISS has no semantics for {name}")

        if result is not None and rd != 0:
            r.rd_addr, r.rd_wdata = rd, result & MASK32
        if r.load_rd and r.rd_addr == 0:
            r.load_rd = 0
        r.pc_wdata = next_pc
        return r


# ---- Assembler ------------------------------------------------------------------------------


@dataclass
class Asm:
    """Minimal RV32IM assembler. Branch/jump targets may be labels (str)."""

    base: int = 0
    words: list = field(default_factory=list)
    labels: dict = field(default_factory=dict)

    @property
    def pc(self) -> int:
        return self.base + 4 * len(self.words)

    def label(self, name: str) -> None:
        self.labels[name] = self.pc

    def word(self, w) -> None:
        self.words.append(w)

    def assemble(self) -> list[int]:
        out = []
        for i, w in enumerate(self.words):
            out.append(w(self.base + 4 * i) if callable(w) else w)
        return out

    def _off(self, target, pc: int) -> int:
        return (self.labels[target] if isinstance(target, str) else target) - pc

    # Integer
    def r(self, name: str, rd: int, rs1: int, rs2: int) -> None:
        """R-type: RV32I register-register operations and the M extension."""
        m_ops = ref.MUL_OPS + ref.DIV_OPS
        if name in m_ops:
            f3, f7 = m_ops.index(name), 0x01
        else:
            f3 = {"add": 0, "sub": 0, "sll": 1, "slt": 2, "sltu": 3, "xor": 4, "srl": 5,
                  "sra": 5, "or": 6, "and": 7}[name]
            f7 = 0x20 if name in ("sub", "sra") else 0
        self.word(ref.enc_r(0x33, rd, f3, rs1, rs2, f7))

    def i(self, name: str, rd: int, rs1: int, imm: int) -> None:
        f3 = {"addi": 0, "slti": 2, "sltiu": 3, "xori": 4, "ori": 6, "andi": 7,
              "slli": 1, "srli": 5, "srai": 5}[name]
        if name in ("slli", "srli", "srai"):
            imm = (imm & 31) | (0x400 if name == "srai" else 0)
        self.word(ref.enc_i(0x13, rd, f3, rs1, imm))

    def addi(self, rd: int, rs1: int, imm: int) -> None:
        self.i("addi", rd, rs1, imm)

    def nop(self) -> None:
        self.addi(0, 0, 0)

    def li(self, rd: int, value: int) -> None:
        """Load a 32-bit constant (LUI + ADDI)."""
        value &= MASK32
        lo = sext(value, 12)
        hi = (value - to_signed(lo)) & MASK32
        self.word(ref.enc_u(0x37, rd, hi))
        self.addi(rd, rd, lo & 0xFFF)

    def lui(self, rd: int, imm: int) -> None:
        self.word(ref.enc_u(0x37, rd, imm))

    def auipc(self, rd: int, imm: int) -> None:
        self.word(ref.enc_u(0x17, rd, imm))

    # Memory
    def load(self, name: str, rd: int, rs1: int, imm: int) -> None:
        f3 = {"lb": 0, "lh": 1, "lw": 2, "lbu": 4, "lhu": 5}[name]
        self.word(ref.enc_i(0x03, rd, f3, rs1, imm))

    def store(self, name: str, rs2: int, rs1: int, imm: int) -> None:
        f3 = {"sb": 0, "sh": 1, "sw": 2}[name]
        self.word(ref.enc_s(0x23, f3, rs1, rs2, imm))

    # Control transfer
    def branch(self, name: str, rs1: int, rs2: int, target) -> None:
        f3 = {"beq": 0, "bne": 1, "blt": 4, "bge": 5, "bltu": 6, "bgeu": 7}[name]
        self.word(lambda pc: ref.enc_b(0x63, f3, rs1, rs2, self._off(target, pc)))

    def jal(self, rd: int, target) -> None:
        self.word(lambda pc: ref.enc_j(0x6F, rd, self._off(target, pc)))

    def jalr(self, rd: int, rs1: int, imm: int) -> None:
        self.word(ref.enc_i(0x67, rd, 0, rs1, imm))

    def halt(self) -> None:
        """End of program: a jump to itself (the test stops when it retires)."""
        self.word(ref.enc_j(0x6F, 0, 0))


HALT_WORD = ref.enc_j(0x6F, 0, 0)
ECALL = ref.INSNS[[i.name for i in ref.INSNS].index("ecall")].match
EBREAK = ref.INSNS[[i.name for i in ref.INSNS].index("ebreak")].match
MRET = ref.INSNS[[i.name for i in ref.INSNS].index("mret")].match
WFI = ref.INSNS[[i.name for i in ref.INSNS].index("wfi")].match
FENCE = 0x0FF0_000F
