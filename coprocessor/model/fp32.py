"""IEEE 754 binary32 helpers shared by the Xtrig models (task P1.3).

Everything here works on exact values: a binary32 operand or result is a
32-bit integer bit pattern, and a real value is an mpmath ``mpf`` (which is an
exact ``man * 2**exp``). No Python ``float`` arithmetic is used on the way, so
nothing is rounded twice.

Contents:
  - rounding modes and exception flags, encoded as in the RISC-V F extension;
  - bit-pattern classification, decoding to an exact value, nextUp/nextDown;
  - ``round_exact``: correct rounding of an exact value to binary32 in any
    mode, with NX, UF (tininess after rounding) and OF, as RISC-V F specifies;
  - ``ulp``: the spacing of binary32 values, as defined in xtrig_isa_spec.md §4.2.1.
"""

from __future__ import annotations

from typing import Optional

import enum
from typing import NamedTuple

import mpmath

# ---- Format constants -------------------------------------------------------------

MANT_BITS = 23                      # stored fraction bits
PREC = MANT_BITS + 1                # significand precision, hidden bit included
EMIN = -126                         # exponent of the smallest normal value
EMAX = 127                          # exponent of the largest finite value
QUANTUM_MIN_EXP = EMIN - MANT_BITS  # -149: exponent of the smallest subnormal

SIGN_MASK = 0x8000_0000
EXP_MASK = 0x7F80_0000
FRAC_MASK = 0x007F_FFFF
QUIET_BIT = 0x0040_0000

POS_ZERO = 0x0000_0000
NEG_ZERO = 0x8000_0000
POS_INF = 0x7F80_0000
NEG_INF = 0xFF80_0000
CANONICAL_NAN = 0x7FC0_0000         # RISC-V canonical quiet NaN
ONE = 0x3F80_0000
MIN_SUBNORMAL = 0x0000_0001
MAX_SUBNORMAL = 0x007F_FFFF
MIN_NORMAL = 0x0080_0000
MAX_FINITE = 0x7F7F_FFFF


class RoundingMode(enum.IntEnum):
    """Static rounding modes, with their `rm` encodings (ISA spec §2.1).

    DYN (`111`) is not a mode: the core resolves it from `fcsr.frm` before an
    operation reaches the model.
    """

    RNE = 0  # nearest, ties to even
    RTZ = 1  # towards zero
    RDN = 2  # towards -inf
    RUP = 3  # towards +inf
    RMM = 4  # nearest, ties to max magnitude


DIRECTED_MODES = (RoundingMode.RTZ, RoundingMode.RDN, RoundingMode.RUP)
NEAREST_MODES = (RoundingMode.RNE, RoundingMode.RMM)


class Flags(enum.IntFlag):
    """Accrued exception flags, with their `fflags` bit positions."""

    NONE = 0
    NX = 1 << 0  # inexact
    UF = 1 << 1  # underflow
    OF = 1 << 2  # overflow
    DZ = 1 << 3  # divide by zero
    NV = 1 << 4  # invalid operation


class Rounded(NamedTuple):
    """A binary32 result and the flags its rounding raised."""

    bits: int
    flags: Flags


# ---- Classification ---------------------------------------------------------------


def _check(bits: int) -> int:
    if not 0 <= bits <= 0xFFFF_FFFF:
        raise ValueError(f"not a 32-bit pattern: {bits!r}")
    return bits


def sign_of(bits: int) -> int:
    return _check(bits) >> 31


def abs_bits(bits: int) -> int:
    return _check(bits) & ~SIGN_MASK


def negate(bits: int) -> int:
    return _check(bits) ^ SIGN_MASK


def is_nan(bits: int) -> bool:
    return abs_bits(bits) > POS_INF


def is_snan(bits: int) -> bool:
    return is_nan(bits) and not bits & QUIET_BIT


def is_qnan(bits: int) -> bool:
    return is_nan(bits) and bool(bits & QUIET_BIT)


def is_inf(bits: int) -> bool:
    return abs_bits(bits) == POS_INF


def is_zero(bits: int) -> bool:
    return abs_bits(bits) == 0


def is_subnormal(bits: int) -> bool:
    return 0 < abs_bits(bits) < MIN_NORMAL


def is_finite(bits: int) -> bool:
    return abs_bits(bits) < POS_INF


# ---- Exact values -----------------------------------------------------------------


def to_mpf(bits: int) -> mpmath.mpf:
    """The exact value of a finite binary32 pattern.

    mpmath has no signed zero, so both zeros give 0: code that needs the sign
    of a zero reads it from the bit pattern.
    """
    if not is_finite(bits):
        raise ValueError(f"0x{bits:08X} is not finite")
    exp_field = (bits & EXP_MASK) >> MANT_BITS
    frac = bits & FRAC_MASK
    if exp_field == 0:
        man, exp = frac, QUANTUM_MIN_EXP
    else:
        man, exp = frac | (1 << MANT_BITS), exp_field - 127 - MANT_BITS
    sign = sign_of(bits)
    if man == 0:
        return mpmath.mpf(0)
    # A 24-bit integer is exact at any precision of 24 bits or more; mpmath.ldexp
    # is exact, so the value does not depend on the caller's mp.prec.
    with mpmath.workprec(PREC):
        value = mpmath.ldexp(mpmath.mpf(man), exp)
    return -value if sign else value


def from_float(x: float) -> int:
    """Bit pattern of the binary32 value nearest to a Python float (RNE).

    A convenience for tests and the command line. It uses round_exact, so it is
    correct for subnormals and overflow and never double-rounds.
    """
    if x != x:
        return CANONICAL_NAN
    if x in (float("inf"), float("-inf")):
        return POS_INF if x > 0 else NEG_INF
    with mpmath.workprec(53):
        return round_exact(mpmath.mpf(x), RoundingMode.RNE).bits


def to_float(bits: int) -> float:
    """The value of a binary32 pattern as a Python float (exact: binary64 holds every binary32)."""
    if is_nan(bits):
        return float("nan")
    if is_inf(bits):
        return float("-inf") if sign_of(bits) else float("inf")
    return float(to_mpf(bits))


def next_up(bits: int) -> int:
    """IEEE 754 nextUp: the least binary32 value that is greater (NaN in, NaN out)."""
    if is_nan(bits) or bits == POS_INF:
        return bits
    if is_zero(bits):
        return MIN_SUBNORMAL
    return bits + 1 if not sign_of(bits) else bits - 1


def next_down(bits: int) -> int:
    """IEEE 754 nextDown: the greatest binary32 value that is smaller."""
    if is_nan(bits):
        return bits
    return negate(next_up(negate(bits)))


def next_toward_zero(bits: int) -> int:
    """The neighbour of a non-zero finite value on the side of zero."""
    if is_zero(bits) or not is_finite(bits):
        raise ValueError(f"0x{bits:08X} has no neighbour towards zero")
    return bits - 1


# ---- Rounding ---------------------------------------------------------------------


def _split(value: mpmath.mpf) -> tuple[int, int, int]:
    """(sign, man, exp) with value = (-1)**sign * man * 2**exp exactly and man >= 0.

    Reads the mpf's own (exact) representation. Converting with mpmath.mpf()
    would round to the context precision, so plain ints are split by hand.
    """
    if isinstance(value, int):
        return int(value < 0), abs(value), 0
    if not isinstance(value, mpmath.mpf):
        raise TypeError(f"expected an mpf or int, got {type(value).__name__}")
    if not mpmath.isfinite(value):
        raise ValueError(f"cannot round a non-finite value: {value}")
    sign, man, exp, _ = value._mpf_
    return sign, int(man), int(exp)


def _round_magnitude(man: int, exp: int, qexp: int, rm: RoundingMode, sign: int) -> tuple[int, bool]:
    """Round man * 2**exp (man > 0) to an integer multiple q of 2**qexp.

    Returns (q, inexact). The rounding direction for a negative value is taken
    from `sign`, so RDN/RUP act on the signed value as they must.
    """
    shift = qexp - exp
    if shift <= 0:
        return man << -shift, False
    q, rem = man >> shift, man & ((1 << shift) - 1)
    if rem == 0:
        return q, False
    half = 1 << (shift - 1)
    if rm == RoundingMode.RNE:
        up = rem > half or (rem == half and q & 1)
    elif rm == RoundingMode.RMM:
        up = rem >= half
    elif rm == RoundingMode.RTZ:
        up = False
    elif rm == RoundingMode.RDN:
        up = sign == 1
    elif rm == RoundingMode.RUP:
        up = sign == 0
    else:
        raise ValueError(f"not a rounding mode: {rm!r}")
    return q + up, True


def _pack(sign: int, q: int, qexp: int) -> int:
    """Encode the finite value (-1)**sign * q * 2**qexp, already a binary32 value in range."""
    while q >= 1 << PREC:  # rounding carried into the next binade; the dropped bit is 0
        q >>= 1
        qexp += 1
    if q < 1 << MANT_BITS:  # subnormal (or zero); qexp is then the minimum
        assert q == 0 or qexp == QUANTUM_MIN_EXP
        return (sign << 31) | q
    exp_field = qexp + MANT_BITS + 127
    assert 1 <= exp_field <= 254
    return (sign << 31) | (exp_field << MANT_BITS) | (q & FRAC_MASK)


def round_exact(value: mpmath.mpf, rm: RoundingMode) -> Rounded:
    """Correctly round an exact real value to binary32 under `rm`.

    The flags follow RISC-V F (IEEE 754 with tininess detected after rounding):
      NX  the result differs from `value`;
      UF  the result is tiny and inexact, where tiny means that `value` rounded
          to 24 bits with an unbounded exponent has magnitude below 2**-126;
      OF  the rounded magnitude, with an unbounded exponent, is 2**128 or more;
          the result is then infinity or the largest finite value, by mode.
    A zero value gives a zero of the same sign, with no flags.
    """
    return round_parts(*_split(value), rm)


def round_parts(sign: int, man: int, exp: int, rm: RoundingMode) -> Rounded:
    """round_exact for the value (-1)**sign * man * 2**exp, given as integers (man >= 0).

    Use this to round values built by integer arithmetic: wrapping them in an
    mpf first would round them to the context precision.
    """
    rm = RoundingMode(rm)
    if man < 0:
        raise ValueError("man must be non-negative; the sign goes in `sign`")
    if man == 0:
        return Rounded(NEG_ZERO if sign else POS_ZERO, Flags.NONE)

    e = man.bit_length() - 1 + exp  # floor(log2 |value|)
    q, inexact = _round_magnitude(man, exp, max(e, EMIN) - MANT_BITS, rm, sign)
    qexp = max(e, EMIN) - MANT_BITS

    flags = Flags.NX if inexact else Flags.NONE
    if inexact and e < EMIN:
        qu, _ = _round_magnitude(man, exp, e - MANT_BITS, rm, sign)
        if qu < 1 << (EMIN - (e - MANT_BITS)):  # qu * 2**(e-23) < 2**-126
            flags |= Flags.UF

    if q.bit_length() - 1 + qexp > EMAX:  # |rounded| >= 2**128
        rounds_to_inf = rm in NEAREST_MODES or (rm == RoundingMode.RUP and not sign) or (rm == RoundingMode.RDN and sign)
        bits = POS_INF if rounds_to_inf else MAX_FINITE
        return Rounded(bits | (sign << 31), flags | Flags.OF | Flags.NX)
    return Rounded(_pack(sign, q, qexp), flags)


# ---- ulp --------------------------------------------------------------------------


def exact_quotient(y: int, x: int) -> Optional[int]:
    """The binary32 value y/x if the quotient of two finite non-zero operands is exactly
    representable (normal or subnormal), else None. Used by the atan2 small-ratio
    rule of ISA spec §4.6."""
    if not (is_finite(y) and is_finite(x)) or is_zero(y) or is_zero(x):
        return None
    sy, my, ey = _split(to_mpf(y))
    sx, mx, ex = _split(to_mpf(x))
    tz = (mx & -mx).bit_length() - 1
    odd = mx >> tz
    if my % odd:
        return None  # not a dyadic rational
    r = round_parts(sy ^ sx, my // odd, ey - ex - tz, RoundingMode.RTZ)
    return None if r.flags else r.bits


def ulp_exp(value: mpmath.mpf) -> int:
    """Exponent of ulp(value): max(floor(log2 |value|), -126) - 23 (ISA spec §4.2.1).

    ulp(0) is the smallest subnormal spacing, 2**-149.
    """
    sign, man, exp = _split(value)
    if man == 0:
        return QUANTUM_MIN_EXP
    return max(man.bit_length() - 1 + exp, EMIN) - MANT_BITS


def ulp(value: mpmath.mpf) -> mpmath.mpf:
    """The binary32 spacing at |value|, as an exact power of two."""
    return mpmath.ldexp(mpmath.mpf(1), ulp_exp(value))


def bracket(value: mpmath.mpf) -> tuple[int, int]:
    """The two binary32 values that enclose `value`: (round down, round up).

    Both are the same pattern when `value` is representable. These are the only
    two results that are faithful for `value` (ISA spec §4.2.2).
    """
    return round_exact(value, RoundingMode.RDN).bits, round_exact(value, RoundingMode.RUP).bits
