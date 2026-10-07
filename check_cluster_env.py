"""Check that this machine is ready to run run_benchmarks_cluster.py.

Run it with the benchmark's virtual environment activated, on a login node
(and, for the binary check that matters, also inside a short job on the node
type the benchmark will use):

    python check_cluster_env.py
    python check_cluster_env.py --data-root /pfs/.../bogi/Networks

Prints one line per check: OK, WARN (works, but something is missing or
odd) or FAIL (the benchmark will not run correctly). Changes nothing.
"""

from __future__ import annotations

import argparse
import importlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
from collections import Counter
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent
BIN_DIR = REPO_ROOT / "bin"
DEFAULT_DATA_ROOT = Path("/pfs/proj/nobackup/fs/projnb10/icelab-complex-networks/bogi/Networks")

results: list[str] = []


def report(status: str, what: str, detail: str = "") -> None:
    results.append(status)
    print(f"[{status:4}] {what}" + (f": {detail}" if detail else ""))


def version_of(module) -> str:
    return getattr(module, "__version__", None) or "installed"


def check_python() -> None:
    v = sys.version_info
    text = platform.python_version()
    if v < (3, 11):
        report("FAIL", "Python", f"{text}; the networks package needs >= 3.11")
    elif v < (3, 11, 4):
        report("WARN", "Python", f"{text}; < 3.11.4 cannot unpack .tar.gz bundles (paths source, see report section 10)")
    else:
        report("OK", "Python", text)
    venv = os.environ.get("VIRTUAL_ENV")
    report("OK" if venv else "WARN", "Virtual environment", venv or "none active (activate the benchmark venv first)")


def check_packages() -> None:
    required = [("networks", "mapequation-networks"), ("platformdirs", "platformdirs")]
    for module, dist in required:
        try:
            report("OK", dist, version_of(importlib.import_module(module)))
        except Exception as exc:
            report("FAIL", dist, f"not importable ({exc}); pip install {dist}")

    try:
        report("OK", "psutil", version_of(importlib.import_module("psutil")))
    except Exception:
        report("WARN", "psutil", "missing: peak RAM stays empty and the memory check is off; pip install psutil")

    try:
        importlib.import_module("torch_geometric")
        report("OK", "torch_geometric", "pyg networks can be loaded for the first time")
    except Exception:
        report("WARN", "torch_geometric", "missing: only pyg networks already in the cache can be read")

    # Step 2 (compute_features.py) only; the benchmark itself does not need them.
    for module, dist in [("igraph", "igraph"), ("numpy", "numpy")]:
        try:
            report("OK", f"{dist} (step 2)", version_of(importlib.import_module(module)))
        except Exception:
            report("WARN", f"{dist} (step 2)", f"missing; compute_features.py needs it: pip install {dist}")


def glibc_needed(binary: Path) -> str | None:
    if not shutil.which("objdump"):
        return None
    out = subprocess.run(["objdump", "-T", str(binary)], capture_output=True, text=True).stdout
    versions = sorted(set(re.findall(r"GLIBC_([\d.]+)", out)), key=lambda v: tuple(map(int, v.split("."))))
    return versions[-1] if versions else None


def check_binaries() -> None:
    windows = os.name == "nt"
    binaries = [
        b for b in sorted(BIN_DIR.glob("infomap_v*"))
        if (b.suffix == ".exe") == windows and b.is_file()
    ]
    if not binaries:
        report("FAIL", "Infomap binaries", f"none named infomap_v<version>{'.exe' if windows else ''} in {BIN_DIR}")
        return
    node_glibc = platform.libc_ver()[1] if not windows else None
    for b in binaries:
        if not os.access(b, os.X_OK):
            report("FAIL", b.name, f"not executable; chmod +x {b}")
            continue
        try:
            run = subprocess.run([str(b), "--version"], capture_output=True, text=True, timeout=30)
            started = run.returncode == 0 and run.stdout.strip()
        except Exception as exc:
            run, started = None, False
            detail = str(exc)
        else:
            detail = (run.stdout or run.stderr).strip().splitlines()[0] if (run.stdout or run.stderr).strip() else ""
        needed = None if windows else glibc_needed(b)
        glibc = f"needs glibc {needed}, node has {node_glibc}" if needed else ""
        if not started:
            report("FAIL", b.name, f"does not start here ({detail[:120]}) {glibc}".strip())
        elif needed and tuple(map(int, needed.split("."))) > (2, 35):
            report("WARN", b.name, f"{detail}; {glibc} -- will fail on glibc-2.35 nodes such as b-cn1701; rebuild with build_infomap.sh")
        else:
            report("OK", b.name, f"{detail}{'; ' + glibc if glibc else ''}")


def check_script() -> None:
    script = REPO_ROOT / "run_benchmarks_cluster.py"
    if not script.exists():
        report("FAIL", "run_benchmarks_cluster.py", f"not found in {REPO_ROOT}")
        return
    text = script.read_text(encoding="utf-8")
    features = {
        "best-trial columns (step 1)": "best_trial_columns",
        "known non-networks": "KNOWN_NON_NETWORKS",
        "catalog plausibility check": "catalog_mismatch",
        "--per-source": "--per-source",
        ".part cleanup": "partial.unlink(missing_ok=True)",
    }
    missing = [name for name, marker in features.items() if marker not in text]
    if missing:
        report("FAIL", "run_benchmarks_cluster.py", "outdated, missing: " + ", ".join(missing) + " -- copy the current version")
    else:
        report("OK", "run_benchmarks_cluster.py", "current version")
    for name in ("compute_features.py", "submit_features.sh"):
        present = (REPO_ROOT / name).exists()
        report("OK" if present else "WARN", f"{name} (step 2)", "present" if present else "not copied yet")
    submit = REPO_ROOT / "submit_benchmark.sh"
    if submit.exists():
        ok = 'run_benchmarks_cluster.py "$@"' in submit.read_text(encoding="utf-8")
        report("OK" if ok else "WARN", "submit_benchmark.sh", "passes options through" if ok else 'does not run run_benchmarks_cluster.py "$@"')


def check_data(data_root: Path) -> None:
    if not data_root.is_dir():
        report("WARN", "Data root", f"{data_root} does not exist (it is created on the first run, and everything is downloaded again)")
        return
    usage = shutil.disk_usage(data_root)
    report("OK", "Data root", f"{data_root} ({usage.free / 2**30:.0f} GB free on that filesystem)")
    statuses = Counter()
    for meta in (data_root / "infomap_input").glob("*/*.json"):
        try:
            statuses[json.loads(meta.read_text(encoding="utf-8")).get("status", "?")] += 1
        except Exception:
            statuses["unreadable"] += 1
    if statuses:
        report("OK", "Converted networks", ", ".join(f"{n} {s}" for s, n in statuses.most_common()))
    else:
        report("WARN", "Converted networks", "none yet; the first run downloads and converts everything")
    leftovers = list((data_root / "infomap_input").glob("*/*.part"))
    if leftovers:
        report("WARN", "Leftover .part files", f"{len(leftovers)} (harmless; delete with: rm {data_root}/infomap_input/*/*.part)")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data-root", type=Path, default=Path(os.environ.get("BENCHMARK_DATA_ROOT", DEFAULT_DATA_ROOT)))
    args = parser.parse_args()

    print(f"Host: {platform.node()}  ({platform.platform()})\n")
    check_python()
    check_packages()
    check_binaries()
    check_script()
    check_data(args.data_root)

    fails, warns = results.count("FAIL"), results.count("WARN")
    print(f"\n{fails} FAIL, {warns} WARN" + (" -- ready to submit" if not fails else " -- fix the FAIL lines first"))
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
