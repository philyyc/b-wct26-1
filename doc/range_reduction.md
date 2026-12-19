# Range reduction (Payne-Hanek) for `sin`, `cos`, `tan`

Design note for task P1.4. It fixes how many bits of 2/π the hardware needs, the width of the reduced argument, the fast-path threshold, and the worst-case inputs used as test vectors. It settles case R1 of the ISA spec (§4.2.4).

| Item | Value |
|---|---|
| Reduced argument | quarter turns: `x · 2/π = n + f`, `n` integer, `\|f\| ≤ ½`; the engines take `\|f\|` and the quadrant `n mod 4` |
| Worst case | `x = 0x6F79BE45` (16367173 · 2⁷²): `\|f\|` = 2⁻²⁹·⁸⁶, the reduced angle `\|r\|` = 2⁻²⁹·²¹ rad |
| Bits of 2/π in each product | 96 (three 32-bit words), chosen per exponent: 24 × 96-bit multiply |
| Fast path | `\|x\|` < π/4 (`0x3F490FDB`): `n = 0`, `f = x · 2/π` with 64 bits of 2/π, 24 × 64-bit multiply |
| Relative error of `f` | ≤ 2⁻⁴⁰ over all binary32 inputs (truncated product), checked against mpmath |
| 2/π ROM | 129 exponents × 96 bits ≈ 12.4 kbit (pre-aligned windows), or 6 words of 32 bits read with a shifter |
| Model | [`xtrig_rr.c`](../coprocessor/model/c/xtrig_rr.c) (`xt_rr`), study [`ph_study.c`](../coprocessor/model/c/ph_study.c) |
| Test vectors | [`vectors/rr_worst_cases.txt`](../coprocessor/model/vectors/rr_worst_cases.txt), the 64 inputs closest to a multiple of π/2 |

## 1. Method

A binary32 input is `x = m · 2^q` with a 24-bit integer `m` and `q = e − 23`. Then

```
x · 2/π = m · (2/π · 2^q)
```

Only a window of the bits of 2/π matters. Bits of 2/π with weight above `2^(−q−2)` contribute multiples of 4 to `m · 2/π · 2^q`, which do not change the quadrant `n mod 4`, so they are dropped. Bits far below the window contribute less than the accuracy needed. The hardware multiplies the 24-bit `m` by a window that starts at bit `q − 1` of 2/π (bit 1 has weight ½) and keeps:

- 2 integer bits: `n mod 4`,
- the fraction: `f` before centring.

If the fraction is ≥ ½, `n` is incremented and `f = 1 − fraction` with a negative sign, so `|f| ≤ ½`. The engines then work on `|f|`, `π/2 · |f|` radians, and use `n` and the sign of `x` to choose sin or cos and the sign of the result (architecture spec §5).

Working in quarter turns, rather than radians, means no multiply by π/2 before the engine: the CORDIC angle table and the polynomial argument are both expressed in quarter turns.

## 2. How close can `x · 2/π` get to an integer

The cancellation is worst when `x · 2/π` is very close to an integer, because then `f` is small and its leading bits all cancel. The study program checks every binary32 input `x ≥ π/4` (about 1.07 · 10⁹ values) with a 192-bit window of 2/π, and records `lz`, the number of zero bits of `|f|` after the binary point (`|f| < 2^−lz`), for each binade and each parity of `n`. It runs in 0.7 s on 10 threads.

| Rank | Input | Value | `n` parity | log₂ `\|f\|` | log₂ `\|r\|` (rad) |
|---|---|---|---|---|---|
| 1 | `0x6F79BE45` | 16367173 · 2⁷² | odd | −29.86 | −29.21 |
| 2 | `0x50A3E87F` | 10741887 · 2¹⁰ | odd | −29.54 | −28.89 |
| 3 | `0x6FF9BE45` | 16367173 · 2⁷³ | even | −28.86 | −28.21 |
| 4 | `0x5123E87F` | 10741887 · 2¹¹ | even | −28.54 | −27.89 |
| 5 | `0x437CE5F1` | 252.898 | odd | −28.48 | −27.83 |

Results:

- **The worst case over all binary32 inputs has `|f|` ∈ [2⁻³⁰, 2⁻²⁹)**, at `0x6F79BE45`. This matches the published worst case for binary32 (Muller, *Elementary Functions*, ch. 11), and an independent mpmath check confirms the leading values.
- The worst case per binade is mostly 23 to 26 zero bits; only two binades reach 29. Small inputs are not special: `0x3FC90FDB`, the binary32 value nearest π/2, has log₂ `|f|` = −25.1.
- **Overflow cannot happen.** `|tan x|` ≈ 1/`|r|` ≤ 2²⁹·² ≈ 6 · 10⁸, far below 2¹²⁸. This confirms ISA spec §4.7: OF is never set. `cos x` and `sin x` near their zeros are at least about 2⁻²⁹·², many binades above the subnormal range, so they never underflow either.

The study's per-binade table is written to `coprocessor/build/model/ph_study.csv` by `make -C coprocessor/model/c tools && coprocessor/build/model/ph_study`.

## 3. Bits of 2/π needed

`f` must reach the engines with a relative error well below the engine's own budget. The engines' error target is 2⁻⁴ ulp of the result, about 2⁻²⁸ relative, and range reduction is given 2⁻⁴⁰ of that (1/4000 of the budget).

With the window starting at bit `q − 1`, the product `m · W` of a 24-bit `m` and an `L`-bit window has `L − 2` fraction bits after the two integer bits. Truncating the window loses less than `m · 2^−L` < 2^(24−L) in the fraction. For a relative error of 2⁻⁴⁰ on an `f` that can be as small as 2⁻³⁰:

```
2^(24 − L) ≤ 2^−40 · 2^−30   ⇒   L ≥ 94
```

**96 bits (three 32-bit words) are used.** That is enough for every input, including the worst case, and it is the same for every exponent: the window start moves with `q`, its length does not. The model tests (`test_c_model.py`) compare `f` with mpmath for the 64 hardest inputs, the edge values and random inputs: the relative error is below 2⁻⁴⁰ in all of them. The P1.9 sweeps then check the final results of `sin`, `cos` and `tan` for every input.

**Fast path.** For `|x|` < π/4, `n` = 0 and no bits cancel, so `f = x · 2/π` needs only enough bits for the relative error: 64 bits of 2/π (from bit 1) give a 24 × 64 product with relative error < 2⁻⁶², at two of the three multiply steps. Inputs between π/4 and 1 also take the general path; it is correct for them, and the threshold is a single compare.

## 4. Hardware implications

- **Multiplier.** 24 × 96 bits, done as three 24 × 32-bit steps (two on the fast path) into a 128-bit accumulator. This is what P4.2 implements, multi-cycle so that it does not limit Fmax.
- **2/π ROM.** Window starts run from `q − 1` = −25 (π/4 ≤ x < 1) to 103 (the largest finite x): 129 positions. Two options:
  - **Pre-aligned windows:** one 96-bit ROM word per exponent, 129 × 96 ≈ 12.4 kbit. No shifter; it fits in one 36 kbit BRAM, or about 300 LUTs as distributed ROM.
  - **Word ROM plus shifter:** 2/π as 32-bit words (6 words cover bits 0–191), read four words and shift by `(q − 1) mod 32`. Smaller ROM, but a 128-bit 5-level barrel shifter.
  The model uses the word form (`window_2pi`); both give the same bits. The choice is an implementation detail for P4.2. The pre-aligned ROM is the recommended default, because it removes the shifter from the critical path.
- **Result.** The quadrant (2 bits) and `f` as a 64-bit normalised mantissa and exponent. The engines take this mantissa: the CORDIC engine truncates it to its datapath width `W` (36 bits), and the polynomial engine to `P` (36 bits).

## 5. Test vectors

[`coprocessor/model/vectors/rr_worst_cases.txt`](../coprocessor/model/vectors/rr_worst_cases.txt) lists the 64 positive inputs with the largest `lz` (all ≥ 24), with their `lz` and the parity of `n`. Odd `n` makes `cos` and `tan` the hard functions, and even `n` makes `sin` hard. The sweeps run them in every mode (`sweep <op> --vectors`), and the RTL tests (P4.2, P4.5) use them as directed vectors. Negating an input mirrors the result, so the negative inputs are covered by sign symmetry; the sweeps test both signs.
