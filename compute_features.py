"""Compute structural properties of every converted benchmark network.

Reads the Infomap link-lists that run_benchmarks_cluster.py wrote under
<data-root>/infomap_input (only networks whose conversion finished, i.e.
whose .json says "status": "ok") and writes one row per network to a CSV,
keyed by (source, dataset) exactly like the benchmark results, so the two can
be joined -- e.g. by generate_report.py for the 2D comparison plot.

Cheap properties are exact; the two path-based ones are approximations
(see FEATURE_COLUMNS). The two spectral ones (mixing time, Hashimoto radius)
are exact eigenvalues, from ARPACK above DENSE_EIGEN_NODES nodes. Directed networks are analysed as directed where that
matters (reciprocity, strong components, assortativity) and as undirected
for clustering, cores and path lengths.

Like the benchmark it is resumable (networks already in the output CSV are
skipped) and writes each row as soon as it is computed.

    python compute_features.py                       # all converted networks
    python compute_features.py --source snap --limit 5
    python compute_features.py --data-root Networks  # local test
    python compute_features.py --add-columns         # fill newer columns into the existing CSV

Needs python-igraph (pip install igraph), numpy and scipy (mixing time and
Hashimoto radius; checked against netzschleuder's values).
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
    "degree_std",               # sigma_k: standard deviation of the total degree (population)
    "leaf_share",               # share of nodes with exactly one neighbour (undirected view)
    "twin_share",               # share of nodes whose neighbour set equals another node's (undirected view)
    "mixing_time",              # tau = -1 / ln|lambda_2| of the random walk (netzschleuder's definition)
    "hashimoto_radius",         # lambda_h: largest |eigenvalue| of the non-backtracking matrix
    "degree_entropy",           # Shannon entropy of the degree distribution P(k), in bits
    "degree_gini",              # Gini coefficient of the degrees (0 = all equal, -> 1 = one node has all links)
    "degree_skewness",          # skewness of the degrees (> 0: a long tail of hubs)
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
# Columns that --add-columns can fill into an existing CSV.
ADDABLE_COLUMNS = ["dangling_share", "dangling_flow", "degree_std", "leaf_share", "twin_share",
                   "mixing_time", "hashimoto_radius", "degree_entropy", "degree_gini", "degree_skewness"]
# Up to this many nodes the eigenvalues are computed exactly (dense); above,
# with ARPACK (scipy.sparse.linalg).
DENSE_EIGEN_NODES = 1500
# ARPACK restarts before a spectral measure is given up (left empty); about
# 10 minutes for the largest networks.
ARPACK_MAXITER = 1000


def simple_undirected(g: ig.Graph, directed: bool) -> ig.Graph:
    """Link directions ignored, multi-links merged, self-loops dropped."""
    u = g.as_undirected(mode="collapse") if directed else g.copy()
    u.simplify(multiple=True, loops=True)
    return u


def sparse_adjacency(g: ig.Graph):
    """Symmetric scipy CSR adjacency of an undirected igraph graph (a link
    listed twice counts twice)."""
    from scipy import sparse
    n = g.vcount()
    e = np.asarray(g.get_edgelist(), dtype=np.int64).reshape(-1, 2)
    rows = np.concatenate([e[:, 0], e[:, 1]])
    cols = np.concatenate([e[:, 1], e[:, 0]])
    return sparse.csr_matrix((np.ones(len(rows)), (rows, cols)), shape=(n, n))


def mixing_time(g: ig.Graph, directed: bool) -> float | str:
    """Random-walk mixing time tau = -1 / ln|lambda_2|, as on netzschleuder.

    lambda_2 is the second-largest (real) eigenvalue of the transition matrix
    D^-1 W of the undirected view W, in the largest component (it is 1 when
    the network falls apart). For directed networks W = A + A^T: a mutual
    pair of links counts twice. Self-loops are dropped. Checked against
    netzschleuder's mixing_time on 8 networks (7 undirected, 1 directed).
    The eigenvalues of D^-1 W are those of the symmetric D^-1/2 W D^-1/2,
    whose top eigenvector sqrt(d) is known, so lambda_2 is the top eigenvalue
    after projecting that vector out.

    Very slowly mixing networks (roads, chains: lambda_2 within 1e-4 of 1)
    are where ARPACK fails to converge or lambda_2 rounds to 1. For those,
    mu_2 = 1 - lambda_2 is found directly as the second-smallest eigenvalue
    of the normalized Laplacian I - D^-1/2 W D^-1/2 (shift-invert), and
    tau = -1 / ln(1 - mu_2) keeps its precision.
    """
    w = g.as_undirected(mode="each") if directed else g.copy()
    w.simplify(multiple=False, loops=True)
    w = w.connected_components().giant()
    n = w.vcount()
    if n < 3:
        return ""
    W = sparse_adjacency(w)
    d = np.asarray(W.sum(axis=1)).ravel()
    s = 1 / np.sqrt(d)
    S = W.multiply(s[:, None]).multiply(s[None, :]).tocsr()
    lam2 = None
    if n <= DENSE_EIGEN_NODES:
        lam2 = float(np.linalg.eigvalsh(S.toarray())[-2])
    else:
        from scipy.sparse.linalg import ArpackNoConvergence, LinearOperator, eigsh
        v = np.sqrt(d) / np.linalg.norm(np.sqrt(d))
        op = LinearOperator((n, n), matvec=lambda x: S @ x - v * (v @ x), dtype=float)
        try:
            lam2 = float(eigsh(op, k=1, which="LA", tol=1e-9, ncv=40, maxiter=ARPACK_MAXITER,
                               return_eigenvectors=False)[0])
        except ArpackNoConvergence:
            lam2 = None
    if lam2 is None or lam2 > 1 - 1e-4:
        mu2 = laplacian_gap(S)
        return -1 / np.log1p(-mu2) if 0 < mu2 < 1 else ""
    lam2 = abs(lam2)
    return -1 / np.log(lam2) if 0 < lam2 < 1 else ""


def laplacian_gap(S) -> float:
    """Second-smallest eigenvalue mu_2 of the normalized Laplacian I - S of a
    connected graph (S = D^-1/2 W D^-1/2), by shift-invert just below 0."""
    from scipy import sparse
    from scipy.sparse.linalg import eigsh
    L = (sparse.identity(S.shape[0], format="csc") - S).tocsc()
    mu = np.sort(eigsh(L, k=2, sigma=-1e-9, which="LM", tol=1e-12, return_eigenvectors=False))
    return float(mu[1])


def hashimoto_radius(u: ig.Graph) -> float | str:
    """Spectral radius lambda_h of the non-backtracking (Hashimoto) matrix of
    the simple undirected view *u* (also for directed networks, as on
    netzschleuder; checked on the same 8 networks).

    Uses the Ihara-Bass form: the non-trivial eigenvalues of the 2m x 2m
    Hashimoto matrix are those of the 2n x 2n matrix [[A, I - D], [I, 0]].
    """
    from scipy import sparse
    n = u.vcount()
    if n == 0 or u.ecount() == 0:
        return ""
    A = sparse_adjacency(u)
    deg = np.asarray(A.sum(axis=1)).ravel()
    eye = sparse.identity(n, format="csr")
    B = sparse.bmat([[A, eye - sparse.diags(deg)], [eye, None]], format="csr")
    if n <= DENSE_EIGEN_NODES // 2:
        return float(np.abs(np.linalg.eigvals(B.toarray())).max())
    from scipy.sparse.linalg import eigs
    return float(np.abs(eigs(B, k=1, which="LM", tol=1e-9, ncv=40, maxiter=ARPACK_MAXITER,
                                  return_eigenvectors=False)).max())


def degree_shape(g: ig.Graph) -> dict:
    """Shape of the degree distribution (total degree, as avg_degree).

    degree_entropy: H = -sum_k P(k) log2 P(k) over the distinct degrees k,
    P(k) = share of nodes with degree k (0 when all degrees are equal).
    degree_gini: mean absolute difference of two nodes' degrees / (2 <k>);
    0 when all are equal, near 1 when one node holds almost all links.
    degree_skewness: E[(k - <k>)^3] / sigma_k^3 (population); 0 for a
    symmetric distribution, large and positive for a long tail of hubs.
    """
    k = np.asarray(g.degree(), dtype=float)
    n = len(k)
    if n == 0 or k.sum() == 0:
        return {"degree_entropy": "", "degree_gini": "", "degree_skewness": ""}
    _, counts = np.unique(k, return_counts=True)
    prob = counts / n
    ks = np.sort(k)
    gini = 2 * np.sum(np.arange(1, n + 1) * ks) / (n * ks.sum()) - (n + 1) / n
    sd = k.std()
    return {
        "degree_entropy": float(max(0.0, -np.sum(prob * np.log2(prob)))),
        "degree_gini": float(gini),
        "degree_skewness": float(np.mean((k - k.mean()) ** 3) / sd**3) if sd > 0 else 0.0,
    }


def structure_measures(g: ig.Graph, directed: bool, u: ig.Graph | None = None) -> dict:
    """degree_std, leaf_share, twin_share, mixing_time and hashimoto_radius.

    degree_std: population standard deviation of the total degree (in + out
    for directed; the degree avg_degree averages), netzschleuder's sigma_k.
    leaf_share: nodes with exactly one neighbour. twin_share: nodes that have
    exactly the same neighbours as at least one other node (e.g. two leaves
    on the same hub): Infomap cannot tell such nodes apart, so they allow
    many equally good partitions. Both on the simple undirected view *u*.
    A spectral measure that fails is left empty (the error is printed).
    """
    n = g.vcount()
    if u is None:
        u = simple_undirected(g, directed)
    out = {"degree_std": float(np.asarray(g.degree(), dtype=float).std()) if n else ""}
    udeg = np.asarray(u.degree())
    out["leaf_share"] = float((udeg == 1).mean()) if n else ""
    keys = [tuple(sorted(nb)) for nb in u.get_adjlist()]
    counts: dict[tuple, int] = {}
    for k in keys:
        if k:
            counts[k] = counts.get(k, 0) + 1
    out["twin_share"] = sum(1 for k in keys if k and counts[k] > 1) / n if n else ""
    for column, fn in (("mixing_time", lambda: mixing_time(g, directed)), ("hashimoto_radius", lambda: hashimoto_radius(u))):
        started = time.perf_counter()
        try:
            out[column] = finite(fn())
        except Exception as exc:
            out[column] = ""
            print(f"({column} failed: {exc!r})", end=" ")
        if time.perf_counter() - started > 10:
            print(f"({column} {time.perf_counter() - started:.0f} s)", end=" ")
    return out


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
    u = simple_undirected(g, directed)
    row.update(structure_measures(g, directed, u))
    row.update(degree_shape(g))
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

    # Only the groups of columns a row lacks are computed (all with *recompute*).
    groups = [
        (["dangling_share", "dangling_flow"], lambda g, d: dangling_measures(g, d)),
        (["degree_std", "leaf_share", "twin_share", "mixing_time", "hashimoto_radius"], lambda g, d: structure_measures(g, d)),
        (["degree_entropy", "degree_gini", "degree_skewness"], lambda g, d: degree_shape(g)),
    ]
    assert sorted(c for cols, _ in groups for c in cols) == sorted(ADDABLE_COLUMNS)
    todo, need = {}, {}
    for r in rows:
        if r.get("errors") or r["source"] not in source_names:
            continue
        want = [fn for cols, fn in groups if recompute or any(r.get(c, "") == "" for c in cols)]
        if want:
            todo[(r["source"], r["dataset"])] = r
            need[(r["source"], r["dataset"])] = want
    print(f"{len(rows)} rows in {output}; filling empty cells of {', '.join(ADDABLE_COLUMNS)} in {len(todo)} rows")
    done, seconds = 0, []
    for source_name, dataset, net, meta in converted_networks(data_root, source_names):
        row = todo.pop((source_name, dataset.name), None)
        if row is None:
            continue
        want = need[(source_name, dataset.name)]
        started = time.perf_counter()
        print(f"[{source_name}/{dataset.name}] {meta['nodes']} nodes, {meta['edges']} edges ...", end=" ")
        try:
            g = load_graph(net, meta["nodes"], bool(meta["directed"]))
            if (g.vcount(), g.ecount()) != (int(row["nodes"]), int(row["edges"])):
                raise ValueError(f"network has {g.vcount()} nodes / {g.ecount()} edges, "
                                 f"the CSV row {row['nodes']} / {row['edges']}")
            for fn in want:
                row.update(fn(g, bool(meta["directed"])))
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
