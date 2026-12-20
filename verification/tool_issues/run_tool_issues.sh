#!/usr/bin/env bash
# Rerun the reproducers of the open tool issues (README.md) and print a
# Markdown table of expected and observed results.
#
# Each case in cases/ is a SymbiYosys BMC check that should PASS. It is run
# twice: through yosys-slang (read_slang, the project's formal front end) and
# through Yosys's built-in reader (read_verilog -formal -sv) as a control.
# A case whose slang result is not PASS shows the issue is still present.
#
# Usage: run_tool_issues.sh [build_dir]    (default: ./build next to this script)
# Always exits 0: the table is a report, like make compat.

set -u
here="$(cd "$(dirname "$0")" && pwd)"
build="${1:-$here/build}"
mkdir -p "$build"
SBY="${SBY:-sby}"

run() {   # run <case> <front end>  -> PASS / FAIL / ERROR
  local top=$1 front=$2 job="$build/$1.$2" read
  if [ "$front" = slang ]; then
    read="read_slang -D FORMAL $top.sv --top $top"
  else
    read="read_verilog -formal -sv -DFORMAL $top.sv"
  fi
  mkdir -p "$build"
  cat >"$job.sby" <<SBYEOF
[options]
mode bmc
depth 4

[engines]
smtbmc yices

[script]
$read
prep -top $top

[files]
$here/cases/$top.sv
SBYEOF
  local status
  status=$("$SBY" -f "$job.sby" 2>&1 | sed -n 's/.*DONE (\([A-Z]*\).*/\1/p' | tail -1)
  echo "${status:-ERROR}"
}

echo "| Issue | Case | Yosys + slang | Yosys built-in reader (control) | Expected with slang while open |"
echo "|---|---|---|---|---|"
for f in "$here"/cases/ti*.sv; do
  top="$(basename "$f" .sv)"
  issue="$(echo "$top" | sed 's/_.*//' | tr a-z A-Z)"
  case "$top" in
    *_attr) expect="FAIL (value not held constant)";;
    *_func) expect="ERROR (unknown system name)";;
    *)      expect="PASS (workaround)";;
  esac
  echo "| $issue | \`$top\` | $(run "$top" slang) | $(run "$top" native) | $expect |"
done
echo
echo "Logs: $build. If a reproducer passes with slang, the issue is fixed: update README.md."
exit 0
