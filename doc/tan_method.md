# tan: method

Design note for task P1.7. It compares the ways of computing `tan`, gives the accuracy cost of the chosen method, and settles case R2 of ISA spec §4.2.4 (`tan` near odd multiples of π/2).

**Decision:** `tan = sin/cos` through the shared fixed-point divider, in both engines. In odd quadrants the engine computes `−cos/sin` of the reduced argument instead, so the divisor is never small.

## 1. Method

Range reduction gives `x · 2/π = n + f` with `|f|` ≤ ½ ([range_reduction.md](range_reduction.md)). With `θ = π/2 · |f|`:

```
n even:  tan x = ± S/C          S = sin θ, C = cos θ
n odd:   tan x = ∓ C/S          (tan(θ + π/2) = −cot θ)
```

The sign follows the sign of `x`. Near an odd multiple of π/2, where `tan` is large, `n` is odd and `f` is small: the result is `C/S` with `S` ≈ θ small and `C` ≈ 1. Both engines compute `S` with full **relative** precision for small θ (the CORDIC engine by its exponent scaling, the polynomial engine by its `x · P(x²)` segment 0), so the quotient keeps its relative precision too. There is no cancellation and no amplification. **Case R2 needs no exception.**

- **CORDIC:** one rotation produces `S` and `C` together, then one division.
- **Polynomial:** two evaluations (`SIN` and `COS` tables), then one division.
- **Divider:** `fx_div`, a digit recurrence (`fx_divsqrt`) on `F` = 36-bit normalised mantissas, giving a 36-bit quotient by truncation. It is the same unit as the square root of `asin`/`acos` ([asin_acos_method.md](asin_acos_method.md)) and the polynomial engine's `atan` division, so `tan` adds no hardware of its own.

## 2. Accuracy cost

The quotient adds the relative errors of `S` and `C` and one truncation of 2⁻³⁶. For the CORDIC engine an angle error δθ changes `S/C` by at most 1.57 δθ relative (`2θ / sin 2θ` ≤ π/2), so `tan` has a larger ε bound than `sin` (2⁻³·¹ against 2⁻³·⁹, [cordic_model.md](cordic_model.md) §4). Measured on 2 M random inputs:

| Engine | log₂ ε sin | log₂ ε tan | Directed-mode E1+E2 per mode, tan (sin) |
|---|---|---|---|
| CORDIC (N = 30, F = 36) | −4.95 | −4.60 | ≈ 0.63 % (0.34 %) |
| POLY (P = 36, F = 36) | −5.15 | −5.17 | ≈ 0.10 % (0.05 %) |

So the division costs about 0.4 bit of ε in the CORDIC engine and nothing measurable in the polynomial engine. The divider width matters little: `F` = 32 gives −4.43 for CORDIC `tan`.

**Largest result.** The Payne-Hanek worst case (`0x6F79BE45`, odd `n`) gives `|tan|` ≈ 2²⁹·², well inside binary32. OF is never set (ISA spec §4.7).

## 3. Alternatives considered

| Alternative | Accuracy | Cost | Verdict |
|---|---|---|---|
| **CORDIC linear-mode division** (the CORDIC datapath in linear mode computes `y/x` with about `F` more iterations) | Similar: linear mode gives an absolute quotient error of 2⁻ᴺ after normalisation | Saves a divider only if there is none. There is one anyway (square root for `asin`/`acos`) | Rejected |
| **Direct tan polynomial** (polynomial engine): tan(π/2 · f) on [0, ½] | Sollya: degree 4 with 32 segments reaches 2⁻³³·², degree 3 needs 64 segments (2⁻³⁰·⁷) | +4.4 to 7.4 kbit ROM. Odd quadrants still need `−1/tan`, a division, so the divider stays and only even quadrants are faster | Rejected: half the inputs still divide, and the ROM is larger than `SIN` |
| **tan rotation without division**: a CORDIC that rotates to `y/x = tan θ` directly (hyperbolic or "tan-mode" variants) | Needs a division-like recurrence or a final scaling | No standard form that avoids the divide in fixed iterations | Not pursued |
| **Reciprocal by Newton-Raphson on the polynomial engine's multiplier** | 2 iterations from an 8-bit seed table give > 36 bits | Replaces the 37-cycle division by about 5 multiplies (≈ 5–7 cycles), but its truncation would have to be modelled and proved | Option for the polynomial engine if `tan`/`atan` latency matters (P1.10, P4.7) |

## 4. Latency

With a divider that produces 1 bit per cycle, the division (37 cycles) dominates `tan`: 73 cycles in the 1-iteration-per-cycle CORDIC configuration, 52 in the 1-multiplier polynomial configuration. At 2 bits per cycle (19 cycles) they drop to 55 and 34. The energy model ([energy_model.md](energy_model.md)) recommends `DIVSQRT_BITS_PER_CYCLE = 2` for both engines, because it shortens `tan`, `asin`, `acos` and (polynomial) `atan` at small cost.
