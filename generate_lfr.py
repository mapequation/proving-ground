"""Synthetic LFR benchmark networks, to separate network size from density.

In the real networks, size and density go together (Spearman -0.95 between
nodes and density), so no model can say which of the two makes a network hard
for Infomap. Here they are set independently, on a grid:

    n   nodes            1,000  3,000  10,000  30,000  100,000
    k   average degree   5  10  20  40        (density = k / (n - 1))
    mu  mixing           0.2  0.4  0.6        (share of a node's links leaving its module)
    3 seeds per combination                    -> 5 x 4 x 3 x 3 = 180 networks

At equal k, a larger n is a sparser network; at equal n, a larger k a denser
one. Everything else is held fixed: maximum degree 2k (degree exponent t1 = 2,
the same shape of degree distribution at every k), and planted modules of 20
to 100 nodes (size exponent t2 = 1), so the module size depends neither on n
nor on k. (With maximum degree 3k, a hub at k = 40, mu = 0.2 has up to 96
links inside its module, which modules of at most 100 nodes can hardly hold:
the generator then ran for an hour or enlarged the modules on its own.)

Generator: netgamut.generate.lfr, which runs the LFR authors' own C++ code
(Lancichinetti, Fortunato & Radicchi 2008; github.com/andrealancichinetti/
LFRbenchmarks at a pinned commit, compiled once). The same seed gives the same
network, byte for byte. Needs a C++ compiler (on the cluster: ml load GCC).

Writes, per network, into <data-root>/infomap_input_v2/lfr/ -- the folder
run_benchmarks_cluster.py and compute_features.py read the "lfr" source from:

    <name>.net        link list "u v 1", nodes 0..n-1 (undirected, unweighted)
    <name>.json       sizes and the generator's settings, as for real networks
    <name>.planted    the planted module of node 0, 1, 2, ... (one per line)

Resumable: networks whose .json exists are skipped.

    python generate_lfr.py                  # the whole grid
    python generate_lfr.py --max-nodes 3000 # the small part (a test)
    python generate_lfr.py --list           # print the grid, generate nothing
"""

from __future__ import annotations

import argparse
import collections
import itertools
import json
import sys
import time
from pathlib import Path

NODES = [1_000, 3_000, 10_000, 30_000, 100_000]
DEGREES = [5, 10, 20, 40]
MIXING = [0.2, 0.4, 0.6]
SEEDS = [1, 2, 3]
MAXK_FACTOR = 2          # maximum degree = 2 x average degree (3x made the densest corner infeasible)
MIN_MODULE, MAX_MODULE = 20, 100
T1, T2 = 2.0, 1.0        # LFR defaults: degree and module-size exponents


def network_name(n: int, k: int, mu: float, seed: int) -> str:
    return f"lfr_n{n}_k{k}_mu{mu}_s{seed}"


def grid(max_nodes: int | None = None):
    for n, k, mu, seed in itertools.product(NODES, DEGREES, MIXING, SEEDS):
        if max_nodes is None or n <= max_nodes:
            yield n, k, mu, seed


def generate(n: int, k: int, mu: float, seed: int, folder: Path) -> dict:
    from netgamut.generate import lfr
    from netgamut.generate._lfr import COMMIT, REPOSITORY

    started = time.perf_counter()
    net = lfr(n, k, MAXK_FACTOR * k, mu=mu, t1=T1, t2=T2, minc=MIN_MODULE, maxc=MAX_MODULE,
              seed=seed, progress=False, timeout=1800)
    # Distinct undirected links; the generator writes each once per direction.
    links = sorted({(min(u, v), max(u, v)) for u, v, _ in net._links()})
    name = network_name(n, k, mu, seed)
    path = folder / f"{name}.net"
    part = path.with_suffix(".net.part")
    with open(part, "w", encoding="utf-8") as f:
        for u, v in links:
            f.write(f"{u} {v} 1\n")
    part.replace(path)

    module = net.partition
    nodes = len(module)
    with open(folder / f"{name}.planted", "w", encoding="utf-8") as f:
        f.writelines(f"{module[u]}\n" for u in range(nodes))
    external = sum(module[u] != module[v] for u, v in links) / len(links)
    sizes = collections.Counter(module.values())
    meta = {
        "status": "ok", "directed": False, "nodes": nodes, "edges": len(links), "rows": len(links),
        "weighted": False, "total_weight": float(len(links)), "self_loop_rows": sum(u == v for u, v in links),
        "nonpositive_weight_rows": 0, "reader": "lfr",
        "lfr": {"n": n, "k": k, "maxk": MAXK_FACTOR * k, "mu": mu, "t1": T1, "t2": T2,
                "minc": MIN_MODULE, "maxc": MAX_MODULE, "seed": seed,
                "source": f"github.com/{REPOSITORY}@{COMMIT}"},
        "realised": {"mean_degree": 2 * len(links) / nodes, "mu": external, "modules": len(sizes),
                     "module_size_min": min(sizes.values()), "module_size_max": max(sizes.values()),
                     "modules_as_set": MIN_MODULE <= min(sizes.values()) and max(sizes.values()) <= MAX_MODULE},
        "seconds": round(time.perf_counter() - started, 2),
    }
    # The .json last: it marks the network as complete.
    (folder / f"{name}.json").write_text(json.dumps(meta), encoding="utf-8")
    return meta


def main() -> None:
    sys.stdout.reconfigure(line_buffering=True)
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data-root", type=Path, default=None,
                        help="folder holding infomap_input_v2/ (default: as compute_features.py)")
    parser.add_argument("--max-nodes", type=int, default=None, help="only networks with at most this many nodes")
    parser.add_argument("--list", action="store_true", help="print the grid and stop")
    args = parser.parse_args()

    todo = list(grid(args.max_nodes))
    if args.list:
        for n, k, mu, seed in todo:
            print(f"{network_name(n, k, mu, seed)}  density {k / (n - 1):.2e}")
        print(f"{len(todo)} networks")
        return

    from compute_features import resolve_data_root
    from run_benchmarks_cluster import READERS

    import netgamut
    data_root = resolve_data_root(args.data_root)
    if netgamut.CACHE_ENV_VAR not in __import__("os").environ:
        netgamut.set_cache_dir(data_root / READERS["netgamut"]["cache"])
    folder = data_root / READERS["netgamut"]["input"] / "lfr"
    folder.mkdir(parents=True, exist_ok=True)
    print(f"{len(todo)} networks into {folder}")
    done = 0
    for n, k, mu, seed in todo:
        name = network_name(n, k, mu, seed)
        if (folder / f"{name}.json").exists():
            continue
        print(f"[{name}] ...", end=" ")
        try:
            meta = generate(n, k, mu, seed, folder)
            r = meta["realised"]
            print(f"{meta['edges']} links, mean degree {r['mean_degree']:.1f}, mu {r['mu']:.2f}, "
                  f"{r['modules']} modules, {meta['seconds']} s")
            done += 1
        except Exception as exc:
            print(f"failed: {exc!r}")
    print(f"\n{done} networks generated.")


if __name__ == "__main__":
    main()
