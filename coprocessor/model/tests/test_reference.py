"""Tests of the golden reference model (reference.py) against ISA spec §4.

Independent evidence, so the reference cannot simply agree with itself:
  - the special-value, constant and small-argument tables of the spec,
    written out here as literal vectors;
  - the host C library (Python's math module, binary64) on random arguments,
    skipping the rare cases too close to a binary32 rounding boundary for a
    binary64 result to decide;
  - large arguments of sin/cos/tan reduced here by a separate route, with π
    to 1100 bits, rather than by mpmath's own reduction;
  - relations that must hold between the five rounding modes.
"""

from __future__ import annotations

import math
import random
import struct

import mpmath
import pytest

import fp32
import reference
from fp32 import Flags, RoundingMode as RM
from reference import Kind, Op, evaluate

SEED = 20261219
NX, UF, NV = Flags.NX, Flags.UF, Flags.NV
NONE = Flags.NONE
QNAN, SNAN = 0x7FC0_0000, 0x7F80_0001
P0, N0, PINF, NINF = 0x0000_0000, 0x8000_0000, 0x7F80_0000, 0xFF80_0000
ONE, M_ONE, TWO, M_TWO = 0x3F80_0000, 0xBF80_0000, 0x4000_0000, 0xC000_0000
HALF, M_HALF = 0x3F00_0000, 0xBF00_0000

# Correctly rounded constants of ISA spec §4.5, as (rounded down, rounded up).
PI = (0x4049_0FDA, 0x4049_0FDB)
PI_2 = (0x3FC9_0FDA, 0x3FC9_0FDB)
PI_4 = (0x3F49_0FDA, 0x3F49_0FDB)
PI3_4 = (0x4016_CBE3, 0x4016_CBE4)


def value(bits: int) -> float:
    return struct.unpack("<f", struct.pack("<I", bits))[0]


def neg(bits: int) -> int:
    return bits ^ 0x8000_0000


def const(pair: tuple[int, int], negative: bool, rm: RM) -> int:
    """The spec's rule for a constant result under rm (§4.5, last paragraph)."""
    down, up = pair
    if not negative:
        return down if rm in (RM.RTZ, RM.RDN) else up
    return neg(up if rm in (RM.RDN, RM.RNE, RM.RMM) else down)


# ---- §4.3–§4.5 special values -----------------------------------------------------

UNARY_SPECIAL = [
    # (op, operand, result, flags), the same in every rounding mode
    (Op.SIN, P0, P0, NONE), (Op.SIN, N0, N0, NONE),
    (Op.TAN, P0, P0, NONE), (Op.TAN, N0, N0, NONE),
    (Op.COS, P0, ONE, NONE), (Op.COS, N0, ONE, NONE),
    (Op.ATAN, P0, P0, NONE), (Op.ATAN, N0, N0, NONE),
    (Op.ASIN, P0, P0, NONE), (Op.ASIN, N0, N0, NONE),
    (Op.ACOS, ONE, P0, NONE),
    *[(op, inf, QNAN, NV) for op in (Op.SIN, Op.COS, Op.TAN) for inf in (PINF, NINF)],
    *[(op, x, QNAN, NV) for op in (Op.ASIN, Op.ACOS) for x in (PINF, NINF, TWO, M_TWO, 0x3F80_0001, 0xBF80_0001)],
    *[(op, QNAN, QNAN, NONE) for op in Op if op is not Op.ATAN2],
    *[(op, 0xFFFF_FFFF, QNAN, NONE) for op in Op if op is not Op.ATAN2],  # payload not propagated
    *[(op, SNAN, QNAN, NV) for op in Op if op is not Op.ATAN2],
    *[(op, 0xFFA0_0000, QNAN, NV) for op in Op if op is not Op.ATAN2],
]


@pytest.mark.parametrize("rm", list(RM))
@pytest.mark.parametrize("op, x, expected, flags", UNARY_SPECIAL)
def test_unary_special_values(op, x, expected, flags, rm):
    res = evaluate(op, x, None, rm)
    assert (res.bits, res.flags) == (expected, flags)


UNARY_CONSTANTS = [
    # (op, operand, constant, negative)
    (Op.ATAN, PINF, PI_2, False), (Op.ATAN, NINF, PI_2, True),
    (Op.ATAN, ONE, PI_4, False), (Op.ATAN, M_ONE, PI_4, True),
    (Op.ASIN, ONE, PI_2, False), (Op.ASIN, M_ONE, PI_2, True),
    (Op.ACOS, P0, PI_2, False), (Op.ACOS, N0, PI_2, False), (Op.ACOS, M_ONE, PI, False),
]


@pytest.mark.parametrize("rm", list(RM))
@pytest.mark.parametrize("op, x, pair, negative", UNARY_CONSTANTS)
def test_unary_constants(op, x, pair, negative, rm):
    res = evaluate(op, x, None, rm)
    assert (res.bits, res.flags) == (const(pair, negative, rm), NX)


def atan2_table():
    """ISA spec §4.5 atan2 table, both signs of y: (y, x, expected) with expected
    either ("exact", bits) or ("const", pair). y > 0 / x > 0 use 2.0 and 0.5."""
    rows = []
    for y_neg in (False, True):
        s = neg if y_neg else (lambda b: b)
        y_inf, y_fin, y_zero = s(PINF), s(TWO), s(P0)
        zero = s(P0)
        for x, c in [(NINF, PI3_4), (M_HALF, PI_2), (N0, PI_2), (P0, PI_2), (HALF, PI_2), (PINF, PI_4)]:
            rows.append((y_inf, x, y_neg, ("const", c)))
        rows += [(y_fin, NINF, y_neg, ("const", PI)), (y_fin, N0, y_neg, ("const", PI_2)),
                 (y_fin, P0, y_neg, ("const", PI_2)), (y_fin, PINF, y_neg, ("exact", zero))]
        rows += [(y_zero, x, y_neg, ("const", PI)) for x in (NINF, M_HALF, N0)]
        rows += [(y_zero, x, y_neg, ("exact", zero)) for x in (P0, HALF, PINF)]
    return rows


@pytest.mark.parametrize("rm", list(RM))
@pytest.mark.parametrize("y, x, y_neg, expected", atan2_table())
def test_atan2_special_values(y, x, y_neg, expected, rm):
    res = evaluate(Op.ATAN2, y, x, rm)
    kind, payload = expected
    if kind == "exact":
        assert (res.bits, res.flags, res.kind) == (payload, NONE, Kind.EXACT)
    else:
        assert (res.bits, res.flags, res.kind) == (const(payload, y_neg, rm), NX, Kind.CONSTANT)


@pytest.mark.parametrize("y, x, flags", [
    (QNAN, ONE, NONE), (ONE, QNAN, NONE), (QNAN, QNAN, NONE), (PINF, QNAN, NONE),
    (SNAN, ONE, NV), (ONE, SNAN, NV), (SNAN, QNAN, NV), (QNAN, 0xFF80_0001, NV),
])
def test_atan2_nan(y, x, flags):
    res = evaluate(Op.ATAN2, y, x)
    assert (res.bits, res.flags) == (QNAN, flags)


def test_constants_table_matches_pi():
    """The §4.5 hex table really is π, π/2, π/4 and 3π/4 rounded down and up."""
    with mpmath.workprec(200):
        for pair, c in [(PI, mpmath.pi), (PI_2, mpmath.pi / 2), (PI_4, mpmath.pi / 4), (PI3_4, 3 * mpmath.pi / 4)]:
            assert fp32.bracket(+c) == pair


# ---- §4.6 small arguments --------------------------------------------------------

# For |x| < T_f the result is x or its neighbour: towards zero for sin/atan,
# away from zero for tan/asin, in the modes the §4.6 table gives.
SMALL_TABLE = {
    #           RNE   RTZ      RDN      RUP      RMM     (for x > 0)
    "towards": ("x", "next0", "next0", "x", "x"),
    "away": ("x", "x", "x", "nextA", "x"),
}


@pytest.mark.parametrize("rm", list(RM))
@pytest.mark.parametrize("op, direction", [(Op.SIN, "towards"), (Op.ATAN, "towards"), (Op.TAN, "away"), (Op.ASIN, "away")])
@pytest.mark.parametrize("x", [0x3500_0000, 0x2000_1234, fp32.MIN_NORMAL, 0x0040_0000, fp32.MIN_SUBNORMAL])
def test_small_argument_rule(op, direction, x, rm):
    for operand in (x, neg(x)):
        negative = operand != x
        # For x < 0 the table applies to |x| with RDN and RUP exchanged.
        mode = {RM.RDN: RM.RUP, RM.RUP: RM.RDN}.get(rm, rm) if negative else rm
        rule = SMALL_TABLE[direction][int(mode)]
        expected = {"x": x, "next0": fp32.next_toward_zero(x), "nextA": x + 1}[rule]
        expected = neg(expected) if negative else expected
        res = evaluate(op, operand, None, rm)
        tiny = fp32.abs_bits(res.bits) < fp32.MIN_NORMAL or (fp32.abs_bits(x) < fp32.MIN_NORMAL)
        assert res.bits == expected, (hex(operand), rm)
        assert NX in res.flags and (UF in res.flags) == tiny


@pytest.mark.parametrize("rm, expected", [(RM.RNE, ONE), (RM.RMM, ONE), (RM.RUP, ONE), (RM.RTZ, 0x3F7F_FFFF), (RM.RDN, 0x3F7F_FFFF)])
def test_cos_of_tiny_is_one_rounded(rm, expected):
    for x in (fp32.MIN_SUBNORMAL, 0x8000_0001, 0x3000_0000):
        assert evaluate(Op.COS, x, None, rm) == (expected, NX, Kind.APPROX)


# ---- Agreement with the C library ----------------------------------------------------

LIBM = {
    Op.SIN: math.sin, Op.COS: math.cos, Op.TAN: math.tan, Op.ATAN: math.atan,
    Op.ASIN: math.asin, Op.ACOS: math.acos, Op.ATAN2: math.atan2,
}


def random_operand(op: Op, rng: random.Random) -> int:
    """A finite operand from the interesting part of the domain."""
    if op in (Op.ASIN, Op.ACOS):
        return fp32.from_float(rng.uniform(-1, 1) * (1 if rng.random() < 0.8 else 2.0 ** -rng.randint(1, 40)))
    if rng.random() < 0.5:
        return fp32.from_float(rng.uniform(-8, 8))
    while True:
        bits = rng.getrandbits(32)
        if fp32.is_finite(bits):
            return bits


@pytest.mark.parametrize("op", list(Op))
def test_agrees_with_libm(op):
    """RNE results equal the binary64 libm result rounded to binary32.

    libm is accurate to about 1 binary64 ulp (2**-52 relative). Vectors whose
    binary64 result lies within 2**-40 (relative) of a binary32 rounding
    boundary are skipped, since a binary64 result cannot decide them.
    """
    rng = random.Random(SEED + op)
    checked = 0
    for _ in range(600):
        a = random_operand(op, rng)
        b = random_operand(op, rng) if op is Op.ATAN2 else None
        args = (value(a),) if b is None else (value(a), value(b))
        d = LIBM[op](*args)
        if d == 0.0:
            continue
        lo = fp32.round_exact(mpmath.mpf(d), RM.RDN).bits
        mid = (value(lo) + value(fp32.next_up(lo))) / 2
        if fp32.is_finite(fp32.next_up(lo)) and abs(d - mid) <= abs(d) * 2.0**-40:
            continue
        expected = fp32.from_float(d)
        assert evaluate(op, a, b, RM.RNE).bits == expected, (op, hex(a), b and hex(b))
        checked += 1
    assert checked > 500


# ---- Large arguments, reduced independently ----------------------------------------


def reduced_reference(op: Op, x_bits: int, rm: RM) -> int:
    """sin/cos/tan of x by explicit reduction x - k·(π/2) with π to 1100 bits.

    A binary32 argument is below 2**128 and has 24 significant bits, so 1100
    bits of π leave hundreds of correct bits in the reduced argument however
    close x is to a multiple of π/2. The reduced value is rounded once, here.
    """
    with mpmath.workprec(1100):
        x = fp32.to_mpf(x_bits)
        half_pi = mpmath.pi / 2
        k = int(mpmath.nint(x / half_pi))
        r = x - k * half_pi
        s, c = mpmath.sin(r), mpmath.cos(r)
        sin_x, cos_x = [(s, c), (c, -s), (-s, -c), (-c, s)][k % 4]
        v = {Op.SIN: sin_x, Op.COS: cos_x, Op.TAN: sin_x / cos_x}[op]
        return fp32.round_exact(v, rm).bits


def near_multiples_of_half_pi(count: int, rng: random.Random) -> list[int]:
    """Binary32 values nearest to k·π/2 for random large k: the hard cases of range reduction."""
    out = []
    with mpmath.workprec(400):
        for _ in range(count):
            k = rng.getrandbits(rng.randint(10, 120))
            bits = fp32.round_exact(k * mpmath.pi / 2, RM.RNE).bits
            if fp32.is_finite(bits):
                out.append(bits)
    return out


@pytest.mark.parametrize("op", [Op.SIN, Op.COS, Op.TAN])
def test_large_arguments(op):
    rng = random.Random(SEED + 100 + op)
    vectors = near_multiples_of_half_pi(40, rng)
    vectors += [rng.randrange(0x5000_0000, fp32.MAX_FINITE + 1) for _ in range(40)]  # magnitudes 2**33 and up
    vectors += [fp32.MAX_FINITE, 0x4B80_0000]  # largest finite, 2**24
    for x in vectors:
        for sign in (0, 0x8000_0000):
            for rm in (RM.RNE, RM.RDN, RM.RUP):
                assert evaluate(op, x | sign, None, rm).bits == reduced_reference(op, x | sign, rm), hex(x | sign)


# ---- Relations between rounding modes -------------------------------------------------


@pytest.mark.parametrize("op", list(Op))
def test_rounding_mode_relations(op):
    """For an inexact result: RDN and RUP are adjacent and bracket the value,
    RTZ is the one nearer zero, and RNE equals RMM (no exact ties occur)."""
    rng = random.Random(SEED + 200 + op)
    for _ in range(150):
        a = random_operand(op, rng)
        b = random_operand(op, rng) if op is Op.ATAN2 else None
        r = {rm: evaluate(op, a, b, rm) for rm in RM}
        if r[RM.RNE].kind is not Kind.APPROX:
            continue
        down, up = r[RM.RDN].bits, r[RM.RUP].bits
        assert fp32.next_up(down) == up
        assert r[RM.RTZ].bits == (down if not fp32.sign_of(up) or fp32.is_zero(up) and not fp32.sign_of(down) else up)
        assert r[RM.RNE].bits in (down, up) and r[RM.RNE].bits == r[RM.RMM].bits
        v = reference.true_value(op, a, b)
        assert fp32.to_mpf(down) < v < fp32.to_mpf(up)
        assert all(NX in r[rm].flags and not r[rm].flags & (NV | Flags.DZ | Flags.OF) for rm in RM)


def test_tan_never_overflows_near_pi_over_2():
    """tan at the binary32 values nearest π/2 is large but finite (ISA spec §4.7)."""
    for x in (0x3FC9_0FDA, 0x3FC9_0FDB, 0xBFC9_0FDB):
        res = evaluate(Op.TAN, x, None, RM.RUP)
        assert fp32.is_finite(res.bits) and res.flags == NX


def test_atan2_tiny_result_underflows():
    """atan2(y, x) with |y/x| tiny and x > 0 is about y/x, and raises UF (§4.6)."""
    res = evaluate(Op.ATAN2, fp32.MIN_NORMAL, 0x7000_0000, RM.RNE)  # 2**-126 / 2**97
    assert res.bits == fp32.POS_ZERO and res.flags == NX | UF
    res = evaluate(Op.ATAN2, fp32.MIN_NORMAL, 0x4000_0000, RM.RNE)  # 2**-126 / 2
    assert res.bits == 0x0040_0000 and res.flags == NX | UF


def test_edge_values_cover_every_class():
    values = reference.edge_values()
    assert any(fp32.is_snan(v) for v in values) and any(fp32.is_qnan(v) for v in values)
    assert any(fp32.is_subnormal(v) for v in values) and fp32.NEG_ZERO in values
    for op in Op:  # every pair evaluates without error
        for a in values:
            for b in (values if op is Op.ATAN2 else [None]):
                evaluate(op, a, b, RM.RDN)


def test_command_line(capsys):
    assert reference.main(["atan2", "1.0", "0x80000000", "--rm", "rup"]) == 0
    out = capsys.readouterr().out
    assert "0x3FC90FDB" in out and "constant" in out
