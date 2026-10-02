"""Benchmark multiple compiled Infomap binaries against sample datasets.

For two small-to-medium networks from each of the six sources exposed by
``mapequation-networks`` (snap, netzschleuder, ogb, pyg, paths, ahorn), runs
every Infomap executable found in ``bin/`` several times and aggregates
codelength / runtime / peak-RAM statistics into benchmark_results.csv.

Data-only: no plotting or HTML here by design.
"""

from __future__ import annotations

import csv
import itertools
import os
import re
import statistics
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

import networkx as nx
from networks import ahorn, netzschleuder, ogb, paths, pyg, snap

try:
    import psutil
except ImportError:
    psutil = None

REPO_ROOT = Path(__file__).resolve().parent
BIN_DIR = REPO_ROOT / "bin"
OUTPUT_CSV = REPO_ROOT / "benchmark_results3.csv"

# The bin/*.exe files are built with the MSYS2 UCRT64 toolchain (see
# bin/build_infomap.ps1) and won't start without its runtime DLLs on PATH.
MSYS2_UCRT64_BIN = Path("C:/msys64/ucrt64/bin")

SOURCES = {
    "snap": snap,
    "netzschleuder": netzschleuder,
    "ogb": ogb,
    "pyg": pyg,
    "paths": paths,
    "ahorn": ahorn,
}
# Small first pass: 3 datasets total rather than 2 per source (12 total).
# To scale back up, raise TOTAL_DATASET_BUDGET (or set it to None for "no cap")
# and DATASETS_PER_SOURCE together.
DATASETS_PER_SOURCE = 15
TOTAL_DATASET_BUDGET = 50
MIN_NODES, MAX_NODES = 10, 1000000
MAX_EDGES = 5000000
NUM_TRIALS = 3

@dataclass
class DatasetInfo:
    source: str
    name: str
    graph: nx.Graph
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


def sanitize(name: str) -> str:
    return re.sub(r"[^\w.-]+", "_", name).strip("_") or "dataset"


# def load_small_datasets(source_name: str, module, work_dir: Path) -> list[DatasetInfo]:
#     """Load up to DATASETS_PER_SOURCE small-to-medium networks from one source.

#     Tries the source's own catalog, smallest advertised size first, skipping
#     (and logging) any dataset that fails to download, fails to convert to a
#     graph, or falls outside the size budget once actually loaded.
#     """
#     try:
#         candidates = list(module.datasets())
#     except Exception as exc:
#         print(f"[{source_name}] could not list catalog: {exc}", file=sys.stderr)
#         return []

#     def size_key(dataset):
#         n = getattr(dataset, "nodes", None)
#         return (n is None, n or 0)

#     # candidates.sort(key=size_key)
#     random.seed(42)  # A reprodukálhatóságért
#     random.shuffle(candidates)

#     accepted: list[DatasetInfo] = []
#     for dataset in candidates:
#         if len(accepted) >= DATASETS_PER_SOURCE:
#             break

#         advertised_nodes = getattr(dataset, "nodes", None)
#         advertised_edges = getattr(dataset, "edges", None)

#         # Require a size estimate *before* downloading anything -- some
#         # sources (notably ogb) often don't advertise nodes/edges at all, and
#         # without this gate a candidate with unknown size can turn out to be
#         # a multi-GB benchmark graph that gets downloaded and materialised in
#         # full before the post-load size check ever gets a chance to reject
#         # it. Skipping unknowns is a real loss of recall on sources with
#         # sparse metadata, but never downloading blind is worth that.
#         # if advertised_nodes is None or advertised_edges is None:
#         #     print(
#         #         f"[{source_name}/{dataset.name}] skipped, no advertised size (won't download blind)",
#         #         file=sys.stderr,
#         #     )
#         #     continue

#         if advertised_edges > advertised_nodes * max(advertised_nodes - 1, 1):
#             # A catalog's advertised nodes/edges are occasionally about
#             # something other than a simple graph (e.g. SNAP's "wiki-meta"
#             # entry, which reports nodes=2/edges=250 but is actually a 60+ MB
#             # Wikipedia dump).
#             print(
#                 f"[{source_name}/{dataset.name}] skipped, inconsistent metadata "
#                 f"(nodes={advertised_nodes}, edges={advertised_edges})",
#                 file=sys.stderr,
#             )
#             continue

#         if not (MIN_NODES <= advertised_nodes <= MAX_NODES) or advertised_edges > MAX_EDGES:
#             print(
#                 f"[{source_name}/{dataset.name}] skipped, advertised size out of budget "
#                 f"(nodes={advertised_nodes}, edges={advertised_edges})",
#                 file=sys.stderr,
#             )
#             continue

#         try:
#             handle = module.load(dataset.name)
#             graph = handle.to_networkx()
#         except Exception as exc:
#             print(f"[{source_name}/{dataset.name}] skipped, could not load: {exc}", file=sys.stderr)
#             continue

#         n_nodes = graph.number_of_nodes()
#         n_edges = graph.number_of_edges()
#         if not (MIN_NODES <= n_nodes <= MAX_NODES) or n_edges > MAX_EDGES:
#             print(
#                 f"[{source_name}/{dataset.name}] skipped, out of size budget "
#                 f"(nodes={n_nodes}, edges={n_edges})",
#                 file=sys.stderr,
#             )
#             continue

#         network_path = work_dir / f"{source_name}_{sanitize(dataset.name)}.net"
#         write_edge_list(graph, network_path)
#         accepted.append(
#             DatasetInfo(
#                 source=source_name,
#                 name=dataset.name,
#                 graph=graph,
#                 network_path=network_path,
#                 directed=isinstance(graph, nx.DiGraph),
#                 nodes=n_nodes,
#                 edges=n_edges,
#                 density=nx.density(graph),
#             )
#         )

#     if len(accepted) < DATASETS_PER_SOURCE:
#         print(
#             f"[{source_name}] only found {len(accepted)}/{DATASETS_PER_SOURCE} "
#             "datasets within the size budget",
#             file=sys.stderr,
#         )
#     return accepted

import random

def load_small_datasets(source_name: str, module, work_dir: Path) -> list[DatasetInfo]:
    """Load DATASETS_PER_SOURCE networks from one source.

    Includes stratified sampling across small, medium, and larger graphs,
    permits downloading blind when size metadata is missing, and uses
    significantly higher size limits.
    """
    try:
        candidates = list(module.datasets())
    except Exception as exc:
        print(f"[{source_name}] could not list catalog: {exc}", file=sys.stderr)
        return []

    # Generáljunk egy véletlenszerű sorrendet, hogy ne csak a legkisebb hálózatokat vegye előre
    random.seed(42)
    random.shuffle(candidates)

    accepted: list[DatasetInfo] = []
    for dataset in candidates:
        if len(accepted) >= DATASETS_PER_SOURCE:
            break

        advertised_nodes = getattr(dataset, "nodes", None)
        advertised_edges = getattr(dataset, "edges", None)

        # Ha van előre megadott méret-metaadat, szűrjük a megemelt kerettel (500k csomópont / 5M él)
        if advertised_nodes is not None and advertised_edges is not None:
            if advertised_nodes > MAX_NODES or advertised_edges > MAX_EDGES:
                print(
                    f"[{source_name}/{dataset.name}] skipped, advertised size out of budget "
                    f"(nodes={advertised_nodes}, edges={advertised_edges})",
                    file=sys.stderr,
                )
                continue

            if advertised_edges > advertised_nodes * max(advertised_nodes - 1, 1):
                print(
                    f"[{source_name}/{dataset.name}] skipped, inconsistent metadata "
                    f"(nodes={advertised_nodes}, edges={advertised_edges})",
                    file=sys.stderr,
                )
                continue

        # Betöltés megkísérlése (vakon is, ha nincs méret-metaadat)
        try:
            handle = module.load(dataset.name)
            graph = handle.to_networkx()
        except Exception as exc:
            print(f"[{source_name}/{dataset.name}] skipped, could not load: {exc}", file=sys.stderr)
            continue

        n_nodes = graph.number_of_nodes()
        n_edges = graph.number_of_edges()

        # Letöltés utáni szigorúbb ellenőrzés a megemelt MAX korlátokkal
        if not (MIN_NODES <= n_nodes <= MAX_NODES) or n_edges > MAX_EDGES:
            print(
                f"[{source_name}/{dataset.name}] skipped, out of size budget "
                f"(nodes={n_nodes}, edges={n_edges})",
                file=sys.stderr,
            )
            continue

        network_path = work_dir / f"{source_name}_{sanitize(dataset.name)}.net"
        write_edge_list(graph, network_path)
        accepted.append(
            DatasetInfo(
                source=source_name,
                name=dataset.name,
                graph=graph,
                network_path=network_path,
                directed=isinstance(graph, nx.DiGraph),
                nodes=n_nodes,
                edges=n_edges,
                density=nx.density(graph),
            )
        )

    if len(accepted) < DATASETS_PER_SOURCE:
        print(
            f"[{source_name}] only found {len(accepted)}/{DATASETS_PER_SOURCE} "
            "datasets within the size budget",
            file=sys.stderr,
        )
    return accepted

def write_edge_list(graph: nx.Graph, path: Path) -> None:
    """Write a minimal Infomap-readable link-list: 'u v weight' per line.

    Node labels are remapped to 0..n-1 first. Infomap's plain link-list
    format (as opposed to Pajek) only accepts integer node ids, and several
    datasets carry non-numeric labels (e.g. word/text networks), which would
    otherwise make every version fail to parse the file.
    """
    node_ids = {node: index for index, node in enumerate(graph.nodes())}
    with open(path, "w", encoding="utf-8") as f:
        for u, v, data in graph.edges(data=True):
            weight = data.get("weight", 1.0)
            f.write(f"{node_ids[u]} {node_ids[v]} {weight}\n")


# def discover_binaries() -> list[tuple[str, Path]]:
    binaries = []
    for exe_path in sorted(BIN_DIR.glob("infomap_v*.exe")):
        match = re.match(r"infomap_v(.+)\.exe", exe_path.name)
        version = match.group(1) if match else exe_path.stem
        binaries.append((version, exe_path))
    return binaries
def discover_binaries() -> list[tuple[str, Path]]:
    binaries = []
    # Kiterjesztés nélküli, infomap_v-vel kezdődő binárisok keresése
    for exe_path in sorted(BIN_DIR.glob("infomap_v*")):
        if exe_path.suffix == ".exe":
            continue
        match = re.match(r"infomap_v(.+)", exe_path.name)
        version = match.group(1) if match else exe_path.stem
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


def run_trial(binary_path: Path, dataset: DatasetInfo, seed: int, out_dir: Path) -> TrialOutcome:
    args = [
        str(binary_path),
        dataset.network_path.name,
        str(out_dir),
        "--silent",
        "--seed",
        str(seed),
    ]
    if dataset.directed:
        args.append("--directed")

    env = os.environ.copy()
    if MSYS2_UCRT64_BIN.is_dir():
        env["PATH"] = f"{MSYS2_UCRT64_BIN}{os.pathsep}{env.get('PATH', '')}"

    start = time.perf_counter()
    try:
        if psutil is not None:
            proc = psutil.Popen(
                args,
                cwd=dataset.network_path.parent,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            peak_rss = 0
            while proc.poll() is None:
                try:
                    peak_rss = max(peak_rss, proc.memory_info().rss)
                except psutil.NoSuchProcess:
                    break
                time.sleep(0.02)
            _, stderr = proc.communicate()
            returncode = proc.returncode
            peak_rss_mb = peak_rss / (1024 * 1024)
        else:
            result = subprocess.run(
                args,
                cwd=dataset.network_path.parent,
                env=env,
                capture_output=True,
                text=True,
            )
            stderr, returncode = result.stderr, result.returncode
            peak_rss_mb = None
    except OSError as exc:
        return TrialOutcome(error=f"failed to launch: {exc}")
    runtime_s = time.perf_counter() - start

    if returncode != 0:
        return TrialOutcome(runtime_s=runtime_s, error=f"exit {returncode}: {stderr.strip()[:300]}")

    tree_path = out_dir / f"{dataset.network_path.stem}.tree"
    try:
        codelength, _num_modules = parse_tree_header(tree_path)
    except (FileNotFoundError, RuntimeError) as exc:
        return TrialOutcome(runtime_s=runtime_s, error=str(exc))
    finally:
        tree_path.unlink(missing_ok=True)

    return TrialOutcome(codelength=codelength, runtime_s=runtime_s, peak_rss_mb=peak_rss_mb)


def benchmark_dataset(version: str, binary_path: Path, dataset: DatasetInfo, work_dir: Path) -> dict:
    codelengths, runtimes, peak_rss = [], [], []
    errors = []
    for trial in range(NUM_TRIALS):
        seed = 1000 * (trial + 1) + hash((dataset.source, dataset.name, version)) % 1000
        with tempfile.TemporaryDirectory(dir=work_dir) as trial_out:
            outcome = run_trial(binary_path, dataset, seed, Path(trial_out))
        if outcome.error:
            errors.append(f"trial {trial + 1}: {outcome.error}")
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
        "trials_requested": NUM_TRIALS,
        "trials_succeeded": len(codelengths),
        "min_codelength": min(codelengths) if codelengths else "",
        "avg_codelength": statistics.mean(codelengths) if codelengths else "",
        "std_codelength": statistics.pstdev(codelengths) if len(codelengths) > 1 else (0.0 if codelengths else ""),
        "avg_runtime_s": statistics.mean(runtimes) if runtimes else "",
        "avg_peak_ram_mb": statistics.mean(peak_rss) if peak_rss else "",
        "errors": " | ".join(errors),
    }


def main() -> None:
    binaries = discover_binaries()
    if not binaries:
        print(f"No infomap_v*.exe binaries found in {BIN_DIR}", file=sys.stderr)
        sys.exit(1)
    print(f"Found {len(binaries)} Infomap binaries: {', '.join(v for v, _ in binaries)}")
    if psutil is None:
        print("psutil not installed; peak RAM will be left blank (runtime is still measured).")

    rows: list[dict] = []
    datasets_used = 0
    with tempfile.TemporaryDirectory(prefix="infomap_benchmark_") as tmp_root:
        tmp_root_path = Path(tmp_root)
        for source_name, module in SOURCES.items():
            if TOTAL_DATASET_BUDGET is not None and datasets_used >= TOTAL_DATASET_BUDGET:
                break
            print(f"\n=== {source_name} ===")
            source_dir = tmp_root_path / source_name
            source_dir.mkdir()
            datasets = load_small_datasets(source_name, module, source_dir)
            for dataset in datasets:
                if TOTAL_DATASET_BUDGET is not None and datasets_used >= TOTAL_DATASET_BUDGET:
                    break
                print(f"  {dataset.name}: {dataset.nodes} nodes, {dataset.edges} edges")
                for version, binary_path in binaries:
                    print(f"    running {binary_path.name} x{NUM_TRIALS} trials...")
                    row = benchmark_dataset(version, binary_path, dataset, source_dir)
                    if row["errors"]:
                        print(f"      errors: {row['errors']}")
                    rows.append(row)
                datasets_used += 1

    fieldnames = [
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
    with open(OUTPUT_CSV, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
    print(f"\nWrote {len(rows)} rows to {OUTPUT_CSV}")


if __name__ == "__main__":
    main()
