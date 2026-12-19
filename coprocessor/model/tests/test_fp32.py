"""Tests of the binary32 helpers in fp32.py.

The rounding function is the base of the golden reference, so it is checked
against independent implementations: Python's struct module for encoding,
and binary64 arithmetic (which holds every binary32 value exactly) for the
rounding-mode definitions.
"""

from __future__ import annotations

import math
import random
import struct

import mpmath
import pytest

import fp32
from fp32 import Flags, RoundingMode as RM

SEED = 20261219


def struct_value(bits: int) -> float:
    return struct.unpack("<f", struct.pack("<I", bits))[0]


def struct_bits(x: float) -> int:
    """binary64 -> binary32 conversion by the C library (round to nearest even)."""
    return struct.unpack("<I", struct.pack("<f", x))[0]


def mpf_of(x: float) -> mpmath.mpf:
    with mpmath.workprec(53):
        return mpmath.mpf(x)


def random_double(rng: random.Random) -> float:
    """A double spread over the binary32 range, subnormals and overflow included."""
    return rng.choice([-1, 1]) * math.ldexp(rng.random() + 0.5, rng.randint(-155, 130))


# ---- Encoding ----------------------------------------------------------------------


def test_to_mpf_matches_struct():
    rng = random.Random(SEED)
    patterns = [rng.getrandbits(32) for _ in range(5000)] + [fp32.MIN_SUBNORMAL, fp32.MAX_SUBNORMAL, fp32.MIN_NORMAL, fp32.MAX_FINITE]
    for bits in patterns:
        if fp32.is_finite(bits):
            assert fp32.to_mpf(bits) == mpf_of(struct_value(bits)), hex(bits)
            assert fp32.to_float(bits) == struct_value(bits)


def test_classification():
    assert fp32.is_snan(0x7F80_0001) and fp32.is_snan(0xFFBF_FFFF)
    assert fp32.is_qnan(fp32.CANONICAL_NAN) and not fp32.is_snan(fp32.CANONICAL_NAN)
    assert fp32.is_inf(fp32.NEG_INF) and not fp32.is_nan(fp32.NEG_INF)
    assert fp32.is_zero(fp32.NEG_ZERO) and fp32.is_subnormal(0x8000_0001)
    assert not fp32.is_subnormal(fp32.MIN_NORMAL)


def test_next_up_down_edges():
    assert fp32.next_up(fp32.NEG_ZERO) == fp32.MIN_SUBNORMAL
    assert fp32.next_up(fp32.POS_ZERO) == fp32.MIN_SUBNORMAL
    assert fp32.next_down(fp32.POS_ZERO) == 0x8000_0001
    assert fp32.next_up(0x8000_0001) == fp32.NEG_ZERO
    assert fp32.next_up(fp32.MAX_FINITE) == fp32.POS_INF
    assert fp32.next_down(fp32.NEG_INF) == fp32.NEG_INF
    assert fp32.next_down(fp32.POS_INF) == fp32.MAX_FINITE
    assert fp32.next_up(fp32.MAX_SUBNORMAL) == fp32.MIN_NORMAL
    rng = random.Random(SEED)
    for _ in range(2000):
        bits = rng.getrandbits(32)
        if fp32.is_finite(bits) and fp32.abs_bits(bits) < fp32.MAX_FINITE:
            up, down = fp32.next_up(bits), fp32.next_down(bits)
            assert struct_value(down) < struct_value(bits) < struct_value(up)
            assert fp32.next_down(up) == bits or fp32.is_zero(bits)


# ---- Rounding ----------------------------------------------------------------------


def test_round_nearest_even_matches_struct():
    """RNE against the C library's binary64 -> binary32 conversion, NX included."""
    rng = random.Random(SEED)
    for _ in range(20000):
        x = random_double(rng)
        try:
            expected = struct_bits(x)
        except OverflowError:  # struct refuses to round to infinity
            expected = fp32.NEG_INF if x < 0 else fp32.POS_INF
        got = fp32.round_exact(mpf_of(x), RM.RNE)
        assert got.bits == expected, x
        exact = fp32.is_finite(expected) and struct_value(expected) == x
        assert (Flags.NX in got.flags) == (not exact), x


@pytest.mark.parametrize("rm", list(RM))
def test_round_modes_by_definition(rm):
    """Every mode against its definition, using exact binary64 comparisons.

    RDN gives the largest binary32 value <= x, RUP the smallest >= x, RTZ the
    one of those two nearer zero, and RNE/RMM the nearer of the two, with ties
    broken to even / away from zero.
    """
    rng = random.Random(SEED + rm)
    ties = 0
    for i in range(6000):
        x = random_double(rng)
        if i % 4 == 0:  # an exact tie: halfway between a finite binary32 value and its successor
            b = rng.randrange(0, fp32.MAX_FINITE)
            x = (struct_value(b) + struct_value(b + 1)) / 2 * rng.choice([-1, 1])
            ties += 1
        got = fp32.round_exact(mpf_of(x), rm)
        if Flags.OF in got.flags:
            assert abs(x) > struct_value(fp32.MAX_FINITE), x
            continue
        g = struct_value(got.bits)
        below = g <= x and struct_value(fp32.next_up(got.bits)) > x
        above = g >= x and struct_value(fp32.next_down(got.bits)) < x
        if rm == RM.RDN:
            assert below, x
        elif rm == RM.RUP:
            assert above, x
        elif rm == RM.RTZ:
            assert (below if x > 0 else above), x
        else:
            lo = got.bits if below else fp32.next_down(got.bits)
            hi = fp32.next_up(lo)
            d_lo, d_hi = x - struct_value(lo), struct_value(hi) - x
            if d_lo != d_hi:
                assert got.bits == (lo if d_lo < d_hi else hi), x
            elif rm == RM.RNE:
                assert got.bits & 1 == 0, x
            else:  # RMM: away from zero
                assert abs(g) == max(abs(struct_value(lo)), abs(struct_value(hi))), x
    assert ties > 1000


def test_signed_zero_and_sign_of_tiny_values():
    assert fp32.round_exact(mpmath.mpf(0), RM.RNE) == (fp32.POS_ZERO, Flags.NONE)
    tiny = mpmath.ldexp(mpmath.mpf(1), -200)
    assert fp32.round_exact(-tiny, RM.RNE).bits == fp32.NEG_ZERO
    assert fp32.round_exact(-tiny, RM.RDN).bits == 0x8000_0001
    assert fp32.round_exact(tiny, RM.RUP).bits == fp32.MIN_SUBNORMAL
    assert fp32.round_exact(tiny, RM.RUP).flags == Flags.NX | Flags.UF


def test_tininess_is_detected_after_rounding():
    """RISC-V F detects tininess after rounding (with an unbounded exponent)."""
    two = lambda e: mpmath.ldexp(mpmath.mpf(1), e)  # noqa: E731
    # 2**-126 - 0.75 * 2**-150: with an unbounded exponent it rounds (RNE) to
    # 2**-126 - 2**-150, which is tiny; the binary32 result is 2**-126 itself.
    v = two(-126) - 3 * two(-152)
    assert fp32.round_exact(v, RM.RNE) == (fp32.MIN_NORMAL, Flags.NX | Flags.UF)
    # 2**-126 - 0.25 * 2**-150 rounds to 2**-126 even with an unbounded exponent: not tiny.
    v = two(-126) - two(-152)
    assert fp32.round_exact(v, RM.RNE) == (fp32.MIN_NORMAL, Flags.NX)
    # An exact subnormal is tiny but not inexact: no UF.
    assert fp32.round_exact(two(-140), RM.RNE) == (0x0000_0200, Flags.NONE)
    # RUP of a value just above the largest subnormal reaches 2**-126: tiny before
    # rounding, and with an unbounded exponent it rounds to 2**-126 - 2**-150, so UF.
    v = fp32.to_mpf(fp32.MAX_SUBNORMAL) + two(-160)
    assert fp32.round_exact(v, RM.RUP) == (fp32.MIN_NORMAL, Flags.NX | Flags.UF)


@pytest.mark.parametrize(
    "rm, sign, expected",
    [
        (RM.RNE, 0, fp32.POS_INF), (RM.RMM, 0, fp32.POS_INF), (RM.RUP, 0, fp32.POS_INF),
        (RM.RTZ, 0, fp32.MAX_FINITE), (RM.RDN, 0, fp32.MAX_FINITE),
        (RM.RNE, 1, fp32.NEG_INF), (RM.RDN, 1, fp32.NEG_INF),
        (RM.RTZ, 1, fp32.MAX_FINITE | fp32.SIGN_MASK), (RM.RUP, 1, fp32.MAX_FINITE | fp32.SIGN_MASK),
    ],
)
def test_overflow(rm, sign, expected):
    v = mpmath.ldexp(mpmath.mpf(1), 128) * (-1 if sign else 1)
    assert fp32.round_exact(v, rm) == (expected, Flags.OF | Flags.NX)


def test_round_parts_keeps_every_bit():
    """A wide integer must not be rounded before round_parts sees it."""
    man = (1 << 200) + 1  # just above 2**200: only the last bit makes it inexact
    assert fp32.round_parts(0, man, -200, RM.RUP).bits == fp32.next_up(fp32.ONE)
    assert fp32.round_parts(0, man, -200, RM.RDN) == (fp32.ONE, Flags.NX)


# ---- ulp ---------------------------------------------------------------------------


def test_ulp_definition():
    two = lambda e: mpmath.ldexp(mpmath.mpf(1), e)  # noqa: E731
    assert fp32.ulp(mpmath.mpf(1)) == two(-23)
    assert fp32.ulp(mpmath.mpf("0.999")) == two(-24)
    assert fp32.ulp(+mpmath.pi) == two(-22)
    assert fp32.ulp(two(-130)) == two(-149)  # subnormal range: fixed spacing
    assert fp32.ulp(mpmath.mpf(0)) == two(-149)
    assert fp32.ulp(-two(100)) == two(77)


def test_bracket():
    with mpmath.workprec(100):
        lo, hi = fp32.bracket(+mpmath.pi)
    assert (lo, hi) == (0x4049_0FDA, 0x4049_0FDB)
    assert fp32.bracket(mpmath.mpf(1)) == (fp32.ONE, fp32.ONE)
