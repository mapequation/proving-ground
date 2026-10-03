"""Benchmark compiled Infomap binaries on every reasonably sized network.

Walks the catalogs of the ``mapequation-networks`` sources (smallest network
first) and, for every network within the size limits, runs each Infomap
binary in ``bin/`` several times, recording codelength / runtime / peak-RAM
statistics in a CSV.

Built for unattended cluster runs:

- Only one network is handled at a time. Its edges are streamed straight from
  the downloaded file into an Infomap link-list (no networkx graph), and
  reading stops as soon as the edge count passes the limit.
- Downloads and converted link-lists live under a persistent data root and are
  reused by later runs; nothing there is ever deleted.
- Each (network, version) row is appended to the CSV as soon as it is done,
  and a restarted job skips rows already present.
- Every Infomap run has a timeout.

Typical use (one cluster job per source)::

    python run_benchmarks_cluster.py --source snap
    python run_benchmarks_cluster.py --dry-run          # list, download nothing

Data-only: no plotting or HTML here by design.
"""

from __future__ import annotations

import argparse
import csv
import fnmatch
import itertools
import json
import os
import re
import statistics
import subprocess
import sys
import tempfile
import time
import zlib
from dataclasses import dataclass
from pathlib import Path

import networks
from networks import netzschleuder, ogb, paths, pyg, snap

try:
    import psutil
except ImportError:
    psutil = None

REPO_ROOT = Path(__file__).resolve().parent
BIN_DIR = REPO_ROOT / "bin"
DEFAULT_OUTPUT_CSV = REPO_ROOT / "benchmark_results3.csv"

# Persistent storage on the cluster: downloads go to <root>/cache, converted
# Infomap link-lists to <root>/infomap_input. Override with --data-root or the
# BENCHMARK_DATA_ROOT environment variable.
DEFAULT_DATA_ROOT = Path("/pfs/proj/nobackup/fs/projnb10/icelab-complex-networks/bogi/Networks")

SOURCES = {
    "snap": snap,
    "netzschleuder": netzschleuder,
    "ogb": ogb,
    "pyg": pyg,
    "paths": paths,
    # ahorn is left out for now: its networks are hypergraphs without an
    # edges() stream, and the clique projection that to_networkx() builds can
    # be far larger than the advertised size (a hyperedge of k nodes becomes
    # ~k^2/2 edges). Re-enable once the projected size is checked first.
    # "ahorn": ahorn,
}

MIN_NODES, MAX_NODES = 10, 1_000_000
MAX_EDGES = 5_000_000
NUM_TRIALS = 3
INFOMAP_TIMEOUT_S = 3600

# Networks whose catalogs give no node/edge counts are skipped (they include
# multi-GB graphs such as ogbn-papers100M), except for these known-small ones.
# Patterns are matched against "<source>/<name>".
UNKNOWN_SIZE_ALLOWLIST = [
    "pyg/LastFMAsia",
    "pyg/FacebookPagePage",
    "pyg/DeezerEurope",
    "pyg/GemsecDeezer/*",
    "pyg/WikipediaNetwork/crocodile",
    "paths/wikispeedia",
]

# Deliberately pessimistic guess at Infomap's own memory use, used only to
# refuse a run that clearly would not fit. Tighten it with the measured
# avg_peak_ram_mb column once a few large networks have run.
INFOMAP_BYTES_PER_NODE = 1000
INFOMAP_BYTES_PER_EDGE = 1000

FIELDNAMES = [
    "source",
    "dataset",
    "nodes",
    "edges",
    "density",
    "directed",
    "infomap_version",
    "trials_requested",
    "trials_succeeded",
    "min_codelength",
    "avg_codelength",
    "std_codelength",
    "avg_runtime_s",
    "avg_peak_ram_mb",
    "errors",
]


@dataclass
class DatasetInfo:
    source: str
    name: str
    network_path: Path
    directed: bool
    nodes: int
    edges: int
    density: float


@dataclass
class TrialOutcome:
    codelength: float | None = None
    runtime_s: float | None = None
    peak_rss_mb: float | None = None
    error: str | None = None


def log(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def sanitize(name: str) -> str:
    return re.sub(r"[^\w.-]+", "_", name).strip("_") or "dataset"


def is_allowlisted(source_name: str, name: str) -> bool:
    key = f"{source_name}/{name}"
    return any(fnmatch.fnmatchcase(key, pattern) for pattern in UNKNOWN_SIZE_ALLOWLIST)


def select_candidates(source_name: str, module, limits: argparse.Namespace) -> list:
    """Catalog entries that pass every check possible *before* downloading.

    Sorted smallest first (by advertised edges, then nodes), allowlisted
    entries of unknown size last.
    """
    try:
        candidates = list(module.datasets())
    except Exception as exc:
        log(f"[{source_name}] could not list catalog: {exc}")
        return []

    selected = []
    for dataset in candidates:
        tag = f"[{source_name}/{dataset.name}]"
        nodes = getattr(dataset, "nodes", None)
        edges = getattr(dataset, "edges", None)

        if nodes is not None and not (limits.min_nodes <= nodes <= limits.max_nodes):
            log(f"{tag} skipped, advertised nodes out of range (nodes={nodes})")
            continue
        if edges is not None and edges > limits.max_edges:
            log(f"{tag} skipped, advertised edges over limit (edges={edges})")
            continue
        if nodes is None or edges is None:
            if not is_allowlisted(source_name, dataset.name):
                log(f"{tag} skipped, no advertised size (won't download blind)")
                continue
        elif edges > nodes * max(nodes - 1, 1):
            # A catalog's advertised nodes/edges are occasionally about
            # something other than a simple graph (e.g. SNAP's "wiki-meta"
            # entry, which reports nodes=2/edges=250 but is actually a 60+ MB
            # Wikipedia dump).
            log(f"{tag} skipped, inconsistent metadata (nodes={nodes}, edges={edges})")
            continue
        selected.append(dataset)

    def size_key(dataset):
        nodes = getattr(dataset, "nodes", None)
        edges = getattr(dataset, "edges", None)
        return (edges is None, edges or 0, nodes or 0)

    selected.sort(key=size_key)
    return selected


def stream_link_list(handle, path: Path, directed: bool, max_edges: int) -> tuple[int, int] | None:
    """Write an Infomap link-list straight from the downloaded file.

    Node labels are remapped to 0..n-1, since Infomap's plain link-list format
    only accepts integer ids and several datasets carry text labels. Repeated
    edges are dropped (and u-v / v-u merged when undirected), matching what a
    networkx graph used to give. Returns (nodes, edges), or None as soon as
    the edge count passes *max_edges*.
    """
    node_ids: dict[str, int] = {}
    seen: set[int] = set()  # (a << 32) | b: far smaller than a set of tuples
    partial = path.with_name(path.name + ".part")
    with open(partial, "w", encoding="utf-8") as f:
        for u, v in handle.edges():
            a = node_ids.setdefault(u, len(node_ids))
            b = node_ids.setdefault(v, len(node_ids))
            if not directed and b < a:
                a, b = b, a
            key = (a << 32) | b
            if key in seen:
                continue
            seen.add(key)
            if len(seen) > max_edges:
                break
            f.write(f"{a} {b} 1\n")
    if len(seen) > max_edges:
        partial.unlink()
        return None
    partial.replace(path)
    return len(node_ids), len(seen)


def density(nodes: int, edges: int, directed: bool) -> float:
    pairs = nodes * (nodes - 1)
    if pairs == 0:
        return 0.0
    return (edges if directed else 2 * edges) / pairs


def prepare_network(source_name: str, module, dataset, input_root: Path, limits) -> DatasetInfo | None:
    """Return the network's link-list, converting it on first use only.

    The link-list and a small JSON record of its size live under
    *input_root* and are reused by later runs. A network found too large is
    recorded too, so later runs with the same or a lower edge limit skip it
    without downloading or streaming it again.
    """
    tag = f"[{source_name}/{dataset.name}]"
    out_dir = input_root / source_name
    out_dir.mkdir(parents=True, exist_ok=True)
    network_path = out_dir / f"{sanitize(dataset.name)}.net"
    meta_path = network_path.with_suffix(".json")

    meta = None
    if meta_path.exists():
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        if meta["status"] == "too_big" and meta["max_edges"] >= limits.max_edges:
            log(f"{tag} skipped, known to exceed {meta['max_edges']} edges")
            return None
        if meta["status"] != "ok" or not network_path.exists():
            meta = None

    if meta is None:
        handle = module.load(dataset.name)
        directed = bool(handle.dataset.directed)
        counts = stream_link_list(handle, network_path, directed, limits.max_edges)
        if counts is None:
            meta = {"status": "too_big", "max_edges": limits.max_edges}
        else:
            nodes, edges = counts
            meta = {"status": "ok", "directed": directed, "nodes": nodes, "edges": edges}
        meta_path.write_text(json.dumps(meta), encoding="utf-8")
        if counts is None:
            log(f"{tag} skipped, more than {limits.max_edges} edges")
            return None

    nodes, edges = meta["nodes"], meta["edges"]
    if not (limits.min_nodes <= nodes <= limits.max_nodes) or edges > limits.max_edges:
        log(f"{tag} skipped, out of size budget (nodes={nodes}, edges={edges})")
        return None

    return DatasetInfo(
        source=source_name,
        name=dataset.name,
        network_path=network_path,
        directed=meta["directed"],
        nodes=nodes,
        edges=edges,
        density=density(nodes, edges, meta["directed"]),
    )


def memory_budget_bytes() -> int | None:
    """RAM this job may still use, or None when psutil is unavailable.

    psutil only sees the whole node's free memory, so under SLURM the job's
    own allocation is applied on top of it.
    """
    if psutil is None:
        return None
    budget = psutil.virtual_memory().available
    if "SLURM_MEM_PER_NODE" in os.environ:
        job_mb = int(os.environ["SLURM_MEM_PER_NODE"])
    elif "SLURM_MEM_PER_CPU" in os.environ:
        job_mb = int(os.environ["SLURM_MEM_PER_CPU"]) * int(os.environ.get("SLURM_CPUS_ON_NODE", "1"))
    else:
        return budget
    own_rss = psutil.Process().memory_info().rss
    return min(budget, job_mb * 1024 * 1024 - own_rss)


def estimated_infomap_bytes(dataset: DatasetInfo) -> int:
    return INFOMAP_BYTES_PER_NODE * dataset.nodes + INFOMAP_BYTES_PER_EDGE * dataset.edges


def discover_binaries() -> list[tuple[str, Path]]:
    """Linux Infomap builds in bin/, named infomap_v<version>."""
    binaries = []
    for exe_path in sorted(BIN_DIR.glob("infomap_v*")):
        if exe_path.suffix == ".exe" or not exe_path.is_file() or not os.access(exe_path, os.X_OK):
            continue
        version = exe_path.name.removeprefix("infomap_v")
        binaries.append((version, exe_path))
    return binaries


def parse_tree_header(tree_path: Path) -> tuple[float, int]:
    with open(tree_path, encoding="utf-8", errors="ignore") as f:
        header = "".join(itertools.islice(f, 10))

    codelength_match = re.search(r"codelength\s+([\d.eE+-]+)\s+bits", header)
    modules_match = re.search(r"with\s+(\d+)\s+top modules", header)
    if not codelength_match or not modules_match:
        raise RuntimeError(f"could not parse tree header:\n{header}")
    return float(codelength_match.group(1)), int(modules_match.group(1))


def run_trial(binary_path: Path, dataset: DatasetInfo, seed: int, out_dir: Path, timeout_s: float) -> TrialOutcome:
    args = [
        str(binary_path),
        # Bare file name, run from the file's folder: Infomap derives its
        # output file name from the input argument as given.
        dataset.network_path.name,
        str(out_dir),
        "--silent",
        "--seed",
        str(seed),
    ]
    if dataset.directed:
        args.append("--directed")

    # stderr goes to a file rather than a pipe: an unread pipe that fills up
    # would block Infomap forever.
    stderr_path = out_dir / "stderr.txt"
    cwd = dataset.network_path.parent
    start = time.perf_counter()
    timed_out = False
    try:
        with open(stderr_path, "w", encoding="utf-8") as stderr_file:
            if psutil is not None:
                proc = psutil.Popen(args, cwd=cwd, stdout=subprocess.DEVNULL, stderr=stderr_file)
                peak_rss = 0
                while proc.poll() is None:
                    if time.perf_counter() - start > timeout_s:
                        proc.kill()
                        proc.wait()
                        timed_out = True
                        break
                    try:
                        peak_rss = max(peak_rss, proc.memory_info().rss)
                    except psutil.NoSuchProcess:
                        break
                    time.sleep(0.02)
                # wait() rather than .returncode: the loop can also end on
                # NoSuchProcess, before the exit status has been collected.
                returncode = proc.wait()
                peak_rss_mb = peak_rss / (1024 * 1024)
            else:
                try:
                    result = subprocess.run(
                        args, cwd=cwd, stdout=subprocess.DEVNULL, stderr=stderr_file, timeout=timeout_s
                    )
                    returncode = result.returncode
                except subprocess.TimeoutExpired:
                    timed_out, returncode = True, None
                peak_rss_mb = None
    except OSError as exc:
        return TrialOutcome(error=f"failed to launch: {exc}")
    runtime_s = time.perf_counter() - start

    if timed_out:
        return TrialOutcome(runtime_s=runtime_s, error=f"timeout after {timeout_s:.0f}s")
    if returncode != 0:
        stderr = stderr_path.read_text(encoding="utf-8", errors="ignore")
        return TrialOutcome(runtime_s=runtime_s, error=f"exit {returncode}: {stderr.strip()[:300]}")

    tree_path = out_dir / f"{dataset.network_path.stem}.tree"
    try:
        codelength, _num_modules = parse_tree_header(tree_path)
    except (FileNotFoundError, RuntimeError) as exc:
        return TrialOutcome(runtime_s=runtime_s, error=str(exc))
    finally:
        tree_path.unlink(missing_ok=True)

    return TrialOutcome(codelength=codelength, runtime_s=runtime_s, peak_rss_mb=peak_rss_mb)


def trial_seed(dataset: DatasetInfo, version: str, trial: int) -> int:
    # zlib.crc32 rather than hash(): Python randomizes string hashes per
    # process, which would give different seeds on every run.
    key = f"{dataset.source}/{dataset.name}/{version}".encode()
    return 1000 * (trial + 1) + zlib.crc32(key) % 1000


def benchmark_dataset(version: str, binary_path: Path, dataset: DatasetInfo, num_trials: int, timeout_s: float) -> dict:
    codelengths, runtimes, peak_rss = [], [], []
    errors = []
    for trial in range(num_trials):
        seed = trial_seed(dataset, version, trial)
        # TemporaryDirectory honours $TMPDIR, i.e. node-local scratch on most clusters.
        with tempfile.TemporaryDirectory(prefix="infomap_trial_") as trial_out:
            outcome = run_trial(binary_path, dataset, seed, Path(trial_out), timeout_s)
        if outcome.error:
            errors.append(f"trial {trial + 1}: {outcome.error}")
            if outcome.error.startswith("timeout"):
                break  # the remaining trials would time out as well
            continue
        codelengths.append(outcome.codelength)
        runtimes.append(outcome.runtime_s)
        if outcome.peak_rss_mb is not None:
            peak_rss.append(outcome.peak_rss_mb)

    return {
        "source": dataset.source,
        "dataset": dataset.name,
        "nodes": dataset.nodes,
        "edges": dataset.edges,
        "density": dataset.density,
        "directed": dataset.directed,
        "infomap_version": version,
        "trials_requested": num_trials,
        "trials_succeeded": len(codelengths),
        "min_codelength": min(codelengths) if codelengths else "",
        "avg_codelength": statistics.mean(codelengths) if codelengths else "",
        "std_codelength": statistics.pstdev(codelengths) if len(codelengths) > 1 else (0.0 if codelengths else ""),
        "avg_runtime_s": statistics.mean(runtimes) if runtimes else "",
        "avg_peak_ram_mb": statistics.mean(peak_rss) if peak_rss else "",
        "errors": " | ".join(errors),
    }


def is_retryable(row: dict) -> bool:
    """Every trial failed, for a reason other than the timeout.

    A crash or a binary that would not start (e.g. a missing library on one
    node type) may well succeed next time; a network that timed out would
    only time out again.
    """
    return row["trials_succeeded"] == "0" and "timeout" not in row["errors"]


def completed_rows(output_csv: Path, source_names: list[str]) -> set[tuple[str, str, str]]:
    """(source, dataset, version) triples already finished in the output CSV.

    Retryable rows of the sources about to run are removed from the file
    first, so they run again and their new result replaces them.
    """
    if not output_csv.exists():
        return set()
    with open(output_csv, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))

    keep = [row for row in rows if not (row["source"] in source_names and is_retryable(row))]
    if len(keep) < len(rows):
        print(f"Retrying {len(rows) - len(keep)} rows in which every trial failed")
        partial = output_csv.with_name(output_csv.name + ".part")
        with open(partial, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=FIELDNAMES)
            writer.writeheader()
            writer.writerows(keep)
        partial.replace(output_csv)

    return {(row["source"], row["dataset"], row["infomap_version"]) for row in keep}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument(
        "--source",
        action="append",
        choices=sorted(SOURCES),
        help="only run this source (repeatable; default: all)",
    )
    parser.add_argument("--min-nodes", type=int, default=MIN_NODES)
    parser.add_argument("--max-nodes", type=int, default=MAX_NODES)
    parser.add_argument("--max-edges", type=int, default=MAX_EDGES)
    parser.add_argument("--trials", type=int, default=NUM_TRIALS)
    parser.add_argument("--timeout", type=float, default=INFOMAP_TIMEOUT_S, help="seconds per Infomap run")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT_CSV)
    parser.add_argument(
        "--data-root",
        type=Path,
        default=None,
        help=f"persistent storage for downloads and link-lists (default: $BENCHMARK_DATA_ROOT or {DEFAULT_DATA_ROOT})",
    )
    parser.add_argument("--no-resume", action="store_true", help="overwrite --output instead of skipping finished rows")
    parser.add_argument("--dry-run", action="store_true", help="list the networks that would run; download nothing")
    return parser.parse_args()


def resolve_data_root(args: argparse.Namespace) -> Path:
    if args.data_root is not None:
        return args.data_root
    if "BENCHMARK_DATA_ROOT" in os.environ:
        return Path(os.environ["BENCHMARK_DATA_ROOT"])
    if not DEFAULT_DATA_ROOT.parent.is_dir():
        sys.exit(f"{DEFAULT_DATA_ROOT.parent} does not exist here; pass --data-root")
    return DEFAULT_DATA_ROOT


def main() -> None:
    # Cluster logs are redirected to files, where Python would otherwise
    # buffer stdout and lose the tail of the log if the job is killed.
    sys.stdout.reconfigure(line_buffering=True)
    args = parse_args()
    source_names = args.source or list(SOURCES)

    data_root = resolve_data_root(args)
    data_root.mkdir(parents=True, exist_ok=True)
    if "NETWORKS_CACHE_DIR" not in os.environ:
        networks.set_cache_dir(data_root / "cache")
    input_root = data_root / "infomap_input"
    print(f"Download cache: {networks.cache_dir()}")
    print(f"Link-lists:     {input_root}")

    if args.dry_run:
        total = 0
        for source_name in source_names:
            candidates = select_candidates(source_name, SOURCES[source_name], args)
            print(f"\n=== {source_name}: {len(candidates)} networks ===")
            for dataset in candidates:
                nodes = getattr(dataset, "nodes", None)
                edges = getattr(dataset, "edges", None)
                print(f"  {dataset.name}: nodes={nodes}, edges={edges}")
            total += len(candidates)
        print(f"\n{total} networks would run.")
        return

    binaries = discover_binaries()
    if not binaries:
        sys.exit(f"No executable Infomap binaries (infomap_v<version>) found in {BIN_DIR}")
    print(f"Found {len(binaries)} Infomap binaries: {', '.join(v for v, _ in binaries)}")
    if psutil is None:
        print("psutil not installed; peak RAM will be left blank and the memory check is off.")

    if args.no_resume and args.output.exists():
        args.output.unlink()
    done = completed_rows(args.output, source_names)
    if done:
        print(f"Resuming: {len(done)} rows already in {args.output}")

    new_file = not args.output.exists() or args.output.stat().st_size == 0
    with open(args.output, "a", newline="", encoding="utf-8") as out:
        writer = csv.DictWriter(out, fieldnames=FIELDNAMES)
        if new_file:
            writer.writeheader()
            out.flush()

        for source_name in source_names:
            module = SOURCES[source_name]
            candidates = select_candidates(source_name, module, args)
            print(f"\n=== {source_name}: {len(candidates)} candidate networks ===")
            for dataset in candidates:
                pending = [(v, p) for v, p in binaries if (source_name, dataset.name, v) not in done]
                if not pending:
                    continue

                try:
                    info = prepare_network(source_name, module, dataset, input_root, args)
                except Exception as exc:
                    log(f"[{source_name}/{dataset.name}] skipped, could not load: {exc!r}")
                    continue
                if info is None:
                    continue

                budget = memory_budget_bytes()
                needed = estimated_infomap_bytes(info)
                if budget is not None and needed > budget:
                    log(
                        f"[{source_name}/{dataset.name}] skipped, estimated {needed / 2**30:.1f} GB "
                        f"needed but only {budget / 2**30:.1f} GB available"
                    )
                    continue

                print(f"  {info.name}: {info.nodes} nodes, {info.edges} edges")
                for version, binary_path in pending:
                    print(f"    running {binary_path.name} x{args.trials} trials...")
                    try:
                        row = benchmark_dataset(version, binary_path, info, args.trials, args.timeout)
                    except Exception as exc:
                        row = dict.fromkeys(FIELDNAMES, "")
                        row.update(
                            source=info.source,
                            dataset=info.name,
                            nodes=info.nodes,
                            edges=info.edges,
                            density=info.density,
                            directed=info.directed,
                            infomap_version=version,
                            trials_requested=args.trials,
                            trials_succeeded=0,
                            errors=f"benchmark crashed: {exc!r}",
                        )
                    if row["errors"]:
                        print(f"      errors: {row['errors']}")
                    writer.writerow(row)
                    out.flush()
                    os.fsync(out.fileno())

    print(f"\nResults in {args.output}")


if __name__ == "__main__":
    main()
