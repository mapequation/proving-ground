"""Local run of the benchmark, with small defaults for a quick check on a PC.

Runs exactly the same code as run_benchmarks_cluster.py -- network selection,
streaming conversion, size and catalog checks, resume, retry, output columns
-- so local and cluster results are directly comparable. Only the defaults
below differ, and any option of the cluster script can be added on the
command line to override them, e.g.

    python run_benchmarks.py                                  # quick local run
    python run_benchmarks.py --dry-run                        # list, download nothing
    python run_benchmarks.py --source snap --per-source 5 --max-edges 50000

On Windows the infomap_v<version>.exe builds in bin/ are used, with the MSYS2
UCRT64 runtime added to PATH. Results go to benchmark_results_local.csv;
networks converted for Infomap are kept in Networks/ next to this script.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import networks

import run_benchmarks_cluster as bench

REPO_ROOT = Path(__file__).resolve().parent

LOCAL_DEFAULTS = [
    "--data-root", str(REPO_ROOT / "Networks"),
    "--output", str(REPO_ROOT / "benchmark_results_local.csv"),
    "--max-nodes", "5000",
    "--max-edges", "20000",
    "--per-source", "2",
]


def main() -> None:
    # Keep using the download cache the networks package already has on this
    # PC rather than downloading everything again into Networks/cache.
    os.environ.setdefault("NETWORKS_CACHE_DIR", str(networks.cache_dir()))
    # Defaults go first: argparse lets a later occurrence of an option win.
    sys.argv = [sys.argv[0], *LOCAL_DEFAULTS, *sys.argv[1:]]
    bench.main()


if __name__ == "__main__":
    main()
