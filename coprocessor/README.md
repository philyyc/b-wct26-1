# coprocessor

Trigonometric coprocessor implementing the custom `Xtrig` instructions on FP32 (Zfinx) operands.

- `rtl/common/` – front end (special values), sequencer, Payne-Hanek range reduction, fixed-point div/sqrt helper, back end; built on the primitives in [`fp_lib/`](../fp_lib/)
- `rtl/cordic/` – iterative CORDIC engine (`CORDIC_ITERS_PER_CYCLE` configurable)
- `rtl/poly/`   – batched Estrin polynomial engine with a packed wide-word coefficient ROM (`POLY_NUM_MULT` configurable)
- `model/`      – Python golden reference (mpmath), and C bit-accurate models of both engines with a Python wrapper
- `tb/`         – cocotb + Verilator tests against the models
- `formal/`     – SymbiYosys properties (handshake protocol, special-value handling)

The engine is selected at elaboration time with the `TRIG_IMPL` parameter (`"CORDIC"` / `"POLY"`). The two engines are equal candidates; measured energy per operation decides between them.
