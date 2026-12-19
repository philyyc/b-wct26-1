# asin and acos: method (gate G1)

Design note for task P1.6. It compares the ways of computing `asin` and `acos`, measures their accuracy near ±1 (case R3 of ISA spec §4.2.4), and recommends one for gate G1.

**Decision (G1, 2026-12-19):** method A, `s = √((1−|x|)(1+|x|))` followed by the shared `atan2` path, in **both** engines, with the square root in the coprocessor's shared divide/square-root unit (`fx_divsqrt`). Method C is kept as a possible later latency improvement of the polynomial engine.

## 1. Methods compared

| | A: square root + atan2 | B: double-iteration arcsine CORDIC | C: asin polynomial + half-angle (POLY only) |
|---|---|---|---|
| Formula | `asin x = atan2(x, s)`, `acos x = atan2(s, x)`, `s = √((1−x)(1+x))` | Rotate (1, 0) twice per step by ±atan(2⁻ⁱ) until `y` matches `x`, scaling the target by (1 + 2⁻²ⁱ) per step | `asin x = P(x)` for `\|x\|` ≤ ½; `asin x = π/2 − 2 asin(√((1−x)/2))` above. `acos` from the same terms |
| Extra hardware | square root (shares the divider's digit recurrence); one multiply | none beyond CORDIC (target-scaling adder) | square root; a fourth ROM table (≈ 2.1 kbit) |
| Accuracy near ±1 | full: `1 − \|x\|` and `1 + \|x\|` are exact, so `s` keeps its relative precision | **fails**: up to 2.2 · 10⁴ ulp just below 1, whatever the width (§3) | full: `1 − x` is exact |
| Status | implemented in both engines' models; swept exhaustively | Python experiment ([`study_asin.py`](../coprocessor/model/study_asin.py)) | approximation error measured with Sollya; not yet in the C model |

## 2. Method A

```
s   = √((1 − |x|) · (1 + |x|))          fx_one_minus_sq, then fx_sqrt
asin x = sign(x) · atan2(|x|, s)
acos x = atan2(s, x)                     (x < 0 gives π − atan2(s, |x|) in reconstruction)
```

- **Cancellation near ±1 (R3).** `1 − |x|` is exact in binary32 terms (Sterbenz) and `1 + |x|` needs one more bit. The model forms both as 62-bit fixed-point values, normalises them, truncates them to `F` = 36 bits, multiplies and truncates the product to `F` bits. `s` therefore has a relative error below about 2⁻³⁵ for every `x`, including `x` = 1 − 2⁻²⁴, and the error reaching the result through `atan2` is below 2⁻¹¹ ulp ([cordic_model.md](cordic_model.md) §4).
- **The square root is internal.** It is a digit recurrence with the same structure as the divider, so one `fx_divsqrt` unit serves `tan` (divide), `atan`/`atan2` in the polynomial engine (divide) and `asin`/`acos` (square root). It does not use the FPU's `fsqrt`: the coprocessor has its own `fx_divsqrt` (architecture spec §7.1), and a 36-bit fixed-point root is simpler than a binary32 one.
- **Cost.** One `F × F` multiply (two steps on the range-reduction multiplier), a 36-bit square root (≈ 37 cycles at 1 bit per cycle, 19 at 2), then the `atan2` path. asin and acos are the slowest operations (energy model, [energy_model.md](energy_model.md)); they are also the least frequent in typical code.

Sampled accuracy (2 M random bit patterns, about 1 M of them in the domain; exhaustive results in [accuracy_report.md](accuracy_report.md)):

| Engine | log₂ ε asin | log₂ ε acos | RNE faithful | Failures |
|---|---|---|---|---|
| CORDIC | −5.75 | −5.84 | all | 0 |
| POLY | −5.87 | −6.33 | all | 0 |

## 3. Method B: double-iteration arcsine CORDIC

Method B avoids the square root: for target `t = x`, start at (1, 0) and at each step `i` rotate twice by `σ · atan(2⁻ⁱ)`, with `σ` chosen by comparing `y` to `t`. Each double rotation scales the vector by (1 + 2⁻²ⁱ), so the target is scaled the same way (`t ← t + t · 2⁻²ⁱ`, one shift-add). The accumulated angle is `asin(x)`.

The experiment ([`study_asin.py`](../coprocessor/model/study_asin.py)) simulates it in exact fixed point at a generous width (W = 44, iterations 0 to 40), on 400 random inputs per band:

| `\|x\|` band | Max error (ulp of asin x) | Mean |
|---|---|---|
| [0, 0.5) | 0.0047 | 0.0002 |
| [0.5, 0.9) | 4.4 · 10⁻⁵ | 1.5 · 10⁻⁵ |
| [0.9, 0.99) | 3.0 · 10⁻⁵ | 9.5 · 10⁻⁶ |
| [0.99, 0.9999) | 2.7 · 10⁻⁴ | 2.4 · 10⁻⁵ |
| [0.9999, 1) | **2.2 · 10⁴** | 135 |
| the 199 binary32 values just below 1 | **2.2 · 10⁴** | |

The error just below 1 is **the same at W = 44, 60 and 80**, so it is a property of the method, not of the datapath. Near `asin x` = π/2 the vector is almost vertical, `y` hardly changes with the angle, and the comparison of `y` with `t` steers the wrong way. The iteration cannot recover. This is the known weakness of the method (Mazenc, Merrheim and Muller, *IEEE Trans. Computers* 42(1), 1993). Corrections exist, such as comparing with extra guard bits or a final correction step, but each adds iterations or logic, and none is as simple as A, which the `atan2` path already provides. The experiment also showed that the first step must be `i = 0` (a double rotation by π/2); starting at `i = 1` leaves a gap near `x` = 0.99.

## 4. Method C: asin polynomial with the half-angle identity (polynomial engine)

```
|x| ≤ ½:   asin x = x · P(x²) on segment 0, P(u) on the others
|x| > ½:   asin |x| = π/2 − 2 · asin(r),   acos x = 2 · asin(r)  (x > ½),
           r = √((1 − |x|)/2) ≤ ½
```

`1 − |x|` is exact, `r` keeps its relative precision, and every reconstruction adds a small term to a large one, so there is no cancellation. C needs the square root but **not the divider**, so asin and acos would skip one 37-cycle (1 bit per cycle) or 19-cycle (2 bits per cycle) division.

Sollya's errors for asin on [0, ½] (relative, coefficient LSB 2⁻³⁶):

| Degree | 8 segments | 16 segments | 32 segments |
|---|---|---|---|
| 3 | −22.7 | −26.7 | −30.7 (3552 bits) |
| 4 | −28.6 | **−32.8 (2128 bits)** | |
| 5 | −33.4 (1248 bits) | | |

Degree 4 with 16 segments (2.1 kbit, about 70 LUTs as distributed ROM) meets the 2⁻³⁰ budget the other tables use.

The divider is still needed for `tan`, `atan` and `atan2`, so C saves latency, not area, and only for `asin` and `acos`. It also gives the polynomial engine a different `asin` path from the CORDIC engine, which is one more datapath to verify.

## 5. Decision (G1)

G1 accepted the recommendation below on 2026-12-19.


1. **Method A in both engines.** It is implemented and swept, it is accurate right up to ±1, and it reuses `atan2` and the shared divide/square-root unit. The two engines then differ only in their core, which keeps the CORDIC against polynomial comparison clean.
2. **The square root is internal**, in `fx_divsqrt` with the divider (1 or 2 bits per cycle, `DIVSQRT_BITS_PER_CYCLE`).
3. **Method B is rejected:** without extra correction logic it is wrong by up to 2.2 · 10⁴ ulp near ±1.
4. **Method C is recorded as an option** for the polynomial engine, worth taking up only if asin/acos latency matters in the benchmarks (P7). Adopting it means adding the table to `gen_poly.py` and the path to the C model, then rerunning the asin/acos sweeps; about a day of work.

## 6. Reproducing

```sh
.venv/bin/python coprocessor/model/study_asin.py     # method B bands and method C Sollya table (≈ 45 s)
coprocessor/build/model/sweep asin --random 2000000  # method A, both engines
```
