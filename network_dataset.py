"""The benchmark networks as a scikit-learn dataset, shaped like load_digits().

    from network_dataset import load_networks
    networks = load_networks()            # instead of: digits = load_digits()
    X, y = networks.data, networks.target
    X, y = load_networks(return_X_y=True)

One row per network, one column per network property (compute_features.py),
with the same choices as the spread ML (spread_ml.py):

  - feature_set "structure" (link weights ignored), "weighted" (the
    weighted counterpart where one exists, plus weight_cv) or "both";
  - sizes and other wide-ranging properties on a log scale (the transform
    column of PCA_FEATURES), so that a few huge networks do not dominate;
  - undirected networks get reciprocity 1 and largest strong component =
    largest component (every link of an undirected network is mutual);
  - signed networks (jester, spanish_highschools) and the hidden copy of
    each duplicate pair are left out; LFR networks only with include_lfr.

Unlike load_digits, the columns have very different scales (log10 of nodes
runs 1-7, shares 0-1), so standardize them before PCA / k-means
(standardize=True here, or StandardScaler in your pipeline). A few values
are missing (e.g. mixing time of a network that falls apart); they are
filled with the column median (impute=True), as k-means cannot handle gaps.

target: the relative codelength spread of the 30 runs of Infomap 2.15.1
(v2 benchmark), 100 * (worst - best) / best, in percent. With
hard_threshold=1 it becomes True/False: True = "hard", spread above 1 %.
Networks without all 30 runs are left out.
"""

from __future__ import annotations

import csv
from pathlib import Path

import numpy as np
from sklearn.utils import Bunch

from generate_report import DUPLICATES, FEATURE_LABELS
from spread_ml import load_features, load_targets

HERE = Path(__file__).resolve().parent
FEATURES_CSV = HERE / "cluster_results/15_weighted_features_nov27/network_features_v2.csv"
RUNS_CSV = HERE / "cluster_results/v2_merged/v2var30_runs.csv"
SIGNED = {"netzschleuder/jester", "netzschleuder/spanish_highschools"}


def load_networks(*, feature_set: str = "structure", hard_threshold: float | None = None,
                  include_lfr: bool = False, keep_duplicates: bool = False, impute: bool = True,
                  standardize: bool = False, return_X_y: bool = False, as_frame: bool = False,
                  path: Path = FEATURES_CSV, runs_path: Path = RUNS_CSV):
    with open(path, newline="", encoding="utf-8") as f:
        rows = {f"{r['source']}/{r['dataset']}": r for r in csv.DictReader(f) if not r.get("errors")}
    spread = {l: t["rel_30"] for l, t in load_targets([str(runs_path)]).items()}  # % per network
    hidden = set() if keep_duplicates else {d[0] for d in DUPLICATES}
    labels = sorted(l for l, r in rows.items()
                    if l in spread and l not in SIGNED and l not in hidden
                    and (include_lfr or r["source"] != "lfr"))

    names, X, raw, transforms = load_features(path, labels, feature_set)
    if impute:
        med = np.nanmedian(X, axis=0)
        X = np.where(np.isnan(X), med, X)
    if standardize:
        X = (X - np.nanmean(X, axis=0)) / np.nanstd(X, axis=0)

    y = np.array([spread[l] for l in labels])              # relative spread in %
    if hard_threshold is not None:
        y = y > hard_threshold                             # True = hard network
        target_names = np.array([f"spread <= {hard_threshold} %", f"spread > {hard_threshold} %"])
        target_name = "hard"
    else:
        target_names = np.array(["relative spread (%)"])
        target_name = "spread_pct"

    if as_frame:
        import pandas as pd
        index = pd.Index(labels, name="network")           # rows named "source/dataset"
        X = pd.DataFrame(X, columns=names, index=index)
        y = pd.Series(y, index=index, name=target_name)
        raw = pd.DataFrame(raw, columns=names, index=index)

    if return_X_y:
        return X, y
    shown = [f"{FEATURE_LABELS.get(n, n)}" + (f" [{t}]" if t != "none" else "") for n, t in zip(names, transforms)]
    return Bunch(
        data=X,                      # (networks, properties), transformed as described above
        target=y,                    # spread in %, or True/False with hard_threshold
        frame=pd.concat([X, y], axis=1) if as_frame else None,  # data + target in one table
        target_names=target_names,   # what the target means (False / True with hard_threshold)
        feature_names=names,         # column names as in network_features_v2.csv
        feature_labels=shown,        # readable names, with the transform used
        transforms=transforms,       # per column: log, log1p, asinh or none
        raw=raw,                     # untransformed values (NaN where missing)
        networks=np.array(labels),   # "source/dataset" of each row
        DESCR=__doc__,
    )


if __name__ == "__main__":
    for fs in ("structure", "weighted", "both"):
        b = load_networks(feature_set=fs)
        print(f"{fs:9}: data {b.data.shape}, spread median {np.median(b.target):.3f} %")
    h = load_networks(hard_threshold=1, as_frame=True)
    print("hard (> 1 %):", h.target.value_counts().to_dict())
    print("features:", ", ".join(h.feature_names))
