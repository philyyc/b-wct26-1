"""Golden reference model of the Xtrig instructions (task P1.3).

For any operation, binary32 operand(s) and rounding mode, ``evaluate`` returns
the **correctly rounded** result and the exception flags that
doc/xtrig_isa_spec.md §4 defines. The hardware need only be faithful
(§4.2); ``accuracy.py`` checks a result against this model under those rules.

How it works:
  - NaNs, infinities, zeros and the other special cases follow the tables of
    §4.3–§4.5 directly. Exact results (§4.4) are returned with no flags.
  - Every other result is the exact function value v rounded with
    ``fp32.round_exact``. v is computed with mpmath, and the precision is raised
    until the value, together with a bound on mpmath's error, rounds the same
    way at both ends of its error interval (Ziv's strategy). Because v is
    transcendental in those cases (§4.4), it never lies on a rounding boundary,
    so the loop ends. The result is therefore correctly rounded, not just
    close, including for huge arguments of sin/cos/tan and tiny results.

This model is deliberately independent of the engine designs: it uses no
range reduction, CORDIC or polynomial of its own, so it cannot share a
mistake with the bit-accurate C models (architecture_spec.md §10.1).

Command line, for a quick look at one value:
    python coprocessor/model/reference.py sin 0x3F800000
    python coprocessor/model/reference.py atan2 1.0 -2.5 --rm rdn
"""

from __future__ import annotations

import argparse
import enum
import sys
from typing import Callable, NamedTuple, Optional

import mpmath

# Sibling module: importable when this file runs as a script (its folder is then
# on sys.path), and from tests through pytest.ini's pythonpath.
import fp32
from fp32 import Flags, RoundingMode

# ---- Operations ---------------------------------------------------------------------


class Op(enum.IntEnum):
    """Xtrig operations, with their funct7 encodings (ISA spec §2)."""

    SIN = 0b000_0000
    COS = 0b000_0001
    TAN = 0b000_0010
    ATAN = 0b000_0100
    ATAN2 = 0b000_0101
    ASIN = 0b000_0110
    ACOS = 0b000_0111

    @property
    def mnemonic(self) -> str:
        return "trig." + self.name.lower()

    @property
    def arity(self) -> int:
        return 2 if self is Op.ATAN2 else 1


class Kind(enum.Enum):
    """Which rule of the ISA spec produced a result. The checker uses it to
    decide how strictly a result must match (accuracy.py)."""

    NAN = "nan"            # §4.3: canonical NaN
    EXACT = "exact"        # §4.4: exactly representable, no flags
    CONSTANT = "constant"  # §4.5: ±π, ±π/2, ±π/4, ±3π/4, correctly rounded
    APPROX = "approx"      # every other result: faithful in hardware (§4.2)


class Result(NamedTuple):
    bits: int
    flags: Flags
    kind: Kind


# ---- Correct rounding of a computed value (Ziv) ------------------------------------

START_PREC = 64        # first working precision, bits
MAX_PREC = 1 << 16     # give up past this: it would mean an exact case was missed
ERROR_MARGIN = 16      # trust mpmath to 2**-(wp - ERROR_MARGIN) relative, at precision wp

ValueFn = Callable[[], mpmath.mpf]


def _round_ziv(value_fn: ValueFn, rm: RoundingMode) -> fp32.Rounded:
    """Correctly round the real number that value_fn computes at the current precision.

    value_fn is evaluated at increasing working precision wp. mpmath's
    elementary functions are accurate to a few units in the last place of wp,
    far inside the assumed bound of 2**ERROR_MARGIN units. The value is
    accepted once both ends of [v - err, v + err] round to the same bits and
    flags; that result is then the correct rounding of the true value.
    """
    wp = START_PREC
    while wp <= MAX_PREC:
        with mpmath.workprec(wp):
            v = value_fn()
        sign, man, exp, bc = v._mpf_
        if man == 0:
            raise ArithmeticError("value is zero to working precision; an exact case is missing")
        # Error bound 2**err_exp, with v = ±man * 2**exp and 2**(exp+bc) > |v|.
        err_exp = exp + bc - (wp - ERROR_MARGIN)
        base = min(exp, err_exp)
        m = man << (exp - base)
        e = 1 << (err_exp - base)
        if e < m:  # the interval does not contain zero
            lo = fp32.round_parts(sign, m - e, base, rm)
            hi = fp32.round_parts(sign, m + e, base, rm)
            if lo == hi:
                return lo
        wp *= 2
    raise ArithmeticError("rounding not resolved within MAX_PREC bits")


# ---- Special cases (ISA spec §4.3–§4.5) --------------------------------------------

_NAN = Result(fp32.CANONICAL_NAN, Flags.NONE, Kind.NAN)
_INVALID = Result(fp32.CANONICAL_NAN, Flags.NV, Kind.NAN)


def _exact(bits: int) -> Result:
    return Result(bits, Flags.NONE, Kind.EXACT)


def _pi_multiple(numerator: int, denominator: int, negative: bool) -> ValueFn:
    """± numerator·π/denominator."""
    return lambda: (-1 if negative else 1) * numerator * mpmath.pi / denominator


class _Case(NamedTuple):
    """How to produce a result: either a finished Result, or a value to round."""

    result: Optional[Result] = None
    value_fn: Optional[ValueFn] = None
    kind: Kind = Kind.APPROX


def _classify_unary(op: Op, a: int) -> _Case:
    neg = bool(fp32.sign_of(a))
    if fp32.is_nan(a):
        return _Case(_INVALID if fp32.is_snan(a) else _NAN)

    if op in (Op.SIN, Op.COS, Op.TAN):
        if fp32.is_inf(a):
            return _Case(_INVALID)
        if fp32.is_zero(a):
            return _Case(_exact(fp32.ONE if op is Op.COS else a))
        fn = {Op.SIN: mpmath.sin, Op.COS: mpmath.cos, Op.TAN: mpmath.tan}[op]
        x = fp32.to_mpf(a)
        return _Case(value_fn=lambda: fn(x))

    if op is Op.ATAN:
        if fp32.is_zero(a):
            return _Case(_exact(a))
        if fp32.is_inf(a):
            return _Case(value_fn=_pi_multiple(1, 2, neg), kind=Kind.CONSTANT)
        x = fp32.to_mpf(a)
        return _Case(value_fn=lambda: mpmath.atan(x))

    if op in (Op.ASIN, Op.ACOS):
        if fp32.abs_bits(a) > fp32.ONE:  # |x| > 1, including ±inf
            return _Case(_INVALID)
        if op is Op.ASIN:
            if fp32.is_zero(a):
                return _Case(_exact(a))
            if fp32.abs_bits(a) == fp32.ONE:
                return _Case(value_fn=_pi_multiple(1, 2, neg), kind=Kind.CONSTANT)
            x = fp32.to_mpf(a)
            return _Case(value_fn=lambda: mpmath.asin(x))
        if a == fp32.ONE:
            return _Case(_exact(fp32.POS_ZERO))
        if a == fp32.negate(fp32.ONE):
            return _Case(value_fn=_pi_multiple(1, 1, False), kind=Kind.CONSTANT)
        if fp32.is_zero(a):
            return _Case(value_fn=_pi_multiple(1, 2, False), kind=Kind.CONSTANT)
        x = fp32.to_mpf(a)
        return _Case(value_fn=lambda: mpmath.acos(x))

    raise ValueError(f"{op!r} is not a unary operation")


def _classify_atan2(y: int, x: int) -> _Case:
    """atan2(y, x), following the table of ISA spec §4.5 (IEEE 754 §9.2.1, C17 F.9.1.4)."""
    if fp32.is_nan(y) or fp32.is_nan(x):
        return _Case(_INVALID if fp32.is_snan(y) or fp32.is_snan(x) else _NAN)

    y_neg = bool(fp32.sign_of(y))
    x_neg = bool(fp32.sign_of(x))
    signed_zero = fp32.NEG_ZERO if y_neg else fp32.POS_ZERO

    def const(num: int, den: int) -> _Case:
        return _Case(value_fn=_pi_multiple(num, den, y_neg), kind=Kind.CONSTANT)

    if fp32.is_inf(y):
        if fp32.is_inf(x):
            return const(3, 4) if x_neg else const(1, 4)
        return const(1, 2)
    if fp32.is_zero(y):
        return const(1, 1) if x_neg else _Case(_exact(signed_zero))  # x = -0 counts as negative
    # y is finite and non-zero from here on.
    if fp32.is_zero(x):
        return const(1, 2)
    if fp32.is_inf(x):
        return const(1, 1) if x_neg else _Case(_exact(signed_zero))
    yv, xv = fp32.to_mpf(y), fp32.to_mpf(x)
    return _Case(value_fn=lambda: mpmath.atan2(yv, xv))


def _classify(op: Op, a: int, b: Optional[int]) -> _Case:
    op = Op(op)
    if op is Op.ATAN2:
        if b is None:
            raise ValueError("trig.atan2 needs two operands")
        return _classify_atan2(a, b)
    if b is not None:
        raise ValueError(f"{op.mnemonic} takes one operand")
    return _classify_unary(op, a)


# ---- Public interface ---------------------------------------------------------------


def evaluate(op: Op, a: int, b: Optional[int] = None, rm: RoundingMode = RoundingMode.RNE) -> Result:
    """The correctly rounded result of `op` on binary32 bit pattern(s), with its flags.

    For trig.atan2, a is y (rs1) and b is x (rs2). `rm` must be a static mode
    (RNE, RTZ, RDN, RUP, RMM): DYN is resolved by the core.
    """
    rm = RoundingMode(rm)
    case = _classify(op, a, b)
    if case.result is not None:
        return case.result
    rounded = _round_ziv(case.value_fn, rm)
    assert Flags.NX in rounded.flags, "a transcendental value cannot be exact"
    return Result(rounded.bits, rounded.flags, case.kind)


def true_value(op: Op, a: int, b: Optional[int] = None, prec: int = 256) -> Optional[mpmath.mpf]:
    """The exact function value v, to `prec` bits (relative), or None for a NaN result.

    For exact results (ISA spec §4.4) the value is exact. Zero is returned as
    mpf(0); its sign is in the bit pattern that evaluate() gives.
    """
    case = _classify(op, a, b)
    if case.result is not None:
        if case.result.kind is Kind.NAN:
            return None
        return fp32.to_mpf(case.result.bits)
    with mpmath.workprec(prec + ERROR_MARGIN):
        v = case.value_fn()
    with mpmath.workprec(prec):
        return +v


def kind_of(op: Op, a: int, b: Optional[int] = None) -> Kind:
    """Which rule of the spec decides the result, without computing it."""
    case = _classify(op, a, b)
    return case.result.kind if case.result is not None else case.kind


# ---- Directed vectors -------------------------------------------------------------


def edge_values() -> list[int]:
    """Binary32 operands that exercise the special-value rules and format boundaries.

    Both signs of: zero, the smallest and largest subnormal, the smallest
    normal, 1 and its neighbours, 2**-12 (around small-argument thresholds),
    π/4, π/2 and π rounded both ways, the largest finite value and infinity,
    plus quiet and signalling NaNs. The ISA spec §4.5 tables are checked on
    these in the tests; the RTL testbenches reuse them as directed vectors.
    """
    positive = [
        fp32.POS_ZERO,
        fp32.MIN_SUBNORMAL,
        fp32.MAX_SUBNORMAL,
        fp32.MIN_NORMAL,
        0x3980_0000,  # 2**-12
        0x3F49_0FDA, 0x3F49_0FDB,  # π/4, down and up
        0x3F7F_FFFF,  # nextDown(1)
        fp32.ONE,
        0x3F80_0001,  # nextUp(1)
        0x3FC9_0FDA, 0x3FC9_0FDB,  # π/2
        0x4049_0FDA, 0x4049_0FDB,  # π
        fp32.MAX_FINITE,
        fp32.POS_INF,
    ]
    values = positive + [fp32.negate(v) for v in positive]
    values += [fp32.CANONICAL_NAN, 0xFFC0_0000, 0x7FFF_FFFF, 0x7F80_0001, 0xFFA0_0000]  # 3 quiet, 2 signalling
    return values


# ---- Command line -------------------------------------------------------------------


def _parse_operand(text: str) -> int:
    """A binary32 operand given as a hex bit pattern (0x...) or a decimal number."""
    if text.lower().startswith("0x"):
        return int(text, 16)
    return fp32.from_float(float(text))


def describe(bits: int) -> str:
    if fp32.is_nan(bits):
        return f"0x{bits:08X} (NaN)"
    return f"0x{bits:08X} ({fp32.to_float(bits)!r})"


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Correctly rounded Xtrig reference result.")
    parser.add_argument("op", choices=[o.name.lower() for o in Op])
    parser.add_argument("operands", nargs="+", help="hex bit pattern (0x...) or decimal value; atan2 takes y then x")
    parser.add_argument("--rm", default="rne", choices=[m.name.lower() for m in RoundingMode])
    args = parser.parse_args(argv)

    op = Op[args.op.upper()]
    ops = [_parse_operand(t) for t in args.operands]
    if len(ops) != op.arity:
        parser.error(f"{op.mnemonic} takes {op.arity} operand(s)")
    a, b = ops[0], (ops[1] if op.arity == 2 else None)
    rm = RoundingMode[args.rm.upper()]

    res = evaluate(op, a, b, rm)
    print(f"{op.mnemonic}({', '.join(describe(v) for v in ops)}) rm={rm.name}")
    print(f"  result {describe(res.bits)}")
    print(f"  flags  {res.flags!r}  ({res.kind.value})")
    v = true_value(op, a, b, prec=80)
    if v is not None:
        print(f"  exact  {mpmath.nstr(v, 24)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
