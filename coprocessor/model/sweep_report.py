"""Summarise sweep reports as the tables of doc/accuracy_report.md (task P1.9).

Reads the reports that sweep (c/sweep.c) writes, one file per operation, and
prints one markdown table row per operation and engine.

Usage: .venv/bin/python coprocessor/model/sweep_report.py REPORT...
"""

from __future__ import annotations

import math
import re
import sys
from dataclasses import dataclass, field

MODES = ("RNE", "RTZ", "RDN", "RUP", "RMM")


@dataclass
class Block:
    engine: str
    op: str
    inputs: int = 0
    paths: dict = field(default_factory=dict)
    eps: float = 0.0
    eps_arg: str = ""
    modes: dict = field(default_factory=dict)  # mode -> (max_err, correct, faithful, e1, e2, fail)
    failures: int = -1


def parse(path: str) -> list[Block]:
    blocks: list[Block] = []
    for line in open(path):
        line = line.rstrip()
        if m := re.match(r"== (\w+)\(.*, op (\w+)", line):
            blocks.append(Block(m.group(1).upper(), m.group(2)))
        elif not blocks:
            continue
        elif m := re.match(r"inputs (\d+): (.*)", line):
            b = blocks[-1]
            b.inputs = int(m.group(1))
            b.paths = {k.strip(): int(v) for v, k in
                       ((p.split()[-1], " ".join(p.split()[:-1])) for p in m.group(2).split(","))}
        elif m := re.match(r"eps max ([\d.e+-]+) ulp .* at (.*)", line):
            blocks[-1].eps, blocks[-1].eps_arg = float(m.group(1)), m.group(2)
        elif m := re.match(r"\s+(\w+) max err ([\d.]+) ulp \| correct (\d+) faithful (\d+) E1 (\d+) E2 (\d+) FAIL (\d+)", line):
            blocks[-1].modes[m.group(1)] = (float(m.group(2)),) + tuple(int(m.group(i)) for i in range(3, 8))
        elif m := re.match(r"failures (\d+)", line):
            blocks[-1].failures = int(m.group(1))
    return blocks


def row(b: Block) -> str:
    graded = sum(b.modes["RNE"][1:]) if b.modes else 0
    near = max(b.modes[m][0] for m in ("RNE", "RMM"))
    directed = max(b.modes[m][0] for m in ("RTZ", "RDN", "RUP"))
    rates = [(b.modes[m][3] + b.modes[m][4]) / graded for m in ("RTZ", "RDN", "RUP")]
    eps_log = math.log2(b.eps) if b.eps > 0 else float("-inf")
    return (f"| {b.op} | {b.engine} | {b.inputs:,} | {b.paths.get('engine', 0):,} | "
            f"{b.eps:.4f} (2^{eps_log:.2f}) | {near:.4f} | {directed:.4f} | "
            f"{rate_text(rates)} | {b.failures} |")


def rate_text(rates: list[float]) -> str:
    lo, hi = (f"{r * 100:.3f}" for r in (min(rates), max(rates)))
    return f"{lo} %" if lo == hi else f"{lo}–{hi} %"


def main() -> None:
    print("| Op | Engine | Inputs (× 5 modes) | Engine results | ε max, ulp | Max error RNE/RMM | Max error directed | E1+E2 per directed mode | Failures |")
    print("|---|---|---|---|---|---|---|---|---|")
    for path in sys.argv[1:]:
        for b in parse(path):
            print(row(b))


if __name__ == "__main__":
    main()
