"""Codelength of the planted LFR modules, by the two-level map equation.

For every LFR network (generate_lfr.py) the planted partition (<name>.planted)
is scored with the same formula Infomap minimises, so it can be compared with
the codelength Infomap found:  delta = planted - Infomap.

    delta > 0   Infomap found a SHORTER description than the planted modules
                (the planted modules are not the map equation's optimum)
    delta < 0   the planted modules are shorter than what Infomap found
                (Infomap's search missed a better solution)

Undirected, unweighted network with m links; node flow p_a = degree_a / 2m;
module exit flow q_i = (links leaving module i) / 2m; q = sum q_i;
p_i = sum of p_a in module i. In bits:

    L = q log q - 2 sum q_i log q_i - sum p_a log p_a + sum (q_i + p_i) log(q_i + p_i)

One module only: L = - sum p_a log p_a (the one-level codelength).
Check: --verify runs Infomap (--two-level --no-infomap with the planted
partition as cluster data) on a few networks and compares.

    python planted_codelength.py                       # all networks in <data-root>/infomap_input_v2/lfr
    python planted_codelength.py --folder <dir> --output lfr_planted.csv
    python planted_codelength.py --folder <dir> --verify bin/infomap_v2.15.1.exe
"""

from __future__ import annotations

import argparse
import csv
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np


def plogp(x: np.ndarray | float) -> np.ndarray | float:
    x = np.asarray(x, dtype=float)
    out = np.zeros_like(x)
    nz = x > 0
    out[nz] = x[nz] * np.log2(x[nz])
    return out if out.ndim else float(out)


def map_equation(u: np.ndarray, v: np.ndarray, module: np.ndarray) -> tuple[float, float]:
    """Two-level codelength of `module` (one id per node), and the one-level codelength."""
    n = len(module)
    two_m = 2.0 * len(u)
    p = (np.bincount(u, minlength=n) + np.bincount(v, minlength=n)) / two_m
    one_level = -plogp(p).sum()
    _, mod = np.unique(module, return_inverse=True)
    cut = mod[u] != mod[v]
    k = mod.max() + 1
    q_i = (np.bincount(mod[u[cut]], minlength=k) + np.bincount(mod[v[cut]], minlength=k)) / two_m
    p_i = np.bincount(mod, weights=p, minlength=k)
    q = q_i.sum()
    if k == 1:
        return one_level, one_level
    L = plogp(q) - 2 * plogp(q_i).sum() - plogp(p).sum() + plogp(q_i + p_i).sum()
    return float(L), float(one_level)


def read_links(path: Path) -> tuple[np.ndarray, np.ndarray]:
    # Lines "u v 1": read all numbers at once, three per line.
    a = np.array(path.read_text(encoding="utf-8").split(), dtype=np.float64).reshape(-1, 3)
    return a[:, 0].astype(np.int64), a[:, 1].astype(np.int64)


def score(net: Path) -> dict:
    u, v = read_links(net)
    module = np.loadtxt(net.with_suffix(".planted"), dtype=np.int64)
    L, one = map_equation(u, v, module)
    return {"dataset": net.stem, "nodes": len(module), "edges": len(u),
            "planted_modules": len(np.unique(module)), "planted_codelength": L, "one_level_codelength": one}


def verify(nets: list[Path], infomap: Path) -> None:
    for net in nets:
        mine = score(net)["planted_codelength"]
        module = np.loadtxt(net.with_suffix(".planted"), dtype=np.int64)
        with tempfile.TemporaryDirectory() as tmp:
            clu = Path(tmp) / "planted.clu"
            clu.write_text("".join(f"{a} {m + 1}\n" for a, m in enumerate(module)))
            res = subprocess.run([str(infomap), str(net), tmp, "--two-level", "--no-infomap", "--silent",
                                  "--cluster-data", str(clu), "--tree", "--out-name", "planted"],
                                 capture_output=True, text=True)
            tree = next(Path(tmp).glob("*.tree"), None)
            if tree is None:
                print(f"{net.stem}: Infomap failed: {res.stderr.strip()[:300]}")
                continue
            head = [l for l in tree.read_text().splitlines() if l.startswith("#")]
            infomap_L = next(float(l.split()[-2]) for l in head if "codelength" in l.lower())
        print(f"{net.stem}: mine {mine:.6f}  Infomap {infomap_L:.6f}  diff {mine - infomap_L:+.2e}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--folder", type=Path, default=None, help="folder with the lfr .net/.planted files")
    ap.add_argument("--output", type=Path, default=Path("lfr_planted_codelength.csv"))
    ap.add_argument("--verify", type=Path, default=None, help="Infomap binary: compare on 5 networks and stop")
    a = ap.parse_args()
    folder = a.folder
    if folder is None:
        from compute_features import resolve_data_root
        folder = resolve_data_root(None) / "infomap_input_v2" / "lfr"
    nets = sorted(p for p in folder.glob("lfr_*.net") if p.with_suffix(".planted").exists())
    if a.verify:
        verify(nets[:: max(1, len(nets) // 5)][:5], a.verify)
        return
    with open(a.output, "w", newline="", encoding="utf-8") as f:
        w = None
        for i, net in enumerate(nets, 1):
            row = score(net)
            if w is None:
                w = csv.DictWriter(f, fieldnames=list(row))
                w.writeheader()
            w.writerow(row)
            print(f"[{i}/{len(nets)}] {row['dataset']}: planted {row['planted_codelength']:.5f} bits", flush=True)
    print(f"\n{len(nets)} networks -> {a.output}")


if __name__ == "__main__":
    main()
