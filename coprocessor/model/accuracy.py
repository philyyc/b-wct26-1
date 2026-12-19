"""Accuracy and conformance checks of an Xtrig result against the ISA spec (task P1.3).

``check`` takes one result produced by an implementation (the C bit-accurate
model, the RTL, or anything else) and judges it against the golden reference
under the rules of doc/xtrig_isa_spec.md §4:

  NaN, exact and constant results (§4.3–§4.5)   must match the reference bit for bit
  small arguments, |x| < T_f (§4.6)             must be correctly rounded, once T_f is known
  atan2 with x > 0 and an exact y/x below T_f    the same (small-ratio rule, §4.6)
  RNE, RMM (§4.2.2)                             correctly rounded, or faithful
  RTZ, RDN, RUP (§4.2.2–§4.2.3)                 correctly rounded, or exception E1 or E2
  flags (§4.3–§4.7)                             NV, DZ, OF and NX exactly; UF from the result

It also measures the error in ulp of the true value, |res - v| / ulp(v),
with ulp() as defined in §4.2.1. Sweeps (P1.9) aggregate these per function
and mode with ``Summary``.

Precision: verdicts are exact, except that the eps comparison for E1/E2 uses
v to VALUE_PREC bits, so a distance within about 2**-160 ulp of eps itself
could be misjudged. Reported ulp errors are floats (e.g. 1 - 2**-200 prints
as 1.0).
"""

from __future__ import annotations

import enum
from collections import Counter
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Mapping, Optional

import mpmath

import fp32
from fp32 import Flags, RoundingMode
from reference import Kind, Op, evaluate, true_value

DEFAULT_EPS = Fraction(1, 4)  # the largest ε for which the guarantees of §4.2.2 hold
VALUE_PREC = 192              # bits of v used to measure errors and classify E1/E2


class Verdict(enum.Enum):
    CORRECT = "correctly rounded"
    FAITHFUL = "faithful"                # RNE/RMM: the other bracketing value
    E1_WRONG_SIDE = "E1 (wrong side)"    # directed: faithful, wrong side of v
    E2_OVERSHOOT = "E2 (overshoot)"      # directed: one value past the correct result
    FAIL = "fail"

    @property
    def ok(self) -> bool:
        return self is not Verdict.FAIL


@dataclass(frozen=True)
class Check:
    verdict: Verdict
    ulp_error: Optional[float]  # |res - v| / ulp(v); None when the reference is NaN
    expected: int               # the correctly rounded result
    expected_flags: Flags
    reason: str = ""

    @property
    def ok(self) -> bool:
        return self.verdict.ok


def ulp_error(res_bits: int, v: mpmath.mpf) -> float:
    """|res - v| / ulp(v) for a finite result and true value v (ISA spec §4.2.1)."""
    if not fp32.is_finite(res_bits):
        return float("inf")
    with mpmath.workprec(VALUE_PREC):
        return float(abs(fp32.to_mpf(res_bits) - v) / fp32.ulp(v))


def _mode_step(bits: int, rm: RoundingMode) -> Optional[int]:
    """The binary32 value one step past `bits` in the direction rounding mode `rm` rounds."""
    if rm == RoundingMode.RUP:
        return fp32.next_up(bits)
    if rm == RoundingMode.RDN:
        return fp32.next_down(bits)
    if fp32.is_zero(bits):  # RTZ: nothing lies closer to zero
        return None
    return fp32.next_toward_zero(bits)


def _check_uf(res_bits: int, res_flags: Flags) -> Optional[str]:
    """UF rule of §4.6 for an inexact result: UF iff tiny, tininess after rounding.

    The implementation's tininess depends on its internal value z, which is
    not visible. It is fixed by the result except at ±2**-126, which z just
    below 2**-126 can round up to while still being tiny, so either is accepted there.
    """
    mag = fp32.abs_bits(res_bits)
    uf = Flags.UF in res_flags
    if mag < fp32.MIN_NORMAL and not uf:
        return "UF not set on a tiny inexact result"
    if mag > fp32.MIN_NORMAL and uf:
        return "UF set on a result that is not tiny"
    return None


def check(
    op: Op,
    a: int,
    b: Optional[int],
    rm: RoundingMode,
    res_bits: int,
    res_flags: Flags,
    eps: Fraction = DEFAULT_EPS,
    small_arg_thresholds: Optional[Mapping[Op, int]] = None,
) -> Check:
    """Judge one result against ISA spec §4.

    eps: the engine's proven error bound in ulp (§4.2.1). An E1 or E2 result is
        accepted only if v lies within eps ulp of the binary32 value involved.
    small_arg_thresholds: T_f per operation, as a binary32 bit pattern of the
        threshold magnitude (set in P1.5). Results for |x| < T_f must then be
        correctly rounded. For ATAN2 the threshold applies to the quotient y/x
        when x > 0 and y/x is exactly representable (small-ratio rule).
        Operations not listed have no such rule.
    """
    op, rm = Op(op), RoundingMode(rm)
    res_flags = Flags(res_flags)
    ref = evaluate(op, a, b, rm)

    def result(verdict: Verdict, err: Optional[float], reason: str = "") -> Check:
        return Check(verdict, err, ref.bits, ref.flags, reason)

    # NaN, exact and constant results: bit for bit, flags included.
    if ref.kind is not Kind.APPROX or _is_small_arg(op, a, b, small_arg_thresholds):
        v = true_value(op, a, b, VALUE_PREC)
        err = None if v is None else ulp_error(res_bits, v)
        if (res_bits, res_flags) == (ref.bits, ref.flags):
            return result(Verdict.CORRECT, err)
        return result(Verdict.FAIL, err, f"{ref.kind.value} result must be correctly rounded, with exact flags")

    # Approximated results.
    v = true_value(op, a, b, VALUE_PREC)
    err = ulp_error(res_bits, v)

    bad_flags = res_flags & (Flags.NV | Flags.DZ | Flags.OF)
    if bad_flags:
        return result(Verdict.FAIL, err, f"flags {bad_flags!r} must not be set")
    if Flags.NX not in res_flags:
        return result(Verdict.FAIL, err, "NX must be set")
    uf_problem = _check_uf(res_bits, res_flags)
    if uf_problem:
        return result(Verdict.FAIL, err, uf_problem)

    if res_bits == ref.bits:
        return result(Verdict.CORRECT, err)

    # The bracket comes from the reference's directed results, which are exact.
    # fp32.bracket(v) would not do: for sin(x) with x tiny, v to VALUE_PREC bits
    # can equal x itself, a binary32 value, and the bracket would collapse.
    down = ref.bits if rm == RoundingMode.RDN else evaluate(op, a, b, RoundingMode.RDN).bits
    up = ref.bits if rm == RoundingMode.RUP else evaluate(op, a, b, RoundingMode.RUP).bits
    within_eps = _within_eps(v, eps)
    if rm in fp32.NEAREST_MODES:
        if res_bits in (down, up):
            return result(Verdict.FAITHFUL, err)
        return result(Verdict.FAIL, err, "not faithful (outside the two values bracketing v)")

    # Directed modes: the correct result is one bracketing value, `other` the second.
    other = up if ref.bits == down else down
    if res_bits == other:
        if within_eps(res_bits):
            return result(Verdict.E1_WRONG_SIDE, err)
        return result(Verdict.FAIL, err, f"wrong side of v by more than eps = {eps} ulp")
    if res_bits == _mode_step(ref.bits, rm):
        if within_eps(ref.bits):
            return result(Verdict.E2_OVERSHOOT, err)
        return result(Verdict.FAIL, err, f"overshoot, but v is not within eps = {eps} ulp of the correct result")
    return result(Verdict.FAIL, err, "neither correctly rounded nor exception E1 or E2")


def _within_eps(v: mpmath.mpf, eps: Fraction):
    """A predicate: is binary32 value f within eps * ulp(v) of v?"""

    def pred(f_bits: int) -> bool:
        with mpmath.workprec(VALUE_PREC):
            return abs(fp32.to_mpf(f_bits) - v) <= mpmath.mpf(eps.numerator) / eps.denominator * fp32.ulp(v)

    return pred


def _is_small_arg(op: Op, a: int, b: Optional[int], thresholds: Optional[Mapping[Op, int]]) -> bool:
    if not thresholds or op not in thresholds or not fp32.is_finite(a):
        return False
    if op is Op.ATAN2:
        if b is None or fp32.sign_of(b):
            return False
        a = fp32.exact_quotient(a, b)  # the rule looks at y/x, and only when it is exact
        if a is None:
            return False
    return fp32.abs_bits(a) < fp32.abs_bits(thresholds[op])


# ---- Aggregation ----------------------------------------------------------------------


@dataclass
class Summary:
    """Running statistics for one function and rounding mode, as ISA spec §6 reports them."""

    count: int = 0
    verdicts: Counter = field(default_factory=Counter)
    max_ulp_error: float = 0.0
    worst: Optional[tuple] = None  # (a, b, res_bits) of the largest error
    failures: list = field(default_factory=list)
    max_failures_kept: int = 20

    def add(self, a: int, b: Optional[int], res_bits: int, chk: Check) -> None:
        self.count += 1
        self.verdicts[chk.verdict] += 1
        if chk.ulp_error is not None and chk.ulp_error > self.max_ulp_error:
            self.max_ulp_error = chk.ulp_error
            self.worst = (a, b, res_bits)
        if not chk.ok and len(self.failures) < self.max_failures_kept:
            self.failures.append((a, b, res_bits, chk))

    @property
    def ok(self) -> bool:
        return self.verdicts[Verdict.FAIL] == 0

    def rate(self, verdict: Verdict) -> float:
        return self.verdicts[verdict] / self.count if self.count else 0.0
