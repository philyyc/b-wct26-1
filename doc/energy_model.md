# Early energy and latency model

Design note for task P1.10. Before any RTL exists, it estimates the latency and the first-order dynamic energy per operation of each engine configuration. The aim is to choose which configurations to build and measure (P4, P7), not to predict joules. The model is [`energy_model.py`](../coprocessor/model/energy_model.py); its full output, including the tables below, is written to `coprocessor/build/model/energy_model.txt`.

**Shortlist:** `CORDIC_ITERS_PER_CYCLE` ∈ {2, 4} and `POLY_NUM_MULT` ∈ {1, 2}, each with `DIVSQRT_BITS_PER_CYCLE = 2`. That is four configurations to build, down from the 18 the parameter ranges allow.

## 1. What the model counts

For each configuration and operation, the model walks the same sequence of units as the C model ([cordic_model.md](cordic_model.md), [poly_model.md](poly_model.md)) and counts:

| Unit | Cycles | Work counted |
|---|---|---|
| Front end | 1 | class tests, exponent compares |
| Range reduction (sin, cos, tan) | 3, or 2 on the fast path | 24 × 32 multiply steps, accumulator adds, 2/π ROM read, alignment shift ([range_reduction.md](range_reduction.md)) |
| CORDIC rotation / vectoring | ⌈N / k⌉ + 1 (N = 30 or 32) | 3 W-bit adds and 2 W-bit barrel shifts per iteration, one angle-ROM read per iteration |
| Polynomial evaluation | Σ over Estrin levels ⌈multiplies / m⌉ + 1 | `P × P` multiplies (4 for degree 3, 6 for degree 4), adds, one packed ROM word |
| Divide or square root (`fx_divsqrt`) | ⌈37 / d⌉ | one F-bit add per digit; 2 bits per cycle costs 2.5 adds per step (three candidate subtractions) |
| `(1−x)(1+x)` (asin, acos) | 2 | one `F × F` multiply |
| Reconstruction, normalise, round | 1 + 1 | 64-bit adds and shifts |

`k` is `CORDIC_ITERS_PER_CYCLE`, `m` is `POLY_NUM_MULT`, `d` is `DIVSQRT_BITS_PER_CYCLE`. Registers are counted as bits clocked per cycle, so latency costs energy through the clock as well as through static power.

**Coefficients** (assumptions, in units where one 32-bit add = 1):

| Coefficient | Value | Basis |
|---|---|---|
| Adder, per bit | 1/32 | definition of the unit |
| Multiplier, per partial-product bit | 0.6/32 | a 32 × 32 multiply ≈ 19 adds (DSP slices are more efficient per bit than LUT adders) |
| Barrel shifter, per bit per level | 0.25/32 | a mux level costs about a quarter of an adder bit |
| ROM, per bit read | 0.02 | distributed ROM |
| Register, per bit per cycle | 0.01 | clock tree and flip-flop |
| Glitch, per extra chained CORDIC stage | +15 % of the stage's adder and shifter energy | unrolled stages see each other's glitches |

## 2. Results

Cycles per operation (sin/cos/tan: general path, fast path `|x|` < π/4 in brackets):

| Configuration | sin | cos | tan | atan | atan2 | asin | acos | mean |
|---|---|---|---|---|---|---|---|---|
| CORDIC k=1 d1 | 36 (35) | 36 (35) | 73 (72) | 36 | 36 | 75 | 75 | 52.2 |
| CORDIC k=2 d1 | 21 (20) | 21 (20) | 58 (57) | 20 | 20 | 59 | 59 | 36.6 |
| CORDIC k=4 d1 | 14 (13) | 14 (13) | 51 (50) | 12 | 12 | 51 | 51 | 29.1 |
| CORDIC k=1 d2 | 36 (35) | 36 (35) | 55 (54) | 36 | 36 | 57 | 57 | 44.5 |
| **CORDIC k=2 d2** | 21 (20) | 21 (20) | 40 (39) | 20 | 20 | 41 | 41 | 28.9 |
| **CORDIC k=4 d2** | 14 (13) | 14 (13) | 33 (32) | 12 | 12 | 33 | 33 | 21.4 |
| POLY m=1 d1 | 10 (9) | 10 (9) | 52 (51) | 47 | 47 | 86 | 86 | 48.1 |
| POLY m=2 d1 | 9 (8) | 9 (8) | 50 (49) | 45 | 45 | 84 | 84 | 46.4 |
| POLY m=4 d1 | 8 (7) | 8 (7) | 48 (47) | 44 | 44 | 83 | 83 | 45.2 |
| **POLY m=1 d2** | 10 (9) | 10 (9) | 34 (33) | 29 | 29 | 50 | 50 | 30.1 |
| **POLY m=2 d2** | 9 (8) | 9 (8) | 32 (31) | 27 | 27 | 48 | 48 | 28.4 |
| POLY m=4 d2 | 8 (7) | 8 (7) | 30 (29) | 26 | 26 | 47 | 47 | 27.2 |

Dynamic energy per operation (general path) and the energy-latency product of the mean (equal weight per operation, half the sin/cos/tan arguments on the fast path):

| Configuration | sin | tan | atan | asin | mean E | mean cycles | E × cycles (relative) |
|---|---|---|---|---|---|---|---|
| CORDIC k=1 d1 | 324 | 412 | 286 | 403 | 344 | 52.2 | 2.41 |
| CORDIC k=2 d2 | 338 | 418 | 301 | 410 | 355 | 28.9 | 1.38 |
| CORDIC k=4 d2 | 391 | 471 | 358 | 466 | 410 | 21.4 | 1.17 |
| POLY m=1 d2 | 179 | 372 | 261 | 370 | 280 | 30.1 | 1.13 |
| POLY m=2 d2 | 177 | 368 | 256 | 365 | 277 | 28.4 | 1.05 |
| POLY m=4 d2 | 175 | 365 | 254 | 363 | 275 | 27.2 | 1.00 |

Where the energy goes: in the CORDIC configurations, adders take about 40 %, barrel shifters 33 %, registers 7–16 % and the angle ROM 7 %. In the polynomial configurations, multipliers take 56–59 %, adders 20–25 % and registers 12–21 %.

## 3. Findings

1. **The divider sets the latency of four of the seven operations.** At 1 bit per cycle it takes 37 cycles: more than a whole CORDIC rotation at k = 1, and four times a polynomial `sin`. Two bits per cycle cut the mean latency by 15 to 40 % for little energy, so **`DIVSQRT_BITS_PER_CYCLE = 2` is recommended for both engines.** For the polynomial engine the divider is now its main latency cost (`atan` takes 27–29 cycles against 9–10 for `sin`). A Newton-Raphson reciprocal on the engine's own multiplier would bring `atan`/`atan2` to about 15 cycles; it is the next step if P7 shows the need ([tan_method.md](tan_method.md) §3).
2. **The polynomial engine is cheaper per `sin`/`cos`**: about half the dynamic energy, and 9–10 cycles against 14–36. It is roughly equal on the divide-bound operations. Multipliers dominate its energy, so the result depends most on the multiplier coefficient: with multipliers 4 × dearer the CORDIC engine wins (§4).
3. **More CORDIC iterations per cycle trade dynamic energy for latency.** k = 4 has the lowest latency of all (21.4 cycles mean) but 19 % more dynamic energy than k = 1, from glitching through four chained stages, and the longest combinational path (architecture spec §7.3). k = 2 is the balanced point.
4. **More polynomial multipliers give little.** m = 4 saves 1 to 2 cycles over m = 2 (the Estrin trees are only 2 or 3 levels deep) and doubles the multiplier area. m = 4 is dropped.
5. **Dynamic energies are within about ± 20 % of each other** across all shortlisted configurations. On the FPGA board, static power (≈ 1 W) is far larger than these differences (< 0.07 W in the prior work, [meng_project_summary.md](meng_project_summary.md)), so **energy per operation will track latency** in board measurements. That is why the shortlist favours low-latency configurations and why P7 reports isolated dynamic energy separately (plan, D9 lessons).

## 4. Sensitivity

Each coefficient was scaled by ¼ and by 4 in turn (`energy_model.py --sensitivity`, twelve variations):

- **Dynamic energy alone** is not robust **between** the engines. The polynomial engine has the lowest energy in nine variations; a CORDIC configuration (k = 1) wins when multipliers cost 4 × more or shifters ¼ as much. **Within** each engine the order is stable: polynomial m = 4 ≥ m = 2 ≥ m = 1, and CORDIC k = 1 lowest, k = 4 highest (except when glitching is negligible).
- **Energy × latency**, the better proxy on the board (§3, finding 5), is robust. In every variation the three best configurations are on the shortlist, apart from POLY m = 4 (dropped for its doubled multiplier area, and never more than 5 % better than m = 2) and, once, CORDIC k = 4 d1 (third when multipliers cost 4 × more). A d = 1 configuration never comes first.

So the model is reliable enough to drop configurations, but not to pick the winner between the engines. That needs the post-synthesis measurements of P7, which is the plan's intent.

## 5. Shortlist for P4 and P7

| Configuration | Why |
|---|---|
| CORDIC, k = 2, d = 2 | balanced latency, energy and Fmax |
| CORDIC, k = 4, d = 2 | lowest latency; tests whether the chained stages cost Fmax (architecture spec §7.3) |
| POLY, m = 1, d = 2 | smallest polynomial engine; lowest-energy `sin`/`cos` |
| POLY, m = 2, d = 2 | best energy-latency product short of doubling the multipliers |

k = 1 and d = 1 remain buildable (the RTL is parameterised) and serve as reference points, but they are not part of the sweep.

## 6. Limitations

- Counts follow the C model's algorithm, not a schedule of the RTL; control logic, handshakes and the sequencer are not counted (they are the same for both engines).
- Energy per bit is linear in width. Real multipliers in DSP slices come in fixed sizes (a 36 × 36 multiply uses several 25 × 18 slices), so the multiplier term is a step function in width.
- Activity factors are ignored: every counted bit is assumed to toggle.
- The 2/π ROM and the polynomial ROMs are counted per bit read; block RAM would have a fixed per-access cost instead.

P7 replaces all of this with measured numbers; this model only narrows what is built.
