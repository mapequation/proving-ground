"""Which network properties explain the codelength spread? Machine learning with scikit-learn.

Targets come from the 30-run variability experiment (var30_runs_*.csv), the
features from compute_features.py (network_features.csv):

  Regression (networks with spread > 0; target log10 of the spread):
    rel_mean3  mean of the spreads of runs 1-10, 11-20, 21-30, in %   (main)
    rel_30     spread of all 30 runs, in %
    abs_mean3  as rel_mean3 but in bits (worst - best codelength)    (check)
    abs_30     as rel_30 but in bits                                 (check)
  Classification (all networks): high spread = relative spread > --threshold %
    high_mean3, high_30

Spread of a set of runs = (worst - best codelength) / best * 100, as in the
report. Every model is scored with repeated k-fold cross-validation, so the
scores are on networks the model did not see, and compared with a dummy model
(always the mean / the majority class). For the best model of each target,
permutation importance on the held-out folds says how much the score drops
when one property is shuffled; the rank correlation (Spearman) with the
target gives its direction. Strongly correlated properties (e.g. nodes,
edges, density) share what they explain, so they are also shuffled together
as groups (|Spearman| >= --group-threshold). Depth-3 decision trees, fitted on all networks
with the untransformed values, give readable rules.

Codelength savings of the best run (an Infomap result, not a network
property) is tried as an extra feature in a second feature set
("+ savings"), never in the main one.

Hidden copies of duplicate networks (DUPLICATES in generate_report.py) are
left out. Needs scikit-learn, scipy, numpy (system Python 3.12 here):

    py -3.12 spread_ml.py
    py -3.12 spread_ml.py --repeats 3          # quick
"""

from __future__ import annotations

import argparse
import csv
import glob
import math
import sys
import time
import warnings
from pathlib import Path

import numpy as np
from scipy.stats import spearmanr
from sklearn.base import clone
from sklearn.dummy import DummyClassifier, DummyRegressor
from sklearn.ensemble import (GradientBoostingClassifier, GradientBoostingRegressor,
                              RandomForestClassifier, RandomForestRegressor)
from sklearn.impute import SimpleImputer
from sklearn.inspection import permutation_importance
from sklearn.linear_model import LassoCV, LinearRegression, LogisticRegression
from sklearn.metrics import average_precision_score, balanced_accuracy_score, mean_absolute_error, r2_score, roc_auc_score
from sklearn.model_selection import RepeatedKFold, RepeatedStratifiedKFold
from sklearn.neighbors import KNeighborsClassifier, KNeighborsRegressor
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.svm import SVC, SVR
from sklearn.tree import DecisionTreeClassifier, DecisionTreeRegressor, export_text

sys.path.insert(0, str(Path(__file__).parent))
from generate_report import DUPLICATES, PCA_FEATURES  # noqa: E402

SETS = [(1, 10), (11, 20), (21, 30)]
# Properties computed later than the PCA list (compute_features.py
# --add-columns); used when the features CSV has values for them.
EXTRA_FEATURES = [
    ["feat:degree_std", "log", None],
    ["feat:leaf_share", "none", None],
    ["feat:twin_share", "none", None],
    ["feat:mixing_time", "log", None],
    ["feat:hashimoto_radius", "log", None],
    ["feat:degree_entropy", "none", None],
    ["feat:degree_gini", "none", None],
    ["feat:degree_skewness", "asinh", None],
]
OUT = Path("variability/runs30/analysis/ml")

# Weighted counterparts (compute_features.py w_ columns) of structural
# properties: --feature-set weighted swaps each structural one for its
# counterpart, "both" adds them. Equal to the structural value when all
# weights are equal.
WEIGHTED_SWAP = {
    "feat:max_degree": ["feat:w_max_strength_ratio", "log", None],
    "feat:degree_heterogeneity": ["feat:w_strength_heterogeneity", "log", None],
    "feat:degree_std": ["feat:w_strength_cv", "log1p", None],
    "feat:degree_gini": ["feat:w_strength_gini", "none", None],
    "feat:degree_skewness": ["feat:w_strength_skewness", "asinh", None],
    "feat:reciprocity": ["feat:w_reciprocity", "none", 1],
    "feat:degree_assortativity": ["feat:w_strength_assortativity", "none", None],
    "feat:transitivity": ["feat:w_transitivity", "none", None],
    "feat:avg_local_clustering": ["feat:w_avg_local_clustering", "none", None],
    "feat:mixing_time": ["feat:w_mixing_time", "log", None],
}
# How uneven the link weights are (0 for unweighted networks).
WEIGHT_SPREAD = [["feat:weight_cv", "log1p", None]]


def feature_spec(feature_set: str) -> list:
    """[key, transform, fill] of the chosen feature set, each property once.

    structure: the report's PCA properties (link weights ignored).
    weighted:  the same, with each property that has a weighted counterpart
               replaced by it, plus weight_cv.
    both:      structure plus all weighted counterparts and weight_cv.
    """
    seen, base = set(), []
    for item in PCA_FEATURES + EXTRA_FEATURES:  # EXTRA repeats properties the PCA list gained later
        if item[0] not in seen:
            seen.add(item[0])
            base.append(item)
    if feature_set == "structure":
        return base
    if feature_set == "weighted":
        return [WEIGHTED_SWAP.get(k, [k, tr, fill]) for k, tr, fill in base] + WEIGHT_SPREAD
    return base + list(WEIGHTED_SWAP.values()) + WEIGHT_SPREAD


# ----------------------------------------------------------------- data

def load_targets(paths: list[str]) -> dict[str, dict]:
    """Per network with all 30 runs: the spread targets and the codelength
    savings of the best run."""
    runs: dict[str, dict[int, tuple[float, float | None]]] = {}
    for path in paths:
        with open(path, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                if r["warmup"] == "True" or r.get("error") or not r["codelength"]:
                    continue
                sav = float(r["relative_savings_pct"]) if r.get("relative_savings_pct") else None
                runs.setdefault(f"{r['source']}/{r['dataset']}", {})[int(r["run"])] = (float(r["codelength"]), sav)
    out = {}
    for label, by_run in runs.items():
        if not all(i in by_run for i in range(1, 31)):
            continue
        cl = [by_run[i][0] for i in range(1, 31)]
        if min(cl) <= 0:
            continue
        sets = [cl[lo - 1:hi] for lo, hi in SETS]
        rel = lambda v: 100 * (max(v) - min(v)) / min(v)  # noqa: E731
        best = min(range(30), key=lambda k: cl[k])
        out[label] = {
            "rel_mean3": float(np.mean([rel(s) for s in sets])),
            "rel_30": rel(cl),
            "abs_mean3": float(np.mean([max(s) - min(s) for s in sets])),
            "abs_30": max(cl) - min(cl),
            "savings": by_run[best + 1][1],
        }
    return out


def load_features(path: Path, labels: list[str], feature_set: str = "structure"
                  ) -> tuple[list[str], np.ndarray, np.ndarray, list[str]]:
    """Feature matrix (transformed for the models, raw for the trees). The
    fill rules of the PCA list apply: undirected networks get reciprocity 1
    and largest strong component = largest component. Missing values stay
    NaN (imputed inside the cross-validation)."""
    rows = {}
    with open(path, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            rows[f"{r['source']}/{r['dataset']}"] = r
    spec = []
    for key, tr, fill in feature_spec(feature_set):
        col = key.split(":", 1)[1]
        # undirected networks get the fill value of a directed-only property
        have = sum(1 for l in labels if l in rows and (rows[l].get(col, "") != ""
                                                        or (fill is not None and rows[l]["directed"] != "True")))
        if have < 0.8 * len(labels):
            print(f"  (feature {col} left out: values for only {have} of {len(labels)} networks)")
            continue
        spec.append((col, tr, fill))
    raw = np.full((len(labels), len(spec)), np.nan)
    for i, l in enumerate(labels):
        r = rows[l]
        directed = r["directed"] == "True"
        for j, (col, tr, fill) in enumerate(spec):
            v = r.get(col, "")
            if v == "" and fill is not None and not directed:
                v = fill if isinstance(fill, (int, float)) else r.get(fill, "")
            if v != "":
                raw[i, j] = float(v)
    X = raw.copy()
    for j, (_, tr, _) in enumerate(spec):
        if tr == "log":
            X[:, j] = np.where(raw[:, j] > 0, np.log10(np.where(raw[:, j] > 0, raw[:, j], 1)), np.nan)
        elif tr == "log1p":
            X[:, j] = np.log10(1 + raw[:, j])
        elif tr == "asinh":  # like a log for large values, but allows 0 and negatives
            X[:, j] = np.arcsinh(raw[:, j])
    names = [c for c, _, _ in spec]
    return names, X, raw, [tr for _, tr, _ in spec]


# --------------------------------------------------------------- models

def regressors(seed: int) -> dict:
    scaled = lambda m: make_pipeline(SimpleImputer(strategy="median"), StandardScaler(), m)  # noqa: E731
    imputed = lambda m: make_pipeline(SimpleImputer(strategy="median"), m)  # noqa: E731
    return {
        "dummy (mean)": imputed(DummyRegressor()),
        "linear": scaled(LinearRegression()),
        "lasso": scaled(LassoCV(cv=5, random_state=seed, max_iter=20000)),
        "kNN (k=10)": scaled(KNeighborsRegressor(n_neighbors=10, weights="distance")),
        "SVR (RBF)": scaled(SVR(C=1.0)),
        "random forest": imputed(RandomForestRegressor(n_estimators=500, min_samples_leaf=3, n_jobs=-1, random_state=seed)),
        "gradient boosting": imputed(GradientBoostingRegressor(n_estimators=300, max_depth=2, learning_rate=0.05,
                                                               subsample=0.8, random_state=seed)),
    }


def classifiers(seed: int) -> dict:
    scaled = lambda m: make_pipeline(SimpleImputer(strategy="median"), StandardScaler(), m)  # noqa: E731
    imputed = lambda m: make_pipeline(SimpleImputer(strategy="median"), m)  # noqa: E731
    return {
        "dummy (majority)": imputed(DummyClassifier(strategy="prior")),
        "logistic": scaled(LogisticRegression(class_weight="balanced", max_iter=5000)),
        "kNN (k=10)": scaled(KNeighborsClassifier(n_neighbors=10, weights="distance")),
        "SVC (RBF)": scaled(SVC(class_weight="balanced", probability=True, random_state=seed)),
        "decision tree (depth 3)": imputed(DecisionTreeClassifier(max_depth=3, min_samples_leaf=5,
                                                                  class_weight="balanced", random_state=seed)),
        "random forest": imputed(RandomForestClassifier(n_estimators=500, min_samples_leaf=3, class_weight="balanced",
                                                        n_jobs=-1, random_state=seed)),
        "gradient boosting": imputed(GradientBoostingClassifier(n_estimators=300, max_depth=2, learning_rate=0.05,
                                                                subsample=0.8, random_state=seed)),
    }


def evaluate(models: dict, X: np.ndarray, y: np.ndarray, splits: list, kind: str) -> dict:
    """Mean and std over the folds of each model's held-out scores."""
    out = {}
    for name, model in models.items():
        scores: dict[str, list[float]] = {}
        for train, test in splits:
            m = clone(model).fit(X[train], y[train])
            if kind == "reg":
                p = m.predict(X[test])
                s = {"R2": r2_score(y[test], p), "MAE": mean_absolute_error(y[test], p)}
            else:
                prob = m.predict_proba(X[test])[:, 1]
                s = {"ROC-AUC": roc_auc_score(y[test], prob),
                     "balanced accuracy": balanced_accuracy_score(y[test], m.predict(X[test])),
                     "average precision": average_precision_score(y[test], prob)}
            for k, v in s.items():
                scores.setdefault(k, []).append(v)
        out[name] = {k: (float(np.mean(v)), float(np.std(v))) for k, v in scores.items()}
    return out


def importance(model, X: np.ndarray, y: np.ndarray, splits: list, kind: str, seed: int) -> tuple[np.ndarray, np.ndarray]:
    """Permutation importance on the held-out folds: the drop of R² / ROC-AUC
    when one feature is shuffled (mean and std over folds)."""
    scoring = "r2" if kind == "reg" else "roc_auc"
    per_fold = []
    for train, test in splits:
        m = clone(model).fit(X[train], y[train])
        r = permutation_importance(m, X[test], y[test], scoring=scoring, n_repeats=5, random_state=seed, n_jobs=-1)
        per_fold.append(r.importances_mean)
    a = np.array(per_fold)
    return a.mean(0), a.std(0)


def feature_groups(X: np.ndarray, threshold: float) -> list[list[int]]:
    """Features whose rank correlation is at least *threshold* in absolute
    value, grouped (average linkage); the others stay alone. Shuffling one
    member of such a group alone underrates it: the model can use the others."""
    from scipy.cluster.hierarchy import fcluster, linkage
    from scipy.spatial.distance import squareform
    Xi = SimpleImputer(strategy="median").fit_transform(X)
    rho = np.nan_to_num(spearmanr(Xi)[0])
    dist = 1 - np.abs(rho)
    np.fill_diagonal(dist, 0)
    labels = fcluster(linkage(squareform(dist, checks=False), "average"), t=1 - threshold, criterion="distance")
    groups: dict[int, list[int]] = {}
    for j, g in enumerate(labels):
        groups.setdefault(g, []).append(j)
    return sorted(groups.values())


def group_importance(model, X: np.ndarray, y: np.ndarray, splits: list, kind: str, groups: list[list[int]],
                     seed: int, n_repeats: int = 5) -> tuple[np.ndarray, np.ndarray]:
    """Permutation importance of whole groups: all members shuffled together
    (same permutation of the held-out networks)."""
    rng = np.random.default_rng(seed)

    def score(m, XX, yy):
        return r2_score(yy, m.predict(XX)) if kind == "reg" else roc_auc_score(yy, m.predict_proba(XX)[:, 1])

    per_fold = []
    for train, test in splits:
        m = clone(model).fit(X[train], y[train])
        base = score(m, X[test], y[test])
        drops = []
        for g in groups:
            d = []
            for _ in range(n_repeats):
                Xp = X[test].copy()
                Xp[:, g] = Xp[rng.permutation(len(test))][:, g]
                d.append(base - score(m, Xp, y[test]))
            drops.append(np.mean(d))
        per_fold.append(drops)
    a = np.array(per_fold)
    return a.mean(0), a.std(0)


# ----------------------------------------------------------------- main

def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--features", type=Path, default=Path("network_features.csv"))
    parser.add_argument("--runs", nargs="+", default=sorted(glob.glob("variability/runs30/runs/var30_runs_*.csv")))
    parser.add_argument("--threshold", type=float, default=1.0, help="high spread: relative spread above this %%")
    parser.add_argument("--folds", type=int, default=5)
    parser.add_argument("--repeats", type=int, default=10, help="repetitions of the k-fold split")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--keep-duplicates", action="store_true")
    parser.add_argument("--group-threshold", type=float, default=0.8,
                        help="features with |Spearman| at least this are shuffled together for the group importance")
    parser.add_argument("--feature-set", choices=["structure", "weighted", "both"], default="structure",
                        help="structure: properties ignoring link weights; weighted: their weighted counterparts "
                             "where they exist, plus weight_cv; both: all of them")
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    warnings.filterwarnings("ignore", category=UserWarning)
    started = time.time()

    targets = load_targets(args.runs)
    hidden = set() if args.keep_duplicates else {d[0] for d in DUPLICATES}
    feats_known = set()
    with open(args.features, newline="", encoding="utf-8") as f:
        feats_known = {f"{r['source']}/{r['dataset']}" for r in csv.DictReader(f) if not r.get("errors")}
    labels = sorted(l for l in targets if l not in hidden and l in feats_known)
    print(f"Networks: {len(labels)} (all 30 runs, features present"
          + ("" if args.keep_duplicates else ", duplicate copies left out") + ")")
    names, X, raw, transforms = load_features(args.features, labels, args.feature_set)
    print(f"Features ({len(names)}): {', '.join(names)}")
    savings = np.array([targets[l]["savings"] if targets[l]["savings"] is not None else np.nan for l in labels])
    X_sav = np.column_stack([X, savings])
    names_sav = names + ["codelength_savings"]
    args.out.mkdir(parents=True, exist_ok=True)

    # the data set as used
    with open(args.out / "ml_dataset.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        tcols = ["rel_mean3", "rel_30", "abs_mean3", "abs_30", "savings"]
        w.writerow(["network"] + names + tcols)
        for i, l in enumerate(labels):
            w.writerow([l] + [("" if math.isnan(v) else v) for v in raw[i]] + [targets[l][c] for c in tcols])

    score_rows, imp_rows, group_rows, rules = [], [], [], []
    tasks = [("reg", t) for t in ("rel_mean3", "rel_30", "abs_mean3", "abs_30")] + [("clf", t) for t in ("rel_mean3", "rel_30")]
    for kind, tname in tasks:
        yall = np.array([targets[l][tname] for l in labels])
        if kind == "reg":
            keep = yall > 0
            y = np.log10(yall[keep])
            task = f"regression log10({tname}), spread > 0"
            splits = list(RepeatedKFold(n_splits=args.folds, n_repeats=args.repeats, random_state=args.seed).split(y))
            models, main_metric = regressors(args.seed), "R2"
        else:
            keep = np.ones(len(labels), bool)
            y = (yall > args.threshold).astype(int)
            task = f"classification {tname} > {args.threshold:g}%"
            splits = list(RepeatedStratifiedKFold(n_splits=args.folds, n_repeats=args.repeats,
                                                  random_state=args.seed).split(y, y))
            models, main_metric = classifiers(args.seed), "ROC-AUC"
        print(f"\n=== {task}: {keep.sum()} networks" + (f", {int(y.sum())} high" if kind == "clf" else "") + " ===")

        best_by_set = {}
        for set_name, XX, nn in (("properties", X[keep], names), ("+ savings", X_sav[keep], names_sav)):
            res = evaluate(models, XX, y, splits, kind)
            if set_name == "properties":
                print(f"  {'model':26}" + "".join(f"{m:>22}" for m in next(iter(res.values()))))
            for model, sc in res.items():
                score_rows.append({"task": task, "target": tname, "kind": kind, "feature_set": set_name, "model": model,
                                   **{f"{k} mean": round(v[0], 4) for k, v in sc.items()},
                                   **{f"{k} sd": round(v[1], 4) for k, v in sc.items()}})
                if set_name == "properties":
                    print(f"  {model:26}" + "".join(f"{v[0]:>15.3f} ± {v[1]:.3f}" for v in sc.values()))
            best = max((m for m in res if not m.startswith("dummy")), key=lambda m: res[m][main_metric][0])
            best_by_set[set_name] = (best, res[best][main_metric][0])
            if set_name == "properties":
                best_model, XXp = best, XX
        b, s = best_by_set["+ savings"]
        print(f"  with codelength savings as an extra feature: best {b} {main_metric} {s:.3f} "
              f"(properties only: {best_by_set['properties'][1]:.3f})")

        # importance of the best model (properties only), on fewer splits
        imp_splits = splits[: args.folds * min(args.repeats, 3)]
        mean, sd = importance(models[best_model], XXp, y, imp_splits, kind, args.seed)
        order = np.argsort(-mean)
        print(f"  permutation importance ({best_model}; drop of {main_metric} when shuffled; direction = Spearman ρ with target):")
        for j in order:
            rho = spearmanr(raw[keep][:, j], y, nan_policy="omit")[0]
            imp_rows.append({"task": task, "target": tname, "kind": kind, "model": best_model, "feature": names[j],
                             "importance": round(float(mean[j]), 4), "importance_sd": round(float(sd[j]), 4),
                             "spearman_with_target": round(float(rho), 3)})
        for j in order[:8]:
            rho = spearmanr(raw[keep][:, j], y, nan_policy="omit")[0]
            print(f"    {names[j]:28} {mean[j]:+.3f} ± {sd[j]:.3f}   ρ {rho:+.2f}")

        groups = feature_groups(XXp, args.group_threshold)
        gmean, gsd = group_importance(models[best_model], XXp, y, imp_splits, kind, groups, args.seed)
        print(f"  grouped (|ρ| ≥ {args.group_threshold:g} shuffled together):")
        for k in np.argsort(-gmean):
            members = [names[j] for j in groups[k]]
            group_rows.append({"task": task, "target": tname, "kind": kind, "model": best_model,
                               "group": " + ".join(members), "size": len(members),
                               "importance": round(float(gmean[k]), 4), "importance_sd": round(float(gsd[k]), 4)})
        for k in np.argsort(-gmean)[:6]:
            print(f"    {' + '.join(names[j] for j in groups[k]):60} {gmean[k]:+.3f} ± {gsd[k]:.3f}")

        # readable rules: depth-3 tree on the raw values, all networks
        Xr = SimpleImputer(strategy="median").fit_transform(raw[keep])
        if kind == "clf":
            tree = DecisionTreeClassifier(max_depth=3, min_samples_leaf=5, class_weight="balanced", random_state=args.seed)
        else:
            tree = DecisionTreeRegressor(max_depth=3, min_samples_leaf=5, random_state=args.seed)
        tree.fit(Xr, y)
        text = export_text(tree, feature_names=names, decimals=4, show_weights=(kind == "clf"))
        if kind == "reg":
            text += "(value = predicted log10 spread; 10**value is the spread)\n"
        rules.append(f"=== {task} ===\n{text}")
    with open(args.out / "ml_scores.csv", "w", newline="", encoding="utf-8") as f:
        cols = list(dict.fromkeys(k for r in score_rows for k in r))
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        w.writerows(score_rows)
    with open(args.out / "ml_importance.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(imp_rows[0]))
        w.writeheader()
        w.writerows(imp_rows)
    with open(args.out / "ml_group_importance.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(group_rows[0]))
        w.writeheader()
        w.writerows(group_rows)
    (args.out / "ml_tree_rules.txt").write_text("\n".join(rules), encoding="utf-8")
    print(f"\nWrote ml_dataset.csv, ml_scores.csv, ml_importance.csv, ml_group_importance.csv, ml_tree_rules.txt to {args.out} "
          f"({time.time() - started:.0f} s)")


if __name__ == "__main__":
    main()
