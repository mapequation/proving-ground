# Infomap benchmark on HPC2N (Kebnekaise): session report

What was changed, which problems came up and how they were solved, the
commands to rebuild, test and run the benchmark again, and how to explore the
results in the interactive HTML report.

- Project account: `hpc2n2026-113`
- Working folder on the cluster: `/pfs/proj/nobackup/fs/projnb10/icelab-complex-networks/bogi`
- Python venv on the cluster: `/pfs/proj/nobackup/fs/projnb10/icelab-complex-networks/bogi/env`

---

## 1. Summary

| Topic | Before | After |
|---|---|---|
| Network selection | 15 per source, total cap of 50; `paths`/`ahorn` never reached | **Every** catalog network within the size limits (~375), smallest first |
| Unknown-size networks | Downloaded blind (could be e.g. `ogbn-papers100M`, ~1.6 B edges) | Skipped, except an explicit allowlist of known-small ones |
| Memory | Up to 15 networkx graphs held at once (15–45 GB worst case) | One network at a time, edges **streamed** to file, no networkx graph; reading stops at the edge limit |
| Storage | Temporary folder, re-downloaded every run | Persistent `Networks/cache` (downloads) and `Networks/infomap_input` (converted link-lists), reused |
| Crash safety | CSV written only at the very end | Each row appended and flushed immediately; **resume** skips finished rows; **retry** of rows where every trial failed |
| Infomap runs | No timeout | Timeout per run (default 3600 s) |
| Seeds | `hash(...)`, which differs on every Python start | `zlib.crc32(...)`, reproducible |
| Parallelism | One job | One SLURM job per source, CSVs merged afterwards |
| Binaries | `infomap_v2.15.1` built on the login node, which needs glibc 2.38 and fails on compute nodes with glibc 2.35 | All three built **on a compute node** inside a batch job, needing at most glibc 2.34 |
| Local script | Separate older code (NetworkX, no edge limit; stalled on `snap/memetracker9`) | Thin wrapper around the cluster script: identical logic and output, small defaults (section 3.2) |
| Catalog errors | Only an edges-vs-nodes consistency check | Plus a list of known non-networks (skipped before download) and a stop when a file has far more nodes than its catalog entry |
| Infomap output | Only the codelength was kept | Also the **best trial's** modules, levels and relative codelength savings, plus Infomap's own computation time (section 3.1) |

---

## 2. Files

| File | Purpose |
|---|---|
| `run_benchmarks_cluster.py` | The benchmark script (cluster version) |
| `run_benchmarks.py` | Local run on a PC: the **same code** as the cluster script with small defaults (section 3.2) |
| `submit_benchmark.sh` | SLURM job script; arguments after the script name go to the Python script |
| `build_infomap.sh` | SLURM job that builds the three Infomap versions on a compute node (section 4) |
| `bin/infomap_v1.7.1`, `bin/infomap_v2.0.0`, `bin/infomap_v2.15.1` | Linux binaries used by the benchmark (executable, no `.exe`) |
| `results_<source>.csv` | Results of one source job |
| `benchmark_results3.csv` | All sources merged |
| `RES-<jobname>-<jobid>.out/.err` | Job logs (progress / skip reasons and errors) |
| `compute_features.py` | Step 2: structural properties of every converted network → `network_features.csv` (section 8.7) |
| `submit_features.sh` | SLURM job script for `compute_features.py` |
| `check_cluster_env.py` | Checks Python, packages, Infomap binaries (incl. glibc), script version and data folder before submitting (section 8.6) |
| `generate_report.py` | Builds the interactive HTML report from a results CSV (section 9) |
| `benchmark_report.html` | The generated report; open it in a browser |
| `CLUSTER_BENCHMARK_REPORT.md` | This document |

Storage layout on `/pfs`:

```
Networks/
├── cache/                  downloads (managed by the `networks` package); never deleted
└── infomap_input/<source>/
    ├── <name>.net          Infomap link-list: "u v 1" per line, nodes renumbered 0..n-1
    └── <name>.json         {"status": "ok", "directed": ..., "nodes": ..., "edges": ...}
                            or {"status": "too_big", "max_edges": ...}
```

Expected size: roughly 10–30 GB for ~383 networks / 168 M edges.

---

## 3. Script options (`run_benchmarks_cluster.py`)

| Option | Default | Meaning |
|---|---|---|
| `--source NAME` | all | Only this source (`snap`, `netzschleuder`, `ogb`, `pyg`, `paths`); repeatable |
| `--min-nodes` / `--max-nodes` | 10 / 1 000 000 | Node range |
| `--max-edges` | 5 000 000 | Edge limit; reading stops once passed |
| `--trials` | 3 | Infomap runs per network and version |
| `--per-source` | all | At most this many networks per source, smallest first (used by the local script) |
| `--timeout` | 3600 | Seconds per Infomap run |
| `--output` | `benchmark_results3.csv` | Result CSV (appended to) |
| `--data-root` | `/pfs/.../bogi/Networks` | Persistent storage (or env `BENCHMARK_DATA_ROOT`) |
| `--no-resume` | off | Delete `--output` and start from scratch |
| `--dry-run` | off | Only list the networks that would run; downloads nothing |

Behaviour worth knowing:

- **Resume:** rows already in `--output` are skipped.
- **Retry:** rows with `trials_succeeded = 0` (not caused by a timeout) are removed from the CSV on start and run again.
- **Too-big memory:** a network found to exceed `--max-edges` or `--max-nodes` is recorded in its `.json` (`"status": "too_big"`) and not read again with the same or lower limits. Reading stops as soon as either limit is passed.
- **Known non-networks:** `KNOWN_NON_NETWORKS` lists catalog entries that are not networks although their size looks fine (currently `snap/memetracker9`, a multi-GB quote dump listed as 96 nodes). They are skipped before downloading.
- **Catalog mismatch:** if a file turns out to hold far more nodes than its catalog entry (more than 100× and at least 10,000 more), reading stops and the network is recorded as `"status": "catalog_mismatch"` and skipped from then on. The threshold is generous on purpose: SNAP's `as-733` lists only its smallest snapshot (103 nodes) but is a real network with thousands.
- **Memory check:** before each network the script compares a pessimistic estimate (1000 B per node + 1000 B per edge) against free RAM / the SLURM allocation and skips the network if it would not fit.
- **`ahorn`** is disabled in `SOURCES` (hypergraphs; the clique projection can be far larger than advertised). It can be re-enabled once a projected-size check is added.

### 3.1 Output columns

One row per (network, Infomap version). Both `run_benchmarks_cluster.py` and the local `run_benchmarks.py` write the same columns.

| Column | Meaning |
|---|---|
| `source`, `dataset`, `nodes`, `edges`, `density`, `directed` | The network |
| `infomap_version`, `trials_requested`, `trials_succeeded` | The run |
| `min_codelength`, `avg_codelength`, `std_codelength` | Codelength over the successful trials (bits) |
| `avg_runtime_s`, `avg_peak_ram_mb` | Wall-clock time and peak memory measured from outside, averaged over trials |
| `best_top_modules` | Number of top-level modules in the **best trial** (lowest codelength) |
| `best_levels` | Depth of the module hierarchy in the best trial |
| `best_relative_savings_pct` | Relative codelength savings of the best trial, in % (how much the partition compresses compared with no modules; one-level codelength = `min_codelength / (1 − savings/100)`) |
| `avg_infomap_time_s` | Infomap's own reported computation time ("completed in"), averaged over trials. More precise than `avg_runtime_s` for tiny networks. |
| `errors` | Error messages of failed trials, if any |

Why the best trial: Infomap run with `--num-trials N` keeps only the partition with the lowest codelength, so the modules, levels and savings of that trial describe the partition a user actually gets, and they belong to the same run as `min_codelength`. If several trials tie, the first one is used. Time is a per-run cost, so it is averaged instead.

The `best_*` and `avg_infomap_time_s` columns are read from the `.tree` header; a value a version does not print stays empty without failing the trial.

**CSV layouts:** files written before these columns existed have a different layout. The cluster script refuses to resume into such a file (*"has a different column layout … pass a new --output file name"*), so a new run needs new output file names (section 8.6).

### 3.2 Local runs (`run_benchmarks.py`)

`run_benchmarks.py` runs exactly the same code as `run_benchmarks_cluster.py`, so local and cluster results are comparable. It only sets different defaults, and any option of the cluster script can be added to override them:

| Default | Local value | Cluster value |
|---|---|---|
| `--max-nodes` / `--max-edges` | 5,000 / 20,000 | 1,000,000 / 5,000,000 |
| `--per-source` | 2 | all |
| `--output` | `benchmark_results_local.csv` | `benchmark_results3.csv` |
| `--data-root` | `Networks/` next to the script (git-ignored) | `/pfs/.../bogi/Networks` |
| Download cache | the `networks` package's existing cache on the PC | `<data-root>/cache` |
| Infomap builds | `bin/infomap_v*.exe` (MSYS2 runtime added to PATH) | `bin/infomap_v*` |

```powershell
python run_benchmarks.py                                   # quick local run (~seconds to minutes)
python run_benchmarks.py --dry-run                         # list candidates, download nothing
python run_benchmarks.py --source snap --per-source 5 --max-edges 50000
python generate_report.py benchmark_results_local.csv local_report.html
```

pyg networks need PyTorch Geometric the first time they are loaded (section 5); without it they are skipped with an `ImportError` line.

---

## 4. Building the Infomap binaries correctly

**Important:** HPC2N login nodes (`b-an01`) run Ubuntu with glibc **2.39**, while some compute nodes (e.g. `b-cn1701`) have glibc **2.35**. A binary built on the login node may need `GLIBC_2.38` and then fails on those nodes with:

```
version `GLIBC_2.38' not found (required by .../bin/infomap_v2.15.1)
```

A binary built on the *older* system runs everywhere. So build **inside a batch job on an old-glibc compute node**. Interactive `srun -p ...` is not allowed: HPC2N accepts jobs only in the default `batch` partition.

### 4.1 Build job (`build_infomap.sh`)

```bash
cat > build_infomap.sh <<'EOF'
#!/bin/bash
#SBATCH -A hpc2n2026-113
#SBATCH -J build-infomap
#SBATCH -w b-cn1701                 # a node with the older glibc (2.35)
#SBATCH -c 4
#SBATCH -t 00:30:00
#SBATCH -o build-%j.out
#SBATCH -e build-%j.out

hostname
ldd --version | head -1             # glibc of the build node
ml purge; ml load GCC/12.3.0 OpenMPI/4.1.5 Python/3.11.3
cd $SLURM_SUBMIT_DIR

# Infomap 1.x / 2.0: plain make
(cd infomap_v1_7_1 && make clean && make)
(cd infomap_v2_0_0 && make clean && make)
# Infomap 2.15: needs the build-native target (plain make only prints help).
# Do NOT use NATIVE_ARCH=1: non-portable and gives 2.15.1 an unfair optimisation edge.
(cd infomap_v2_15_1 && make clean && make build-native)

for d in infomap_v1_7_1 infomap_v2_0_0 infomap_v2_15_1; do
    echo "$d needs: $(objdump -T $d/Infomap | grep -o 'GLIBC_[0-9.]*' | sort -Vu | tail -1)"
done
EOF
sbatch build_infomap.sh
```

- `make` / `make build-native` compile Infomap with the same compiler module as the job script.
- The `objdump` loop prints the newest glibc version each binary needs.

### 4.2 Check the build and install the binaries

```bash
head -2 build-*.out; tail -3 build-*.out
```

Expected: hostname `b-cn1701…`, `ldd … 2.35`, and every binary `needs: GLIBC_2.34` (anything below 2.38).

```bash
cp infomap_v1_7_1/Infomap  bin/infomap_v1.7.1
cp infomap_v2_0_0/Infomap  bin/infomap_v2.0.0
cp infomap_v2_15_1/Infomap bin/infomap_v2.15.1
chmod +x bin/infomap_v*

# Verify what is actually in bin/ (works from the login node)
for b in bin/infomap_v*; do echo "$b: $(objdump -T $b | grep -o 'GLIBC_[0-9.]*' | sort -Vu | tail -1)"; done
```

Running `--version` on the login node proves nothing (it has the newer glibc). Use the `objdump` check.

---

## 5. One-time environment setup

On a **login node**, with the venv activated (`source .../bogi/env/bin/activate`):

```bash
# PyTorch Geometric is needed only to load each pyg network the first time.
pip install torch --index-url https://download.pytorch.org/whl/cpu    # CPU-only, much smaller
pip install torch_geometric
python -c "import torch_geometric; print('ok')"                       # a FutureWarning is harmless
```

Copy the script from your PC to the cluster (PowerShell on Windows):

```powershell
scp "E:\Bogi\2.Egyetem\Masterat\Erasmus_Research\run_benchmarks_cluster.py" bofa0005@kebnekaise.hpc2n.umu.se:/pfs/proj/nobackup/fs/projnb10/icelab-complex-networks/bogi/
```

Check on the cluster that the current version arrived:

```bash
grep -c is_retryable run_benchmarks_cluster.py      # 2 or more = current version
```

---

## 6. Job script (`submit_benchmark.sh`)

Relevant lines (the full file also contains email settings and an alternative large-memory profile):

```bash
#!/bin/bash
#SBATCH -A hpc2n2026-113
#SBATCH -J InfomapBenchmark                 # overridden with sbatch -J
#SBATCH --output=RES-%x-%j.out              # %x = job name, %j = job id
#SBATCH --error=RES-%x-%j.err
#SBATCH -N 1
#SBATCH -n 1
#SBATCH -c 4
#SBATCH --mem=64G                           # 16G is enough at --max-edges 5000000
#SBATCH -t 24:00:00

ml purge
ml load GCC/12.3.0 OpenMPI/4.1.5 Python/3.11.3
cd $SLURM_SUBMIT_DIR
source /pfs/proj/nobackup/fs/projnb10/icelab-complex-networks/bogi/env/bin/activate
export OMP_NUM_THREADS=$SLURM_CPUS_PER_TASK

python run_benchmarks_cluster.py "$@"       # everything after the script name is passed on
```

Options given to `sbatch` before the script name (e.g. `-t`, `-J`, `-w`) override the `#SBATCH` lines.

---

## 7. Dry run and test run

### 7.1 Dry run: what would run (login node, no downloads)

```bash
python run_benchmarks_cluster.py --dry-run
```

Prints the cache paths, the networks per source and the total (~375).

### 7.2 Test job: small, short, on the old-glibc node

```bash
sbatch -J bench-test -t 00:20:00 -w b-cn1701 submit_benchmark.sh --source netzschleuder --max-edges 1000 --output test.csv
```

Runs all netzschleuder networks with at most 1000 edges. `-w b-cn1701` makes sure the binaries are tested on the older system.

### 7.3 Checking the test

```bash
# CSV summary: rows, rows with errors, versions
python -c "import csv; r=list(csv.DictReader(open('test.csv'))); print(len(r),'rows,', sum(1 for x in r if x['errors']),'with errors, versions:', sorted({x['infomap_version'] for x in r}))"

# glibc problems in the log (must be 0)
grep -c GLIBC RES-bench-test-*.out

# Everything in the error log except expected skip messages
grep -v "advertised edges over limit\|advertised nodes out of range\|inconsistent metadata\|no advertised size" RES-bench-test-*.err
```

A good result is `159 rows, 0 with errors, versions: ['1.7.1', '2.0.0', '2.15.1']` (53 networks × 3) and GLIBC `0`.

Expected, harmless lines in `.err`:

| Line | Meaning |
|---|---|
| `The following modules were not unloaded: snicenvironment, systemdefault` | HPC2N system modules, always present |
| `skipped, more than N edges` | The file is bigger than its catalog entry; streaming stopped at the limit |
| `InvalidURL ... 'Llao Llao.csv.zip'` | Bug in the `networks` package (space in file name), affects `plant_pol_vazquez` only |
| `401 UNAUTHORIZED` (e.g. `add_health`) | Access-restricted dataset |

Problems that need action:

| Line | Cause |
|---|---|
| `GLIBC_2.38 not found` | Binary built on the login node; rebuild as in section 4 |
| `ConnectionError`, `URLError`, `timed out` | Compute nodes cannot download |
| `No executable Infomap binaries` | `bin/` missing builds or `chmod +x` |
| `error while loading shared libraries` | Module mismatch with the build environment |
| `Traceback (most recent call last)` | Script crash |

---

## 8. Main run: one job per source in parallel

### 8.1 Clean start

```bash
mkdir -p archive
mv test.csv RES-bench-test-*.out RES-bench-test-*.err archive/ 2>/dev/null
mv results_*.csv RES-bench-*.out RES-bench-*.err archive/ 2>/dev/null
ls results_*.csv RES-bench-* 2>/dev/null       # should print nothing
```

### 8.2 Submit

```bash
for s in snap netzschleuder ogb pyg paths; do
    sbatch -J bench-$s submit_benchmark.sh --source $s --output results_$s.csv
done
```

Each source writes its **own** CSV. Never let several jobs append to the same file.

### 8.3 Monitor

```bash
squeue -u $USER                          # running / pending jobs
wc -l results_*.csv                      # rows written so far
tail -f RES-bench-netzschleuder-*.out    # live progress (Ctrl+C to stop)
grep -c GLIBC RES-bench-*.out            # must be 0 everywhere
sacct -j <jobid> --format=JobID,JobName,NodeList,State,Elapsed,MaxRSS   # node and stats of a job
scancel <jobid>                          # cancel one job;  scancel -u $USER  cancels all
```

Rough durations: `paths` and `ogb` take minutes, `netzschleuder` (~220 networks) the longest, possibly more than one 24 h run.

### 8.4 Resume / retry

If a job is killed (time limit, failure email), submit **the same line** again:

```bash
sbatch -J bench-netzschleuder submit_benchmark.sh --source netzschleuder --output results_netzschleuder.csv
```

Finished rows are skipped; rows where every trial failed are retried. The log then says `Resuming: N rows already in ...` and possibly `Retrying N rows in which every trial failed`.

### 8.5 Merge

```bash
head -1 results_snap.csv > benchmark_results3.csv
for f in results_*.csv; do tail -n +2 "$f" >> benchmark_results3.csv; done

python -c "import csv; r=list(csv.DictReader(open('benchmark_results3.csv'))); print(len(r),'rows,', len({(x['source'],x['dataset']) for x in r}),'networks,', sum(1 for x in r if x['errors']),'with errors')"
```

The first two lines keep a single header and append all rows. The last line prints a short summary.

---

### 8.6 New run with the structure columns

Needed once, to fill the `best_*` and `avg_infomap_time_s` columns (section 3.1). Downloads and converted networks are reused, so only Infomap runs again.

```bash
# 1. Copy the updated script and the check to the cluster (PowerShell on your PC)
scp "E:\Bogi\2.Egyetem\Masterat\Erasmus_Research\run_benchmarks_cluster.py" "E:\Bogi\2.Egyetem\Masterat\Erasmus_Research\check_cluster_env.py" bofa0005@kebnekaise.hpc2n.umu.se:/pfs/proj/nobackup/fs/projnb10/icelab-complex-networks/bogi/

# 2. On the cluster (login node): check the environment; every line should be OK or WARN
ml purge; ml load GCC/12.3.0 OpenMPI/4.1.5 Python/3.11.3
source /pfs/proj/nobackup/fs/projnb10/icelab-complex-networks/bogi/env/bin/activate
python check_cluster_env.py

#    ...and once on the compute-node type the jobs use (binary/glibc check that matters)
sbatch -A hpc2n2026-113 -w b-cn1701 -t 00:05:00 -o check-%j.out --wrap "ml purge; ml load GCC/12.3.0 OpenMPI/4.1.5 Python/3.11.3; source /pfs/proj/nobackup/fs/projnb10/icelab-complex-networks/bogi/env/bin/activate; python check_cluster_env.py"
cat check-*.out

# 3. Short test, as in section 7.2, with a new output name
sbatch -J bench-test -t 00:20:00 -w b-cn1701 submit_benchmark.sh --source netzschleuder --max-edges 1000 --output test2.csv

# 4. Full run, new file names (the old results_*.csv stay untouched)
for s in snap netzschleuder ogb pyg paths; do
    sbatch -J bench2-$s submit_benchmark.sh --source $s --output results2_$s.csv
done

# 5. Merge when all jobs are done
head -1 results2_snap.csv > benchmark_results4.csv
for f in results2_*.csv; do tail -n +2 "$f" >> benchmark_results4.csv; done
```

Check after the test that the new columns are filled:

```bash
python -c "import csv; r=list(csv.DictReader(open('test2.csv'))); c=['best_top_modules','best_levels','best_relative_savings_pct','avg_infomap_time_s']; print(len(r),'rows,', sum(all(x[k] for k in c) for x in r),'with all new columns filled')"
```

---

### 8.7 Step 2: network properties (`compute_features.py`)

Computes structural properties of every network the benchmark has converted (`Networks/infomap_input`, only conversions with `"status": "ok"`) and writes one row per network to `network_features.csv`, keyed by `source` + `dataset` like the benchmark results. It only **reads** the converted networks, so it can run while the benchmark jobs run. Resumable like the benchmark; failed rows are retried on the next run.

| Column | Meaning |
|---|---|
| `source`, `dataset` | Join key with the benchmark CSV |
| `domain`, `domain_all` | Domain from the catalogs' shared `domains` field (first label, and all), with the same vocabulary for every source: Social, Technological, Informational, Biological, Transportation, … |
| `directed`, `nodes`, `edges`, `density` | As in the benchmark |
| `avg_degree`, `max_degree` | Mean and maximum total degree |
| `degree_heterogeneity` | ⟨k²⟩ / ⟨k⟩²: 1 for regular graphs, large when a few hubs dominate |
| `self_loops` | Number of self-loops |
| `reciprocity` | Directed only: share of edges whose reverse edge also exists; self-loops are left out (NetworkX counts them as unreciprocated, so its value can be slightly lower) |
| `components`, `largest_component_share` | Weakly connected components; share of nodes in the largest |
| `largest_scc_share` | Directed only: share of nodes in the largest strongly connected component |
| `degree_assortativity` | Do high-degree nodes connect to high-degree nodes (> 0) or to low-degree ones (< 0)? |
| `transitivity` | Global clustering coefficient (undirected view) |
| `avg_local_clustering` | Mean local clustering (nodes with degree < 2 count as 0) |
| `max_kcore` | Largest k such that a k-core exists |
| `diameter_lower_bound` | **Approximate:** longest shortest path found by double-sweep BFS in the largest component; a true lower bound, usually exact or close |
| `avg_path_length_sampled` | **Approximate:** mean shortest-path length from 100 random start nodes in the largest component |
| `path_samples` | Start nodes actually used (fewer if the 300 s budget per network ran out) |
| `compute_seconds`, `errors` | Time spent on the network; error message if it failed |

Clustering, cores and path lengths use the undirected view of directed networks. Sampling is seeded per network, so results are reproducible.

**Validated** against NetworkX on karate, email-Eu-core, ca-GrQc and p2p-Gnutella08: identical values for clustering, k-core, assortativity and component share, and for diameter and average path length where these could be computed exactly. On com-DBLP the average clustering matches SNAP's published 0.6324; the diameter lower bound (23) exceeds SNAP's listed 21, which is itself a sampled estimate.

**Cost:** under 1 s for most networks; `com-DBLP` (1 M edges) takes 22 s; networks near the 5 M-edge limit a few minutes. The whole job should take about 1–2 h.

**On the cluster (once):** install igraph in the venv on a login node.

```bash
ml purge; ml load GCC/12.3.0 OpenMPI/4.1.5 Python/3.11.3
source /pfs/proj/nobackup/fs/projnb10/icelab-complex-networks/bogi/env/bin/activate
pip install igraph
python check_cluster_env.py          # igraph / numpy / compute_features.py lines should be OK
```

**Copy the files** (PowerShell on your PC):

```powershell
scp "E:\Bogi\2.Egyetem\Masterat\Erasmus_Research\compute_features.py" "E:\Bogi\2.Egyetem\Masterat\Erasmus_Research\submit_features.sh" "E:\Bogi\2.Egyetem\Masterat\Erasmus_Research\check_cluster_env.py" bofa0005@kebnekaise.hpc2n.umu.se:/pfs/proj/nobackup/fs/projnb10/icelab-complex-networks/bogi/
```

**Test, then full run:**

```bash
sbatch -J feat-test -t 00:15:00 submit_features.sh --limit 20 --output features_test.csv
# when done:
python -c "import csv; r=list(csv.DictReader(open('features_test.csv'))); print(len(r),'networks,', sum(1 for x in r if x['errors']),'with errors')"

sbatch -J features submit_features.sh --output network_features.csv
```

A job that hit its time limit: submit the same line again, it continues. Networks the benchmark converts later (if it is still running) are picked up by simply submitting again.

**Locally:** `python compute_features.py` uses `Networks/` (what `run_benchmarks.py` converted). igraph on this PC was installed with `pip install --use-feature=truststore igraph`, because pip could not verify pypi.org's certificate otherwise (truststore uses Windows' certificate store).

## 9. Interactive HTML report (`generate_report.py`)

Turns a results CSV into one self-contained HTML page for exploring the results.

### 9.1 Generate it

```bash
python generate_report.py benchmark_results4.csv benchmark_report.html --features network_features.csv
```

- First argument: the CSV (default `benchmark_results.csv`); second: the output page (default `benchmark_report.html`).
- `--features` (optional): the output of `compute_features.py` (section 8.7). Its properties become axes of the *Who wins where* map; without it the map uses the benchmark columns only. The script prints for how many networks properties were found.
- Run it on your PC after copying the merged CSV from the cluster (section 8.5), then open the HTML in a browser.
- The page loads Chart.js and its zoom plugin from `cdn.jsdelivr.net`, so it needs internet access when opened.
- It reads whatever rows the CSV has (any number of networks, sources or versions), so rerun it after every new benchmark.

### 9.2 Page layout (top to bottom)

| Part | What it shows |
|---|---|
| **Title + `?`** | Hover the `?` for a short guide (metrics, how to read the charts, controls) |
| **Summary cards** | *Best codelength*: how often each version found the lowest codelength, plus ties · *Median runtime* / *Median peak RAM* per version, with the median ratio to the reference version · *Incomplete runs* per version |
| **Per network** | Average codelength, runtime and peak RAM; one x position per network |
| **Version comparison** | *Codelength difference* (version − reference, bits; below 0 = better) · *Runtime ratio* and *Peak RAM ratio* (version ÷ reference, log axis; below 1× = faster / less memory) |
| **Who wins where** | 2D map: every network placed by two chosen properties, coloured by which of two versions found the lower codelength (section 9.6) |
| **Scaling with network size** | Runtime and peak RAM against number of edges or nodes (log–log), with a median trend line per version |
| **Full results table** | Every CSV row; follows the filters and order, highlights the selected network |

Everything (summary, charts, table) follows the current filters.

### 9.3 Visual encoding

| Element | Meaning |
|---|---|
| **Colour** | Network source: netzschleuder blue, pyg yellow, snap red, ogb green, paths aqua (ahorn violet, reserved). Fixed per source, also in the panel. |
| **Marker shape + line dash** | Infomap version: 1.7.1 circle / solid, 2.0.0 triangle / dashed, 2.15.1 square / dotted |
| **Hollow marker** | Some trials of that run failed (tooltip shows ⚠ with the error) |
| **× at the bottom** | Every trial of a version failed, so there is no value |
| **Vertical line + name** | The selected network |
| **Dashed vertical lines + labels** | Group boundaries when *Group by* is used |
| **Black (light mode) / white (dark mode) line** | Reference line (0 or 1×) in the comparison charts; median trend line in the scaling charts (legend entry *median trend*, line style = version; hover it for the bin's median and number of networks) |

No five colours stay fully distinguishable for every reader (checked with the palette validator), and in dark mode ogb and paths look alike. They were therefore given to the two smallest sources. The tooltip always names the source, and hovering a source in the panel highlights its points.

### 9.4 Controls

**Left panel**

| Control | Effect |
|---|---|
| Source checkboxes, *All* / *None* | Show only some sources. Hover a source to highlight its points. |
| Find network | Type part of a name, pick a match to select it |
| Size sliders | Minimum / maximum nodes and edges (log-scaled); *Reset sizes* |
| Mark incomplete runs | Hollow markers and × (on by default) |
| Trial spread (codelength) | Error bar ± std and a tick at the best run on the codelength chart (off by default) |
| Compare against | Reference version for the comparison charts and summary ratios (default: oldest version) |
| Group by | None / Source / Directed–undirected; networks are ordered inside each group |
| Order by | CSV order, nodes, edges, density, or any metric of any version; ascending / descending |
| Scaling: *Size axis* (next to the section title) | Edges or nodes on the x-axis of the scaling charts |

**On each chart**

| Action | Effect |
|---|---|
| Hover | Tooltip: network name, size, value of every version (codelength also ± std and best run) |
| Click a point | Selects the network in every chart and the table |
| Double-click a point | Selects it and scrolls to its table rows |
| Esc / *Clear* in the panel | Clears the selection |
| Drag | Zoom into a rectangle |
| Ctrl + scroll | Zoom in / out |
| Shift + drag | Move the zoomed view |
| `+` / `−` / *Reset* / `?` | Zoom a step / back to full view / short zoom guide |
| *Log scale* (runtime and RAM charts) | Linear ↔ log y-axis; log is the default |
| *PNG* | Downloads the chart exactly as shown (zoom and filters included), with its title |
| Click a version in the legend | Hides / shows that version (in scaling charts: its points and trend line together) |
| Click *median trend* in the legend (scaling charts) | Hides / shows all trend lines |

### 9.5 Reading the results correctly

- **Tiny networks hit a measurement floor.** Runs that finish within ~20 ms (the RAM polling interval) show ~0.02 s and ~0.05 MB; their RAM is not a real measurement. This produces extreme RAM ratios (up to ~50×) at the small end. Use the edge slider to exclude very small networks (e.g. under 1k edges) when comparing runtime or memory.
- **Ties in codelength:** values closer than `1e-6` bits count as equal. Many small networks have all versions tied.
- **Trend lines** in the scaling charts are the median of each half-decade size bin that contains at least 3 networks, drawn through those medians. With few networks per bin they can jump; they are a guide, not a fit.
- **Trial spread** with 3 trials is a rough estimate. On most networks it is tiny (≈0.001 bits), so codelength differences larger than that between versions are real, not noise.
- **First observation (old local CSV):** most networks give identical codelengths, but on several, 2.0.0 and 2.15.1 find codelengths 1–3.5 bits lower than 1.7.1. Worth checking on the cluster results.

### 9.6 Who wins where (2D map)

Answers *on which kind of network does which version find the better partition?*

| Control | Effect |
|---|---|
| **A** / **B** | The two versions compared (default: oldest vs newest) |
| **Better by** | `min codelength` (best of the trials, what `--num-trials` gives; default) or `avg codelength` (typical single run) |
| **X** / **Y** + *log* | Any numeric quantity: network size and density; all `compute_features.py` properties (with `--features`); per version min / avg codelength, runtime, modules, levels, relative codelength savings, Infomap time; and the A-vs-B difference itself (bits or %) |

**Colour** = relative codelength difference (A − B) / A on a diverging scale: **orange** = A found the lower codelength, **violet** = B did, **grey** = equal, meaning the difference is within the trial spread (std) of either version, or below 1e-6 bits. Colour strength grows with the size of the difference (square-root scale, so small real wins are visible). It is capped at the 95th percentile of the differences, so a few extreme networks do not wash out the rest; the cap and the counts per colour are in the legend under the chart.

Points are semi-transparent, so overlapping regions look denser; zoom in to separate them. Click selects a network (as everywhere), the tooltip shows both codelengths, the difference, the verdict and the x / y values. Networks with a value ≤ 0 cannot be drawn on a log axis; how many were left out is written under the chart. The map follows the source and size filters.

Colours: orange #eb6834 / violet #4a3aa7 (dark mode #d95926 / #9085e9), slots 2 and 7 of the palette, validated as a pair (colour-blind separation 29.5 light / 26.0 dark). Deliberately not blue / red, which already mean netzschleuder / snap.

Next step (not built yet): a decision tree on the same data, to turn the zones into rules such as "B wins when density > X and modules < Y".

### 9.7 Where to change things in `generate_report.py`

| What | Where |
|---|---|
| Source colours | `SOURCE_COLORS` (light, dark) |
| Charted metrics and titles | `METRICS` |
| Version shapes and dashes | `VERSION_STYLES` (page script) |
| Which charts get a log switch | `LOG_METRICS` (page script) |
| Tie tolerance for "best codelength" | `TIE_TOLERANCE` (page script) |
| Who-wins-where colours | `WIN_COLORS` (light, dark) |
| Names of feature columns on the axes | `FEATURE_LABELS` |
| Per-version columns offered as axes | `EXTRA_VERSION_COLUMNS` |

---

## 10. Problems found in this session and their fixes

| Problem | Cause | Fix |
|---|---|---|
| Old cluster script would download multi-GB graphs | The "no advertised size" check had been commented out | Skip unknown sizes; allowlist for known-small ones |
| Old "commented-out" functions still active | Only the `def` lines were commented; bodies attached to the previous function | Removed |
| `paths`/`ahorn` never ran | 6 sources × 15 > total cap of 50 | Caps removed |
| Non-reproducible seeds | Python randomises `hash()` of strings per process | `zlib.crc32` |
| Infomap could not open its input on Windows tests | Infomap derives the output name from the input argument | Run Infomap in the file's folder with the bare file name |
| `exit None` for finished runs | Exit code read before it was collected | `proc.wait()` |
| `paths/wikispeedia`: `TarFile.extractall() got an unexpected keyword argument 'filter'` | `networks` package needs Python ≥ 3.11.4; cluster module is 3.11.3 | Converted locally and copied `wikispeedia.net/.json` into `Networks/infomap_input/paths/` (no re-download needed) |
| All 2.15.1 runs failed with `GLIBC_2.38 not found` | Built on the login node (glibc 2.39); `b-cn1701` has 2.35 | Rebuilt in a batch job on `b-cn1701` (section 4) |
| `srun -p cpu_zen4 ...` rejected | HPC2N allows only the `batch` partition | Build as a batch job with `-w <node>` |
| Failed rows blocked reruns | Resume treated any existing row as done | Retry rows with 0 successful trials (except timeouts) |

### Copying a locally converted network to the cluster (workaround for `paths`)

Converted on a PC with Python ≥ 3.11.4, then (PowerShell):

```powershell
scp "<local folder>\infomap_input\paths\wikispeedia.*" bofa0005@kebnekaise.hpc2n.umu.se:/pfs/proj/nobackup/fs/projnb10/icelab-complex-networks/bogi/Networks/infomap_input/paths/
```

The script finds `.net` + `.json` and skips download and conversion. This is needed again only if `Networks/infomap_input` is emptied, or not at all once the cluster venv uses Python ≥ 3.11.4.

---

## 11. Notes for the analysis

- **Runtime noise:** several jobs can share a node (all four ran on `b-cn1701`). Each has its own cores, but memory bandwidth and cache are shared. All three versions of a network run in the same job, so version comparisons are fair; absolute runtimes may be slightly inflated.
- **Seeds changed** compared with earlier runs (`hash` → `crc32`), so codelengths will not match older CSVs exactly.
- **Node labels** are no longer cast to integers before deduplication (`"01"` and `"1"` would be two nodes). This is very rare.
- **Edge weights** are always 1. The old `to_networkx()` path also ignored weight columns.
- **Skipped networks** and their reasons are only in `RES-bench-*.err`. To list them:
  ```bash
  grep -h "skipped" RES-bench-*.err | sort | uniq
  ```
- **Measurement floor for tiny networks:** runs shorter than the 20 ms RAM polling interval report ~0.02 s / ~0.05 MB, which are not real measurements (see section 9.5). For runtime, `avg_infomap_time_s` (Infomap's own timing) avoids this: on tiny networks it reports 0.004–0.009 s where the outside timing shows the ~0.02 s floor. Peak RAM of tiny runs remains unreliable.
- **Memory:** after these changes Python needs well under 1 GB and Infomap ~1–3 GB at 5 M edges, so `--mem=16G` suffices. Raise it together with `--max-edges`.

---

## 12. Possible next steps and open repairs

Not done yet; collected here so they are not forgotten.

### 12.1 Missing networks

| Issue | Effect | Possible repair |
|---|---|---|
| **SNAP archive datasets cannot be loaded** (`ValueError: ... is an archive. Call .extract() and open a member.`) | 10 of 66 SNAP candidates skipped: `congress-Twitter`, `feather-lastfm-social`, `feather-deezer-social`, `wikispeedia`, `musae-github`, `musae-wiki`, `musae-twitch`, `act-mooc`, `gemsec-Deezer`, `gemsec-Facebook` | Unpack the archive (`handle.extract()`) and stream its `*edges*` files; one archive can contain several networks (gemsec-Facebook: 8, musae-twitch: 6, gemsec-Deezer: 3), each run as `<dataset>/<member>`. Skip the ones already covered elsewhere (see below). After implementing, resubmit `snap` with the same command; resume runs only the new networks. |
| Of those, already covered by other sources | No real loss | `wikispeedia` → `paths`; `feather-lastfm-social` → `pyg/LastFMAsia`; `feather-deezer-social` → `pyg/DeezerEurope`; `gemsec-Deezer` → `pyg/GemsecDeezer/*`; musae-* mostly in pyg |
| Of those, really missing | ~9 networks | `gemsec-Facebook` (8 sub-networks), `congress-Twitter`. `act-mooc` is a temporal user–activity log, probably not worth adding. |
| **`ahorn` disabled** | Its 72 hypergraph networks are not benchmarked | Re-enable in `SOURCES` after adding a check on the projected (clique) network size before building it, or use the star projection, which grows linearly |
| **Unknown-size networks skipped** (30 outside the allowlist) | E.g. some SNAP `web-*`, Reddit, ogb `ogbl-*` | Check sizes manually (docs pages) and add the small ones to `UNKNOWN_SIZE_ALLOWLIST` |
| `netzschleuder/plant_pol_vazquez`: `InvalidURL` (space in file name) | 1 network | Bug in the `networks` package; report it to the authors (the URL needs encoding) |
| Access-restricted datasets (`401 UNAUTHORIZED`, e.g. `add_health`) | A few netzschleuder networks | Not fixable without access rights; mention in the methods section |
| Header lines read as edges | A column-name line like `node_1,node_2` (not starting with `#`/`%`) becomes one fake edge + two fake nodes | Skip a first row whose fields are non-numeric when the following rows are numeric. Needed for the SNAP archive repair, and protects other sources too. |

### 12.2 Environment

| Issue | Possible repair |
|---|---|
| Cluster Python module 3.11.3 is too old for `tarfile.extractall(filter=...)` (`paths` source) | Build the venv on a newer module (Python ≥ 3.11.4, e.g. 3.12) and reinstall packages; afterwards the `wikispeedia` copy workaround is no longer needed. Also worth reporting to the `networks` authors: the package says `>=3.11` but needs `>=3.11.4`. |
| Binaries depend on the build node's glibc | Always build with `build_infomap.sh` on an old-glibc node and check with `objdump` (section 4) |

### 12.3 Benchmark improvements

- **List of skipped networks as a CSV** (`skipped_networks.csv` with source, name, reason) instead of only log lines, for reporting in the thesis.
- **Tighten the memory estimate** (`INFOMAP_BYTES_PER_NODE/EDGE`) using the measured `avg_peak_ram_mb`; local measurement on `com-DBLP` gave ~750 B/edge for v1.7.1 and ~320 B/edge for v2.15.1.
- **Larger networks:** raise `--max-edges` (e.g. 10–20 M) together with `--mem` and `--timeout`, once runtimes of the current run are known.
- **Clean runtime measurements:** rerun a subset with `--exclusive` (whole node) to check how much node sharing affected `avg_runtime_s`.
- **More trials** (`--trials 5` or 10) for better `std_codelength` statistics on a subset of networks.
- **Same compiler optimisation for all versions:** 1.7.1 / 2.0.0 are built with `-O4 -fopenmp`, 2.15.1 with its `build-native` release flags; check that the flags are comparable before drawing runtime conclusions.
- **Early observation to verify:** on `com-DBLP` (Windows builds), 2.15.1 was ~2.5× slower but used ~2.5× less memory than 1.7.1 / 2.0.0.

### 12.4 Analysis

- ~~Analysis on `benchmark_results3.csv`~~: covered by the interactive report (section 9): codelength comparison per network, trial spread, runtime / RAM vs. size, grouping by source and directedness.
- Look into the networks where 2.0.0 / 2.15.1 find much lower codelengths than 1.7.1 (codelength difference chart): what kind of networks they are, and whether it holds on the cluster results.
- Decide on a minimum size (e.g. ≥ 1k edges) for runtime / memory conclusions because of the measurement floor, and state it in the thesis.
- Thesis figures: export the relevant charts with the *PNG* button (light theme) after setting filters and zoom.
- Report ideas not done yet: table improvements (sortable columns, source colour dots, shortened error column), CSV export of the filtered data.
- Measure RAM of very short runs more reliably, e.g. with `/usr/bin/time -v` (max resident set size) instead of polling, so tiny networks get real values.
- Commit `benchmark_results3.csv` and `skipped_networks.txt` to git (the `/pfs/.../nobackup` folder is not backed up).
