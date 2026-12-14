"""LFR study: does the run-to-run spread depend on network size or on average degree?

Reads the 30-run job on the 180 LFR networks (generate_lfr.py) and writes
    lfr_analysis/lfr_spread.csv     one row per network (spread, modules, time, RAM)
    lfr_analysis/lfr_cells.csv      one row per setting (n, k, mu), mean over the 3 seeds
and prints the size x degree tables per mixing level and the regression.

Spread as for the real networks: 100 * (max - min) / min of the 30 codelengths
(warm-up run left out), in %; spread_bits = max - min.

    python lfr_analysis.py
    python lfr_analysis.py --runs cluster_results/10_lfr_nov18/lfr_var30_runs.csv
"""

from __future__ import annotations

import argparse
import re
from pathlib import Path

import numpy as np
import pandas as pd

NAME = re.compile(r"lfr_n(\d+)_k(\d+)_mu([\d.]+)_s(\d+)")


def per_network(runs: pd.DataFrame) -> pd.DataFrame:
    runs = runs[(runs.warmup.astype(str) != "True") & runs.error.isna()]
    rows = []
    for name, g in runs.groupby("dataset"):
        n, k, mu, seed = NAME.fullmatch(name).groups()
        c = g.codelength
        rows.append({
            "dataset": name, "n": int(n), "k": int(k), "mu": float(mu), "seed": int(seed),
            "edges": g.edges.iloc[0], "density": 2 * g.edges.iloc[0] / (int(n) * (int(n) - 1)),
            "runs": len(c), "best": c.min(), "spread_pct": 100 * (c.max() - c.min()) / c.min(),
            "spread_bits": c.max() - c.min(), "std_bits": c.std(), "distinct": c.round(6).nunique(),
            "top_modules": g.top_modules.median(), "levels": g.levels.median(),
            "time_s": g.infomap_time_s.median(), "ram_mb": g.peak_ram_mb.median(),
        })
    return pd.DataFrame(rows).sort_values(["mu", "n", "k", "seed"])


def ols(y: np.ndarray, X: pd.DataFrame) -> tuple[pd.Series, float]:
    A = np.column_stack([np.ones(len(X)), X.to_numpy(float)])
    beta, *_ = np.linalg.lstsq(A, y, rcond=None)
    r2 = 1 - ((y - A @ beta) ** 2).sum() / ((y - y.mean()) ** 2).sum()
    return pd.Series(beta, ["const", *X.columns]), r2


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--runs", type=Path, default=Path("cluster_results/10_lfr_nov18/lfr_var30_runs.csv"))
    p.add_argument("--out", type=Path, default=Path("lfr_analysis"))
    a = p.parse_args()
    a.out.mkdir(exist_ok=True)

    net = per_network(pd.read_csv(a.runs))
    net.to_csv(a.out / "lfr_spread.csv", index=False)
    cells = net.groupby(["mu", "n", "k"]).agg(
        spread_pct=("spread_pct", "mean"), spread_min=("spread_pct", "min"), spread_max=("spread_pct", "max"),
        spread_bits=("spread_bits", "mean"), best=("best", "mean"), top_modules=("top_modules", "mean"),
        time_s=("time_s", "mean"), ram_mb=("ram_mb", "mean")).reset_index()
    cells.to_csv(a.out / "lfr_cells.csv", index=False)

    pd.set_option("display.width", 160)
    print(f"{len(net)} networks, {net.runs.min()}-{net.runs.max()} runs each\n")
    for col, fmt in [("spread_pct", "{:.3f}"), ("spread_bits", "{:.4f}"), ("top_modules", "{:.0f}"),
                     ("time_s", "{:.2f}")]:
        print(f"=== {col} (mean of 3 seeds); rows n, columns k ===")
        for mu, g in cells.groupby("mu"):
            t = g.pivot(index="n", columns="k", values=col)
            print(f"mu = {mu}\n{t.map(fmt.format).to_string()}\n")

    # Regression on log spread; networks with spread 0 get half the smallest positive spread.
    pos = net.spread_pct[net.spread_pct > 0].min()
    y = np.log10(net.spread_pct.clip(lower=pos / 2))
    X = pd.DataFrame({"log10_n": np.log10(net.n), "log10_k": np.log10(net.k), "mu": net.mu})
    print(f"zero-spread networks: {(net.spread_pct == 0).sum()} (set to {pos / 2:.2e} % for the log)")
    print(f"corr(log n, log k) = {X.log10_n.corr(X.log10_k):.2f}; "
          f"corr(log n, log density) = {X.log10_n.corr(np.log10(net.density)):.2f}\n")
    full, r2 = ols(y.to_numpy(), X)
    print(f"log10 spread% ~ log10 n + log10 k + mu:  R2 = {r2:.3f}")
    print(full.round(3).to_string())
    print("\nR2 of each predictor alone, and how much R2 drops without it:")
    for c in X.columns:
        _, alone = ols(y.to_numpy(), X[[c]])
        _, without = ols(y.to_numpy(), X.drop(columns=c))
        print(f"  {c:8s} alone {alone:.3f}   drop {r2 - without:.3f}")
    Xd = pd.DataFrame({"log10_n": X.log10_n, "log10_density": np.log10(net.density), "mu": net.mu})
    dfull, dr2 = ols(y.to_numpy(), Xd)
    print(f"\nSame with density instead of k (identical fit, R2 = {dr2:.3f}):")
    print(dfull.round(3).to_string())
    for mu, g in net.groupby("mu"):
        yy = np.log10(g.spread_pct.clip(lower=pos / 2)).to_numpy()
        b, r = ols(yy, pd.DataFrame({"log10_n": np.log10(g.n), "log10_k": np.log10(g.k)}))
        print(f"mu {mu}: log10 n {b.log10_n:+.3f}, log10 k {b.log10_k:+.3f}, R2 {r:.3f}")


if __name__ == "__main__":
    main()
