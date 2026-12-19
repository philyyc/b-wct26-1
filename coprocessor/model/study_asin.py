"""asin/acos method study (task P1.6, Gate G1; doc/asin_acos_method.md).

Measures the two alternatives to the implemented method (A: s = sqrt((1-x)(1+x))
followed by the shared atan2 core, swept exhaustively in P1.9):

  B  double-iteration arcsine CORDIC: each step rotates twice by atan(2^-i) and
     scales the target by (1 + 2^-2i); no square root. Simulated here in exact
     fixed point at a generous width, to show the method's own error near |x| -> 1.
  C  (polynomial engine only) a direct asin polynomial on [0, 1/2], with
     asin(x) = pi/2 - 2 asin(sqrt((1-x)/2)) above 1/2. Approximation errors of the
     segmented fits come from Sollya, as for the other functions (gen_poly.py).

Usage: .venv/bin/python coprocessor/model/study_asin.py [--samples N]
"""

from __future__ import annotations

import argparse
import random
from fractions import Fraction

import mpmath

import fp32
from fp32 import RoundingMode
from gen_poly import FuncSpec, fit, word_bits


def asin_double_cordic(t0: Fraction, w: int, n: int) -> Fraction:
    """Double-iteration arcsine CORDIC in fixed point with w fraction bits (floor on shifts)."""
    one = 1 << w
    x, y, z = one, 0, 0
    t = int(t0 * one)
    with mpmath.workprec(w + 20):
        atans = [int(mpmath.floor(mpmath.atan(mpmath.ldexp(1, -i)) * one)) for i in range(n + 2)]
    for i in range(0, n + 1):
        sigma = (1 if x >= 0 else -1) if y <= t else (-1 if x >= 0 else 1)
        for _ in range(2):
            x, y = x - sigma * (y >> i), y + sigma * (x >> i)
        z += 2 * sigma * atans[i]
        t += t >> (2 * i)
    return Fraction(z, one)


def ulp_error(z: Fraction, x_bits: int) -> float:
    with mpmath.workprec(200):
        v = mpmath.asin(fp32.to_mpf(x_bits))
        zv = mpmath.mpf(z.numerator) / z.denominator
        return float(abs(zv - v) / fp32.ulp(v))


def study_b(samples: int) -> None:
    rng = random.Random(1)
    print("B: double-iteration arcsine CORDIC, W = 44 fraction bits, i = 0..40")
    print("   |x| range                      max error (ulp of asin x)   mean")
    bands = [(0.0, 0.5), (0.5, 0.9), (0.9, 0.99), (0.99, 0.9999), (0.9999, 1.0)]
    for lo, hi in bands:
        errs = []
        for _ in range(samples):
            xb = fp32.from_float(rng.uniform(lo, hi))
            if xb >= fp32.ONE:
                continue
            errs.append(ulp_error(asin_double_cordic(Fraction(fp32.to_float(xb)), 44, 40), xb))
        print(f"   [{lo}, {hi})".ljust(34) + f"{max(errs):12.4g}               {sum(errs) / len(errs):.4g}")
    # the binary32 values just below 1
    worst = max(ulp_error(asin_double_cordic(Fraction(fp32.to_float(0x3F80_0000 - k)), 44, 40), 0x3F80_0000 - k) for k in range(1, 200))
    print(f"   the 199 values just below 1      {worst:12.4g}")


def study_c() -> None:
    spec = FuncSpec("ASIN", "asin(x)", Fraction(0), Fraction(1, 2), True, True)
    print("\nC: direct asin polynomial on [0, 1/2] (relative error, base LSB 2^-36)")
    for d in (3, 4, 5):
        for b in range(2, 7):
            segs = fit(spec, b, d, 36)
            worst = max(s.error for s in segs)
            bits, _ = word_bits(segs)
            print(f"   D={d} B={b} NS={1 << b:3d} log2err={worst:7.2f} word={bits} rom_bits={bits << b}")
            if worst < -32:
                break


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--samples", type=int, default=400)
    args = ap.parse_args()
    study_b(args.samples)
    study_c()


if __name__ == "__main__":
    main()
