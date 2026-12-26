# fp_lib

Shared FP32 building blocks, used at source level by both the Zfinx FPU (`risc_v_core/rtl/fpu/`) and the trigonometric coprocessor (`coprocessor/`). Each user instantiates its own copies; no hardware is shared, so the energy of the FPU and the coprocessor can be measured separately. See [architecture spec §8](../doc/architecture_spec.md#8-shared-fp-primitives-fp_lib).

| Module | Function |
|---|---|
| `fp_pkg` | Types, classes, rounding-mode and flag encodings |
| `fp_unpack` | binary32 → sign, exponent, mantissa with hidden bit, class |
| `lzc` | Parameterised leading-zero count |
| `shift_right_sticky` | Right shift that ORs shifted-out bits into a sticky bit |
| `fp_round` | Round and pack per `rm`, with subnormal results and OF/UF/NX flags |
| [`mul_pipe`](rtl/mul_pipe.sv) | Pipelined multiplier for DSP inference; the only module allowed to use `*` on signals. Done early, in P2.3, for the core's multiplier (17 × 17 signed slices); tested by [`test_mul_pipe.py`](tb/test_mul_pipe.py) for three parameter sets |
| `fp_lib_top` | Lint and synthesis wrapper that instantiates every module. Until it exists, the Makefile lints and synthesises `mul_pipe` on its own (`TOPS`) |

- `rtl/`    – the modules above
- `tb/`     – cocotb tests against Python and SoftFloat-derived vectors
- `formal/` – SymbiYosys equivalence proofs against behavioural references

These modules are verified first, before the FPU or the coprocessor uses them.
