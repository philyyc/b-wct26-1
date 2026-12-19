"""Generate the polynomial engine's coefficient ROMs with Sollya (task P1.8).

Functions and domains (doc/poly_model.md):
  SIN  sin(pi/2 * f), f in [0, 1/2]   (f: reduced argument in quarter turns, from xtrig_rr)
  COS  cos(pi/2 * f), f in [0, 1/2]
  ATAN atan(t),       t in [0, 1]     (t = min/max from fx_div)

Each domain is cut into 2^B uniform segments. Segment 0 uses the odd or even
form, so that small arguments keep relative accuracy:
  SIN, ATAN:  x * P(x^2)       COS:  P(x^2)
Every other segment uses P(u) with u = x - (segment midpoint), |u| <= h.

Coefficients are fixed-point with a per-coefficient LSB: coefficient j of a
u-segment has LSB 2^-(L - j*log2(1/h) + G) clipped to at most L, since it is
multiplied by u^j <= h^j; this keeps every term's quantisation near 2^-L while
shortening the ROM word (the "packed wide word" of plan D9b). Sollya's
fpminimax finds the coefficients directly in those formats (minimax on the
relative error for SIN and ATAN, absolute for COS), and dirtyinfnorm measures
the resulting approximation error.

Usage:
  gen_poly.py                       write c/xtrig_poly_tables.h for the chosen configuration
  gen_poly.py --explore             print the error of each (function, B, degree) candidate
"""

from __future__ import annotations

import argparse
import json
import math
import re
import subprocess
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / "c" / "xtrig_poly_tables.h"
SUMMARY = HERE.parent / "build" / "model" / "poly_tables.json"
SOLLYA = Path.home() / "tools" / "sollya-8.0" / "bin" / "sollya"

GUARD = 2  # extra LSB bits per coefficient beyond the error-balanced width


@dataclass(frozen=True)
class FuncSpec:
    name: str
    expr: str       # Sollya expression in x
    lo: Fraction
    hi: Fraction
    odd: bool       # segment 0 form: x*P(x^2) if odd, P(x^2) if even
    relative: bool  # minimise relative (True) or absolute error


FUNCS = {
    "SIN": FuncSpec("SIN", "sin(pi/2*x)", Fraction(0), Fraction(1, 2), True, True),
    "COS": FuncSpec("COS", "cos(pi/2*x)", Fraction(0), Fraction(1, 2), False, False),
    "ATAN": FuncSpec("ATAN", "atan(x)", Fraction(0), Fraction(1), True, True),
}

# Chosen configuration (doc/poly_model.md): segments 2^B, degree D, base LSB 2^-L.
CHOSEN = {"SIN": (5, 3), "COS": (6, 3), "ATAN": (5, 4)}
BASE_L = int(__import__("os").environ.get("XT_POLY_L", "36"))


def sollya(script: str) -> str:
    res = subprocess.run([str(SOLLYA)], input=script, capture_output=True, text=True, timeout=600)
    return res.stdout


def parse_dyadic(text: str) -> Fraction:
    """Sollya dyadic output: 'm', 'mb-e' or 'mbe'."""
    text = text.strip()
    m = re.fullmatch(r"(-?\d+)(?:b(-?\d+))?", text)
    if not m:
        raise ValueError(f"cannot parse Sollya number {text!r}")
    mant, exp = int(m.group(1)), int(m.group(2) or 0)
    return Fraction(mant) * (Fraction(2) ** exp)


def _log2(text: str) -> float:
    v = float(text)
    return math.log2(v) if v > 0 else -999.0


@dataclass
class Segment:
    index: int
    center: Fraction           # 0 for segment 0
    coeffs: list[Fraction]     # in u (or in w = x^2 for segment 0)
    lsb: list[int]             # fraction bits of each coefficient
    error: float               # approximation error (relative or absolute), log2


def fit_segment(spec: FuncSpec, b: int, d: int, s: int, base_l: int) -> Segment:
    width = (spec.hi - spec.lo) / (1 << b)
    a, c = spec.lo + s * width, spec.lo + (s + 1) * width
    if s == 0:
        # x*P(x^2) or P(x^2): monomials of one parity, d // 2 + 1 of them
        n = d // 2 + 1
        mons = [2 * j + (1 if spec.odd else 0) for j in range(n)]
        lsb = [min(base_l, base_l - 2 * j * int(math.log2(1 / float(c))) + GUARD) for j in range(n)]
        expr = spec.expr
        rng = f"[{float(a)};{c.numerator}/{c.denominator}]"
        mode = "relative" if spec.relative else "absolute"
        lo_eval = "2^-60" if spec.relative else "0"
        script = f"""prec=400!; display=dyadic!;
p = fpminimax({expr}, [|{",".join(map(str, mons))}|], [|{",".join(map(str, lsb))}|], {rng}, fixed, {mode});
for i from 0 to {n - 1} do print(coeff(p, {mons[0]} + 2*i));
display=decimal!;
print(dirtyinfnorm({'p/(' + expr + ')-1' if spec.relative else 'p-(' + expr + ')'}, [{lo_eval};{c.numerator}/{c.denominator}]));
"""
        out = sollya(script).split()
        coeffs = [parse_dyadic(t) for t in out[:n]]
        return Segment(s, Fraction(0), coeffs, lsb, _log2(out[n]))
    mid = (a + c) / 2
    h = (c - a) / 2
    hb = int(math.log2(1 / float(h)))
    lsb = [min(base_l, base_l - j * hb + GUARD) for j in range(d + 1)]
    expr = spec.expr.replace("x", f"(x+{mid.numerator}/{mid.denominator})")
    mode = "relative" if spec.relative else "absolute"
    script = f"""prec=400!; display=dyadic!;
f = {expr};
p = fpminimax(f, {d}, [|{",".join(map(str, lsb))}|], [-{h.numerator}/{h.denominator};{h.numerator}/{h.denominator}], fixed, {mode});
for i from 0 to {d} do print(coeff(p, i));
display=decimal!;
print(dirtyinfnorm({'p/f-1' if spec.relative else 'p-f'}, [-{h.numerator}/{h.denominator};{h.numerator}/{h.denominator}]));
"""
    out = sollya(script).split()
    coeffs = [parse_dyadic(t) for t in out[: d + 1]]
    return Segment(s, mid, coeffs, lsb, _log2(out[d + 1]))


def fit(spec: FuncSpec, b: int, d: int, base_l: int) -> list[Segment]:
    return [fit_segment(spec, b, d, s, base_l) for s in range(1 << b)]


def word_bits(segs: list[Segment]) -> tuple[int, list[int]]:
    """ROM word width: per coefficient slot, the bits for the largest magnitude at its LSB, plus sign."""
    n_slots = max(len(s.coeffs) for s in segs)
    widths = []
    for j in range(n_slots):
        need = 1
        for s in segs:
            if j < len(s.coeffs):
                q = abs(s.coeffs[j]) * (1 << s.lsb[j])
                assert q.denominator == 1
                need = max(need, int(q).bit_length() + 1)  # two's complement
        widths.append(need)
    return sum(widths), widths


def explore() -> None:
    for name, spec in FUNCS.items():
        for d in (3, 4, 5, 6):
            for b in range(1, 7):
                segs = fit(spec, b, d, BASE_L)
                worst = max(s.error for s in segs)
                bits, _ = word_bits(segs)
                print(f"{name:4s} D={d} B={b} NS={1 << b:3d} log2err={worst:7.2f} word={bits:4d} rom_bits={bits << b}", flush=True)
                if worst < -36:
                    break


def c_table(name: str, spec: FuncSpec, b: int, d: int, segs: list[Segment]) -> list[str]:
    n_slots = d + 1
    lines = [f"/* {name}: {spec.expr} on [{spec.lo}, {spec.hi}], 2^{b} segments, degree {d}. */",
             f"#define XT_POLY_{name}_B {b}",
             f"#define XT_POLY_{name}_D {d}",
             f"static const int64_t XT_POLY_{name}_C[{1 << b}][{n_slots}] = {{"]
    lsb_rows = []
    for s in segs:
        vals = [int(c * (1 << s.lsb[j])) for j, c in enumerate(s.coeffs)] + [0] * (n_slots - len(s.coeffs))
        lines.append("    {" + ", ".join(f"INT64_C({v})" for v in vals) + f"}},  /* seg {s.index}: log2 err {s.error:.2f} */")
        lsb_rows.append(s.lsb + [0] * (n_slots - len(s.lsb)))
    lines.append("};")
    lines.append(f"static const int XT_POLY_{name}_LSB[{1 << b}][{n_slots}] = {{")
    for r in lsb_rows:
        lines.append("    {" + ", ".join(map(str, r)) + "},")
    lines.append("};")
    return lines


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--explore", action="store_true")
    args = ap.parse_args()
    if args.explore:
        explore()
        return
    out = ["/* Generated by coprocessor/model/gen_poly.py (Sollya fpminimax). Do not edit by hand. */",
           "#ifndef XTRIG_POLY_TABLES_H", "#define XTRIG_POLY_TABLES_H", "", "#include <stdint.h>", "",
           "/* Coefficient j of segment s is C[s][j] * 2^-LSB[s][j]. Segment 0 holds the coefficients of",
           " * P(w), w = x^2 (x*P(w) for SIN and ATAN); segment s > 0 those of P(u), u = x - midpoint. */", ""]
    summary = {}
    for name, (b, d) in CHOSEN.items():
        spec = FUNCS[name]
        segs = fit(spec, b, d, BASE_L)
        bits, widths = word_bits(segs)
        out += c_table(name, spec, b, d, segs) + [""]
        summary[name] = {"B": b, "D": d, "segments": 1 << b, "word_bits": bits, "slot_bits": widths,
                         "rom_bits": bits << b, "log2_error": max(s.error for s in segs),
                         "segment_errors": [round(s.error, 2) for s in segs]}
        print(f"{name}: B={b} D={d} word {bits} bits {widths}, ROM {bits << b} bits, worst log2 error {summary[name]['log2_error']:.2f}")
    out += [f"#define XT_POLY_BASE_L {BASE_L}", "", "#endif", ""]
    OUT.write_text("\n".join(out))
    SUMMARY.parent.mkdir(parents=True, exist_ok=True)
    SUMMARY.write_text(json.dumps(summary, indent=2))
    print(f"wrote {OUT.relative_to(HERE.parent.parent)}")


if __name__ == "__main__":
    main()
