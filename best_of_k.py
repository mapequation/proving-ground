"""How many Infomap trials are enough? Best-of-k from the run-to-run variability runs.

Infomap's --num-trials k runs the search k times and keeps the lowest
codelength. From the R (usually 10) independent runs per network in the
variability CSVs, this computes exactly -- without resampling -- what keeping
the best of k randomly chosen runs gives, for k = 1..R:

  expected gap  E[min of k runs] vs the best of all R runs, in % of the latter
  hit chance    probability that the best of k runs equals the best of all R

Taking k distinct runs out of R, the i-th lowest codelength (i = 1..R-k+1) is
the minimum with probability C(R-i, k-1) / C(R, k). The best of the R runs is
only the best *seen*: with more runs the true optimum can be lower still, so
the gaps are lower bounds for small R.

    python best_of_k.py variability/runs10/runs/var_runs_*.csv
    python best_of_k.py variability/runs10/runs/var_runs_*.csv --output variability/runs10/analysis/var_best_of_k.csv
"""

from __future__ import annotations

import argparse
import csv
import statistics
import sys
from math import comb
from pathlib import Path

KS = list(range(1, 11))
# Runs whose codelengths differ by less than this (relative) count as equal;
# the CSVs keep 6 significant digits.
TIE = 1e-6


def load_runs(paths: list[Path]) -> dict[str, dict]:
    nets: dict[str, dict] = {}
    for path in paths:
        with open(path, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                if r["warmup"] == "True" or not r["codelength"] or r.get("error"):
                    continue
                label = f"{r['source']}/{r['dataset']}"
                net = nets.setdefault(label, {"directed": r["directed"] == "True", "nodes": int(r["nodes"]),
                                              "version": r["infomap_version"], "cl": []})
                net["cl"].append(float(r["codelength"]))
    return nets


def best_of_k(cl: list[float], k: int) -> tuple[float, float]:
    """(expected gap in % to the best of all runs, chance of hitting it) for the best of k runs."""
    c = sorted(cl)
    n = len(c)
    best = c[0]
    total = comb(n, k)
    expected = sum(c[i] * comb(n - 1 - i, k - 1) for i in range(n - k + 1)) / total
    ties = sum(1 for x in c if x - best <= TIE * max(1.0, abs(best)))
    hit = 1 - comb(n - ties, k) / total
    gap = 100 * (expected - best) / best if best > 0 else 0.0
    return gap, hit


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("runs", nargs="+", type=Path, help="per-run CSV(s) from run_benchmarks_cluster.py --runs-output")
    parser.add_argument("--output", type=Path, help="per-network CSV (gap and hit chance for each k)")
    args = parser.parse_args()

    nets = load_runs(args.runs)
    full = {l: n for l, n in nets.items() if len(n["cl"]) >= max(KS)}
    print(f"{len(nets)} networks, {len(full)} with at least {max(KS)} runs (used below)\n")

    rows = []
    for label, n in sorted(full.items()):
        row = {"network": label, "directed": n["directed"], "nodes": n["nodes"], "runs": len(n["cl"]),
               "best": min(n["cl"]), "worst": max(n["cl"])}
        for k in KS:
            gap, hit = best_of_k(n["cl"], k)
            row[f"gap_k{k}_pct"] = gap
            row[f"hit_k{k}"] = hit
        rows.append(row)

    def summary(sel: list[dict], title: str) -> None:
        print(f"{title} ({len(sel)} networks)")
        print(f"  {'k':>3} | {'median gap':>10} | {'90% of nets':>11} | {'worst net':>9} | "
              f"{'≤0.1%':>6} | {'≤1%':>6} | {'hit best (median)':>17}")
        for k in KS:
            g = [r[f"gap_k{k}_pct"] for r in sel]
            h = [r[f"hit_k{k}"] for r in sel]
            q90 = sorted(g)[min(len(g) - 1, int(0.9 * len(g)))]
            print(f"  {k:>3} | {statistics.median(g):>9.3f}% | {q90:>10.3f}% | {max(g):>8.2f}% | "
                  f"{100 * sum(x <= 0.1 for x in g) / len(g):>5.0f}% | {100 * sum(x <= 1 for x in g) / len(g):>5.0f}% | "
                  f"{100 * statistics.median(h):>16.0f}%")
        print()

    summary(rows, "All networks")
    summary([r for r in rows if r["nodes"] < 1000], "Under 1,000 nodes")
    summary([r for r in rows if r["nodes"] >= 1000], "1,000 nodes or more")
    summary([r for r in rows if r["directed"]], "Directed")
    summary([r for r in rows if not r["directed"]], "Undirected")

    print("Largest gap with a single run (k = 1) and with 5 trials:")
    for r in sorted(rows, key=lambda r: -r["gap_k1_pct"])[:10]:
        print(f"  {r['network']:42} n={r['nodes']:>7}  k=1: {r['gap_k1_pct']:6.2f}%  k=3: {r['gap_k3_pct']:5.2f}%  "
              f"k=5: {r['gap_k5_pct']:5.2f}%  chance k=5 finds best: {100 * r['hit_k5']:.0f}%")

    if args.output:
        with open(args.output, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
        print(f"\nPer-network results in {args.output}")


if __name__ == "__main__":
    main()
