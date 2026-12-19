"""Tests of the conformance checker (accuracy.py) against ISA spec §4.2–§4.7.

Results are built by hand from the reference: the correct one, its
neighbours, and wrong flags. Each must get the verdict the spec gives it.
"""

from __future__ import annotations

import random
from fractions import Fraction

import mpmath
import pytest

import fp32
from accuracy import Summary, Verdict, check, ulp_error
from fp32 import Flags, RoundingMode as RM
from reference import Op, evaluate, true_value

SEED = 20261219
NX, UF = Flags.NX, Flags.UF


def random_sin_operands(n: int, rng: random.Random) -> list[int]:
    return [fp32.from_float(rng.uniform(-6, 6)) for _ in range(n)]


def distance_in_ulp(f_bits: int, v: mpmath.mpf) -> float:
    return ulp_error(f_bits, v)


@pytest.mark.parametrize("rm", list(RM))
def test_reference_result_is_correct(rm):
    rng = random.Random(SEED + rm)
    for op in Op:
        for _ in range(20):
            a = rng.getrandbits(32)
            b = rng.getrandbits(32) if op is Op.ATAN2 else None
            ref = evaluate(op, a, b, rm)
            chk = check(op, a, b, rm, ref.bits, ref.flags)
            assert chk.verdict is Verdict.CORRECT, (op, hex(a), chk.reason)
            if chk.ulp_error is not None:
                # < 1/2 ulp in nearest modes, < 1 ulp in directed ones; a float
                # shows an error of 1 - 2**-200 (sin of a tiny x) as 1.0.
                assert chk.ulp_error <= (0.5 if rm in fp32.NEAREST_MODES else 1.0)


@pytest.mark.parametrize("rm", [RM.RNE, RM.RMM])
def test_nearest_modes_accept_faithful_and_reject_the_rest(rm):
    rng = random.Random(SEED)
    for a in random_sin_operands(200, rng):
        ref = evaluate(Op.SIN, a, None, rm)
        if fp32.is_zero(ref.bits):
            continue
        down, up = fp32.bracket(true_value(Op.SIN, a))
        other = up if ref.bits == down else down
        chk = check(Op.SIN, a, None, rm, other, NX)
        assert chk.verdict is Verdict.FAITHFUL and 0.5 <= chk.ulp_error < 1.0
        beyond = fp32.next_up(up)
        assert check(Op.SIN, a, None, rm, beyond, NX).verdict is Verdict.FAIL


@pytest.mark.parametrize("rm", [RM.RTZ, RM.RDN, RM.RUP])
def test_directed_modes_classify_e1_and_e2(rm):
    """Wrong side (E1) and overshoot (E2) are accepted only when v is within
    eps ulp of the binary32 value involved; everything else fails."""
    eps = Fraction(1, 4)
    rng = random.Random(SEED + rm)
    seen = {Verdict.E1_WRONG_SIDE: 0, Verdict.E2_OVERSHOOT: 0, Verdict.FAIL: 0}
    for a in random_sin_operands(400, rng):
        v = true_value(Op.SIN, a)
        ref = evaluate(Op.SIN, a, None, rm)
        down, up = fp32.bracket(v)
        other = up if ref.bits == down else down
        step = {RM.RUP: fp32.next_up, RM.RDN: fp32.next_down}.get(rm, fp32.next_toward_zero)(ref.bits)

        e1 = check(Op.SIN, a, None, rm, other, NX, eps=eps)
        expect_e1 = distance_in_ulp(other, v) <= eps
        assert e1.verdict is (Verdict.E1_WRONG_SIDE if expect_e1 else Verdict.FAIL)
        if expect_e1:
            assert e1.ulp_error <= eps
        seen[e1.verdict] += 1

        e2 = check(Op.SIN, a, None, rm, step, NX, eps=eps)
        expect_e2 = distance_in_ulp(ref.bits, v) <= eps
        assert e2.verdict is (Verdict.E2_OVERSHOOT if expect_e2 else Verdict.FAIL)
        if expect_e2:
            assert 1.0 < e2.ulp_error < 2 + eps
        seen[e2.verdict] += 1

        two_steps = {RM.RUP: fp32.next_up, RM.RDN: fp32.next_down}.get(rm, fp32.next_toward_zero)(step)
        assert check(Op.SIN, a, None, rm, two_steps, NX, eps=Fraction(1, 2)).verdict is Verdict.FAIL
    assert all(n > 20 for n in seen.values()), seen


def test_e2_across_a_power_of_two():
    """Overshoot from just below 2**k into the wider binade: error up to (2 + eps) ulp(v).

    cos(x) for small x lies just below 1.0 = 2**0. RUP gives 1.0, and an
    overshoot gives nextUp(1.0), whose spacing is twice ulp(v).
    """
    x = 0x3980_0000  # 2**-12: cos(x) = 1 - 2**-25 + ..., within 1/2 ulp below 1
    v = true_value(Op.COS, x)
    assert evaluate(Op.COS, x, None, RM.RUP).bits == fp32.ONE
    chk = check(Op.COS, x, None, RM.RUP, fp32.next_up(fp32.ONE), NX, eps=Fraction(1, 2))
    assert chk.verdict is Verdict.E2_OVERSHOOT
    assert 2.0 < chk.ulp_error < 2.5
    assert chk.ulp_error == pytest.approx(float((fp32.to_mpf(0x3F80_0001) - v) / fp32.ulp(v)))


@pytest.mark.parametrize("rm", [RM.RNE, RM.RTZ, RM.RUP])
def test_tiny_argument_bracket(rm):
    """sin(x) for x = 2**-120: v differs from x only in its ~240th bit."""
    x = 0x0380_0000
    ref = evaluate(Op.SIN, x, None, rm)
    other = x if ref.bits != x else fp32.next_down(x)
    chk = check(Op.SIN, x, None, rm, other, NX)
    expected = Verdict.FAITHFUL if rm is RM.RNE else Verdict.E1_WRONG_SIDE if rm is RM.RTZ else Verdict.FAIL
    assert chk.verdict is expected, chk.reason


def test_flags_are_checked():
    a = fp32.from_float(1.0)
    ref = evaluate(Op.SIN, a)
    assert check(Op.SIN, a, None, RM.RNE, ref.bits, Flags.NONE).reason == "NX must be set"
    assert not check(Op.SIN, a, None, RM.RNE, ref.bits, NX | Flags.OF).ok
    assert not check(Op.SIN, a, None, RM.RNE, ref.bits, NX | Flags.NV).ok
    assert not check(Op.SIN, a, None, RM.RNE, ref.bits, NX | UF).ok
    # Tiny result: UF required.
    tiny = 0x0000_0100
    ref = evaluate(Op.SIN, tiny)
    assert check(Op.SIN, tiny, None, RM.RNE, ref.bits, NX | UF).ok
    assert not check(Op.SIN, tiny, None, RM.RNE, ref.bits, NX).ok


def test_special_results_must_be_exact():
    # NaN: only the canonical NaN, with NV only for a signalling operand.
    assert check(Op.SIN, fp32.POS_INF, None, RM.RNE, fp32.CANONICAL_NAN, Flags.NV).ok
    assert not check(Op.SIN, fp32.POS_INF, None, RM.RNE, 0x7FC0_0001, Flags.NV).ok
    assert not check(Op.SIN, fp32.POS_INF, None, RM.RNE, fp32.CANONICAL_NAN, Flags.NONE).ok
    # Exact: sin(-0) = -0 with no flags; +0 is wrong.
    assert check(Op.SIN, fp32.NEG_ZERO, None, RM.RNE, fp32.NEG_ZERO, Flags.NONE).ok
    assert not check(Op.SIN, fp32.NEG_ZERO, None, RM.RNE, fp32.POS_ZERO, Flags.NONE).ok
    # Constant: the faithful-but-not-correct neighbour of π/2 is rejected.
    assert check(Op.ATAN, fp32.POS_INF, None, RM.RNE, 0x3FC9_0FDB, NX).ok
    chk = check(Op.ATAN, fp32.POS_INF, None, RM.RNE, 0x3FC9_0FDA, NX)
    assert chk.verdict is Verdict.FAIL and chk.ulp_error < 1


def test_small_argument_threshold_demands_correct_rounding():
    x = 0x3500_0000  # 2**-21
    ref = evaluate(Op.SIN, x, None, RM.RNE)
    neighbour = fp32.next_down(ref.bits)
    assert check(Op.SIN, x, None, RM.RNE, neighbour, NX).verdict is Verdict.FAITHFUL
    chk = check(Op.SIN, x, None, RM.RNE, neighbour, NX, small_arg_thresholds={Op.SIN: 0x3980_0000})
    assert chk.verdict is Verdict.FAIL


def test_atan2_small_ratio_rule_demands_correct_rounding():
    y, x = 0x3500_0000, fp32.ONE  # y/x = 2**-21, exactly representable
    t = {Op.ATAN2: 0x3980_0000}
    # atan2 lies just below 2**-21: RDN must give nextDown(2**-21); 2**-21 itself is E1
    assert evaluate(Op.ATAN2, y, x, RM.RDN).bits == fp32.next_down(y)
    assert check(Op.ATAN2, y, x, RM.RDN, y, NX).verdict is Verdict.E1_WRONG_SIDE
    assert check(Op.ATAN2, y, x, RM.RDN, y, NX, small_arg_thresholds=t).verdict is Verdict.FAIL
    # outside the rule (x < 0, an inexact quotient, a quotient at T_f) a faithful result stays faithful
    for yy, xx in ((y, fp32.negate(x)), (y, 0x4040_0000), (0x3980_0000, fp32.ONE)):
        lo, hi = fp32.bracket(true_value(Op.ATAN2, yy, xx))
        other = hi if evaluate(Op.ATAN2, yy, xx, RM.RNE).bits == lo else lo
        assert check(Op.ATAN2, yy, xx, RM.RNE, other, NX, small_arg_thresholds=t).verdict is Verdict.FAITHFUL


def test_exact_quotient():
    assert fp32.exact_quotient(0x3F80_0000, 0x4000_0000) == 0x3F00_0000          # 1/2
    assert fp32.exact_quotient(0x3F80_0000, 0x4040_0000) is None                 # 1/3
    assert fp32.exact_quotient(0x0000_0001, 0x4000_0000) is None                 # 2**-150: below the quantum
    assert fp32.exact_quotient(0x0000_0002, 0xC000_0000) == 0x8000_0001          # -2**-149
    assert fp32.exact_quotient(0x7F7F_FFFF, 0x0000_0001) is None                 # overflows
    assert fp32.exact_quotient(0x4040_0000, 0x3FC0_0000) == 0x4000_0000          # 3 / 1.5
    assert fp32.exact_quotient(0, 0x3F80_0000) is None


def test_summary():
    s = Summary()
    rng = random.Random(SEED)
    for a in random_sin_operands(50, rng):
        ref = evaluate(Op.SIN, a, None, RM.RNE)
        s.add(a, None, ref.bits, check(Op.SIN, a, None, RM.RNE, ref.bits, ref.flags))
    bad = fp32.from_float(1.0)
    s.add(bad, None, fp32.ONE, check(Op.SIN, bad, None, RM.RNE, fp32.ONE, NX))
    assert s.count == 51 and not s.ok and len(s.failures) == 1
    assert s.rate(Verdict.CORRECT) == pytest.approx(50 / 51)
    assert s.max_ulp_error > 1 and s.worst == (bad, None, fp32.ONE)
