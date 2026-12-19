# Accuracy report: exhaustive sweeps of the bit-accurate models

Report for task P1.9. It checks both engines' bit-accurate C models, in their default configurations, against a correctly rounded oracle over **all 2³² inputs in all five rounding modes** for the six single-input functions, and over random and structured sets for `atan2`. The results fill in [ISA spec §6](xtrig_isa_spec.md#6-accuracy-summary).

| Engine | Configuration |
|---|---|
| CORDIC | W = 36, N = 30 rotation and NV = 32 vectoring iterations, F = 36 ([cordic_model.md](cordic_model.md)) |
| POLY | P = 36, SIN 32 × deg 3, COS 64 × deg 3, ATAN 32 × deg 4, F = 36 ([poly_model.md](poly_model.md)) |

**Summary:** **no failures.** Over all 2³² inputs × 5 modes for `sin`, `cos`, `tan`, `atan`, `asin` and `acos` (6 × 2³² × 5 ≈ 1.3 · 10¹¹ results per engine), over 400 million random and 2.1 million structured `atan2` pairs × 5 modes, and over the 64 Payne-Hanek worst cases, every result meets ISA spec §4.2–§4.7 in both engines: RNE and RMM are faithful everywhere, every directed-mode miss is E1 or E2, and every flag is right. The measured ε is at most 2⁻⁴·⁵⁴ (CORDIC `tan`) and 2⁻⁵·⁰⁷ (POLY `tan`), inside the 2⁻⁴ design target for every function. One concentration of E1/E2 was found, in `atan2` with an exactly representable tiny ratio (§4, finding 4). It was fixed by a small-ratio rule (ISA spec §4.6), and the `atan2` sweeps were rerun with it.

## 1. Method

[`sweep.c`](../coprocessor/model/c/sweep.c) runs the C model (`xt_eval` for the result and flags, `xt_compute` for the internal value `z`) and an MPFR oracle on every input, on 10 threads:

- **Oracle.** MPFR evaluates the function at 64 bits. If the value is within one 64-bit ulp of a rounding boundary for the mode, it is recomputed at 320 bits. The result is rounded to binary32 with MPFR's own rounding (subnormal results at their reduced precision), giving the correctly rounded result in every mode. NaN results and exact results (MPFR's ternary value 0) are recognised directly.
- **Checks per result**, as ISA spec §4.2 and §4.4–§4.7 require:
  - special and exact results are bit-exact, with exactly the specified flags;
  - constant and small-argument results are correctly rounded in every mode;
  - RNE and RMM results are faithful (one of the two binary32 values bracketing `v`, or `v` itself);
  - RTZ, RDN and RUP results are correctly rounded, or else classified as E1 (wrong side, still faithful) or E2 (one step beyond the correctly rounded value); anything else fails;
  - NX is set on every inexact result, NV, DZ and OF are never set on a numeric result, and UF is set exactly when the result is tiny (after rounding) and inexact.
- **ε** is the largest `|z − v|` in ulp of `v` over results that went through an engine (§4.2.1). Small-argument and constant results are correctly rounded by construction and are not counted.

The oracle is independent of the model: it shares no code, algorithm or table with it. The Python tests check the same model against the mpmath golden reference ([`reference.py`](../coprocessor/model/reference.py)) on edge values, random inputs and the Payne-Hanek worst cases, so two independent oracles agree with the model.

## 2. Single-input functions: all 2³² inputs, five modes

| Function | Engine | Engine results | ε max, ulp (log₂) | Max error RNE/RMM, ulp | Max error directed, ulp | E1+E2 per directed mode | Failures |
|---|---|---|---|---|---|---|---|
| sin | CORDIC | 2,348,810,240 | 0.0330 (−4.92) | 0.5321 | 1.0320 | 0.344 % | 0 |
| sin | POLY | 2,348,810,240 | 0.0296 (−5.08) | 0.5209 | 1.0209 | 0.052 % | 0 |
| cos | CORDIC | 2,348,810,240 | 0.0330 (−4.92) | 0.5317 | 1.0319 | 0.305 % | 0 |
| cos | POLY | 2,348,810,240 | 0.0295 (−5.08) | 0.5209 | 1.0215 | 0.043 % | 0 |
| tan | CORDIC | 2,348,810,240 | 0.0429 (−4.54) | 0.5406 | 2.0038 | 0.632 % | 0 |
| tan | POLY | 2,348,810,240 | 0.0298 (−5.07) | 0.5266 | 1.0275 | 0.100 % | 0 |
| atan | CORDIC | 2,348,810,240 | 0.0192 (−5.70) | 0.5172 | 1.0166 | 0.021 % | 0 |
| atan | POLY | 2,348,810,240 | 0.0177 (−5.82) | 0.5112 | 1.0112 | 0.004 % | 0 |
| asin | CORDIC | 201,326,592 | 0.0211 (−5.57) | 0.5181 | 1.0183 | 0.064 % | 0 |
| asin | POLY | 201,326,592 | 0.0235 (−5.41) | 0.5157 | 1.0153 | 0.009 % | 0 |
| acos | CORDIC | 2,130,706,430 | 0.0196 (−5.67) | 0.5175 | 1.0172 | 0.005 % | 0 |
| acos | POLY | 2,130,706,430 | 0.0183 (−5.77) | 0.5104 | 1.0132 | 0.001 % | 0 |

The 64 Payne-Hanek worst cases ([range_reduction.md](range_reduction.md)) pass in both engines for `sin`, `cos` and `tan`, with ε ≤ 2⁻⁵·² (CORDIC) and 2⁻⁷·³ (POLY).

Columns: *Engine results* counts the inputs that went through the engine; the rest were special values (including NaN patterns and, for `asin`/`acos`, `|x|` > 1), small arguments or constants. *E1+E2 per directed mode* is the fraction of numeric results that are E1 or E2; it is the same in RTZ, RDN and RUP to the precision shown. *Max error directed* includes E2, whose bound is (1 + ε) ulp, or (2 + ε) ulp(v) when the step crosses a power of two (ISA spec §4.2.3).

## 3. atan2

`atan2` has 2⁶⁴ input pairs. Its evidence is the error analysis ([cordic_model.md](cordic_model.md) §4, [poly_model.md](poly_model.md) §4) plus:

- **Random pairs:** 400 million, half with uniformly random bit patterns and half with the exponent difference biased towards the hard cases (`--mix 2`).
- **Structured edge set:** 2.1 million pairs from [`gen_atan2_edges.py`](../coprocessor/model/gen_atan2_edges.py): every exponent of `y`, normal and subnormal, at the bottom, middle and top of its binade, against powers of two and binade tops for `x`, in all four sign combinations; `y = x` and its neighbours (the octant boundary); and the special operands against all of these.

| Set | Engine | Pairs | ε max, ulp (log₂) | Max error RNE/RMM, ulp | Max error directed, ulp | E1+E2 per directed mode | Failures |
|---|---|---|---|---|---|---|---|
| Random | CORDIC | 400,000,000 | 0.0345 (−4.86) | 0.5197 | 2.0068 | 0.065 % | 0 |
| Random | POLY | 400,000,000 | 0.0250 (−5.32) | 0.5171 | 1.0147 | 0.009 % | 0 |
| Edge set | CORDIC | 2,100,677 | 0.0325 (−4.94) | 0.5026 | 1.0052 | 0.035 % | 0 |
| Edge set | POLY | 2,100,677 | 0.0172 (−5.86) | 0.5000 | 1.0001 | 0.001 % | 0 |

With the small-ratio rule (finding 4). 4.7 million of the random pairs (1.2 %) and 227 566 of the edge pairs (11 %) take the rule's path; all of them are correctly rounded in every mode. Before the rule, the directed-mode E1+E2 rate was 0.88 % / 0.46 % (random) and 10.5 % / 10.2 % (edge set).

## 4. Findings

1. **The specification holds with no new exceptions.** No result in either engine needed an exception beyond E1 and E2. The hard regions R1–R6 of ISA spec §4.2.4 are covered: the worst range-reduction inputs, `tan` next to its poles, `asin`/`acos` next to ±1, `atan2` with every exponent difference, every polynomial segment boundary, and the inputs just above `T_f` are all in the sweeps. OF and DZ were never raised, and UF only on tiny results as §4.6 requires.
2. **ε meets the design target by measurement.** Every function is below 2⁻⁴ in both engines. All are inside the analytic bounds ([cordic_model.md](cordic_model.md) §4, [poly_model.md](poly_model.md) §4). The CORDIC bound for `sin`/`cos`/`tan` (2⁻³·⁹, 2⁻³·¹) is looser than its measured value; the sweeps are the evidence of record.
3. **E1 and E2 are rare in the single-input functions**: 0.005 to 0.63 % of directed-mode results for CORDIC, 0.001 to 0.10 % for POLY. That is 10 to several thousand times below the rough "about ε" estimate of ISA spec §4.2.3. The polynomial engine has 5 to 7 times fewer, because its typical error is much smaller than its maximum. The directed-mode error exceeds 2 ulp only where E2 crosses a power of two, as §4.2.3 allows (largest 2.0068 ulp(v), within (2 + ε)).
4. **`atan2` with an exactly representable tiny ratio (fixed).** In the first sweeps, E1/E2 made up 10 % of directed results in the edge set and 0.5–0.9 % in the random pairs. Nearly all were pairs whose quotient `q = y/x` is itself a binary32 value below 2⁻¹² with `x > 0`, such as `atan2(2⁻²⁰, 1)`: 46 % of such directed results were E1/E2, against 0.6 % elsewhere (30 000-pair sample). There `atan2 = q − q³/3 + …` lies a tiny distance below `q`, far less than ε, so no engine can tell which side of `q` it is on. `atan` avoids this with its small-argument rule.
   **Fix:** the small-ratio rule, now in ISA spec §4.6. If `x > 0` and `y/x` is exactly representable with `|y/x|` < `T_f`, the result is `y/x` rounded towards zero by the first neglected term, which is correctly rounded in every mode. The model detects exactness from the quotient of the 24-bit mantissas (`exact_ratio` in [`xtrig_top.c`](../coprocessor/model/c/xtrig_top.c)); in hardware it is a zero remainder in `fx_divsqrt`, whose 36-bit quotient resolves the at most 25-bit exact quotient. The polynomial engine divides `y/x` anyway; the CORDIC engine runs the division alongside the vectoring iterations, so no latency is added. With the rule the E1+E2 rate of `atan2` fell to 0.065 % (CORDIC) and 0.009 % (POLY) on the random pairs, and to 0.035 % and 0.001 % on the edge set.
5. **The two engines are equally accurate in ε** (within 0.5 bit for every function) and therefore comparable on energy (plan, D9). The polynomial engine is better on E1/E2 rate at the same ε.


## 5. Reproducing

```sh
make -C coprocessor/model/c tools
coprocessor/model/c/run_sweeps.sh                        # about 2.5 hours on 10 cores
.venv/bin/python coprocessor/model/sweep_report.py coprocessor/build/model/sweeps/*.txt
```

Each report lists, per engine, the paths taken, ε with its argument and histogram, and per mode the largest error and the count of correct, faithful, E1, E2 and failing results.
