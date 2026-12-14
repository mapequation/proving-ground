"""Merge the weighted (v2) results into one file per kind of result.

The cluster jobs wrote one file per source (18-19 November) plus later fixes
(20-24 November). For every kind of result this keeps, per network, the rows
of the LAST file in its list that contains the network, so a fix replaces the
broken rows:

    v2fix_*                 the 6 networks netgamut 0.4.0 read wrongly + sp_high_school
    pdist_v2_unicodelang    unicodelang (partition distance failed on its "-1" nodes)

Networks in EXCLUDE (negative weights) are dropped. Every value is copied as
text, unchanged. Then every output is checked against networks_v2.csv minus
EXCLUDE: each network present, with the expected number of rows, and no
errors.

    python merge_v2_results.py                      # writes cluster_results/v2_merged/
"""

from __future__ import annotations

import csv
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent
RES = REPO / "cluster_results"
B09, P11, F12 = RES / "09_v2_rerun_nov18", RES / "11_features_pdist_v2_nov19", RES / "12_fix_nov20"
OUT = RES / "v2_merged"
SOURCES = ["konect", "snap", "netzschleuder", "ogb", "pyg", "paths"]
EXCLUDE = {("netzschleuder", "spanish_highschools"), ("netzschleuder", "jester")}  # signed weights

# output name -> (input files, oldest first; rows per network; error column)
KINDS = {
    "v2_results.csv": ([B09 / f"v2_results_{s}.csv" for s in SOURCES] + [F12 / "v2fix_results.csv"], 3, "errors"),
    "v2var30_summary.csv": ([B09 / f"v2var30_summary_{s}.csv" for s in SOURCES] + [F12 / "v2fix_var30_summary.csv"],
                            1, "errors"),
    "v2var30_runs.csv": ([B09 / f"v2var30_runs_{s}.csv" for s in SOURCES] + [F12 / "v2fix_var30_runs.csv"], 31, None),
    "pdist_v2.csv": ([P11 / f"pdist_v2_{s}.csv" for s in SOURCES] + [F12 / "pdist_v2fix.csv",
                                                                      F12 / "pdist_v2_unicodelang.csv"], 2, "error"),
    "pdist_v2_pairs.csv": ([P11 / f"pdist_v2_{s}_pairs.csv" for s in SOURCES] + [F12 / "pdist_v2fix_pairs.csv",
                                                                                  F12 / "pdist_v2_unicodelang_pairs.csv"],
                           None, None),
    "network_features_v2.csv": ([F12 / "network_features_v2.csv"], 1, "errors"),
}


def read(path: Path) -> tuple[list[str], list[dict]]:
    with open(path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        return reader.fieldnames, list(reader)


def main() -> None:
    with open(REPO / "networks_v2.csv", newline="", encoding="utf-8") as f:
        expected = {(r["source"], r["dataset"]) for r in csv.DictReader(f)} - EXCLUDE
    OUT.mkdir(exist_ok=True)
    problems = 0
    lfr_rows, lfr_header = [], None
    for name, (files, per_network, error_col) in KINDS.items():
        header, chosen = None, {}  # network -> (file, rows)
        for path in files:
            cols, rows = read(path)
            if header is None:
                header = cols
            elif cols != header:
                sys.exit(f"{path.name}: columns differ from {files[0].name}")
            by_net: dict = {}
            for r in rows:
                by_net.setdefault((r["source"], r["dataset"]), []).append(r)
            for net, net_rows in by_net.items():
                chosen[net] = (path.name, net_rows)  # a later file replaces an earlier one
        fix_files = {p.name for p in files[len(SOURCES):]}  # the files after the six per-source ones
        replaced = sorted(f"{n[1]} <- {fn}" for n, (fn, _) in chosen.items() if fn in fix_files)
        if name == "network_features_v2.csv":
            lfr_header = header
            lfr_rows = [r for n, (_, rows) in chosen.items() if n[0] == "lfr" for r in rows]
            chosen = {n: v for n, v in chosen.items() if n[0] != "lfr"}
        dropped = sorted(n[1] for n in chosen if n in EXCLUDE)
        chosen = {n: v for n, v in chosen.items() if n not in EXCLUDE}
        out_rows = [r for n in sorted(chosen) for r in chosen[n][1]]
        with open(OUT / name, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=header)
            w.writeheader()
            w.writerows(out_rows)

        # checks
        missing, extra = expected - set(chosen), set(chosen) - expected
        if name == "pdist_v2_pairs.csv":  # networks skipped as too large (> --max-modules) have no pairs
            missing -= skipped_whole
        if name == "pdist_v2.csv":
            # every pair skipped: no distance at any level
            skipped_whole = {n for n, (_, rows) in chosen.items() if all(not r["gmd_to_best_mean"] for r in rows)}
        wrong_count = sorted(f"{n[1]} ({len(v[1])})" for n, v in chosen.items()
                             if per_network is not None and len(v[1]) != per_network)
        with_error = sorted({r["dataset"] for r in out_rows if error_col and r.get(error_col, "").strip()})
        print(f"{name}: {len(chosen)} networks, {len(out_rows)} rows")
        print(f"   fixed rows taken from: {', '.join(replaced) if replaced else '-'}")
        print(f"   dropped (signed): {', '.join(dropped) if dropped else '-'}")
        for label, items in (("MISSING", sorted(n[1] for n in missing)), ("NOT IN LIST", sorted(n[1] for n in extra)),
                             ("WRONG ROW COUNT", wrong_count), ("ERRORS", with_error)):
            if items:
                problems += 1
                print(f"   {label}: {', '.join(items)}")
    with open(OUT / "network_features_lfr.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=lfr_header)
        w.writeheader()
        w.writerows(sorted(lfr_rows, key=lambda r: r["dataset"]))
    print(f"network_features_lfr.csv: {len(lfr_rows)} LFR networks")
    print(f"\nExpected {len(expected)} networks per file. {'All checks passed.' if not problems else f'{problems} problem(s), see above.'}")
    print(f"Written to {OUT}")


if __name__ == "__main__":
    main()
