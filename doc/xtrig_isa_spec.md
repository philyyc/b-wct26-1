# Xtrig ISA Extension Specification

**Version:** 0.92 (draft for review; frozen at Gate G2)
**Task:** P1.1 of the [execution plan](execution_plan.md)
**Related:** [architecture_spec.md](architecture_spec.md) (how the core and coprocessor implement it), [coprocessor_interface.md](coprocessor_interface.md) (P1.2)

This document defines the architecturally visible behaviour of `Xtrig`, a non-standard RISC-V extension that computes single-precision trigonometric functions on values held in the integer registers. It specifies what software can observe. It does not specify how the result is computed, except where an accuracy guarantee depends on it.

The key words **must**, **must not** and **may** are used in their usual specification sense.

---

## 1. Overview

| Property | Value |
|---|---|
| Extension name | `Xtrig` (non-standard, following the `X<name>` convention) |
| Depends on | `Zfinx` (FP32 values in `x` registers, `fcsr`), therefore `Zicsr` |
| XLEN | 32 |
| Opcode | `custom-0` (`0001011`, `0x0B`) |
| Format | R-type |
| Operand format | IEEE 754-2019 binary32, held in `x` registers as with `Zfinx` |
| Architectural state added | None. `Xtrig` reads `fcsr.frm` and accrues into `fcsr.fflags` |
| Exceptions raised | Illegal instruction only. Floating-point exceptions set flags and never trap, as in the F extension |
| `misa` | Bit 23 (`X`, non-standard extensions present) reads 1 when `Xtrig` is implemented |

`Xtrig` follows the F-extension conventions wherever one exists, so that a reader who knows `fsqrt.s` and `fdiv.s` can predict its behaviour.

## 2. Encoding

```
 31        25 24    20 19    15 14  12 11     7 6         0
┌────────────┬────────┬────────┬──────┬────────┬───────────┐
│   funct7   │  rs2   │  rs1   │  rm  │   rd   │  0001011  │   custom-0, R-type
└────────────┴────────┴────────┴──────┴────────┴───────────┘
```

| `funct7` | Mnemonic | Operation | Sources | `rs2` field |
|---|---|---|---|---|
| `0000000` | `trig.sin` | sin(rs1) | rs1 | must be `00000` |
| `0000001` | `trig.cos` | cos(rs1) | rs1 | must be `00000` |
| `0000010` | `trig.tan` | tan(rs1) | rs1 | must be `00000` |
| `0000011` | — | **reserved** (backlog: `trig.sincos`) | — | — |
| `0000100` | `trig.atan` | atan(rs1) | rs1 | must be `00000` |
| `0000101` | `trig.atan2` | atan2(y = rs1, x = rs2) | rs1, rs2 | any register |
| `0000110` | `trig.asin` | asin(rs1) | rs1 | must be `00000` |
| `0000111` | `trig.acos` | acos(rs1) | rs1 | must be `00000` |
| all others | — | **reserved** | — | — |

`funct7[2]` separates the forward functions (0) from the inverse functions (1). All angles are in radians.

### 2.1 Rounding mode field

`funct3` holds the rounding mode `rm`, encoded as in the F extension:

| `rm` | Mnemonic | Meaning |
|---|---|---|
| `000` | RNE | Round to nearest, ties to even |
| `001` | RTZ | Round towards zero |
| `010` | RDN | Round down (towards −∞) |
| `011` | RUP | Round up (towards +∞) |
| `100` | RMM | Round to nearest, ties to max magnitude |
| `101`, `110` | — | Reserved: illegal instruction |
| `111` | DYN | Use `fcsr.frm`. Illegal instruction if `frm` holds `101`, `110` or `111` when the instruction executes |

How `rm` affects the result is defined in [§4.2](#42-rounding).

### 2.2 Assembly syntax

```
trig.sin   rd, rs1[, rm]          # rm defaults to dyn, as for fsqrt.s
trig.atan2 rd, rs1, rs2[, rm]     # rd = atan2(y = rs1, x = rs2)
```

The GNU assembler has no `Xtrig` mnemonics (they are in the backlog). Software uses the `.insn` directive, wrapped in `software/include/xtrig.h` (P5.3):

```c
static inline float xtrig_sin(float x) {
    float y;
    __asm__ volatile (".insn r 0x0B, 7, 0x00, %0, %1, x0" : "=r"(y) : "r"(x));
    return y;   /* rm = 7 (DYN) */
}
```

`volatile` is required because the instruction updates `fflags`.

## 3. Illegal-instruction conditions

An `Xtrig` encoding raises an **illegal-instruction exception** (`mcause` = 2, `mtval` = the instruction bits) and has no other effect if any of the following holds:

| # | Condition |
|---|---|
| I1 | `funct7` is reserved (§2) |
| I2 | `funct7` selects an operation that this implementation does not provide (see below) |
| I3 | A unary operation (everything except `trig.atan2`) has a non-zero `rs2` field |
| I4 | `rm` is `101` or `110` |
| I5 | `rm` is `111` (DYN) and `fcsr.frm` is `101`, `110` or `111` |

**I2** makes partial implementations well defined. An implementation states which operations it provides (the parameter `XTRIG_OP_MASK` in the RTL, [architecture_spec.md §7.2](architecture_spec.md#72-parameters)). A build without the coprocessor (`TRIG_IMPL = "NONE"`) provides none, so every `Xtrig` instruction traps. A trap handler can then emulate the instruction in software. This is how software built for `Xtrig` runs on the `libm` baseline configuration, and it lets a reduced coprocessor drop an operation (for example after Gate G1) without changing software.

The `rd` field is never a cause of an illegal instruction. `rd = x0` is legal: the operation executes, the result is discarded, and `fflags` is still updated, as for F-extension instructions.

## 4. Semantics

### 4.1 Operation

For every legal `Xtrig` instruction:

```
y      = x[rs1]                      # read as binary32
x2     = x[rs2]                      # trig.atan2 only
r_mode = (rm == DYN) ? fcsr.frm : rm
(res, flags) = OP(y [, x2], r_mode)  # §4.2–§4.5
if rd != 0: x[rd] = res
fcsr.fflags |= flags                 # accrued; never cleared by Xtrig
```

The instruction is atomic with respect to traps and interrupts. It either completes, writing `rd` and accruing `fflags`, or has no architectural effect. An implementation may abandon an operation in flight to take an interrupt and restart it afterwards.

### 4.2 Rounding and accuracy

#### 4.2.1 How a result is produced

`Xtrig` results are **not** guaranteed to be correctly rounded (assumption A6 of the plan). Each operation computes an internal approximation `z` of the exact value `v`, with a proven error bound

```
|z − v| ≤ ε · ulp(v)
```

and then rounds `z` to binary32 using `r_mode`:

```
res = round_{r_mode}(z)
```

`ulp(v)` is `2^(max(⌊log₂|v|⌋, −126) − 23)`, the spacing of binary32 values at `|v|`. `ε` comes from the error analysis of each engine (P1.5, P1.8) and is recorded in §6. The design target is **ε ≤ 2⁻⁴**. The guarantees below need **ε ≤ 1/4**.

#### 4.2.2 Guarantees

| Rounding mode | Guarantee |
|---|---|
| RNE, RMM (the default is RNE) | **Faithful, with no exceptions**: `res` is `v` itself if `v` is representable, otherwise one of the two binary32 values that bracket `v`. The error is < 1 ulp. This meets the accuracy requirement D10 |
| RTZ, RDN, RUP | **Correctly rounded**, **except** in cases E1 and E2 below. (In a directed mode, correctly rounded is the same as faithful and on the side of `v` that the mode asks for.) |

Results are **correctly rounded** in every mode in these cases:

1. **Exact results** (§4.4), for example `sin(±0) = ±0` and `cos(±0) = 1`.
2. **Constant results** of special cases: ±π, ±π/2, ±π/4, ±3π/4 (§4.5). Each is the correctly rounded value of the constant under `r_mode`.
3. **Small-argument results**, where `|x|` is below a per-function threshold `T_f` (§4.6). The result there is `x` or a neighbour of `x`.

#### 4.2.3 Known exceptions in the directed modes

These exceptions follow from rounding an approximation rather than the exact value. They are part of the specification, not defects. They occur **only in the directed modes RTZ, RDN and RUP**, and only when a binary32 value `f` lies between `v` and `z` (`f ≠ v`; `f` may equal `z`). That requires `v` to be within ε ulp of `f`. In a directed mode every other result is correctly rounded, because the rounding boundaries of a directed mode are the binary32 values themselves: if none lies between `v` and `z`, both round to the same value.

There are two cases, depending on which side of `f` the value `v` lies:

| # | Case | Example (RUP) | Effect | Bound |
|---|---|---|---|---|
| E1 | **Wrong side.** `v` lies beyond `f` in the mode's direction, and the mode rounds `z` to `f` | `f < v`, `z ≤ f`: `res = f`, below `v` | `res` is on the wrong side of `v` for the mode, but is one of the two values bracketing `v`, so it is still faithful | error ≤ ε · ulp(v) |
| E2 | **Overshoot.** `f` is the correctly rounded result of `v`, and `z` lies strictly beyond `f`, so the mode steps one value further | `v < f < z`: `res = nextUp(f)` | `res` is on the correct side of `v` but is not one of the two values bracketing `v` | error < (1 + ε) · ulp(v). If the step crosses a power of two away from zero (`f` = 2ᵏ under RUP on a positive result, or RDN on a negative one), `res` lands in the binade with twice the spacing and the error is < (2 + ε) · ulp(v), which is < (1 + ε/2) · ulp(res) |

RTZ behaves as RDN on positive results and as RUP on negative ones. E2 is the only case in which the error can exceed 1 ulp.

**Expected frequency.** A result can be affected only if `v` lies within `|z − v|` of a binary32 value. So at most about ε of directed-mode results can be affected (≈ 6 % at ε = 2⁻⁴). The real rate is lower, because the typical error is well below the bound. Each extra internal bit halves it. The P1.9 sweeps measure the E1 and E2 rate per function and mode and record it in §6. If the rate is too high, ε is reduced by widening the internal datapath; the specification does not change.

**Why not remove E1 and E2.** That would need either correct rounding, or a one-sided bound (knowing which side of `v` the value `z` lies on), for every function. Both cost much more internal precision and logic than the directed modes are worth for this project. Standard C `libm` implementations do not guarantee correct directed rounding of trigonometric functions either.

#### 4.2.4 Cases whose bound is still to be proven

For the following, the Phase 1 analysis has not yet shown that `|z − v| ≤ ε · ulp(v)` holds. If it does not, the case is added to §4.2.3 as an exception (E3, …) with its measured bound, or the case is changed to meet it. It is never left undocumented.

| # | Region | Why it is hard | Settled by |
|---|---|---|---|
| R1 | `sin`, `cos`, `tan` of large arguments whose reduced argument is close to a multiple of π/2 | Cancellation in range reduction. Relative accuracy needs enough bits of 2/π beyond the worst case | P1.4 (worst-case inputs, number of 2/π bits) |
| R2 | `tan` near odd multiples of π/2 | `cos` is small, so its relative error is amplified by the division | P1.7 |
| R3 | `asin`, `acos` near ±1 | `1 − x²` cancels. Handled by √((1−x)(1+x)), method chosen at G1 | P1.6, G1 |
| R4 | `atan2` with very different exponents, or a tiny or subnormal result | The quotient y/x and the reconstruction near ±π and ±π/2 | P1.5, P1.8 |
| R5 | Polynomial segment boundaries | The approximation error is largest at segment ends | P1.8 |
| R6 | Arguments just above `T_f` | Where the small-argument path ends and the engine takes over | P1.5 |

**Evidence differs by function.** The single-argument functions are swept exhaustively over all 2³² inputs and every rounding mode (P1.9), so their bound and E1/E2 rate are measured completely. `atan2` has 2⁶⁴ input pairs. Its bound rests on the error analysis plus large random and edge-case sets, so its §6 entry is a proof plus sampled evidence, not an exhaustive check.

### 4.3 NaNs

- If any source operand is a NaN, the result is the **canonical NaN** `0x7FC00000`, as in the F extension. NaN payloads are not propagated.
- NV is set if any source operand is a **signalling** NaN. A quiet NaN sets no flag.
- An invalid operation (§4.5) also returns the canonical NaN and sets NV.

### 4.4 Exactness and the inexact flag

Every finite non-zero result of these functions at a binary32 argument is transcendental, so it is never exactly representable. The only exact results are:

| Exact case | Result |
|---|---|
| `sin(±0)`, `tan(±0)`, `atan(±0)`, `asin(±0)` | ±0, same sign as the input |
| `cos(±0)` | +1.0 |
| `acos(+1)` | +0 |
| `atan2(±0, x)` for x = +0, positive finite or +∞; `atan2(finite y ≠ 0, +∞)` | ±0, sign of `y` |

This follows from the Lindemann–Weierstrass theorem: for algebraic `a ≠ 0`, sin a, cos a and tan a are transcendental. The same holds for asin a, acos a (a ≠ 1) and atan a, and for every multiple of π. A binary32 value is rational, so it is algebraic.

**Therefore NX is fully determined:** NX = 1 if and only if the result is a number that is not in the table above. NX = 0 for every NaN result and every exact result. This rule is simple enough to check formally ([architecture_spec.md §10.2](architecture_spec.md#102-unit-level-formal-symbiyosys)).

`atan2(finite y, +∞)` is ±0 by definition (the limit), not a rounded approximation, so it is treated as exact.

### 4.5 Special values

The flag columns list only NV and NX. UF is covered in §4.6. OF and DZ are never set by `Xtrig` (§4.7).

**sin, cos, tan**

| Input | `sin` | `cos` | `tan` | Flags |
|---|---|---|---|---|
| ±0 | ±0 | +1.0 | ±0 | — |
| ±∞ | NaN | NaN | NaN | NV |
| NaN | NaN | NaN | NaN | NV if sNaN |
| subnormal / tiny | §4.6 | 1.0 rounded per `r_mode` | §4.6 | NX (UF, §4.6) |
| other finite | approximation | approximation | approximation | NX |

The input range is the full binary32 range up to `±0x7F7FFFFF`. Range reduction must be correct for every finite input (D11).

**atan, asin, acos**

| Input | `atan` | `asin` | `acos` | Flags |
|---|---|---|---|---|
| ±0 | ±0 | ±0 | +π/2 | `acos`: NX. Others: — |
| +1 | +π/4 | +π/2 | +0 | `acos`: —. Others: NX |
| −1 | −π/4 | −π/2 | +π | NX |
| \|x\| > 1, finite | approximation | NaN | NaN | `atan`: NX. `asin`, `acos`: NV |
| ±∞ | ±π/2 | NaN | NaN | `atan`: NX. `asin`, `acos`: NV |
| NaN | NaN | NaN | NaN | NV if sNaN |

**atan2(y, x)**

This follows IEEE 754-2019 §9.2.1 and C17 Annex F.9.1.4. Here `y > 0` means positive and finite, and the signs of y-dependent results are taken from `y`.

| y \ x | −∞ | x < 0 | −0 | +0 | x > 0 | +∞ |
|---|---|---|---|---|---|---|
| ±∞ | ±3π/4 | ±π/2 | ±π/2 | ±π/2 | ±π/2 | ±π/4 |
| y > 0 (±) | ±π | approx. | ±π/2 | ±π/2 | approx. | ±0 |
| ±0 | ±π | ±π | ±π | ±0 | ±0 | ±0 |

- Any NaN operand gives NaN (NV if either operand is a signalling NaN).
- `atan2` never sets NV on non-NaN operands, and never sets DZ. `atan2(±0, ±0)` is defined above.
- NX follows §4.4: every result that is not ±0 or NaN sets NX.

**Constant results** are correctly rounded under `r_mode`. For a positive constant:

| Constant | Rounded down (RTZ, RDN) | Rounded up (RUP); also RNE and RMM |
|---|---|---|
| π | `0x40490FDA` | `0x40490FDB` |
| π/2 | `0x3FC90FDA` | `0x3FC90FDB` |
| π/4 | `0x3F490FDA` | `0x3F490FDB` |
| 3π/4 | `0x4016CBE3` | `0x4016CBE4` |

A negative constant is the negation of the positive constant rounded with the opposite direction: RDN rounds −π to `−0x40490FDB` (sign bit set), and RUP rounds it to `−0x40490FDA`. RTZ, RNE and RMM are symmetric.

### 4.6 Subnormals, small arguments and underflow

- **Subnormal inputs** are fully supported and take their exact values. Nothing is flushed to zero.
- **Subnormal results** are produced (gradual underflow). Nothing is flushed to zero.
- **Tininess is detected after rounding**, as in RISC-V F: a result is *tiny* if its magnitude, rounded to 24 bits of precision with an unbounded exponent, is below 2⁻¹²⁶.
- **UF is set if and only if the result is tiny and NX is set.**

Only the following can produce tiny results:

| Operation | When | Result |
|---|---|---|
| `sin`, `tan`, `atan`, `asin` | `\|x\|` tiny | `x`, or the neighbour of `x` towards zero (`sin`, `atan`) or away from zero (`tan`, `asin`), as `r_mode` requires. Correctly rounded |
| `atan2` | `\|y/x\|` tiny, x > 0 | approximately `y/x`, rounded as in §4.2 |

`cos`, `acos`, and `atan2` with x < 0 have results bounded away from zero, so they never underflow. For `cos` the smallest magnitude at a binary32 argument is about the minimum distance d from §4.7, many binades above 2⁻¹²⁶. The P1.9 sweeps confirm it.

**Small-argument rule.** For `|x|` below a per-function threshold `T_f` (set in P1.5 so that the next term of the Taylor series is below half an ulp), these functions return `x` rounded in the direction of the first neglected term:

| Function | Sign of `f(x) − x` for `x > 0` | RNE / RMM | RTZ | RDN | RUP |
|---|---|---|---|---|---|
| `sin`, `atan` | negative | `x` | nextDown(`x`) | nextDown(`x`) | `x` |
| `tan`, `asin` | positive | `x` | `x` | `x` | nextUp(`x`) |

For `x < 0` the table applies to `|x|` with RDN and RUP exchanged. NX is always set, and UF is set when the result is tiny.

### 4.7 Flag summary

| Flag | Set by `Xtrig` when |
|---|---|
| NV (invalid) | Any operand is a signalling NaN. `sin`, `cos` or `tan` of ±∞. `asin` or `acos` of `\|x\|` > 1 (including ±∞) |
| DZ (divide by zero) | Never |
| OF (overflow) | Never. \|sin\|, \|cos\| ≤ 1 and the inverse functions are bounded by π. \|tan(x)\| ≈ 1/d, where d is the distance from x to the nearest odd multiple of π/2. Over all binary32 arguments d is of order 2⁻³⁰ or more, so \|tan\| stays many binades below the overflow threshold 2¹²⁸. P1.4 gives the exact minimum of d, and the P1.9 sweep confirms the maximum \|tan\| |
| UF (underflow) | The result is tiny and inexact (§4.6) |
| NX (inexact) | The result is a number other than the exact cases of §4.4 |

## 5. Interaction with the rest of the ISA

- **`Zfinx` rules apply.** `Xtrig` operands are binary32 bit patterns in `x` registers. No NaN-boxing applies on RV32.
- **`fcsr`.** `Xtrig` reads `frm` (only when `rm` = DYN) and accrues `fflags`. It never writes `frm`. A `csrr fflags` that follows an `Xtrig` instruction in program order sees that instruction's flags.
- **`mstatus.FS`** is hardwired to 0 under `Zfinx`. `Xtrig` does not depend on it and adds no `mstatus.XS` state, because it has no state of its own.
- **Ordering.** `Xtrig` instructions execute in program order with every other instruction. A dependent instruction sees the result without software scheduling; the hardware interlocks.
- **Interrupts and traps.** An `Xtrig` instruction in flight may be abandoned and later re-executed (§4.1). Because it has no side effects other than `rd` and `fflags`, which are written only on completion, re-execution is not visible.
- **Debug and privilege.** The core is M-mode only. `Xtrig` is available in M-mode. No `Xtrig` enable bit is defined.

## 6. Accuracy summary (filled in during Phase 1)

| Function | Domain swept | Engine | ε (proven, ulp) | Max error RNE/RMM (ulp) | Max error directed (ulp) | E1/E2 rate per directed mode | Exceptions added (E3, …) | Source |
|---|---|---|---|---|---|---|---|---|
| sin, cos, tan | all 2³² inputs, 5 modes | CORDIC / POLY | TBD | TBD (< 1 required) | TBD | TBD | none yet | P1.9 |
| atan, asin, acos | all 2³² inputs, 5 modes | CORDIC / POLY | TBD | TBD (< 1 required) | TBD | TBD | none yet | P1.9 |
| atan2 | edge sets + random, 5 modes | CORDIC / POLY | TBD | TBD (< 1 required) | TBD | TBD (sampled) | none yet | P1.9 |

## 7. Conformance checks

An implementation conforms to `Xtrig` if, for every input and rounding mode, the bit-accurate model's result and flags satisfy §4, and the hardware matches the bit-accurate model exactly. The checks and their sources:

| Section | Checked by |
|---|---|
| §3 illegal-instruction cases I1–I5 | Core decoder unit tests; riscv-formal-style check that only legal encodings reach the coprocessor; a directed C test with a trap handler |
| §4.2 accuracy | Exhaustive model sweeps against mpmath (P1.9), which check faithfulness in RNE/RMM and classify every directed-mode miss as E1 or E2 (any other miss fails); RTL ≡ model, bit for bit (P4.5) |
| §4.3–§4.5 NaNs, special values, flags | A directed vector table generated from this document; formal proof on the coprocessor front end (P4.6) |
| §4.6 small arguments and UF | Targeted vectors at and around each `T_f` and the subnormal boundary |
| §5 ordering, `fflags` visibility | Core tests and lock-step co-simulation against Spike with the `Xtrig` extension (P5.4) |

## 8. Revision history

| Version | Date | Change |
|---|---|---|
| 0.9 | 2026-12-13 | First draft for review (P1.1) |
| 0.91 | 2026-12-13 | §4.2 split into guarantees, known exceptions E1/E2 and open cases R1–R6 (decision AD3) |
| 0.92 | 2026-12-19 | §4.2.2–§4.2.3: E1 (wrong side, still faithful) and E2 (overshoot by one value) restated precisely, as the golden reference checker (P1.3) implements them. Directed modes are correctly rounded outside E1 and E2 |
