"""Early energy and latency model of the Xtrig engines (task P1.10, doc/energy_model.md).

For each engine configuration and operation it counts the datapath work the
bit-accurate C model does (adder bits, multiplier partial-product bits, shifter
bits, ROM bits read, register bits clocked) and the cycles it takes, then turns the
counts into a first-order dynamic energy with per-bit coefficients.

The coefficients are assumptions, in units where one 32-bit ripple add = 1. They
are meant to rank configurations, not to predict joules: P7 measures the real
numbers. `--sensitivity` varies each coefficient by 4x either way and reports
whether the ranking changes.

Usage: .venv/bin/python coprocessor/model/energy_model.py [--sensitivity]
"""

from __future__ import annotations

import argparse
import itertools
import math
from dataclasses import dataclass, field, replace

# ---- Coefficients (energy units per bit or per bit-product) --------------------------

@dataclass(frozen=True)
class Coeffs:
    add: float = 1 / 32           # per adder bit (carry chain + register input)
    mul: float = 0.6 / 32         # per partial-product bit (a*b bits); 32x32 ~ 19 adds
    shift: float = 0.25 / 32      # per bit per mux level of a barrel shifter
    rom: float = 0.02             # per bit read from distributed (LUT) ROM
    reg: float = 0.01             # per register bit clocked per cycle (clock tree + FF)
    glitch: float = 0.15          # extra adder/shifter energy per additional chained CORDIC stage


GLITCH = Coeffs().glitch


# ---- Engine configurations --------------------------------------------------------------

@dataclass(frozen=True)
class Config:
    name: str
    engine: str                   # "CORDIC" or "POLY"
    w: int = 36                   # CORDIC datapath width
    n_rot: int = 30               # CORDIC rotation iterations
    n_vec: int = 32               # CORDIC vectoring iterations
    iters_per_cycle: int = 1      # CORDIC_ITERS_PER_CYCLE
    p: int = 36                   # POLY datapath width
    num_mult: int = 1             # POLY_NUM_MULT
    fx: int = 36                  # divider / square-root width
    divsqrt_bits: int = 1         # DIVSQRT_BITS_PER_CYCLE: 1 or 2


# Polynomial tables chosen in P1.8 (gen_poly.CHOSEN): segment bits B, degree D, ROM word.
POLY_TABLES = {"SIN": (5, 3, 114), "COS": (6, 3, 107), "ATAN": (5, 4, 130)}


@dataclass
class Cost:
    cycles: int = 0
    add_bits: float = 0
    mul_bits: float = 0
    shift_bits: float = 0
    rom_bits: float = 0
    reg_bit_cycles: float = 0
    parts: list = field(default_factory=list)

    def step(self, name: str, cycles: int, add=0, mul=0, shift=0, rom=0, reg=0) -> None:
        self.cycles += cycles
        self.add_bits += add
        self.mul_bits += mul
        self.shift_bits += shift
        self.rom_bits += rom
        self.reg_bit_cycles += reg * cycles
        self.parts.append((name, cycles))

    def energy(self, k: Coeffs) -> float:
        return (self.add_bits * k.add + self.mul_bits * k.mul + self.shift_bits * k.shift
                + self.rom_bits * k.rom + self.reg_bit_cycles * k.reg)


# ---- Building blocks ----------------------------------------------------------------------

def frontend(c: Cost) -> None:
    c.step("decode", 1, add=16, reg=70)               # class tests, exponent compares


def range_reduce(c: Cost, fast: bool) -> None:
    # 24-bit mantissa times a 64- or 96-bit window of 2/pi, one 24x32 step per cycle;
    # window read from a pre-aligned ROM (96 bits per exponent).
    steps = 2 if fast else 3
    c.step("range reduction", steps, add=steps * 56, mul=steps * 24 * 32,
           shift=96 * 7, rom=0 if fast else 96, reg=24 + 128)


def cordic(c: Cost, cfg: Config, n: int, name: str) -> None:
    cycles = math.ceil(n / cfg.iters_per_cycle)
    levels = math.ceil(math.log2(cfg.w))
    chain = 1 + GLITCH * (cfg.iters_per_cycle - 1)     # unrolled stages see each other's glitches
    c.step(name, cycles + 1, add=n * 3 * cfg.w * chain,
           shift=n * 2 * cfg.w * levels * chain, rom=n * cfg.w, reg=3 * cfg.w)


def poly(c: Cost, cfg: Config, table: str, seg0: bool) -> None:
    b, d, word = POLY_TABLES[table]
    # Estrin, level by level: multiplies per level for degree d
    mults_by_level = {3: [3, 1], 4: [3, 2, 1], 5: [4, 2, 1]}[d]   # v^2 computed alongside
    if seg0:
        mults_by_level = [1] + mults_by_level + [1]                # w = x^2, then x * P(w)
    cycles = sum(math.ceil(m / cfg.num_mult) for m in mults_by_level)
    mults = sum(mults_by_level)
    c.step(f"poly {table.lower()}", cycles + 1, add=(d + 1) * cfg.p, mul=mults * cfg.p * cfg.p,
           rom=word, reg=(d + 2) * cfg.p)


def divide(c: Cost, cfg: Config) -> None:
    digits = math.ceil((cfg.fx + 1) / cfg.divsqrt_bits)
    per = cfg.fx + 3
    add = digits * per * (1 if cfg.divsqrt_bits == 1 else 2.5)    # 2 bits: 3 candidate subtractions
    c.step("divide", digits, add=add, reg=3 * per)


def sqrt(c: Cost, cfg: Config) -> None:
    digits = math.ceil((cfg.fx + 1) / cfg.divsqrt_bits)
    per = cfg.fx + 3
    c.step("sqrt", digits, add=digits * per * (1 if cfg.divsqrt_bits == 1 else 2.5), reg=3 * per)


def one_minus_sq(c: Cost, cfg: Config) -> None:
    c.step("(1-x)(1+x)", 2, add=2 * 50, mul=cfg.fx * cfg.fx, reg=2 * cfg.fx)


def back_end(c: Cost, reconstruct: bool) -> None:
    if reconstruct:
        c.step("reconstruct", 1, add=64, shift=64 * 6, reg=64)
    c.step("normalise + round", 1, add=32, shift=64 * 6, reg=70)


# ---- Operations -----------------------------------------------------------------------------

def op_cost(cfg: Config, op: str, fast_rr: bool = False) -> Cost:
    c = Cost()
    frontend(c)
    if op in ("sin", "cos", "tan"):
        range_reduce(c, fast_rr)
        if cfg.engine == "CORDIC":
            cordic(c, cfg, cfg.n_rot, "CORDIC rotation")
        else:
            poly(c, cfg, "SIN", seg0=False)
            if op == "tan":
                poly(c, cfg, "COS", seg0=False)       # POLY computes sin and cos separately
        if op == "tan":
            divide(c, cfg)
        back_end(c, reconstruct=False)
        return c
    if op in ("asin", "acos"):
        one_minus_sq(c, cfg)
        sqrt(c, cfg)
    if cfg.engine == "CORDIC":
        cordic(c, cfg, cfg.n_vec, "CORDIC vectoring")
    else:
        divide(c, cfg)
        poly(c, cfg, "ATAN", seg0=False)
    back_end(c, reconstruct=True)
    return c


OPS = ("sin", "cos", "tan", "atan", "atan2", "asin", "acos")

# A neutral workload for the summary column: equal weight per operation, and for
# sin/cos/tan half the arguments in the |x| < pi/4 fast path.
def mix(cfg: Config, k: Coeffs) -> tuple[float, float]:
    e = cyc = 0.0
    for op in OPS:
        if op in ("sin", "cos", "tan"):
            for fast in (True, False):
                c = op_cost(cfg, op, fast)
                e += c.energy(k) / 2
                cyc += c.cycles / 2
        else:
            c = op_cost(cfg, op)
            e += c.energy(k)
            cyc += c.cycles
    return e / len(OPS), cyc / len(OPS)


CONFIGS = (
    [Config(f"CORDIC k={k} d{d}", "CORDIC", iters_per_cycle=k, divsqrt_bits=d)
     for d in (1, 2) for k in (1, 2, 4)]
    + [Config(f"POLY m={m} d{d}", "POLY", num_mult=m, divsqrt_bits=d)
       for d in (1, 2) for m in (1, 2, 4)]
)


def report(k: Coeffs) -> None:
    print("Cycles per operation (sin/cos/tan: general path, fast path in brackets)\n")
    head = "| Configuration | " + " | ".join(OPS) + " | mean |"
    print(head)
    print("|---" * (len(OPS) + 2) + "|")
    for cfg in CONFIGS:
        cells = []
        for op in OPS:
            g = op_cost(cfg, op).cycles
            cells.append(f"{g} ({op_cost(cfg, op, True).cycles})" if op in ("sin", "cos", "tan") else str(g))
        print(f"| {cfg.name} | " + " | ".join(cells) + f" | {mix(cfg, k)[1]:.1f} |")
    print("\nDynamic energy per operation (units: one 32-bit add = 1; general path)\n")
    print(head)
    print("|---" * (len(OPS) + 2) + "|")
    for cfg in CONFIGS:
        cells = [f"{op_cost(cfg, op).energy(k):.0f}" for op in OPS]
        print(f"| {cfg.name} | " + " | ".join(cells) + f" | {mix(cfg, k)[0]:.0f} |")
    print("\nBreakdown of the mean energy by resource\n")
    print("| Configuration | adders | multipliers | shifters | ROM | registers |")
    print("|---|---|---|---|---|---|")
    for cfg in CONFIGS:
        tot = Cost()
        for op in OPS:
            c = op_cost(cfg, op)
            for f in ("add_bits", "mul_bits", "shift_bits", "rom_bits", "reg_bit_cycles"):
                setattr(tot, f, getattr(tot, f) + getattr(c, f) / len(OPS))
        parts = [tot.add_bits * k.add, tot.mul_bits * k.mul, tot.shift_bits * k.shift,
                 tot.rom_bits * k.rom, tot.reg_bit_cycles * k.reg]
        s = sum(parts)
        print(f"| {cfg.name} | " + " | ".join(f"{100 * x / s:.0f} %" for x in parts) + " |")


def sensitivity() -> None:
    base = Coeffs()
    rank0 = sorted(CONFIGS, key=lambda c: mix(c, base)[0])
    print("\nSensitivity: each coefficient scaled by 1/4 and 4; energy-ordered ranking of the mean\n")
    def edp(c, k):
        e, cy = mix(c, k)
        return e * cy

    def top3(k):
        return ", ".join(c.name for c in sorted(CONFIGS, key=lambda c: edp(c, k))[:3])

    print("| Coefficient | Scale | Lowest energy | Order (best first) | Same as base | Best 3 by E x cycles |")
    print("|---|---|---|---|---|---|")
    print(f"| (base) | 1 | {rank0[0].name} | " + ", ".join(c.name for c in rank0) + f" | — | {top3(base)} |")
    global GLITCH
    for f, s in itertools.product(("add", "mul", "shift", "rom", "reg", "glitch"), (0.25, 4)):
        k = replace(base, **{f: getattr(base, f) * s})
        GLITCH = k.glitch
        r = sorted(CONFIGS, key=lambda c: mix(c, k)[0])
        best = top3(k)
        GLITCH = base.glitch
        print(f"| {f} | {s} | {r[0].name} | " + ", ".join(c.name for c in r)
              + f" | {'yes' if [c.name for c in r] == [c.name for c in rank0] else 'no'} | {best} |")
    # energy-delay product at the base coefficients
    print("\nEnergy x latency (mean energy x mean cycles, relative to the best)\n")
    edp = {c.name: mix(c, base)[0] * mix(c, base)[1] for c in CONFIGS}
    best = min(edp.values())
    print("| Configuration | E | cycles | E x cycles (rel.) |")
    print("|---|---|---|---|")
    for c in CONFIGS:
        e, cy = mix(c, base)
        print(f"| {c.name} | {e:.0f} | {cy:.1f} | {edp[c.name] / best:.2f} |")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sensitivity", action="store_true")
    args = ap.parse_args()
    report(Coeffs())
    if args.sensitivity:
        sensitivity()


if __name__ == "__main__":
    main()
