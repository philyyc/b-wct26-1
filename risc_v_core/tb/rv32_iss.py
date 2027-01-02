"""Instruction-set simulator and assembler for the pipeline tests (tasks P2.2-P2.6).

The ISS executes one instruction per `step()` and returns what the core must
report on RVFI when it retires that instruction. It is written independently
of the RTL: instructions are recognised by mnemonic through rv32_ref's
(mask, match) table, and each mnemonic's effect is written out directly.

ISA profile of the pipeline (core_pipeline.sv, id_stage.sv):
  - RV32IM + Zicsr + Xtrig, with FENCE and WFI as no-ops. M results come
    from rv32_ref.muldiv.
  - CSR instructions (P2.4) act on a CSR model: MachineCsrs, the machine-mode
    CSRs as the privileged spec and the core's documented choices define them
    (core_top), or PlainCsrs, plain 32-bit registers (core_pipeline, whose CSR
    port the test harness answers). An access to a CSR that does not exist,
    or a write to a read-only one, raises illegal-instruction.
  - Xtrig (P2.6): legality as rv32_ref.decode defines it (ISA rules I1-I5,
    for the core's XTRIG_OP_MASK and the current frm), DYN resolved from frm.
    The result is the stub coprocessor's (xu_stub_result, the function of
    rtl/xu_stub.sv), not a trigonometric value: the core tests check the
    port, not the arithmetic. Its exception flags accrue into fflags when
    it retires.
  - Exceptions: illegal instruction (mtval = word), ECALL (0), EBREAK (pc),
    instruction-address-misaligned on a taken jump/branch (target),
    load/store-address-misaligned (address). A trapping instruction writes
    nothing. Trap entry (P2.5) updates the CSR model (MachineCsrs: mepc,
    mcause, mtval, mstatus.MIE/MPIE); the next PC is `trap_vector(pc)` when
    the test supplies one (core_pipeline, whose trap_vector_i comes from the
    test), else mtvec.
  - MRET (P2.5) returns to mepc; MachineCsrs restores MIE from MPIE.
  - Interrupts (P2.5) are not instructions: the test calls `interrupt()` when
    the core takes one, which checks that the CSR model allows it (MIE, mie,
    and the mip the core saw) and performs the trap entry before the next
    instruction, which then never executes at that point (it re-executes
    after the handler returns).

The assembler builds test programs with labels resolved at the end.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

import rv32_ref as ref
from rv32_ref import MASK32, sext, to_signed

# mcause interrupt codes (bit 31 set in mcause)
IRQ_MTI = 7
IRQ_MEI = 11
INTR_BIT = 1 << 31

# mcause exception codes (core_pkg::exc_cause_e)
EXC_INSN_MISALIGNED = 0
EXC_ILLEGAL_INSN = 2
EXC_BREAKPOINT = 3
EXC_LOAD_MISALIGNED = 4
EXC_STORE_MISALIGNED = 6
EXC_ECALL_M = 11

CSR_INSNS = {"csrrw", "csrrs", "csrrc", "csrrwi", "csrrsi", "csrrci"}

# Instructions executed on the xu port: name -> (unit, op), as core_pkg encodes them.
XU_OF = {**{n: (ref.XU["MUL"], i) for i, n in enumerate(ref.MUL_OPS)},
         **{n: (ref.XU["DIV"], i) for i, n in enumerate(ref.DIV_OPS)},
         **{f"trig.{n}": (ref.XU["XTRIG"], op) for op, n in ref.XTRIG_OPS.items()}}


def xu_stub_result(op: int, rm: int, a: int, b: int) -> tuple[int, int]:
    """(rsp_data, rsp_flags) of the stub coprocessor rtl/xu_stub.sv."""
    k = op + 1
    rot = ((a << k) | (a >> (32 - k))) & MASK32
    data = (rot + b + rm) & MASK32
    flags = (a ^ (b >> 5) ^ (op << 2 | rm & 3)) & 0x1F
    return data, flags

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
    xu_rm: int = 0                  # its rounding mode on the port (resolved; 0 for M)
    flags: int = 0                  # exception flags it accrues into fflags
    is_csr: bool = False            # a CSR instruction (legal encoding; it serialises)
    csr_wr: bool = False            # it wrote a CSR
    mret: bool = False              # MRET (redirects at the commit point, like a trap)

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


# ---- CSRs ------------------------------------------------------------------------------------

# Machine-mode CSR addresses (privileged spec v1.12, Zicsr, Zfinx).
CSR = {"fflags": 0x001, "frm": 0x002, "fcsr": 0x003, "mstatus": 0x300, "misa": 0x301,
       "mie": 0x304, "mtvec": 0x305, "mstatush": 0x310, "mcountinhibit": 0x320,
       "mscratch": 0x340, "mepc": 0x341, "mcause": 0x342, "mtval": 0x343, "mip": 0x344,
       "mcycle": 0xB00, "minstret": 0xB02, "mcycleh": 0xB80, "minstreth": 0xB82,
       "cycle": 0xC00, "instret": 0xC02, "cycleh": 0xC80, "instreth": 0xC82,
       "mvendorid": 0xF11, "marchid": 0xF12, "mimpid": 0xF13, "mhartid": 0xF14,
       "mconfigptr": 0xF15}
# Performance counters 3-31 and their event selectors: read-only zero.
HPM = ({0xB00 + n for n in range(3, 32)} | {0xB80 + n for n in range(3, 32)}
       | {0x320 + n for n in range(3, 32)} | {0xC00 + n for n in range(3, 32)}
       | {0xC80 + n for n in range(3, 32)})
CSR_ADDRS = set(CSR.values()) | HPM


def csr_legal(addr: int, write: bool) -> bool:
    """An access is legal if the CSR exists and, for a write, is not read-only."""
    return addr in CSR_ADDRS and not (write and addr >> 10 == 0b11)


class PlainCsrs:
    """Every legal CSR as a plain 32-bit register, initially 0.

    The core_pipeline tests answer the pipeline's CSR port with the same model
    (core_tb.CsrResponder), so they check the pipeline's CSR plumbing (read in
    EX, write at commit, serialisation) without the CSR file's field rules.
    """

    def __init__(self) -> None:
        self.regs: dict[int, int] = {}

    def read(self, addr: int, ex_cycle: int | None) -> int:
        return self.regs.get(addr, 0)

    def write(self, addr: int, value: int, ex_cycle: int | None) -> None:
        self.regs[addr] = value & MASK32

    def retire(self, wrote_instret: bool) -> None:
        pass

    def frm(self) -> int:
        """The rounding mode the decoder sees (core_pipeline's frm_i)."""
        return self.regs.get(CSR["frm"], 0) & 7

    def accrue(self, flags: int) -> None:
        pass                                  # the test checks the commit port's fflags

    def trap(self, cause: int, pc: int, tval: int) -> None:
        pass                                  # the test plays the trap unit

    def mret(self) -> int:
        return self.regs.get(CSR["mepc"], 0) & ~3 & MASK32

    def mtvec_target(self) -> int:
        raise AssertionError("PlainCsrs has no mtvec: the test supplies the trap vector")


class MachineCsrs:
    """The machine-mode CSRs of the core (csr_unit.sv), written from the spec.

    Fields: mstatus MIE/MPIE (MPP reads 11), mie MTIE/MEIE, mtvec BASE (direct
    mode), mepc[31:2], mscratch, mcause, mtval, fflags/frm/fcsr (an Xtrig
    instruction's flags accrue into fflags); misa = RV32IM, plus X with Xtrig;
    mip reads the interrupt lines as the core saw them in the reading
    instruction's EX cycle (`mip_at(cycle)`, from the test); the hpm counters
    and the ID CSRs read 0. Trap entry and MRET as the privileged spec
    defines them, with direct-mode mtvec. Counters:
      - mcycle counts clock cycles from reset: it reads `ex_cycle` (the cycle,
        counted from the first cycle after reset, in which the reading
        instruction is in EX) plus any offset set by a write. A write at the
        commit point (the cycle after EX) takes effect from the next cycle.
      - minstret counts committed instructions; an instruction that writes
        minstret(h) does not count itself (privileged spec: the write wins).
    """

    MISA = (1 << 30) | (1 << 8) | (1 << 12)          # RV32, I, M
    MISA_X = 1 << 23                                  # non-standard extension (Xtrig)

    def __init__(self, mtvec: int = 0, mip_at: Callable[[int], int] | None = None,
                 xtrig: bool = True) -> None:
        self.misa = self.MISA | (self.MISA_X if xtrig else 0)
        self.mie = self.mpie = 0                        # mstatus
        self.mtie = self.meie = 0                       # mie
        self.mtvec = mtvec                              # reset value (core_top MTVEC_RESET)
        self.mscratch = self.mepc = self.mcause = self.mtval = 0
        self.fflags = 0
        self._frm = 0
        self.mip_at = mip_at or (lambda t: 0)
        self.cycle_base, self.cycle_at = 0, 0           # mcycle = base + (t - at)
        self.instret = 0

    def mcycle(self, t: int) -> int:
        return (self.cycle_base + t - self.cycle_at) % (1 << 64)

    def read(self, addr: int, ex_cycle: int | None) -> int:
        c = CSR
        if addr == c["fflags"]:
            return self.fflags
        if addr == c["frm"]:
            return self._frm
        if addr == c["fcsr"]:
            return self._frm << 5 | self.fflags
        if addr == c["mstatus"]:
            return self.mpie << 7 | self.mie << 3 | 0b11 << 11
        if addr == c["misa"]:
            return self.misa
        if addr == c["mie"]:
            return self.meie << 11 | self.mtie << 7
        if addr == c["mip"]:
            assert ex_cycle is not None, "reading mip needs the cycle of EX"
            return self.mip_at(ex_cycle)
        if addr in (c["mtvec"], c["mscratch"], c["mepc"], c["mcause"], c["mtval"]):
            name = next(k for k, v in c.items() if v == addr)
            return getattr(self, name)
        if addr in (c["mcycle"], c["cycle"], c["mcycleh"], c["cycleh"]):
            assert ex_cycle is not None, "reading mcycle needs the cycle of EX"
            v = self.mcycle(ex_cycle)
            return v & MASK32 if addr in (c["mcycle"], c["cycle"]) else v >> 32
        if addr in (c["minstret"], c["instret"]):
            return self.instret & MASK32
        if addr in (c["minstreth"], c["instreth"]):
            return self.instret >> 32
        return 0

    def write(self, addr: int, value: int, ex_cycle: int | None) -> None:
        c = CSR
        value &= MASK32
        if addr == c["fflags"]:
            self.fflags = value & 0x1F
        elif addr == c["frm"]:
            self._frm = value & 7
        elif addr == c["fcsr"]:
            self.fflags, self._frm = value & 0x1F, value >> 5 & 7
        elif addr == c["mstatus"]:
            self.mie, self.mpie = value >> 3 & 1, value >> 7 & 1
        elif addr == c["mie"]:
            self.mtie, self.meie = value >> 7 & 1, value >> 11 & 1
        elif addr in (c["mtvec"], c["mepc"]):
            setattr(self, "mtvec" if addr == c["mtvec"] else "mepc", value & ~3)
        elif addr in (c["mscratch"], c["mcause"], c["mtval"]):
            setattr(self, next(k for k, v in c.items() if v == addr), value)
        elif addr in (c["mcycle"], c["mcycleh"]):
            assert ex_cycle is not None, "writing mcycle needs the cycle of EX"
            commit = ex_cycle + 1
            cur = self.mcycle(commit)
            new = (cur & ~MASK32 | value) if addr == c["mcycle"] else (cur & MASK32 | value << 32)
            self.cycle_base, self.cycle_at = new, commit + 1
        elif addr == c["minstret"]:
            self.instret = self.instret & ~MASK32 | value
        elif addr == c["minstreth"]:
            self.instret = self.instret & MASK32 | value << 32

    def retire(self, wrote_instret: bool) -> None:
        if not wrote_instret:
            self.instret = (self.instret + 1) % (1 << 64)

    def frm(self) -> int:
        return self._frm

    def accrue(self, flags: int) -> None:
        self.fflags |= flags

    def trap(self, cause: int, pc: int, tval: int) -> None:
        self.mepc, self.mcause, self.mtval = pc & ~3 & MASK32, cause, tval & MASK32
        self.mpie, self.mie = self.mie, 0

    def mret(self) -> int:
        self.mie, self.mpie = self.mpie, 1
        return self.mepc

    def mtvec_target(self) -> int:
        return self.mtvec

    def irq_cause(self, mip: int) -> int | None:
        """The interrupt to take with these pending lines, or None: MEI before MTI."""
        if not self.mie:
            return None
        if self.meie and mip >> IRQ_MEI & 1:
            return IRQ_MEI
        if self.mtie and mip >> IRQ_MTI & 1:
            return IRQ_MTI
        return None


# ---- ISS -------------------------------------------------------------------------------------


class Rv32Iss:
    def __init__(self, mem: Memory, pc: int, trap_vector: Callable[[int], int] | None,
                 csrs: PlainCsrs | MachineCsrs | None = None,
                 xtrig_mask: int = ref.XTRIG_MASK_ALL) -> None:
        self.xtrig_mask = xtrig_mask
        self.mem = mem
        self.pc = pc
        self.regs = [0] * 32
        self.trap_vector = trap_vector
        self.in_handler = False
        self.csrs = csrs if csrs is not None else MachineCsrs()
        self.ex_cycle: int | None = None    # cycle the next instruction is in EX (counters)

    def _x(self, r: int) -> int:
        return 0 if r == 0 else self.regs[r]

    def _trap(self, r: Retire, cause: int, tval: int) -> Retire:
        r.trap, r.cause, r.tval = 1, cause, tval & MASK32
        r.rd_addr = r.rd_wdata = 0
        r.mem_addr = r.mem_rmask = r.mem_wmask = r.mem_rdata = r.mem_wdata = 0
        r.redirect = False
        r.load_rd = 0
        self.csrs.trap(cause, r.pc_rdata, r.tval)
        r.pc_wdata = self._vector(r.pc_rdata)
        return r

    def _vector(self, pc: int) -> int:
        if self.trap_vector is not None:
            return self.trap_vector(pc) & MASK32
        return self.csrs.mtvec_target()

    def interrupt(self, cause: int, vector: int | None = None) -> None:
        """Take interrupt `cause` before the next instruction (which does not
        execute now). `vector` overrides the trap vector (core_pipeline tests)."""
        self.csrs.trap(INTR_BIT | cause, self.pc, 0)
        self.pc = vector if vector is not None else self._vector(self.pc)
        self.in_handler = True

    def step(self, ex_cycle: int | None = None) -> Retire:
        """Execute one instruction. `ex_cycle` is the cycle it spent in EX (needed
        only by a CSR instruction that reads or writes mcycle)."""
        self.ex_cycle = ex_cycle
        pc = self.pc
        word = self.mem.read(pc)
        r = Retire(pc_rdata=pc, insn=word, intr=int(self.in_handler))
        r = self._execute(r, word)
        if not r.trap:
            self.csrs.retire(r.csr_wr and ((word >> 20) & 0xFFF) in (CSR["minstret"],
                                                                     CSR["minstreth"]))
        self.in_handler = bool(r.trap)
        if r.rd_addr:
            self.regs[r.rd_addr] = r.rd_wdata
        self.pc = r.pc_wdata
        return r

    def _execute(self, r: Retire, word: int) -> Retire:
        pc = r.pc_rdata
        insn = ref.lookup(word)
        if insn is None:
            return self._trap(r, EXC_ILLEGAL_INSN, word)
        name = insn.name
        r.name = name
        r.is_csr = name in CSR_INSNS
        if name == "ecall":
            return self._trap(r, EXC_ECALL_M, 0)
        if name == "ebreak":
            return self._trap(r, EXC_BREAKPOINT, pc)

        rd = (word >> 7) & 31
        rs1 = (word >> 15) & 31
        rs2 = (word >> 20) & 31
        f = ref.decode(word, self.csrs.frm(), self.xtrig_mask)
        if f["illegal"]:                                     # Xtrig rules I1-I5
            return self._trap(r, EXC_ILLEGAL_INSN, word)
        if r.is_csr and not csr_legal(word >> 20, f["csr_write"] == 1):
            return self._trap(r, EXC_ILLEGAL_INSN, word)     # raised in ID: reads nothing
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
        elif name in XU_OF and name.startswith("trig."):
            r.xu, r.xu_rm = XU_OF[name], f["xu_rm"]
            result, r.flags = xu_stub_result(r.xu[1], r.xu_rm, a, b)
            self.csrs.accrue(r.flags)
        elif name in XU_OF:
            r.xu = XU_OF[name]
            result = ref.muldiv(name, a, b)
        elif name in CSR_INSNS:
            addr = word >> 20
            src = rs1 if name.endswith("i") else a
            write = f["csr_write"] == 1
            old = self.csrs.read(addr, self.ex_cycle)
            result = old
            if write:
                new = {"w": src, "s": old | src, "c": old & ~src & MASK32}[name[4]]
                self.csrs.write(addr, new, self.ex_cycle)
                r.csr_wr = True
        elif name == "mret":
            next_pc, r.mret = self.csrs.mret(), True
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

    # Zicsr
    def csr(self, name: str, rd: int, csr, src: int) -> None:
        """CSR instruction; `csr` is an address or a name in CSR, `src` is rs1 or uimm."""
        f3 = {"csrrw": 1, "csrrs": 2, "csrrc": 3, "csrrwi": 5, "csrrsi": 6, "csrrci": 7}[name]
        addr = CSR[csr] if isinstance(csr, str) else csr
        self.word(ref.enc_i(0x73, rd, f3, src, addr))

    # Control transfer
    def branch(self, name: str, rs1: int, rs2: int, target) -> None:
        f3 = {"beq": 0, "bne": 1, "blt": 4, "bge": 5, "bltu": 6, "bgeu": 7}[name]
        self.word(lambda pc: ref.enc_b(0x63, f3, rs1, rs2, self._off(target, pc)))

    def jal(self, rd: int, target) -> None:
        self.word(lambda pc: ref.enc_j(0x6F, rd, self._off(target, pc)))

    def jalr(self, rd: int, rs1: int, imm: int) -> None:
        self.word(ref.enc_i(0x67, rd, 0, rs1, imm))

    def xtrig(self, op: int, rd: int, rs1: int, rs2: int = 0, rm: int = 0b111) -> None:
        """Xtrig (custom-0): funct7 = op (0-7), rm in funct3 (0b111 = DYN). Any
        field values, so illegal encodings too (reserved op or rm, rs2 != 0 on
        a one-operand op)."""
        self.word(ref.enc_r(0x0B, rd, rm, rs1, rs2, op))

    def halt(self) -> None:
        """End of program: a jump to itself (the test stops when it retires)."""
        self.word(ref.enc_j(0x6F, 0, 0))


HALT_WORD = ref.enc_j(0x6F, 0, 0)
ECALL = ref.INSNS[[i.name for i in ref.INSNS].index("ecall")].match
EBREAK = ref.INSNS[[i.name for i in ref.INSNS].index("ebreak")].match
MRET = ref.INSNS[[i.name for i in ref.INSNS].index("mret")].match
WFI = ref.INSNS[[i.name for i in ref.INSNS].index("wfi")].match
FENCE = 0x0FF0_000F
