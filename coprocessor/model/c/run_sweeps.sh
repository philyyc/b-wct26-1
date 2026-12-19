#!/bin/sh
# Accuracy sweeps of both engines' default configurations (task P1.9).
#   unary operations: all 2^32 inputs, every rounding mode
#   sin, cos, tan:    also the Payne-Hanek worst cases (vectors/rr_worst_cases.txt)
#   atan2:            400 M random pairs (uniform and exponent-difference biased)
#                     and the structured edge set of gen_atan2_edges.py
# Reports go to coprocessor/build/model/sweeps/; sweep_report.py turns them into
# the tables of doc/accuracy_report.md. About 3 hours on a 10-core machine.
#
# Usage: run_sweeps.sh [ops...]      (default: all)
set -eu
here=$(cd "$(dirname "$0")" && pwd)
make -C "$here" tools >/dev/null
bin="$here/../../build/model"
out="$bin/sweeps"
python="$here/../../../.venv/bin/python3"
mkdir -p "$out"
ops=${*:-"atan asin acos sin cos tan atan2"}
for op in $ops; do
  start=$(date +%s)
  case "$op" in
    atan2)
      "$bin/sweep" atan2 --random 400000000 --seed 2026 --mix 2 --fail-max 20 > "$out/atan2.txt" || true
      "$python" "$here/../gen_atan2_edges.py" "$bin/atan2_edges.txt" >/dev/null
      "$bin/sweep" atan2 --vectors "$bin/atan2_edges.txt" --fail-max 20 > "$out/atan2_edges.txt" || true
      ;;
    sin|cos|tan)
      "$bin/sweep" "$op" --fail-max 20 > "$out/$op.txt" || true
      "$bin/sweep" "$op" --vectors "$here/../vectors/rr_worst_cases.txt" --fail-max 20 > "$out/${op}_rr_worst.txt" || true
      ;;
    *)
      "$bin/sweep" "$op" --fail-max 20 > "$out/$op.txt" || true
      ;;
  esac
  echo "elapsed $(( $(date +%s) - start )) s" >> "$out/$op.txt"
  echo "$op done: $(grep -c '^failures 0' "$out/$op.txt")/2 configurations without failures"
done
