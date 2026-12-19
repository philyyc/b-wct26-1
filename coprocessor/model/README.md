# coprocessor/model

Python models of the `Xtrig` instructions. The C bit-accurate models of the two engines (P1.5, P1.8) will join them here, with a Python wrapper.

| File | Task | Contents |
|---|---|---|
| [`fp32.py`](fp32.py) | P1.3 | binary32 format: classification, exact decoding, nextUp/nextDown, **correct rounding of an exact value** in all five modes with NX, UF (tininess after rounding) and OF, and `ulp()` as defined in [ISA spec §4.2.1](../../doc/xtrig_isa_spec.md#421-how-a-result-is-produced) |
| [`reference.py`](reference.py) | P1.3 | **Golden reference**: the correctly rounded result and flags of every operation, following ISA spec §4.3–§4.6 for special values. Also `true_value()` (the exact value v to any precision) and `edge_values()` (directed operands) |
| [`accuracy.py`](accuracy.py) | P1.3 | **Conformance checker**: judges any implementation's result and flags under ISA spec §4.2–§4.7, and measures its error in ulp. `Summary` aggregates a sweep |
| [`tests/`](tests/) | P1.3 | pytest suite, run by `make model` and in CI |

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

`check` takes the engine's proven error bound `eps` (ISA spec §4.2.1; default 1/4, the most the guarantees allow), and, once P1.5 sets them, the small-argument thresholds `T_f` below which results must be correctly rounded.

From the command line:

```sh
.venv/bin/python coprocessor/model/reference.py sin 0x3F800000
.venv/bin/python coprocessor/model/reference.py atan2 1.0 -2.5 --rm rdn
```

The `tests/` and `tb/` folders can import these modules directly: [`pytest.ini`](../../pytest.ini) puts this folder on the Python path.

## Speed

About 20–50 µs per result (pure-Python mpmath), enough for directed and random vector sets of up to a few million. It is not meant for the exhaustive 2³² sweeps of P1.9. Those need a fast C oracle, with this model reserved for results near a rounding boundary.
