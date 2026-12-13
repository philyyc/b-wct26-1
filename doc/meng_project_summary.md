# Prior Work: MEng Project Summary

This is a summary of the original MEng project (University of Cambridge, 2026) that B-WCT26-1 remakes from scratch. It records what was built, how it was evaluated, and what was found, as a reference point for the new design.

## Aim and scope

The project designed and evaluated hardware support for trigonometric functions on a RISC-V processor through custom instructions, with **energy per operation** as the main optimisation target.

- **Functions:** `sin`, `cos`, `atan2`.
- **Processor:** an existing open-source RV32I core, used unmodified apart from attaching the coprocessor.
- **Operands:** IEEE-754 single precision, held in the integer registers because the core has no FPU. The coprocessor converts them to an internal fixed-point format.
- **Input domain:** finite operands inside the internal fixed-point range. NaN and infinity were outside the scope.
- **Target:** RTL design, simulation-based verification, and FPGA implementation and measurement.

## Design

### Algorithms

Two families of methods were implemented and compared.

- **CORDIC:** rotation mode for `sin`/`cos` and vectoring mode for `atan2`, using only shift-and-add arithmetic. It ran 40 iterations.
- **Polynomial approximation:** degree-4 Taylor polynomials with 5 coefficients per function, evaluated in two ways:
  - **Horner's method:** sequential, 1 multiply and 1 add per step, so fewer arithmetic units but more steps.
  - **Estrin's method:** a parallel tree, so more arithmetic units but fewer steps (⌊log₂N⌋+1).

The polynomial degree and the CORDIC iteration count were chosen with Python models. Both gave theoretical absolute errors of about 10⁻¹² to 10⁻¹⁴ for a representative input.

### Number format and arithmetic

- The datapath used an internal **Q3.34** fixed-point format: a sign bit, 3 integer bits and 34 fraction bits. The extra fraction bits absorb arithmetic error before the result is converted back to FP32.
- Fixed-point multiplication truncates the result.
- Reciprocals are approximated with one Newton–Raphson step after normalising the input to [1, 2).

### Range reduction and reconstruction

- **sin/cos:** Cody–Waite style reduction, X = N·π/2 + f with |f| ≤ π/4. The quadrant N selects sin or cos and the sign of the result.
- **atan2 (polynomial):** the operands are combined into a ratio of at most 1, using the reciprocal identity. It is then reduced further with arctan z = π/4 + arctan((z−1)/(z+1)), and the quadrant is restored afterwards.
- **atan2 (CORDIC):** both operands are scaled by the same power of two to prevent overflow, and no ratio is needed.

### Coprocessor variants

Every variant used valid/ready handshakes between stages, passed operation metadata down the datapath for reconstruction, and processed one instruction at a time without pipelining.

| Variant | Datapath |
|---|---|
| Sequential Horner | Pre-process → range reduction → segment select → coefficient fetch (one coefficient per access) → Horner → reconstruct |
| Batched Horner | As above, but all coefficients are fetched in parallel from one memory instance per coefficient |
| Sequential Estrin | Sequential fetch → Estrin evaluation |
| Batched Estrin | Parallel fetch → three-step Estrin evaluation |
| CORDIC | Pre-process → range reduction → iterative CORDIC → reconstruct |

The segment-selection stage was built to support piecewise approximation with several coefficient sets per function. It was used with one segment per function.

### ISA extension and integration

- **Encoding:** R-type on the `custom-0` opcode (`0001011`), with `funct7 = 0`. The operation is one-hot in `funct3`: `001` sin, `010` cos, `100` atan2. `rs2` is used by `atan2` only.
- **Core selection:** four open-source cores were evaluated.

  | Core | LUTs (Vivado) | DSPs | Pipeline | Coprocessor interface |
  |---|---|---|---|---|
  | PicoRV32 | 2310 | 0 | Not pipelined | PCPI |
  | CV32E20 | 3545 | 1 | 2-stage | – |
  | CV32E40X | 4198 | 3 | 4-stage | XIF |
  | CV32E40P | 4398 | 5 | 4-stage | – |

  **CV32E40X** was selected for its moderate size, its 4-stage pipeline and its eXtension Interface (XIF). A wrapper adapts the coprocessor's generic ports to the XIF issue, commit and result interfaces.
- **Hazards:** there is no forwarding path from the coprocessor. Dependent instructions were therefore scheduled in the benchmark programs so that no instruction read a result before it was ready.

## Verification

Verification used Verilator and cocotb, driven by functional coverage, at three levels:
- **Module level:** reset, handshake, back-pressure and functional checks against Python models with cycle behaviour.
- **Top level:** numerical accuracy against Python's `math` library, kept independent of the RTL design.
- **Integration level:** processor, coprocessor and memories together.

The tests combined:
- directed tests
- constrained-random tests (legal operand ranges, one request in flight)
- targeted-random tests (sparse or packed bit patterns, edge values)

Coverage used cocotb-coverage cover points and custom coverage classes. These tracked the operation mix, operand sign, distance to the range edges, angles near multiples of π/2 and π/4, `atan2` quadrants and axes, and buckets of |y/x|. Coverage gaps were closed with biased random tests. Debugging used VCD waveforms in GTKWave.

## FPGA implementation and measurement

- **Platform:** Digilent Arty A7-100T (XC7A100T), AMD Vivado.
- **Programs:** loaded into instruction BRAM with `$readmemh`. A memory-mapped LED was the visible output.
- **On-hardware checks:** the Vivado Integrated Logic Analyzer (ILA) confirmed correct execution and the latency measured in simulation.
- **Benchmarks:** four programs with identical instruction mixes. Each one either did or did not issue the trigonometric instructions (with neutral R-type substitutes otherwise), and either did or did not toggle the LED (with a dummy store otherwise).
- **Metrics:**
  - **Fmax:** found by sweeping the clock constraint until the design both met timing and ran correctly on the board.
  - **Throughput:** the LED blink period, measured with a PC oscilloscope.
  - **Power:** board-level, at the 12 V input from a programmable DC supply, averaged over 10 samples.
  - **Energy:** effective energy per trigonometric instruction = P_D·t_trig,eff − P_B·t_baseline,eff.

## Results

### Accuracy (constrained-random, 10,000 cases)

| Function | Polynomial (all four variants identical) | CORDIC | Tolerance used |
|---|---|---|---|
| sin | max ≈ 3.2 × 10⁻⁷ | lower than polynomial | 10⁻⁶ |
| cos | max ≈ 3.8 × 10⁻⁷ | lower than polynomial | 10⁻⁶ |
| atan2 | one outlier ≈ 0.10, typically < 8 × 10⁻³ | max ≈ 8 × 10⁻⁴ | 10⁻² |

The polynomial `atan2` outlier appeared in all four polynomial variants, which points to the shared reciprocal and range-reduction logic.

### Performance, area, power and energy

| Design | Latency (cycles) | Fmax (MHz) | LUTs | Registers | BRAM36 | DSPs | Board power, program D (W) | Effective energy per op (nJ) |
|---|---|---|---|---|---|---|---|---|
| Sequential Horner | 26 | 9.5 | 5036 | 670 | 5 | 56 | 1.02 ± 0.12 | 241 ± 75 |
| Batched Horner | 17 | 9.5 | 5046 | 836 | 24 | 56 | 1.07 ± 0.12 | 157 ± 61 |
| Sequential Estrin | 25 | 9.5 | 6502 | 823 | 5 | 92 | 1.03 ± 0.12 | 233 ± 73 |
| **Batched Estrin** | **16** | 9.5 | 5741 | 991 | 24 | 72 | 1.07 ± 0.12 | **134 ± 59** |
| CORDIC | 47 | **35.0** | **2163** | 685 | **0** | **8** | **1.00 ± 0.12** | 451 ± 104 |

Resource figures are for the coprocessor alone. Latency and energy were measured with every design clocked at 9.5 MHz.

### Findings

- **Batched Estrin used the least energy per operation.** At board level, energy was dominated by execution time: static power is about 1 W, and the designs differed by less than 0.07 W. Shorter latency therefore meant less energy per operation.
- **CORDIC was the smallest, most accurate and fastest-clocking design**, with the lowest power. Its 47-cycle latency made it the least energy-efficient under this method.
- **All polynomial variants shared a 9.5 MHz Fmax.** That points to a shared critical path, most likely the multiply- and reciprocal-heavy range reduction, rather than the evaluation scheme.
- **Batched fetch cut latency by 9 cycles compared with sequential fetch.** Estrin saved 1 more cycle over Horner at degree 4, and the gap grows with degree (O(log N) vs O(N)).

## Limitations and future work identified

- **Accuracy:** round instead of truncating, use more Newton–Raphson steps or a hardware divider, use higher-degree or segmented polynomials, and define explicit accuracy targets.
- **IEEE-754:** support special values and the full input range.
- **Integration:** forward or interlock on coprocessor results so that programs need no manual scheduling, and pipeline the coprocessor.
- **Measurement:** isolate coprocessor power with power simulation, and compare against a baseline that stalls the core like the real coprocessor does (a dummy with matched latency).
- **Scalability:** study higher polynomial degrees, other CORDIC iteration counts, other fixed-point formats and more realistic workloads.

The design decisions, verification plan and evaluation method of [B-WCT26-1](execution_plan.md) build directly on these findings.
