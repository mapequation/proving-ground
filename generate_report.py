"""Render benchmark_results.csv as a standalone HTML comparison report.

Reads whatever rows are currently in the CSV -- any number of datasets or
Infomap versions -- so it can be rerun as-is after a bigger run later; nothing
here is sized to today's 3-dataset pass specifically.

Usage: python generate_report.py [csv_path] [html_out_path] [--features network_features.csv]
                                 [--runs var_runs.csv ...]

With --features (the output of compute_features.py) the network properties
become available as axes of the "Who wins where" map.

With --runs (one or more per-run CSVs from run_benchmarks_cluster.py
--runs-output) the report gets three run-to-run variability views: the
codelength and module count of every run per network, a map of variability
against network properties, and runtime/memory noise and the warmup effect
against network size.

With --reliability (var30_reliability.csv from spread_30runs.py, next to
--runs) the report gets a "How reliable is the spread?" view: the spread of
three independent sets of 10 runs and of all 30 runs per network.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent
DEFAULT_CSV = REPO_ROOT / "benchmark_results.csv"
DEFAULT_OUT = REPO_ROOT / "benchmark_report.html"

METRICS = [
    ("avg_codelength", "Average codelength (bits)"),
    ("avg_runtime_s", "Average runtime (s)"),
    ("avg_peak_ram_mb", "Average peak RAM (MB)"),
]

# Per-version columns written by newer benchmark runs (report section 3.1);
# offered as axes of the "Who wins where" map when the CSV has them.
EXTRA_VERSION_COLUMNS = [
    ("best_top_modules", "Top modules (best trial)"),
    ("best_levels", "Levels (best trial)"),
    ("best_relative_savings_pct", "Relative codelength savings (%)"),
    ("avg_infomap_time_s", "Infomap time (s)"),
]

# Readable names for compute_features.py columns; others keep their name.
FEATURE_LABELS = {
    "avg_degree": "Average degree",
    "max_degree": "Maximum degree",
    "degree_heterogeneity": "Degree heterogeneity ⟨k²⟩/⟨k⟩²",
    "self_loops": "Self-loops",
    "reciprocity": "Reciprocity",
    "components": "Components",
    "largest_component_share": "Largest component share",
    "largest_scc_share": "Largest strong component share",
    "dangling_share": "Dangling node share",
    "dangling_flow": "Dangling flow",
    "degree_std": "Degree standard deviation σₖ",
    "leaf_share": "Leaf share (one neighbour)",
    "twin_share": "Twin share (same neighbours)",
    "mixing_time": "Mixing time τ",
    "hashimoto_radius": "Hashimoto radius λₕ",
    "degree_entropy": "Degree entropy (bits)",
    "degree_gini": "Degree Gini coefficient",
    "degree_skewness": "Degree skewness",
    "degree_assortativity": "Degree assortativity",
    "transitivity": "Transitivity (global clustering)",
    "avg_local_clustering": "Average local clustering",
    "max_kcore": "Largest k-core",
    "diameter_lower_bound": "Diameter (lower bound)",
    "avg_path_length_sampled": "Average path length (sampled)",
    "weight_cv": "Link weight variation (CV)",
    "w_strength_heterogeneity": "Strength heterogeneity ⟨s²⟩/⟨s⟩² (weighted)",
    "w_strength_cv": "Strength variation σₛ/⟨s⟩ (weighted)",
    "w_max_strength_ratio": "Largest strength ÷ mean (weighted)",
    "w_strength_gini": "Strength Gini coefficient (weighted)",
    "w_strength_skewness": "Strength skewness (weighted)",
    "w_reciprocity": "Weighted reciprocity",
    "w_strength_assortativity": "Strength assortativity (weighted)",
    "w_transitivity": "Weighted transitivity (Opsahl)",
    "w_avg_local_clustering": "Weighted local clustering (Barrat)",
    "w_mixing_time": "Mixing time τ (weighted walk)",
}
# "?" explanations for the network properties on the map axes and size
# switches: title, optional formula, notes. Checked against
# run_benchmarks_cluster.py (nodes, edges, density) and compute_features.py.
AS_BENCHMARKED = ("Computed on the structure of the network as benchmarked: link weights ignored (each linked pair counts once), "
                  "only nodes with at least one link. Its weighted counterpart, if any, is a separate property marked (weighted).")
WEIGHTED_NOTE = ("Links of weight 0 are left out, as Infomap does. Does not depend on the weights' unit (multiplying every weight "
                 "by the same number changes nothing) and equals its unweighted counterpart when all weights are equal.")
SIMPLE_VIEW = "Uses the simplified undirected view: link directions dropped, repeated links and self-loops removed."
PROP_HELP = {
    "duplicates": {
        "title": "Hide duplicates",
        "lines": [
            "Some networks are in the data twice under different names, mostly SNAP networks that netzschleuder hosts again "
            "(e.g. soc-Epinions1 = epinions_trust, web-Stanford = stanford_web).",
            "Found by comparing nodes, edges and every structural property: 14 identical pairs, 3 almost identical "
            "(karate 77 vs 78 links, wiki-Vote vs elec, as-Caida vs caida_as) and email-Enron stored once as undirected, once as directed both ways.",
            "Checked: one copy of each pair is left out (kept: the SNAP copy, SNAP being the original source; football, jdk; "
            "pyg's KarateClub, Zachary's original 78 links), so every network counts once "
            "in the charts, summaries and statistics. Unchecked: both copies are shown -- each pair is then a free test of how much "
            "the results of the same network vary between runs.",
        ],
    },
    "nodes": {
        "title": "Nodes",
        "lines": [
            "Number of nodes n that have at least one link, after conversion to Infomap's link list (ids renumbered 0…n−1).",
            "Isolated nodes of the original data are not included.",
        ],
    },
    "edges": {
        "title": "Edges",
        "lines": [
            "Number of links m in the benchmarked network.",
            "Weights are ignored; repeated links are merged into one (and u–v / v–u merged when undirected). Self-loops count as links.",
        ],
    },
    "density": {
        "title": "Density",
        "formula": "Undirected: D = 2m / (n(n−1))\nDirected:   D = m / (n(n−1))",
        "lines": [
            "Share of all possible links between distinct nodes that exist (0 = none, 1 = all).",
            "Note: m includes self-loops, while n(n−1) only counts pairs of different nodes, so networks with many self-loops "
            "(up to ~10% of links, e.g. ecoli_transcription) get a slightly higher density. Kept as is; worth keeping in mind.",
            AS_BENCHMARKED,
        ],
    },
    "avg_degree": {
        "title": "Average degree",
        "formula": "⟨k⟩ = (1/n) Σᵢ kᵢ = 2m / n",
        "lines": [
            "Mean number of links per node.",
            "Directed networks: kᵢ = in-degree + out-degree (some papers use the out-degree instead, m/n). A self-loop adds 2 to its node's degree.",
            AS_BENCHMARKED,
        ],
    },
    "max_degree": {
        "title": "Maximum degree",
        "formula": "max over i of kᵢ",
        "lines": [
            "Degree of the best-connected node; in + out for directed networks, a self-loop counts 2.",
            AS_BENCHMARKED,
        ],
    },
    "degree_heterogeneity": {
        "title": "Degree heterogeneity",
        "formula": "H = ⟨k²⟩ / ⟨k⟩²,   ⟨k²⟩ = (1/n) Σᵢ kᵢ²",
        "lines": [
            "1 when all nodes have the same degree; large when a few hubs hold many of the links.",
            "Uses the total degree (in + out for directed networks).",
            AS_BENCHMARKED,
        ],
    },
    "self_loops": {
        "title": "Self-loops",
        "lines": ["Number of links from a node to itself (u → u).", AS_BENCHMARKED],
    },
    "reciprocity": {
        "title": "Reciprocity",
        "formula": "r = (links u→v whose reverse v→u also exists) / (all links)",
        "lines": [
            "Directed networks only. Self-loops are ignored. 1 = every link is mutual, 0 = none is.",
            AS_BENCHMARKED,
        ],
    },
    "components": {
        "title": "Components",
        "lines": [
            "Number of weakly connected components: groups of nodes that are connected when link directions are ignored.",
            "1 = the whole network is one connected piece.",
            AS_BENCHMARKED,
        ],
    },
    "largest_component_share": {
        "title": "Largest component share",
        "formula": "(nodes in the largest weakly connected component) / n",
        "lines": ["Link directions are ignored. 1 = the network is connected.", AS_BENCHMARKED],
    },
    "largest_scc_share": {
        "title": "Largest strong component share",
        "formula": "(nodes in the largest strongly connected component) / n",
        "lines": [
            "Directed networks only. In a strongly connected component every node can reach every other one along the link directions.",
            AS_BENCHMARKED,
        ],
    },
    "dangling_share": {
        "title": "Dangling node share",
        "formula": "(nodes with out-degree 0) / n",
        "lines": [
            "Dangling nodes are dead ends: other nodes link to them, but they link to nothing. "
            "Example: A→B, A→C, B→C, D→C, D→E has 2 of 5 nodes dangling (C, E), so 0.4.",
            "A random walker reaching one has nowhere to go, so Infomap makes it jump to a random node.",
            "Directed networks; 0 for undirected ones (every node has a link, usable both ways). A self-loop counts as an outgoing link.",
            AS_BENCHMARKED,
        ],
    },
    "dangling_flow": {
        "title": "Dangling flow",
        "formula": "F = Σ over dangling i of pᵢ\npᵢ: PageRank with teleportation 0.15 (Infomap's directed default)",
        "lines": [
            "Share of Infomap's flow on dangling nodes, i.e. of the random walker's time spent on them. Unlike the dangling node share, it weights them "
            "by how often they are visited: many rarely visited dead ends give a small F.",
            "Walker: follows a random outgoing link with probability 0.85, jumps to a uniformly random node with 0.15, "
            "and always jumps from a dangling node. Per step it jumps at random with probability 0.15 + 0.85 × F; "
            "a high F means much of the flow is random jumps rather than link structure.",
            "Directed networks; 0 for undirected ones. " + AS_BENCHMARKED,
        ],
    },
    "degree_std": {
        "title": "Degree standard deviation σₖ",
        "formula": "σₖ = √( Σᵢ (kᵢ − ⟨k⟩)² / n )\nkᵢ: total degree (in + out for directed)",
        "lines": [
            "How much the degrees differ between nodes, in links. Example: degrees 1, 1, 2, 4 have ⟨k⟩ = 2 and σₖ ≈ 1.22.",
            "Same degree as the average degree; netzschleuder's σₖ (equal to its values for networks we did not change).",
            AS_BENCHMARKED,
        ],
    },
    "leaf_share": {
        "title": "Leaf share",
        "formula": "(nodes with exactly one neighbour) / n",
        "lines": [
            "Leaves hang on a single node. Link directions are ignored, multi-links merged, self-loops dropped.",
            AS_BENCHMARKED,
        ],
    },
    "twin_share": {
        "title": "Twin share",
        "formula": "(nodes whose set of neighbours equals another node's) / n",
        "lines": [
            "Twins are interchangeable for Infomap: e.g. two leaves on the same hub, or two people in exactly the same groups. "
            "Many twins can mean many equally good partitions.",
            "Link directions are ignored, multi-links merged, self-loops dropped. " + AS_BENCHMARKED,
        ],
    },
    "mixing_time": {
        "title": "Mixing time τ",
        "formula": "τ = −1 / ln|λ₂|\nλ₂: second-largest eigenvalue of the random walk's transition matrix D⁻¹W",
        "lines": [
            "Roughly how many steps a random walker needs to forget where it started. Large τ: the network has "
            "bottlenecks (parts joined by few links), so the walker stays long in one part.",
            "In the largest component, link directions ignored; for directed networks W = A + Aᵀ (a mutual pair counts twice). "
            "Netzschleuder's definition; matches its values.",
            AS_BENCHMARKED,
        ],
    },
    "hashimoto_radius": {
        "title": "Hashimoto radius λₕ",
        "formula": "λₕ = largest |eigenvalue| of the non-backtracking matrix B\nB: walks along links that never step straight back",
        "lines": [
            "Grows with how fast the number of non-backtracking paths grows: high for dense, hub-rich networks, "
            "1 or below for tree-like ones. It sets the detectability limit of communities in sparse networks.",
            "Link directions ignored, multi-links merged, self-loops dropped (Ihara–Bass form). Netzschleuder's definition; matches its values.",
            AS_BENCHMARKED,
        ],
    },
    "degree_entropy": {
        "title": "Degree entropy",
        "formula": "H = −Σₖ P(k) log₂ P(k)\nP(k): share of nodes with degree k (total degree)",
        "lines": [
            "How varied the degrees are, in bits: 0 when every node has the same degree; higher when nodes spread over "
            "many different degrees. Example: one node of degree 4 and four of degree 1 give H ≈ 0.72.",
            AS_BENCHMARKED,
        ],
    },
    "degree_gini": {
        "title": "Degree Gini coefficient",
        "formula": "G = Σᵢ Σⱼ |kᵢ − kⱼ| / (2 n² ⟨k⟩)",
        "lines": [
            "How unequally the links are shared among the nodes, as for incomes: 0 = every node has the same degree, "
            "close to 1 = a few nodes hold almost all links. Example: degrees 4, 1, 1, 1, 1 give G = 0.3.",
            AS_BENCHMARKED,
        ],
    },
    "degree_skewness": {
        "title": "Degree skewness",
        "formula": "γ = Σᵢ (kᵢ − ⟨k⟩)³ / (n σₖ³)",
        "lines": [
            "Whether the degrees have a long tail on one side: 0 = symmetric, large and positive = most nodes have few "
            "links and a few hubs have very many. Example: degrees 4, 1, 1, 1, 1 give γ = 1.5.",
            AS_BENCHMARKED,
        ],
    },
    "degree_assortativity": {
        "title": "Degree assortativity",
        "formula": "r = Pearson correlation of the degrees at the two ends of each link",
        "lines": [
            "Positive: hubs link to hubs. Negative: hubs link to low-degree nodes. Around 0: no pattern (Newman 2002).",
            "Directed networks: out-degree of the source vs in-degree of the target.",
            "Note: computed on the full network including self-loops, unlike the clustering, k-core and path measures, which use the simplified graph.",
        ],
    },
    "transitivity": {
        "title": "Transitivity (global clustering)",
        "formula": "T = 3 × triangles / connected triples",
        "lines": [
            "How likely two neighbours of a node are also linked, counted over the whole network at once.",
            SIMPLE_VIEW,
        ],
    },
    "avg_local_clustering": {
        "title": "Average local clustering",
        "formula": "C = (1/n) Σᵢ Cᵢ,   Cᵢ = (links among i's neighbours) / (kᵢ(kᵢ−1)/2)",
        "lines": [
            "Cᵢ: share of the possible links among node i's neighbours that exist.",
            "Nodes with fewer than 2 neighbours (Cᵢ = 0/0) are counted as 0, as networkx does; this lowers the average "
            "in networks with many degree-1 nodes (the alternative is to leave them out).",
            SIMPLE_VIEW,
        ],
    },
    "max_kcore": {
        "title": "Largest k-core",
        "lines": [
            "Largest k for which a subgraph exists where every node has at least k neighbours "
            "(found by repeatedly removing nodes with fewer than k links).",
            SIMPLE_VIEW,
        ],
    },
    "diameter_lower_bound": {
        "title": "Diameter (lower bound)",
        "lines": [
            "Longest shortest path found by a double sweep: BFS from a start node, then BFS again from the farthest node reached. "
            "Done from the highest-degree node and 4 random nodes; the largest distance is kept.",
            "A lower bound of the true diameter (often exact). In the largest component. " + SIMPLE_VIEW,
        ],
    },
    "avg_path_length_sampled": {
        "title": "Average path length (sampled)",
        "formula": "ℓ ≈ mean over sampled start nodes s of  (1/(n_c−1)) Σ_v d(s, v)",
        "lines": [
            "Mean shortest-path distance (in links) from up to 100 random start nodes to all other nodes of the largest component (n_c nodes).",
            "Limited to 5 minutes per network: paris_transportation (11), openstreetmap (15), edit_wikibooks (23) and "
            "edit_wiktionary (32 start nodes) used fewer samples.",
            SIMPLE_VIEW,
        ],
    },
    "weight_cv": {
        "title": "Link weight variation",
        "formula": "CV = σ_w / ⟨w⟩ over the links (repeated rows of a pair added up)",
        "lines": [
            "How uneven the link weights are: 0 for unweighted networks (all weights equal), around 1 for "
            "exponential-like weights, much larger when a few links carry most of the weight.",
        ],
    },
    "w_strength_heterogeneity": {
        "title": "Strength heterogeneity (weighted)",
        "formula": "⟨s²⟩ / ⟨s⟩²\nsᵢ: strength = sum of the weights of node i's links (in + out for directed)",
        "lines": [
            "Weighted counterpart of the degree heterogeneity ⟨k²⟩/⟨k⟩²: 1 when every node carries the same weight, "
            "large when a few nodes carry most of it.",
            WEIGHTED_NOTE,
        ],
    },
    "w_strength_cv": {
        "title": "Strength variation (weighted)",
        "formula": "σₛ / ⟨s⟩",
        "lines": [
            "How much the strengths differ between nodes, relative to their mean. Weighted counterpart of the degree "
            "standard deviation σₖ, divided by the mean so that the weights' unit drops out.",
            WEIGHTED_NOTE,
        ],
    },
    "w_max_strength_ratio": {
        "title": "Largest strength ÷ mean (weighted)",
        "formula": "max sᵢ / ⟨s⟩",
        "lines": [
            "How dominant the strongest node is. Weighted counterpart of the maximum degree, divided by the mean "
            "so that the weights' unit drops out.",
            WEIGHTED_NOTE,
        ],
    },
    "w_strength_gini": {
        "title": "Strength Gini coefficient (weighted)",
        "formula": "G = Σᵢ Σⱼ |sᵢ − sⱼ| / (2 n² ⟨s⟩)",
        "lines": [
            "How unequally the weight is shared among the nodes: 0 = all nodes equally strong, close to 1 = a few nodes "
            "carry almost all the weight.",
            WEIGHTED_NOTE,
        ],
    },
    "w_strength_skewness": {
        "title": "Strength skewness (weighted)",
        "formula": "γ = Σᵢ (sᵢ − ⟨s⟩)³ / (n σₛ³)",
        "lines": [
            "Large and positive: most nodes are weak and a few are very strong.",
            WEIGHTED_NOTE,
        ],
    },
    "w_reciprocity": {
        "title": "Weighted reciprocity",
        "formula": "r_w = Σᵢⱼ min(wᵢⱼ, wⱼᵢ) / Σᵢⱼ wᵢⱼ   (self-loops left out)",
        "lines": [
            "Share of the link weight that flows back: 1 when every link is matched by an equally heavy reverse link, "
            "0 when no link has a reverse (Squartini et al. 2013). Directed networks only.",
            WEIGHTED_NOTE,
        ],
    },
    "w_strength_assortativity": {
        "title": "Strength assortativity (weighted)",
        "formula": "Pearson correlation of the strengths at the two ends of each link, each link counted with its weight",
        "lines": [
            "Positive: strong nodes are linked to strong nodes, mostly by heavy links. Negative: strong nodes link to weak "
            "ones (Leung & Chau 2007). Directed: out-strength of the source vs in-strength of the target.",
            WEIGHTED_NOTE,
        ],
    },
    "w_transitivity": {
        "title": "Weighted transitivity (Opsahl)",
        "formula": "T_w = Σᵢ Cᵢʷ sᵢ(kᵢ−1) / Σᵢ sᵢ(kᵢ−1)\nCᵢʷ: Barrat's local clustering",
        "lines": [
            "Global clustering where each pair of a node's links counts with the mean weight of the two links "
            "(Opsahl & Panzarasa 2009, arithmetic mean): closed weight / all weight, over the whole network at once.",
            "Undirected view: the weights of u→v and v→u are added up (a mutual pair weighs more), self-loops dropped.",
            WEIGHTED_NOTE,
        ],
    },
    "w_avg_local_clustering": {
        "title": "Weighted local clustering (Barrat)",
        "formula": "Cᵢʷ = (1 / (sᵢ(kᵢ−1))) Σⱼₕ (wᵢⱼ + wᵢₕ)/2 · aᵢⱼ aᵢₕ aⱼₕ,   averaged over all nodes",
        "lines": [
            "Like the local clustering, but a closed triangle counts more when it sits on node i's heavy links "
            "(Barrat et al. 2004). Nodes with fewer than 2 neighbours count as 0.",
            "Undirected view: the weights of u→v and v→u are added up (a mutual pair weighs more), self-loops dropped.",
            WEIGHTED_NOTE,
        ],
    },
    "w_mixing_time": {
        "title": "Mixing time τ (weighted walk)",
        "formula": "τ = −1 / ln|λ₂|\nλ₂: second-largest eigenvalue of D⁻¹W, W = weighted adjacency",
        "lines": [
            "As the mixing time, but the walker follows a link with probability proportional to its weight: the walk "
            "Infomap's flow model uses. Heavy links inside groups and light ones between them make it larger.",
            "In the largest component, link directions ignored; for directed networks W = A_w + A_wᵀ.",
            WEIGHTED_NOTE,
        ],
    },
}
# Network properties of the PCA view, in this order: [axis key, transform,
# fill]. transform: "log" (log10, for sizes spanning orders of magnitude),
# "log1p" (log10(1 + v), for counts that can be 0), "asinh" (like a log for
# large values, but allows 0 and negatives: skewness) or "none" (shares and
# coefficients). fill: the value an undirected network gets for a
# directed-only property -- a number, or the column whose value it takes
# (every link of an undirected network is mutual; its strong components are
# its components).
PCA_FEATURES = [
    ["net:nodes", "log", None],
    ["net:edges", "log", None],
    ["net:density", "log", None],
    ["feat:avg_degree", "log", None],
    ["feat:max_degree", "log", None],
    ["feat:degree_heterogeneity", "log", None],
    ["feat:self_loops", "log1p", None],
    ["feat:reciprocity", "none", 1],
    ["feat:components", "log", None],
    ["feat:largest_component_share", "none", None],
    ["feat:largest_scc_share", "none", "largest_component_share"],
    ["feat:dangling_share", "none", None],
    ["feat:dangling_flow", "none", None],
    ["feat:degree_assortativity", "none", None],
    ["feat:transitivity", "none", None],
    ["feat:avg_local_clustering", "none", None],
    ["feat:max_kcore", "log", None],
    ["feat:diameter_lower_bound", "log", None],
    ["feat:avg_path_length_sampled", "log", None],
    ["feat:degree_std", "log1p", None],
    ["feat:degree_entropy", "none", None],
    ["feat:degree_gini", "none", None],
    ["feat:degree_skewness", "asinh", None],
    ["feat:leaf_share", "none", None],
    ["feat:twin_share", "none", None],
    ["feat:mixing_time", "log", None],
    ["feat:hashimoto_radius", "log", None],
]

# The same network under two names (found by comparing nodes, edges and every
# structural property in network_features.csv). [hidden copy, kept copy, how].
# "Hide duplicates" leaves out the first of each pair. SNAP is the original
# source of the networks netzschleuder re-hosts, so its copy is kept.
DUPLICATES = [
    ["netzschleuder/epinions_trust", "snap/soc-Epinions1", "identical"],
    ["netzschleuder/bitcoin_trust", "snap/soc-sign-bitcoin-otc", "identical"],
    ["netzschleuder/bitcoin_alpha", "snap/soc-sign-bitcoin-alpha", "identical"],
    ["netzschleuder/dblp_coauthor_snap", "snap/com-DBLP", "identical"],
    ["netzschleuder/email_eu", "snap/email-EuAll", "identical"],
    ["netzschleuder/arxiv_citation", "snap/cit-HepPh", "identical"],
    ["netzschleuder/arxiv_authors", "snap/ca-AstroPh", "identical"],
    ["netzschleuder/notre_dame_web", "snap/web-NotreDame", "identical"],
    ["netzschleuder/stanford_web", "snap/web-Stanford", "identical"],
    ["netzschleuder/amazon_copurchases", "snap/amazon0302", "identical"],
    ["netzschleuder/gnutella", "snap/p2p-Gnutella04", "identical"],
    ["netzschleuder/social_location", "snap/loc-Gowalla", "identical"],
    ["netzschleuder/football_tsevans", "netzschleuder/football", "identical"],
    ["netzschleuder/software_dependencies", "netzschleuder/jdk", "identical"],
    ["netzschleuder/elec", "snap/wiki-Vote", "almost identical (3 nodes, 14 links differ)"],
    ["netzschleuder/caida_as", "snap/as-Caida", "almost identical (86 nodes, 1,040 links differ)"],
    ["netzschleuder/karate", "pyg/KarateClub", "almost identical (77 vs 78 links; 78 is Zachary's original)"],
    ["netzschleuder/email_enron", "snap/email-Enron", "same links, stored as directed in both directions"],
]

# Feature columns that are keys, duplicates of benchmark columns or bookkeeping.
FEATURE_SKIP = {"source", "dataset", "domain", "domain_all", "directed", "nodes", "edges", "density",
                "path_samples", "compute_seconds", "errors"}

# "Who wins where" categories: orange = version A better, violet = B better,
# grey = tie (identical codelength). Slots 2 and 7 of references/palette.md;
# validated as a pair (CVD dE 29.5 light / 26.0 dark). Light orange is 2.78:1
# on the chart surface, so the tooltip and legend counts carry the
# values too. The greys keep >= 3.7:1 so tie points stay visible.
WIN_COLORS = {"a": ("#eb6834", "#d95926"), "b": ("#4a3aa7", "#9085e9"), "tie": ("#76746f", "#7d7b76")}


# Colour encodes the network *source*; the Infomap version is carried by marker
# shape and line dash instead (VERSION_STYLES in the page script).
#
# Five hues from references/palette.md, chosen as the best all-pairs subset of
# the eight slots (validate_palette.js --pairs all). No five-hue subset clears
# every gate: light mode passes with red<->aqua in the CVD floor band, and in
# dark mode green<->aqua sits below the normal-vision floor. That weakest pair
# therefore goes to the two smallest sources (ogb, paths), and identity is
# never colour-alone: tooltips name the source, and hovering a source in the
# panel highlights its points. A source keeps its colour whatever is filtered.
# ahorn's violet is a placeholder for when that source is re-enabled; it is
# not part of the validated set. Unknown sources fall back to gray.
SOURCE_COLORS = {
    #                light      dark
    "netzschleuder": ("#2a78d6", "#3987e5"),  # blue
    "pyg":           ("#eda100", "#c98500"),  # yellow
    "snap":          ("#e34948", "#e66767"),  # red
    "ogb":           ("#008300", "#008300"),  # green
    "paths":         ("#1baf7a", "#199e70"),  # aqua
    "ahorn":         ("#4a3aa7", "#9085e9"),  # violet (unvalidated)
}
FALLBACK_COLOR = ("#8a8984", "#8a8984")


# Version colours of the dumbbell plot, by position in the sorted version list
# (so a version keeps its colour when a newer one is added). Slots 1-3 of
# references/palette.md -- blue, orange, aqua -- the only categorical subset
# that validates all-pairs in both modes (validate_palette.js --pairs all:
# CVD dE 9.2 light / 9.4 dark, normal vision 24.0 / 20.9), as overlapping
# markers in one row need. No fourth hue passes beside them, so a fourth
# version is drawn in ink (text colour). Versions also keep their marker shape.
VERSION_COLORS = [
    #  light      dark
    ("#2a78d6", "#3987e5"),  # blue
    ("#eb6834", "#d95926"),  # orange
    ("#1baf7a", "#199e70"),  # aqua
    ("#0b0b0b", "#ffffff"),  # ink
]


def version_css_vars(mode: int) -> str:
    return "\n".join(f"    --ver-{k + 1}: {colors[mode]};" for k, colors in enumerate(VERSION_COLORS))


def source_css_vars(mode: int) -> str:
    return "\n".join(
        f"    --src-{name}: {colors[mode]};" for name, colors in SOURCE_COLORS.items()
    ) + f"\n    --src-fallback: {FALLBACK_COLOR[mode]};"


def load_rows(csv_path: Path) -> list[dict]:
    with open(csv_path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def to_number(value: str) -> float | None:
    if value in (None, ""):
        return None
    return float(value)


def load_features(path: Path) -> dict[str, dict]:
    """compute_features.py rows keyed by "source/dataset" (failed rows dropped)."""
    with open(path, newline="", encoding="utf-8") as f:
        return {f"{r['source']}/{r['dataset']}": r for r in csv.DictReader(f) if not r.get("errors")}


def feature_data(features: dict[str, dict], labels: list[str]) -> dict:
    """Numeric feature columns (as axes) and per-network values for the page."""
    present = [features[l] for l in labels if l in features]
    columns = []
    for col in (present[0].keys() if present else []):
        if col in FEATURE_SKIP:
            continue
        try:
            [float(r[col]) for r in present if r[col] != ""]
        except ValueError:
            continue
        columns.append([col, FEATURE_LABELS.get(col, col)])
    values = {
        l: {**{c: to_number(features[l][c]) for c, _ in columns}, "domain": features[l].get("domain", "")}
        for l in labels if l in features
    }
    return {"featureColumns": columns, "features": values}


def build_chart_data(rows: list[dict], features: dict[str, dict] | None = None) -> dict:
    dataset_labels: list[str] = []
    versions: list[str] = []
    for row in rows:
        label = f"{row['source']}/{row['dataset']}"
        if label not in dataset_labels:
            dataset_labels.append(label)
        if row["infomap_version"] not in versions:
            versions.append(row["infomap_version"])
    versions.sort()

    def series_for(metric: str) -> dict[str, list[float | None]]:
        by_key = {
            (f"{r['source']}/{r['dataset']}", r["infomap_version"]): to_number(r[metric])
            for r in rows
        }
        return {v: [by_key.get((d, v)) for d in dataset_labels] for v in versions}

    def status_for() -> dict[str, list[dict | None]]:
        # Trial outcome per (network, version), for marking incomplete runs.
        by_key = {
            (f"{r['source']}/{r['dataset']}", r["infomap_version"]): {
                "ok": int(r.get("trials_succeeded") or 0),
                "req": int(r.get("trials_requested") or 0),
                "err": r.get("errors") or "",
            }
            for r in rows
        }
        return {v: [by_key.get((d, v)) for d in dataset_labels] for v in versions}

    return {
        "datasets": dataset_labels,
        "sources": sorted({r["source"] for r in rows}),
        "info": {
            f"{r['source']}/{r['dataset']}": {
                "nodes": to_number(r["nodes"]),
                "edges": to_number(r["edges"]),
                "density": to_number(r["density"]),
                "directed": r["directed"] == "True",
            }
            for r in rows
        },
        "versions": versions,
        "metrics": {key: series_for(key) for key, _ in METRICS},
        "spread": {"min": series_for("min_codelength"), "std": series_for("std_codelength")},
        "status": status_for(),
        "extraColumns": [[c, t] for c, t in EXTRA_VERSION_COLUMNS if rows and c in rows[0]],
        "extra": {c: series_for(c) for c, _ in EXTRA_VERSION_COLUMNS if rows and c in rows[0]},
        **feature_data(features or {}, dataset_labels),
    }


def build_variability(run_rows: list[dict], labels: list[str]) -> dict:
    """Run-to-run variability from the per-run CSV (run_benchmarks_cluster.py
    --runs-output): every measured run per network, the warmup run, and the
    statistics the charts and tables use. Networks not in the summary CSV are
    left out; with several Infomap versions in the file the most frequent one
    is used."""
    if not run_rows:
        return {}
    counts: dict[str, int] = {}
    for r in run_rows:
        counts[r["infomap_version"]] = counts.get(r["infomap_version"], 0) + 1
    version = max(counts, key=counts.get)

    runs: dict[str, dict[str, list]] = {}
    warm: dict[str, dict] = {}
    failed: dict[str, int] = {}
    known = set(labels)
    for r in run_rows:
        label = f"{r['source']}/{r['dataset']}"
        if r["infomap_version"] != version or label not in known:
            continue
        if r.get("error") or to_number(r.get("codelength")) is None:
            failed[label] = failed.get(label, 0) + 1
            continue
        values = {
            "cl": to_number(r["codelength"]),
            "mod": to_number(r["top_modules"]),
            "it": to_number(r["infomap_time_s"]),
            "rt": to_number(r["runtime_s"]),
            "ram": to_number(r["peak_ram_mb"]),
        }
        if r["warmup"] == "True":
            warm[label] = values
        else:
            series = runs.setdefault(label, {k: [] for k in values})
            for k, v in values.items():
                series[k].append(v)

    def cv(values: list) -> float | None:
        # Coefficient of variation in % (population std / mean).
        v = [x for x in values if x is not None]
        if len(v) < 2 or not sum(v):
            return None
        mean = sum(v) / len(v)
        return 100 * (sum((x - mean) ** 2 for x in v) / len(v)) ** 0.5 / mean

    def warm_ratio(label: str, key: str) -> float | None:
        v = [x for x in runs[label][key] if x is not None]
        w = warm.get(label, {}).get(key)
        return w / (sum(v) / len(v)) if v and w is not None and sum(v) else None

    stats = {}
    for label, s in runs.items():
        cl = s["cl"]
        best, worst = min(cl), max(cl)
        mods = [m for m in s["mod"] if m is not None]
        stats[label] = {
            "n": len(cl),
            "failed": failed.get(label, 0),
            "best": best,
            "worst": worst,
            "spread": 100 * (worst - best) / best if best > 0 else None,
            "cv": cv(cl),
            # Codelengths are written with 6 significant digits, so equal text
            # means the same result.
            "distinct": len({f"{x:.6g}" for x in cl}),
            "best_share": sum(1 for x in cl if abs(x - best) < 1e-9) / len(cl),
            "modmin": min(mods) if mods else None,
            "modmax": max(mods) if mods else None,
            "modcount": len(set(mods)),
            "itcv": cv(s["it"]),
            "rtcv": cv(s["rt"]),
            "ramcv": cv(s["ram"]),
            "warm_it": warm_ratio(label, "it"),
            "warm_rt": warm_ratio(label, "rt"),
            "warm_ram": warm_ratio(label, "ram"),
        }
    return {
        "version": version,
        "expected": max((st["n"] for st in stats.values()), default=0),
        "runs": runs,
        "stats": stats,
    }


def add_partition_similarity(var: dict, ami_rows: list[dict], ami_run_rows: list[dict]) -> int:
    """Partition similarity from partition_similarity.py into the variability
    data: per-network AMI statistics into var["stats"], each run's AMI to the
    network's best run into var["runs"][label]["ami"] (in run order). Only
    rows of the variability version count. Returns the networks matched."""
    if not var:
        return 0
    version = var["version"]
    matched = 0
    for r in ami_rows:
        label = f"{r['source']}/{r['dataset']}"
        st = var["stats"].get(label)
        if r["version"] != version or st is None:
            continue
        st.update(
            ami_mean=to_number(r["ami_mean"]),
            ami_min=to_number(r["ami_min"]),
            ami_median=to_number(r["ami_median"]),
            ami_to_best=to_number(r["ami_to_best_mean"]),
            ami_to_best_min=to_number(r["ami_to_best_min"]),
            partitions=to_number(r["distinct_partitions"]),
        )
        matched += 1
    per_run: dict[str, list] = {}
    for r in ami_run_rows:
        label = f"{r['source']}/{r['dataset']}"
        if r["version"] == version and label in var["runs"]:
            per_run.setdefault(label, []).append((int(r["run"]), to_number(r["ami_to_best"]), to_number(r["codelength"])))
    mismatched = []
    for label, items in per_run.items():
        items.sort()
        cl = var["runs"][label]["cl"]
        # The partition files and the per-run CSV come from the same runs; the
        # codelengths (6 significant digits in both) must line up run by run.
        if len(items) != len(cl) or any(c is None or abs(c - x) > 1e-5 * max(1.0, abs(x)) for (_, _, c), x in zip(items, cl)):
            mismatched.append(label)
            continue
        var["runs"][label]["ami"] = [a for _, a, _ in items]
    if mismatched:
        print(f"Warning: per-run AMI left out for {len(mismatched)} networks whose runs do not match: "
              + ", ".join(mismatched[:5]) + (" ..." if len(mismatched) > 5 else ""), file=sys.stderr)
    var["hasAmi"] = matched > 0
    return matched


def add_reliability(var: dict, rel_rows: list[dict]) -> int:
    """Spread of three sets of 10 runs and of all 30 runs (spread_30runs.py)
    into var["stats"][label]["rel"]. Returns the networks matched."""
    if not var:
        return 0
    flag = {"True": True, "False": False}
    matched = 0
    for r in rel_rows:
        st = var["stats"].get(f"{r['source']}/{r['dataset']}")
        if st is None or to_number(r.get("spread_30")) is None:
            continue
        st["rel"] = {
            "a": to_number(r["spread_1_10"]),
            "b": to_number(r["spread_11_20"]),
            "c": to_number(r["spread_21_30"]),
            "s30": to_number(r["spread_30"]),
            "distinct30": to_number(r["distinct_codelengths_30"]),
            "cl": flag.get(r.get("reproduced_codelength", "")),
            "part": flag.get(r.get("reproduced_partition", "")),
        }
        matched += 1
    var["hasRel"] = matched > 0
    return matched


def render_html(rows: list[dict], chart_data: dict, csv_name: str) -> str:
    metrics_json = json.dumps([{"key": key, "title": title} for key, title in METRICS])
    present = set(chart_data.get("datasets") or [])
    duplicates = [d for d in DUPLICATES if d[0] in present and d[1] in present]
    data_json = json.dumps({**chart_data, "propHelp": PROP_HELP, "pcaFeatures": PCA_FEATURES, "duplicates": duplicates})
    # Network features (PCA), only with --features.
    has_features = bool(chart_data.get("featureColumns"))
    pca_option = """
          <option value="pca">Network features (PCA)</option>""" if has_features else ""
    pca_section = """
      <section class="view" data-view="pca">
        <h2 class="section-title">Network features (PCA) <span class="section-note">principal component analysis
          of the network properties, for the networks that match the filters</span></h2>
        <p class="pca-intro">Each network is described by many properties at once. PCA finds the few directions
          (<b>principal components</b>, PC1, PC2, …) along which the networks differ most, so they can be drawn on a
          plane: networks close together have similar properties. Arrows show which properties point where; the bar
          charts show how strongly each property goes with a component and how much of the variation each component
          captures.</p>
        <div id="pca-controls" class="winmap-controls pca-controls"></div>
        <div id="pca-charts" class="chart-grid"></div>
      </section>""" if has_features else ""

    # Run-to-run variability views, only with --runs.
    var = chart_data.get("variability") or {}
    var_options = var_sections = ""
    if var:
        ami_order_options = """
              <option value="ami-asc">least similar partitions first (mean AMI)</option>
              <option value="ami-desc">most similar partitions first (mean AMI)</option>""" if var.get("hasAmi") else ""
        var_options = """
          <option value="runs">Run-to-run variability</option>
          <option value="runmap">What makes runs vary</option>
          <option value="noise">Runtime and memory noise</option>""" + ("""
          <option value="reliability">How reliable is the spread?</option>""" if var.get("hasRel") else "")
        rel_section = f"""

      <section class="view" data-view="reliability">
        <h2 class="section-title">How reliable is the spread? <span class="section-note">Infomap {var['version']},
          30 more runs per network</span></h2>
        <p class="pca-intro">The spread of a network (how much worse its worst run is than its best, in %) comes from
          only {var['expected']} runs. To see how much that number changes by chance, every network was run 30 times
          more. Runs 1–10 used the same seeds as before (a check that the results repeat exactly); runs 11–30 are new.
          So there are <b>three independent sets of 10 runs</b> (1–10, 11–20, 21–30) per network, and all 30 together.</p>
        <div id="rel-charts" class="chart-grid"></div>
      </section>""" if var.get("hasRel") else ""
        var_sections = f"""
      <section class="view" data-view="runs">
        <div class="section-head">
          <h2 class="section-title">Run-to-run variability <span class="section-note">Infomap {var['version']},
            {var['expected']} runs per network with different seeds</span></h2>
          <label class="section-control">Networks ordered
            <select id="runs-order">
              <option value="desc">largest codelength spread first</option>
              <option value="asc">smallest codelength spread first</option>{ami_order_options}
              <option value="panel">as in the panel (Order by)</option>
            </select>
          </label>
          <label class="section-control" title="Runs (of {var['expected']}) that reached the network's best codelength">Hit rate
            <select id="runs-hit-mode" aria-label="Hit rate filter">
              <option value="any">any</option>
              <option value="min">at least</option>
              <option value="max">at most</option>
              <option value="eq">exactly</option>
            </select>
            <input id="runs-hit" class="num-box" type="text" inputmode="numeric" value="1" disabled aria-label="Runs reaching the best" />/{var['expected']}
          </label>
          <label class="section-control"><input id="runs-median" type="checkbox" /> Show medians</label>
        </div>
        <div id="runs-charts" class="chart-grid"></div>
      </section>

      <section class="view" data-view="runmap">
        <h2 class="section-title">What makes runs vary <span class="section-note">run-to-run variability of
          Infomap {var['version']} against network properties</span></h2>
        <div id="runmap-charts" class="chart-grid"></div>
      </section>

      <section class="view" data-view="noise">
        <div class="section-head">
          <h2 class="section-title">Runtime and memory noise <span class="section-note">variation between the
            {var['expected']} runs of Infomap {var['version']}, and the warmup run, against network size</span></h2>
          <label class="section-control">Size axis
            <select id="noise-axis"><option value="edges">Edges</option><option value="nodes">Nodes</option></select>
          </label>
          <button type="button" class="prop-help" data-for="noise-axis">?</button>
        </div>
        <div id="noise-charts" class="chart-grid"></div>
      </section>{rel_section}"""

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<title>Infomap Benchmark Report</title>
<script src="https://cdn.jsdelivr.net/npm/chart.js@4"></script>
<script src="https://cdn.jsdelivr.net/npm/hammerjs@2.0.8/hammer.min.js"></script>
<script src="https://cdn.jsdelivr.net/npm/chartjs-plugin-zoom@2"></script>
<style>
  .viz-root {{
    color-scheme: light;
    --surface-1: #fcfcfb;
    --surface-2: #f0efec;
    --text-primary: #0b0b0b;
    --text-secondary: #52514e;
    --border: #dedcd6;
    --link: #2a78d6;
    --stat: #4f8f5c;
    --stat-track: #e3eee5;
    --win-a: {WIN_COLORS['a'][0]};
    --win-b: {WIN_COLORS['b'][0]};
    --win-tie: {WIN_COLORS['tie'][0]};
{source_css_vars(0)}
{version_css_vars(0)}
    --div-pos: #2a78d6;
    --div-neg: #e34948;
  }}
  @media (prefers-color-scheme: dark) {{
    :root:where(:not([data-theme="light"])) .viz-root {{
      color-scheme: dark;
      --surface-1: #1a1a19;
      --surface-2: #232320;
      --text-primary: #ffffff;
      --text-secondary: #c3c2b7;
      --border: #3a3a36;
      --link: #3987e5;
      --stat: #6aa977;
      --stat-track: #26302a;
      --win-a: {WIN_COLORS['a'][1]};
      --win-b: {WIN_COLORS['b'][1]};
      --win-tie: {WIN_COLORS['tie'][1]};
{source_css_vars(1)}
{version_css_vars(1)}
    --div-pos: #3987e5;
    --div-neg: #e66767;
    }}
  }}
  :root[data-theme="dark"] .viz-root {{
    color-scheme: dark;
    --surface-1: #1a1a19;
    --surface-2: #232320;
    --text-primary: #ffffff;
    --text-secondary: #c3c2b7;
    --border: #3a3a36;
    --link: #3987e5;
    --stat: #6aa977;
    --stat-track: #26302a;
    --win-a: {WIN_COLORS['a'][1]};
    --win-b: {WIN_COLORS['b'][1]};
    --win-tie: {WIN_COLORS['tie'][1]};
{source_css_vars(1)}
{version_css_vars(1)}
    --div-pos: #3987e5;
    --div-neg: #e66767;
  }}

  body {{ margin: 0; background: var(--surface-1); }}
  .viz-root {{
    font-family: system-ui, sans-serif;
    color: var(--text-primary);
    background: var(--surface-1);
    max-width: 1440px;
    margin: 0 auto;
    padding: 1.5rem 1rem 3rem;
  }}
  h1 {{ font-size: 1.4rem; margin-bottom: 0.25rem; }}
  .subtitle {{ color: var(--text-secondary); margin-top: 0; }}
  h1 {{ display: flex; align-items: center; gap: 0.6rem; }}
  .help {{ position: relative; display: inline-flex; }}
  .help-btn {{
    width: 1.6rem;
    height: 1.6rem;
    padding: 0;
    border-radius: 50%;
    font-size: 0.9rem;
    font-weight: 700;
    color: var(--text-secondary);
    background: var(--surface-2);
  }}
  .help-pop {{
    display: none;
    position: absolute;
    top: calc(100% + 0.5rem);
    left: 0;
    z-index: 20;
    width: min(34rem, calc(100vw - 2rem));
    padding: 0.9rem 1rem;
    background: var(--surface-1);
    border: 1px solid var(--border);
    border-radius: 8px;
    box-shadow: 0 6px 24px rgba(0, 0, 0, 0.18);
    font-size: 0.86rem;
    font-weight: 400;
    line-height: 1.45;
    color: var(--text-secondary);
  }}
  /* Invisible bridge so the panel stays open while the cursor moves onto it. */
  .help-pop::before {{ content: ""; position: absolute; left: 0; right: 0; top: -0.6rem; height: 0.6rem; }}
  .help:hover .help-pop, .help:focus-within .help-pop {{ display: block; }}
  .help-section {{ display: block; }}
  .help-section + .help-section {{ margin-top: 0.6rem; }}
  .help-section strong {{ display: block; color: var(--text-primary); margin-bottom: 0.15rem; }}
  .help-list {{ display: block; }}
  .help-list > span {{ display: block; padding-left: 0.9rem; text-indent: -0.9rem; }}
  .help-list > span::before {{ content: "• "; }}
  .help-pop b {{ color: var(--text-primary); font-weight: 600; }}
  .help-note {{ color: var(--text-secondary); font-weight: 400; }}
  .help-pop a {{ color: var(--link); }}
  button, select {{
    font: inherit;
    font-size: 0.9rem;
    background: var(--surface-1);
    color: var(--text-primary);
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 0.3rem 0.7rem;
    cursor: pointer;
  }}
  #theme-toggle {{ float: right; background: var(--surface-2); }}

  .layout {{
    display: grid;
    grid-template-columns: 260px minmax(0, 1fr);
    gap: 1.5rem;
    align-items: start;
  }}
  .sidebar {{
    max-height: calc(100vh - 2rem);
    overflow-y: auto;
    position: sticky;
    top: 1rem;
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 1rem;
    background: var(--surface-2);
  }}
  .panel-section + .panel-section {{
    margin-top: 1.25rem;
    padding-top: 1.25rem;
    border-top: 1px solid var(--border);
  }}
  .panel-section h3 {{
    font-size: 0.75rem;
    text-transform: uppercase;
    letter-spacing: 0.05em;
    color: var(--text-secondary);
    margin: 0 0 0.6rem;
  }}
  #source-filter, #direction-filter, #duplicate-filter {{ display: flex; flex-direction: column; gap: 0.4rem; }}
  #source-filter label, #direction-filter label, #duplicate-filter label {{ cursor: pointer; display: flex; align-items: center; gap: 0.45rem; }}
  .dup-row {{ display: flex; align-items: center; gap: 0.45rem; }}
  .swatch {{
    width: 0.8rem;
    height: 0.8rem;
    border-radius: 50%;
    flex: none;
    box-shadow: 0 0 0 2px var(--surface-2);
  }}
  .count {{ color: var(--text-secondary); font-size: 0.8rem; margin-left: auto; }}
  .count-line {{ color: var(--text-secondary); font-size: 0.8rem; margin: 0.6rem 0 0; }}
  input[type="search"] {{
    font: inherit;
    font-size: 0.9rem;
    width: 100%;
    box-sizing: border-box;
    background: var(--surface-1);
    color: var(--text-primary);
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 0.3rem 0.5rem;
  }}
  #search-results {{ display: flex; flex-direction: column; margin-top: 0.3rem; }}
  .search-hit {{
    display: flex;
    align-items: center;
    gap: 0.45rem;
    text-align: left;
    border: none;
    background: none;
    padding: 0.25rem 0.2rem;
    font-size: 0.82rem;
    overflow-wrap: anywhere;
  }}
  .search-hit:hover {{ background: var(--surface-1); }}
  #search-results .empty {{ font-size: 0.8rem; margin: 0.2rem 0; }}
  #selection {{ display: flex; flex-wrap: wrap; align-items: center; gap: 0.4rem; margin-top: 0.5rem; font-size: 0.82rem; font-weight: 600; overflow-wrap: anywhere; }}
  #selection:empty {{ display: none; }}
  .size-block + .size-block {{ margin-top: 0.7rem; }}
  .size-head {{ display: flex; justify-content: space-between; font-size: 0.85rem; }}
  .size-value {{ color: var(--text-secondary); font-variant-numeric: tabular-nums; }}
  .size-block input[type="range"] {{ width: 100%; margin: 0.2rem 0 0; accent-color: var(--text-secondary); }}
  #size-filter > button {{ margin-top: 0.6rem; }}
  .option {{ display: flex; align-items: center; gap: 0.45rem; font-size: 0.9rem; cursor: pointer; }}
  .option + .option {{ margin-top: 0.4rem; }}
  .log-switch {{ display: flex; align-items: center; gap: 0.3rem; font-size: 0.85rem; color: var(--text-secondary); cursor: pointer; }}
  .btn-row {{ display: flex; gap: 0.5rem; margin-top: 0.4rem; }}
  #sort-controls {{ display: flex; flex-direction: column; gap: 0.5rem; }}
  #sort-key, #sort-dir, #group-key, #ref-version {{ width: 100%; }}

  .content {{ min-width: 0; }}
  .chart-grid {{
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 1.5rem;
  }}
  .section-title {{ font-size: 1.1rem; margin: 2rem 0 0.8rem; }}
  .section-note {{ font-size: 0.85rem; font-weight: 400; color: var(--text-secondary); margin-left: 0.4rem; }}
  .section-head {{ display: flex; align-items: baseline; gap: 1rem; flex-wrap: wrap; }}
  .view-bar {{ display: flex; align-items: center; gap: 0.5rem; margin: 1.5rem 0 0; font-size: 0.95rem; font-weight: 600; }}
  .view-bar select {{ font-weight: 400; min-width: 16rem; }}
  .num-box {{ width: 2.6rem; font: inherit; padding: 0.15rem 0.35rem; color: var(--text-primary); background: var(--surface-1); border: 1px solid var(--border); border-radius: 6px; }}
  .num-box:disabled {{ opacity: 0.5; }}
  .db-th {{ display: inline-flex; align-items: center; gap: 0.3rem; font-size: 0.85rem; color: var(--text-secondary); white-space: nowrap; }}
  .db-th input {{ width: 4.5rem; font: inherit; padding: 0.15rem 0.35rem; color: var(--text-primary); background: var(--surface-1); border: 1px solid var(--border); border-radius: 6px; }}
  .db-legend {{ display: flex; flex-wrap: wrap; gap: 0.4rem 1.2rem; margin: 0.1rem 0 0.2rem; font-size: 0.9rem; color: var(--text-primary); }}
  .db-legend-item {{ display: inline-flex; align-items: center; gap: 0.4rem; }}
  .db-legend-note {{ color: var(--text-secondary); font-size: 0.82rem; }}
  .db-legend-item .version-icon {{ width: 0.95rem; height: 0.95rem; fill: var(--c); }}
  .db-axis {{ position: relative; height: 26px; }}
  .db-axis canvas {{ display: block; }}
  .db-scroll {{ max-height: 430px; overflow-y: auto; border-top: 1px solid var(--border); border-bottom: 1px solid var(--border); }}
  .db-inner {{ position: relative; }}
  .view[hidden] {{ display: none; }}
  [data-table][aria-pressed="true"] {{ background: var(--text-secondary); color: var(--surface-1); }}
  .data-table {{ margin-top: 0.8rem; padding-top: 0.6rem; border-top: 1px solid var(--border); }}
  .table-bar {{ display: flex; flex-wrap: wrap; align-items: center; gap: 0.5rem 0.9rem; font-size: 0.85rem; color: var(--text-secondary); }}
  .table-bar > span {{ margin-right: auto; }}
  .table-bar label {{ display: flex; align-items: center; gap: 0.3rem; cursor: pointer; }}
  .table-scroll {{ max-height: 22rem; overflow: auto; margin-top: 0.5rem; border: 1px solid var(--border); border-radius: 6px; background: var(--surface-1); }}
  .data-table table {{ border-collapse: collapse; table-layout: fixed; font-size: 0.8rem; font-variant-numeric: tabular-nums; }}
  .data-table th {{
    position: sticky;
    top: 0;
    z-index: 1;
    padding: 0.35rem 0.55rem;
    text-align: left;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
    color: var(--text-secondary);
    background: var(--surface-2);
    border-bottom: 1px solid var(--border);
    cursor: pointer;
  }}
  .data-table td {{ height: 1.75rem; padding: 0 0.55rem; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; border-bottom: 1px solid var(--border); }}
  .data-table tr.spacer td {{ height: auto; padding: 0; border: none; }}
  .data-table td.num {{ text-align: right; }}
  .data-table tbody tr {{ cursor: pointer; }}
  .data-table tbody tr:hover td {{ background: var(--surface-2); }}
  .data-table tbody tr.selected td {{ background: var(--border); font-weight: 600; }}
  .section-control {{ display: flex; align-items: center; gap: 0.4rem; font-size: 0.9rem; color: var(--text-secondary); }}

  .winmap-controls {{
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 0.5rem 0.9rem;
    margin-bottom: 0.8rem;
    font-size: 0.9rem;
    color: var(--text-secondary);
  }}
  .winmap-controls label {{ display: flex; align-items: center; gap: 0.35rem; }}
  .winmap-controls select {{ max-width: 24rem; }}
  .win-vs {{ font-weight: 600; }}
  .axis-ctl {{
    display: flex;
    align-items: center;
    gap: 0.35rem;
    font-size: 0.8rem;
  }}
  .prop-help {{
    display: inline-flex;
    align-items: center;
    justify-content: center;
    flex: none;
    width: 1.1rem;
    height: 1.1rem;
    padding: 0;
    border: 1px solid var(--text-secondary);
    border-radius: 50%;
    background: var(--surface-1);
    color: var(--text-secondary);
    font-family: inherit;
    font-size: 0.72rem;
    font-weight: 700;
    line-height: 1;
    cursor: help;
  }}
  .prop-help:hover, .prop-help:focus-visible, .prop-help.pinned {{ color: var(--text-primary); border-color: var(--text-primary); }}
  .prop-help[hidden] {{ display: none; }}
  .prop-tip {{
    position: fixed;
    z-index: 1000;
    max-width: min(24rem, calc(100vw - 16px));
    padding: 0.6rem 0.75rem;
    background: var(--surface-1);
    color: var(--text-primary);
    border: 1px solid var(--border);
    border-radius: 6px;
    box-shadow: 0 4px 16px rgba(0, 0, 0, 0.2);
    font-size: 0.8rem;
    line-height: 1.45;
    pointer-events: none;
  }}
  .prop-tip[hidden] {{ display: none; }}
  .prop-tip b {{ display: block; margin-bottom: 0.3rem; }}
  .prop-tip p {{ margin: 0.3rem 0 0; color: var(--text-secondary); }}
  .prop-tip pre {{
    margin: 0.2rem 0 0.35rem;
    padding: 0.3rem 0.45rem;
    background: var(--surface-2);
    border-radius: 4px;
    font-family: ui-monospace, Consolas, monospace;
    font-size: 0.78rem;
    white-space: pre-wrap;
  }}
  .carry-note {{
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 0.3rem 0.7rem;
    margin: 0 0 0.7rem;
    padding: 0.4rem 0.7rem;
    border-left: 3px solid var(--link);
    background: var(--surface-2);
    border-radius: 4px;
    font-size: 0.85rem;
    color: var(--text-secondary);
  }}
  .carry-note b {{ color: var(--text-primary); }}
  .carry-note[hidden] {{ display: none; }}
  .carry-bar {{ margin: 0.6rem 0 0.9rem; }}
  .carry-note label {{ display: flex; align-items: center; gap: 0.3rem; color: var(--text-primary); }}
  .carry-note button {{ font-size: 0.8rem; padding: 0.1rem 0.6rem; }}
  .pca-intro {{ margin: 0 0 0.8rem; max-width: 60rem; font-size: 0.9rem; color: var(--text-secondary); }}
  .pca-controls {{ flex-direction: column; align-items: stretch; }}
  .pca-controls [hidden] {{ display: none; }}
  .pca-row {{ display: flex; flex-wrap: wrap; align-items: center; gap: 0.5rem 1.1rem; }}
  .pca-features {{
    display: flex;
    flex-wrap: wrap;
    gap: 0.25rem 0.9rem;
    margin: 0;
    padding: 0.5rem 0.7rem 0.6rem;
    border: 1px solid var(--border);
    border-radius: 6px;
    font-size: 0.85rem;
  }}
  .pca-features legend {{ display: flex; align-items: center; gap: 0.4rem; padding: 0 0.3rem; color: var(--text-primary); }}
  .pca-features legend button {{ font-size: 0.78rem; padding: 0.05rem 0.5rem; }}
  .pca-feature {{ display: flex; align-items: center; gap: 0.25rem; white-space: nowrap; }}
  .pca-map .canvas-wrap {{ height: 520px; }}
  .pca-scale {{ display: flex; flex-direction: column; align-items: center; gap: 0.2rem; margin-top: 0.6rem; font-size: 0.8rem; color: var(--text-secondary); }}
  .pca-ramp {{ width: min(22rem, 90%); height: 0.7rem; border-radius: 4px; }}
  .pca-ramp-labels {{ display: flex; justify-content: space-between; width: min(22rem, 90%); color: var(--text-primary); }}
  .axis-ctl-y {{ margin-bottom: 0.25rem; }}
  .axis-ctl-x {{ justify-content: center; margin-top: 0.15rem; }}
  .axis-select {{
    font-size: 0.8rem;
    max-width: 16rem;
    padding: 0.1rem 0.3rem;
    color: var(--text-primary);
    background: var(--surface-1);
    border: 1px solid var(--border);
    border-radius: 5px;
    cursor: pointer;
  }}
  .axis-select option, .axis-select optgroup {{ background: var(--surface-1); color: var(--text-primary); }}
  .axis-scale {{ font-size: 0.8rem; padding: 0.1rem 0.2rem; color: var(--text-secondary); background: var(--surface-1); border: 1px solid var(--border); border-radius: 5px; cursor: pointer; }}
  .win-legend {{
    display: flex;
    flex-wrap: wrap;
    justify-content: center;
    gap: 0.4rem 1.4rem;
    margin-top: 0.6rem;
    font-size: 0.85rem;
  }}
  .win-item {{ display: flex; align-items: center; gap: 0.4rem; white-space: nowrap; color: var(--text-secondary); }}
  .win-item b {{ color: var(--text-primary); font-weight: 600; }}
  .win-swatch {{ width: 0.8rem; height: 0.8rem; border-radius: 50%; flex: none; }}
  .win-note {{ grid-column: 1 / -1; margin: 0.2rem 0 0; font-size: 0.78rem; color: var(--text-secondary); text-align: center; }}
  .win-note-shared {{ margin: 0; }}
  .rel-summary {{ grid-column: 1 / -1; font-size: 0.9rem; color: var(--text-secondary); max-width: 60rem; }}
  .rel-summary ul {{ margin: 0 0 0.4rem; padding-left: 1.2rem; }}
  .rel-summary li {{ margin: 0.2rem 0; }}
  .rel-summary b {{ color: var(--text-primary); }}
  .summary {{
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(15rem, 1fr));
    gap: 1rem;
  }}
  .sum-card {{
    border: 1px solid var(--border);
    border-top: 3px solid var(--stat);
    border-radius: 8px;
    padding: 0.8rem 1rem;
    background: var(--surface-2);
  }}
  .sum-card h3 {{ font-size: 0.95rem; margin: 0; }}
  .sum-sub {{ font-size: 0.78rem; color: var(--text-secondary); margin: 0.15rem 0 0.6rem; }}
  .sum-row {{
    display: grid;
    grid-template-columns: 4.6rem minmax(2rem, 1fr) auto;
    align-items: center;
    gap: 0.5rem;
    font-size: 0.85rem;
  }}
  .sum-row + .sum-row {{ margin-top: 0.35rem; }}
  .sum-name {{ display: flex; align-items: center; gap: 0.3rem; white-space: nowrap; }}
  .sum-bar {{ height: 0.6rem; background: var(--stat-track); border-radius: 3px; overflow: hidden; }}
  .sum-bar span {{ display: block; height: 100%; background: var(--stat); border-radius: 3px; }}
  .sum-value {{ text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }}
  .sum-value small {{ display: block; font-size: 0.72rem; color: var(--text-secondary); }}
  .version-icon {{ width: 0.75rem; height: 0.75rem; fill: var(--text-secondary); flex: none; }}
  .chart-box {{
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 1rem;
    background: var(--surface-2);
    min-width: 0;
  }}
  .chart-box.wide {{ grid-column: 1 / -1; }}
  /* A zoomed chart takes over scrolling (see attachInteractions): framed, with a hint. */
  .chart-box.zoomed {{ border-color: var(--link); box-shadow: 0 0 0 1px var(--link); }}
  .zoom-hint {{ display: none; flex-basis: 100%; order: 10; font-size: 0.8rem; color: var(--link); }}
  .chart-box.zoomed .zoom-hint {{ display: block; }}
  .chart-head {{ display: flex; flex-wrap: wrap; align-items: center; gap: 0.4rem 0.6rem; margin-bottom: 0.5rem; }}
  /* The title keeps at least ~18 characters per line; controls wrap below it. */
  .chart-head h2 {{ font-size: 1rem; margin: 0; flex: 1 1 18rem; }}
  .zoom-group {{
    display: inline-flex;
    align-items: stretch;
    border: 1px solid var(--border);
    border-radius: 6px;
    background: var(--surface-1);
  }}
  .zoom-group button {{
    border: none;
    border-left: 1px solid var(--border);
    border-radius: 0;
    padding: 0.15rem 0.55rem;
    background: none;
  }}
  .zoom-group button:hover {{ background: var(--surface-2); }}
  .zoom-group > button:first-child {{ border-left: none; border-radius: 6px 0 0 6px; }}
  .zoom-help {{ position: relative; display: inline-flex; }}
  .zoom-help-btn {{ font-weight: 700; color: var(--text-secondary); border-radius: 0 6px 6px 0 !important; }}
  .zoom-pop {{
    display: none;
    position: absolute;
    top: calc(100% + 0.45rem);
    right: 0;
    z-index: 20;
    width: max-content;
    max-width: calc(100vw - 2rem);
    padding: 0.7rem 0.85rem;
    background: var(--surface-1);
    border: 1px solid var(--border);
    border-radius: 8px;
    box-shadow: 0 6px 24px rgba(0, 0, 0, 0.18);
    font-size: 0.82rem;
    line-height: 1.4;
    color: var(--text-secondary);
  }}
  .zoom-pop::before {{ content: ""; position: absolute; left: 0; right: 0; top: -0.6rem; height: 0.6rem; }}
  .zoom-help:hover .zoom-pop, .zoom-help:focus-within .zoom-pop {{ display: block; }}
  .zoom-pop strong {{ display: block; color: var(--text-primary); margin-bottom: 0.35rem; }}
  .zoom-keys {{ display: grid; grid-template-columns: auto auto; gap: 0.2rem 0.9rem; }}
  .zoom-keys b {{ color: var(--text-primary); font-weight: 600; white-space: nowrap; }}
  .chart-box .canvas-wrap {{ position: relative; height: 320px; }}
  .chart-box.wide .canvas-wrap {{ height: 360px; }}

  .empty {{ color: var(--text-secondary); font-style: italic; }}

  @media (max-width: 900px) {{
    .layout {{ grid-template-columns: minmax(0, 1fr); }}
    .sidebar {{ position: static; }}
    .chart-grid {{ grid-template-columns: minmax(0, 1fr); }}
  }}
</style>
</head>
<body>
<div class="viz-root">
  <button id="theme-toggle">Toggle theme</button>
  <h1>
    Infomap Benchmark Report
    <span class="help">
      <button class="help-btn" aria-label="How to read this report" aria-describedby="help-pop">?</button>
      <span class="help-pop" id="help-pop" role="tooltip">
        <span class="help-section">
          <strong>What is compared</strong>
          Different <a href="https://www.mapequation.org/infomap/" target="_blank" rel="noopener">Infomap</a>
          releases on the same real-world networks. Every network ran several times per version;
          the charts show the averages.
        </span>
        <span class="help-section">
          <strong>Metrics <span class="help-note">(lower is better)</span></strong>
          <span class="help-list">
            <span><b>Codelength</b> (bits): quality of the community partition.</span>
            <span><b>Runtime</b> (s): wall-clock time per run.</span>
            <span><b>Peak RAM</b> (MB): highest memory use during a run.</span>
          </span>
        </span>
        <span class="help-section">
          <strong>Reading the charts</strong>
          <span class="help-list">
            <span>One position per network on the horizontal axis; hover for name and values.</span>
            <span><b>Colour</b> = source, <b>marker shape</b> = Infomap version.</span>
            <span>Hollow marker: some trials failed. &times; at the bottom: all trials failed.</span>
            <span>Runtime and RAM start on a log scale (switch per chart).</span>
            <span><b>Who wins where:</b> each network placed by two chosen properties, orange = A better, violet = B better, grey = identical codelength; click the axis titles to choose what is shown and its scale (linear, log, or symlog, which also shows zero and negative values); <i>Split by</i> draws one map per directed/undirected or domain.</span>
          </span>
        </span>
        <span class="help-section">
          <strong>Exploring</strong>
          <span class="help-list">
            <span><b>Show</b> (above the charts): one chart section at a time, or all. In <i>Version comparison</i>, a threshold (%) hides small codelength differences.</span>
            <span><b>Panel:</b> filter sources and directed/undirected, find a network, limit sizes, group and order.</span>
            <span><b>Zoom:</b> drag a rectangle, Ctrl + scroll, Shift + drag to pan, <i>Reset</i>.</span>
            <span><b>Select:</b> click a point (highlighted in every chart), Esc to clear.</span>
            <span><b>PNG:</b> downloads the chart as currently shown. <b>Table:</b> lists the networks of the chart's current (zoomed) view; sort by clicking a column, export as CSV.</span>
          </span>
        </span>
      </span>
    </span>
  </h1>
  <p class="subtitle">{len(rows)} (dataset, version) rows &middot; generated from {csv_name}</p>

  <div class="layout">
    <aside class="sidebar">
      <div class="panel-section">
        <h3>Compare against</h3>
        <select id="ref-version" aria-label="Reference version for the comparison charts"></select>
      </div>
      <div class="panel-section">
        <h3>Source</h3>
        <div id="source-filter"></div>
        <p id="visible-count" class="count-line"></p>
      </div>
      <div class="panel-section">
        <h3>Order by</h3>
        <div id="sort-controls">
          <select id="sort-key"></select>
          <select id="sort-dir" aria-label="Sort direction">
            <option value="asc">Ascending &uarr;</option>
            <option value="desc">Descending &darr;</option>
          </select>
        </div>
      </div>
      <div class="panel-section">
        <h3>Group by</h3>
        <select id="group-key">
          <option value="none">None</option>
          <option value="source">Source</option>
          <option value="directed">Directed / undirected</option>
        </select>
      </div>
      <div class="panel-section">
        <h3>Find network</h3>
        <input id="search" type="search" placeholder="Type a name…" autocomplete="off" />
        <div id="search-results"></div>
        <div id="selection"></div>
      </div>
      <div class="panel-section">
        <h3>Direction</h3>
        <div id="direction-filter"></div>
      </div>
      <div class="panel-section" id="duplicate-section">
        <h3>Duplicates</h3>
        <div id="duplicate-filter"></div>
      </div>
      <div class="panel-section">
        <h3>Size</h3>
        <div id="size-filter"></div>
      </div>
      <div class="panel-section">
        <h3>Show</h3>
        <label class="option"><input id="mark-incomplete" type="checkbox" checked /> Mark incomplete runs</label>
      </div>
    </aside>

    <main class="content">
      <section id="summary" class="summary" aria-label="Summary"></section>

      <div class="view-bar">
        <label for="view-select">Show</label>
        <select id="view-select" aria-label="Which charts to show">
          <option value="network">Per network</option>
          <option value="compare">Version comparison</option>
          <option value="dumbbell">Version comparison (dumbbell)</option>
          <option value="winmap">Who wins where</option>
          <option value="scaling">Scaling with network size</option>{var_options}{pca_option}
          <option value="all">Show all</option>
        </select>
      </div>
      <div id="carry-bar" class="carry-note carry-bar" hidden></div>

      <section class="view" data-view="network">
        <h2 class="section-title">Per network</h2>
        <div id="charts" class="chart-grid">{f'<p class="empty">No rows in {csv_name} yet.</p>' if not rows else ''}</div>
      </section>

      <section class="view" data-view="compare">
        <div class="section-head">
          <h2 class="section-title">Version comparison <span id="compare-note" class="section-note"></span></h2>
          <label class="section-control">Networks ordered
            <select id="cmp-order">
              <option value="desc">largest difference first</option>
              <option value="asc">smallest difference first</option>
              <option value="panel">as in the panel (Order by)</option>
            </select>
          </label>
        </div>
        <div id="compare-charts" class="chart-grid"></div>
      </section>

      <section class="view" data-view="dumbbell">
        <div class="section-head">
          <h2 class="section-title">Version comparison (dumbbell) <span id="db-note" class="section-note"></span></h2>
          <label class="section-control">Networks ordered
            <select id="db-order">
              <option value="desc">largest difference first</option>
              <option value="asc">smallest difference first</option>
              <option value="panel">as in the panel (Order by)</option>
            </select>
          </label>
        </div>
        <div id="dumbbell-charts" class="chart-grid"></div>
      </section>

      <section class="view" data-view="winmap">
        <h2 class="section-title">Who wins where <span class="section-note">which version finds the lower codelength, by network properties</span></h2>
        <div id="winmap-controls" class="winmap-controls"></div>
        <div id="winmap-charts" class="chart-grid"></div>
      </section>

      <section class="view" data-view="scaling">
        <div class="section-head">
          <h2 class="section-title">Scaling with network size</h2>
          <label class="section-control">Size axis
            <select id="scale-axis"><option value="edges">Edges</option><option value="nodes">Nodes</option></select>
          </label>
          <button type="button" class="prop-help" data-for="scale-axis">?</button>
        </div>
        <div id="scaling-charts" class="chart-grid"></div>
      </section>
{var_sections}{pca_section}
    </main>
  </div>
</div>

<script>
const CHART_DATA = {data_json};
const METRICS = {metrics_json};

// Version identity: marker shape + line dash (colour is reserved for source).
const VERSION_STYLES = [
  {{ point: "circle", dash: [] }},
  {{ point: "triangle", dash: [6, 4] }},
  {{ point: "rect", dash: [2, 3] }},
  {{ point: "rectRot", dash: [10, 3, 2, 3] }},
];
// Metrics that get a linear/log switch (always positive, heavily skewed).
const LOG_METRICS = new Set(["avg_runtime_s", "avg_peak_ram_mb"]);
// The metric whose trial spread (std, best run) the tooltip shows.
const SPREAD_METRIC = "avg_codelength";
const UNITS = {{ avg_codelength: "bits", avg_runtime_s: "s", avg_peak_ram_mb: "MB" }};
// Codelengths closer than this count as the same result (ties).
const TIE_TOLERANCE = 1e-6;

// Run-to-run variability (only with --runs): every measured run per network
// and statistics over them, keyed by network label.
const VAR = CHART_DATA.variability || {{}};
// [key, label, get(stats)] -- the variability quantities offered as map axes
// and table columns.
const VAR_QUANTITIES = [
  ["spread", "Codelength spread between runs (%)", (s) => s.spread],
  ["cv", "Codelength variation between runs (CV %)", (s) => s.cv],
  ["distinct", "Different codelengths among the runs", (s) => s.distinct],
  ["best_share", "Share of runs reaching the best codelength", (s) => s.best_share],
  ["modrange", "Top modules: largest ÷ smallest count", (s) => (s.modmin > 0 ? s.modmax / s.modmin : null)],
  ["modcount", "Different top-module counts among the runs", (s) => s.modcount],
  ["itcv", "Infomap time variation between runs (CV %)", (s) => s.itcv],
  ["rtcv", "Total runtime variation between runs (CV %)", (s) => s.rtcv],
  ["ramcv", "Peak RAM variation between runs (CV %)", (s) => s.ramcv],
  ["warm_it", "Warmup ÷ mean run, Infomap time", (s) => s.warm_it],
  ["warm_ram", "Warmup ÷ mean run, peak RAM", (s) => s.warm_ram],
];
// Partition similarity (AMI between the runs' top-level partitions), only
// with --ami.
if (VAR.hasAmi) {{
  VAR_QUANTITIES.push(
    ["ami_mean", "Partition similarity between runs (mean pairwise AMI)", (s) => s.ami_mean],
    ["ami_min", "Partition similarity, least similar pair of runs (min AMI)", (s) => s.ami_min],
    ["ami_to_best", "Partition similarity to the best run (mean AMI)", (s) => s.ami_to_best],
    ["partitions", "Different partitions among the runs", (s) => s.partitions],
  );
}}

// Spread of 30 runs and its reliability, only with --reliability.
if (VAR.hasRel) {{
  VAR_QUANTITIES.push(
    ["spread30", "Codelength spread, all 30 runs (%)", (s) => s.rel?.s30],
    ["setfold", "Spread: largest ÷ smallest of three sets of 10 runs", (s) => {{
      const r = s.rel;
      if (!r || r.a == null || r.b == null || r.c == null) return null;
      const hi = Math.max(r.a, r.b, r.c);
      const lo = Math.min(r.a, r.b, r.c);
      return hi > 0 && lo > 0 ? hi / lo : null;
    }}],
    ["ratio30", "Spread: 30 runs ÷ runs 1–10", (s) => (s.rel?.a > 0 ? s.rel.s30 / s.rel.a : null)],
  );
}}

function varStats(label) {{
  return (VAR.stats || {{}})[label] || null;
}}

// Fewer measured runs than the most complete network has (still running, or
// some runs failed).
function varIncomplete(label) {{
  const s = varStats(label);
  return s != null && (s.n < VAR.expected || s.failed > 0);
}}

const charts = [];
const selectedSources = new Set(CHART_DATA.sources || []);
const selectedDirections = new Set(["directed", "undirected"]);
let highlightedSource = null;
let selectedNetwork = null;
const logScale = {{ avg_runtime_s: true, avg_peak_ram_mb: true }};
const sizeRange = {{}};

function cssVar(name) {{
  return getComputedStyle(document.querySelector(".viz-root")).getPropertyValue(name).trim();
}}

function sourceOf(label) {{
  return label.split("/")[0];
}}

function sourceColor(source) {{
  return cssVar(`--src-${{source}}`) || cssVar("--src-fallback");
}}

// Faded variant for points outside the highlighted source.
function withAlpha(hex, alpha) {{
  const a = Math.round(alpha * 255).toString(16).padStart(2, "0");
  return hex.length === 7 ? hex + a : hex;
}}

function versionStyle(version) {{
  const i = Math.max(0, CHART_DATA.versions.indexOf(version));
  return VERSION_STYLES[i % VERSION_STYLES.length];
}}

function formatValue(v) {{
  if (v == null) return "–";
  return Math.abs(v) >= 100 ? v.toFixed(0) : Math.abs(v) >= 1 ? v.toFixed(3) : v.toPrecision(3);
}}

function formatCount(v) {{
  if (v >= 1e6) return `${{+(v / 1e6).toPrecision(3)}}M`;
  if (v >= 1e3) return `${{+(v / 1e3).toPrecision(3)}}k`;
  return `${{Math.round(v)}}`;
}}

function formatRatio(r) {{
  return r == null ? "–" : `${{r >= 10 ? r.toFixed(0) : r.toFixed(2)}}×`;
}}

function formatDiff(d) {{
  if (d == null) return "–";
  if (Math.abs(d) < TIE_TOLERANCE) return "±0";
  return `${{d > 0 ? "+" : "−"}}${{formatValue(Math.abs(d))}}`;
}}

function median(values) {{
  const v = values.filter((x) => x != null && !Number.isNaN(x)).sort((a, b) => a - b);
  if (!v.length) return null;
  const m = Math.floor(v.length / 2);
  return v.length % 2 ? v[m] : (v[m - 1] + v[m]) / 2;
}}

function checked(id) {{
  return document.getElementById(id).checked;
}}

function refVersion() {{
  return document.getElementById("ref-version").value;
}}

function value(metric, version, index) {{
  return CHART_DATA.metrics[metric][version][index];
}}

// Trial status of one (network, version) row: {{ok, req, err}} or undefined.
function statusOf(version, index) {{
  return (CHART_DATA.status[version] || [])[index];
}}

function isIncomplete(status) {{
  return status != null && (status.ok < status.req || status.err !== "");
}}

function allFailed(status) {{
  return status != null && status.ok === 0;
}}

function setHighlight(source) {{
  highlightedSource = source;
  charts.forEach((c) => c.update("none"));
}}

// Small inline marker matching a version's point style, for HTML legends.
function versionIcon(version) {{
  const shape = versionStyle(version).point;
  const body = {{
    circle: '<circle cx="6" cy="6" r="4.5" />',
    triangle: '<polygon points="6,1.5 10.8,10.5 1.2,10.5" />',
    rect: '<rect x="2" y="2" width="8" height="8" />',
    rectRot: '<polygon points="6,1 11,6 6,11 1,6" />',
  }}[shape];
  return `<svg class="version-icon" viewBox="0 0 12 12" aria-hidden="true">${{body}}</svg>`;
}}

// ---------------------------------------------------------------- selection

function selectNetwork(label) {{
  selectedNetwork = label;
  const status = document.getElementById("selection");
  status.innerHTML = "";
  if (label) {{
    const name = document.createElement("span");
    name.textContent = label;
    const clear = document.createElement("button");
    clear.textContent = "Clear";
    clear.addEventListener("click", () => selectNetwork(null));
    status.append(name, clear);
  }}
  charts.forEach((c) => c.update("none"));
  document.querySelectorAll(".data-table tr[data-label]").forEach((tr) => {{
    tr.classList.toggle("selected", tr.dataset.label === label);
  }});
}}

function renderSearch() {{
  const input = document.getElementById("search");
  const list = document.getElementById("search-results");
  const update = () => {{
    const query = input.value.trim().toLowerCase();
    list.innerHTML = "";
    if (!query) return;
    const visible = orderedDatasets().map(([label]) => label);
    const matches = visible.filter((label) => label.toLowerCase().includes(query));
    for (const label of matches.slice(0, 8)) {{
      const item = document.createElement("button");
      item.className = "search-hit";
      const swatch = document.createElement("span");
      swatch.className = "swatch";
      swatch.style.background = sourceColor(sourceOf(label));
      item.append(swatch, label);
      item.addEventListener("click", () => {{
        selectNetwork(label);
        input.value = "";
        list.innerHTML = "";
      }});
      list.appendChild(item);
    }}
    if (!matches.length) list.innerHTML = '<p class="empty">No visible network matches.</p>';
    else if (matches.length > 8) list.insertAdjacentHTML("beforeend", `<p class="empty">… ${{matches.length - 8}} more</p>`);
  }};
  input.addEventListener("input", update);
  input.addEventListener("keydown", (e) => {{
    if (e.key === "Enter") list.querySelector(".search-hit")?.click();
  }});
}}

document.addEventListener("keydown", (e) => {{
  if (e.key === "Escape") selectNetwork(null);
}});

// --------------------------------------------------------------- size filter

// Two log-scaled sliders (min, max) per size measure; slider units are
// thousandths of the log10 range between the smallest and largest network.
function renderSizeFilter() {{
  const box = document.getElementById("size-filter");
  box.innerHTML = "";
  for (const [key, title] of [["nodes", "Nodes"], ["edges", "Edges"]]) {{
    const values = CHART_DATA.datasets.map((l) => CHART_DATA.info[l][key]).filter((v) => v > 0);
    if (!values.length) continue;
    const lo = Math.log10(Math.min(...values));
    const hi = Math.log10(Math.max(...values));
    const toValue = (pos) => 10 ** (lo + ((hi - lo) * pos) / 1000);
    sizeRange[key] = [0, Infinity];

    const block = document.createElement("div");
    block.className = "size-block";
    block.innerHTML = `
      <div class="size-head"><span>${{title}}</span><span class="size-value"></span></div>
      <input type="range" min="0" max="1000" value="0" aria-label="Minimum ${{title.toLowerCase()}}" />
      <input type="range" min="0" max="1000" value="1000" aria-label="Maximum ${{title.toLowerCase()}}" />`;
    box.appendChild(block);
    const [minInput, maxInput] = block.querySelectorAll("input");
    const label = block.querySelector(".size-value");

    let pending = false;
    const update = (moved) => {{
      if (+minInput.value > +maxInput.value) {{
        if (moved === minInput) maxInput.value = minInput.value;
        else minInput.value = maxInput.value;
      }}
      const atMin = +minInput.value === 0;
      const atMax = +maxInput.value === 1000;
      sizeRange[key] = [atMin ? 0 : toValue(+minInput.value), atMax ? Infinity : toValue(+maxInput.value)];
      label.textContent = `${{formatCount(toValue(+minInput.value))}} – ${{formatCount(toValue(+maxInput.value))}}`;
      if (!pending) {{
        pending = true;
        requestAnimationFrame(() => {{
          pending = false;
          applyFilter();
        }});
      }}
    }};
    minInput.addEventListener("input", () => update(minInput));
    maxInput.addEventListener("input", () => update(maxInput));
    label.textContent = `${{formatCount(toValue(0))}} – ${{formatCount(toValue(1000))}}`;
  }}
  const reset = document.createElement("button");
  reset.textContent = "Reset sizes";
  reset.addEventListener("click", () => {{
    renderSizeFilter();
    applyFilter();
  }});
  box.appendChild(reset);
}}

function inSizeRange(label) {{
  const info = CHART_DATA.info[label];
  return Object.entries(sizeRange).every(([key, [min, max]]) => {{
    const v = info[key];
    return v == null ? min === 0 && max === Infinity : v >= min && v <= max;
  }});
}}

// ------------------------------------------------------------------- panels

function directionOf(label) {{
  return CHART_DATA.info[label].directed ? "directed" : "undirected";
}}

// Directed / undirected checkboxes; like the source filter, they apply to
// every chart, the summary and the search.
// "Hide duplicates": the second copies of networks that are in the data
// twice (CHART_DATA.duplicates, [hidden, kept, how]), left out by default.
let hideDuplicates = true;
const duplicateOf = new Map((CHART_DATA.duplicates || []).map(([hidden, kept, how]) => [hidden, {{ kept, how }}]));

function renderDuplicateFilter() {{
  const bar = document.getElementById("duplicate-filter");
  if (!duplicateOf.size) {{
    document.getElementById("duplicate-section").hidden = true;
    return;
  }}
  bar.innerHTML = `<div class="dup-row"><label><input type="checkbox" ${{hideDuplicates ? "checked" : ""}} />
    <span>Hide duplicates</span><span class="count">${{duplicateOf.size}}</span></label></div>`;
  bar.querySelector(".dup-row").appendChild(propHelpButton("duplicates"));
  bar.querySelector("input").addEventListener("change", (e) => {{
    hideDuplicates = e.target.checked;
    applyFilter();
  }});
}}

function renderDirectionFilter() {{
  const bar = document.getElementById("direction-filter");
  const counts = {{ directed: 0, undirected: 0 }};
  for (const label of CHART_DATA.datasets) counts[directionOf(label)]++;
  bar.innerHTML = "";
  for (const direction of ["directed", "undirected"]) {{
    const label = document.createElement("label");
    const box = document.createElement("input");
    box.type = "checkbox";
    box.checked = selectedDirections.has(direction);
    box.addEventListener("change", () => {{
      box.checked ? selectedDirections.add(direction) : selectedDirections.delete(direction);
      applyFilter();
    }});
    const name = document.createElement("span");
    name.textContent = direction;
    const count = document.createElement("span");
    count.className = "count";
    count.textContent = counts[direction];
    label.append(box, name, count);
    bar.appendChild(label);
  }}
}}

function renderFilter() {{
  const bar = document.getElementById("source-filter");
  if (!CHART_DATA.sources || !CHART_DATA.sources.length) {{
    bar.style.display = "none";
    return;
  }}
  const counts = {{}};
  for (const label of CHART_DATA.datasets) counts[sourceOf(label)] = (counts[sourceOf(label)] || 0) + 1;

  bar.innerHTML = "";
  for (const source of CHART_DATA.sources) {{
    const label = document.createElement("label");
    const box = document.createElement("input");
    box.type = "checkbox";
    box.checked = selectedSources.has(source);
    box.addEventListener("change", () => {{
      box.checked ? selectedSources.add(source) : selectedSources.delete(source);
      applyFilter();
    }});
    const swatch = document.createElement("span");
    swatch.className = "swatch";
    swatch.style.background = sourceColor(source);
    const name = document.createElement("span");
    name.textContent = source;
    const count = document.createElement("span");
    count.className = "count";
    count.textContent = counts[source] || 0;
    label.append(box, swatch, name, count);
    label.addEventListener("mouseenter", () => setHighlight(source));
    label.addEventListener("mouseleave", () => setHighlight(null));
    bar.appendChild(label);
  }}
  const row = document.createElement("div");
  row.className = "btn-row";
  bar.appendChild(row);
  for (const [text, all] of [["All", true], ["None", false]]) {{
    const btn = document.createElement("button");
    btn.textContent = text;
    btn.addEventListener("click", () => {{
      selectedSources.clear();
      if (all) CHART_DATA.sources.forEach((s) => selectedSources.add(s));
      renderFilter();
      applyFilter();
    }});
    row.appendChild(btn);
  }}
}}

function renderSortControls() {{
  const select = document.getElementById("sort-key");
  // Network properties only (nothing that depends on an Infomap version).
  const options = [
    ["csv", "CSV order"],
    ["nodes", "Number of nodes"],
    ["edges", "Number of edges"],
    ["density", "Density"],
    ...(CHART_DATA.featureColumns || []).map(([col, label]) => [`feat:${{col}}`, label]),
  ];
  select.innerHTML = options.map(([v, t]) => `<option value="${{v}}">${{t}}</option>`).join("");
  select.addEventListener("change", applyFilter);
  document.getElementById("group-key").addEventListener("change", applyFilter);
  document.getElementById("mark-incomplete").addEventListener("change", () => charts.forEach((c) => c.update("none")));
  document.getElementById("sort-dir").addEventListener("change", applyFilter);

  const ref = document.getElementById("ref-version");
  ref.innerHTML = CHART_DATA.versions.map((v) => `<option value="${{v}}">Infomap ${{v}}</option>`).join("");
  ref.addEventListener("change", renderCharts);
  document.getElementById("scale-axis").addEventListener("change", renderCharts);
  document.getElementById("runs-order")?.addEventListener("change", renderCharts);
  document.getElementById("runs-median")?.addEventListener("change", () => charts.forEach((c) => c.update("none")));
  const hitMode = document.getElementById("runs-hit-mode");
  if (hitMode) {{
    hitMode.addEventListener("change", () => {{
      document.getElementById("runs-hit").disabled = hitMode.value === "any";
      renderCharts();
    }});
    let hitPending = false;
    document.getElementById("runs-hit").addEventListener("input", () => {{
      if (hitPending) return;
      hitPending = true;
      requestAnimationFrame(() => {{
        hitPending = false;
        renderCharts();
      }});
    }});
  }}
  document.getElementById("db-order").addEventListener("change", renderCharts);
  document.getElementById("noise-axis")?.addEventListener("change", renderCharts);
  document.getElementById("cmp-order").addEventListener("change", renderCharts);
}}

function sortValue(label, i) {{
  const key = document.getElementById("sort-key").value;
  if (key === "csv") return i;
  if (key.startsWith("feat:")) return (CHART_DATA.features[label] || {{}})[key.slice(5)] ?? null;
  return CHART_DATA.info[label][key];
}}

// Group name of a network under the chosen "Group by", or null for none.
function groupOf(label) {{
  const key = document.getElementById("group-key").value;
  if (key === "source") return sourceOf(label);
  if (key === "directed") {{
    const directed = (CHART_DATA.info[label] || {{}}).directed;
    return directed == null ? "unknown" : directed ? "directed" : "undirected";
  }}
  return null;
}}

// Groups keep a fixed order (sources as in the panel, directed first); the
// ascending/descending switch only orders the networks inside each group.
function groupRank(label) {{
  const group = groupOf(label);
  if (group === null) return 0;
  const order = document.getElementById("group-key").value === "source"
    ? CHART_DATA.sources
    : ["directed", "undirected", "unknown"];
  return order.indexOf(group);
}}

// [label, original index] pairs for the selected sources and size range, in
// the chosen order: by group first (if any), then by the sort key. Missing
// values always sink to the end of their group regardless of direction.
function orderedDatasets() {{
  const asc = document.getElementById("sort-dir").value === "asc";
  return CHART_DATA.datasets
    .map((label, i) => [label, i, sortValue(label, i), groupRank(label)])
    .filter(([label]) => selectedSources.has(sourceOf(label)) && selectedDirections.has(directionOf(label)) && inSizeRange(label))
    .filter(([label]) => !(carry && carryOnly) || carry.has(label))
    .filter(([label]) => !(hideDuplicates && duplicateOf.has(label)))
    .sort((a, b) => {{
      if (a[3] !== b[3]) return a[3] - b[3];
      if (a[2] == null) return b[2] == null ? a[1] - b[1] : 1;
      if (b[2] == null) return -1;
      return (asc ? a[2] - b[2] : b[2] - a[2]) || a[1] - b[1];
    }})
    .map(([label, i]) => [label, i]);
}}

function applyFilter() {{
  const keep = orderedDatasets();
  document.getElementById("visible-count").textContent = `${{keep.length}} of ${{CHART_DATA.datasets.length}} networks shown`;
  renderCarryBar();
  renderCharts();
}}

// ------------------------------------------------------------------ summary

// Cards of horizontal bars, one row per version, for the visible networks.
function renderSummary(keep) {{
  const box = document.getElementById("summary");
  if (!keep.length) {{
    box.innerHTML = "";
    return;
  }}
  const versions = CHART_DATA.versions;
  const ref = refVersion();

  // Best codelength: a version "wins" a network when it alone has the lowest
  // average codelength; equal lowest values count as a tie.
  const wins = Object.fromEntries(versions.map((v) => [v, 0]));
  let ties = 0;
  let compared = 0;
  for (const [, i] of keep) {{
    const vals = versions.map((v) => [v, value("avg_codelength", v, i)]).filter(([, x]) => x != null);
    if (vals.length < 2) continue;
    compared++;
    const best = Math.min(...vals.map(([, x]) => x));
    const winners = vals.filter(([, x]) => x - best <= TIE_TOLERANCE);
    if (winners.length === 1) wins[winners[0][0]]++;
    else ties++;
  }}
  const pct = (n) => (compared ? ` (${{Math.round((100 * n) / compared)}}%)` : "");
  const winRows = versions.map((v) => ({{ version: v, amount: wins[v], text: `${{wins[v]}}${{pct(wins[v])}}` }}));
  winRows.push({{ version: null, name: "Tie", amount: ties, text: `${{ties}}${{pct(ties)}}` }});

  // Typical runtime / RAM: the median over networks, plus each version's
  // median ratio to the reference version on the same networks.
  const typical = (metric, unit) =>
    versions.map((v) => {{
      const m = median(keep.map(([, i]) => value(metric, v, i)));
      const ratio = median(keep.map(([, i]) => {{
        const a = value(metric, v, i);
        const b = value(metric, ref, i);
        return a > 0 && b > 0 ? a / b : null;
      }}));
      const vs = v === ref ? "reference" : `${{formatRatio(ratio)}} vs ${{ref}}`;
      return {{ version: v, amount: m ?? 0, text: `${{formatValue(m)}} ${{unit}}`, note: vs }};
    }});

  const incompleteRows = versions.map((v) => {{
    let some = 0;
    let all = 0;
    for (const [, i] of keep) {{
      const s = statusOf(v, i);
      if (allFailed(s)) all++;
      else if (isIncomplete(s)) some++;
    }}
    return {{ version: v, amount: some + all, text: `${{some + all}}`, note: all ? `${{all}} with no result` : "" }};
  }});

  const card = (title, sub, rows) => {{
    const max = Math.max(...rows.map((r) => r.amount), 0);
    const body = rows
      .map((r) => `
        <div class="sum-row">
          <span class="sum-name">${{r.version ? versionIcon(r.version) + r.version : r.name}}</span>
          <span class="sum-bar"><span style="width:${{max ? (100 * r.amount) / max : 0}}%"></span></span>
          <span class="sum-value">${{r.text}}${{r.note ? `<small>${{r.note}}</small>` : ""}}</span>
        </div>`)
      .join("");
    return `<div class="sum-card"><h3>${{title}}</h3><p class="sum-sub">${{sub}}</p>${{body}}</div>`;
  }};

  box.innerHTML =
    card("Best codelength", `networks where a version found the lowest value · ${{compared}} compared`, winRows) +
    card("Median runtime", `over ${{keep.length}} networks`, typical("avg_runtime_s", "s")) +
    card("Median peak RAM", `over ${{keep.length}} networks`, typical("avg_peak_ram_mb", "MB")) +
    card("Incomplete runs", "networks with failed trials", incompleteRows);
}}

// ------------------------------------------------------------------- charts

// Log-axis ticks: only 1, 2 and 5 times a power of ten, written plainly.
function logTick(v) {{
  const mantissa = v / 10 ** Math.floor(Math.log10(v));
  if (![1, 2, 5].some((m) => Math.abs(mantissa - m) < 1e-6)) return "";
  return v >= 1000 ? formatCount(v) : `${{+v.toPrecision(3)}}`;
}}

// Saves the chart as shown (zoom and filters included) on the page
// background, with its title drawn above it.
function exportPng(chart, title) {{
  // Axis titles replaced on the page by dropdowns are drawn for the export.
  const hidden = chart.$exportAxisTitles ? ["x", "y"] : [];
  hidden.forEach((a) => (chart.options.scales[a].title.display = true));
  chart.$beforeExport?.();
  if (hidden.length || chart.$beforeExport) chart.update("none");
  const ratio = chart.currentDevicePixelRatio || window.devicePixelRatio || 1;
  const pad = Math.round(40 * ratio);
  const out = document.createElement("canvas");
  out.width = chart.canvas.width;
  out.height = chart.canvas.height + pad;
  const ctx = out.getContext("2d");
  ctx.fillStyle = cssVar("--surface-2");
  ctx.fillRect(0, 0, out.width, out.height);
  ctx.fillStyle = cssVar("--text-primary");
  ctx.font = `600 ${{Math.round(16 * ratio)}}px system-ui, sans-serif`;
  ctx.textBaseline = "middle";
  ctx.fillText(title, Math.round(12 * ratio), pad / 2);
  ctx.drawImage(chart.canvas, 0, pad);
  hidden.forEach((a) => (chart.options.scales[a].title.display = false));
  chart.$afterExport?.();
  if (hidden.length || chart.$afterExport) chart.update("none");
  const link = document.createElement("a");
  link.download = `${{title.split(" (")[0].trim().toLowerCase().replace(/[^a-z0-9]+/g, "_")}}.png`;
  link.href = out.toDataURL("image/png");
  link.click();
}}

function palette() {{
  return {{
    ink: cssVar("--text-secondary"),
    primary: cssVar("--text-primary"),
    surface: cssVar("--surface-2"),
    border: cssVar("--border"),
  }};
}}

// ------------------------------------------------------------------ tables

// The table under a chart: built only when its "Table" button is pressed,
// removed when closed, and at most one open at a time (by its chart's key, so
// it survives the chart being rebuilt after a filter change). It lists the
// networks in the chart's current (zoomed) view.
let openTableKey = null;
let tableAllColumns = false;
let tableSort = null;  // {{ label, dir: 1 | -1 }}
let tableFocusLabel = null;  // network whose row the next table render scrolls to

function escapeHtml(text) {{
  return String(text).replace(/[&<>"]/g, (c) => ({{ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }})[c]);
}}

function baseColumns() {{
  return [
    {{ label: "Network", get: (r) => r.label }},
    {{ label: "Source", get: (r) => sourceOf(r.label) }},
    {{ label: "Directed", get: (r) => (CHART_DATA.info[r.label].directed ? "yes" : "no") }},
    {{ label: "Nodes", get: (r) => CHART_DATA.info[r.label].nodes }},
    {{ label: "Edges", get: (r) => CHART_DATA.info[r.label].edges }},
  ];
}}

// "All columns": every network property and every benchmark value per version.
function allColumns() {{
  const cols = [
    {{ label: "Density", get: (r) => CHART_DATA.info[r.label].density }},
    {{ label: "Domain", get: (r) => (CHART_DATA.features[r.label] || {{}}).domain || "" }},
  ];
  for (const [col, label] of CHART_DATA.featureColumns || []) {{
    cols.push({{ label, get: (r) => (CHART_DATA.features[r.label] || {{}})[col] }});
  }}
  for (const v of CHART_DATA.versions) {{
    cols.push(
      {{ label: `Avg codelength ${{v}}`, get: (r) => value("avg_codelength", v, r.i) }},
      {{ label: `Min codelength ${{v}}`, get: (r) => CHART_DATA.spread.min[v][r.i] }},
      {{ label: `Std codelength ${{v}}`, get: (r) => CHART_DATA.spread.std[v][r.i] }},
      {{ label: `Avg runtime (s) ${{v}}`, get: (r) => value("avg_runtime_s", v, r.i) }},
      {{ label: `Avg peak RAM (MB) ${{v}}`, get: (r) => value("avg_peak_ram_mb", v, r.i) }},
    );
    for (const [col, label] of CHART_DATA.extraColumns || []) {{
      cols.push({{ label: `${{label}} ${{v}}`, get: (r) => CHART_DATA.extra[col][v][r.i] }});
    }}
  }}
  if (VAR.stats) cols.push(...varColumns());
  return cols;
}}

// Run-to-run variability columns (runs, best/worst codelength, every
// variability quantity), labelled with the version they were measured on.
function varColumns() {{
  const v = VAR.version;
  const stat = (key) => (r) => varStats(r.label)?.[key];
  return [
    {{ label: `Runs ${{v}}`, get: stat("n") }},
    {{ label: `Best codelength of the runs ${{v}}`, get: stat("best") }},
    {{ label: `Worst codelength of the runs ${{v}}`, get: stat("worst") }},
    {{ label: `Top modules min ${{v}}`, get: stat("modmin") }},
    {{ label: `Top modules max ${{v}}`, get: stat("modmax") }},
    ...VAR_QUANTITIES.map(([, label, get]) => ({{
      label: `${{label}} ${{v}}`,
      get: (r) => {{
        const s = varStats(r.label);
        return s ? get(s) : null;
      }},
    }})),
  ];
}}

function cellText(v) {{
  if (v == null || (typeof v === "number" && !Number.isFinite(v))) return "";
  if (typeof v === "number") return Number.isInteger(v) ? String(v) : `${{+v.toPrecision(6)}}`;
  return String(v);
}}

// Rows of the chart's current view and the columns to show, sorted as chosen.
function tableData(chart) {{
  const spec = chart.$table;
  const rows = spec.rows();
  const seen = new Set();
  const columns = [...baseColumns(), ...spec.columns, ...(tableAllColumns ? allColumns() : [])].filter((c) =>
    seen.has(c.label) ? false : seen.add(c.label),
  );
  const col = tableSort && columns.find((c) => c.label === tableSort.label);
  if (col) {{
    const empty = (x) => x == null || x === "" || (typeof x === "number" && !Number.isFinite(x));
    rows.sort((a, b) => {{
      const x = col.get(a);
      const y = col.get(b);
      if (empty(x)) return empty(y) ? 0 : 1;  // empty cells last in both directions
      if (empty(y)) return -1;
      const order = typeof x === "number" && typeof y === "number" ? x - y : String(x).localeCompare(String(y));
      return order * tableSort.dir;
    }});
  }}
  return {{ rows, columns }};
}}

function closeTable() {{
  openTableKey = null;
  document.querySelectorAll(".data-table").forEach((el) => el.remove());
  document.querySelectorAll("[data-table]").forEach((b) => b.setAttribute("aria-pressed", "false"));
}}

// (Re)builds the open table under its chart; ignores every other chart.
// Only the rows in (and just around) the visible part of the scroll area are
// in the page, swapped as you scroll: a full table of all networks with all
// columns would take the browser half a second to lay out on every change.
// Column widths come from all values, so they do not jump while scrolling.
function renderTable(chart) {{
  if (!chart.$table || chart.$table.key !== openTableKey) return;
  const box = chart.canvas.closest(".chart-box");
  document.querySelectorAll(".data-table").forEach((el) => {{
    if (!box.contains(el)) el.remove();
  }});
  let panel = box.querySelector(".data-table");
  const scrollTop = panel?.querySelector(".table-scroll")?.scrollTop || 0;
  if (!panel) {{
    panel = document.createElement("div");
    panel.className = "data-table";
    box.appendChild(panel);
  }}
  box.querySelector("[data-table]").setAttribute("aria-pressed", "true");

  const {{ rows, columns }} = tableData(chart);
  const cells = rows.map((r) => columns.map((c) => c.get(r)));
  const widths = columns.map((c, k) => {{
    let longest = c.label.length + 2;  // room for the sort arrow
    for (const row of cells) longest = Math.max(longest, cellText(row[k]).length);
    return Math.min(Math.max(longest + 2, 6), 42);
  }});
  const zoomed = chart.isZoomedOrPanned?.() ? " · in the zoomed view" : "";
  const head = columns
    .map((c) => {{
      const arrow = tableSort?.label === c.label ? (tableSort.dir > 0 ? " ▲" : " ▼") : "";
      return `<th data-col="${{escapeHtml(c.label)}}" title="Sort by ${{escapeHtml(c.label)}}">${{escapeHtml(c.label)}}${{arrow}}</th>`;
    }})
    .join("");
  panel.innerHTML = `
    <div class="table-bar">
      <span>${{rows.length}} network${{rows.length === 1 ? "" : "s"}}${{zoomed}}</span>
      <label><input type="checkbox" class="table-all" ${{tableAllColumns ? "checked" : ""}} /> All columns</label>
      <button class="table-export">Export CSV</button>
      <button class="table-close">Close</button>
    </div>
    <div class="table-scroll">
      <table style="width:${{widths.reduce((a, b) => a + b, 0)}}ch">
        <colgroup>${{widths.map((w) => `<col style="width:${{w}}ch">`).join("")}}</colgroup>
        <thead><tr>${{head}}</tr></thead>
        <tbody></tbody>
      </table>
    </div>`;

  const scroller = panel.querySelector(".table-scroll");
  const tbody = panel.querySelector("tbody");
  const rowHtml = (n) => {{
    const tds = cells[n]
      .map((v) => {{
        const text = escapeHtml(cellText(v));
        return typeof v === "number" ? `<td class="num">${{text}}</td>` : `<td title="${{text}}">${{text}}</td>`;
      }})
      .join("");
    const label = rows[n].label;
    return `<tr data-label="${{escapeHtml(label)}}"${{label === selectedNetwork ? ' class="selected"' : ""}}>${{tds}}</tr>`;
  }};
  const spacer = (height) => (height > 0 ? `<tr class="spacer" style="height:${{height}}px"><td colspan="${{columns.length}}"></td></tr>` : "");

  // Row height is fixed by CSS; measured once from a real row.
  tbody.innerHTML = rows.length ? rowHtml(0) : "";
  const rowHeight = tbody.firstElementChild?.getBoundingClientRect().height || 28;
  let shown = null;
  const draw = () => {{
    const visible = Math.ceil(scroller.clientHeight / rowHeight) || 12;
    const start = Math.max(0, Math.floor(scroller.scrollTop / rowHeight) - 6);
    const end = Math.min(rows.length, start + visible + 12);
    if (shown && shown[0] === start && shown[1] === end) return;
    shown = [start, end];
    let html = spacer(start * rowHeight);
    for (let n = start; n < end; n++) html += rowHtml(n);
    tbody.innerHTML = html + spacer((rows.length - end) * rowHeight);
  }};
  let top = scrollTop;
  if (tableFocusLabel) {{
    // Centre the requested row (if it is in this chart's view).
    const n = rows.findIndex((r) => r.label === tableFocusLabel);
    if (n !== -1) top = Math.max(0, n * rowHeight - scroller.clientHeight / 2 + rowHeight);
    tableFocusLabel = null;
  }}
  // Full height first: with only the measuring row in place, the browser
  // would clip the scroll position to 0.
  tbody.innerHTML = spacer(rows.length * rowHeight);
  scroller.scrollTop = top;
  draw();
  let pending = false;
  scroller.addEventListener("scroll", () => {{
    if (pending) return;
    pending = true;
    requestAnimationFrame(() => {{
      pending = false;
      draw();
    }});
  }});

  panel.querySelector(".table-all").addEventListener("change", (e) => {{
    tableAllColumns = e.target.checked;
    renderTable(chart);
  }});
  panel.querySelector(".table-close").addEventListener("click", closeTable);
  panel.querySelector(".table-export").addEventListener("click", () => exportTableCsv(chart));
  panel.querySelector("thead").addEventListener("click", (e) => {{
    const th = e.target.closest("th");
    if (!th) return;
    const label = th.dataset.col;
    tableSort = tableSort?.label === label ? {{ label, dir: -tableSort.dir }} : {{ label, dir: 1 }};
    renderTable(chart);
  }});
  tbody.addEventListener("click", (e) => {{
    const tr = e.target.closest("tr[data-label]");
    if (tr) selectNetwork(tr.dataset.label);
  }});
}}

// Downloads exactly the rows and columns the table shows, full precision.
function exportTableCsv(chart) {{
  const {{ rows, columns }} = tableData(chart);
  const quote = (t) => (/[",\\n]/.test(t) ? `"${{t.replace(/"/g, '""')}}"` : t);
  const raw = (v) => (v == null || (typeof v === "number" && !Number.isFinite(v)) ? "" : String(v));
  const lines = [
    columns.map((c) => quote(c.label)).join(","),
    ...rows.map((r) => columns.map((c) => quote(raw(c.get(r)))).join(",")),
  ];
  const link = document.createElement("a");
  link.download = `${{chart.$table.title.split(" (")[0].split(" · ")[0].trim().toLowerCase().replace(/[^a-z0-9]+/g, "_")}}.csv`;
  link.href = URL.createObjectURL(new Blob([lines.join("\\n") + "\\n"], {{ type: "text/csv" }}));
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}}

// Header (title, optional log switch, zoom group, Table, PNG) + canvas for a chart.
function chartFrame(box, title, logSwitch) {{
  box.innerHTML = `
    <div class="chart-head">
      <h2>${{title}}</h2>
      ${{logSwitch == null ? "" : `<label class="log-switch"><input type="checkbox" ${{logSwitch ? "checked" : ""}} /> Log scale</label>`}}
      <div class="zoom-group" role="group" aria-label="Zoom">
        <button data-zoom="in" title="Zoom in">+</button>
        <button data-zoom="out" title="Zoom out">&minus;</button>
        <button data-zoom="reset" title="Back to the full view">Reset</button>
        <span class="zoom-help">
          <button class="zoom-help-btn" aria-label="How to zoom">?</button>
          <span class="zoom-pop" role="tooltip">
            <strong>Zooming</strong>
            <span class="zoom-keys">
              <b>Drag</b><span>zoom into a rectangle</span>
              <b>Ctrl + scroll</b><span>zoom in / out</span>
              <b>Shift + drag</b><span>move the zoomed view</span>
              <b>Two-finger swipe sideways</b><span>move the zoomed view left / right (trackpad)</span>
              <b>Scroll, when zoomed</b><span>move the plot up / down; at the edge of the data the page scrolls again</span>
              <b>+ / &minus;</b><span>zoom in / out a step</span>
              <b>Reset, Esc</b><span>back to the full view (the page scrolls normally again)</span>
              <b>Double-click a point</b><span>show that network's row in the table</span>
            </span>
          </span>
        </span>
      </div>
      <button data-table aria-pressed="false" title="Show the networks of this chart (current zoomed view) as a table">Table</button>
      <button data-export title="Download this chart as PNG">PNG</button>
      <span class="zoom-hint">Zoomed: scrolling moves the plot · Esc or Reset to go back</span>
    </div>
    <div class="canvas-wrap"><canvas></canvas></div>`;
  return box.querySelector("canvas");
}}

// Point colours/sizes shared by every chart. `info(ctx)` returns
// {{label, incomplete}} for the point being drawn.
function pointStyling(info) {{
  const {{ primary, surface }} = palette();
  const faded = (source) => highlightedSource && source !== highlightedSource;
  const state = (ctx) => {{
    const p = info(ctx) || {{ label: "" }};
    const source = sourceOf(p.label || "");
    return {{
      ...p,
      source,
      selected: p.label === selectedNetwork,
      incomplete: checked("mark-incomplete") && p.incomplete,
      dim: p.dim || (!!p.label && !carried(p.label)),
    }};
  }};
  // p.dim (optional): faded too, e.g. outside a map's carried-over selection.
  return {{
    pointRadius: (ctx) => {{
      const p = state(ctx);
      return p.selected ? 7 : p.dim ? 3 : 4;
    }},
    pointHoverRadius: 7,
    pointBackgroundColor: (ctx) => {{
      const p = state(ctx);
      if (p.incomplete) return surface;  // hollow marker = some trials failed
      const color = sourceColor(p.source);
      return p.dim ? withAlpha(color, 0.15) : faded(p.source) ? withAlpha(color, 0.25) : color;
    }},
    pointBorderColor: (ctx) => {{
      const p = state(ctx);
      if (p.selected) return primary;
      if (p.incomplete) return faded(p.source) || p.dim ? withAlpha(sourceColor(p.source), 0.25) : sourceColor(p.source);
      return surface;
    }},
    pointBorderWidth: (ctx) => {{
      const p = state(ctx);
      return p.selected ? 2.5 : p.incomplete ? 2 : 1;
    }},
    pointHoverBorderColor: primary,
  }};
}}

function zoomOptions() {{
  const {{ ink }} = palette();
  return {{
    limits: {{ x: {{ min: "original", max: "original" }}, y: {{ min: "original", max: "original" }} }},
    zoom: {{
      mode: "xy",
      drag: {{ enabled: true, backgroundColor: withAlpha(ink, 0.12), borderColor: ink, borderWidth: 1 }},
      wheel: {{ enabled: true, modifierKey: "ctrl" }},
      onZoomComplete: ({{ chart }}) => zoomChanged(chart),
    }},
    pan: {{ enabled: true, mode: "xy", modifierKey: "shift", onPanComplete: ({{ chart }}) => zoomChanged(chart) }},
  }};
}}

function versionLegend(filter = () => true) {{
  const {{ ink, primary }} = palette();
  return {{
    display: true,
    position: "top",
    title: {{ display: true, text: "Infomap version", font: {{ weight: "bold" }}, color: primary }},
    labels: {{
      usePointStyle: true,
      color: primary,
      filter: (item, data) => filter(data.datasets[item.datasetIndex]),
      generateLabels: (c) =>
        c.data.datasets.map((ds, i) => ({{
          text: ds.label,
          datasetIndex: i,
          hidden: !c.isDatasetVisible(i),
          pointStyle: ds.pointStyle,
          fillStyle: ink,
          strokeStyle: ink,
          lineWidth: 1,
          fontColor: primary,
        }})),
    }},
  }};
}}

// Text with a surface halo so it stays readable over points.
function haloText(ctx, text, px, py, align, color) {{
  ctx.textAlign = align;
  ctx.lineWidth = 4;
  ctx.lineJoin = "round";
  ctx.strokeStyle = palette().surface;
  ctx.strokeText(text, px, py);
  ctx.fillStyle = color;
  ctx.fillText(text, px, py);
}}

// Click selects the nearest network (not after a drag-zoom). Wires the
// zoom, PNG and log controls.
// The chart under the mouse pointer (for Esc), or null.
let hoveredChart = null;

// After any zoom or pan: the chart's table follows, and a zoomed chart is
// framed (it then takes over scrolling, see attachInteractions).
function zoomChanged(chart) {{
  chart.canvas.closest(".chart-box")?.classList.toggle("zoomed", !!chart.isZoomedOrPanned?.());
  renderTable(chart);
}}

function attachInteractions(chart, box, title, labelAt, onLogSwitch) {{
  const canvas = chart.canvas;
  let downAt = null;
  canvas.addEventListener("mousedown", (e) => (downAt = [e.clientX, e.clientY]));
  canvas.addEventListener("click", (e) => {{
    if (downAt && Math.hypot(e.clientX - downAt[0], e.clientY - downAt[1]) > 5) return;
    const label = labelAt(e);
    if (label) selectNetwork(label);
  }});
  // Double-click a point: select it and show its row in this chart's table.
  canvas.addEventListener("dblclick", (e) => {{
    const label = labelAt(e);
    if (!label || !chart.$table) return;
    selectNetwork(label);
    if (openTableKey !== chart.$table.key) tableSort = null;
    openTableKey = chart.$table.key;
    tableFocusLabel = label;
    renderTable(chart);
    box.querySelector(".data-table")?.scrollIntoView({{ block: "nearest", behavior: "smooth" }});
  }});
  // Esc resets the zoomed chart under the pointer (see the keydown handler).
  canvas.addEventListener("mouseenter", () => (hoveredChart = chart));
  canvas.addEventListener("mouseleave", () => hoveredChart === chart && (hoveredChart = null));
  // Scrolling over a chart:
  // - Ctrl + wheel (also a trackpad pinch) zooms (zoom plugin);
  // - sideways (two-finger swipe, or Shift + mouse wheel) moves the zoomed
  //   view left/right, and never navigates the browser back;
  // - up/down moves the plot only while it is zoomed (in y); once the view
  //   reaches the edge of the data, or when not zoomed, the page scrolls.
  //   The dumbbell's rows scroll in their own panel instead.
  let wheelPending = false;
  const afterWheel = () => {{
    if (wheelPending) return;
    wheelPending = true;
    requestAnimationFrame(() => {{
      wheelPending = false;
      zoomChanged(chart);
    }});
  }};
  canvas.addEventListener(
    "wheel",
    (e) => {{
      if (e.ctrlKey) return;
      const scale = e.deltaMode === 1 ? 16 : 1;  // lines -> pixels
      if (Math.abs(e.deltaX) > Math.abs(e.deltaY)) {{
        e.preventDefault();
        chart.pan({{ x: -e.deltaX * scale }}, undefined, "none");
        afterWheel();
        return;
      }}
      if (chart.$noVerticalPan || !chart.isZoomedOrPanned?.()) return;
      const y = chart.scales.y;
      const before = [y.min, y.max];
      chart.pan({{ y: -e.deltaY * scale }}, undefined, "none");
      const after = [chart.scales.y.min, chart.scales.y.max];
      if (before[0] === after[0] && before[1] === after[1]) return;  // at the edge: page scrolls
      e.preventDefault();
      afterWheel();
    }},
    {{ passive: false }},
  );
  box.querySelector('[data-zoom="in"]').addEventListener("click", () => {{
    chart.zoom(1.5);
    zoomChanged(chart);
  }});
  box.querySelector('[data-zoom="out"]').addEventListener("click", () => {{
    chart.zoom(1 / 1.5);
    zoomChanged(chart);
  }});
  box.querySelector('[data-zoom="reset"]').addEventListener("click", () => {{
    chart.resetZoom();
    zoomChanged(chart);
  }});
  box.querySelector("[data-table]").addEventListener("click", () => {{
    if (openTableKey === chart.$table?.key) return closeTable();
    openTableKey = chart.$table?.key ?? null;
    tableSort = null;
    renderTable(chart);
  }});
  box.querySelector("[data-export]").addEventListener("click", () => exportPng(chart, title));
  box.querySelector(".log-switch input")?.addEventListener("change", (e) => {{
    charts.splice(charts.indexOf(chart), 1);
    chart.destroy();
    onLogSwitch(e.target.checked);
  }});
  charts.push(chart);
  renderTable(chart);  // the open table follows its chart through rebuilds
}}

// One chart with the networks along the x-axis (same order, grouping and
// zoom behaviour everywhere). spec:
//   title, versions        series to draw
//   get(version, i)        y value for network index i (null = no point)
//   log / logSwitch        log y-axis; logSwitch(on) rebuilds when toggled
//   refLine                y value of a reference line (0 or 1), optional
//   tick(v), tip(v, i, y)  axis tick and tooltip text
//   checkVersions(v)       versions whose trial status marks this point
// Optional, for charts whose series are not versions (e.g. one per run):
//   points: true           markers only, no lines between networks
//   legend: false          no version legend
//   incomplete(v, i)       marks the point hollow (instead of checkVersions)
//   yScale, logOn          own y-axis config and state of the log switch
//   underlay(chart)        drawn below the points (e.g. range bars)
//   tooltipLabel(item), tooltipFilter(item, n)   tooltip lines
//   marks(i)               y of a short horizontal mark per network (e.g. a
//                          median), drawn on top of the points
function buildNetworkChart(box, spec, keep) {{
  const labels = keep.map(([label]) => label);
  const {{ ink, primary, border }} = palette();
  const canvas = chartFrame(box, spec.title, spec.logSwitch ? (spec.logOn ?? spec.log) : null);

  const groups = [];
  labels.forEach((label, index) => {{
    const name = groupOf(label);
    if (name === null) return;
    const last = groups[groups.length - 1];
    if (last && last.name === name) last.end = index;
    else groups.push({{ name, start: index, end: index }});
  }});

  const styling = pointStyling((ctx) => {{
    const version = spec.versions[ctx.datasetIndex];
    const i = keep[ctx.dataIndex]?.[1];
    return {{
      label: labels[ctx.dataIndex],
      incomplete: spec.incomplete
        ? spec.incomplete(version, i)
        : spec.checkVersions(version).some((v) => isIncomplete(statusOf(v, i))),
    }};
  }});

  const datasets = spec.versions.map((version) => ({{
    label: version,
    data: keep.map(([, i]) => {{
      const y = spec.get(version, i);
      return spec.log && !(y > 0) ? null : y;
    }}),
    showLine: !spec.points,
    spanGaps: true,
    fill: false,
    borderColor: withAlpha(ink, 0.45),
    borderWidth: 1.5,
    borderDash: versionStyle(version).dash,
    pointStyle: versionStyle(version).point,
    ...styling,
  }}));

  // Overlay: × for missing results, group dividers and names, the reference
  // line and the selected network's marker line.
  const overlay = {{
    id: "overlay",
    beforeDatasetsDraw(chart) {{
      if (!spec.underlay) return;
      const {{ ctx, chartArea: area }} = chart;
      ctx.save();
      ctx.beginPath();
      ctx.rect(area.left, area.top, area.right - area.left, area.bottom - area.top);
      ctx.clip();
      spec.underlay(chart);
      ctx.restore();
    }},
    afterDatasetsDraw(chart) {{
      const {{ ctx, chartArea: area, scales: {{ x, y }} }} = chart;
      const edge = (index) => (x.getPixelForValue(index - 1) + x.getPixelForValue(index)) / 2;
      const inView = (px) => px >= area.left - 1 && px <= area.right + 1;
      ctx.save();
      ctx.beginPath();
      ctx.rect(area.left, area.top, area.right - area.left, area.bottom - area.top);
      ctx.clip();

      if (spec.marks) {{
        // Short horizontal dash per network, with a surface halo so it stays
        // visible on top of the points; as wide as the network spacing allows.
        const spacing = Math.abs(x.getPixelForValue(1) - x.getPixelForValue(0)) || 12;
        const half = Math.max(3, Math.min(8, spacing * 0.6));
        ctx.lineCap = "round";
        keep.forEach(([, i], index) => {{
          const v = spec.marks(i);
          const px = x.getPixelForValue(index);
          if (v == null || !inView(px)) return;
          const py = y.getPixelForValue(v);
          for (const [color, width] of [[palette().surface, 5], [primary, 2.5]]) {{
            ctx.strokeStyle = color;
            ctx.lineWidth = width;
            ctx.beginPath();
            ctx.moveTo(px - half, py);
            ctx.lineTo(px + half, py);
            ctx.stroke();
          }}
        }});
      }}

      if (spec.refLine != null) {{
        const py = y.getPixelForValue(spec.refLine);
        ctx.strokeStyle = primary;
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(area.left, py);
        ctx.lineTo(area.right, py);
        ctx.stroke();
      }}

      if (checked("mark-incomplete")) {{
        ctx.strokeStyle = primary;
        ctx.lineWidth = 1.5;
        keep.forEach(([, i], index) => {{
          const px = x.getPixelForValue(index);
          if (!inView(px)) return;
          const failed = spec.versions.some((v) => spec.checkVersions(v).some((w) => allFailed(statusOf(w, i))));
          if (!failed) return;
          const py = area.bottom - 6;
          ctx.beginPath();
          ctx.moveTo(px - 4, py - 4);
          ctx.lineTo(px + 4, py + 4);
          ctx.moveTo(px + 4, py - 4);
          ctx.lineTo(px - 4, py + 4);
          ctx.stroke();
        }});
      }}

      ctx.strokeStyle = ink;
      ctx.lineWidth = 1;
      ctx.setLineDash([4, 4]);
      for (const group of groups.slice(1)) {{
        const px = edge(group.start);
        ctx.beginPath();
        ctx.moveTo(px, area.top);
        ctx.lineTo(px, area.bottom);
        ctx.stroke();
      }}
      ctx.setLineDash([]);

      ctx.font = "600 12px system-ui, sans-serif";
      ctx.textBaseline = "top";
      for (const group of groups) {{
        const left = Math.max(group.start === 0 ? area.left : edge(group.start), area.left);
        const right = Math.min(group.end === labels.length - 1 ? area.right : edge(group.end + 1), area.right);
        if (right - left < ctx.measureText(group.name).width + 12) continue;
        haloText(ctx, group.name, (left + right) / 2, area.top + 4, "center", ink);
      }}

      const sel = labels.indexOf(selectedNetwork);
      if (sel !== -1) {{
        const px = x.getPixelForValue(sel);
        if (inView(px)) {{
          ctx.strokeStyle = primary;
          ctx.lineWidth = 1.5;
          ctx.beginPath();
          ctx.moveTo(px, area.top);
          ctx.lineTo(px, area.bottom);
          ctx.stroke();
          const right = px > (area.left + area.right) / 2;
          haloText(ctx, selectedNetwork, px + (right ? -6 : 6), area.top + 22, right ? "right" : "left", primary);
        }}
      }}
      ctx.restore();
    }},
  }};

  const yScale = spec.yScale ? {{ grid: {{ color: border }}, ...spec.yScale }} : spec.log
    ? {{ type: "logarithmic", grid: {{ color: border }}, ticks: {{ color: ink, callback: spec.tick || logTick, autoSkip: false }} }}
    : {{ beginAtZero: spec.refLine == null, grid: {{ color: border }}, ticks: {{ color: ink, callback: spec.tick }} }};
  if (spec.refLine != null) Object.assign(yScale, {{ suggestedMin: spec.refLine, suggestedMax: spec.refLine }});

  const chart = new Chart(canvas, {{
    type: "line",
    data: {{ labels, datasets }},
    plugins: [overlay],
    options: {{
      responsive: true,
      maintainAspectRatio: false,
      animation: false,
      interaction: {{ mode: "index", intersect: false }},
      plugins: {{
        legend: spec.legend === false ? {{ display: false }} : versionLegend(),
        tooltip: {{
          usePointStyle: true,
          filter: spec.tooltipFilter,
          callbacks: {{
            title: (items) => (items.length ? labels[items[0].dataIndex] : ""),
            afterTitle: (items) => {{
              if (!items.length) return "";
              const info = CHART_DATA.info[labels[items[0].dataIndex]] || {{}};
              return `${{info.nodes ?? "?"}} nodes · ${{info.edges ?? "?"}} edges`;
            }},
            label: spec.tooltipLabel || ((item) => `Infomap ${{item.dataset.label}}: ${{spec.tip(item.dataset.label, keep[item.dataIndex][1], item.raw)}}`),
            labelColor: (item) => ({{
              borderColor: palette().surface,
              backgroundColor: sourceColor(sourceOf(labels[item.dataIndex] || "")),
            }}),
            footer: (items) => {{
              if (!items.length) return "";
              const i = keep[items[0].dataIndex][1];
              const shown = new Set(spec.versions.flatMap((v) => spec.checkVersions(v)));
              return CHART_DATA.versions
                .filter((v) => shown.has(v))
                .map((v) => [v, statusOf(v, i)])
                .filter(([, s]) => isIncomplete(s))
                .map(([v, s]) => `⚠ Infomap ${{v}}: ${{s.ok}}/${{s.req}} trials${{s.err ? " — " + s.err.slice(0, 80) : ""}}`);
            }},
          }},
        }},
        zoom: zoomOptions(),
      }},
      scales: {{
        x: {{
          offset: true,
          ticks: {{ display: false }},
          grid: {{ display: false }},
          title: {{ display: true, text: `Networks (${{labels.length}}) — hover a point for its name`, color: ink }},
        }},
        y: yScale,
      }},
    }},
  }});

  const labelAt = (e) => {{
    const hit = chart.getElementsAtEventForMode(e, "index", {{ intersect: false }}, false);
    return hit.length ? labels[hit[0].index] : null;
  }};
  chart.$table = {{
    key: spec.key || spec.title,
    title: spec.title,
    columns:
      spec.tableColumns ||
      spec.versions.map((v) => ({{ label: `${{spec.title.split(" (")[0]}} ${{v}}`, get: (r) => spec.get(v, r.i) }})),
    // Networks with at least one visible point: inside the zoomed x-range
    // (network positions) and the zoomed y-range, for a shown version.
    rows: () => {{
      const {{ x, y }} = chart.scales;
      const lo = Math.max(0, Math.ceil(x.min));
      const hi = Math.min(keep.length - 1, Math.floor(x.max));
      const out = [];
      for (let n = lo; n <= hi; n++) {{
        const visible = chart.data.datasets.some((ds, k) => {{
          const v = ds.data[n];
          return chart.isDatasetVisible(k) && v != null && v >= y.min && v <= y.max;
        }});
        if (visible) out.push({{ label: keep[n][0], i: keep[n][1] }});
      }}
      return out;
    }},
  }};
  attachInteractions(chart, box, spec.title, labelAt, (on) => spec.logSwitch(on));
}}

// Network size (log) against a metric (log): one point per network and
// version, plus a median trend line per version.
function buildScalingChart(box, metric, title, keep) {{
  const axis = document.getElementById("scale-axis").value;
  const {{ ink, primary, border }} = palette();
  const canvas = chartFrame(box, title, null);
  const versions = CHART_DATA.versions;

  const points = (version) =>
    keep
      .map(([label, i]) => ({{ x: CHART_DATA.info[label][axis], y: value(metric, version, i), label, i }}))
      .filter((p) => p.x > 0 && p.y > 0);

  const trend = medianTrend;

  const styling = pointStyling((ctx) => {{
    const p = ctx.raw;
    if (!p || p.label == null) return null;
    const version = versions[ctx.datasetIndex];
    return {{ label: p.label, incomplete: isIncomplete(statusOf(version, p.i)) }};
  }});

  const pointSets = versions.map((version) => ({{
    label: version,
    data: points(version),
    pointStyle: versionStyle(version).point,
    showLine: false,
    ...styling,
  }}));
  const trendSets = versions.map((version) => ({{
    label: `${{version}} trend`,
    trendOf: version,
    data: trend(pointSets[versions.indexOf(version)].data),
    type: "line",
    showLine: true,
    pointRadius: 0,
    pointHoverRadius: 4,
    pointBackgroundColor: primary,
    pointBorderColor: primary,
    borderColor: primary,
    borderWidth: 2,
    borderDash: versionStyle(version).dash,
  }}));

  const chart = new Chart(canvas, {{
    type: "scatter",
    data: {{ datasets: [...pointSets, ...trendSets] }},
    options: {{
      responsive: true,
      maintainAspectRatio: false,
      animation: false,
      interaction: {{ mode: "nearest", intersect: false }},
      plugins: {{
        legend: {{
          ...versionLegend((ds) => !ds.trendOf),
          labels: {{
            ...versionLegend().labels,
            filter: (item, data) => item.trendItem || !data.datasets[item.datasetIndex]?.trendOf,
            generateLabels: (c) => [
              ...versionLegend().labels.generateLabels(c),
              {{
                text: "median trend (line style = version)",
                trendItem: true,
                pointStyle: "line",
                strokeStyle: primary,
                fillStyle: primary,
                lineWidth: 2,
                fontColor: primary,
                hidden: c.data.datasets.every((ds, i) => !ds.trendOf || !c.isDatasetVisible(i)),
              }},
            ],
          }},
          // A version's points and its trend line are shown/hidden together;
          // the trend entry shows/hides every trend line.
          onClick: (e, item, legend) => {{
            const c = legend.chart;
            if (item.trendItem) {{
              c.data.datasets.forEach((ds, i) => {{
                if (ds.trendOf) c.setDatasetVisibility(i, item.hidden);
              }});
              c.update();
              return;
            }}
            const version = c.data.datasets[item.datasetIndex].label;
            const visible = c.isDatasetVisible(item.datasetIndex);
            c.data.datasets.forEach((ds, i) => {{
              if (ds.label === version || ds.trendOf === version) c.setDatasetVisibility(i, !visible);
            }});
            c.update();
          }},
        }},
        tooltip: {{
          usePointStyle: true,
          callbacks: {{
            title: (items) => {{
              if (!items.length) return "";
              const trendOf = items[0].dataset.trendOf;
              return trendOf ? `Median trend — Infomap ${{trendOf}}` : items[0].raw.label;
            }},
            label: (item) =>
              item.dataset.trendOf
                ? `${{formatValue(item.raw.y)}} ${{UNITS[metric]}} at ~${{formatCount(item.raw.x)}} ${{axis}} (median of ${{item.raw.n}} networks)`
                : `Infomap ${{item.dataset.label}}: ${{formatValue(item.raw.y)}} ${{UNITS[metric]}} · ${{formatCount(item.raw.x)}} ${{axis}}`,
            labelColor: (item) =>
              item.dataset.trendOf
                ? {{ borderColor: palette().primary, backgroundColor: palette().primary }}
                : {{ borderColor: palette().surface, backgroundColor: sourceColor(sourceOf(item.raw.label)) }},
            labelPointStyle: (item) =>
              item.dataset.trendOf ? {{ pointStyle: "line", rotation: 0 }} : {{ pointStyle: item.dataset.pointStyle, rotation: 0 }},
          }},
        }},
        zoom: zoomOptions(),
      }},
      scales: {{
        x: {{
          type: "logarithmic",
          grid: {{ color: border }},
          ticks: {{ color: ink, callback: logTick, autoSkip: false }},
          title: {{ display: true, text: `Number of ${{axis}} (log)`, color: ink }},
        }},
        y: {{
          type: "logarithmic",
          grid: {{ color: border }},
          ticks: {{ color: ink, callback: logTick, autoSkip: false }},
          title: {{ display: true, text: `${{UNITS[metric]}} (log)`, color: ink }},
        }},
      }},
    }},
  }});

  const labelAt = (e) => {{
    const hit = chart
      .getElementsAtEventForMode(e, "nearest", {{ intersect: false }}, false)
      .filter((h) => !chart.data.datasets[h.datasetIndex].trendOf);
    return hit.length ? chart.data.datasets[hit[0].datasetIndex].data[hit[0].index].label : null;
  }};
  chart.$table = {{
    key: `scale:${{metric}}`,
    title,
    columns: versions.map((v) => ({{ label: `${{title.split(" vs")[0]}} ${{v}} (${{UNITS[metric]}})`, get: (r) => value(metric, v, r.i) }})),
    rows: () => {{
      const {{ x, y }} = chart.scales;
      const shown = new Set();
      chart.data.datasets.forEach((ds, k) => {{
        if (ds.trendOf || !chart.isDatasetVisible(k)) return;
        for (const p of ds.data) if (p.x >= x.min && p.x <= x.max && p.y >= y.min && p.y <= y.max) shown.add(p.label);
      }});
      return keep.filter(([label]) => shown.has(label)).map(([label, i]) => ({{ label, i }}));
    }},
  }};
  attachInteractions(chart, box, title, labelAt, null);
}}

// ---------------------------------------------------------- property help

// "?" next to a property selector: hover, focus or tap shows how the selected
// network property is computed (CHART_DATA.propHelp). Hidden for quantities
// that are not network properties.
function propHelpKey(axisKey) {{
  const m = /^(?:net|feat):(.+)$/.exec(axisKey || "");
  const key = m ? m[1] : axisKey;
  return key && (CHART_DATA.propHelp || {{}})[key] ? key : null;
}}

function setPropHelp(button, key) {{
  const help = key && CHART_DATA.propHelp[key];
  button.hidden = !help;
  button.dataset.help = help ? key : "";
  if (help) button.setAttribute("aria-label", `How ${{help.title}} is computed`);
}}

function propHelpButton(key) {{
  const button = document.createElement("button");
  button.type = "button";
  button.className = "prop-help";
  button.textContent = "?";
  setPropHelp(button, key);
  return button;
}}

const propTip = (() => {{
  const tip = document.createElement("div");
  tip.className = "prop-tip";
  tip.setAttribute("role", "tooltip");
  tip.hidden = true;
  (document.querySelector(".viz-root") || document.body).appendChild(tip);
  let pinned = null;

  function show(button) {{
    const help = CHART_DATA.propHelp[button.dataset.help];
    if (!help) return;
    tip.replaceChildren();
    const title = document.createElement("b");
    title.textContent = help.title;
    tip.appendChild(title);
    if (help.formula) {{
      const pre = document.createElement("pre");
      pre.textContent = help.formula;
      tip.appendChild(pre);
    }}
    for (const line of help.lines || []) {{
      const p = document.createElement("p");
      p.textContent = line;
      tip.appendChild(p);
    }}
    tip.hidden = false;
    // Below the "?", kept inside the window; above it when there is no room.
    const r = button.getBoundingClientRect();
    const w = tip.offsetWidth;
    const h = tip.offsetHeight;
    const left = Math.min(Math.max(8, r.left + r.width / 2 - w / 2), window.innerWidth - w - 8);
    const below = r.bottom + 6;
    const top = below + h > window.innerHeight - 8 && r.top - h - 6 > 8 ? r.top - h - 6 : below;
    tip.style.left = `${{left}}px`;
    tip.style.top = `${{top}}px`;
  }}

  function hide() {{
    tip.hidden = true;
  }}

  function unpin() {{
    pinned?.classList.remove("pinned");
    pinned = null;
    hide();
  }}

  const helpOf = (e) => e.target.closest?.(".prop-help");
  document.addEventListener("mouseover", (e) => {{
    const b = helpOf(e);
    if (b && !pinned) show(b);
  }});
  document.addEventListener("mouseout", (e) => {{
    const b = helpOf(e);
    if (b && !pinned && !b.contains(e.relatedTarget)) hide();
  }});
  document.addEventListener("focusin", (e) => {{
    const b = helpOf(e);
    if (b && !pinned) show(b);
  }});
  document.addEventListener("focusout", (e) => {{
    if (helpOf(e) && !pinned) hide();
  }});
  // Tap / click pins the explanation open (touch screens have no hover);
  // clicking it again, elsewhere, Esc or scrolling closes it.
  document.addEventListener("click", (e) => {{
    const b = helpOf(e);
    if (!b) {{
      if (pinned) unpin();
      return;
    }}
    e.preventDefault();
    if (pinned === b) {{
      unpin();
      return;
    }}
    pinned?.classList.remove("pinned");
    pinned = b;
    b.classList.add("pinned");
    show(b);
  }});
  document.addEventListener("keydown", (e) => {{
    if (e.key === "Escape" && !tip.hidden) unpin();
  }});
  window.addEventListener("scroll", unpin, {{ passive: true, capture: true }});
  return {{ hide: unpin }};
}})();

// The size switches (Scaling, Runtime and memory noise): static "?" buttons.
for (const button of document.querySelectorAll(".prop-help[data-for]")) {{
  const select = document.getElementById(button.dataset.for);
  if (!select) continue;
  const update = () => setPropHelp(button, propHelpKey(select.value));
  update();
  select.addEventListener("change", update);
}}

// ---------------------------------------------------------- who wins where

// 2D map: each network placed by two chosen properties and coloured by which
// of versions A and B found the lower codelength (orange = A, violet = B,
// grey = identical codelength).
// xscale / yscale: "linear", "log", "symlog", or null for the quantity's default.
const winState = {{ a: null, b: null, basis: "min", x: "net:edges", xscale: null, y: "net:density", yscale: null, split: "none" }};

// Every quantity that can go on an axis: [key, group, label, get(label, i)].
function axisOptions() {{
  const opts = [
    ["net:nodes", "Network", "Nodes", (l) => CHART_DATA.info[l].nodes],
    ["net:edges", "Network", "Edges", (l) => CHART_DATA.info[l].edges],
    ["net:density", "Network", "Density", (l) => CHART_DATA.info[l].density],
  ];
  for (const [col, label] of CHART_DATA.featureColumns || []) {{
    opts.push([`feat:${{col}}`, "Network properties", label, (l) => (CHART_DATA.features[l] || {{}})[col]]);
  }}
  if (VAR.stats) {{
    const group = `Run variability — Infomap ${{VAR.version}}`;
    for (const [key, label, get] of VAR_QUANTITIES) {{
      opts.push([`var:${{key}}`, group, label, (l) => {{
        const s = varStats(l);
        return s ? get(s) : null;
      }}]);
    }}
  }}
  opts.push(["diff:rel", "A vs B", "Relative codelength difference (%)", (l, i) => winValues(i)?.rel]);
  opts.push(["diff:abs", "A vs B", "Codelength difference A − B (bits)", (l, i) => winValues(i)?.diff]);
  for (const v of CHART_DATA.versions) {{
    const group = `Infomap ${{v}}`;
    opts.push([`ver:min:${{v}}`, group, `Min codelength — ${{v}}`, (l, i) => CHART_DATA.spread.min[v][i]]);
    opts.push([`ver:avg:${{v}}`, group, `Avg codelength — ${{v}}`, (l, i) => value("avg_codelength", v, i)]);
    opts.push([`ver:time:${{v}}`, group, `Avg runtime (s) — ${{v}}`, (l, i) => value("avg_runtime_s", v, i)]);
    for (const [col, label] of CHART_DATA.extraColumns || []) {{
      opts.push([`ver:${{col}}:${{v}}`, group, `${{label}} — ${{v}}`, (l, i) => CHART_DATA.extra[col][v][i]]);
    }}
  }}
  return opts;
}}

function axisOption(key) {{
  return axisOptions().find(([k]) => k === key) || axisOptions()[0];
}}

// Codelengths of A and B on network i and how they compare, or null.
function winValues(i) {{
  const {{ a: A, b: B, basis }} = winState;
  if (!A || !B || A === B) return null;
  const pick = (v) => (basis === "min" ? CHART_DATA.spread.min[v][i] : value("avg_codelength", v, i));
  const a = pick(A);
  const b = pick(B);
  if (a == null || b == null) return null;
  const diff = a - b;  // > 0: B found a lower (better) codelength
  // Tie only for identical codelengths (up to rounding), as in the summary.
  return {{ a, b, diff, rel: a ? (100 * diff) / a : 0, neutral: Math.abs(diff) < TIE_TOLERANCE }};
}}

// Dropdown of every axis quantity, grouped, with *current* selected.
function axisSelectHtml(current) {{
  const groups = new Map();
  for (const [key, group, label] of axisOptions()) {{
    if (!groups.has(group)) groups.set(group, []);
    groups.get(group).push(`<option value="${{key}}" ${{key === current ? "selected" : ""}}>${{label}}</option>`);
  }}
  return `<select class="axis-select">${{[...groups].map(([g, o]) => `<optgroup label="${{g}}">${{o.join("")}}</optgroup>`).join("")}}</select>`;
}}

function renderWinControls() {{
  const box = document.getElementById("winmap-controls");
  const versions = CHART_DATA.versions;
  if (versions.length < 2) {{
    box.innerHTML = '<p class="empty">Only one Infomap version in the data — nothing to compare.</p>';
    return;
  }}
  winState.a ??= versions[0];
  winState.b ??= versions[versions.length - 1];

  const versionSelect = (id, current) =>
    `<select id="${{id}}">${{versions.map((v) => `<option value="${{v}}" ${{v === current ? "selected" : ""}}>Infomap ${{v}}</option>`).join("")}}</select>`;
  const hasDomains = Object.values(CHART_DATA.features || {{}}).some((f) => f.domain);
  box.innerHTML = `
    <label>A ${{versionSelect("win-a", winState.a)}}</label>
    <span class="win-vs">vs</span>
    <label>B ${{versionSelect("win-b", winState.b)}}</label>
    <label>Better by
      <select id="win-basis">
        <option value="min" ${{winState.basis === "min" ? "selected" : ""}}>min codelength (best of the trials)</option>
        <option value="avg" ${{winState.basis === "avg" ? "selected" : ""}}>avg codelength (typical run)</option>
      </select></label>
    <label>Split by
      <select id="win-split">
        <option value="none" ${{winState.split === "none" ? "selected" : ""}}>none (one map)</option>
        <option value="directed" ${{winState.split === "directed" ? "selected" : ""}}>directed / undirected</option>
        <option value="domain" ${{winState.split === "domain" ? "selected" : ""}} ${{hasDomains ? "" : "disabled"}}>domain${{hasDomains ? "" : " (needs --features)"}}</option>
      </select></label>`;

  const bind = (id, key, prop = "value") =>
    document.getElementById(id).addEventListener("change", (e) => {{
      winState[key] = e.target[prop];
      renderWinMap();
    }});
  bind("win-a", "a");
  bind("win-b", "b");
  bind("win-basis", "basis");
  bind("win-split", "split");
}}

// Axis scales of the map: "linear", "log", or "symlog" -- a symmetric log
// scale that is linear within ±c of zero and logarithmic beyond, keeping the
// sign, so zero and negative values can be drawn on a log-like axis.
function symlog(v, c) {{
  return Math.sign(v) * Math.log10(1 + Math.abs(v) / c);
}}

function symexp(t, c) {{
  return Math.sign(t) * c * (10 ** Math.abs(t) - 1);
}}

// Width of the linear part: the power of ten at about the 5th percentile of
// the non-zero magnitudes, so nearly all values fall in the log part.
function symlogConstant(values) {{
  const mags = values.map(Math.abs).filter((v) => v > 0).sort((a, b) => a - b);
  if (!mags.length) return 1;
  return 10 ** Math.floor(Math.log10(mags[Math.floor(0.05 * (mags.length - 1))]));
}}

// Default scale for a quantity: log for skewed positive values, symlog for
// skewed values that include zero or negatives, linear otherwise. Skewed:
// the largest magnitude is over 20 times the median non-zero magnitude.
function defaultScale(values) {{
  const mags = values.map(Math.abs).filter((v) => v > 0).sort((a, b) => a - b);
  if (mags.length < 2) return "linear";
  if (mags[mags.length - 1] / mags[Math.floor((mags.length - 1) / 2)] <= 20) return "linear";
  return values.every((v) => v > 0) ? "log" : "symlog";
}}

// Tick positions for a symlog axis between the (transformed) bounds: 0 and
// ±c·10^k, with 2 and 5 multiples added when that gives too few ticks.
function symlogTicks(minT, maxT, c) {{
  const top = Math.max(Math.abs(symexp(minT, c)), Math.abs(symexp(maxT, c)));
  const make = (mults) => {{
    const out = [0];
    for (let p = c; p <= top * 1.0001; p *= 10) {{
      for (const m of mults) {{
        if (p * m <= top * 1.0001) out.push(p * m, -p * m);
      }}
    }}
    return out.filter((v) => {{
      const t = symlog(v, c);
      return t >= minT - 1e-9 && t <= maxT + 1e-9;
    }}).sort((a, b) => a - b);
  }};
  const ticks = make([1]);
  return ticks.length >= 4 ? ticks : make([1, 2, 5]);
}}

function tickLabel(v) {{
  if (Math.abs(v) < 1e-12) return "0";
  const sign = v < 0 ? "−" : "";
  return Math.abs(v) >= 1000 ? sign + formatCount(Math.abs(v)) : sign + `${{+Math.abs(v).toPrecision(2)}}`;
}}

// The axis control that triggered a redraw ({{grid, axis, which, map}}); focus
// goes back to it afterwards, so arrow keys keep stepping through its list.
let winFocus = null;

function rememberWinFocus(el, axis, which) {{
  const grid = el.closest(".chart-grid");
  const boxes = [...grid.querySelectorAll(".chart-box")];
  winFocus = {{ grid: grid.id, axis, which, map: Math.max(0, boxes.indexOf(el.closest(".chart-box"))) }};
}}

function restoreWinFocus() {{
  if (!winFocus) return;
  const {{ grid, axis, which, map }} = winFocus;
  winFocus = null;
  const controls = document.querySelectorAll(`#${{grid}} .axis-ctl-${{axis}}`);
  const ctl = controls[Math.min(map, controls.length - 1)];
  ctl?.querySelectorAll("select")[which === "scale" ? 1 : 0]?.focus({{ preventScroll: true }});
}}

// Map points from rows {{rx, ry, ...}}: the scale per axis (the state's choice,
// or the default for the quantity), the plotted x/y, and the axis ranges.
// state: {{xscale, yscale}}; a plain log axis leaves out values <= 0.
function placePoints(rows, state, xLabel, yLabel) {{
  const axisSetup = (key, label, values) => {{
    const scale = state[key + "scale"] || defaultScale(values);
    return {{ key, label, scale, c: scale === "symlog" ? symlogConstant(values) : null }};
  }};
  const ax = axisSetup("x", xLabel, rows.map((r) => r.rx));
  const ay = axisSetup("y", yLabel, rows.map((r) => r.ry));
  const place = (v, a) => (a.scale === "symlog" ? symlog(v, a.c) : v);

  const points = [];
  let hidden = 0;
  for (const r of rows) {{
    if ((ax.scale === "log" && !(r.rx > 0)) || (ay.scale === "log" && !(r.ry > 0))) {{
      hidden++;
      continue;
    }}
    points.push({{ ...r, x: place(r.rx, ax), y: place(r.ry, ay) }});
  }}
  if (!points.length) {{
    // Every network has a value <= 0 on a log axis: switch that axis to
    // symlog rather than showing an empty map without its axis controls.
    if (ax.scale === "log") state.xscale = "symlog";
    if (ay.scale === "log") state.yscale = "symlog";
    return placePoints(rows, state, xLabel, yLabel);
  }}

  const range = (values, a) => {{
    const lo = Math.min(...values);
    const hi = Math.max(...values);
    if (a.scale === "log") return [lo / 1.25, hi * 1.25];
    const pad = (hi - lo) * 0.04 || Math.abs(hi) * 0.1 || 1;
    // Quantities that cannot be negative do not get an axis below zero.
    return [lo >= 0 ? Math.max(0, lo - pad) : lo - pad, hi + pad];
  }};
  ax.range = range(points.map((p) => p.x), ax);
  ay.range = range(points.map((p) => p.y), ay);
  return {{ ax, ay, points, hidden }};
}}

// A linear axis over symlog-transformed values, with ticks at round real
// values (0, ±c, ±10c, ...) labelled with those real values.
function symlogAxis(c) {{
  return {{
    type: "linear",
    afterBuildTicks: (scale) => {{
      scale.ticks = symlogTicks(scale.min, scale.max, c).map((v) => ({{ value: symlog(v, c) }}));
    }},
    ticks: {{ color: palette().ink, autoSkip: false, callback: (t) => tickLabel(symexp(t, c)) }},
  }};
}}

// Chart.js axis for a map axis from placePoints.
function mapAxis(a) {{
  const {{ ink, border }} = palette();
  const [min, max] = a.range;
  const base = {{
    grid: {{ color: border }},
    // Off on screen, where the axis dropdowns name the axes; exportPng draws it.
    title: {{ display: false, text: `${{a.label}}${{a.scale === "linear" ? "" : ` (${{a.scale}})`}}`, color: ink }},
  }};
  if (a.scale === "log") {{
    return {{ ...base, type: "logarithmic", min, max, ticks: {{ color: ink, callback: logTick, autoSkip: false }} }};
  }}
  if (a.scale === "symlog") return {{ ...base, ...symlogAxis(a.c), min, max }};
  // Same range in every map of a split; linear axes may round it outwards
  // to clean tick values (identical rounding, so the maps still match).
  return {{
    ...base,
    type: "linear",
    suggestedMin: min,
    suggestedMax: max,
    // Plain numbers with a decimal point (not the browser's locale format).
    ticks: {{ color: ink, callback: (v) => `${{+(+v).toPrecision(3)}}` }},
  }};
}}

// Carry-over of a zoomed view: when an axis (or its scale) of a map changes,
// or another panel is chosen under "Show", while a chart is zoomed in, the
// networks in its view become the highlighted set (carry, a Set of labels).
// It is shared by every panel: highlighted networks keep their colour and are
// drawn on top, the others fade. Zooming in again and carrying narrows the
// set to the networks in both. "Show only these" (carryOnly) turns it into a
// filter instead. Esc or "Clear" ends it.
let carry = null;
let carryOnly = false;

// Adds the networks in view of the zoomed charts among *list* to the carry
// (intersecting with an existing one). True when the carry changed.
function carryFromCharts(list) {{
  const zoomed = list.filter((c) => c.$table && c.isZoomedOrPanned?.());
  if (!zoomed.length) return false;
  const inView = new Set();
  for (const c of zoomed) for (const r of c.$table.rows()) inView.add(r.label);
  if (!inView.size) return false;
  const narrowed = carry ? new Set([...inView].filter((l) => carry.has(l))) : inView;
  carry = narrowed.size ? narrowed : inView;
  return true;
}}

// The zoomed charts in the same grid as *chart* (e.g. the maps of a split).
function carryFromZoom(chart) {{
  const grid = chart.canvas.closest(".chart-grid");
  return carryFromCharts(charts.filter((c) => grid?.contains(c.canvas)));
}}

function carried(label) {{
  return !carry || carry.has(label);
}}

// Highlighted networks drawn last, on top of the faded ones.
function carriedLast(points) {{
  if (carry) points.sort((p, q) => carried(p.label) - carried(q.label));
}}

// The bar under "Show" while a carry-over is active.
function renderCarryBar() {{
  const bar = document.getElementById("carry-bar");
  if (!bar) return;
  bar.hidden = !carry;
  if (!carry) return bar.replaceChildren();
  const matching = orderedDatasets().length;
  bar.innerHTML = `<span><b>${{carry.size}}</b> network${{carry.size === 1 ? "" : "s"}} from a zoomed view ${{
    carryOnly ? "shown" : "highlighted"
  }} on every panel${{carryOnly && matching < carry.size ? ` (${{matching}} of them match the other filters)` : ""}}</span>
    <label><input type="checkbox" ${{carryOnly ? "checked" : ""}} /> Show only these</label>
    <button type="button">Clear</button><span>or press Esc</span>`;
  bar.querySelector("input").addEventListener("change", (e) => {{
    carryOnly = e.target.checked;
    applyFilter();
  }});
  bar.querySelector("button").addEventListener("click", clearCarry);
}}

// Esc / Clear: ends the carry-over; true if there was one.
function clearCarry() {{
  if (!carry) return false;
  carry = null;
  carryOnly = false;
  applyFilter();
  return true;
}}

// Keeps the axis dropdowns aligned with the plot area when the chart resizes:
// Y just above the y-axis, X centred under the plot.
const placeAxisControls = {{
  id: "placeAxisControls",
  afterLayout(c) {{
    const wrap = c.canvas.parentElement;
    const y = wrap.previousElementSibling;
    const x = wrap.nextElementSibling;
    if (y?.classList.contains("axis-ctl-y")) y.style.marginLeft = `${{Math.max(0, c.chartArea.left - 40)}}px`;
    if (x?.classList.contains("axis-ctl-x")) {{
      x.style.paddingLeft = `${{c.chartArea.left}}px`;
      x.style.paddingRight = `${{c.width - c.chartArea.right}}px`;
    }}
  }},
}};

// Axis dropdowns of a map, outside the canvas so they never cover its
// tooltip: Y above the plot, X below it, each with its scale. A change is
// stored in *state* ({{x, xscale, y, yscale}}) and redraws via rerender().
function addAxisControls(chart, ax, ay, state, rerender) {{
  chart.$exportAxisTitles = true;
  const wrap = chart.canvas.parentElement;
  for (const [a, cls] of [[ax, "axis-ctl-x"], [ay, "axis-ctl-y"]]) {{
    const ctl = document.createElement("span");
    ctl.className = `axis-ctl ${{cls}}`;
    const scaleOptions = ["linear", "log", "symlog"]
      .map((s) => `<option value="${{s}}" ${{s === a.scale ? "selected" : ""}}>${{s}}</option>`)
      .join("");
    ctl.innerHTML = `${{axisSelectHtml(state[a.key])}}<select class="axis-scale">${{scaleOptions}}</select>`;
    const [quantity, scale] = ctl.querySelectorAll("select");
    quantity.after(propHelpButton(propHelpKey(state[a.key])));
    quantity.setAttribute("aria-label", `${{a.key.toUpperCase()}} axis`);
    scale.setAttribute("aria-label", `${{a.key.toUpperCase()}} axis scale`);
    quantity.addEventListener("change", (e) => {{
      const changed = carryFromZoom(chart);
      state[a.key] = e.target.value;
      state[a.key + "scale"] = null;  // the new quantity starts on its default scale
      rememberWinFocus(e.target, a.key, "quantity");
      changed ? applyFilter() : rerender();
    }});
    scale.addEventListener("change", (e) => {{
      const changed = carryFromZoom(chart);
      state[a.key + "scale"] = e.target.value;
      rememberWinFocus(e.target, a.key, "scale");
      changed ? applyFilter() : rerender();
    }});
    if (a.key === "y") wrap.before(ctl);
    else wrap.after(ctl);
  }}
  placeAxisControls.afterLayout(chart);
}}

// Note under a map on how its symlog axes are drawn ("" if none).
function symlogNote(axes) {{
  return axes
    .filter((a) => a.scale === "symlog")
    .map((a) => `${{a.key.toUpperCase()}} symlog: linear within ±${{tickLabel(a.c)}} of zero, logarithmic beyond`)
    .join("; ");
}}

// Rebuilds only the 2D map(s) (their controls changed); the other charts stay.
function renderWinMap() {{
  const container = document.getElementById("winmap-charts");
  for (const c of [...charts]) {{
    if (container.contains(c.canvas)) {{
      charts.splice(charts.indexOf(c), 1);
      c.destroy();
    }}
  }}
  container.innerHTML = "";
  const keep = orderedDatasets();
  if (!keep.length || CHART_DATA.versions.length < 2) return;
  if (winState.a === winState.b) {{
    container.innerHTML = '<p class="empty">Choose two different versions for A and B.</p>';
    return;
  }}

  const [, , xLabel, getX] = axisOption(winState.x);
  const [, , yLabel, getY] = axisOption(winState.y);
  const rows = [];
  let missing = 0;  // no value for an axis (e.g. assortativity of a regular graph)
  for (const [label, i] of keep) {{
    const w = winValues(i);
    const x = getX(label, i);
    const y = getY(label, i);
    if (!w) continue;
    if (x == null || y == null || !Number.isFinite(+x) || !Number.isFinite(+y)) {{
      missing++;
      continue;
    }}
    rows.push({{ rx: +x, ry: +y, label, i, ...w }});
  }}
  if (!rows.length) {{
    container.innerHTML = '<p class="empty">No network has values for both axes.</p>';
    return;
  }}

  // Ranges are shared by every map of a split, so they compare directly.
  const {{ ax, ay, points, hidden }} = placePoints(rows, winState, xLabel, yLabel);
  const shared = {{ ax, ay, hidden, total: points.length }};
  carriedLast(points);

  const groups = winGroups(points);
  for (const [name, test] of groups) {{
    const subset = points.filter(test);
    if (subset.length) buildWinMap(addBox(container, groups.length === 1), subset, shared, name);
  }}
  // One explanation for all maps, below them, so the maps stay the same size.
  const symNote = symlogNote([ax, ay]);
  const note = document.createElement("p");
  note.className = "win-note win-note-shared";
  note.innerHTML = `Better = lower ${{winState.basis}} codelength: orange = Infomap ${{winState.a}} better,
    violet = Infomap ${{winState.b}} better, grey = identical codelength (difference below ${{TIE_TOLERANCE}} bits).
    The size of each difference is in the tooltip.${{groups.length > 1 ? " Every map uses the same axes." : ""}}
    ${{symNote ? symNote + "." : ""}}
    ${{shared.total}} networks shown${{hidden ? `; ${{hidden}} left out (value ≤ 0 on a log axis — choose symlog to show them)` : ""}}${{missing ? `; ${{missing}} without a value for ${{missing === 1 ? "this" : "these"}} ${{[...new Set([ax.label, ay.label])].length > 1 ? "axes" : "axis"}}` : ""}}.`;
  container.appendChild(note);
  restoreWinFocus();
}}

// The maps for "Split by": [title or null, membership test], largest group first.
function winGroups(points) {{
  if (winState.split === "directed") {{
    return [
      ["Directed", (p) => CHART_DATA.info[p.label].directed],
      ["Undirected", (p) => !CHART_DATA.info[p.label].directed],
    ];
  }}
  if (winState.split === "domain") {{
    const domainOf = (p) => (CHART_DATA.features[p.label] || {{}}).domain || "unknown";
    const sizes = new Map();
    for (const p of points) sizes.set(domainOf(p), (sizes.get(domainOf(p)) || 0) + 1);
    return [...sizes.keys()]
      .sort((a, b) => sizes.get(b) - sizes.get(a) || a.localeCompare(b))
      .map((name) => [name, (p) => domainOf(p) === name]);
  }}
  return [[null, () => true]];
}}

function buildWinMap(box, points, shared, group) {{
  const {{ ink, primary, surface, border }} = palette();
  const {{ a: A, b: B }} = winState;
  const {{ ax, ay }} = shared;
  const title = group ? `${{group}} (${{points.length}})` : `Who wins where: Infomap ${{A}} vs ${{B}}`;
  const canvas = chartFrame(box, title, null);

  const colA = cssVar("--win-a");
  const colB = cssVar("--win-b");
  const colTie = cssVar("--win-tie");
  const colorOf = (p) => (p.neutral ? colTie : p.rel > 0 ? colB : colA);
  const counts = {{
    a: points.filter((p) => !p.neutral && p.rel < 0).length,
    b: points.filter((p) => !p.neutral && p.rel > 0).length,
    tie: points.filter((p) => p.neutral).length,
  }};

  const faded = (p) =>
    (highlightedSource && sourceOf(p.label) !== highlightedSource) || !carried(p.label);
  const chart = new Chart(canvas, {{
    type: "scatter",
    data: {{
      datasets: [{{
        label: "networks",
        data: points,
        pointRadius: (ctx) => (ctx.raw?.label === selectedNetwork ? 8 : ctx.raw && !carried(ctx.raw.label) ? 3.5 : 5),
        pointHoverRadius: 8,
        pointBackgroundColor: (ctx) => (ctx.raw ? withAlpha(colorOf(ctx.raw), faded(ctx.raw) ? 0.15 : 0.8) : colTie),
        pointBorderColor: (ctx) => (ctx.raw?.label === selectedNetwork ? primary : withAlpha(surface, 0.9)),
        pointBorderWidth: (ctx) => (ctx.raw?.label === selectedNetwork ? 2.5 : 0.75),
      }}],
    }},
    plugins: [placeAxisControls],
    options: {{
      responsive: true,
      maintainAspectRatio: false,
      animation: false,
      interaction: {{ mode: "nearest", intersect: false }},
      plugins: {{
        legend: {{ display: false }},
        tooltip: {{
          callbacks: {{
            title: (items) => (items.length ? items[0].raw.label : ""),
            afterTitle: (items) => {{
              if (!items.length) return "";
              const d = (CHART_DATA.features[items[0].raw.label] || {{}}).domain;
              const dir = CHART_DATA.info[items[0].raw.label].directed ? "directed" : "undirected";
              return d ? `${{dir}} · domain: ${{d}}` : dir;
            }},
            label: (item) => {{
              const p = item.raw;
              const verdict = p.neutral ? "tie (identical codelength)" : `Infomap ${{p.rel > 0 ? B : A}} better`;
              return [
                `Infomap ${{A}}: ${{formatValue(p.a)}} bits · Infomap ${{B}}: ${{formatValue(p.b)}} bits`,
                `A − B: ${{formatDiff(p.diff)}} bits (${{p.rel >= 0 ? "+" : "−"}}${{Math.abs(p.rel).toFixed(2)}}%) → ${{verdict}}`,
                `${{ax.label}}: ${{formatValue(p.rx)}} · ${{ay.label}}: ${{formatValue(p.ry)}}`,
              ];
            }},
            labelColor: (item) => ({{ borderColor: surface, backgroundColor: colorOf(item.raw) }}),
          }},
        }},
        zoom: zoomOptions(),
      }},
      scales: {{ x: mapAxis(ax), y: mapAxis(ay) }},
    }},
  }});

  // Every map of a split shares the axes, so a change redraws all of them.
  addAxisControls(chart, ax, ay, winState, renderWinMap);

  // Legend: the three categories with this map's counts (the explanation is
  // shared, below all maps).
  const legend = document.createElement("div");
  legend.className = "win-legend";
  const item = (color, text, n) =>
    `<span class="win-item"><span class="win-swatch" style="background:${{color}}"></span><b>${{text}}</b> · ${{n}}</span>`;
  legend.innerHTML =
    item(colA, `${{A}} better`, counts.a) + item(colTie, "tie", counts.tie) + item(colB, `${{B}} better`, counts.b);
  box.appendChild(legend);

  const labelAt = (e) => {{
    const hit = chart.getElementsAtEventForMode(e, "nearest", {{ intersect: false }}, false);
    return hit.length ? chart.data.datasets[0].data[hit[0].index].label : null;
  }};
  chart.$table = {{
    key: `win:${{group || "all"}}`,
    title,
    columns: [
      {{ label: `${{winState.basis}} codelength ${{A}}`, get: (r) => r.p.a }},
      {{ label: `${{winState.basis}} codelength ${{B}}`, get: (r) => r.p.b }},
      {{ label: "A − B (bits)", get: (r) => r.p.diff }},
      {{ label: "A − B (%)", get: (r) => r.p.rel }},
      {{ label: "Result", get: (r) => (r.p.neutral ? "tie" : `${{r.p.rel > 0 ? B : A}} better`) }},
      {{ label: ax.label, get: (r) => r.p.rx }},
      {{ label: ay.label, get: (r) => r.p.ry }},
    ],
    rows: () => {{
      const {{ x, y }} = chart.scales;
      return points
        .filter((p) => p.x >= x.min && p.x <= x.max && p.y >= y.min && p.y <= y.max)
        .map((p) => ({{ label: p.label, i: p.i, p }}));
    }},
  }};
  attachInteractions(chart, box, title, labelAt, null);
}}

// Median y in half-decade bins of x, for bins with at least 3 networks.
function medianTrend(pts) {{
  const bins = new Map();
  for (const p of pts) {{
    const b = Math.floor(Math.log10(p.x) * 2);
    if (!bins.has(b)) bins.set(b, []);
    bins.get(b).push(p);
  }}
  return [...bins.entries()]
    .sort((a, b) => a[0] - b[0])
    .filter(([, list]) => list.length >= 3)
    .map(([, list]) => ({{ x: 10 ** median(list.map((p) => Math.log10(p.x))), y: median(list.map((p) => p.y)), n: list.length }}));
}}

// Destroys the charts inside *container* and empties it (the other charts stay).
function clearCharts(container) {{
  for (const c of [...charts]) {{
    if (container.contains(c.canvas)) {{
      charts.splice(charts.indexOf(c), 1);
      c.destroy();
    }}
  }}
  container.innerHTML = "";
}}

// Spearman rank correlation of two equally long lists (ties get mean ranks).
function spearman(xs, ys) {{
  const ranks = (v) => {{
    const order = v.map((x, k) => [x, k]).sort((a, b) => a[0] - b[0]);
    const r = new Array(v.length);
    for (let s = 0; s < order.length; ) {{
      let e = s;
      while (e + 1 < order.length && order[e + 1][0] === order[s][0]) e++;
      for (let k = s; k <= e; k++) r[order[k][1]] = (s + e) / 2;
      s = e + 1;
    }}
    return r;
  }};
  const rx = ranks(xs);
  const ry = ranks(ys);
  const n = xs.length;
  const mx = rx.reduce((a, b) => a + b, 0) / n;
  const my = ry.reduce((a, b) => a + b, 0) / n;
  let sxy = 0, sxx = 0, syy = 0;
  for (let k = 0; k < n; k++) {{
    sxy += (rx[k] - mx) * (ry[k] - my);
    sxx += (rx[k] - mx) ** 2;
    syy += (ry[k] - my) ** 2;
  }}
  return sxx && syy ? sxy / Math.sqrt(sxx * syy) : null;
}}

// ------------------------------------------------- run-to-run variability

// Log/symlog switch of the two per-run charts.
const runLog = {{ cl: false, mod: true }};

// Networks with runs, in the order chosen in the section header: as in the
// panel, or by codelength spread inside the panel's groups.
// Hit-rate filter of the run-to-run page: true if the network passes it.
// Hits = runs that reached the network's best codelength. An empty or
// invalid number leaves the filter off.
function passesHitFilter(label) {{
  const mode = document.getElementById("runs-hit-mode")?.value || "any";
  const x = Number(document.getElementById("runs-hit")?.value.trim());
  if (mode === "any" || !Number.isInteger(x) || x < 0) return true;
  const s = varStats(label);
  const hits = Math.round(s.best_share * s.n);
  return mode === "min" ? hits >= x : mode === "max" ? hits <= x : hits === x;
}}

function runsKeep(keep) {{
  const rows = keep.filter(([label]) => varStats(label) && passesHitFilter(label));
  const order = document.getElementById("runs-order").value;
  if (order === "panel") return rows;
  const dir = order.endsWith("asc") ? 1 : -1;
  const key = order.startsWith("ami") ? "ami_mean" : "spread";
  return rows
    .map((r, n) => ({{ r, n, s: varStats(r[0])[key], g: groupRank(r[0]) }}))
    .sort((a, b) => {{
      if (a.g !== b.g) return a.g - b.g;
      if (a.s == null) return b.s == null ? a.n - b.n : 1;  // no value: last
      if (b.s == null) return -1;
      return dir * (a.s - b.s) || a.n - b.n;
    }})
    .map(({{ r }}) => r);
}}

// Vertical bar from the lowest to the highest run of each network in view.
// Per network charts: a thin segment joining the versions of each network,
// from its lowest to its highest visible point (the networks themselves are
// not connected: they have no order that a line between them could mean).
function versionSegments(chart) {{
  const {{ ctx, chartArea: area, scales: {{ x, y }} }} = chart;
  ctx.lineWidth = 2;
  ctx.lineCap = "round";
  ctx.strokeStyle = withAlpha(palette().ink, 0.55);
  chart.data.labels.forEach((label, n) => {{
    const px = x.getPixelForValue(n);
    if (px < area.left - 4 || px > area.right + 4) return;
    const values = chart.data.datasets
      .filter((ds, k) => chart.isDatasetVisible(k))
      .map((ds) => ds.data[n])
      .filter((v) => v != null);
    if (values.length < 2) return;
    const lo = Math.min(...values);
    const hi = Math.max(...values);
    if (hi === lo) return;
    ctx.beginPath();
    ctx.moveTo(px, y.getPixelForValue(lo));
    ctx.lineTo(px, y.getPixelForValue(hi));
    ctx.stroke();
  }});
}}

function runRangeBars(chart) {{
  const {{ ctx, chartArea: area, scales: {{ x, y }} }} = chart;
  ctx.lineWidth = 4;
  ctx.lineCap = "round";
  chart.data.labels.forEach((label, n) => {{
    const px = x.getPixelForValue(n);
    if (px < area.left - 4 || px > area.right + 4) return;
    const values = chart.data.datasets
      .filter((ds, k) => chart.isDatasetVisible(k))
      .map((ds) => ds.data[n])
      .filter((v) => v != null);
    if (values.length < 2) return;
    const lo = Math.min(...values);
    const hi = Math.max(...values);
    if (hi === lo) return;
    const source = sourceOf(label);
    const faded = (highlightedSource && source !== highlightedSource) || !carried(label);
    ctx.strokeStyle = withAlpha(sourceColor(source), faded ? 0.1 : 0.35);
    ctx.beginPath();
    ctx.moveTo(px, y.getPixelForValue(lo));
    ctx.lineTo(px, y.getPixelForValue(hi));
    ctx.stroke();
  }});
}}

// "Run-to-run variability": every run of every network as a dot, the
// network's range as a bar behind them.
function renderRunCharts(keep) {{
  const container = document.getElementById("runs-charts");
  const rows = runsKeep(keep);
  if (!rows.length) {{
    container.innerHTML = '<p class="empty">No network with per-run results matches the current filters.</p>';
    return;
  }}
  const runs = Array.from({{ length: VAR.expected }}, (_, k) => String(k + 1));
  const runsOf = (i) => VAR.runs[CHART_DATA.datasets[i]];
  const statsOf = (i) => varStats(CHART_DATA.datasets[i]);
  const common = {{
    versions: runs,
    points: true,
    legend: false,
    checkVersions: () => [],
    incomplete: (run, i) => varIncomplete(CHART_DATA.datasets[i]),
    underlay: runRangeBars,
    // One tooltip block per network, not one line per run.
    tooltipFilter: (item, n) => n === 0,
  }};
  const runsLine = (s) =>
    `${{s.n}} run${{s.n === 1 ? "" : "s"}}${{s.n < VAR.expected ? ` of ${{VAR.expected}} so far` : ""}}${{s.failed ? ` · ${{s.failed}} failed` : ""}}`;

  // Codelength as % above the network's best run: 0 = best; symlog by
  // default, since many runs hit exactly the best value.
  const pct = (i, k) => {{
    const r = runsOf(i);
    const s = statsOf(i);
    const v = r?.cl[k];
    return v == null || !(s.best > 0) ? null : (100 * (v - s.best)) / s.best;
  }};
  const allPct = rows.flatMap(([, i]) => runsOf(i).cl.map((_, k) => pct(i, k))).filter((v) => v != null);
  // Medians of a network's runs (of 10 runs: the mean of the 5th and 6th).
  const medianCl = (i) => median(runsOf(i)?.cl || []);
  const medianPct = (i) => {{
    const m = medianCl(i);
    const s = statsOf(i);
    return m == null || !(s.best > 0) ? null : (100 * (m - s.best)) / s.best;
  }};
  const medianMod = (i) => median(runsOf(i)?.mod || []);
  const c = symlogConstant(allPct);
  const clBox = addBox(container, true);
  const buildCl = () =>
    buildNetworkChart(clBox, {{
      ...common,
      key: "runs:cl",
      title: "Codelength of each run (% above the network's best run)",
      get: (run, i) => {{
        const v = pct(i, +run - 1);
        return v == null ? null : runLog.cl ? symlog(v, c) : v;
      }},
      marks: (i) => {{
        if (!checked("runs-median")) return null;
        const v = medianPct(i);
        return v == null ? null : runLog.cl ? symlog(v, c) : v;
      }},
      logOn: runLog.cl,
      logSwitch: (on) => {{
        runLog.cl = on;
        buildCl();
      }},
      yScale: runLog.cl
        ? {{ ...symlogAxis(c), beginAtZero: true }}
        : {{ beginAtZero: true, ticks: {{ color: palette().ink, callback: (v) => `${{+(+v).toPrecision(3)}}` }} }},
      tooltipLabel: (item) => {{
        const s = statsOf(rows[item.dataIndex][1]);
        const share = Math.round(s.best_share * s.n);
        return [
          runsLine(s),
          `best ${{formatValue(s.best)}} bits · worst ${{formatValue(s.worst)}} bits (+${{(s.spread ?? 0).toFixed(3)}}%)`,
          `median ${{formatValue(medianCl(rows[item.dataIndex][1]))}} bits (+${{(medianPct(rows[item.dataIndex][1]) ?? 0).toFixed(3)}}%)`,
          `${{s.distinct}} different codelength${{s.distinct === 1 ? "" : "s"}} · best reached in ${{share}} of ${{s.n}} runs`,
        ];
      }},
      tableColumns: [
        {{ label: `Runs ${{VAR.version}}`, get: (r) => varStats(r.label)?.n }},
        {{ label: "Best codelength (bits)", get: (r) => varStats(r.label)?.best }},
        {{ label: "Median codelength (bits)", get: (r) => medianCl(r.i) }},
        {{ label: "Worst codelength (bits)", get: (r) => varStats(r.label)?.worst }},
        {{ label: "Spread (%)", get: (r) => varStats(r.label)?.spread }},
        {{ label: "Different codelengths", get: (r) => varStats(r.label)?.distinct }},
        {{ label: "Share of runs at the best", get: (r) => varStats(r.label)?.best_share }},
      ],
    }}, rows);
  buildCl();

  const modBox = addBox(container, true);
  const buildMod = () =>
    buildNetworkChart(modBox, {{
      ...common,
      key: "runs:mod",
      title: "Top modules found in each run",
      get: (run, i) => runsOf(i)?.mod[+run - 1] ?? null,
      marks: (i) => (checked("runs-median") ? medianMod(i) : null),
      log: runLog.mod,
      logSwitch: (on) => {{
        runLog.mod = on;
        buildMod();
      }},
      tooltipLabel: (item) => {{
        const s = statsOf(rows[item.dataIndex][1]);
        return [
          runsLine(s),
          s.modmin === s.modmax
            ? `${{s.modmin}} top modules in every run`
            : `${{s.modmin}}–${{s.modmax}} top modules (${{s.modcount}} different counts) · median ${{formatValue(medianMod(rows[item.dataIndex][1]))}}`,
        ];
      }},
      tableColumns: [
        {{ label: `Runs ${{VAR.version}}`, get: (r) => varStats(r.label)?.n }},
        {{ label: "Top modules min", get: (r) => varStats(r.label)?.modmin }},
        {{ label: "Top modules median", get: (r) => medianMod(r.i) }},
        {{ label: "Top modules max", get: (r) => varStats(r.label)?.modmax }},
        {{ label: "Different top-module counts", get: (r) => varStats(r.label)?.modcount }},
      ],
    }}, rows);
  buildMod();

  // Partition similarity: each run's AMI to the network's best run (the
  // best run itself is 1), only with --ami.
  if (VAR.hasAmi) {{
    const amiBox = addBox(container, true);
    const amiOf = (i, k) => runsOf(i)?.ami?.[k] ?? null;
    const medianAmi = (i) => median((runsOf(i)?.ami || []).filter((v, k) => !(v === 1 && k === bestRun(i))));
    const bestRun = (i) => {{
      const cl = runsOf(i)?.cl || [];
      let b = -1;
      cl.forEach((v, k) => {{
        if (v != null && (b < 0 || v < cl[b])) b = k;
      }});
      return b;
    }};
    buildNetworkChart(amiBox, {{
      ...common,
      key: "runs:ami",
      title: "Partition similarity: AMI of each run to the network's best run",
      get: (run, i) => amiOf(i, +run - 1),
      marks: (i) => (checked("runs-median") ? medianAmi(i) : null),
      yScale: {{ min: 0, max: 1, ticks: {{ color: palette().ink, callback: (v) => `${{+(+v).toPrecision(3)}}` }} }},
      tooltipLabel: (item) => {{
        const s = statsOf(rows[item.dataIndex][1]);
        if (s.ami_mean == null) return [runsLine(s), "no saved partitions"];
        return [
          runsLine(s),
          `${{s.partitions}} different partition${{s.partitions === 1 ? "" : "s"}} among the runs`,
          `AMI to the best run: mean ${{formatValue(s.ami_to_best)}} · lowest ${{formatValue(s.ami_to_best_min)}}`,
          `AMI between all pairs of runs: mean ${{formatValue(s.ami_mean)}} · lowest ${{formatValue(s.ami_min)}}`,
        ];
      }},
      tableColumns: [
        {{ label: `Runs ${{VAR.version}}`, get: (r) => varStats(r.label)?.n }},
        {{ label: "Different partitions", get: (r) => varStats(r.label)?.partitions }},
        {{ label: "Mean AMI to the best run", get: (r) => varStats(r.label)?.ami_to_best }},
        {{ label: "Lowest AMI to the best run", get: (r) => varStats(r.label)?.ami_to_best_min }},
        {{ label: "Mean pairwise AMI", get: (r) => varStats(r.label)?.ami_mean }},
        {{ label: "Median pairwise AMI", get: (r) => varStats(r.label)?.ami_median }},
        {{ label: "Lowest pairwise AMI", get: (r) => varStats(r.label)?.ami_min }},
        {{ label: "Spread (%)", get: (r) => varStats(r.label)?.spread }},
      ],
    }}, rows);
  }}
  renderLandscape(container, rows);

  const note = document.createElement("p");
  note.className = "win-note win-note-shared";
  note.innerHTML = `Each dot is one run of Infomap ${{VAR.version}} (different seed); the bar spans the lowest to the
    highest run, and the short horizontal dash marks the median of the runs. Hollow dots: fewer than ${{VAR.expected}} runs so far (with “Mark incomplete runs”).
    ${{VAR.hasAmi ? `Partition similarity: adjusted mutual information (AMI, 1 = the same partition, around 0 = no more alike than chance) between
    the runs' top-level modules; the best run (lowest codelength) is 1 by definition, and its median dash leaves it out. Two runs that both put every node in one
    module count as identical (1); one such run against any other partition gives 0. Finer levels of the hierarchy are not compared. ` : ""}}
    ${{runLog.cl ? `Codelength axis symlog: linear within ±${{tickLabel(c)}} % of zero, logarithmic beyond. ` : ""}}
    ${{rows.length}} networks shown.`;
  container.appendChild(note);
}}

// ------------------------------------------------- solution landscape map

// Sequential blue ramp (references/palette.md, steps 100-700): light = few
// networks. In dark mode it runs the other way, so near-empty cells recede
// toward the dark surface.
const LANDSCAPE_RAMP = ["#cde2fb", "#b7d3f6", "#9ec5f4", "#86b6ef", "#6da7ec", "#5598e7", "#3987e5", "#2a78d6",
  "#256abf", "#1c5cab", "#184f95", "#104281", "#0d366b"];
const LANDSCAPE_BINS = 8;  // S in 0.1-wide bins from 0.1 to 0.9
let landscapeCell = null;  // {{ k, b }} of the double-clicked cell (b = null: "all equal")
let landscapeObserver = null;

// Hit rate and S of a network's runs: k = runs at the best codelength,
// S = (mean − best) ÷ (worst − best), the runs' mean position between best
// (0) and worst (1); null when all runs are equal.
function landscapeOf(label) {{
  const runs = VAR.runs[label];
  const s = varStats(label);
  if (!runs || !s) return null;
  const cl = runs.cl.filter((x) => x != null);
  const k = Math.round(s.best_share * cl.length);
  const col = Math.min(10, Math.max(1, Math.round((10 * k) / cl.length)));
  if (s.worst === s.best) return {{ k: 10, col: 10, S: null, b: null }};
  const mean = cl.reduce((a, b) => a + b, 0) / cl.length;
  const S = (mean - s.best) / (s.worst - s.best);
  const b = Math.min(LANDSCAPE_BINS - 1, Math.max(0, Math.floor((S - 0.1) * 10 + 1e-9)));
  return {{ k, col, S, b }};
}}

// Heatmap: hit rate (columns) against S (rows), counting the networks in
// each cell. Double-click a cell to list its networks in the table.
function renderLandscape(container, rows) {{
  const box = addBox(container, true);
  const title = "Solution landscape: runs reaching the best vs where the runs sit";
  const canvas = chartFrame(box, title, null);
  box.querySelector(".zoom-group").remove();
  const wrap = canvas.parentElement;
  wrap.style.height = "380px";

  const cells = new Map();  // "col:b" -> labels
  const info = new Map();
  for (const [label] of rows) {{
    const l = landscapeOf(label);
    if (!l) continue;
    info.set(label, l);
    const key = `${{l.col}}:${{l.b}}`;
    if (!cells.has(key)) cells.set(key, []);
    cells.get(key).push(label);
  }}
  const max = Math.max(1, ...[...cells.values()].map((v) => v.length));
  const dark = document.documentElement.getAttribute("data-theme") === "dark" ||
    (document.documentElement.getAttribute("data-theme") !== "light" && matchMedia("(prefers-color-scheme: dark)").matches);
  const fill = (n) => {{
    const t = Math.sqrt(n / max);  // square root: small counts stay visible
    const step = Math.round(t * (LANDSCAPE_RAMP.length - 1));
    return LANDSCAPE_RAMP[dark ? LANDSCAPE_RAMP.length - 1 - step : step];
  }};
  const textOn = (hex) => {{
    const [r, g, b] = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255);
    return 0.2126 * r + 0.7152 * g + 0.0722 * b > 0.45 ? "#0b0b0b" : "#ffffff";
  }};
  // Cells that cannot occur: with k hits, S is at most (10 − k) ÷ 10.
  const possible = (col, b) => 0.1 + 0.1 * b <= (10 - col) / 10 + 1e-9;
  const binText = (b) => `${{(0.1 + 0.1 * b).toFixed(1)}}–${{(0.2 + 0.1 * b).toFixed(1)}}`;

  const M = {{ left: 92, right: 16, top: 14, bottom: 58 }};
  let geo = null;
  const draw = () => {{
    const {{ ink, primary, border, surface }} = palette();
    const w = wrap.clientWidth;
    const h = wrap.clientHeight;
    if (!w) return;  // hidden section
    const dpr = window.devicePixelRatio || 1;
    canvas.width = Math.round(w * dpr);
    canvas.height = Math.round(h * dpr);
    canvas.style.width = `${{w}}px`;
    canvas.style.height = `${{h}}px`;
    const g = canvas.getContext("2d");
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.clearRect(0, 0, w, h);
    const cw = (w - M.left - M.right) / 10;
    const ch = (h - M.top - M.bottom) / LANDSCAPE_BINS;
    geo = {{ cw, ch }};
    const font = Chart.defaults.font.family;
    g.textAlign = "center";
    g.textBaseline = "middle";

    const cell = (col, b) => {{
      // b = null: the merged "all runs equal" cell spanning the whole column
      const x = M.left + (col - 1) * cw;
      const y = b == null ? M.top : M.top + (LANDSCAPE_BINS - 1 - b) * ch;
      return [x + 1, y + 1, cw - 2, (b == null ? LANDSCAPE_BINS * ch : ch) - 2];
    }};
    const paint = (col, b) => {{
      const [x, y, cwi, chi] = cell(col, b);
      const list = cells.get(`${{col}}:${{b}}`) || [];
      if (b != null && !possible(col, b)) {{
        // Cannot occur: hatched, so it does not read as "no networks".
        g.save();
        g.beginPath();
        g.rect(x, y, cwi, chi);
        g.clip();
        g.strokeStyle = withAlpha(ink, 0.28);
        g.lineWidth = 1;
        for (let d = -chi; d < cwi; d += 7) {{
          g.beginPath();
          g.moveTo(x + d, y + chi);
          g.lineTo(x + d + chi, y);
          g.stroke();
        }}
        g.restore();
        return;
      }}
      g.fillStyle = list.length ? fill(list.length) : withAlpha(border, 0.12);
      g.fillRect(x, y, cwi, chi);
      if (list.length) {{
        g.fillStyle = textOn(fill(list.length));
        g.font = `600 13px ${{font}}`;
        g.fillText(String(list.length), x + cwi / 2, y + chi / 2 - (b == null ? 9 : 0));
        if (b == null) {{
          g.font = `12px ${{font}}`;
          g.fillText("all runs equal", x + cwi / 2, y + chi / 2 + 9);
        }}
      }}
      if (landscapeCell && landscapeCell.col === col && landscapeCell.b === b) {{
        g.strokeStyle = primary;
        g.lineWidth = 2.5;
        g.strokeRect(x + 1, y + 1, cwi - 2, chi - 2);
      }}
    }};
    for (let col = 1; col <= 9; col++) for (let b = 0; b < LANDSCAPE_BINS; b++) paint(col, b);
    paint(10, null);

    // Axes
    g.fillStyle = ink;
    g.font = `12px ${{font}}`;
    for (let col = 1; col <= 10; col++) g.fillText(`${{col}}/10`, M.left + (col - 0.5) * cw, h - M.bottom + 14);
    g.textAlign = "right";
    for (let b = 0; b < LANDSCAPE_BINS; b++) g.fillText(binText(b), M.left - 8, M.top + (LANDSCAPE_BINS - 0.5 - b) * ch);
    g.textAlign = "center";
    g.font = `600 12px ${{font}}`;
    g.fillText("Hit rate: runs reaching the best codelength", M.left + 5 * cw, h - 16);
    g.save();
    g.translate(16, M.top + (LANDSCAPE_BINS * ch) / 2);
    g.rotate(-Math.PI / 2);
    g.fillText("S: runs between best (0) and worst (1)", 0, 0);
    g.restore();
  }};

  // Cell under the pointer: {{ col, b }} (b = null in the "all equal" column).
  const cellAt = (e) => {{
    if (!geo) return null;
    const r = canvas.getBoundingClientRect();
    const x = e.clientX - r.left - M.left;
    const y = e.clientY - r.top - M.top;
    const col = Math.floor(x / geo.cw) + 1;
    const row = Math.floor(y / geo.ch);
    if (col < 1 || col > 10 || row < 0 || row >= LANDSCAPE_BINS) return null;
    if (col === 10) return {{ col, b: null }};
    const b = LANDSCAPE_BINS - 1 - row;
    return possible(col, b) ? {{ col, b }} : null;
  }};
  canvas.addEventListener("mousemove", (e) => {{
    const c = cellAt(e);
    if (!c) {{
      canvas.title = "";
      canvas.style.cursor = "";
      return;
    }}
    const n = (cells.get(`${{c.col}}:${{c.b}}`) || []).length;
    canvas.style.cursor = "pointer";
    canvas.title = c.b == null
      ? `All 10 runs gave the same codelength: ${{n}} network${{n === 1 ? "" : "s"}} · double-click to list them`
      : `Best reached in ${{c.col}}/10 runs, S ${{binText(c.b)}}: ${{n}} network${{n === 1 ? "" : "s"}} · double-click to list them`;
  }});

  // The table under the heatmap: the networks of the chosen cell (or all).
  const fake = {{ canvas, currentDevicePixelRatio: window.devicePixelRatio || 1 }};
  fake.$table = {{
    key: "runs:landscape",
    get title() {{
      if (!landscapeCell) return `${{title}} · all networks`;
      return landscapeCell.b == null
        ? `${{title}} · all runs equal`
        : `${{title}} · hit rate ${{landscapeCell.col}}/10, S ${{binText(landscapeCell.b)}}`;
    }},
    columns: [
      {{ label: "Runs at the best", get: (r) => (info.get(r.label) ? Math.round(varStats(r.label).best_share * varStats(r.label).n) : null) }},
      {{ label: "S (0 = at best, 1 = at worst)", get: (r) => info.get(r.label)?.S ?? null }},
      {{ label: "Spread (%)", get: (r) => varStats(r.label)?.spread }},
      {{ label: "Different codelengths", get: (r) => varStats(r.label)?.distinct }},
    ],
    rows: () =>
      rows
        .filter(([label]) => {{
          const l = info.get(label);
          if (!l) return false;
          return !landscapeCell || (l.col === landscapeCell.col && l.b === landscapeCell.b);
        }})
        .map(([label, i]) => ({{ label, i }})),
  }};
  canvas.addEventListener("dblclick", (e) => {{
    const c = cellAt(e);
    if (!c) return;
    const same = landscapeCell && landscapeCell.col === c.col && landscapeCell.b === c.b;
    landscapeCell = same ? null : c;  // the same cell again: back to all networks
    draw();
    openTableKey = fake.$table.key;
    tableSort = null;
    renderTable(fake);
    box.querySelector(".data-table")?.scrollIntoView({{ block: "nearest", behavior: "smooth" }});
  }});
  box.querySelector("[data-table]").addEventListener("click", () => {{
    if (openTableKey === fake.$table.key) return closeTable();
    openTableKey = fake.$table.key;
    tableSort = null;
    renderTable(fake);
  }});
  box.querySelector("[data-export]").addEventListener("click", () => exportPng(fake, title));

  landscapeObserver?.disconnect();
  landscapeObserver = new ResizeObserver(draw);
  landscapeObserver.observe(wrap);
  draw();
  renderTable(fake);  // an open table follows through rebuilds

  const note = document.createElement("p");
  note.className = "win-note";
  note.textContent =
    `Each cell counts the networks with that hit rate and S (${{dark ? "brighter" : "darker"}} = more networks). ` +
    "S = (mean − best) ÷ (worst − best) of the 10 runs. " +
    "Hatched cells cannot occur: with k runs at the best, S lies between 0.1 and (10 − k) ÷ 10. " +
    "Double-click a cell to list its networks in the table; double-click it again for all networks.";
  box.appendChild(note);
}}

// "What makes runs vary": one point per network, placed by two chosen
// quantities (network properties or variability), coloured by source.
const varMapState = {{ x: "net:edges", xscale: null, y: "var:spread", yscale: null }};

function renderVarMap() {{
  const container = document.getElementById("runmap-charts");
  if (!container) return;
  clearCharts(container);
  const keep = orderedDatasets().filter(([label]) => varStats(label));
  if (!keep.length) {{
    container.innerHTML = '<p class="empty">No network with per-run results matches the current filters.</p>';
    return;
  }}
  const [, , xLabel, getX] = axisOption(varMapState.x);
  const [, , yLabel, getY] = axisOption(varMapState.y);
  const rows = [];
  let missing = 0;
  for (const [label, i] of keep) {{
    const x = getX(label, i);
    const y = getY(label, i);
    if (x == null || y == null || !Number.isFinite(+x) || !Number.isFinite(+y)) {{
      missing++;
      continue;
    }}
    rows.push({{ rx: +x, ry: +y, label, i }});
  }}
  if (!rows.length) {{
    container.innerHTML = '<p class="empty">No network has values for both axes.</p>';
    return;
  }}
  const {{ ax, ay, points, hidden }} = placePoints(rows, varMapState, xLabel, yLabel);
  carriedLast(points);
  const box = addBox(container, true);
  const title = `${{yLabel}} vs ${{xLabel}}`;
  const canvas = chartFrame(box, title, null);
  const {{ surface }} = palette();
  const styling = pointStyling((ctx) =>
    ctx.raw?.label
      ? {{ label: ctx.raw.label, incomplete: varIncomplete(ctx.raw.label) }}
      : null,
  );
  const chart = new Chart(canvas, {{
    type: "scatter",
    data: {{ datasets: [{{ label: "networks", data: points, ...styling }}] }},
    plugins: [placeAxisControls],
    options: {{
      responsive: true,
      maintainAspectRatio: false,
      animation: false,
      interaction: {{ mode: "nearest", intersect: false }},
      plugins: {{
        legend: {{ display: false }},
        tooltip: {{
          callbacks: {{
            title: (items) => (items.length ? items[0].raw.label : ""),
            afterTitle: (items) => {{
              if (!items.length) return "";
              const info = CHART_DATA.info[items[0].raw.label];
              return `${{formatCount(info.nodes)}} nodes · ${{formatCount(info.edges)}} edges · ${{info.directed ? "directed" : "undirected"}}`;
            }},
            label: (item) => {{
              const p = item.raw;
              const s = varStats(p.label);
              return [
                `${{ax.label}}: ${{formatValue(p.rx)}}`,
                `${{ay.label}}: ${{formatValue(p.ry)}}`,
                `codelength spread ${{(s.spread ?? 0).toFixed(3)}}% · ${{s.distinct}} different in ${{s.n}} runs`,
              ];
            }},
            labelColor: (item) => ({{ borderColor: surface, backgroundColor: sourceColor(sourceOf(item.raw.label)) }}),
          }},
        }},
        zoom: zoomOptions(),
      }},
      scales: {{ x: mapAxis(ax), y: mapAxis(ay) }},
    }},
  }});
  addAxisControls(chart, ax, ay, varMapState, renderVarMap);

  const labelAt = (e) => {{
    const hit = chart.getElementsAtEventForMode(e, "nearest", {{ intersect: false }}, false);
    return hit.length ? chart.data.datasets[0].data[hit[0].index].label : null;
  }};
  chart.$table = {{
    key: "runmap",
    title,
    columns: [
      {{ label: ax.label, get: (r) => r.p.rx }},
      {{ label: ay.label, get: (r) => r.p.ry }},
    ],
    rows: () => {{
      const {{ x, y }} = chart.scales;
      return points
        .filter((p) => p.x >= x.min && p.x <= x.max && p.y >= y.min && p.y <= y.max)
        .map((p) => ({{ label: p.label, i: p.i, p }}));
    }},
  }};
  attachInteractions(chart, box, title, labelAt, null);

  // Rank correlation: does the y quantity tend to rise with the x quantity?
  const rho = rows.length >= 3 ? spearman(rows.map((r) => r.rx), rows.map((r) => r.ry)) : null;
  const symNote = symlogNote([ax, ay]);
  const note = document.createElement("p");
  note.className = "win-note win-note-shared";
  note.innerHTML = `Colour = source. ${{rho == null ? "" : `Spearman rank correlation ρ = ${{rho.toFixed(2)}} over the
    ${{rows.length}} networks with both values (+1: always rises together, 0: no monotone relation, −1: opposite). `}}
    ${{symNote ? symNote + ". " : ""}}${{points.length}} networks shown${{hidden ? `; ${{hidden}} left out (value ≤ 0 on a log axis — choose symlog to show them)` : ""}}${{missing ? `; ${{missing}} without a value for these axes` : ""}}.`;
  container.appendChild(note);
  restoreWinFocus();
}}

// Network size (log x) against one value per network, with a median trend.
// spec: key, title, get(label) -> y, scale ("log" | "symlog" | "linear"),
// unit, refLine (optional y of a reference line), columns (table).
function buildSizeScatter(box, spec, keep) {{
  const axis = document.getElementById("noise-axis").value;
  const {{ ink, primary, border, surface }} = palette();
  const canvas = chartFrame(box, spec.title, null);
  let hidden = 0;
  const raw = [];
  for (const [label, i] of keep) {{
    const rx = CHART_DATA.info[label][axis];
    const ry = spec.get(label);
    if (!(rx > 0) || ry == null || !Number.isFinite(ry)) continue;
    if (spec.scale === "log" && !(ry > 0)) {{
      hidden++;
      continue;
    }}
    raw.push({{ rx, ry, label, i }});
  }}
  const c = spec.scale === "symlog" ? symlogConstant(raw.map((p) => p.ry)) : null;
  const ty = (v) => (c ? symlog(v, c) : v);
  const points = raw.map((p) => ({{ ...p, x: p.rx, y: ty(p.ry) }}));
  const trend = medianTrend(raw.map((p) => ({{ x: p.rx, y: p.ry }}))).map((t) => ({{ ...t, ry: t.y, y: ty(t.y) }}));
  const styling = pointStyling((ctx) => (ctx.raw?.label ? {{ label: ctx.raw.label, incomplete: varIncomplete(ctx.raw.label) }} : null));

  const refLine = {{
    id: "refLine",
    beforeDatasetsDraw(chart) {{
      if (spec.refLine == null) return;
      const {{ ctx, chartArea: area, scales: {{ y }} }} = chart;
      const py = y.getPixelForValue(ty(spec.refLine));
      if (py < area.top || py > area.bottom) return;
      ctx.save();
      // Dashed, so it is not mistaken for the (solid) median trend.
      ctx.strokeStyle = ink;
      ctx.lineWidth = 1;
      ctx.setLineDash([5, 4]);
      ctx.beginPath();
      ctx.moveTo(area.left, py);
      ctx.lineTo(area.right, py);
      ctx.stroke();
      ctx.restore();
    }},
  }};
  const yScale =
    spec.scale === "log"
      ? {{ type: "logarithmic", ticks: {{ color: ink, callback: logTick, autoSkip: false }} }}
      : spec.scale === "symlog"
        ? {{ ...symlogAxis(c), beginAtZero: true }}
        : {{ beginAtZero: true, ticks: {{ color: ink, callback: (v) => `${{+(+v).toPrecision(3)}}` }} }};

  const chart = new Chart(canvas, {{
    type: "scatter",
    data: {{
      datasets: [
        {{ label: "networks", data: points, ...styling }},
        {{
          label: "median trend",
          isTrend: true,
          data: trend,
          type: "line",
          showLine: true,
          pointRadius: 0,
          pointHoverRadius: 4,
          pointBackgroundColor: primary,
          pointBorderColor: primary,
          borderColor: primary,
          borderWidth: 2,
        }},
      ],
    }},
    plugins: [refLine],
    options: {{
      responsive: true,
      maintainAspectRatio: false,
      animation: false,
      interaction: {{ mode: "nearest", intersect: false }},
      plugins: {{
        legend: {{
          display: true,
          position: "top",
          labels: {{
            color: primary,
            filter: (item) => item.datasetIndex === 1,
            generateLabels: (ch) => [{{
              text: "median trend",
              datasetIndex: 1,
              pointStyle: "line",
              strokeStyle: primary,
              fillStyle: primary,
              lineWidth: 2,
              fontColor: primary,
              hidden: !ch.isDatasetVisible(1),
            }}],
            usePointStyle: true,
          }},
        }},
        tooltip: {{
          callbacks: {{
            title: (items) => (items.length ? (items[0].dataset.isTrend ? "Median trend" : items[0].raw.label) : ""),
            label: (item) =>
              item.dataset.isTrend
                ? `${{formatValue(item.raw.ry)}} ${{spec.unit}} at ~${{formatCount(item.raw.x)}} ${{axis}} (median of ${{item.raw.n}} networks)`
                : `${{formatValue(item.raw.ry)}} ${{spec.unit}} · ${{formatCount(item.raw.rx)}} ${{axis}}`,
            labelColor: (item) =>
              item.dataset.isTrend
                ? {{ borderColor: primary, backgroundColor: primary }}
                : {{ borderColor: surface, backgroundColor: sourceColor(sourceOf(item.raw.label)) }},
          }},
        }},
        zoom: zoomOptions(),
      }},
      scales: {{
        x: {{
          type: "logarithmic",
          grid: {{ color: border }},
          ticks: {{ color: ink, callback: logTick, autoSkip: false }},
          title: {{ display: true, text: `Number of ${{axis}} (log)`, color: ink }},
        }},
        y: {{
          grid: {{ color: border }},
          title: {{ display: true, text: `${{spec.unit}}${{spec.scale === "linear" ? "" : ` (${{spec.scale}})`}}`, color: ink }},
          ...yScale,
        }},
      }},
    }},
  }});

  const labelAt = (e) => {{
    const hit = chart
      .getElementsAtEventForMode(e, "nearest", {{ intersect: false }}, false)
      .filter((h) => h.datasetIndex === 0);
    return hit.length ? points[hit[0].index].label : null;
  }};
  chart.$table = {{
    key: spec.key,
    title: spec.title,
    columns: spec.columns,
    rows: () => {{
      const {{ x, y }} = chart.scales;
      return points
        .filter((p) => p.x >= x.min && p.x <= x.max && p.y >= y.min && p.y <= y.max)
        .map((p) => ({{ label: p.label, i: p.i }}));
    }},
  }};
  attachInteractions(chart, box, spec.title, labelAt, null);
  if (hidden) {{
    const note = document.createElement("p");
    note.className = "win-note";
    note.textContent = `${{hidden}} network${{hidden === 1 ? "" : "s"}} with a value of 0 left out (log axis).`;
    box.appendChild(note);
  }}
}}

// "Runtime and memory noise": how much the measurements vary between runs
// of the same network, and how the warmup run compares, against size.
function renderNoiseCharts(keep) {{
  const container = document.getElementById("noise-charts");
  const rows = keep.filter(([label]) => varStats(label));
  if (!rows.length) {{
    container.innerHTML = '<p class="empty">No network with per-run results matches the current filters.</p>';
    return;
  }}
  const stat = (key) => (label) => varStats(label)?.[key] ?? null;
  const col = (label, key) => ({{ label, get: (r) => varStats(r.label)?.[key] }});
  const meanOf = (key) => (r) => {{
    const v = (VAR.runs[r.label]?.[key] || []).filter((x) => x != null);
    return v.length ? v.reduce((a, b) => a + b, 0) / v.length : null;
  }};
  const specs = [
    {{
      key: "noise:itcv",
      title: "Infomap time: variation between runs (CV %)",
      get: stat("itcv"),
      scale: "log",
      unit: "CV %",
      columns: [{{ label: "Mean Infomap time (s)", get: meanOf("it") }}, col("Infomap time CV (%)", "itcv")],
    }},
    {{
      key: "noise:rtcv",
      title: "Total runtime: variation between runs (CV %)",
      get: stat("rtcv"),
      scale: "log",
      unit: "CV %",
      columns: [{{ label: "Mean total runtime (s)", get: meanOf("rt") }}, col("Total runtime CV (%)", "rtcv")],
    }},
    {{
      key: "noise:ramcv",
      title: "Peak RAM: variation between runs (CV %)",
      get: stat("ramcv"),
      scale: "symlog",
      unit: "CV %",
      columns: [{{ label: "Mean peak RAM (MB)", get: meanOf("ram") }}, col("Peak RAM CV (%)", "ramcv")],
    }},
    {{
      key: "noise:warm",
      title: "Warmup run ÷ mean of the measured runs (Infomap time)",
      get: stat("warm_it"),
      scale: "log",
      unit: "×",
      refLine: 1,
      columns: [
        {{ label: "Mean Infomap time (s)", get: meanOf("it") }},
        col("Warmup ÷ mean, Infomap time", "warm_it"),
        col("Warmup ÷ mean, total runtime", "warm_rt"),
        col("Warmup ÷ mean, peak RAM", "warm_ram"),
      ],
    }},
  ];
  for (const spec of specs) buildSizeScatter(addBox(container, false), spec, rows);
  const note = document.createElement("p");
  note.className = "win-note win-note-shared";
  note.innerHTML = `CV = standard deviation ÷ mean of the ${{VAR.expected}} measured runs. Infomap time is Infomap's own
    report; total runtime also includes starting the process and reading the network. Peak RAM is the operating
    system's figure, so identical values give a CV of exactly 0. Warmup above 1 = the first (unmeasured) run was slower.`;
  container.appendChild(note);
}}

// ------------------------------------------- how reliable is the spread?

// Only with --reliability (spread_30runs.py): every network was run 30 more
// times; runs 1-10 repeat the 10-run experiment with the same seeds, so
// runs 1-10, 11-20 and 21-30 are three independent sets of 10 runs.
// rel: a/b/c = spread of runs 1-10 / 11-20 / 21-30, s30 = all 30 (in %),
// cl/part = runs 1-10 gave the same codelengths / top-level partitions.
function relOf(label) {{
  return varStats(label)?.rel || null;
}}

function relPct(v) {{
  return v == null || !Number.isFinite(v) ? "–" : `${{+v.toPrecision(3)}}`;
}}

// Largest ÷ smallest of the three set spreads (Infinity: one set at 0 while
// another is not; null: all three at 0).
function relSetFold(r) {{
  if (r.a == null || r.b == null || r.c == null) return null;
  const hi = Math.max(r.a, r.b, r.c);
  const lo = Math.min(r.a, r.b, r.c);
  return hi > 0 ? (lo > 0 ? hi / lo : Infinity) : null;
}}

// Plain-language summary over the networks that match the filters.
function relSummary(rows) {{
  const items = [];
  const cl = rows.filter((r) => r.rel.cl != null);
  const part = rows.filter((r) => r.rel.part != null);
  if (cl.length) {{
    items.push(`<b>Same seed, same result.</b> Runs 1–10 gave the same codelengths as in the 10-run experiment in
      <b>${{cl.filter((r) => r.rel.cl).length}} of ${{cl.length}}</b> networks${{part.length ? `, and the same top-level
      partitions in <b>${{part.filter((r) => r.rel.part).length}} of ${{part.length}}</b>` : ""}}, although some ran on
      another CPU type.`);
  }}
  const sets = rows.filter((r) => r.rel.a != null && r.rel.b != null && r.rel.c != null);
  if (sets.length >= 3) {{
    const rho = (p, q) => spearman(sets.map((r) => r.rel[p]), sets.map((r) => r.rel[q]));
    const folds = sets.map((r) => relSetFold(r.rel)).filter((f) => f != null);
    const finite = folds.filter(Number.isFinite);
    items.push(`<b>Ranking: reliable.</b> The three sets of 10 runs order the networks almost the same way
      (Spearman ρ ${{rho("a", "b").toFixed(2)}}, ${{rho("a", "c").toFixed(2)}}, ${{rho("b", "c").toFixed(2)}}).`);
    if (finite.length) {{
      items.push(`<b>Exact value: rough.</b> For a typical network the largest of its three set spreads is
        <b>${{median(finite).toFixed(2)}}×</b> the smallest; more than 2× in ${{folds.filter((f) => f > 2).length}} of
        ${{folds.length}} networks${{folds.length > finite.length ? ` (one set at 0 while another is not in
        ${{folds.length - finite.length}})` : ""}}. ${{sets.length - folds.length}} networks gave the same codelength in all
        30 runs.`);
    }}
  }}
  const both = rows.filter((r) => r.rel.a != null && r.rel.s30 != null);
  const ratios = both.filter((r) => r.rel.a > 0).map((r) => r.rel.s30 / r.rel.a);
  if (ratios.length) {{
    const hidden = both.filter((r) => r.rel.a === 0 && r.rel.s30 > 0).length;
    items.push(`<b>10 runs underestimate a little.</b> The spread of all 30 runs is typically
      <b>${{median(ratios).toFixed(2)}}×</b> the spread of runs 1–10 (more runs, more chance of an extreme run); more
      than 2× in ${{ratios.filter((x) => x > 2).length}} of ${{ratios.length}}. Networks with no spread in runs 1–10 but
      some in 30 runs: ${{hidden}}.`);
  }}
  const top = Math.min(30, Math.floor(both.length / 4));
  if (top >= 5) {{
    const names = (key) => new Set([...both].sort((p, q) => q.rel[key] - p.rel[key]).slice(0, top).map((r) => r.label));
    const t10 = names("a");
    const t30 = names("s30");
    items.push(`<b>Top ${{top}} by spread:</b> ${{[...t10].filter((l) => t30.has(l)).length}} of the top ${{top}} by runs
      1–10 are also in the top ${{top}} by all 30 runs.`);
  }}
  return `<ul>${{items.map((t) => `<li>${{t}}</li>`).join("")}}</ul>`;
}}

// Scatter of two spreads of the same networks on equal symlog axes, with
// lines for "equal", "2×" and "½×". spec: key, title, x(rel), y(rel),
// xLabel, yLabel, columns (table).
function buildPairScatter(box, spec, rows) {{
  const {{ ink, border, surface }} = palette();
  const canvas = chartFrame(box, spec.title, null);
  const points = [];
  for (const r of rows) {{
    const rx = spec.x(r.rel);
    const ry = spec.y(r.rel);
    if (rx == null || ry == null || !Number.isFinite(rx) || !Number.isFinite(ry)) continue;
    points.push({{ label: r.label, i: r.i, rel: r.rel, rx, ry }});
  }}
  const c = symlogConstant(points.flatMap((p) => [p.rx, p.ry]));
  for (const p of points) {{
    p.x = symlog(p.rx, c);
    p.y = symlog(p.ry, c);
  }}
  carriedLast(points);
  const hi = Math.max(symlog(10 * c, c), ...points.map((p) => Math.max(p.x, p.y))) * 1.04;
  const lo = -0.03 * hi;

  // y = k·x for k = 1, 2, ½ (curved in symlog space near 0, so sampled).
  const guides = {{
    id: "relGuides",
    beforeDatasetsDraw(chart) {{
      const {{ ctx, chartArea: area, scales: {{ x, y }} }} = chart;
      ctx.save();
      ctx.beginPath();
      ctx.rect(area.left, area.top, area.width, area.height);
      ctx.clip();
      ctx.font = "11px sans-serif";
      for (const [k, text, dash] of [[1, "equal", []], [2, "2×", [5, 4]], [0.5, "½×", [5, 4]]]) {{
        ctx.strokeStyle = withAlpha(ink, k === 1 ? 0.8 : 0.5);
        ctx.lineWidth = 1;
        ctx.setLineDash(dash);
        ctx.beginPath();
        // Label at 85 % of the width, or where the line leaves the plot.
        let started = false;
        let at = null;
        for (let s = 0; s <= 200; s++) {{
          const t = x.min + ((x.max - x.min) * s) / 200;
          const v = symexp(t, c);
          if (v < 0) continue;
          const px = x.getPixelForValue(t);
          const py = y.getPixelForValue(symlog(k * v, c));
          if (started) ctx.lineTo(px, py);
          else ctx.moveTo(px, py);
          started = true;
          if (s <= 170 && py >= area.top + 12 && py <= area.bottom && px <= area.right) at = [px, py];
        }}
        ctx.stroke();
        ctx.setLineDash([]);
        if (at) {{
          if (k < 1) haloText(ctx, text, at[0] + 6, at[1] + 12, "left", ink);
          else haloText(ctx, text, at[0] - 6, at[1] - 4, "right", ink);
        }}
      }}
      ctx.restore();
    }},
  }};
  const axis = (title) => ({{
    ...symlogAxis(c),
    min: lo,
    max: hi,
    grid: {{ color: border }},
    title: {{ display: true, text: `${{title}} (symlog)`, color: ink }},
  }});
  const styling = pointStyling((ctx) => (ctx.raw?.label ? {{ label: ctx.raw.label, incomplete: false }} : null));
  const chart = new Chart(canvas, {{
    type: "scatter",
    data: {{ datasets: [{{ label: "networks", data: points, ...styling }}] }},
    plugins: [guides],
    options: {{
      responsive: true,
      maintainAspectRatio: false,
      animation: false,
      interaction: {{ mode: "nearest", intersect: false }},
      plugins: {{
        legend: {{ display: false }},
        tooltip: {{
          callbacks: {{
            title: (items) => (items.length ? items[0].raw.label : ""),
            afterTitle: (items) => {{
              if (!items.length) return "";
              const info = CHART_DATA.info[items[0].raw.label];
              return `${{formatCount(info.nodes)}} nodes · ${{formatCount(info.edges)}} edges · ${{info.directed ? "directed" : "undirected"}}`;
            }},
            label: (item) => {{
              const p = item.raw;
              const r = p.rel;
              return [
                `${{spec.xLabel}}: ${{relPct(p.rx)}}`,
                `${{spec.yLabel}}: ${{relPct(p.ry)}}`,
                `sets of 10 runs: ${{relPct(r.a)}} / ${{relPct(r.b)}} / ${{relPct(r.c)}} % · all 30: ${{relPct(r.s30)}} %`,
              ];
            }},
            labelColor: (item) => ({{ borderColor: surface, backgroundColor: sourceColor(sourceOf(item.raw.label)) }}),
          }},
        }},
        zoom: zoomOptions(),
      }},
      scales: {{ x: axis(spec.xLabel), y: axis(spec.yLabel) }},
    }},
  }});
  const labelAt = (e) => {{
    const hit = chart.getElementsAtEventForMode(e, "nearest", {{ intersect: false }}, false);
    return hit.length ? points[hit[0].index].label : null;
  }};
  chart.$table = {{
    key: spec.key,
    title: spec.title,
    columns: spec.columns,
    rows: () => {{
      const {{ x, y }} = chart.scales;
      return points
        .filter((p) => p.x >= x.min && p.x <= x.max && p.y >= y.min && p.y <= y.max)
        .map((p) => ({{ label: p.label, i: p.i }}));
    }},
  }};
  attachInteractions(chart, box, spec.title, labelAt, null);
}}

function renderReliability(keep) {{
  const container = document.getElementById("rel-charts");
  if (!container) return;
  const rows = keep.filter(([label]) => relOf(label)).map(([label, i]) => ({{ label, i, rel: relOf(label) }}));
  if (!rows.length) {{
    container.innerHTML = '<p class="empty">No network with 30-run results matches the current filters.</p>';
    return;
  }}
  const summary = document.createElement("div");
  summary.className = "rel-summary";
  summary.innerHTML = relSummary(rows);
  container.appendChild(summary);

  const rel = (key) => (r) => relOf(r.label)?.[key];
  const columns = [
    {{ label: "Spread, runs 1–10 (%)", get: rel("a") }},
    {{ label: "Spread, runs 11–20 (%)", get: rel("b") }},
    {{ label: "Spread, runs 21–30 (%)", get: rel("c") }},
    {{ label: "Spread, all 30 runs (%)", get: rel("s30") }},
    {{ label: "Largest ÷ smallest of the three sets", get: (r) => relSetFold(relOf(r.label)) }},
    {{ label: "30 runs ÷ runs 1–10", get: (r) => (relOf(r.label)?.a > 0 ? relOf(r.label).s30 / relOf(r.label).a : null) }},
    {{ label: "Different codelengths in 30 runs", get: rel("distinct30") }},
    {{ label: "Runs 1–10 reproduced (codelength)", get: (r) => (relOf(r.label)?.cl == null ? null : relOf(r.label).cl ? "yes" : "no") }},
    {{ label: "Runs 1–10 reproduced (partition)", get: (r) => (relOf(r.label)?.part == null ? null : relOf(r.label).part ? "yes" : "no") }},
  ];
  buildPairScatter(addBox(container, false), {{
    key: "rel:sets",
    title: "Same network, two independent sets of 10 runs",
    x: (r) => r.a,
    y: (r) => r.b,
    xLabel: "Spread, runs 1–10 (%)",
    yLabel: "Spread, runs 11–20 (%)",
    columns,
  }}, rows);
  buildPairScatter(addBox(container, false), {{
    key: "rel:30",
    title: "10 runs against 30 runs",
    x: (r) => r.a,
    y: (r) => r.s30,
    xLabel: "Spread, runs 1–10 (%)",
    yLabel: "Spread, all 30 runs (%)",
    columns,
  }}, rows);
  const note = document.createElement("p");
  note.className = "win-note win-note-shared";
  note.innerHTML = `Each point is a network, colour = source. Spread = (worst − best codelength) ÷ best, in %.
    Left: if 10 runs measured the spread exactly, every point would lie on the "equal" line; between the dashed lines
    the two sets differ by less than 2×. Right: 30 runs can only find a larger or equal spread, so every point is on or
    above the "equal" line. Symlog axes: linear near 0 (so networks with no spread are shown), logarithmic above.`;
  container.appendChild(note);
}}

// ------------------------------------------- version comparison (dumbbell)

// Symlog switch of the codelength dumbbell (off by default: linear axis).
const dbLog = {{ cl: false }};

// Networks of one dumbbell chart: those where some version deviates from the
// reference by more than the threshold (all with threshold 0), in the order
// chosen in the section header ("desc", "asc" or "panel"), inside the
// panel's groups. dev(v, i): deviation compared with the threshold;
// mag(v, i): sort size. Also used by the version comparison charts.
function dumbbellRows(keep, others, dev, mag, threshold, order = document.getElementById("db-order").value) {{
  const rows = [];
  keep.forEach(([label, i], n) => {{
    const devs = others.map((v) => dev(v, i)).filter((d) => d != null);
    if (!devs.length) return;
    if (threshold > 0 && !devs.some((d) => d > threshold)) return;
    const mags = others.map((v) => mag(v, i)).filter((d) => d != null);
    rows.push({{ label, i, n, m: Math.max(...mags), g: groupRank(label) }});
  }});
  if (order !== "panel") {{
    const dir = order === "asc" ? 1 : -1;
    rows.sort((a, b) => a.g - b.g || dir * (a.m - b.m) || a.n - b.n);
  }}
  return rows;
}}

// Colour of a version in the dumbbell plot: fixed by its position among all
// versions, so filters and a newly added version never repaint the others.
function versionColor(version) {{
  const k = CHART_DATA.versions.indexOf(version);
  return cssVar(`--ver-${{k + 1}}`) || cssVar("--text-primary");
}}

// One row per network (names on the y-axis), one marker per version (colour
// and shape = version) on a numeric x-axis, and a segment joining a network's
// versions. The rows scroll inside a panel of about 15 rows; the x-axis is
// drawn above the panel, so it stays in view. spec:
//   key, title, versions, ref     series (ref = the reference version)
//   get(v, i)                     x value (difference or ratio to ref)
//   center                        x of the reference (0 or 1), drawn as a line
//   scale                         "symlog" | "linear" | "log"
//   tick(v), tip(v, i, x)         axis tick and tooltip text
//   logSwitch(on), logOn          optional log/symlog switch
//   tableColumns                  extra table columns
function buildDumbbell(box, spec, rows) {{
  const {{ ink, primary, border, surface }} = palette();
  const canvas = chartFrame(box, spec.title, spec.logSwitch ? spec.logOn : null);
  const ROW = 28;

  // Legend (HTML, outside the scrolling part), fixed axis, scrolling panel.
  const wrap = canvas.parentElement;
  wrap.className = "db-inner";
  wrap.style.height = `${{rows.length * ROW + 8}}px`;
  const legend = document.createElement("div");
  legend.className = "db-legend";
  legend.innerHTML = spec.versions
    .map((v) => `<span class="db-legend-item" style="--c:${{versionColor(v)}}">${{versionIcon(v)}}Infomap ${{v}}${{v === spec.ref ? " (reference)" : ""}}</span>`)
    .join("") + '<span class="db-legend-note">bar before a name = its source (colours as under Source)</span>';
  const axisWrap = document.createElement("div");
  axisWrap.className = "db-axis";
  axisWrap.innerHTML = "<canvas></canvas>";
  const scroller = document.createElement("div");
  scroller.className = "db-scroll";
  wrap.replaceWith(scroller);
  scroller.appendChild(wrap);
  scroller.before(legend, axisWrap);

  const all = rows.flatMap((r) => spec.versions.map((v) => spec.get(v, r.i))).filter((x) => x != null && Number.isFinite(x));
  const c = spec.scale === "symlog" ? symlogConstant(all.map((x) => x - spec.center)) : null;
  const place = (x) => (c ? symlog(x, c) : x);
  const placed = [...all.map(place), place(spec.center)];
  let lo = Math.min(...placed);
  let hi = Math.max(...placed);
  if (spec.scale === "log") {{
    lo /= 1.15;
    hi *= 1.15;
  }} else {{
    const pad = (hi - lo) * 0.04 || 1;
    lo -= pad;
    hi += pad;
  }}

  // Markers: version colour, a surface ring so overlapping markers stay
  // apart; hollow = some trials failed; faded outside a highlighted source.
  const rowOf = (ctx) => (ctx.raw ? rows[ctx.raw.y] : null);
  const datasets = spec.versions.map((version) => {{
    const color = versionColor(version);
    // Same drawn area for every shape (measured with Chart.js at equal radius:
    // triangle 42 %, square and diamond 64 % of a circle).
    const size = {{ triangle: 1.55, rect: 1.25, rectRot: 1.25 }}[versionStyle(version).point] || 1;
    const faded = (r) => (highlightedSource && sourceOf(r.label) !== highlightedSource) || !carried(r.label);
    const hollow = (r) => checked("mark-incomplete") && isIncomplete(statusOf(version, r.i));
    return {{
      label: version,
      version,
      data: rows
        .map((r, n) => {{
          const x = spec.get(version, r.i);
          return x == null || !Number.isFinite(x) || (spec.scale === "log" && !(x > 0)) ? null : {{ x: place(x), y: n, value: x }};
        }})
        .filter(Boolean),
      pointStyle: versionStyle(version).point,
      showLine: false,
      pointRadius: (ctx) => (rowOf(ctx)?.label === selectedNetwork ? 8.5 : 7) * size,
      pointHoverRadius: 9 * size,
      pointBackgroundColor: (ctx) => {{
        const r = rowOf(ctx);
        if (!r) return color;
        if (hollow(r)) return surface;
        return faded(r) ? withAlpha(color, 0.25) : color;
      }},
      pointBorderColor: (ctx) => {{
        const r = rowOf(ctx);
        if (!r) return surface;
        if (r.label === selectedNetwork) return primary;
        return hollow(r) ? color : surface;
      }},
      pointBorderWidth: (ctx) => (rowOf(ctx)?.label === selectedNetwork ? 2.5 : 2),
      pointHoverBorderColor: primary,
    }};
  }});

  // Behind the markers: alternate row shading, the selected row, group
  // dividers, the reference line and each network's segment.
  const underlay = {{
    id: "dumbbellUnderlay",
    beforeDatasetsDraw(chart) {{
      const {{ ctx, chartArea: area, scales: {{ x, y }} }} = chart;
      ctx.save();
      ctx.beginPath();
      ctx.rect(area.left, area.top, area.right - area.left, area.bottom - area.top);
      ctx.clip();
      const band = (n, color) => {{
        const top = y.getPixelForValue(n - 0.5);
        ctx.fillStyle = color;
        ctx.fillRect(area.left, top, area.right - area.left, y.getPixelForValue(n + 0.5) - top);
      }};
      rows.forEach((r, n) => n % 2 && band(n, withAlpha(border, 0.35)));
      const sel = rows.findIndex((r) => r.label === selectedNetwork);
      if (sel !== -1) band(sel, withAlpha(primary, 0.14));
      ctx.strokeStyle = ink;
      ctx.lineWidth = 1;
      ctx.setLineDash([4, 4]);
      ctx.font = "600 12px system-ui, sans-serif";
      ctx.textBaseline = "top";
      rows.forEach((r, n) => {{
        const name = groupOf(r.label);
        if (name === null || (n > 0 && groupOf(rows[n - 1].label) === name)) return;
        const py = y.getPixelForValue(n - 0.5);
        if (n > 0) {{
          ctx.beginPath();
          ctx.moveTo(area.left, py);
          ctx.lineTo(area.right, py);
          ctx.stroke();
        }}
        haloText(ctx, name, area.right - 6, py + 3, "right", ink);
      }});
      ctx.setLineDash([]);
      const px = x.getPixelForValue(place(spec.center));
      ctx.strokeStyle = primary;
      ctx.beginPath();
      ctx.moveTo(px, area.top);
      ctx.lineTo(px, area.bottom);
      ctx.stroke();
      ctx.lineWidth = 2.5;
      ctx.strokeStyle = withAlpha(ink, 0.55);
      rows.forEach((r, n) => {{
        const xs = chart.data.datasets
          .filter((ds, k) => chart.isDatasetVisible(k))
          .map((ds) => ds.data.find((p) => p.y === n)?.x)
          .filter((v) => v != null);
        if (xs.length < 2) return;
        const py = y.getPixelForValue(n);
        ctx.beginPath();
        ctx.moveTo(x.getPixelForValue(Math.min(...xs)), py);
        ctx.lineTo(x.getPixelForValue(Math.max(...xs)), py);
        ctx.stroke();
      }});
      ctx.restore();
    }},
  }};

  const xTicks =
    spec.scale === "symlog"
      ? symlogAxis(c)
      : spec.scale === "log"
        ? {{ type: "logarithmic", ticks: {{ color: ink, autoSkip: false, callback: spec.tick || logTick }} }}
        : {{ type: "linear", ticks: {{ color: ink, callback: spec.tick || ((v) => `${{+(+v).toPrecision(3)}}`) }} }};
  const short = (label) => (label.length > 44 ? label.slice(0, 43) + "…" : label);

  // The fixed axis above the panel: the rows chart's own x ticks, drawn on a
  // plain canvas at the same page positions after every draw (so zooming and
  // resizing follow, and the axis lines up with the plot by construction).
  const tickText = xTicks.ticks.callback || ((v) => `${{v}}`);
  const drawAxis = {{
    id: "fixedAxis",
    afterDraw(chart) {{
      const cv = axisWrap.querySelector("canvas");
      const w = axisWrap.clientWidth;
      const h = axisWrap.clientHeight;
      if (!w || !chart.canvas.getBoundingClientRect().width) return;  // hidden section
      const dpr = window.devicePixelRatio || 1;
      cv.width = Math.round(w * dpr);
      cv.height = Math.round(h * dpr);
      cv.style.width = `${{w}}px`;
      cv.style.height = `${{h}}px`;
      const g = cv.getContext("2d");
      g.setTransform(dpr, 0, 0, dpr, 0, 0);
      g.clearRect(0, 0, w, h);
      const offset = chart.canvas.getBoundingClientRect().left - cv.getBoundingClientRect().left;
      const {{ x }} = chart.scales;
      const {{ left, right }} = chart.chartArea;
      g.font = `12px ${{Chart.defaults.font.family}}`;
      g.fillStyle = ink;
      g.strokeStyle = border;
      g.textAlign = "center";
      g.textBaseline = "bottom";
      g.lineWidth = 1;
      g.beginPath();
      g.moveTo(offset + left, h - 0.5);
      g.lineTo(offset + right, h - 0.5);
      g.stroke();
      let lastRight = -Infinity;  // labels that would overlap the previous one are left out
      x.ticks.forEach((t, k) => {{
        const px = x.getPixelForValue(t.value);
        if (px < left - 1 || px > right + 1) return;
        const label = tickText(t.value, k, x.ticks);
        g.beginPath();
        g.moveTo(offset + px, h - 6);
        g.lineTo(offset + px, h);
        g.stroke();
        if (!label) return;
        const half = g.measureText(label).width / 2;
        if (offset + px - half < lastRight + 6) return;
        g.fillText(label, offset + px, h - 8);
        lastRight = offset + px + half;
      }});
    }},
  }};

  // A short bar in the source colour in front of each name (the names stay
  // in text colour: yellow and aqua text would be unreadable on light).
  const sourceBars = {{
    id: "sourceBars",
    afterDraw(chart) {{
      const {{ ctx, chartArea: area, scales: {{ y }} }} = chart;
      ctx.save();
      rows.forEach((r, n) => {{
        const source = sourceOf(r.label);
        const faded = (highlightedSource && source !== highlightedSource) || !carried(r.label);
        ctx.fillStyle = faded ? withAlpha(sourceColor(source), 0.25) : sourceColor(source);
        ctx.fillRect(area.left - 11, y.getPixelForValue(n) - 8, 4, 16);
      }});
      ctx.restore();
    }},
  }};

  const zoom = zoomOptions();
  const chart = new Chart(canvas, {{
    type: "scatter",
    data: {{ datasets }},
    plugins: [underlay, drawAxis, sourceBars],
    options: {{
      responsive: true,
      maintainAspectRatio: false,
      animation: false,
      layout: {{ padding: {{ top: 4, bottom: 4 }} }},
      // Every version of the network row nearest to the pointer.
      interaction: {{ mode: "nearest", axis: "y", intersect: false }},
      plugins: {{
        legend: {{ display: false }},
        tooltip: {{
          usePointStyle: true,
          callbacks: {{
            title: (items) => (items.length ? rows[items[0].raw.y].label : ""),
            afterTitle: (items) => {{
              if (!items.length) return "";
              const info = CHART_DATA.info[rows[items[0].raw.y].label] || {{}};
              return `${{info.nodes ?? "?"}} nodes · ${{info.edges ?? "?"}} edges`;
            }},
            label: (item) =>
              `Infomap ${{item.dataset.version}}${{item.dataset.version === spec.ref ? " (ref)" : ""}}: ${{spec.tip(item.dataset.version, rows[item.raw.y].i, item.raw.value)}}`,
            labelColor: (item) => ({{ borderColor: surface, backgroundColor: versionColor(item.dataset.version) }}),
          }},
        }},
        // Zoom and pan along x only; the rows are scrolled.
        zoom: {{ ...zoom, zoom: {{ ...zoom.zoom, mode: "x" }}, pan: {{ ...zoom.pan, mode: "x" }} }},
      }},
      scales: {{
        // Grid lines only: the tick labels are on the fixed axis above.
        x: {{ ...xTicks, min: lo, max: hi, grid: {{ color: border }}, border: {{ display: false }}, ticks: {{ ...xTicks.ticks, display: false }} }},
        y: {{
          type: "linear",
          reverse: true,
          min: -0.5,
          max: rows.length - 0.5,
          grid: {{ display: false }},
          afterBuildTicks: (scale) => {{
            const ticks = [];
            for (let n = Math.ceil(scale.min); n <= Math.floor(scale.max); n++) ticks.push({{ value: n }});
            scale.ticks = ticks;
          }},
          ticks: {{
            autoSkip: false,
            padding: 16,  // room for the source bar
            font: (ctx) => ({{ size: 13, weight: rows[ctx.tick?.value]?.label === selectedNetwork ? "700" : "400" }}),
            color: primary,
            callback: (v) => (rows[v] ? short(rows[v].label) : ""),
          }},
        }},
      }},
    }},
  }});
  // PNG: the whole list, with the axis labels drawn on the rows chart itself.
  chart.$noVerticalPan = true;  // up/down scrolls the rows panel
  box.querySelector(".zoom-hint").textContent = "Zoomed: swipe sideways to move the plot · Esc or Reset to go back";
  chart.$beforeExport = () => (chart.options.scales.x.ticks.display = true);
  chart.$afterExport = () => (chart.options.scales.x.ticks.display = false);

  const labelAt = (e) => {{
    const hit = chart.getElementsAtEventForMode(e, "nearest", {{ axis: "y", intersect: false }}, false);
    return hit.length ? rows[chart.data.datasets[hit[0].datasetIndex].data[hit[0].index].y].label : null;
  }};
  chart.$table = {{
    key: spec.key,
    title: spec.title,
    columns: spec.tableColumns,
    // Rows with a visible marker in the (zoomed) x-range.
    rows: () => {{
      const {{ x }} = chart.scales;
      const shown = new Set();
      chart.data.datasets.forEach((ds, k) => {{
        if (!chart.isDatasetVisible(k)) return;
        for (const p of ds.data) if (p.x >= x.min && p.x <= x.max) shown.add(p.y);
      }});
      return rows.filter((r, n) => shown.has(n)).map((r) => ({{ label: r.label, i: r.i }}));
    }},
  }};
  attachInteractions(chart, box, spec.title, labelAt, spec.logSwitch ? (on) => spec.logSwitch(on) : null);
}}

// Thresholds of the version comparison ("cmp") and dumbbell ("db") charts,
// each set in its chart's header: the numbers in use, the text as typed (so
// "0.0" stays while typing "0.05"), and the view to redraw on a change.
const thresholds = {{
  cmp: {{ value: {{ bits: 0, pct: 0, rt: 0, ram: 0 }}, text: {{}}, container: "compare-charts", render: (keep) => renderCompare(keep) }},
  db: {{ value: {{ cl: 0.5, rt: 0.4, ram: 0.5 }}, text: {{}}, container: "dumbbell-charts", render: (keep) => renderDumbbells(keep) }},
}};
let thresholdFocus = null;  // {{ group, key, caret }} of the box being typed in

// Adds a chart's threshold box to its header. Typing redraws only that
// view's charts; focus and caret go back to the box afterwards.
function addThresholdBox(box, group, key, before, after, label) {{
  const th = thresholds[group];
  const control = document.createElement("label");
  control.className = "db-th";
  control.title = "Hide networks where every version is within this distance of the reference";
  control.innerHTML = `${{before}}<input type="text" inputmode="decimal" data-th="${{key}}" aria-label="${{label}}" />${{after}}`;
  const input = control.querySelector("input");
  input.value = th.text[key] ?? String(th.value[key]);
  box.querySelector(".chart-head h2").after(control);
  let pending = false;
  input.addEventListener("input", () => {{
    th.text[key] = input.value;
    const v = parseFloat(input.value.replace(",", "."));
    if (input.value.trim() !== "" && !(v >= 0)) return;  // not a number (yet)
    th.value[key] = input.value.trim() === "" ? 0 : v;
    thresholdFocus = {{ group, key, caret: input.selectionStart }};
    if (pending) return;
    pending = true;
    requestAnimationFrame(() => {{
      pending = false;
      clearCharts(document.getElementById(th.container));
      th.render(orderedDatasets());
    }});
  }});
}}

// Back to the threshold box of *group* that was being typed in, if any.
function restoreThresholdFocus(group) {{
  if (thresholdFocus?.group !== group) return;
  const {{ key, caret }} = thresholdFocus;
  thresholdFocus = null;
  const input = document.querySelector(`#${{thresholds[group].container}} input[data-th="${{key}}"]`);
  if (input) {{
    input.focus({{ preventScroll: true }});
    input.setSelectionRange(caret, caret);
  }}
}}

// A chart box with only its header (title, threshold box) and a message,
// for when no network passes the threshold.
function emptyChartBox(box, title, message) {{
  chartFrame(box, title, null);
  box.querySelectorAll(".zoom-group, [data-table], [data-export]").forEach((el) => el.remove());
  box.querySelector(".canvas-wrap").outerHTML = `<p class="empty">${{message}}</p>`;
}}

// "Version comparison (dumbbell)": codelength difference, runtime ratio and
// peak RAM ratio of every version against the reference, one row per network.
function renderDumbbells(keep) {{
  const container = document.getElementById("dumbbell-charts");
  const ref = refVersion();
  const others = CHART_DATA.versions.filter((v) => v !== ref);
  document.getElementById("db-note").textContent =
    `each version relative to Infomap ${{ref}} (change it under “Compare against”)`;
  if (!others.length) {{
    container.innerHTML = '<p class="empty">Only one Infomap version in the data — nothing to compare.</p>';
    return;
  }}
  const versions = [ref, ...others];
  const pct = (v, i) => {{
    const a = value("avg_codelength", v, i);
    const b = value("avg_codelength", ref, i);
    return a != null && b > 0 ? (100 * (a - b)) / b : null;
  }};
  const ratio = (metric) => (v, i) => {{
    const a = value(metric, v, i);
    const b = value(metric, ref, i);
    return a > 0 && b > 0 ? a / b : null;
  }};
  const shownOf = (rows) => `${{rows.length}} of ${{keep.length}} networks`;

  // Codelength: % above/below the reference (linear by default; symlog
  // spreads out the many small differences).
  const thCl = thresholds.db.value.cl;
  const absPct = (v, i) => (pct(v, i) == null ? null : Math.abs(pct(v, i)));
  const clRows = dumbbellRows(keep, others, absPct, absPct, thCl);
  const clBox = addBox(container, true);
  const clTitle = `Codelength difference (% vs ${{ref}}) · ${{shownOf(clRows)}}`;
  const buildCl = () => {{
    if (!clRows.length) {{
      emptyChartBox(clBox, clTitle, `No network differs from Infomap ${{ref}} by more than ±${{thCl}}% in codelength.`);
    }} else {{
      buildDumbbell(clBox, {{
        key: "db:cl",
        title: clTitle,
        versions,
        ref,
        get: pct,
        center: 0,
        scale: dbLog.cl ? "symlog" : "linear",
        logOn: dbLog.cl,
        logSwitch: (on) => {{
          dbLog.cl = on;
          buildCl();
        }},
        tip: (v, i, x) =>
          `${{formatValue(value("avg_codelength", v, i))}} bits` +
          (v === ref ? "" : ` (${{x > 0 ? "+" : x < 0 ? "−" : "±"}}${{Math.abs(x).toPrecision(3)}}%, ${{formatDiff(value("avg_codelength", v, i) - value("avg_codelength", ref, i))}} bits)`),
        tableColumns: [
          {{ label: `Avg codelength ${{ref}}`, get: (r) => value("avg_codelength", ref, r.i) }},
          ...others.flatMap((v) => [
            {{ label: `Avg codelength ${{v}}`, get: (r) => value("avg_codelength", v, r.i) }},
            {{ label: `${{v}} vs ${{ref}} (%)`, get: (r) => pct(v, r.i) }},
          ]),
        ],
      }}, clRows);
    }}
    addThresholdBox(clBox, "db", "cl", "hide within ±", "%", "Codelength threshold in percent");
  }};
  buildCl();

  // Runtime and peak RAM: ratio to the reference on a log axis.
  for (const [metric, name, key, lower] of [["avg_runtime_s", "Runtime", "rt", "runtime"], ["avg_peak_ram_mb", "Peak RAM", "ram", "peak RAM"]]) {{
    const unit = UNITS[metric];
    const get = ratio(metric);
    const th = thresholds.db.value[key];
    const dev = (v, i) => (get(v, i) == null ? null : Math.abs(get(v, i) - 1));
    const mag = (v, i) => (get(v, i) == null ? null : Math.abs(Math.log(get(v, i))));
    const rows = dumbbellRows(keep, others, dev, mag, th);
    const box = addBox(container, true);
    const title = `${{name}} ratio (× ${{ref}}) · ${{shownOf(rows)}}`;
    if (!rows.length) {{
      emptyChartBox(box, title, `No network's ${{lower}} differs from Infomap ${{ref}} by more than 1 ± ${{th}}×.`);
    }} else {{
      buildDumbbell(box, {{
        key: `db:${{metric}}`,
        title,
        versions,
        ref,
        get,
        center: 1,
        scale: "log",
        tick: (v) => (logTick(v) ? `${{logTick(v)}}×` : ""),
        tip: (v, i, x) => `${{formatValue(value(metric, v, i))}} ${{unit}}${{v === ref ? "" : ` (${{formatRatio(x)}})`}}`,
        tableColumns: [
          {{ label: `${{name}} ${{ref}} (${{unit}})`, get: (r) => value(metric, ref, r.i) }},
          ...others.flatMap((v) => [
            {{ label: `${{name}} ${{v}} (${{unit}})`, get: (r) => value(metric, v, r.i) }},
            {{ label: `${{name}} ratio ${{v}}/${{ref}}`, get: (r) => get(v, r.i) }},
          ]),
        ],
      }}, rows);
    }}
    addThresholdBox(box, "db", key, "hide within 1 ±", "×", `${{name}} ratio threshold`);
  }}

  restoreThresholdFocus("db");
}}

// "Version comparison": every version against the reference, networks along
// the x-axis. Four charts, each with its own threshold box (networks where
// every version is within it are left out) and sorted as chosen in the
// section header by its own values.
function renderCompare(keep) {{
  const container = document.getElementById("compare-charts");
  const ref = refVersion();
  const others = CHART_DATA.versions.filter((v) => v !== ref);
  document.getElementById("compare-note").textContent =
    `each version relative to Infomap ${{ref}} (change it under “Compare against”)`;
  if (!others.length) {{
    container.innerHTML = '<p class="empty">Only one Infomap version in the data — nothing to compare.</p>';
    return;
  }}
  const th = thresholds.cmp.value;
  const order = document.getElementById("cmp-order").value;
  const checkBoth = (v) => [v, ref];
  const shownOf = (rows) => `${{rows.length}} of ${{keep.length}} networks`;
  const pick = (dev, mag, threshold) =>
    dumbbellRows(keep, others, dev, mag, threshold, order).map((r) => [r.label, r.i]);
  const abs = (f) => (v, i) => {{
    const d = f(v, i);
    return d == null ? null : Math.abs(d);
  }};
  // One chart (or its empty message) with its threshold box in the header.
  const chartBox = (wide, rows, spec, empty, thKey, before, after, label) => {{
    const box = addBox(container, wide);
    if (rows.length) buildNetworkChart(box, {{ ...spec, versions: others, checkVersions: checkBoth }}, rows);
    else emptyChartBox(box, spec.title, empty);
    addThresholdBox(box, "cmp", thKey, before, after, label);
  }};

  const bits = (v, i) => {{
    const a = value("avg_codelength", v, i);
    const b = value("avg_codelength", ref, i);
    return a != null && b != null ? a - b : null;
  }};
  const pct = (v, i) => {{
    const d = bits(v, i);
    const b = value("avg_codelength", ref, i);
    return d != null && b > 0 ? (100 * d) / b : null;
  }};
  const sign = (x) => (x > 0 ? "+" : x < 0 ? "−" : "±");
  const codelengthColumns = [
    {{ label: `Avg codelength ${{ref}}`, get: (r) => value("avg_codelength", ref, r.i) }},
    ...others.flatMap((v) => [
      {{ label: `Avg codelength ${{v}}`, get: (r) => value("avg_codelength", v, r.i) }},
      {{ label: `${{v}} − ${{ref}} (bits)`, get: (r) => bits(v, r.i) }},
      {{ label: `${{v}} − ${{ref}} (%)`, get: (r) => pct(v, r.i) }},
    ]),
  ];

  // Codelength difference in bits.
  const bitsRows = pick(abs(bits), abs(bits), th.bits);
  chartBox(true, bitsRows, {{
    key: "cmp:diff",
    title: `Codelength difference (bits, vs ${{ref}}) · ${{shownOf(bitsRows)}}`,
    get: bits,
    refLine: 0,
    tip: (v, i, y) => {{
      const p = pct(v, i);
      const rel = p == null ? "" : ` (${{sign(p)}}${{Math.abs(p).toFixed(3)}}%)`;
      return `${{formatDiff(y)}} bits${{rel}} (${{formatValue(value("avg_codelength", v, i))}} vs ${{formatValue(value("avg_codelength", ref, i))}})`;
    }},
    tableColumns: codelengthColumns,
  }}, `No network differs from Infomap ${{ref}} by more than ±${{th.bits}} bits in codelength.`,
  "bits", "hide within ±", "bits", "Codelength threshold in bits");

  // Codelength difference relative to the reference codelength (%).
  const pctRows = pick(abs(pct), abs(pct), th.pct);
  chartBox(true, pctRows, {{
    key: "cmp:pct",
    title: `Codelength difference (% vs ${{ref}}) · ${{shownOf(pctRows)}}`,
    get: pct,
    refLine: 0,
    tick: (v) => `${{+(+v).toPrecision(3)}}%`,
    tip: (v, i, y) =>
      `${{sign(y)}}${{Math.abs(y).toFixed(3)}}% (${{formatDiff(bits(v, i))}} bits; ${{formatValue(value("avg_codelength", v, i))}} vs ${{formatValue(value("avg_codelength", ref, i))}})`,
    tableColumns: codelengthColumns,
  }}, `No network differs from Infomap ${{ref}} by more than ±${{th.pct}}% in codelength.`,
  "pct", "hide within ±", "%", "Codelength threshold in percent");

  // Runtime and peak RAM: ratio to the reference (log axis).
  for (const [metric, name, key, lower] of [["avg_runtime_s", "Runtime", "rt", "runtime"], ["avg_peak_ram_mb", "Peak RAM", "ram", "peak RAM"]]) {{
    const unit = UNITS[metric];
    const ratio = (v, i) => {{
      const a = value(metric, v, i);
      const b = value(metric, ref, i);
      return a > 0 && b > 0 ? a / b : null;
    }};
    const dev = (v, i) => (ratio(v, i) == null ? null : Math.abs(ratio(v, i) - 1));
    const mag = (v, i) => (ratio(v, i) == null ? null : Math.abs(Math.log(ratio(v, i))));
    const rows = pick(dev, mag, th[key]);
    chartBox(false, rows, {{
      key: `cmp:${{metric}}`,
      title: `${{name}} ratio (× ${{ref}}) · ${{shownOf(rows)}}`,
      get: ratio,
      log: true,
      refLine: 1,
      tick: (v) => (logTick(v) ? `${{logTick(v)}}×` : ""),
      tip: (v, i, y) => `${{formatRatio(y)}} (${{formatValue(value(metric, v, i))}} vs ${{formatValue(value(metric, ref, i))}} ${{unit}})`,
      tableColumns: [
        {{ label: `${{name}} ${{ref}} (${{unit}})`, get: (r) => value(metric, ref, r.i) }},
        ...others.flatMap((v) => [
          {{ label: `${{name}} ${{v}} (${{unit}})`, get: (r) => value(metric, v, r.i) }},
          {{ label: `${{name}} ratio ${{v}}/${{ref}}`, get: (r) => ratio(v, r.i) }},
        ]),
      ],
    }}, `No network's ${{lower}} differs from Infomap ${{ref}} by more than 1 ± ${{th[key]}}×.`,
    key, "hide within 1 ±", "×", `${{name}} ratio threshold`);
  }}
  restoreThresholdFocus("cmp");
}}

// ------------------------------------------------------------------ PCA
// "Network features (PCA)": principal component analysis of the network
// properties, computed in the page for the networks that match the filters.
// Each property is transformed (CHART_DATA.pcaFeatures: log for sizes),
// missing values get the property's median, and all are standardised
// (mean 0, standard deviation 1), so each counts equally. The components are
// the eigenvectors of the properties' correlation matrix, largest eigenvalue
// first; a network's score on a component is its standardised values
// weighted by that eigenvector. Loadings are the correlations of each
// property with each component (eigenvector × √eigenvalue, between −1 and 1).

// Size-like properties ("Without size" leaves them out).
const PCA_SIZE = new Set(["net:nodes", "net:edges", "net:density", "feat:max_degree", "feat:components", "feat:self_loops"]);
const PCA_MAX_PCS = 10;
const pcaState = {{
  features: null,  // Set of chosen axis keys (null: all, on first render)
  x: 0,            // component on the horizontal axis (0 = PC1)
  y: 1,
  color: "source", // "source" | "directed" | "domain" | an axis key (continuous)
  domain: null,    // the highlighted domain with color "domain"
  arrows: true,
}};

// [{{key, label, transform, get(label)}}] for the PCA properties in the data.
function pcaFeatureList() {{
  const cols = new Set((CHART_DATA.featureColumns || []).map(([c]) => c));
  return (CHART_DATA.pcaFeatures || [])
    .filter(([key]) => !key.startsWith("feat:") || cols.has(key.slice(5)))
    .map(([key, transform, fill]) => {{
      const col = key.slice(key.indexOf(":") + 1);
      const feats = (l) => CHART_DATA.features[l] || {{}};
      const raw = (l) => (key.startsWith("net:") ? CHART_DATA.info[l][col] : feats(l)[col]);
      const get = (l) => {{
        let v = raw(l);
        if ((v == null || v === "") && fill != null && !CHART_DATA.info[l].directed) {{
          v = typeof fill === "number" ? fill : feats(l)[fill];
        }}
        return v == null || v === "" || !Number.isFinite(+v) ? null : +v;
      }};
      return {{ key, label: axisOption(key)[2], transform, get }};
    }});
}}

// Eigenvalues and eigenvectors of a symmetric matrix (cyclic Jacobi), largest first.
function symmetricEigen(matrix) {{
  const p = matrix.length;
  const a = matrix.map((row) => row.slice());
  const v = a.map((_, i) => a.map((_, j) => (i === j ? 1 : 0)));
  for (let sweep = 0; sweep < 100; sweep++) {{
    let off = 0;
    for (let i = 0; i < p; i++) for (let j = i + 1; j < p; j++) off += a[i][j] ** 2;
    if (off < 1e-24) break;
    for (let i = 0; i < p; i++) {{
      for (let j = i + 1; j < p; j++) {{
        if (Math.abs(a[i][j]) < 1e-300) continue;
        const theta = (a[j][j] - a[i][i]) / (2 * a[i][j]);
        const t = (theta >= 0 ? 1 : -1) / (Math.abs(theta) + Math.sqrt(theta * theta + 1));
        const c = 1 / Math.sqrt(t * t + 1);
        const sn = t * c;
        for (let k = 0; k < p; k++) {{
          const aki = a[k][i], akj = a[k][j];
          a[k][i] = c * aki - sn * akj;
          a[k][j] = sn * aki + c * akj;
        }}
        for (let k = 0; k < p; k++) {{
          const aik = a[i][k], ajk = a[j][k];
          a[i][k] = c * aik - sn * ajk;
          a[j][k] = sn * aik + c * ajk;
        }}
        for (let k = 0; k < p; k++) {{
          const vki = v[k][i], vkj = v[k][j];
          v[k][i] = c * vki - sn * vkj;
          v[k][j] = sn * vki + c * vkj;
        }}
      }}
    }}
  }}
  return a.map((_, i) => ({{ value: a[i][i], vector: v.map((row) => row[i]) }})).sort((x, y) => y.value - x.value);
}}

// PCA of the networks *labels* on the properties *feats*.
// Returns {{features, scores[network][pc], loadings[feature][pc], shares[pc],
// imputed: [[label, count]], dropped: [label]}}.
function computePca(labels, feats) {{
  const n = labels.length;
  const columns = [];
  const imputed = [];
  const dropped = [];
  for (const f of feats) {{
    const vals = labels.map((l) => {{
      const v = f.get(l);
      if (v == null) return null;
      if (f.transform === "log") return v > 0 ? Math.log10(v) : null;
      if (f.transform === "log1p") return v >= 0 ? Math.log10(1 + v) : null;
      if (f.transform === "asinh") return Math.asinh(v);
      return v;
    }});
    const present = vals.filter((v) => v != null);
    if (!present.length) {{
      dropped.push(f.label);
      continue;
    }}
    const fill = median(present);
    const filled = vals.map((v) => (v == null ? fill : v));
    if (present.length < n) imputed.push([f.label, n - present.length]);
    const mean = filled.reduce((a, b) => a + b, 0) / n;
    const sd = Math.sqrt(filled.reduce((a, b) => a + (b - mean) ** 2, 0) / (n - 1));
    if (!(sd > 1e-12)) {{
      dropped.push(f.label);  // the same value for every network: no information
      continue;
    }}
    columns.push({{ f, z: filled.map((v) => (v - mean) / sd) }});
  }}
  const p = columns.length;
  const corr = columns.map((ci) => columns.map((cj) => ci.z.reduce((acc, v, r) => acc + v * cj.z[r], 0) / (n - 1)));
  const eig = symmetricEigen(corr);
  // Sign: each component's largest loading points the positive way, so the
  // picture does not flip between filter changes for no reason.
  for (const e of eig) {{
    const big = e.vector.reduce((b, v) => (Math.abs(v) > Math.abs(b) ? v : b), 0);
    if (big < 0) e.vector = e.vector.map((v) => -v);
  }}
  const total = eig.reduce((a, e) => a + Math.max(0, e.value), 0) || 1;
  const scores = labels.map((_, r) => eig.map((e) => e.vector.reduce((acc, w, j) => acc + w * columns[j].z[r], 0)));
  const loadings = columns.map((_, j) => eig.map((e) => e.vector[j] * Math.sqrt(Math.max(0, e.value))));
  return {{
    features: columns.map((c) => c.f),
    scores,
    loadings,
    shares: eig.map((e) => Math.max(0, e.value) / total),
    imputed,
    dropped,
  }};
}}

function pcaIsDark() {{
  const hex = palette().surface.replace("#", "");
  if (hex.length < 6) return false;
  const [r, g, b] = [0, 2, 4].map((k) => parseInt(hex.slice(k, k + 2), 16));
  return 0.2126 * r + 0.7152 * g + 0.0722 * b < 128;
}}

// Sequential blue ramp (references/palette.md), from low to high: light mode
// from step 250 (still visible on the surface) to 700; dark mode from step 600
// to 100, so a higher value always stands out more from the surface.
const PCA_RAMP_LIGHT = ["#86b6ef", "#6da7ec", "#5598e7", "#3987e5", "#2a78d6", "#256abf", "#1c5cab", "#184f95", "#104281", "#0d366b"];
const PCA_RAMP_DARK = ["#184f95", "#1c5cab", "#256abf", "#2a78d6", "#3987e5", "#5598e7", "#6da7ec", "#86b6ef", "#9ec5f4", "#b7d3f6", "#cde2fb"];

// Point colours for the chosen "Colour by": {{name, color(label) (null: no
// value, drawn hollow), value(label) (for tooltip/table), rank(label) (drawn
// later = on top), legend (element), continuous}}.
function pcaColorer(labels, index) {{
  const mode = pcaState.color;
  const legend = document.createElement("div");
  const item = (color, text, count) =>
    `<span class="win-item"><span class="win-swatch" style="background:${{color}}"></span>${{text}} <b>${{count}}</b></span>`;
  if (mode === "source" || mode === "directed" || mode === "domain") {{
    legend.className = "win-legend";
    let name, value, color, rank;
    if (mode === "source") {{
      name = "Source";
      value = (l) => sourceOf(l);
      color = (l) => sourceColor(sourceOf(l));
      rank = () => 0;
    }} else if (mode === "directed") {{
      name = "Directed";
      value = (l) => (CHART_DATA.info[l].directed ? "directed" : "undirected");
      const c = {{ directed: cssVar("--ver-1"), undirected: cssVar("--ver-2") }};
      color = (l) => c[value(l)];
      rank = () => 0;
    }} else {{
      name = "Domain";
      value = (l) => (CHART_DATA.features[l] || {{}}).domain || "(none)";
      const on = cssVar("--ver-1");
      const off = cssVar("--win-tie");
      color = (l) => (value(l) === pcaState.domain ? on : withAlpha(off, 0.55));
      rank = (l) => (value(l) === pcaState.domain ? 1 : 0);
    }}
    const counts = new Map();
    for (const l of labels) counts.set(value(l), (counts.get(value(l)) || 0) + 1);
    if (mode === "domain") {{
      const inside = counts.get(pcaState.domain) || 0;
      legend.innerHTML = item(cssVar("--ver-1"), pcaState.domain, inside) + item(cssVar("--win-tie"), "other domains", labels.length - inside);
    }} else {{
      legend.innerHTML = [...counts]
        .sort((a, b) => b[1] - a[1])
        .map(([v, k]) => item(mode === "source" ? sourceColor(v) : color(labels.find((l) => value(l) === v)), v, k))
        .join("");
    }}
    return {{ name, value, color, rank, legend, continuous: false }};
  }}
  // A quantity: colour by its rank among the shown networks (robust to
  // skewed values), in ten-ish steps of one hue.
  const [, , name, get] = axisOption(mode);
  const raw = new Map(labels.map((l) => [l, get(l, index.get(l))]));
  const ok = labels.filter((l) => raw.get(l) != null && Number.isFinite(+raw.get(l)));
  const okSet = new Set(ok);
  const sorted = ok.map((l) => +raw.get(l)).sort((a, b) => a - b);
  const ramp = pcaIsDark() ? PCA_RAMP_DARK : PCA_RAMP_LIGHT;
  const pct = (v) => {{
    if (sorted.length < 2) return 0.5;
    let lo = 0, hi = sorted.length;
    while (lo < hi) {{
      const mid = (lo + hi) >> 1;
      if (sorted[mid] < v) lo = mid + 1;
      else hi = mid;
    }}
    let up = lo;
    while (up < sorted.length && sorted[up] === v) up++;
    return ((lo + up - 1) / 2) / (sorted.length - 1);
  }};
  const value = (l) => (okSet.has(l) ? +raw.get(l) : null);
  const color = (l) => {{
    const v = value(l);
    return v == null ? null : ramp[Math.min(ramp.length - 1, Math.floor(pct(v) * ramp.length))];
  }};
  legend.className = "pca-scale";
  const q = (f) => (sorted.length ? sorted[Math.round(f * (sorted.length - 1))] : null);
  legend.innerHTML = `
    <span class="pca-ramp" style="background:linear-gradient(to right, ${{ramp.join(", ")}})"></span>
    <span class="pca-ramp-labels"><span>${{formatValue(q(0))}}</span><span>median ${{formatValue(q(0.5))}}</span><span>${{formatValue(q(1))}}</span></span>
    <span>${{escapeHtml(name)}} — colour by rank among the ${{ok.length}} networks with a value${{
      ok.length < labels.length ? `; ${{labels.length - ok.length}} without a value drawn hollow` : ""
    }}</span>`;
  return {{ name, value, color, rank: (l) => (value(l) == null ? -1 : pct(value(l))), legend, continuous: true }};
}}

// Chart box with a title and a PNG button (charts that list no networks).
function simpleFrame(box, title, height) {{
  box.innerHTML = `
    <div class="chart-head">
      <h2>${{title}}</h2>
      <button data-export title="Download this chart as PNG">PNG</button>
    </div>
    <div class="canvas-wrap"${{height ? ` style="height:${{height}}px"` : ""}}><canvas></canvas></div>`;
  return box.querySelector("canvas");
}}

// A PCA control changed: carry the zoomed map's networks over, then redraw.
function pcaChange(apply) {{
  const map = charts.find((c) => c.$table?.key === "pca");
  const changed = map ? carryFromZoom(map) : false;
  apply();
  changed ? applyFilter() : renderPca();
}}

function renderPcaControls() {{
  const box = document.getElementById("pca-controls");
  if (!box) return;
  const feats = pcaFeatureList();
  if (!pcaState.features) pcaState.features = new Set(feats.map((f) => f.key));
  const domains = [...new Set(Object.values(CHART_DATA.features || {{}}).map((f) => f.domain).filter(Boolean))].sort();
  pcaState.domain ??= domains[0] || null;

  const groups = new Map([["Categories", [["source", "Source"], ["directed", "Directed / undirected"]]]]);
  if (domains.length) groups.get("Categories").push(["domain", "Domain (one highlighted)"]);
  for (const [key, group, label] of axisOptions()) {{
    if (!/^(net|feat|var):/.test(key)) continue;
    if (!groups.has(group)) groups.set(group, []);
    groups.get(group).push([key, label]);
  }}
  const colorOptions = [...groups]
    .map(([g, opts]) => `<optgroup label="${{g}}">${{opts.map(([k, l]) => `<option value="${{k}}" ${{k === pcaState.color ? "selected" : ""}}>${{l}}</option>`).join("")}}</optgroup>`)
    .join("");
  box.innerHTML = `
    <div class="pca-row">
      <label>Horizontal <select id="pca-x"></select></label>
      <label>Vertical <select id="pca-y"></select></label>
      <label>Colour by <select id="pca-color">${{colorOptions}}</select></label>
      <label id="pca-domain-wrap" ${{pcaState.color === "domain" ? "" : "hidden"}}>Highlight
        <select id="pca-domain">${{domains.map((d) => `<option ${{d === pcaState.domain ? "selected" : ""}}>${{d}}</option>`).join("")}}</select></label>
      <label><input id="pca-arrows" type="checkbox" ${{pcaState.arrows ? "checked" : ""}} /> Feature arrows</label>
    </div>
    <fieldset class="pca-features">
      <legend>Properties in the PCA
        <button type="button" data-pca-set="all">All</button>
        <button type="button" data-pca-set="nosize" title="Leave out ${{feats.filter((f) => PCA_SIZE.has(f.key)).map((f) => f.label).join(", ")}}">Without size</button>
        <button type="button" data-pca-set="none">None</button>
      </legend>
    </fieldset>`;
  const fieldset = box.querySelector(".pca-features");
  for (const f of feats) {{
    const wrap = document.createElement("span");
    wrap.className = "pca-feature";
    const how = f.transform === "log" ? " (log)" : f.transform === "log1p" ? " (log 1+x)" : f.transform === "asinh" ? " (asinh)" : "";
    wrap.innerHTML = `<label><input type="checkbox" value="${{f.key}}" ${{pcaState.features.has(f.key) ? "checked" : ""}} /> ${{f.label}}${{how}}</label>`;
    const key = propHelpKey(f.key);
    if (key) wrap.appendChild(propHelpButton(key));
    fieldset.appendChild(wrap);
  }}

  fieldset.addEventListener("change", (e) => {{
    if (e.target.type !== "checkbox") return;
    pcaChange(() => {{
      if (e.target.checked) pcaState.features.add(e.target.value);
      else pcaState.features.delete(e.target.value);
    }});
  }});
  fieldset.querySelectorAll("[data-pca-set]").forEach((b) =>
    b.addEventListener("click", () => {{
      const set = b.dataset.pcaSet;
      pcaChange(() => {{
        pcaState.features = new Set(
          feats.filter((f) => set === "all" || (set === "nosize" && !PCA_SIZE.has(f.key))).map((f) => f.key),
        );
        fieldset.querySelectorAll("input[type=checkbox]").forEach((c) => (c.checked = pcaState.features.has(c.value)));
      }});
    }}),
  );
  const on = (id, fn) => document.getElementById(id).addEventListener("change", (e) => pcaChange(() => fn(e.target)));
  on("pca-x", (t) => (pcaState.x = +t.value));
  on("pca-y", (t) => (pcaState.y = +t.value));
  on("pca-color", (t) => {{
    pcaState.color = t.value;
    document.getElementById("pca-domain-wrap").hidden = t.value !== "domain";
  }});
  on("pca-domain", (t) => (pcaState.domain = t.value));
  on("pca-arrows", (t) => (pcaState.arrows = t.checked));
}}

function renderPca() {{
  const container = document.getElementById("pca-charts");
  if (!container) return;
  clearCharts(container);
  const index = new Map(orderedDatasets().map(([l, i]) => [l, i]));
  const labels = [...index.keys()].filter((l) => CHART_DATA.features[l]);
  const feats = pcaFeatureList().filter((f) => pcaState.features.has(f.key));
  const empty = (text) => (container.innerHTML = `<p class="empty">${{text}}</p>`);
  if (feats.length < 2) return empty("Choose at least two properties.");
  if (labels.length < 3) return empty("Fewer than 3 networks with network properties match the filters.");
  const pca = computePca(labels, feats);
  if (pca.features.length < 2) return empty("Fewer than two of the chosen properties vary between these networks.");

  const shown = Math.min(PCA_MAX_PCS, pca.features.length);
  pcaState.x = Math.min(pcaState.x, shown - 1);
  pcaState.y = Math.min(pcaState.y, shown - 1);
  const X = pcaState.x;
  const Y = pcaState.y;
  const pct = (k) => `${{(100 * pca.shares[k]).toFixed(1)}}%`;
  for (const [id, k] of [["pca-x", X], ["pca-y", Y]]) {{
    document.getElementById(id).innerHTML = pca.shares
      .slice(0, shown)
      .map((_, j) => `<option value="${{j}}" ${{j === k ? "selected" : ""}}>PC${{j + 1}} (${{pct(j)}})</option>`)
      .join("");
  }}

  const {{ ink, primary, border, surface }} = palette();
  const colorer = pcaColorer(labels, index);
  const row = new Map(labels.map((l, r) => [l, r]));
  const points = labels
    .map((l) => ({{ x: pca.scores[row.get(l)][X], y: pca.scores[row.get(l)][Y], label: l, i: index.get(l), c: colorer.color(l) }}))
    .sort((a, b) => carried(a.label) - carried(b.label) || colorer.rank(a.label) - colorer.rank(b.label));

  // --- the map
  const box = addBox(container, true);
  box.classList.add("pca-map");
  const title = `Networks on PC${{X + 1}} and PC${{Y + 1}}`;
  const canvas = chartFrame(box, title, null);
  const reach = 0.85 * Math.min(...[X, Y].map((k) => Math.max(...pca.scores.map((s) => Math.abs(s[k]))) || 1));
  const arrows = pca.features
    .map((f, j) => ({{ label: f.label, a: pca.loadings[j][X], b: pca.loadings[j][Y] }}))
    .map((o) => ({{ ...o, len: Math.hypot(o.a, o.b) }}))
    .sort((p, q) => q.len - p.len)
    .slice(0, 8);
  const arrowPlugin = {{
    id: "pcaArrows",
    afterDatasetsDraw(chart) {{
      if (!pcaState.arrows || X === Y) return;
      const {{ ctx, chartArea: area, scales: {{ x: sx, y: sy }} }} = chart;
      ctx.save();
      ctx.beginPath();
      ctx.rect(area.left, area.top, area.right - area.left, area.bottom - area.top);
      ctx.clip();
      const ox = sx.getPixelForValue(0);
      const oy = sy.getPixelForValue(0);
      ctx.font = "12px system-ui, sans-serif";
      for (const o of arrows) {{
        const px = sx.getPixelForValue(o.a * reach);
        const py = sy.getPixelForValue(o.b * reach);
        const ang = Math.atan2(py - oy, px - ox);
        ctx.strokeStyle = primary;
        ctx.fillStyle = primary;
        ctx.lineWidth = 1.5;
        ctx.beginPath();
        ctx.moveTo(ox, oy);
        ctx.lineTo(px, py);
        ctx.stroke();
        ctx.beginPath();
        ctx.moveTo(px, py);
        ctx.lineTo(px - 8 * Math.cos(ang - 0.4), py - 8 * Math.sin(ang - 0.4));
        ctx.lineTo(px - 8 * Math.cos(ang + 0.4), py - 8 * Math.sin(ang + 0.4));
        ctx.closePath();
        ctx.fill();
        const tx = px + 6 * Math.cos(ang);
        const ty = py + 6 * Math.sin(ang) + 4;
        haloText(ctx, o.label, tx, ty, Math.cos(ang) >= 0 ? "left" : "right", primary);
      }}
      ctx.restore();
    }},
  }};
  const chart = new Chart(canvas, {{
    type: "scatter",
    data: {{
      datasets: [{{
        label: "networks",
        data: points,
        pointRadius: (ctx) => (ctx.raw?.label === selectedNetwork ? 7 : ctx.raw && !carried(ctx.raw.label) ? 3 : 4.5),
        pointHoverRadius: 7,
        pointBackgroundColor: (ctx) => {{
          const c = ctx.raw?.c;
          if (c == null) return surface;
          return ctx.raw && !carried(ctx.raw.label) ? withAlpha(c.slice(0, 7), 0.15) : c;
        }},
        pointBorderColor: (ctx) => (ctx.raw?.label === selectedNetwork ? primary : ctx.raw?.c == null ? ink : surface),
        pointBorderWidth: (ctx) => (ctx.raw?.label === selectedNetwork ? 2.5 : ctx.raw?.c == null ? 1.5 : 1),
        pointHoverBorderColor: primary,
      }}],
    }},
    plugins: [arrowPlugin],
    options: {{
      responsive: true,
      maintainAspectRatio: false,
      animation: false,
      interaction: {{ mode: "nearest", intersect: false }},
      plugins: {{
        legend: {{ display: false }},
        tooltip: {{
          callbacks: {{
            title: (items) => (items.length ? items[0].raw.label : ""),
            afterTitle: (items) => {{
              if (!items.length) return "";
              const info = CHART_DATA.info[items[0].raw.label];
              return `${{formatCount(info.nodes)}} nodes · ${{formatCount(info.edges)}} edges · ${{info.directed ? "directed" : "undirected"}}`;
            }},
            label: (item) => {{
              const v = colorer.value(item.raw.label);
              return [
                `PC${{X + 1}}: ${{item.raw.x.toFixed(2)}} · PC${{Y + 1}}: ${{item.raw.y.toFixed(2)}}`,
                `${{colorer.name}}: ${{v == null ? "no value" : typeof v === "number" ? formatValue(v) : v}}`,
              ];
            }},
            labelColor: (item) => ({{ borderColor: surface, backgroundColor: item.raw.c ?? surface }}),
          }},
        }},
        zoom: zoomOptions(),
      }},
      scales: {{
        x: {{ grid: {{ color: border }}, ticks: {{ color: ink }}, title: {{ display: true, text: `PC${{X + 1}} (${{pct(X)}} of the variation)`, color: ink }} }},
        y: {{ grid: {{ color: border }}, ticks: {{ color: ink }}, title: {{ display: true, text: `PC${{Y + 1}} (${{pct(Y)}})`, color: ink }} }},
      }},
    }},
  }});
  const labelAt = (e) => {{
    const hit = chart.getElementsAtEventForMode(e, "nearest", {{ intersect: false }}, false);
    return hit.length ? points[hit[0].index].label : null;
  }};
  chart.$table = {{
    key: "pca",
    title,
    columns: [
      {{ label: `PC${{X + 1}}`, get: (r) => r.p.x }},
      {{ label: `PC${{Y + 1}}`, get: (r) => r.p.y }},
      ...(["source", "directed"].includes(pcaState.color) ? [] : [{{ label: colorer.name, get: (r) => colorer.value(r.label) }}]),
    ],
    rows: () => {{
      const {{ x, y }} = chart.scales;
      return points
        .filter((p) => p.x >= x.min && p.x <= x.max && p.y >= y.min && p.y <= y.max)
        .map((p) => ({{ label: p.label, i: p.i, p }}));
    }},
  }};
  attachInteractions(chart, box, title, labelAt, null);
  box.appendChild(colorer.legend);

  // --- loadings of the two shown components
  for (const k of X === Y ? [X] : [X, Y]) {{
    const lbox = addBox(container, false);
    const order = pca.features.map((f, j) => ({{ label: f.label, v: pca.loadings[j][k] }})).sort((a, b) => Math.abs(b.v) - Math.abs(a.v));
    const ltitle = `What PC${{k + 1}} means: correlation of each property with it`;
    const lcanvas = simpleFrame(lbox, ltitle, Math.max(220, 26 * order.length + 60));
    const pos = cssVar("--div-pos");
    const neg = cssVar("--div-neg");
    const lchart = new Chart(lcanvas, {{
      type: "bar",
      data: {{
        labels: order.map((o) => o.label),
        datasets: [{{
          data: order.map((o) => o.v),
          backgroundColor: order.map((o) => (o.v >= 0 ? pos : neg)),
          borderRadius: 4,
          maxBarThickness: 16,
        }}],
      }},
      options: {{
        indexAxis: "y",
        responsive: true,
        maintainAspectRatio: false,
        animation: false,
        plugins: {{
          legend: {{ display: false }},
          tooltip: {{
            callbacks: {{
              label: (item) =>
                `${{item.raw >= 0 ? "+" : "−"}}${{Math.abs(item.raw).toFixed(2)}}: networks with a ${{item.raw >= 0 ? "higher" : "lower"}} value lie further ${{k === X ? "right" : "up"}} on PC${{k + 1}}`,
            }},
          }},
        }},
        scales: {{
          x: {{ min: -1, max: 1, grid: {{ color: border }}, ticks: {{ color: ink }}, title: {{ display: true, text: "correlation with the component (−1 … +1)", color: ink }} }},
          y: {{ grid: {{ display: false }}, ticks: {{ color: primary, autoSkip: false }} }},
        }},
      }},
    }});
    lbox.querySelector("[data-export]").addEventListener("click", () => exportPng(lchart, ltitle));
    charts.push(lchart);
  }}

  // --- explained variation per component
  const vbox = addBox(container, X === Y);
  const vtitle = "How much of the variation each component captures";
  const vcanvas = simpleFrame(vbox, vtitle, 260);
  let cum = 0;
  const cumulative = pca.shares.slice(0, shown).map((v) => (cum += v));
  const vchart = new Chart(vcanvas, {{
    type: "bar",
    data: {{
      labels: pca.shares.slice(0, shown).map((_, j) => `PC${{j + 1}}`),
      datasets: [{{
        data: pca.shares.slice(0, shown).map((v) => 100 * v),
        backgroundColor: pca.shares.slice(0, shown).map((_, j) => (j === X || j === Y ? cssVar("--ver-1") : withAlpha(cssVar("--ver-1"), 0.45))),
        borderRadius: 4,
        maxBarThickness: 36,
      }}],
    }},
    options: {{
      responsive: true,
      maintainAspectRatio: false,
      animation: false,
      plugins: {{
        legend: {{ display: false }},
        tooltip: {{
          callbacks: {{
            label: (item) => `${{item.raw.toFixed(1)}}% of the variation · PC1–PC${{item.dataIndex + 1}} together ${{(100 * cumulative[item.dataIndex]).toFixed(1)}}%`,
          }},
        }},
      }},
      scales: {{
        x: {{ grid: {{ display: false }}, ticks: {{ color: ink }} }},
        y: {{ beginAtZero: true, grid: {{ color: border }}, ticks: {{ color: ink, callback: (v) => `${{v}}%` }}, title: {{ display: true, text: "share of the variation", color: ink }} }},
      }},
    }},
  }});
  vbox.querySelector("[data-export]").addEventListener("click", () => exportPng(vchart, vtitle));
  charts.push(vchart);

  // --- note
  const note = document.createElement("p");
  note.className = "win-note win-note-shared";
  const parts = [
    `${{labels.length}} networks, ${{pca.features.length}} properties (log where marked; each standardised to mean 0 and standard deviation 1).`,
    `PC${{X + 1}} and PC${{Y + 1}} together capture ${{(100 * (pca.shares[X] + (X === Y ? 0 : pca.shares[Y]))).toFixed(1)}}% of the variation.`,
    "Undirected networks count as reciprocity 1 and largest strong component share = largest component share.",
  ];
  if (pca.imputed.length) parts.push(`Missing values set to the property's median: ${{pca.imputed.map(([l, c]) => `${{l}} (${{c}})`).join(", ")}}.`);
  if (pca.dropped.length) parts.push(`Left out (the same value for all these networks): ${{pca.dropped.join(", ")}}.`);
  if (colorer.continuous) {{
    const ok = labels.filter((l) => colorer.value(l) != null);
    if (ok.length >= 3) {{
      const rho = (k) => spearman(ok.map((l) => pca.scores[row.get(l)][k]), ok.map((l) => colorer.value(l))).toFixed(2);
      parts.push(`Spearman ρ of ${{colorer.name}} with PC${{X + 1}}: ${{rho(X)}}${{X === Y ? "" : `, with PC${{Y + 1}}: ${{rho(Y)}}`}} (±1: strong monotone relation, 0: none).`);
    }}
  }}
  if (pcaState.arrows) parts.push("Arrows: the 8 properties with the largest loadings on these two components (scaled to the plot).");
  note.textContent = parts.join(" ");
  container.appendChild(note);
}}

function addBox(container, wide) {{
  const box = document.createElement("div");
  box.className = wide ? "chart-box wide" : "chart-box";
  container.appendChild(box);
  return box;
}}

function renderCharts() {{
  const containers = ["charts", "compare-charts", "dumbbell-charts", "scaling-charts", "winmap-charts", "runs-charts", "runmap-charts", "noise-charts", "rel-charts", "pca-charts"]
    .map((id) => document.getElementById(id))
    .filter(Boolean);
  if (!CHART_DATA.datasets || !CHART_DATA.datasets.length) return;

  charts.forEach((c) => c.destroy());
  charts.length = 0;
  containers.forEach((c) => (c.innerHTML = ""));

  const keep = orderedDatasets();
  renderSummary(keep);
  if (!keep.length) {{
    containers[0].innerHTML = '<p class="empty">No networks match the current filters.</p>';
    return;
  }}
  const [perNetwork, scaling] = ["charts", "scaling-charts"].map((id) => document.getElementById(id));

  // Per network: the measured averages.
  for (const {{ key, title }} of METRICS) {{
    const box = addBox(perNetwork, key === METRICS[0].key);
    const build = () =>
      buildNetworkChart(box, {{
        key: `net:${{key}}`,
        title,
        versions: CHART_DATA.versions,
        get: (v, i) => value(key, v, i),
        points: true,
        underlay: versionSegments,
        log: LOG_METRICS.has(key) && logScale[key],
        logSwitch: LOG_METRICS.has(key) ? (on) => {{ logScale[key] = on; build(); }} : null,
        tip: (v, i, y) => {{
          let text = formatValue(y);
          if (key === SPREAD_METRIC) {{
            const std = CHART_DATA.spread.std[v][i];
            const min = CHART_DATA.spread.min[v][i];
            if (std != null) text += ` (± ${{formatValue(std)}}, best ${{formatValue(min)}})`;
          }}
          return text;
        }},
        checkVersions: (v) => [v],
      }}, keep);
    build();
  }}

  renderCompare(keep);
  renderDumbbells(keep);
  renderWinMap();

  // Scaling with network size.
  buildScalingChart(addBox(scaling, false), "avg_runtime_s", "Runtime vs size", keep);
  buildScalingChart(addBox(scaling, false), "avg_peak_ram_mb", "Peak RAM vs size", keep);

  // Run-to-run variability (only with --runs).
  if (VAR.stats) {{
    renderRunCharts(keep);
    renderVarMap();
    renderNoiseCharts(keep);
    renderReliability(keep);
  }}
  renderPca();
}}

if (window.ChartZoom) Chart.register(window.ChartZoom);

// Esc: back to the full view -- the zoomed chart under the pointer, or else
// every zoomed chart. Not while typing in a box or list.
document.addEventListener("keydown", (e) => {{
  if (e.key !== "Escape" || e.target.closest?.("input, textarea")) return;
  const zoomed = charts.filter((c) => c.isZoomedOrPanned?.());
  if (zoomed.length && !e.target.closest?.("select")) {{
    const targets = hoveredChart && zoomed.includes(hoveredChart) ? [hoveredChart] : zoomed;
    targets.forEach((c) => {{
      c.resetZoom();
      zoomChanged(c);
    }});
    return;
  }}
  // Not zoomed (or in a dropdown): end the carried-over highlight.
  clearCarry();
}});

document.getElementById("theme-toggle").addEventListener("click", () => {{
  const root = document.documentElement;
  const current = root.getAttribute("data-theme");
  root.setAttribute("data-theme", current === "dark" ? "light" : "dark");
  renderFilter();
  renderCharts();
}});

renderFilter();
renderDirectionFilter();
renderDuplicateFilter();
renderSearch();
renderSizeFilter();
renderSortControls();
renderWinControls();
renderPcaControls();
applyFilter();

// Chart sections: one at a time from the "Show" list, or all of them.
function applyView() {{
  const view = document.getElementById("view-select").value;
  document.querySelectorAll("section.view").forEach((sec) => {{
    sec.hidden = view !== "all" && sec.dataset.view !== view;
  }});
  // Charts built while their section was hidden have no size yet.
  charts.forEach((c) => c.resize());
}}
document.getElementById("view-select").addEventListener("change", () => {{
  const leaving = [...document.querySelectorAll("section.view")].filter((sec) => !sec.hidden);
  const changed = carryFromCharts(charts.filter((c) => leaving.some((sec) => sec.contains(c.canvas))));
  applyView();
  if (changed) applyFilter();
}});
applyView();
</script>
</body>
</html>
"""


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("csv_path", nargs="?", type=Path, default=DEFAULT_CSV)
    parser.add_argument("out_path", nargs="?", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--features", type=Path, help="network_features.csv from compute_features.py")
    parser.add_argument("--runs", type=Path, nargs="+",
                        help="per-run CSV(s) from run_benchmarks_cluster.py --runs-output (run-to-run variability views)")
    parser.add_argument("--ami", type=Path,
                        help="var_ami.csv from partition_similarity.py (with --runs); its *_runs.csv next to it is read too")
    parser.add_argument("--reliability", type=Path,
                        help="var30_reliability.csv from spread_30runs.py (with --runs): 'How reliable is the spread?' view")
    args = parser.parse_args()

    if not args.csv_path.exists():
        print(f"{args.csv_path} does not exist yet -- run run_benchmarks.py first.", file=sys.stderr)
        sys.exit(1)
    features = None
    if args.features:
        if not args.features.exists():
            sys.exit(f"{args.features} does not exist -- run compute_features.py first")
        features = load_features(args.features)

    rows = load_rows(args.csv_path)
    chart_data = build_chart_data(rows, features)
    run_rows = []
    for path in args.runs or []:
        if not path.exists():
            sys.exit(f"{path} does not exist")
        run_rows += load_rows(path)
    chart_data["variability"] = build_variability(run_rows, chart_data["datasets"])
    ami_matched = None
    if args.ami:
        ami_runs_path = args.ami.with_name(args.ami.stem + "_runs.csv")
        for path in (args.ami, ami_runs_path):
            if not path.exists():
                sys.exit(f"{path} does not exist -- run partition_similarity.py first")
        ami_matched = add_partition_similarity(chart_data["variability"], load_rows(args.ami), load_rows(ami_runs_path))
    rel_matched = None
    if args.reliability:
        if not args.reliability.exists():
            sys.exit(f"{args.reliability} does not exist -- run spread_30runs.py first")
        rel_matched = add_reliability(chart_data["variability"], load_rows(args.reliability))
    args.out_path.write_text(render_html(rows, chart_data, args.csv_path.name), encoding="utf-8")
    matched = len(chart_data["features"])
    extra = f", properties for {matched} of {len(chart_data['datasets'])} networks" if features is not None else ""
    if args.runs:
        var = chart_data["variability"]
        extra += (f", run variability (Infomap {var['version']}) for {len(var['stats'])} networks"
                  if var else ", no usable rows in the per-run CSV")
    if ami_matched is not None:
        extra += f", partition similarity (AMI) for {ami_matched} networks"
    if rel_matched is not None:
        extra += f", 30-run spread for {rel_matched} networks"
    print(f"Wrote {args.out_path} ({len(rows)} rows{extra})")


if __name__ == "__main__":
    main()
