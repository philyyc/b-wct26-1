# sv_subset

The evidence behind the supported SystemVerilog subset in [coding_style.md](../../doc/coding_style.md#supported-subset) (task P0.3). Each file in [`cases/`](cases/) holds one construct, with a top module named after the file. [`run_compat.sh`](run_compat.sh) runs every case through four checks and prints a Markdown table:

| Column | Check |
|---|---|
| Verilator lint | `verilator --lint-only -Wall -Wno-DECLFILENAME` (formal cases also with `-DFORMAL`) |
| Yosys + slang | `read_slang`, then `synth` (`prep` for formal cases) and `check -assert` |
| sv2v | Conversion to Verilog-2005. Formal cases use `--exclude=Assert`, and fail if no assertion survives |
| sv2v → Yosys | Yosys's built-in reader on the sv2v output, then the same synthesis checks |

`DECLFILENAME` is turned off only here, because several case files deliberately hold more than one module or package. Project RTL is linted with it on.

```sh
make compat            # from the repository root; logs in sv_subset/build/
```

The script always exits 0, because some cases document constructs that are expected to fail (`c17_concurrent_sva`). Read the table, or the logs in `build/`.

Rerun the suite whenever a tool version changes, and update the table in coding_style.md if a result changes. To test another construct, add `cases/cNN_<name>.sv` with a top module of the same name. A case containing `` `ifdef FORMAL `` is treated as formal code.
