# Toolchain setup

This page records how the B-WCT26-1 development toolchain is installed on macOS (Apple Silicon). It covers what is installed, where, from which source, and how to check it works. It is task P0.1 of the [execution plan](execution_plan.md).

Reference machine: MacBook with Apple Silicon (arm64), macOS 26.6, Xcode installed. Installed on 2026-12-13.

**Status of P0.1:** complete on 2026-12-13, with one planned tool deferred. Every tool in the plan is installed and checked except **Sail**, which was deferred (see "Not installed yet"). RISCOF can use Spike as its reference model until Sail is added (RISCOF is configured in task P2.8). CI installs a subset of these tools on Linux; see [build_system.md](build_system.md#ci).

## Summary

| Tool | Version | Location | Source | Method |
|---|---|---|---|---|
| Homebrew | 7.0.21 | `/opt/homebrew` | [brew.sh](https://brew.sh) | Official install script |
| OSS CAD Suite (Yosys, yosys-slang, SymbiYosys, Verilator, solvers, …) | 2026-12-13 | `~/tools/oss-cad-suite-20261213/` | [YosysHQ/oss-cad-suite-build](https://github.com/YosysHQ/oss-cad-suite-build/releases) | Prebuilt `darwin-arm64` tarball |
| sv2v | 0.0.13 | `~/tools/sv2v-0.0.13/` | [zachjs/sv2v](https://github.com/zachjs/sv2v/releases) | Prebuilt macOS binary (x86_64, runs under Rosetta 2) |
| RISC-V GCC (binutils, GCC, newlib; GDB see known issues) | riscv-gnu-toolchain `2026.12.08` | `~/tools/riscv-gcc-2026.12.08/` | [riscv-collab/riscv-gnu-toolchain](https://github.com/riscv-collab/riscv-gnu-toolchain) | Built from source |
| Spike | 1.1.1-dev, commit `6e069e9` | `~/tools/spike-6e069e9/` | [riscv-software-src/riscv-isa-sim](https://github.com/riscv-software-src/riscv-isa-sim) | Built from source |
| Sollya | 8.0 | `~/tools/sollya-8.0/` | [sollya.org](https://www.sollya.org/) | Built from the release tarball |
| Berkeley SoftFloat | 3e, commit `7ba7965`, RISC-V specialization | `~/tools/softfloat-3e-riscv/` | [ucb-bar/berkeley-softfloat-3](https://github.com/ucb-bar/berkeley-softfloat-3) | Built from source |
| Python | 3.12.16 | `/opt/homebrew/opt/python@3.12` | Homebrew | `brew install python@3.12` |
| cocotb, mpmath, numpy, RISCOF | see [Python environment](#python-environment) | `<repo>/.venv/` | PyPI | `pip install` into a virtual environment |

Not installed yet:

- **Sail.** Deferred because it is the hardest tool to build on macOS. RISCOF can use Spike as its reference model until Sail is needed.
- **Berkeley TestFloat.** Needed in Phase 3. It builds the same way as SoftFloat.
- **AMD Vivado.** It does not run on macOS. It needs an x86 Linux or Windows machine and is not needed until Gate G5.

## Layout

All tools except Homebrew and the Python environment are installed without `sudo` under `~/tools`, one folder per tool, with the version in the folder name:

```
~/tools/
├── env.sh                        # puts every tool on PATH; sourced from ~/.zprofile
├── oss-cad-suite-20261213/
├── sv2v-0.0.13/bin/sv2v
├── riscv-gcc-2026.12.08/
├── spike-6e069e9/
├── sollya-8.0/
├── softfloat-3e-riscv/{include,lib}
├── src/                          # source checkouts used for the builds
├── build/                        # out-of-tree build folders (can be deleted)
└── downloads/                    # release archives as downloaded
```

To remove or replace a tool, delete its folder and update `env.sh`. Nothing is installed into `/usr/local` or other system folders.

## Shell environment

`~/tools/env.sh` sets these variables and adds every tool's `bin/` to `PATH`:

| Variable | Value |
|---|---|
| `RISCV` | `~/tools/riscv-gcc-2026.12.08` |
| `SPIKE_HOME` | `~/tools/spike-6e069e9` |
| `SOLLYA_HOME` | `~/tools/sollya-8.0` |
| `SOFTFLOAT_HOME` | `~/tools/softfloat-3e-riscv` |
| `OSS_CAD_SUITE` | `~/tools/oss-cad-suite-20261213` |

It is loaded by one line at the end of `~/.zprofile`, after the Homebrew line:

```sh
[ -f "$HOME/tools/env.sh" ] && source "$HOME/tools/env.sh"  # B-WCT26-1 toolchain
```

OSS CAD Suite also ships an `environment` script that changes the prompt and many variables. It is not used. Adding its `bin/` to `PATH` is enough, and none of its commands override a system or Homebrew command.

## Installation steps

The steps below reproduce the installation. `-j` values assume a 10-core machine.

### 1. Homebrew and build dependencies

Install Homebrew with the script from [brew.sh](https://brew.sh). It asks for an administrator password. Then run the two "Next steps" commands it prints, which add `brew shellenv` to `~/.zprofile`.

```sh
brew install gawk gnu-sed make gmp mpfr libmpc isl zlib expat texinfo flock libslirp \
             dtc mpfi fplll libxml2 python@3.12
```

| Package | Needed by |
|---|---|
| `gawk gnu-sed make gmp mpfr libmpc isl zlib expat texinfo flock libslirp` | RISC-V GCC (`make` provides GNU make 4 as `gmake`) |
| `dtc` | Spike |
| `gmp mpfr mpfi fplll libxml2` | Sollya; `gmp` and `mpfr` also build the C model's sweep program (`make -C coprocessor/model/c tools`) |
| `python@3.12` | Python virtual environment |

### 2. OSS CAD Suite

```sh
cd ~/tools/downloads
curl -fLO https://github.com/YosysHQ/oss-cad-suite-build/releases/download/2026-12-13/oss-cad-suite-darwin-arm64-20261213.tgz
xattr -d com.apple.quarantine oss-cad-suite-darwin-arm64-20261213.tgz   # otherwise Gatekeeper blocks every binary
tar -xzf oss-cad-suite-darwin-arm64-20261213.tgz                          # unpacks to ./oss-cad-suite
mv oss-cad-suite ~/tools/oss-cad-suite-20261213
```

SHA-256 of the archive: `3ff3d85756765fa4a8043716837d3e8bcf1927306437c35c55c90e248c74d11b`.

Contents used by this project:

| Tool | Version |
|---|---|
| Yosys | 0.71+243 (git `f67048a5f`) |
| yosys-slang plugin | bundled (`share/yosys/plugins/slang.so`) |
| Verilator | 5.055 devel (`v5.054-614-g0207a7190`) |
| SymbiYosys (`sby`), `yosys-smtbmc` | bundled |
| Yices 2 | 2.8.0 |
| Z3 | 4.15.5 |
| Boolector | 3.2.4 |
| Bitwuzla | 0.9.1 |
| Icarus Verilog | 14.0 devel |
| nextpnr | 0.11.1-164 |

### 3. sv2v

```sh
cd ~/tools/downloads
curl -fL -o sv2v-macOS-v0.0.13.zip https://github.com/zachjs/sv2v/releases/download/v0.0.13/sv2v-macOS.zip
xattr -d com.apple.quarantine sv2v-macOS-v0.0.13.zip
unzip sv2v-macOS-v0.0.13.zip
mkdir -p ~/tools/sv2v-0.0.13/bin && mv sv2v-macOS/sv2v ~/tools/sv2v-0.0.13/bin/
```

SHA-256 of the archive: `44737572fb42e4c8e8851a76c592f69216a6f3c80d9441dc4d55d557a0e8b8f1`.
The macOS release is an x86_64 binary, so it needs Rosetta 2 (`softwareupdate --install-rosetta` if it is missing). sv2v is a fallback front end; the primary SystemVerilog front end for Yosys is yosys-slang.

### 4. RISC-V GCC

The toolchain is built from source so that newlib and libm are compiled for the core's ISA. Prebuilt toolchains ship libraries without Zfinx, so their `libm` would do floating point in software and would not use the custom FPU.

```sh
cd ~/tools/src
git clone --branch 2026.12.08 --depth 1 https://github.com/riscv-collab/riscv-gnu-toolchain.git
mkdir -p ~/tools/build/riscv-gnu-toolchain && cd ~/tools/build/riscv-gnu-toolchain
~/tools/src/riscv-gnu-toolchain/configure --prefix=$HOME/tools/riscv-gcc-2026.12.08 \
    --with-arch=rv32im_zicsr_zfinx --with-abi=ilp32 \
    --with-multilib-generator="rv32im_zicsr-ilp32--;rv32im_zicsr_zfinx-ilp32--"
gmake -j10 newlib \
    GDB_TARGET_FLAGS_EXTRA="--with-gmp=$(brew --prefix gmp) --with-mpfr=$(brew --prefix mpfr)"
```

- **Default target:** `rv32im_zicsr_zfinx` / `ilp32`.
- **Libraries:** two multilib variants are built. `rv32im_zicsr` is for core bring-up before the FPU exists, and `rv32im_zicsr_zfinx` is for everything after it. GCC picks the matching library from the `-march` flag.
- **Compiler prefix:** `riscv32-unknown-elf-`.
- **Submodules:** the build fetches gcc, binutils, newlib and gdb as git submodules on first run, which takes several GB of disk.

Result:

| Component | Version |
|---|---|
| GCC | 16.1.0 (gcc submodule `6afcc4f6d`) |
| GNU binutils | 2.47.20260726 |
| newlib | riscv-gnu-toolchain submodule `8ba4275` |
| GDB | built, but **crashes at startup** (see [Known issues](#known-issues)) |

`riscv32-unknown-elf-gcc -print-multi-lib` lists:

```
.;                                                         # rv32im_zicsr_zfinx / ilp32 (default)
rv32im_zicsr_zmmul/ilp32;@march=rv32im_zicsr_zmmul@mabi=ilp32   # rv32im_zicsr / ilp32
```

GCC normalizes `rv32im` to `rv32im_zmmul`, because M implies Zmmul. Compiling with `-march=rv32im_zicsr -mabi=ilp32` selects the second library.

### 5. Spike

```sh
cd ~/tools/src
git clone https://github.com/riscv-software-src/riscv-isa-sim.git
cd riscv-isa-sim && git checkout 6e069e9faefe19a68502cc884e8414513fbd0a98 && git submodule update --init
mkdir -p ~/tools/build/spike && cd ~/tools/build/spike
~/tools/src/riscv-isa-sim/configure --prefix=$HOME/tools/spike-6e069e9
gmake -j4 && gmake install
```

Spike's last tagged release (v1.1.0) dates from 2021 and predates Zfinx support, so a pinned commit from `master` is used. Spike will later be extended with `Xtrig` (task P5.4), which is another reason to build it from source.

### 6. Sollya

```sh
cd ~/tools/downloads
curl -fLO https://www.sollya.org/releases/sollya-8.0/sollya-8.0.tar.gz
tar -xzf sollya-8.0.tar.gz -C ~/tools/src
mkdir -p ~/tools/build/sollya && cd ~/tools/build/sollya
P=/opt/homebrew/opt
~/tools/src/sollya-8.0/configure --prefix=$HOME/tools/sollya-8.0 \
    --with-gmp=$P/gmp --with-mpfr=$P/mpfr --with-mpfi=$P/mpfi --with-fplll=$P/fplll --with-xml2=$P/libxml2
gmake -j4 && gmake install
```

SHA-256 of the archive: `58d734f9a2fc8e6733c11f96d2df9ab25bef24d71c401230e29f0a1339a81192`.

### 7. Berkeley SoftFloat 3e

```sh
cd ~/tools/src
git clone --depth 1 https://github.com/ucb-bar/berkeley-softfloat-3.git     # commit 7ba7965
cd berkeley-softfloat-3/build/Linux-x86_64-GCC
make -j10 SPECIALIZE_TYPE=RISCV
mkdir -p ~/tools/softfloat-3e-riscv/{lib,include}
cp softfloat.a ~/tools/softfloat-3e-riscv/lib/libsoftfloat.a
cp ../../source/include/softfloat.h ../../source/include/softfloat_types.h ~/tools/softfloat-3e-riscv/include/
```

- **Build folder:** `Linux-x86_64-GCC` is a generic 64-bit little-endian build and works unchanged on arm64 macOS, where `gcc` is Apple clang.
- **Why `SPECIALIZE_TYPE=RISCV`:** it makes NaN handling follow RISC-V, which returns the canonical NaN `0x7fc00000` and does not propagate payloads. That matches the FPU being designed. The default would follow x86 SSE instead.

Use it with `-I$SOFTFLOAT_HOME/include -L$SOFTFLOAT_HOME/lib -lsoftfloat`.

## Python environment

| Item | Value |
|---|---|
| Location | `.venv/` at the repository root (ignored by git) |
| Interpreter | Homebrew Python 3.12.16 (`/opt/homebrew/opt/python@3.12/bin/python3.12`) |
| Created with | `python3.12 -m venv .venv` (standard library `venv`) |
| System site-packages | Not visible (`include-system-site-packages = false`) |
| Pinned packages | [`requirements.txt`](../requirements.txt) (output of `pip freeze`) |

Python 3.12 is used rather than a newer Python, because RISCOF and its dependencies (`riscv-isac`, `riscv-config`, PyYAML 5.2) are not maintained for the newest releases.

Top-level packages:

| Package | Version | Purpose |
|---|---|---|
| cocotb | 2.1.0 | Python testbenches on Verilator |
| mpmath | 1.4.1 | High-precision reference models |
| numpy | 2.5.5 | Vector maths for models and analysis |
| riscof | 1.25.3 | RISC-V architectural compliance framework |

Create or recreate the environment from the repository root:

```sh
/opt/homebrew/opt/python@3.12/bin/python3.12 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -r requirements.txt
```

Use it:

```sh
source .venv/bin/activate     # every new terminal, after ~/tools/env.sh has been loaded
deactivate                    # to leave it
```

To add a package, install it into the activated environment, then run `pip freeze > requirements.txt` and commit the change.

**Activate the venv before running cocotb by hand.** Verilator's generated makefiles call `python3` by name. If another Python comes first on `PATH` (for example a python.org install), that interpreter receives cocotb's Python 3.12 module path and exits with `Your PYTHONPATH points to a site-packages dir for Python 3.12 but you are running Python 3.x`. Activating the venv puts `.venv/bin/python3` first on `PATH`. The project's Makefiles do this themselves (`mk/config.mk`), so `make sim` works without activating the venv.

## Checking the installation

Open a new terminal (so `~/.zprofile` runs), then from the repository root:

```sh
make check-env    # every tool and its version; fails if a tool needed by `make all` is missing
make all          # model tests, then lint, sim, formal and synth on the hello-world design
make sw-run       # build the Zfinx smoke test and run it on Spike
```

The same checks by hand:

```sh
source .venv/bin/activate
yosys -V && verilator --version && sby --help >/dev/null && echo sby ok
yosys -m slang -p "help read_slang" >/dev/null && echo slang ok
sv2v --numeric-version
for s in yices-smt2 z3 boolector bitwuzla; do $s --version | head -1; done
riscv32-unknown-elf-gcc --version | head -1
riscv32-unknown-elf-gcc -print-multi-lib
spike --help 2>&1 | head -1
echo 'quit;' | sollya && echo sollya ok
ls $SOFTFLOAT_HOME/lib/libsoftfloat.a
python -c "import cocotb, mpmath, numpy, riscof; print(cocotb.__version__)"
```

These smoke tests were run on the reference machine:

| Test | Result |
|---|---|
| Yosys synthesis of a small SystemVerilog module (packed struct, `always_ff`, parameter) through `read_slang` | 0 errors, 0 warnings |
| `verilator --lint-only -Wall` on the same module | Clean |
| sv2v conversion of the same module | Valid Verilog-2005 |
| cocotb 2.1 test of an 8-bit registered adder on Verilator | `TESTS=1 PASS=1 FAIL=0` |
| SoftFloat `f32_add(1.5, 2.25)` | `0x40700000` (3.75) |
| SoftFloat `f32_div(0, 0)` | `0x7fc00000` with the invalid flag, as RISC-V requires |
| Sollya `fpminimax` of sin(x) on [2⁻²⁰, π/4] with an odd degree-7 polynomial and FP32 coefficients, then `supnorm` | Relative error ≈ 4.2 × 10⁻⁹ |
| Spike `--help` | `Spike RISC-V ISA Simulator 1.1.1-dev` |
| C program using `sinf` and FP arithmetic, built with `-march=rv32im_zicsr_zfinx -mabi=ilp32 -lm` | Binary contains 101 FP instructions (`fadd.s`, `fmul.s`, `fmadd.s`, …), so libm uses Zfinx |
| Bare-metal assembly test, `fadd.s` on integer registers, run with `spike --isa=rv32im_zicsr_zfinx` | Exit code 0 (1.5 + 2.25 = `0x40700000`) |

## Problems met during installation

| Problem | Cause | Fix |
|---|---|---|
| `Makefile:151: *** commands commence before first target` when building RISC-V GCC | macOS `/usr/bin/make` is GNU make 3.81, which lacks `undefine` | Build with Homebrew's GNU make 4, invoked as `gmake` |
| `Building GDB requires GMP 4.2+, and MPFR 3.1.0+` | Homebrew on Apple Silicon installs into `/opt/homebrew`, which configure does not search | Pass `GDB_TARGET_FLAGS_EXTRA="--with-gmp=$(brew --prefix gmp) --with-mpfr=$(brew --prefix mpfr)"` |
| Spike: `No rule to make target …/berkeley-softfloat-3/…/softfloat.h` | Spike now keeps SoftFloat as a git submodule | `git submodule update --init` in the Spike checkout |
| cocotb build fails in `verilator_includer` with a Python version mismatch | A different `python3` comes first on `PATH` | Activate `.venv` before running cocotb |
| Cloning riscv-gnu-toolchain warns about colliding paths under `linux-headers/` | The macOS file system ignores letter case | Harmless for the bare-metal (newlib) build. A Linux (glibc) build would need a case-sensitive volume |

## Known issues

- **`riscv32-unknown-elf-gdb` crashes at startup.** Even `--version` crashes, on a jump to address 0 (`EXC_BAD_ACCESS`). It links only against system libraries and Homebrew's GMP/MPFR, so the cause is not a missing library. GDB is not needed before on-target debugging. Until it is fixed, use Spike's interactive debugger (`spike -d`) to debug programs. Options to fix it later are to build GDB separately from a GDB release, or to use a Homebrew `riscv64-elf-gdb`.
- **Spike needs `dtc` on `PATH`.** Spike calls the device-tree compiler at run time and fails with `Failed to run dtc` if it is missing. It is found once Homebrew's `shellenv` line in `~/.zprofile` has run.
- **Spike runs without the proxy kernel.** Bare-metal programs must end by writing to `tohost`. Without `pk`, newlib's `printf` does not work on Spike; the project's own crt0 and UART/HTIF drivers provide output instead.

## Updating a tool

1. Install the new version beside the old one, in a new versioned folder under `~/tools`.
2. Point `~/tools/env.sh` at it.
3. Rerun the checks above, then update the tables on this page.
4. Delete the old folder once nothing depends on it.

`brew upgrade` can change the build dependencies and `python@3.12`. If `python@3.12` gets a new patch release, recreate `.venv` from `requirements.txt`.
