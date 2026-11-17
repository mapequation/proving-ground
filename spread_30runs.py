"""How reliable is the codelength spread of 10 runs? Comparison with 30 runs.

The variability experiment ran Infomap 10 times per network (var_runs_*.csv);
the follow-up ran the same networks 30 times (var30_runs_*.csv). The seeds
depend only on the network and the run number, so runs 1-10 of the follow-up
repeat the first experiment exactly, and runs 11-30 are new. This answers:

1. Reproducibility: do runs 1-10 give the same codelengths (and, when the
   partition files are there, the same top-level partitions) as before,
   possibly on another CPU type?
2. Reliability: the 30 runs make three independent sets of 10 (runs 1-10,
   11-20, 21-30). How much do their spreads disagree for the same network?
3. Underestimate: how much larger is the spread of all 30 runs than the
   spread of the first 10?
4. Ranking: do the networks with the highest 10-run spread stay on top?

Spread is as in the report: 100 * (worst - best) / best codelength, in %.
Networks whose runs are not all present are reported but left out of the
summary, as are the hidden copies of duplicate networks (DUPLICATES in
generate_report.py) unless --keep-duplicates.

    python spread_30runs.py
    python spread_30runs.py --old variability/runs10/runs/var_runs_*.csv --new variability/runs30/runs/var30_runs_*.csv
"""

from __future__ import annotations

import argparse
import csv
import glob
import gzip
import math
import statistics
import sys
from pathlib import Path

from scipy.stats import spearmanr

SETS = [(1, 10), (11, 20), (21, 30)]
OUTPUT = Path("variability/runs30/analysis/var30_reliability.csv")
COLUMNS = [
    "source", "dataset", "nodes", "edges", "directed", "duplicate", "runs_old", "runs_new",
    "reproduced_codelength", "max_codelength_diff", "reproduced_partition",
    "spread_old10", "spread_1_10", "spread_11_20", "spread_21_30", "spread_30",
    "set_spread_min", "set_spread_max", "ratio_30_to_10", "distinct_codelengths_30",
]
# Codelengths come from Infomap's .tree header with 6 significant digits.
TIE = 1e-6


def spread(values: list[float]) -> float | None:
    if not values or min(values) <= 0:
        return None
    return 100 * (max(values) - min(values)) / min(values)


def load_runs(paths: list[str]) -> dict[str, dict]:
    nets: dict[str, dict] = {}
    for path in paths:
        with open(path, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                if r["warmup"] == "True" or not r["codelength"] or r.get("error"):
                    continue
                key = f"{r['source']}/{r['dataset']}"
                net = nets.setdefault(key, {"meta": r, "runs": {}})
                net["runs"][int(r["run"])] = float(r["codelength"])
    return nets


def top_level_partitions(path: Path) -> dict[int, tuple[str, ...]] | None:
    """Top module of every node per run, renumbered by first appearance, so
    equal partitions give equal tuples. Works for old files ("2") and new
    ones ("2:3")."""
    if not path.exists():
        return None
    runs = {}
    with gzip.open(path, "rt", encoding="utf-8") as f:
        for line in f:
            if line.startswith("#"):
                continue
            run, _seed, _cl, modules = line.rstrip("\n").split("\t")
            ids: dict[str, int] = {}
            runs[int(run)] = tuple(ids.setdefault(m.split(":", 1)[0], len(ids)) for m in modules.split())
    return runs


def partition_file(root: Path, key: str) -> Path:
    source, name = key.split("/", 1)
    return root / source / f"{name.replace('/', '_')}__v2.15.1.txt.gz"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--old", nargs="+", default=sorted(glob.glob("variability/runs10/runs/var_runs_*.csv")))
    parser.add_argument("--new", nargs="+", default=sorted(glob.glob("variability/runs30/runs/var30_runs_*.csv")))
    parser.add_argument("--old-partitions", type=Path, default=Path("variability/runs10/partitions"))
    parser.add_argument("--new-partitions", type=Path, default=Path("variability/runs30/partitions"))
    parser.add_argument("--output", type=Path, default=OUTPUT)
    parser.add_argument("--keep-duplicates", action="store_true", help="count both copies of duplicate networks")
    args = parser.parse_args()
    if not args.new:
        sys.exit("no var30_runs_*.csv found (use --new)")

    sys.path.insert(0, str(Path(__file__).parent))
    from generate_report import DUPLICATES
    hidden = {d[0] for d in DUPLICATES}

    old, new = load_runs(args.old), load_runs(args.new)
    rows = []
    for key in sorted(new):
        n, o = new[key], old.get(key)
        runs = n["runs"]
        complete = all(i in runs for i in range(1, 31))
        row = {
            "source": n["meta"]["source"], "dataset": n["meta"]["dataset"], "nodes": n["meta"]["nodes"],
            "edges": n["meta"]["edges"], "directed": n["meta"]["directed"], "duplicate": key in hidden,
            "runs_old": len(o["runs"]) if o else 0, "runs_new": len(runs),
        }
        if o:
            pairs = [(o["runs"][i], runs[i]) for i in range(1, 11) if i in o["runs"] and i in runs]
            diffs = [abs(a - b) / a for a, b in pairs if a > 0]
            row["reproduced_codelength"] = len(pairs) == 10 and max(diffs) < TIE
            row["max_codelength_diff"] = max(diffs) if diffs else ""
            row["spread_old10"] = spread(list(o["runs"].values()))
            po = top_level_partitions(partition_file(args.old_partitions, key))
            pn = top_level_partitions(partition_file(args.new_partitions, key))
            if po and pn:
                row["reproduced_partition"] = all(po.get(i) == pn.get(i) for i in range(1, 11))
        for lo, hi in SETS:
            vals = [runs[i] for i in range(lo, hi + 1) if i in runs]
            row[f"spread_{lo}_{hi}"] = spread(vals) if len(vals) == hi - lo + 1 else None
        if complete:
            all30 = [runs[i] for i in range(1, 31)]
            sets = [row[f"spread_{lo}_{hi}"] for lo, hi in SETS]
            row["spread_30"] = spread(all30)
            row["set_spread_min"], row["set_spread_max"] = min(sets), max(sets)
            if row["spread_1_10"]:
                row["ratio_30_to_10"] = row["spread_30"] / row["spread_1_10"]
            row["distinct_codelengths_30"] = len({round(v, 6) for v in all30})
        row["_complete"] = complete
        rows.append(row)

    args.output.parent.mkdir(parents=True, exist_ok=True)
    with open(args.output, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({k: ("" if r.get(k) is None else r.get(k, "")) for k in COLUMNS})
    print(f"wrote {args.output} ({len(rows)} networks)")
    report(rows, args.keep_duplicates)


def report(rows: list[dict], keep_duplicates: bool) -> None:
    use = [r for r in rows if keep_duplicates or not r["duplicate"]]
    done = [r for r in use if r["_complete"]]
    print(f"\nNetworks in the 30-run files: {len(rows)}; complete (all 30 runs): "
          f"{sum(r['_complete'] for r in rows)}; used below: {len(done)}"
          + ("" if keep_duplicates else " (duplicate copies left out)"))

    # 1. reproducibility
    cmp = [r for r in use if "reproduced_codelength" in r]
    same = [r for r in cmp if r["reproduced_codelength"]]
    print(f"\n1. Reproducibility of runs 1-10: identical codelengths in {len(same)} of {len(cmp)} networks")
    for r in cmp:
        if not r["reproduced_codelength"]:
            print(f"   differs: {r['source']}/{r['dataset']} (largest relative difference {r['max_codelength_diff']:.2e})")
    part = [r for r in use if "reproduced_partition" in r]
    if part:
        print(f"   identical top-level partitions in {sum(r['reproduced_partition'] for r in part)} of {len(part)} "
              "networks with both partition files")
    if not done:
        return

    # 2. reliability: three independent sets of 10
    a, b, c = ([r[f"spread_{lo}_{hi}"] for r in done] for lo, hi in SETS)
    print("\n2. Three independent sets of 10 runs (spread in %):")
    for (x, y, name) in [(a, b, "1-10 vs 11-20"), (a, c, "1-10 vs 21-30"), (b, c, "11-20 vs 21-30")]:
        print(f"   {name}: Spearman {spearmanr(x, y)[0]:.2f}")
    fold = []
    for r in done:
        lo, hi = r["set_spread_min"], r["set_spread_max"]
        if hi > 0:
            fold.append(hi / lo if lo > 0 else math.inf)
    finite = [f for f in fold if math.isfinite(f)]
    print(f"   largest / smallest of the three set spreads, per network: median {statistics.median(finite):.2f}x; "
          f"> 2x in {sum(f > 2 for f in fold)} of {len(fold)}; one set at 0 while another is not in "
          f"{sum(not math.isfinite(f) for f in fold)}")
    zero = [r for r in done if r["set_spread_max"] == 0]
    print(f"   all three sets at 0 (every run identical): {len(zero)}")

    # 3. underestimate
    ratios = [r["ratio_30_to_10"] for r in done if r.get("ratio_30_to_10")]
    print(f"\n3. Spread of 30 runs / spread of runs 1-10: median {statistics.median(ratios):.2f}x, "
          f"> 1.5x in {sum(x > 1.5 for x in ratios)} of {len(ratios)}, > 2x in {sum(x > 2 for x in ratios)}")
    hidden0 = [r for r in done if r["spread_1_10"] == 0 and r["spread_30"] > 0]
    print(f"   runs 1-10 all identical but not all 30: {len(hidden0)}"
          + (" (" + ", ".join(f"{r['dataset']} {r['spread_30']:.3f}%" for r in hidden0[:8]) + ")" if hidden0 else ""))
    by_size = {}
    for r in done:
        n = int(r["nodes"])
        b_ = "<100" if n < 100 else "100-1k" if n < 1000 else "1k-100k" if n < 100_000 else ">=100k"
        if r.get("ratio_30_to_10"):
            by_size.setdefault(b_, []).append(r["ratio_30_to_10"])
    for b_ in ["<100", "100-1k", "1k-100k", ">=100k"]:
        if b_ in by_size:
            print(f"   {b_:8} nodes: median ratio {statistics.median(by_size[b_]):.2f}x (n={len(by_size[b_])})")

    # 4. ranking
    top = 30
    r10 = sorted(done, key=lambda r: -r["spread_1_10"])
    r30 = sorted(done, key=lambda r: -r["spread_30"])
    other = sorted(done, key=lambda r: -r["spread_11_20"])
    names = lambda lst: {f"{r['source']}/{r['dataset']}" for r in lst[:top]}  # noqa: E731
    print(f"\n4. Top {top} by spread: runs 1-10 vs all 30 share {len(names(r10) & names(r30))}; "
          f"runs 1-10 vs 11-20 share {len(names(r10) & names(other))}")
    print(f"   Spearman of spread, runs 1-10 vs all 30: {spearmanr([r['spread_1_10'] for r in done], [r['spread_30'] for r in done])[0]:.2f}")
    print("   Top 10 by 30-run spread (rank by runs 1-10 in brackets):")
    rank10 = {id(r): i + 1 for i, r in enumerate(r10)}
    for r in r30[:10]:
        print(f"     {r['source'] + '/' + r['dataset']:45} 30 runs {r['spread_30']:7.3f}%   runs 1-10 {r['spread_1_10']:7.3f}% "
              f"[{rank10[id(r)]}]   sets {r['spread_1_10']:.2f} / {r['spread_11_20']:.2f} / {r['spread_21_30']:.2f}")


if __name__ == "__main__":
    main()
