#!/usr/bin/env bash
# List the project's tools as found on PATH, with their versions.
# Run through `make check-env`, which puts the repository's .venv first on PATH.
# Required tools that are missing make the script exit with status 1.
# Expected versions are pinned in doc/setup.md.

missing=0

show() {   # show <required|optional> <name> <command...>
  local need="$1" name="$2"; shift 2
  if command -v "$1" >/dev/null 2>&1; then
    printf "  %-24s %s\n" "$name" "$("$@" 2>&1 | head -1)"
  else
    printf "  %-24s %s\n" "$name" "NOT FOUND ($need)"
    [ "$need" = required ] && missing=$((missing + 1))
  fi
}

echo "HDL"
show required verilator     verilator --version
show required yosys         yosys -V
show required yosys-slang   sh -c 'yosys -q -m slang -p "help read_slang" >/dev/null 2>&1 && echo "plugin loads" || echo "PLUGIN MISSING"'
show required sby           sh -c 'command -v sby'
show required yices-smt2    yices-smt2 --version
show optional z3            z3 --version
show optional boolector     boolector --version
show optional bitwuzla      bitwuzla --version
show optional sv2v          sv2v --numeric-version

echo "Python ($(command -v python3))"
show required python3       python3 --version
show required cocotb        python3 -c 'import cocotb; print(cocotb.__version__)'
show required pytest        python3 -m pytest --version
show optional mpmath        python3 -c 'import mpmath; print(mpmath.__version__)'
show optional numpy         python3 -c 'import numpy; print(numpy.__version__)'
show optional riscof        sh -c 'riscof --version 2>&1 | tail -1'

echo "RISC-V software (needed for make sw, not for make all)"
show optional riscv32-gcc   riscv32-unknown-elf-gcc --version
show optional spike         sh -c 'spike --help 2>&1 | head -1'
show optional dtc           dtc --version
show optional sollya        sh -c 'command -v sollya'

if [ $missing -ne 0 ]; then
  echo "$missing required tool(s) missing. See doc/setup.md."
  exit 1
fi
