"""Generative map distance (GMD) between the runs of Infomap, with netgamut.

For every network of the 30-run variability experiment (partition files from
run_benchmarks_cluster.py --save-partitions: one line per run with every
node's module path, e.g. "2:3") this compares the runs' partitions with the
flow-based distances of netgamut (pip install "netgamut[generate]"):

  GMD   generative map distance, in [0, 1]: 0 = the two partitions describe
        the network's flow identically, 1 = nothing in common.
  AGMS  adjusted similarity, 1 - 2 D(A,B) / (D(A,N) + D(B,N) + D(A,B)), with N
        the one-module partition: 1 = identical, 0 = no more alike than the
        trivial partition. Only comparable within one network.

Both at two levels:
  full  the whole module hierarchy (paths like 2:3:1)
  top   only the top modules (comparable with the AMI of partition_similarity.py)

Pairs: every run against the best run (lowest codelength), and all pairs of
runs when the partitions have at most --all-pairs-modules leaf modules.

netgamut's cost grows with the square of the number of leaf modules (it builds
an m x m table per partition) and of the (module A, module B) overlap cells,
so a level with more than --max-modules leaf modules, or a pair with more
than --max-modules cells, is skipped (the CSV says so). To avoid repeating
work, the node flow (PageRank for directed networks) and each run's table are
computed once and reused; the distance itself is netgamut's D_blockwise,
evaluated on the cached tables (checked equal to netgamut.generate.gmd/agmd
with --check).

Resumable: networks already in --output are skipped. Small networks first.

    python partition_distance.py --source pyg --output pdist_pyg.csv
    python partition_distance.py --network netzschleuder/karate --check
"""

from __future__ import annotations

import argparse
import csv
import gzip
import itertools
import json
import math
import os
import sys
import time
from pathlib import Path

import numpy as np

try:
    import networkx as nx
    from netgamut.generate import _flowgen, _partdist
except ImportError:
    sys.exit('partition_distance.py needs netgamut: pip install "netgamut[generate]"')

REPO_ROOT = Path(__file__).resolve().parent
LEVELS = ("full", "top")
SUMMARY_COLUMNS = [
    "source", "dataset", "nodes", "edges", "directed", "level", "runs", "best_run", "leaf_modules_min",
    "leaf_modules_max", "distinct_partitions", "d_null_mean",
    "gmd_to_best_mean", "gmd_to_best_max", "agms_to_best_mean", "agms_to_best_min",
    "pairs", "gmd_pairs_mean", "gmd_pairs_max", "agms_pairs_mean", "agms_pairs_min",
    "skipped", "seconds", "error",
]
PAIR_COLUMNS = ["source", "dataset", "level", "run_a", "run_b", "gmd", "agms", "d_null_a", "d_null_b", "cells"]


def log(msg: str) -> None:
    print(msg, flush=True)


# ------------------------------------------------------------------ input

def read_partitions(path: Path) -> tuple[str, str, list[dict]]:
    """(source, dataset, runs) from a partition file; runs are dicts with
    run, codelength and the module path of every node as a list of strings."""
    runs = []
    label = None
    with gzip.open(path, "rt", encoding="utf-8") as f:
        for line in f:
            if line.startswith("#"):
                if label is None:  # "# source/dataset v2.15.1: n nodes; ..."
                    label = line[2:].split(" v", 1)[0]
                continue
            run, _seed, cl, modules = line.rstrip("\n").split("\t")
            runs.append({"run": int(run), "codelength": float(cl), "paths": modules.split()})
    source, dataset = label.split("/", 1)
    return source, dataset, runs


def load_graph(net: Path, nodes: int, directed: bool) -> nx.Graph:
    """The benchmark link list ("u v weight", ids 0..n-1) as a networkx graph.

    Repeated rows (and u-v / v-u when undirected) are added up into one link
    with their summed weight -- the network Infomap ran on, since it sums them
    too -- so netgamut's flow (degrees or PageRank, by "weight") is Infomap's.
    Link-lists of the legacy reader hold weight 1 on distinct links.
    """
    G = nx.DiGraph() if directed else nx.Graph()
    G.add_nodes_from(range(nodes))
    if os.path.getsize(net):
        data = np.loadtxt(net, dtype=np.float64, ndmin=2)
        pairs = data[:, :2].astype(np.int64)
        weights = data[:, 2] if data.shape[1] > 2 else np.ones(len(data))
        if not directed:
            pairs = np.sort(pairs, axis=1)
        links, where = np.unique(pairs, axis=0, return_inverse=True)
        summed = np.bincount(where.ravel(), weights=weights, minlength=len(links))
        G.add_weighted_edges_from((int(u), int(v), float(w)) for (u, v), w in zip(links, summed))
    return G


def to_partition(paths: list[str], level: str) -> dict:
    """{node: path tuple}; a node Infomap did not place ("-1") gets a module of its own.

    That module is numbered -(u+1): Infomap's module numbers are positive, so it
    clashes with none, and every path stays a tuple of ints (netgamut sorts
    them; text labels mixed with numbers made it fail on unicodelang).
    """
    part = {}
    for u, s in enumerate(paths):
        if s == "-1":
            part[u] = (-(u + 1),)
            continue
        t = tuple(int(x) for x in s.split(":"))
        part[u] = t[:1] if level == "top" else t
    return part


# --------------------------------------------------------- cached netgamut

class Prepared:
    """One partition's module tree and leaf-constant table (netgamut's own
    _leaf_constants), plus each node's leaf index, ready for pairwise D."""

    def __init__(self, G, partition, p_directed, nodes):
        tree = _flowgen.ModuleTree(G, partition, p=p_directed)
        self.C, leaves, index = _partdist._leaf_constants(tree, True)
        self.m = len(leaves)
        self.p = np.array([tree.p[u] for u in nodes])
        self.leaf = np.array([index[tree.paths[u]] for u in nodes], dtype=np.int64)


def leaf_count(partition: dict) -> int:
    return len(set(partition.values()))


def blockwise_D(A: Prepared, B: Prepared, max_cells: int) -> tuple[float | None, int]:
    """D(A, B) exactly as netgamut's D_blockwise, on cached tables.
    Returns (None, cells) when the pair has more than max_cells cells."""
    mB = B.m
    cell_ids, node_cell = np.unique(A.leaf * mB + B.leaf, return_inverse=True)
    K = len(cell_ids)
    if K > max_cells:
        return None, K
    cu, cv = cell_ids // mB, cell_ids % mB
    w = np.bincount(node_cell, weights=A.p, minlength=K)
    jsd_cell = np.zeros(K)
    chunk = max(1, min(K, 512))
    for lo in range(0, K, chunk):
        hi = min(lo + chunk, K)
        X = A.C[cu[lo:hi, None], cu[None, :]]
        Y = B.C[cv[lo:hi, None], cv[None, :]]
        M = X + Y
        with np.errstate(divide="ignore", invalid="ignore"):
            tx = np.where(X > 0, X * np.log2(np.divide(2.0 * X, M, out=np.ones_like(X), where=M > 0)), 0.0)
            ty = np.where(Y > 0, Y * np.log2(np.divide(2.0 * Y, M, out=np.ones_like(Y), where=M > 0)), 0.0)
        jsd_cell[lo:hi] = 0.5 * ((tx + ty) @ w)
    jsd_cell = np.maximum(jsd_cell, 0.0)
    return math.sqrt(max(0.0, float(w @ jsd_cell))), K


def agms_of(D: float, dA: float, dB: float) -> float:
    den = dA + dB + D
    return 1.0 - (2.0 * D / den if den > 0 else 0.0)


# ----------------------------------------------------------------- network

def analyse(G, directed: bool, runs: list[dict], level: str, args, meta: dict, pair_writer) -> dict:
    started = time.perf_counter()
    nodes = sorted(G.nodes())
    parts = [to_partition(r["paths"], level) for r in runs]
    counts = [leaf_count(p) for p in parts]
    best = min(range(len(runs)), key=lambda k: runs[k]["codelength"])
    # Canonical form: every module of every level numbered in first-seen order.
    # Each node gets the numbers of all prefixes of its path (2, then 2:3), so
    # two runs are equal only when the whole hierarchy matches -- the same leaf
    # modules grouped differently above them are different maps (GMD > 0).
    canon = []
    for p in parts:
        ids = {}
        canon.append(tuple(tuple(ids.setdefault(p[u][:i], len(ids)) for i in range(1, len(p[u]) + 1))
                           for u in nodes))
    row = {
        **meta, "level": level, "runs": len(runs), "best_run": runs[best]["run"],
        "leaf_modules_min": min(counts), "leaf_modules_max": max(counts), "distinct_partitions": len(set(canon)),
    }
    if max(counts) > args.max_modules:
        row["skipped"] = f"more than {args.max_modules} leaf modules"
        return row
    p_dir = meta["_p"] if directed else None

    null = Prepared(G, {u: (1,) for u in nodes}, p_dir, nodes)
    all_pairs = max(counts) <= args.all_pairs_modules
    cache: dict[int, Prepared] = {}

    def prep(k: int) -> Prepared:
        if k in cache:
            return cache[k]
        pr = Prepared(G, parts[k], p_dir, nodes)
        if all_pairs or k == best:
            cache[k] = pr
        return pr

    d_null: dict[int, float] = {}

    def dnull(k: int, pr: Prepared) -> float:
        if k not in d_null:
            d_null[k] = blockwise_D(pr, null, 10**12)[0]
        return d_null[k]

    same = {}  # identical partitions -> distance 0 without computing
    results = {}
    skipped_pairs = 0
    pairs = [(k, best) for k in range(len(runs)) if k != best]
    if all_pairs:
        pairs = list(itertools.combinations(range(len(runs)), 2))
    B = prep(best)
    dnull(best, B)
    for a, b in pairs:
        A_, B_ = prep(a), prep(b)
        da, db = dnull(a, A_), dnull(b, B_)
        if canon[a] == canon[b]:
            D, K = 0.0, len(np.unique(A_.leaf * B_.m + B_.leaf))
        else:
            D, K = blockwise_D(A_, B_, args.max_modules)
        if D is None:
            skipped_pairs += 1
            continue
        results[(a, b)] = D
        if pair_writer is not None:
            pair_writer.writerow({"source": meta["source"], "dataset": meta["dataset"], "level": level,
                                  "run_a": runs[a]["run"], "run_b": runs[b]["run"], "gmd": D,
                                  "agms": agms_of(D, da, db), "d_null_a": da, "d_null_b": db, "cells": K})
    to_best = [(results[(a, b)], agms_of(results[(a, b)], d_null[a], d_null[b]))
               for a, b in results if best in (a, b)]
    every = [(D, agms_of(D, d_null[a], d_null[b])) for (a, b), D in results.items()]
    if to_best:
        row.update(gmd_to_best_mean=np.mean([d for d, _ in to_best]), gmd_to_best_max=max(d for d, _ in to_best),
                   agms_to_best_mean=np.mean([s for _, s in to_best]), agms_to_best_min=min(s for _, s in to_best))
    if all_pairs and every:
        row.update(pairs=len(every), gmd_pairs_mean=np.mean([d for d, _ in every]), gmd_pairs_max=max(d for d, _ in every),
                   agms_pairs_mean=np.mean([s for _, s in every]), agms_pairs_min=min(s for _, s in every))
    row["d_null_mean"] = np.mean(list(d_null.values()))
    if skipped_pairs:
        row["skipped"] = f"{skipped_pairs} pairs with more than {args.max_modules} cells"
    row["seconds"] = round(time.perf_counter() - started, 2)
    return row


def check(G, directed: bool, runs: list[dict], meta: dict) -> None:
    """Cached computation vs netgamut.generate.gmd / agmd on a few pairs."""
    from netgamut.generate import agmd, gmd
    nodes = sorted(G.nodes())
    p_dir = meta["_p"] if directed else None
    worst = 0.0
    for level in LEVELS:
        parts = [to_partition(r["paths"], level) for r in runs[:4]]
        null = Prepared(G, {u: (1,) for u in nodes}, p_dir, nodes)
        for a, b in itertools.combinations(range(len(parts)), 2):
            A_, B_ = Prepared(G, parts[a], p_dir, nodes), Prepared(G, parts[b], p_dir, nodes)
            D = blockwise_D(A_, B_, 10**12)[0]
            s = agms_of(D, blockwise_D(A_, null, 10**12)[0], blockwise_D(B_, null, 10**12)[0])
            D_ref, s_ref = gmd(G, parts[a], parts[b]), 1 - agmd(G, parts[a], parts[b])
            worst = max(worst, abs(D - D_ref), abs(s - s_ref))
    log(f"  check against netgamut: largest difference {worst:.2e}")
    if worst > 1e-9:
        raise RuntimeError(f"cached distances differ from netgamut by {worst:.2e}")


# -------------------------------------------------------------------- main

def done_networks(path: Path) -> set[tuple[str, str]]:
    if not path.exists() or path.stat().st_size == 0:
        return set()
    with open(path, newline="", encoding="utf-8") as f:
        return {(r["source"], r["dataset"]) for r in csv.DictReader(f) if not r["error"]}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--partitions", type=Path, default=Path("var30_partitions"),
                        help="folder with <source>/<network>__v<version>.txt.gz (default: var30_partitions)")
    parser.add_argument("--version", default="2.15.1",
                        help="Infomap version whose partition files are read (default: 2.15.1), "
                             "e.g. columnar-e423edb")
    parser.add_argument("--data-root", type=Path, default=None,
                        help="folder holding infomap_input/ (default: as compute_features.py)")
    parser.add_argument("--source", action="append", help="only this source (repeatable)")
    parser.add_argument("--network", action="append", help="only this source/dataset (repeatable)")
    parser.add_argument("--network-file", type=Path,
                        help="only the networks listed in this CSV (columns source, dataset)")
    parser.add_argument("--output", type=Path, default=Path("pdist_summary.csv"))
    parser.add_argument("--pairs-output", type=Path, default=None,
                        help="also write every compared pair (default: <output stem>_pairs.csv)")
    parser.add_argument("--max-modules", type=int, default=20000,
                        help="skip a level with more leaf modules, or a pair with more cells, than this")
    parser.add_argument("--all-pairs-modules", type=int, default=2000,
                        help="compare all pairs of runs when the partitions have at most this many leaf modules")
    parser.add_argument("--max-nodes", type=int, default=None, help="only networks with at most this many nodes")
    parser.add_argument("--limit", type=int, default=None, help="at most this many networks (testing)")
    parser.add_argument("--check", action="store_true", help="compare with netgamut.generate.gmd/agmd and stop")
    parser.add_argument("--reader", choices=["netgamut", "legacy"], default="netgamut",
                        help="which link-lists the partitions were found on: netgamut -> infomap_input_v2 "
                             "(default), legacy -> infomap_input (the first, unweighted runs)")
    args = parser.parse_args()

    sys.path.insert(0, str(REPO_ROOT))
    from compute_features import resolve_data_root
    from run_benchmarks_cluster import READERS, sanitize
    data_root = resolve_data_root(args.data_root)
    input_root = data_root / READERS[args.reader]["input"]
    wanted = set(args.network or [])
    if args.network_file:
        with open(args.network_file, newline="", encoding="utf-8") as f:
            wanted |= {f"{r['source']}/{r['dataset']}" for r in csv.DictReader(f)}
    pairs_path = args.pairs_output or args.output.with_name(args.output.stem + "_pairs.csv")

    files = []
    for f in sorted(args.partitions.glob(f"*/*__v{args.version}.txt.gz")):
        if args.source and f.parent.name not in args.source:
            continue
        files.append(f)
    # sort by size: the partition file's header names the node count
    def nodes_of(f: Path) -> int:
        with gzip.open(f, "rt", encoding="utf-8") as h:
            first = h.readline()
        try:
            return int(first.split(": ", 1)[1].split(" nodes", 1)[0])
        except (IndexError, ValueError):
            return 0
    files.sort(key=nodes_of)
    done = set() if args.check else done_networks(args.output)
    log(f"{len(files)} partition files; {len(done)} networks already in {args.output}; networks from {input_root}")

    new_out = not args.output.exists() or args.output.stat().st_size == 0
    new_pairs = not pairs_path.exists() or pairs_path.stat().st_size == 0
    out = None if args.check else open(args.output, "a", newline="", encoding="utf-8")
    pout = None if args.check else open(pairs_path, "a", newline="", encoding="utf-8")
    writer = csv.DictWriter(out, fieldnames=SUMMARY_COLUMNS, extrasaction="ignore") if out else None
    pwriter = csv.DictWriter(pout, fieldnames=PAIR_COLUMNS) if pout else None
    if writer and new_out:
        writer.writeheader()
    if pwriter and new_pairs:
        pwriter.writeheader()

    count = 0
    for f in files:
        n_nodes = nodes_of(f)
        if args.max_nodes is not None and n_nodes > args.max_nodes:
            continue
        source, dataset, runs = read_partitions(f)
        if wanted and f"{source}/{dataset}" not in wanted:
            continue
        if (source, dataset) in done:
            continue
        if args.limit is not None and count >= args.limit:
            break
        count += 1
        net = input_root / source / f"{sanitize(dataset)}.net"
        meta = {"source": source, "dataset": dataset, "nodes": n_nodes}
        log(f"[{source}/{dataset}] {n_nodes} nodes, {len(runs)} runs ...")
        started = time.perf_counter()
        try:
            info = json.loads(net.with_suffix(".json").read_text(encoding="utf-8"))
            directed = bool(info["directed"])
            G = load_graph(net, info["nodes"], directed)
            if G.number_of_nodes() != len(runs[0]["paths"]):
                raise ValueError(f"network has {G.number_of_nodes()} nodes, the partitions {len(runs[0]['paths'])}")
            meta.update(edges=G.number_of_edges(), directed=directed)
            meta["_p"] = _flowgen.stationary_flows(G) if directed else None
            if args.check:
                check(G, directed, runs, meta)
                continue
            for level in LEVELS:
                row = analyse(G, directed, runs, level, args, meta, pwriter)
                writer.writerow(row)
                log(f"  {level}: {row['leaf_modules_max']} leaf modules, {row['distinct_partitions']} different partitions, "
                    f"GMD to best mean {row.get('gmd_to_best_mean', float('nan')):.4f}, "
                    f"AGMS {row.get('agms_to_best_mean', float('nan')):.3f}"
                    + (f" [{row['skipped']}]" if row.get("skipped") else "") + f" ({row.get('seconds', 0)} s)")
        except Exception as exc:  # recorded; the network is retried on the next run
            log(f"  failed: {exc!r}")
            if writer:
                writer.writerow({**meta, "level": "", "error": repr(exc)[:300],
                                 "seconds": round(time.perf_counter() - started, 2)})
        if out:
            out.flush()
            pout.flush()
    if out:
        out.close()
        pout.close()
    log(f"\n{count} networks done. Results in {args.output} and {pairs_path}")


if __name__ == "__main__":
    main()
