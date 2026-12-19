"""Tests of the C bit-accurate model (c/, through xtrig_c.py) against the golden reference.

The exhaustive and large random sweeps run with the C sweep tool and MPFR
(doc/accuracy_report.md). These tests are the fast regression that runs in CI:
  - the back-end rounder against fp32.round_parts (validated in test_fp32.py);
  - range reduction against mpmath, including the P1.4 worst cases;
  - both engines against accuracy.check on special values and random inputs,
    with the design target eps = 1/16 (ISA spec 4.2.1).
"""

from __future__ import annotations

import random
from fractions import Fraction
from pathlib import Path

import mpmath
import pytest

import fp32
import reference
import xtrig_c
from accuracy import check
from fp32 import Flags, RoundingMode as RM
from reference import Op

SEED = 20261219
EPS_TARGET = Fraction(1, 16)
WORST_CASES = Path(__file__).resolve().parent.parent / "vectors" / "rr_worst_cases.txt"


@pytest.fixture(scope="module", params=["CORDIC", "POLY"])
def model(request):
    return xtrig_c.Model(request.param)


def test_rounder_matches_reference_rounding():
    """xt_round normalises z to a 64-bit mantissa and appends a sticky 1 below it."""
    rng = random.Random(SEED)
    for _ in range(20000):
        sign, man, exp = rng.getrandbits(1), rng.getrandbits(rng.randint(1, 64)) or 1, rng.randint(-240, 70)
        rm = RM(rng.randrange(5))
        shift = 64 - man.bit_length()
        expected = fp32.round_parts(sign, 2 * (man << shift) + 1, exp - shift - 1, rm)
        assert xtrig_c.round_val(sign, man, exp, rm) == (expected.bits, expected.flags), (sign, man, exp, rm)


def worst_case_inputs() -> list[int]:
    return [int(line.split()[0], 16) for line in WORST_CASES.read_text().splitlines() if line and not line.startswith("#")]


def test_range_reduction():
    rng = random.Random(SEED)
    inputs = worst_case_inputs() + [rng.randrange(0x3980_0000, 0x7F80_0000) for _ in range(3000)]
    inputs += [0x3F49_0FDA, 0x3F49_0FDB, 0x3FC9_0FDB, 0x7F7F_FFFF]
    for a in inputs:
        n, f = xtrig_c.range_reduce(a)
        with mpmath.workprec(600):
            t = fp32.to_mpf(a) * 2 / mpmath.pi
            k = mpmath.nint(t)
            exact_f = t - k
        assert n == int(k) % 4, hex(a)
        # relative error of f: below 2^-40 (doc/range_reduction.md)
        assert abs(f - exact_f) <= abs(exact_f) * mpmath.ldexp(1, -40), hex(a)


def test_worst_case_list_is_hard():
    """Each listed input really has |f| < 2^-lz, with f = x*2/pi - nearest integer, checked with mpmath."""
    for line in WORST_CASES.read_text().splitlines():
        if not line or line.startswith("#"):
            continue
        bits, lz, parity = line.split()
        a = int(bits, 16)
        with mpmath.workprec(300):
            t = fp32.to_mpf(a) * 2 / mpmath.pi
            n = mpmath.nint(t)
            assert mpmath.ldexp(1, -int(lz) - 1) <= abs(t - n) < mpmath.ldexp(1, -int(lz)), bits
            assert ("odd" if int(n) % 2 else "even") == parity, bits


@pytest.mark.parametrize("op", list(Op))
def test_special_and_edge_values(model, op):
    values = reference.edge_values()
    for a in values:
        for b in (values if op is Op.ATAN2 else [None]):
            for rm in RM:
                bits, flags = model.eval(op, a, b, rm)
                chk = check(op, a, b, rm, bits, flags, eps=EPS_TARGET)
                assert chk.ok, (model.engine, op.name, hex(a), b and hex(b), rm.name, hex(bits), flags, chk.reason)


def random_operand(op: Op, rng: random.Random) -> int:
    r = rng.random()
    if op in (Op.ASIN, Op.ACOS):
        x = rng.uniform(-1, 1)
        if r < 0.2:
            x = 1 - 2.0 ** -rng.randint(1, 24) * rng.random()  # near 1 (R3)
        return fp32.from_float(x)
    if r < 0.4:
        return fp32.from_float(rng.uniform(-4, 4))
    while True:
        a = rng.getrandbits(32)
        if fp32.is_finite(a):
            return a


@pytest.mark.parametrize("op", list(Op))
def test_random_inputs(model, op):
    rng = random.Random(SEED + int(op))
    for _ in range(400):
        a = random_operand(op, rng)
        b = random_operand(op, rng) if op is Op.ATAN2 else None
        rm = RM(rng.randrange(5))
        bits, flags = model.eval(op, a, b, rm)
        chk = check(op, a, b, rm, bits, flags, eps=EPS_TARGET)
        assert chk.ok, (model.engine, op.name, hex(a), b and hex(b), rm.name, hex(bits), flags, chk.reason)


def test_hard_range_reduction_inputs(model):
    for a in worst_case_inputs():
        for op in (Op.SIN, Op.COS, Op.TAN):
            for rm in (RM.RNE, RM.RUP):
                bits, flags = model.eval(op, a, None, rm)
                assert check(op, a, None, rm, bits, flags, eps=EPS_TARGET).ok, (model.engine, op.name, hex(a))


def test_atan2_small_ratio_rule(model):
    """atan2 with x > 0 and an exact quotient below T_f is correctly rounded in every mode (ISA spec 4.6)."""
    t = {Op.ATAN2: 0x3980_0000}
    rng = random.Random(SEED)
    cases = [(0x3500_0000, fp32.ONE), (0xB500_0000, 0x4000_0000), (0x0000_0001, 0x3F80_0000),
             (0x0080_0000, 0x4B00_0000), (0x3980_0000 - 1, fp32.ONE), (0x2A40_0000, 0x3FC0_0000)]
    for _ in range(60):  # random exact quotients: y = q * x with x a power of two times a small odd number
        x = ((rng.randrange(100, 200) << 23) | (rng.randrange(1, 8) << 20)) & 0x7FFF_FFFF
        q = (rng.randrange(1, 114) << 23) | rng.getrandbits(23)
        y = fp32.round_exact(fp32.to_mpf(q) * fp32.to_mpf(x), RM.RTZ)
        if not y.flags:
            cases.append((y.bits | (rng.getrandbits(1) << 31), x))
    for y, x in cases:
        assert fp32.exact_quotient(y, x) is not None
        assert model.compute(Op.ATAN2, y, x).path == 1, (hex(y), hex(x))
        for rm in RM:
            bits, flags = model.eval(Op.ATAN2, y, x, rm)
            chk = check(Op.ATAN2, y, x, rm, bits, flags, eps=EPS_TARGET, small_arg_thresholds=t)
            assert chk.ok, (model.engine, hex(y), hex(x), rm.name, chk.reason)
    # the rule does not apply to x < 0, to inexact quotients, or at T_f itself
    for y, x in ((0x3500_0000, 0xBF80_0000), (0x3500_0000, 0x4040_0000), (0x3980_0000, fp32.ONE)):
        assert model.compute(Op.ATAN2, y, x).path != 1, (hex(y), hex(x))


def test_internal_value_is_close(model):
    """z itself (before rounding) is within the design target eps of the true value."""
    rng = random.Random(SEED)
    for op in Op:
        for _ in range(100):
            a = random_operand(op, rng)
            b = random_operand(op, rng) if op is Op.ATAN2 else None
            if model.compute(op, a, b).path != 3:  # only engine results are bounded by eps;
                continue                              # small-argument and constant ones are exact-rounded
            z = model.z(op, a, b)
            v = reference.true_value(op, a, b)
            with mpmath.workprec(200):
                assert abs(z - v) / fp32.ulp(v) <= EPS_TARGET, (op.name, hex(a))
