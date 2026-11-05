"""Compute structural properties of every converted benchmark network.

Reads the Infomap link-lists that run_benchmarks_cluster.py wrote under
<data-root>/infomap_input (only networks whose conversion finished, i.e.
whose .json says "status": "ok") and writes one row per network to a CSV,
keyed by (source, dataset) exactly like the benchmark results, so the two can
be joined -- e.g. by generate_report.py for the 2D comparison plot.

Cheap properties are exact; the two path-based ones are approximations
(see FEATURE_COLUMNS). Directed networks are analysed as directed where that
matters (reciprocity, strong components, assortativity) and as undirected
for clustering, cores and path lengths.

Like the benchmark it is resumable (networks already in the output CSV are
skipped) and writes each row as soon as it is computed.

    python compute_features.py                       # all converted networks
    python compute_features.py --source snap --limit 5
    python compute_features.py --data-root Networks  # local test
    python compute_features.py --add-columns         # fill newer columns into the existing CSV

Needs python-igraph (pip install igraph) and numpy.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import random
import statistics
import sys
import time
import zlib
from pathlib import Path

import numpy as np

try:
    import igraph as ig
except ImportError:
    sys.exit("compute_features.py needs python-igraph: pip install igraph")

from run_benchmarks_cluster import DEFAULT_DATA_ROOT, SOURCES, log, sanitize

REPO_ROOT = Path(__file__).resolve().parent
DEFAULT_OUTPUT_CSV = REPO_ROOT / "network_features.csv"

# BFS start nodes for the sampled average shortest path length.
PATH_SAMPLES = 100
# Extra double sweeps (from random start nodes) for the diameter lower bound.
DIAMETER_SWEEPS = 4
# Wall-clock budget (s) for the sampled path measures of one network; when it
# runs out, the samples done so far are used (path_samples says how many).
PATH_SECONDS = 300

FEATURE_COLUMNS = [
    "source",
    "dataset",
    "domain",                   # first label of the catalog entry's "domains" (shared vocabulary)
    "domain_all",               # all of them, "; "-separated (vocabularies differ per source)
    "directed",
    "nodes",
    "edges",
    "density",
    "avg_degree",               # mean total degree (in + out for directed)
    "max_degree",
    "degree_heterogeneity",     # <k^2> / <k>^2; 1 for regular graphs, large for hubs
    "self_loops",
    "reciprocity",              # directed only: share of edges whose reverse also exists
    "components",               # weakly connected components
    "largest_component_share",  # share of nodes in the largest (weak) component
    "largest_scc_share",        # directed only: share of nodes in the largest strong component
    "dangling_share",           # share of nodes without outgoing links (0 for undirected)
    "dangling_flow",            # share of the random walker's flow on those nodes (PageRank, 0.15 teleportation)
    "degree_assortativity",
    "transitivity",             # global clustering coefficient (undirected view)
    "avg_local_clustering",     # mean local clustering, 0 for nodes of degree < 2
    "max_kcore",
    "diameter_lower_bound",     # double-sweep BFS in the largest component (undirected view)
    "avg_path_length_sampled",  # mean BFS distance from sampled start nodes (same component)
    "path_samples",
    "compute_seconds",
    "errors",
]


def domain_labels(dataset) -> list[str]:
    """Domain / category labels of a catalog entry; each source names them differently."""
    for attr in ("domains", "category_names", "tags", "categories"):
        value = getattr(dataset, attr, None)
        if value:
            return [str(v) for v in (value if isinstance(value, (list, tuple)) else [value])]
    return []


def converted_networks(data_root: Path, source_names: list[str]):
    """(source, catalog entry, .net path, .json record) for every finished conversion."""
    for source_name in source_names:
        folder = data_root / "infomap_input" / source_name
        if not folder.is_dir():
            continue
        try:
            catalog = list(SOURCES[source_name].datasets())
        except Exception as exc:
            log(f"[{source_name}] could not list catalog: {exc}")
            continue
        for dataset in catalog:
            net = folder / f"{sanitize(dataset.name)}.net"
            meta_path = net.with_suffix(".json")
            if not (net.exists() and meta_path.exists()):
                continue
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            if meta.get("status") == "ok":
                yield source_name, dataset, net, meta


def load_graph(net: Path, nodes: int, directed: bool) -> ig.Graph:
    """The link-list ("u v weight" with ids 0..n-1) as an igraph graph."""
    if os.path.getsize(net) == 0:
        return ig.Graph(n=nodes, directed=directed)
    pairs = np.loadtxt(net, usecols=(0, 1), dtype=np.int64, ndmin=2)
    return ig.Graph(n=nodes, edges=pairs.tolist(), directed=directed)


def finite(value):
    """NaN / inf (e.g. assortativity of a regular graph) as an empty cell."""
    if value is None:
        return ""
    if isinstance(value, float) and not np.isfinite(value):
        return ""
    return value


# Teleportation probability of Infomap's random walker on directed networks.
TELEPORTATION = 0.15
# Columns that --add-columns can fill into an existing CSV (cheap to compute).
ADDABLE_COLUMNS = ["dangling_share", "dangling_flow"]


def dangling_measures(g: ig.Graph, directed: bool) -> dict:
    """Dangling nodes: nodes without outgoing links (dead ends for a random walker).

    dangling_share: their share of all nodes. dangling_flow: the share of the
    walker's time spent on them, i.e. the PageRank mass on dangling nodes with
    Infomap's directed flow model (follow a link with 0.85, jump to a uniformly
    random node with 0.15; from a dangling node always jump). The walker then
    jumps at random with probability 0.15 + 0.85 * dangling_flow per step.
    A self-loop counts as an outgoing link. Undirected networks have none (every
    node of the benchmarked network has a link, usable both ways): both 0.
    """
    n = g.vcount()
    if not directed or n == 0:
        return {"dangling_share": 0.0, "dangling_flow": 0.0}
    dangling = np.asarray(g.outdegree()) == 0
    if not dangling.any():
        return {"dangling_share": 0.0, "dangling_flow": 0.0}
    flow = np.asarray(g.pagerank(directed=True, damping=1 - TELEPORTATION))
    return {
        "dangling_share": float(dangling.mean()),
        "dangling_flow": float(flow[dangling].sum() / flow.sum()),
    }


def path_measures(core: ig.Graph, rng: random.Random, deadline: float) -> tuple[int, float | None, int]:
    """Diameter lower bound and sampled mean distance in a connected graph.

    Double sweep: BFS from a node, then BFS from the farthest node found; the
    largest eccentricity seen is a lower bound of the diameter (often exact).
    The mean distance averages BFS distances from up to PATH_SAMPLES random
    start nodes. Both stop early at *deadline*.
    """
    n = core.vcount()
    if n < 2:
        return 0, None, 0

    def farthest(v: int) -> tuple[int, int]:
        dist = core.distances(source=[v])[0]
        far = max(range(n), key=dist.__getitem__)
        return far, int(dist[far])

    best = 0
    # The highest-degree node is a good first start; random ones add coverage.
    starts = [int(np.argmax(core.degree()))] + [rng.randrange(n) for _ in range(DIAMETER_SWEEPS)]
    for start in starts:
        if time.perf_counter() > deadline:
            break
        far, _ = farthest(start)
        _, ecc = farthest(far)
        best = max(best, ecc)

    sums, count = 0.0, 0
    samples = 0
    for v in rng.sample(range(n), min(PATH_SAMPLES, n)):
        if time.perf_counter() > deadline:
            break
        dist = core.distances(source=[v])[0]
        sums += sum(dist)
        count += n - 1
        samples += 1
    return best, (sums / count if count else None), samples


def compute(source_name: str, dataset, net: Path, meta: dict, path_seconds: float) -> dict:
    started = time.perf_counter()
    directed = bool(meta["directed"])
    labels = domain_labels(dataset)
    row = dict.fromkeys(FEATURE_COLUMNS, "")
    row.update(
        source=source_name,
        dataset=dataset.name,
        domain=labels[0] if labels else "",
        domain_all="; ".join(labels),
        directed=directed,
    )

    g = load_graph(net, meta["nodes"], directed)
    n, m = g.vcount(), g.ecount()
    deg = np.asarray(g.degree(), dtype=float)  # total degree; a self-loop counts twice
    mean_k = deg.mean() if n else 0.0
    row.update(
        nodes=n,
        edges=m,
        density=g.density(loops=False),
        avg_degree=mean_k,
        max_degree=int(deg.max()) if n else 0,
        degree_heterogeneity=float((deg**2).mean() / mean_k**2) if mean_k else "",
        self_loops=int(sum(g.is_loop())),
        reciprocity=g.reciprocity(ignore_loops=True) if directed else "",
    )

    weak = g.connected_components(mode="weak")
    row.update(
        components=len(weak),
        largest_component_share=max(weak.sizes()) / n if n else "",
        largest_scc_share=max(g.connected_components(mode="strong").sizes()) / n if directed and n else "",
        degree_assortativity=finite(g.assortativity_degree(directed=directed)),
    )
    row.update(dangling_measures(g, directed))

    # Clustering, cores and paths on the simple undirected view.
    u = g.as_undirected(mode="collapse") if directed else g.copy()
    u.simplify(multiple=True, loops=True)
    row.update(
        transitivity=finite(u.transitivity_undirected()),
        avg_local_clustering=finite(u.transitivity_avglocal_undirected(mode="zero")),
        max_kcore=max(u.coreness()) if n else 0,
    )

    core = weak.giant() if directed else u.connected_components().giant()
    if directed:
        core = core.as_undirected(mode="collapse")
        core.simplify(multiple=True, loops=True)
    rng = random.Random(zlib.crc32(f"{source_name}/{dataset.name}".encode()))
    diameter, avg_path, samples = path_measures(core, rng, time.perf_counter() + path_seconds)
    row.update(diameter_lower_bound=diameter, avg_path_length_sampled=finite(avg_path), path_samples=samples)

    row["compute_seconds"] = round(time.perf_counter() - started, 3)
    return row


def done_rows(output: Path) -> set[tuple[str, str]]:
    if not output.exists() or output.stat().st_size == 0:
        return set()
    with open(output, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        if reader.fieldnames != FEATURE_COLUMNS:
            sys.exit(f"{output} has a different column layout; fill in new columns with --add-columns, "
                     "or pass a new --output file name")
        # Rows that failed are computed again on the next run.
        return {(r["source"], r["dataset"]) for r in reader if not r["errors"]}


def add_columns(output: Path, data_root: Path, source_names: list[str], recompute: bool) -> None:
    """Fill ADDABLE_COLUMNS into an existing features CSV, keeping all other values.

    Only rows where a new column is empty are computed (all rows with
    *recompute*); rows of other sources and failed rows are kept unchanged.
    The table is written to a temporary file and replaces *output* only at the
    end, so an interrupted job leaves the old CSV as it was (rerun to finish).
    """
    if not output.exists():
        sys.exit(f"{output} does not exist")
    with open(output, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        old_columns = reader.fieldnames or []
        rows = list(reader)
    unknown = [c for c in old_columns if c not in FEATURE_COLUMNS]
    if unknown:
        sys.exit(f"{output} has columns this script does not know: {unknown}")
    missing = [c for c in FEATURE_COLUMNS if c not in old_columns and c not in ADDABLE_COLUMNS]
    if missing:
        sys.exit(f"{output} lacks columns that --add-columns cannot fill: {missing}")

    todo = {
        (r["source"], r["dataset"]): r for r in rows
        if not r.get("errors") and r["source"] in source_names
        and (recompute or any(r.get(c, "") == "" for c in ADDABLE_COLUMNS))
    }
    print(f"{len(rows)} rows in {output}; filling {', '.join(ADDABLE_COLUMNS)} for {len(todo)} of them")
    done, seconds = 0, []
    for source_name, dataset, net, meta in converted_networks(data_root, source_names):
        row = todo.pop((source_name, dataset.name), None)
        if row is None:
            continue
        started = time.perf_counter()
        print(f"[{source_name}/{dataset.name}] {meta['nodes']} nodes, {meta['edges']} edges ...", end=" ")
        try:
            g = load_graph(net, meta["nodes"], bool(meta["directed"]))
            if (g.vcount(), g.ecount()) != (int(row["nodes"]), int(row["edges"])):
                raise ValueError(f"network has {g.vcount()} nodes / {g.ecount()} edges, "
                                 f"the CSV row {row['nodes']} / {row['edges']}")
            row.update(dangling_measures(g, bool(meta["directed"])))
            seconds.append(time.perf_counter() - started)
            done += 1
            print(f"{seconds[-1]:.2f} s")
        except Exception as exc:
            # Left empty; the rest of the row is not touched.
            print(f"failed: {exc!r}")

    tmp = output.with_name(output.name + ".tmp")
    with open(tmp, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FEATURE_COLUMNS, restval="")
        w.writeheader()
        w.writerows(rows)
    os.replace(tmp, output)
    total = f" in {sum(seconds):.0f} s" if seconds else ""
    print(f"\n{done} networks filled{total}. Results in {output}")
    if todo:
        names = [f"{s}/{d}" for s, d in todo]
        print(f"{len(todo)} rows not filled (network file not found): "
              + ", ".join(names[:10]) + (" ..." if len(names) > 10 else ""))


def resolve_data_root(arg: Path | None) -> Path:
    if arg is not None:
        return arg
    if "BENCHMARK_DATA_ROOT" in os.environ:
        return Path(os.environ["BENCHMARK_DATA_ROOT"])
    if DEFAULT_DATA_ROOT.is_dir():
        return DEFAULT_DATA_ROOT
    return REPO_ROOT / "Networks"  # local runs (run_benchmarks.py's default)


def main() -> None:
    sys.stdout.reconfigure(line_buffering=True)
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--source", action="append", choices=sorted(SOURCES), help="only this source (repeatable)")
    parser.add_argument("--data-root", type=Path, default=None,
                        help=f"folder holding infomap_input/ (default: $BENCHMARK_DATA_ROOT, {DEFAULT_DATA_ROOT} if it exists, else ./Networks)")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT_CSV)
    parser.add_argument("--path-seconds", type=float, default=PATH_SECONDS,
                        help="time budget per network for the sampled path measures")
    parser.add_argument("--limit", type=int, default=None, help="at most this many new networks (for testing)")
    parser.add_argument("--no-resume", action="store_true", help="overwrite --output instead of skipping finished networks")
    parser.add_argument("--add-columns", action="store_true",
                        help=f"only fill the newer columns ({', '.join(ADDABLE_COLUMNS)}) into the existing --output, "
                             "keeping every other value")
    parser.add_argument("--recompute", action="store_true",
                        help="with --add-columns: recompute those columns also where they already have values")
    args = parser.parse_args()

    data_root = resolve_data_root(args.data_root)
    source_names = args.source or list(SOURCES)
    print(f"Networks from: {data_root / 'infomap_input'}")
    if args.add_columns:
        add_columns(args.output, data_root, source_names, args.recompute)
        return
    if args.no_resume and args.output.exists():
        args.output.unlink()
    done = done_rows(args.output)
    if done:
        print(f"Resuming: {len(done)} networks already in {args.output}")

    # Keep successful rows, drop failed ones (they are recomputed), then append.
    if args.output.exists() and args.output.stat().st_size:
        with open(args.output, newline="", encoding="utf-8") as f:
            keep = [r for r in csv.DictReader(f) if not r["errors"]]
        with open(args.output, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=FEATURE_COLUMNS)
            w.writeheader()
            w.writerows(keep)

    new_file = not args.output.exists() or args.output.stat().st_size == 0
    count = 0
    seconds = []
    with open(args.output, "a", newline="", encoding="utf-8") as out:
        writer = csv.DictWriter(out, fieldnames=FEATURE_COLUMNS)
        if new_file:
            writer.writeheader()
        for source_name, dataset, net, meta in converted_networks(data_root, source_names):
            if (source_name, dataset.name) in done:
                continue
            if args.limit is not None and count >= args.limit:
                break
            count += 1
            print(f"[{source_name}/{dataset.name}] {meta['nodes']} nodes, {meta['edges']} edges ...", end=" ")
            try:
                row = compute(source_name, dataset, net, meta, args.path_seconds)
                seconds.append(row["compute_seconds"])
                print(f"{row['compute_seconds']} s")
            except Exception as exc:
                row = dict.fromkeys(FEATURE_COLUMNS, "")
                row.update(source=source_name, dataset=dataset.name, errors=repr(exc)[:300])
                print(f"failed: {exc!r}")
            writer.writerow(row)
            out.flush()
            os.fsync(out.fileno())

    total = f", {sum(seconds):.0f} s in total (median {statistics.median(seconds):.2f} s)" if seconds else ""
    print(f"\n{count} networks computed{total}. Results in {args.output}")


if __name__ == "__main__":
    main()
