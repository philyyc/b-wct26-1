"""Structured edge set for atan2 (task P1.9, doc/accuracy_report.md).

atan2 has 2^64 operand pairs, so it is swept on random pairs plus this set,
which aims at the hard regions of ISA spec §4.2.4 (R4) and the special cases:

  * every exponent of both operands (normal and subnormal), at the bottom, the
    middle and the top of the binade, so every exponent difference occurs;
  * pairs close to the octant diagonal |y| = |x| (the swap boundary, result
    near ±pi/4 and ±3pi/4), using y = x and its neighbours;
  * all sign combinations, so results near 0, ±pi/2 and ±pi are covered;
  * the special operands of reference.edge_values() against all of the above.

Writes one "y x" pair of hex bit patterns per line.

Usage: .venv/bin/python coprocessor/model/gen_atan2_edges.py OUT
"""

from __future__ import annotations

import sys

import fp32
from reference import edge_values


def magnitudes() -> list[int]:
    vals = set()
    for e in range(0, 255):              # biased exponent 0 (subnormal) .. 254
        for man in (0x000001, 0x400000, 0x7FFFFF) if e else (0x000001, 0x000002, 0x400000, 0x7FFFFF):
            vals.add((e << 23) | man)
        if e:
            vals.add(e << 23)            # power of two
    return sorted(vals)


def pairs() -> set[tuple[int, int]]:
    mags = magnitudes()
    out: set[tuple[int, int]] = set()
    signs = [(0, 0), (1, 0), (0, 1), (1, 1)]
    # every exponent of y against a subset of x (powers of two and binade tops), all signs
    xs = [m for m in mags if (m & 0x7FFFFF) in (0, 0x7FFFFF)]
    for y in mags:
        for x in xs:
            for sy, sx in signs:
                out.add((y | sy << 31, x | sx << 31))
    # near the diagonal: y = x, nextUp, nextDown
    for x in mags:
        for y in (x, x + 1, x - 1):
            if 0 < y < fp32.POS_INF:
                for sy, sx in signs:
                    out.add((y | sy << 31, x | sx << 31))
    # specials against everything
    for s in edge_values():
        for m in mags[::7]:
            for sm in (0, 1):
                out.add((s, m | sm << 31))
                out.add((m | sm << 31, s))
        for t in edge_values():
            out.add((s, t))
    return out


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    ps = sorted(pairs())
    with open(sys.argv[1], "w") as f:
        for y, x in ps:
            f.write(f"{y:08X} {x:08X}\n")
    print(f"{len(ps)} pairs")


if __name__ == "__main__":
    main()
