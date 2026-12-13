#!/usr/bin/env bash
# Run every SystemVerilog construct case in cases/ through each tool front end
# and print a Markdown table of the results.
#
#   Verilator : verilator --lint-only -Wall -Wno-DECLFILENAME   (also with -DFORMAL for formal cases)
#               DECLFILENAME is off only here: each case file holds several units on purpose.
#   slang     : yosys -m slang, read_slang + synth      (prep with -D FORMAL for formal cases)
#   sv2v      : sv2v conversion to Verilog-2005 (formal cases: -DFORMAL --exclude=Assert,
#               because sv2v deletes assertions by default; a formal case also fails here if
#               the output has no assert left)
#   sv2v→Yosys: Yosys's built-in Verilog reader on the sv2v output, then synth
#
# Usage: run_compat.sh [build_dir]     (default: ./build next to this script)
# Each case file is named after its top module. Logs go to <build_dir>/<case>.<tool>.log.

set -u
here="$(cd "$(dirname "$0")" && pwd)"
cases="$here/cases"
build="${1:-$here/build}"
mkdir -p "$build"

VERILATOR="${VERILATOR:-verilator}"
VL_FLAGS="--lint-only -Wall -Wno-DECLFILENAME"
YOSYS="${YOSYS:-yosys}"
SV2V="${SV2V:-sv2v}"

have_sv2v=1
command -v "$SV2V" >/dev/null 2>&1 || have_sv2v=0

ok="pass"
bad="**fail**"
failures=0

result() { if [ "$1" -eq 0 ]; then echo "$ok"; else echo "$bad"; fi; }

echo "| Case | Verilator lint | Yosys + slang | sv2v | sv2v → Yosys |"
echo "|---|---|---|---|---|"

cd "$cases" || exit 2   # $readmemh paths are relative to the case folder
for f in c*.sv; do
  top="${f%.sv}"
  formal=0
  grep -q '`ifdef FORMAL' "$f" && formal=1

  # Verilator
  if [ $formal -eq 1 ]; then
    { "$VERILATOR" $VL_FLAGS --top-module "$top" "$f" &&
      "$VERILATOR" $VL_FLAGS -DFORMAL --top-module "$top" "$f"; } >"$build/$top.verilator.log" 2>&1
  else
    "$VERILATOR" $VL_FLAGS --top-module "$top" "$f" >"$build/$top.verilator.log" 2>&1
  fi
  r_vl=$?

  # Yosys + slang
  if [ $formal -eq 1 ]; then
    script="read_slang -D FORMAL $f --top $top; prep -top $top; check -assert"
  else
    script="read_slang $f --top $top; synth -top $top; check -assert"
  fi
  "$YOSYS" -q -m slang -p "$script" >"$build/$top.slang.log" 2>&1
  r_sl=$?

  # sv2v, then Yosys's own Verilog reader on the result
  if [ $have_sv2v -eq 1 ]; then
    defs=""
    [ $formal -eq 1 ] && defs="-DFORMAL --exclude=Assert"
    "$SV2V" $defs "$f" >"$build/$top.sv2v.v" 2>"$build/$top.sv2v.log"
    r_s2=$?
    if [ $r_s2 -eq 0 ] && [ $formal -eq 1 ] && ! grep -q 'assert' "$build/$top.sv2v.v"; then
      echo "sv2v output contains no assertions" >>"$build/$top.sv2v.log"
      r_s2=1
    fi
    if [ $r_s2 -eq 0 ]; then
      if [ $formal -eq 1 ]; then
        script="read_verilog -formal $build/$top.sv2v.v; prep -top $top; check -assert"
      else
        script="read_verilog $build/$top.sv2v.v; synth -top $top; check -assert"
      fi
      "$YOSYS" -q -p "$script" >"$build/$top.sv2v_yosys.log" 2>&1
      r_sy=$?
      c_sy="$(result $r_sy)"
    else
      r_sy=1
      c_sy="n/a"
    fi
    c_s2="$(result $r_s2)"
  else
    r_s2=0; r_sy=0; c_s2="not installed"; c_sy="not installed"
  fi

  [ $r_vl -ne 0 ] || [ $r_sl -ne 0 ] || [ $r_s2 -ne 0 ] || [ $r_sy -ne 0 ] && failures=$((failures + 1))
  echo "| \`$top\` | $(result $r_vl) | $(result $r_sl) | $c_s2 | $c_sy |"
done

echo
echo "Cases with at least one failure: $failures. Logs: $build"
# Exit 0: some cases are expected to fail (they document constructs outside the subset).
exit 0
