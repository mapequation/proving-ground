"""Does a newer netgamut read our networks differently? (written for 0.4.0 -> 0.5.0)

For every network of the weighted rerun (networks_v2.csv), re-reads the cached
download with the netgamut found on the Python path, writes its link-list in
memory exactly as run_benchmarks_cluster.py does (labels numbered 0..n-1 in
order of first appearance, one line "u v weight" per row), and compares it,
byte for byte (SHA-256), with the .net file the rerun used. Also counts the
nodes the source's node table lists without any link ("isolated"), which our
link-lists leave out.

No new downloads are needed: the files are in the netgamut cache. To try a
new version without touching the environment the other jobs use:

    pip install --no-deps --target ng050 netgamut==0.5.0
    PYTHONPATH=ng050 python check_netgamut_update.py --output netgamut050_check.csv

Columns: identical (same file), old_/new_ nodes, edges, rows, total_weight,
isolated (node-table nodes without links; empty where the source has no node
table), error.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import importlib
import json
import os
import re
import sys
import tarfile
import time
from pathlib import Path

DEFAULT_DATA_ROOT = Path("/pfs/proj/nobackup/fs/projnb10/icelab-complex-networks/bogi/Networks")


def sanitize(name: str) -> str:
    return re.sub(r"[^\w.-]+", "_", name).strip("_") or "dataset"


def allow_tar_filter_on_old_python() -> None:
    """As in run_benchmarks_cluster.py: netgamut's tar filter on Python < 3.11.4."""
    if hasattr(tarfile, "data_filter"):
        return
    original = tarfile.TarFile.extractall

    def extractall(self, path=".", members=None, *, numeric_owner=False, filter=None):
        root = os.path.realpath(path)
        chosen = list(members) if members is not None else self.getmembers()
        for member in chosen:
            target = os.path.realpath(os.path.join(root, member.name))
            if not (member.isfile() or member.isdir()) or os.path.commonpath([root, target]) != root:
                raise tarfile.TarError(f"refusing to unpack {member.name!r}")
        return original(self, path, chosen, numeric_owner=numeric_owner)

    tarfile.TarFile.extractall = extractall


def links(handle):
    """(source, target, weight) as run_benchmarks_cluster.netgamut_links reads them."""
    rows = handle.to_state_network(order=1)._physical_links() if hasattr(handle, "to_state_network") else handle._links()
    for u, v, w in rows:
        yield u, v, 1.0 if w is None or w != w else float(w)


def weight_text(w: float) -> str:
    return str(int(w)) if w.is_integer() and abs(w) < 2**53 else repr(w)


def read_new(handle, directed: bool) -> dict:
    """The link-list the new version gives, as a hash and the counts of its JSON record."""
    digest = hashlib.sha256()
    ids: dict = {}
    pairs: set[int] = set()
    rows, total = 0, 0.0
    buffer = []
    for u, v, w in links(handle):
        a = ids.setdefault(u, len(ids))
        b = ids.setdefault(v, len(ids))
        lo, hi = (b, a) if not directed and b < a else (a, b)
        pairs.add((lo << 32) | hi)
        rows += 1
        total += w
        buffer.append(f"{a} {b} {weight_text(w)}\n")
        if len(buffer) >= 100_000:
            digest.update("".join(buffer).encode("utf-8"))
            buffer.clear()
    digest.update("".join(buffer).encode("utf-8"))
    isolated = None
    listed = getattr(handle, "_listed_nodes", None)
    if listed is not None:
        try:
            isolated = len(set(listed()) - set(ids))
        except Exception:
            isolated = None
    return {"sha": digest.hexdigest(), "nodes": len(ids), "edges": len(pairs), "rows": rows,
            "total_weight": total, "isolated": isolated}


def file_sha(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


COLUMNS = ["source", "dataset", "directed", "identical", "old_nodes", "new_nodes", "old_edges", "new_edges",
           "old_rows", "new_rows", "old_total_weight", "new_total_weight", "isolated", "seconds", "error"]


def main() -> None:
    sys.stdout.reconfigure(line_buffering=True)
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--network-file", type=Path, default=Path("networks_v2.csv"))
    ap.add_argument("--data-root", type=Path, default=None)
    ap.add_argument("--output", type=Path, default=Path("netgamut_check.csv"))
    ap.add_argument("--source", action="append", help="only this source (repeatable)")
    a = ap.parse_args()

    allow_tar_filter_on_old_python()
    import netgamut
    data_root = a.data_root or Path(os.environ.get("BENCHMARK_DATA_ROOT", DEFAULT_DATA_ROOT))
    if netgamut.CACHE_ENV_VAR not in os.environ:
        netgamut.set_cache_dir(data_root / "cache_netgamut")
    print(f"netgamut {netgamut.__version__} from {Path(netgamut.__file__).parent}")

    with open(a.network_file, newline="", encoding="utf-8") as f:
        wanted = [(r["source"], r["dataset"]) for r in csv.DictReader(f)]
    if a.source:
        wanted = [w for w in wanted if w[0] in a.source]
    done = set()
    if a.output.exists():
        with open(a.output, newline="", encoding="utf-8") as f:
            done = {(r["source"], r["dataset"]) for r in csv.DictReader(f)}
    new_file = not a.output.exists()
    with open(a.output, "a", newline="", encoding="utf-8") as out:
        writer = csv.DictWriter(out, fieldnames=COLUMNS)
        if new_file:
            writer.writeheader()
        modules: dict = {}
        for i, (source, dataset) in enumerate(wanted, 1):
            if (source, dataset) in done:
                continue
            net = data_root / "infomap_input_v2" / source / f"{sanitize(dataset)}.net"
            row = {"source": source, "dataset": dataset}
            started = time.perf_counter()
            try:
                meta = json.loads(net.with_suffix(".json").read_text(encoding="utf-8"))
                directed = bool(meta["directed"])
                module = modules.setdefault(source, importlib.import_module(f"netgamut.{source}"))
                new = read_new(module.load(dataset), directed)
                row.update(directed=directed, identical=new["sha"] == file_sha(net),
                           old_nodes=meta["nodes"], new_nodes=new["nodes"], old_edges=meta["edges"],
                           new_edges=new["edges"], old_rows=meta["rows"], new_rows=new["rows"],
                           old_total_weight=meta["total_weight"], new_total_weight=new["total_weight"],
                           isolated=new["isolated"])
            except Exception as exc:
                row["error"] = repr(exc)[:300]
            row["seconds"] = round(time.perf_counter() - started, 1)
            writer.writerow(row)
            out.flush()
            flag = "ERROR " + row["error"] if row.get("error") else ("same" if row["identical"] else
                   f"DIFFERS nodes {row['old_nodes']}->{row['new_nodes']}, rows {row['old_rows']}->{row['new_rows']}")
            iso = f", isolated {row.get('isolated')}" if row.get("isolated") else ""
            print(f"[{i}/{len(wanted)}] {source}/{dataset}: {flag}{iso}")


if __name__ == "__main__":
    main()
