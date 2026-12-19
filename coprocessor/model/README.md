# coprocessor/model

Models of the `Xtrig` instructions: a correctly rounded golden reference in Python, and a bit-accurate C model of both engines (decision AD2) with a Python wrapper, plus the studies and sweeps of Phase 1.

| File | Task | Contents |
|---|---|---|
| [`fp32.py`](fp32.py) | P1.3 | binary32 format: classification, exact decoding, nextUp/nextDown, **correct rounding of an exact value** in all five modes with NX, UF (tininess after rounding) and OF, and `ulp()` as defined in [ISA spec §4.2.1](../../doc/xtrig_isa_spec.md#421-how-a-result-is-produced) |
| [`reference.py`](reference.py) | P1.3 | **Golden reference**: the correctly rounded result and flags of every operation, following ISA spec §4.3–§4.6 for special values. Also `true_value()` (the exact value v to any precision) and `edge_values()` (directed operands) |
| [`accuracy.py`](accuracy.py) | P1.3 | **Conformance checker**: judges any implementation's result and flags under ISA spec §4.2–§4.7, and measures its error in ulp. `Summary` aggregates a sweep |
| [`c/`](c/) | P1.4–P1.9 | **Bit-accurate C model**, one function per RTL unit ([cordic_model.md](../../doc/cordic_model.md), [poly_model.md](../../doc/poly_model.md)); the Payne-Hanek study `ph_study.c`; the MPFR-checked sweep `sweep.c` and `run_sweeps.sh` |
| [`xtrig_c.py`](xtrig_c.py) | P1.5, P1.8 | ctypes wrapper of the C model (builds the library on first use) |
| [`gen_tables.py`](gen_tables.py), [`gen_poly.py`](gen_poly.py) | P1.4, P1.5, P1.8 | Generate the constant tables (2/π, CORDIC angles and gains) and the polynomial coefficients (Sollya) into `c/*.h` |
| [`study_asin.py`](study_asin.py) | P1.6 | asin/acos method study for gate G1 ([asin_acos_method.md](../../doc/asin_acos_method.md)) |
| [`energy_model.py`](energy_model.py) | P1.10 | Early latency and energy model ([energy_model.md](../../doc/energy_model.md)) |
| [`vectors/`](vectors/) | P1.4 | Range-reduction worst cases, used as directed vectors |
| [`tests/`](tests/) | P1.3–P1.8 | pytest suite, run by `make model` and in CI |

## How the reference gets a correctly rounded result

Special cases come straight from the spec's tables. Every other result is transcendental (ISA spec §4.4), so it never lies exactly on a rounding boundary. The model computes it with mpmath at increasing precision until the value, together with a bound on mpmath's error, rounds the same way at both ends of its error interval (Ziv's strategy). Rounding is done by integer arithmetic on the exact value. Huge arguments of sin, cos and tan, and tiny or subnormal results, are handled without special treatment.

The reference shares no algorithm with the engines: no range reduction, CORDIC or polynomial of its own. A design mistake therefore cannot be repeated in the model that checks it ([architecture spec §10.1](../../doc/architecture_spec.md#101-models)).

The tests check the model against independent evidence: the spec's tables written out as literal vectors, the host C library on random arguments, large arguments reduced by a separate route with 1100 bits of π, and the relations that must hold between the rounding modes. Mutation checks (deliberately wrong rounding, tininess, special values or Ziv acceptance) each make the suite fail.

## Usage

```python
from fp32 import RoundingMode, Flags
from reference import Op, evaluate, true_value
from accuracy import check, Verdict

res = evaluate(Op.SIN, 0x3F800000, rm=RoundingMode.RNE)   # sin(1.0)
res.bits, res.flags, res.kind                             # 0x3F576AA4, Flags.NX, Kind.APPROX

chk = check(Op.ATAN2, y_bits, x_bits, RoundingMode.RUP, dut_bits, dut_flags, eps=Fraction(1, 16))
chk.verdict          # CORRECT, FAITHFUL, E1_WRONG_SIDE, E2_OVERSHOOT or FAIL
chk.ulp_error, chk.reason
```

`check` takes the engine's proven error bound `eps` (ISA spec §4.2.1; default 1/4, the most the guarantees allow), and optionally the small-argument thresholds `T_f` (2⁻¹² for every function, ISA spec §4.6) below which results must be correctly rounded.

From the command line:

```sh
.venv/bin/python coprocessor/model/reference.py sin 0x3F800000
.venv/bin/python coprocessor/model/reference.py atan2 1.0 -2.5 --rm rdn
```

The `tests/` and `tb/` folders can import these modules directly: [`pytest.ini`](../../pytest.ini) puts this folder on the Python path.

## Speed

About 20–50 µs per result (pure-Python mpmath), enough for directed and random vector sets of up to a few million. The exhaustive sweeps use the C model and an MPFR oracle instead (below).

## C model

```sh
make -C coprocessor/model/c lib      # coprocessor/build/model/libxtrig.so (make model does this)
make -C coprocessor/model/c tools    # + ph_study and sweep; needs MPFR and GMP (Homebrew mpfr, or libmpfr-dev)
make -C coprocessor/model/c tables   # regenerate the tables; needs Sollya (doc/setup.md)
```

```python
from xtrig_c import Model
from fp32 import RoundingMode
from reference import Op

cordic = Model("CORDIC")                         # default parameters: W=36, N=30, NV=32, F=36
poly = Model("POLY", poly_w=38)                  # any parameter can be overridden
bits, flags = cordic.eval(Op.SIN, 0x3F800000, 0, RoundingMode.RNE)
out = cordic.compute(Op.SIN, 0x3F800000)         # z before rounding, and the path taken
```

`sweep` compares the C model with MPFR (correctly rounded, recomputed at 320 bits near a rounding boundary) and classifies every result as ISA spec §4.2 does:

```sh
B=coprocessor/build/model
$B/sweep sin --range 40000000 41000000           # a range of bit patterns, both engines
$B/sweep atan2 --random 10000000 --mix 2         # random pairs; mix 1 biases exponent differences
$B/sweep cos --vectors coprocessor/model/vectors/rr_worst_cases.txt
$B/sweep tan --random 1000000 --cfg cordic,36,28,32,36,36   # another configuration (engine,W,N,NV,F,P)
coprocessor/model/c/run_sweeps.sh                # the full P1.9 sweeps (hours); reports in $B/sweeps/
```

The report gives, per configuration, the paths taken, ε (the largest `|z − v|` in ulp over engine results) with its argument and a histogram, and per rounding mode the largest error and the count of correct, faithful, E1, E2 and failing results. The exit status is 1 if anything fails.
