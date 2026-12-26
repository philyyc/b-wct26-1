"""Reference model of the RV32IM + Zicsr + Xtrig instruction set for the core's unit tests.

It is written independently of the RTL and in a different style: instructions
are recognised by (mask, match) pairs, as in the riscv-opcodes tables, and each
mnemonic then lists the decoder outputs it implies. The RTL decodes by opcode
and funct fields instead.

Contents:
- instruction encoders for every format (used to build test programs),
- `decode(word, frm, xtrig_mask)`, the expected `core_pkg::decoded_t`,
- `pack_decoded` / `unpack_decoded`, the struct layout as cocotb sees it,
- `alu(op, a, b)` and `branch(...)`, the expected ALU and branch-unit results,
- `muldiv(name, a, b)`, the expected M-extension result (multiplier, divider).
"""

from __future__ import annotations

import random
from dataclasses import dataclass

MASK32 = 0xFFFF_FFFF

# ---- Encodings shared with core_pkg ------------------------------------------------

ALU = {"ADD": 0b0000, "SLL": 0b0001, "SLT": 0b0010, "SLTU": 0b0011, "XOR": 0b0100,
       "SRL": 0b0101, "OR": 0b0110, "AND": 0b0111, "SUB": 0b1000, "SRA": 0b1101}
OPA = {"RS1": 0, "PC": 1, "ZERO": 2}
OPB = {"RS2": 0, "IMM": 1, "FOUR": 2}
RES = {"ALU": 0, "LOAD": 1, "CSR": 2, "XU": 3}
CMP = {"EQ": 0b000, "NE": 0b001, "LT": 0b100, "GE": 0b101, "LTU": 0b110, "GEU": 0b111}
MEM = {"B": 0, "H": 1, "W": 2}
CSR = {"NONE": 0, "RW": 1, "RS": 2, "RC": 3}
XU = {"NONE": 0, "MUL": 1, "DIV": 2, "FPU": 3, "XTRIG": 4}

XTRIG_OPS = {0: "sin", 1: "cos", 2: "tan", 4: "atan", 5: "atan2", 6: "asin", 7: "acos"}
XTRIG_MASK_ALL = 0b1111_0111

# Field order of core_pkg::decoded_t, most significant first, with widths.
DECODED_FIELDS: list[tuple[str, int]] = [
    ("illegal", 1),
    ("rd", 5), ("rs1", 5), ("rs2", 5),
    ("rd_we", 1), ("rs1_used", 1), ("rs2_used", 1),
    ("imm", 32),
    ("op_a_sel", 2), ("op_b_sel", 2), ("alu_op", 4), ("result_sel", 2),
    ("branch", 1), ("jal", 1), ("jalr", 1), ("cmp_op", 3),
    ("mem_read", 1), ("mem_write", 1), ("mem_size", 2), ("mem_unsigned", 1),
    ("csr", 1), ("csr_read", 1), ("csr_write", 1), ("csr_op", 2), ("csr_use_imm", 1), ("csr_addr", 12),
    ("fence", 1), ("ecall", 1), ("ebreak", 1), ("mret", 1), ("wfi", 1),
    ("xu_unit", 3), ("xu_op", 5), ("xu_rm", 3),
]
DECODED_W = sum(w for _, w in DECODED_FIELDS)

# Fields that cause an effect; all are 0 for an illegal instruction.
EFFECT_FIELDS = ("rd_we", "branch", "jal", "jalr", "mem_read", "mem_write", "csr", "csr_read",
                 "csr_write", "fence", "ecall", "ebreak", "mret", "wfi", "xu_unit")


def unpack_decoded(value: int) -> dict[str, int]:
    out = {}
    shift = DECODED_W
    for name, width in DECODED_FIELDS:
        shift -= width
        out[name] = (value >> shift) & ((1 << width) - 1)
    return out


def pack_decoded(fields: dict[str, int]) -> int:
    value = 0
    for name, width in DECODED_FIELDS:
        value = (value << width) | (fields[name] & ((1 << width) - 1))
    return value


# ---- Encoders ----------------------------------------------------------------------


def _bits(value: int, hi: int, lo: int) -> int:
    return (value >> lo) & ((1 << (hi - lo + 1)) - 1)


def enc_r(opcode: int, rd: int, f3: int, rs1: int, rs2: int, f7: int) -> int:
    return (f7 << 25) | (rs2 << 20) | (rs1 << 15) | (f3 << 12) | (rd << 7) | opcode


def enc_i(opcode: int, rd: int, f3: int, rs1: int, imm: int) -> int:
    return ((imm & 0xFFF) << 20) | (rs1 << 15) | (f3 << 12) | (rd << 7) | opcode


def enc_s(opcode: int, f3: int, rs1: int, rs2: int, imm: int) -> int:
    imm &= 0xFFF
    return (_bits(imm, 11, 5) << 25) | (rs2 << 20) | (rs1 << 15) | (f3 << 12) | (_bits(imm, 4, 0) << 7) | opcode


def enc_b(opcode: int, f3: int, rs1: int, rs2: int, imm: int) -> int:
    imm &= 0x1FFF
    return ((_bits(imm, 12, 12) << 31) | (_bits(imm, 10, 5) << 25) | (rs2 << 20) | (rs1 << 15)
            | (f3 << 12) | (_bits(imm, 4, 1) << 8) | (_bits(imm, 11, 11) << 7) | opcode)


def enc_u(opcode: int, rd: int, imm: int) -> int:
    return (imm & 0xFFFF_F000) | (rd << 7) | opcode


def enc_j(opcode: int, rd: int, imm: int) -> int:
    imm &= 0x1F_FFFF
    return ((_bits(imm, 20, 20) << 31) | (_bits(imm, 10, 1) << 21) | (_bits(imm, 11, 11) << 20)
            | (_bits(imm, 19, 12) << 12) | (rd << 7) | opcode)


def sext(value: int, bits: int) -> int:
    """Sign-extend the low `bits` of value, returned as an unsigned 32-bit word."""
    value &= (1 << bits) - 1
    if value >> (bits - 1):
        value -= 1 << bits
    return value & MASK32


def to_signed(value: int) -> int:
    value &= MASK32
    return value - (1 << 32) if value >> 31 else value


# ---- Instruction table (mask, match), after riscv-opcodes ----------------------------


@dataclass(frozen=True)
class Insn:
    name: str
    mask: int
    match: int
    fmt: str  # R, I, S, B, U, J, SHIFT, CSR, CSRI, SYS, FENCE, XTRIG


M_F3 = 0x0000_707F
M_F3F7 = 0xFE00_707F
M_ALL = 0xFFFF_FFFF

INSNS: list[Insn] = [
    Insn("lui", 0x7F, 0x37, "U"),
    Insn("auipc", 0x7F, 0x17, "U"),
    Insn("jal", 0x7F, 0x6F, "J"),
    Insn("jalr", M_F3, 0x67, "I"),
    Insn("beq", M_F3, 0x0063, "B"), Insn("bne", M_F3, 0x1063, "B"),
    Insn("blt", M_F3, 0x4063, "B"), Insn("bge", M_F3, 0x5063, "B"),
    Insn("bltu", M_F3, 0x6063, "B"), Insn("bgeu", M_F3, 0x7063, "B"),
    Insn("lb", M_F3, 0x0003, "I"), Insn("lh", M_F3, 0x1003, "I"), Insn("lw", M_F3, 0x2003, "I"),
    Insn("lbu", M_F3, 0x4003, "I"), Insn("lhu", M_F3, 0x5003, "I"),
    Insn("sb", M_F3, 0x0023, "S"), Insn("sh", M_F3, 0x1023, "S"), Insn("sw", M_F3, 0x2023, "S"),
    Insn("addi", M_F3, 0x0013, "I"), Insn("slti", M_F3, 0x2013, "I"), Insn("sltiu", M_F3, 0x3013, "I"),
    Insn("xori", M_F3, 0x4013, "I"), Insn("ori", M_F3, 0x6013, "I"), Insn("andi", M_F3, 0x7013, "I"),
    Insn("slli", M_F3F7, 0x0000_1013, "SHIFT"), Insn("srli", M_F3F7, 0x0000_5013, "SHIFT"),
    Insn("srai", M_F3F7, 0x4000_5013, "SHIFT"),
    Insn("add", M_F3F7, 0x0000_0033, "R"), Insn("sub", M_F3F7, 0x4000_0033, "R"),
    Insn("sll", M_F3F7, 0x0000_1033, "R"), Insn("slt", M_F3F7, 0x0000_2033, "R"),
    Insn("sltu", M_F3F7, 0x0000_3033, "R"), Insn("xor", M_F3F7, 0x0000_4033, "R"),
    Insn("srl", M_F3F7, 0x0000_5033, "R"), Insn("sra", M_F3F7, 0x4000_5033, "R"),
    Insn("or", M_F3F7, 0x0000_6033, "R"), Insn("and", M_F3F7, 0x0000_7033, "R"),
    Insn("mul", M_F3F7, 0x0200_0033, "R"), Insn("mulh", M_F3F7, 0x0200_1033, "R"),
    Insn("mulhsu", M_F3F7, 0x0200_2033, "R"), Insn("mulhu", M_F3F7, 0x0200_3033, "R"),
    Insn("div", M_F3F7, 0x0200_4033, "R"), Insn("divu", M_F3F7, 0x0200_5033, "R"),
    Insn("rem", M_F3F7, 0x0200_6033, "R"), Insn("remu", M_F3F7, 0x0200_7033, "R"),
    Insn("fence", M_F3, 0x000F, "FENCE"),
    Insn("ecall", M_ALL, 0x0000_0073, "SYS"), Insn("ebreak", M_ALL, 0x0010_0073, "SYS"),
    Insn("mret", M_ALL, 0x3020_0073, "SYS"), Insn("wfi", M_ALL, 0x1050_0073, "SYS"),
    Insn("csrrw", M_F3, 0x1073, "CSR"), Insn("csrrs", M_F3, 0x2073, "CSR"), Insn("csrrc", M_F3, 0x3073, "CSR"),
    Insn("csrrwi", M_F3, 0x5073, "CSRI"), Insn("csrrsi", M_F3, 0x6073, "CSRI"), Insn("csrrci", M_F3, 0x7073, "CSRI"),
] + [
    # Xtrig: custom-0 with funct7 = 0000_nnn (rs2 and rm rules checked in decode()).
    Insn(f"trig.{name}", 0xFE00_007F, (op << 25) | 0x0B, "XTRIG") for op, name in XTRIG_OPS.items()
]

ALU_OF = {
    "add": "ADD", "sub": "SUB", "sll": "SLL", "slt": "SLT", "sltu": "SLTU", "xor": "XOR",
    "srl": "SRL", "sra": "SRA", "or": "OR", "and": "AND",
    "addi": "ADD", "slti": "SLT", "sltiu": "SLTU", "xori": "XOR", "ori": "OR", "andi": "AND",
    "slli": "SLL", "srli": "SRL", "srai": "SRA",
}
LOAD_OF = {"lb": ("B", 0), "lh": ("H", 0), "lw": ("W", 0), "lbu": ("B", 1), "lhu": ("H", 1)}
STORE_OF = {"sb": "B", "sh": "H", "sw": "W"}
MUL_OPS = ["mul", "mulh", "mulhsu", "mulhu"]
DIV_OPS = ["div", "divu", "rem", "remu"]


def lookup(word: int) -> Insn | None:
    hits = [i for i in INSNS if word & i.mask == i.match]
    assert len(hits) <= 1, f"table overlap for {word:#010x}: {[h.name for h in hits]}"
    return hits[0] if hits else None


def decode(word: int, frm: int = 0, xtrig_mask: int = XTRIG_MASK_ALL) -> dict[str, int]:
    """Expected decoder output for `word`, with fcsr.frm = `frm`."""
    rd, rs1, rs2 = _bits(word, 11, 7), _bits(word, 19, 15), _bits(word, 24, 20)
    f3 = _bits(word, 14, 12)
    d = {name: 0 for name, _ in DECODED_FIELDS}
    d.update(rd=rd, rs1=rs1, rs2=rs2)

    insn = lookup(word)
    if insn is None:
        d["illegal"] = 1
        return d

    n, fmt = insn.name, insn.fmt
    imm_i = sext(word >> 20, 12)
    writes_rd = True

    if n == "lui":
        d.update(imm=word & 0xFFFF_F000, op_a_sel=OPA["ZERO"], op_b_sel=OPB["IMM"])
    elif n == "auipc":
        d.update(imm=word & 0xFFFF_F000, op_a_sel=OPA["PC"], op_b_sel=OPB["IMM"])
    elif n == "jal":
        imm = (_bits(word, 31, 31) << 20) | (_bits(word, 19, 12) << 12) | (_bits(word, 20, 20) << 11) \
            | (_bits(word, 30, 21) << 1)
        d.update(jal=1, imm=sext(imm, 21), op_a_sel=OPA["PC"], op_b_sel=OPB["FOUR"])
    elif n == "jalr":
        d.update(jalr=1, rs1_used=1, imm=imm_i, op_a_sel=OPA["PC"], op_b_sel=OPB["FOUR"])
    elif fmt == "B":
        imm = (_bits(word, 31, 31) << 12) | (_bits(word, 7, 7) << 11) | (_bits(word, 30, 25) << 5) \
            | (_bits(word, 11, 8) << 1)
        d.update(branch=1, rs1_used=1, rs2_used=1, cmp_op=CMP[n[1:].upper()], imm=sext(imm, 13))
        writes_rd = False
    elif n in LOAD_OF:
        size, unsigned = LOAD_OF[n]
        d.update(mem_read=1, rs1_used=1, mem_size=MEM[size], mem_unsigned=unsigned, imm=imm_i,
                 op_b_sel=OPB["IMM"], result_sel=RES["LOAD"])
    elif n in STORE_OF:
        imm = (_bits(word, 31, 25) << 5) | _bits(word, 11, 7)
        d.update(mem_write=1, rs1_used=1, rs2_used=1, mem_size=MEM[STORE_OF[n]], imm=sext(imm, 12),
                 op_b_sel=OPB["IMM"])
        writes_rd = False
    elif fmt in ("I", "SHIFT"):
        d.update(rs1_used=1, imm=imm_i, op_b_sel=OPB["IMM"], alu_op=ALU[ALU_OF[n]])
    elif n in ALU_OF:
        d.update(rs1_used=1, rs2_used=1, alu_op=ALU[ALU_OF[n]])
    elif n in MUL_OPS or n in DIV_OPS:
        unit, ops = ("MUL", MUL_OPS) if n in MUL_OPS else ("DIV", DIV_OPS)
        d.update(rs1_used=1, rs2_used=1, xu_unit=XU[unit], xu_op=ops.index(n), result_sel=RES["XU"])
    elif n == "fence":
        d.update(fence=1)
        writes_rd = False
    elif fmt == "SYS":
        d[n] = 1
        writes_rd = False
    elif fmt in ("CSR", "CSRI"):
        op = {"w": "RW", "s": "RS", "c": "RC"}[n[4]]
        d.update(csr=1, csr_op=CSR[op], csr_addr=word >> 20, result_sel=RES["CSR"])
        if fmt == "CSR":
            d.update(rs1_used=1)
        else:
            d.update(csr_use_imm=1, imm=rs1)
        if op == "RW":
            d.update(csr_read=int(rd != 0), csr_write=1)
        else:
            d.update(csr_read=1, csr_write=int(rs1 != 0))
    elif fmt == "XTRIG":
        op = _bits(word, 27, 25)
        rm = frm if f3 == 0b111 else f3
        legal = ((xtrig_mask >> op) & 1) and (op == 5 or rs2 == 0) and f3 not in (0b101, 0b110) and rm <= 0b100
        if not legal:
            d["illegal"] = 1
            return d
        d.update(rs1_used=1, rs2_used=int(op == 5), xu_unit=XU["XTRIG"], xu_op=op, xu_rm=rm,
                 result_sel=RES["XU"])
    else:
        raise AssertionError(f"no expectation for {n}")

    d["rd_we"] = int(writes_rd and rd != 0)
    return d


# ---- ALU and branch unit -------------------------------------------------------------


def alu(op: str, a: int, b: int) -> int:
    sh = b & 31
    if op == "ADD":
        r = a + b
    elif op == "SUB":
        r = a - b
    elif op == "SLL":
        r = a << sh
    elif op == "SLT":
        r = int(to_signed(a) < to_signed(b))
    elif op == "SLTU":
        r = int(a < b)
    elif op == "XOR":
        r = a ^ b
    elif op == "SRL":
        r = a >> sh
    elif op == "SRA":
        r = to_signed(a) >> sh
    elif op == "OR":
        r = a | b
    elif op == "AND":
        r = a & b
    else:
        raise ValueError(op)
    return r & MASK32


def branch(kind: str, cmp: str, pc: int, rs1: int, rs2: int, imm: int) -> tuple[int, int, int]:
    """(taken, target, misaligned) for kind in {"none", "branch", "jal", "jalr"}."""
    s1, s2 = to_signed(rs1), to_signed(rs2)
    cond = {"EQ": rs1 == rs2, "NE": rs1 != rs2, "LT": s1 < s2, "GE": s1 >= s2,
            "LTU": rs1 < rs2, "GEU": rs1 >= rs2}[cmp]
    if kind == "jalr":
        target = (rs1 + imm) & MASK32 & ~1
    else:
        target = (pc + imm) & MASK32
    taken = kind in ("jal", "jalr") or (kind == "branch" and cond)
    return int(taken), target, int(taken and target % 4 != 0)


def muldiv(name: str, a: int, b: int) -> int:
    """Result of an M instruction, from the ISA manual's definitions.

    Products are formed exactly on Python integers and the wanted word taken
    out. Division rounds toward zero; division by zero gives all ones (rem: the
    dividend), and the signed overflow -2^31 / -1 gives -2^31 (rem: 0).
    """
    sa, sb = to_signed(a), to_signed(b)
    if name == "mul":
        r = a * b
    elif name == "mulh":
        r = (sa * sb) >> 32
    elif name == "mulhsu":
        r = (sa * b) >> 32
    elif name == "mulhu":
        r = (a * b) >> 32
    elif name in ("div", "rem"):
        if sb == 0:
            q, rem = -1, sa
        elif sa == -(1 << 31) and sb == -1:
            q, rem = sa, 0
        else:
            q = abs(sa) // abs(sb) * (1 if (sa < 0) == (sb < 0) else -1)
            rem = sa - q * sb
        r = q if name == "div" else rem
    elif name in ("divu", "remu"):
        if b == 0:
            q, rem = MASK32, a
        else:
            q, rem = a // b, a % b
        r = q if name == "divu" else rem
    else:
        raise ValueError(name)
    return r & MASK32


# ---- Operand generators ---------------------------------------------------------------

CORNER_WORDS = [0, 1, 2, 0x7FFF_FFFF, 0x8000_0000, 0x8000_0001, 0xFFFF_FFFF, 0xFFFF_FFFE,
                0x0000_FFFF, 0xFFFF_0000, 0x5555_5555, 0xAAAA_AAAA, 31, 32, 33]


def random_word(rng: random.Random) -> int:
    """A 32-bit operand: corner values, small magnitudes or uniform random."""
    pick = rng.random()
    if pick < 0.2:
        return rng.choice(CORNER_WORDS)
    if pick < 0.35:
        return rng.randint(-64, 64) & MASK32
    return rng.getrandbits(32)
