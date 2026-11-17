"""How similar are the partitions Infomap finds in repeated runs? (AMI)

Reads the partitions saved by run_benchmarks_cluster.py --save-partitions
(<dir>/<source>/<network>__v<version>.txt.gz: one line per run with run, seed,
codelength and the top-level module of every node) and compares every pair
of runs of a network with the adjusted mutual information (AMI).

Writes two CSVs:

- one row per network and version (--output): mean / min / median pairwise
  AMI, mean / min AMI to the best run (lowest codelength), number of distinct
  partitions, module counts;
- one row per run (--runs-output): its codelength, module count and AMI to
  the best run.

AMI (Vinh, Epps & Bailey 2010), with the arithmetic mean of the entropies as
normaliser (scikit-learn's default):

    AMI(U, V) = (MI - E[MI]) / ((H(U) + H(V)) / 2 - E[MI])

E[MI] is the mutual information expected when the nodes are shuffled at
random while both partitions keep their module sizes. Its textbook form sums
over every pair of modules (and every possible overlap), which is billions of
terms for partitions with tens of thousands of modules. Each term depends
only on the two module sizes, so here the sum runs over pairs of *distinct*
sizes, weighted by how many modules have them: the same value, exactly, at a
tiny fraction of the cost. --check compares the results with scikit-learn on
small networks.

Conventions (as in scikit-learn): identical partitions have AMI 1 (also when
both put every node in one module, where the formula is 0/0); a one-module
partition against any other has AMI 0. Only the top-level modules were saved,
so finer levels of Infomap's hierarchy are not compared.

    python partition_similarity.py variability/runs10/partitions
    python partition_similarity.py variability/runs10/partitions --check 2000
"""

from __future__ import annotations

import argparse
import csv
import gzip
import itertools
import math
import statistics
import sys
import time
from pathlib import Path

import numpy as np

OUTPUT = Path("variability/runs10/analysis/var_ami.csv")
RUNS_OUTPUT = Path("variability/runs10/analysis/var_ami_runs.csv")
COLUMNS = [
    "source", "dataset", "version", "nodes", "runs", "pairs",
    "distinct_partitions", "modules_min", "modules_max", "one_module_runs",
    "ami_mean", "ami_min", "ami_median", "ami_to_best_mean", "ami_to_best_min",
    "seconds",
]
RUN_COLUMNS = ["source", "dataset", "version", "run", "codelength", "modules", "is_best", "ami_to_best"]


def read_partitions(path: Path) -> tuple[str, str, str, list[dict]]:
    """(source, dataset, version, runs) of one saved partition file."""
    with gzip.open(path, "rt", encoding="utf-8") as f:
        header = f.readline()
        # "# <source>/<dataset> v<version>: <n> nodes; ..."
        name, version = header[2:].split(":")[0].rsplit(" v", 1)
        source, dataset = name.split("/", 1)
        runs = []
        for line in f:
            run, seed, codelength, modules = line.rstrip("\n").split("\t")
            # Older files hold the top module ("2"), newer ones the module
            # path ("2:3"); only the top module is compared.
            labels = np.array([m.split(":", 1)[0] for m in modules.split()], dtype=np.int64)
            runs.append({"run": int(run), "codelength": float(codelength), "labels": canonical(labels)})
    return source, dataset, version, runs


def canonical(labels: np.ndarray) -> np.ndarray:
    """Module ids renumbered 0, 1, 2, ... in order of first appearance, so
    two runs that found the same partition get identical arrays."""
    _, first, inverse = np.unique(labels, return_index=True, return_inverse=True)
    order = np.empty(len(first), dtype=np.int64)
    order[np.argsort(first)] = np.arange(len(first))
    return order[inverse]


class LogFactorial:
    """log(k!) for k = 0..n, from a cumulative sum (exact up to rounding)."""

    def __init__(self, n: int):
        self.table = np.concatenate([[0.0], np.cumsum(np.log(np.arange(1, n + 1, dtype=np.float64)))])

    def __call__(self, k):
        return self.table[k]


def entropy(sizes: np.ndarray, n: int) -> float:
    p = sizes / n
    return float(-(p * np.log(p)).sum())


def mutual_information(u: np.ndarray, v: np.ndarray, n: int) -> float:
    """MI from the module pairs that actually share nodes."""
    kv = int(v.max()) + 1
    cells, nij = np.unique(u * kv + v, return_counts=True)  # one entry per (module of u, module of v)
    a = np.bincount(u)[cells // kv]
    b = np.bincount(v)[cells % kv]
    return float((nij / n * (math.log(n) + np.log(nij) - np.log(a) - np.log(b))).sum())


def expected_mutual_information(sizes_u: np.ndarray, sizes_v: np.ndarray, n: int, lf: LogFactorial) -> float:
    """E[MI] under random relabelling with fixed module sizes (Vinh et al.
    2010, eq. 24a), summed over pairs of distinct module sizes."""
    au, cu = np.unique(sizes_u, return_counts=True)
    bv, cv = np.unique(sizes_v, return_counts=True)
    total = 0.0
    log_n = math.log(n)
    for a, ca in zip(au.tolist(), cu.tolist()):
        # every overlap size nij for every distinct size b, as one flat vector
        lo = np.maximum(1, a + bv - n)
        hi = np.minimum(a, bv)
        lengths = hi - lo + 1
        keep = lengths > 0
        if not keep.any():
            continue
        b = np.repeat(bv[keep], lengths[keep])
        weight = np.repeat(cv[keep], lengths[keep]).astype(np.float64)
        starts = np.repeat(lo[keep], lengths[keep])
        offsets = np.arange(len(b)) - np.repeat(np.cumsum(lengths[keep]) - lengths[keep], lengths[keep])
        nij = starts + offsets
        # hypergeometric probability of overlap nij
        log_p = (lf(a) + lf(b) + lf(n - a) + lf(n - b)
                 - lf(n) - lf(nij) - lf(a - nij) - lf(b - nij) - lf(n - a - b + nij))
        term = nij / n * (log_n + np.log(nij) - math.log(a) - np.log(b)) * np.exp(log_p)
        total += ca * float((weight * term).sum())
    return total


def ami(u: np.ndarray, v: np.ndarray, lf: LogFactorial, cache: dict) -> float:
    if np.array_equal(u, v):
        return 1.0
    n = len(u)
    su, sv = np.bincount(u), np.bincount(v)
    if len(su) == 1 or len(sv) == 1:
        return 0.0  # one side is a single module: no information shared
    hu, hv = entropy(su, n), entropy(sv, n)
    mi = mutual_information(u, v, n)
    # E[MI] only depends on the two size profiles, which repeat between runs.
    key = (np.sort(su).tobytes(), np.sort(sv).tobytes())
    if key not in cache:
        cache[key] = cache[key[::-1]] = expected_mutual_information(su, sv, n, lf)
    emi = cache[key]
    denominator = (hu + hv) / 2 - emi
    if denominator <= 0:
        return 1.0 if mi >= emi else 0.0
    return (mi - emi) / denominator


def analyse(path: Path) -> tuple[dict, list[dict]]:
    started = time.perf_counter()
    source, dataset, version, runs = read_partitions(path)
    n = len(runs[0]["labels"])
    lf = LogFactorial(n)
    cache: dict = {}
    distinct: list[np.ndarray] = []
    for r in runs:
        r["modules"] = int(r["labels"].max()) + 1
        if not any(np.array_equal(r["labels"], d) for d in distinct):
            distinct.append(r["labels"])

    pair = {}
    for i, j in itertools.combinations(range(len(runs)), 2):
        pair[i, j] = pair[j, i] = ami(runs[i]["labels"], runs[j]["labels"], lf, cache)
    values = [pair[i, j] for i, j in itertools.combinations(range(len(runs)), 2)]

    best = min(range(len(runs)), key=lambda k: runs[k]["codelength"])  # first of ties
    to_best = [pair[best, k] for k in range(len(runs)) if k != best]
    modules = [r["modules"] for r in runs]
    row = {
        "source": source, "dataset": dataset, "version": version, "nodes": n,
        "runs": len(runs), "pairs": len(values), "distinct_partitions": len(distinct),
        "modules_min": min(modules), "modules_max": max(modules),
        "one_module_runs": sum(m == 1 for m in modules),
        "ami_mean": statistics.fmean(values) if values else "",
        "ami_min": min(values) if values else "",
        "ami_median": statistics.median(values) if values else "",
        "ami_to_best_mean": statistics.fmean(to_best) if to_best else "",
        "ami_to_best_min": min(to_best) if to_best else "",
        "seconds": round(time.perf_counter() - started, 3),
    }
    run_rows = [
        {"source": source, "dataset": dataset, "version": version, "run": r["run"],
         "codelength": r["codelength"], "modules": r["modules"], "is_best": k == best,
         "ami_to_best": 1.0 if k == best else pair[best, k]}
        for k, r in enumerate(runs)
    ]
    return row, run_rows


def check_against_sklearn(files: list[Path], max_nodes: int) -> None:
    """Every pairwise AMI of the networks with <= max_nodes nodes, here and
    in scikit-learn; prints the largest difference."""
    try:
        from sklearn.metrics import adjusted_mutual_info_score
    except ImportError:
        sys.exit("--check needs scikit-learn")
    worst, count, networks = 0.0, 0, 0
    worst_where = ""
    for path in files:
        source, dataset, version, runs = read_partitions(path)
        n = len(runs[0]["labels"])
        if n > max_nodes:
            continue
        networks += 1
        lf, cache = LogFactorial(n), {}
        for i, j in itertools.combinations(range(len(runs)), 2):
            u, v = runs[i]["labels"], runs[j]["labels"]
            ours = ami(u, v, lf, cache)
            theirs = adjusted_mutual_info_score(u, v)
            count += 1
            if abs(ours - theirs) > worst:
                worst, worst_where = abs(ours - theirs), f"{source}/{dataset} runs {i + 1}-{j + 1}: {ours} vs {theirs}"
    print(f"Checked {count} run pairs on {networks} networks (<= {max_nodes} nodes) against scikit-learn")
    print(f"Largest difference: {worst:.3g}" + (f" ({worst_where})" if worst_where else ""))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("partitions", type=Path, help="folder written by --save-partitions")
    parser.add_argument("--output", type=Path, default=OUTPUT)
    parser.add_argument("--runs-output", type=Path, default=RUNS_OUTPUT)
    parser.add_argument("--check", type=int, metavar="MAX_NODES",
                        help="only compare with scikit-learn on networks up to this many nodes")
    args = parser.parse_args()

    files = sorted(args.partitions.glob("*/*.txt.gz"))
    if not files:
        sys.exit(f"No partition files under {args.partitions}")
    if args.check:
        check_against_sklearn(files, args.check)
        return

    with open(args.output, "w", newline="", encoding="utf-8") as out, \
            open(args.runs_output, "w", newline="", encoding="utf-8") as runs_out:
        writer = csv.DictWriter(out, fieldnames=COLUMNS)
        run_writer = csv.DictWriter(runs_out, fieldnames=RUN_COLUMNS)
        writer.writeheader()
        run_writer.writeheader()
        for k, path in enumerate(files, 1):
            row, run_rows = analyse(path)
            writer.writerow(row)
            run_writer.writerows(run_rows)
            print(f"[{k}/{len(files)}] {row['source']}/{row['dataset']}: {row['nodes']} nodes, "
                  f"mean AMI {row['ami_mean']:.4f}, {row['distinct_partitions']} distinct, {row['seconds']} s",
                  flush=True)
    print(f"Wrote {args.output} and {args.runs_output}")


if __name__ == "__main__":
    main()
