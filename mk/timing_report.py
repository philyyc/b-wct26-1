"""Summarise a nextpnr-ecp5 run for `make timing` (architecture spec §9).

Usage: timing_report.py <report.json> <pnr.log> <target MHz>

Prints the achieved Fmax per clock, the logic used, and the critical path
condensed to the cells it passes through (module path only). Exits with
status 1 if any clock is below the target.
"""

from __future__ import annotations

import json
import re
import sys


def critical_path(log_text: str, limit: int = 14) -> list[str]:
    """The routed critical path as 'delay  cell', one entry per module hop.

    nextpnr reports after placement and after routing; the last report is
    the routed one. Cell names come from synthesis and only hint at the module.
    """
    start = log_text.rfind("Critical path report for clock")
    if start < 0:
        return []
    end = log_text.find("ns routing", start)
    hops, last = [], None
    for line in log_text[start:end].splitlines():
        f = line.split()
        # Info: <type> <curr> <total> Source <cell>.<pin>
        if len(f) >= 6 and f[1] in ("clk-to-q", "logic") and f[4] == "Source":
            cell = re.split(r"_(?:TRELLIS|LUT4|CCU2C|PFUMX|L6MUX21)|\$", f[5])[0]
            if cell and cell != last:
                hops.append(f"{float(f[3]):6.2f} ns  {cell}")
                last = cell
    m = re.search(r"Info: ([\d.]+) ns logic, ([\d.]+) ns routing", log_text[start:])
    if m:
        hops.append(f"({m.group(1)} ns logic, {m.group(2)} ns routing)")
    return hops[:limit] + (hops[-1:] if len(hops) > limit else [])


def main() -> int:
    report_path, log_path, target = sys.argv[1], sys.argv[2], float(sys.argv[3])
    report = json.load(open(report_path))
    log_text = open(log_path).read()
    ok = True
    for clock, r in report["fmax"].items():
        achieved = r["achieved"]
        verdict = "pass" if achieved >= target else "FAIL"
        ok &= achieved >= target
        print(f"  {clock}: Fmax {achieved:.1f} MHz, target {target:.0f} MHz: {verdict}")
    used = {k: v["used"] for k, v in report["utilization"].items()
            if v["used"] and k not in ("GND", "VCC")}
    print("  used: " + ", ".join(f"{k} {v}" for k, v in used.items()))
    print("  critical path (cumulative delay, cell):")
    for hop in critical_path(log_text):
        print(f"    {hop}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
