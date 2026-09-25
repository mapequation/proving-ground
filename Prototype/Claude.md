# Prototype creation for Infomap Validation Platform


I would like to see a python application, where I can select some networks, set number of trials on the platform, histogram of codelenght, runtime and detected modules. ű

I have 3 versions of infomap available in bin\, I would like to compare them by processing the same network. 

Here is a prompt you can feed directly to an AI model to build this interactive visualization:

---

### System Prompt / Task Description

**Goal:** Create a standalone, self-contained interactive HTML visualization file using a Python interactive plotting library (such as Plotly or Bokeh) to benchmark the performance of different versions of the Infomap algorithm across a large collection of networks.

---

#### Core Requirements

##### 1. Interactive X-Y Scatter Plot with Custom Hover Tooltips

* **Axis Mapping:**
* **X-Axis:** Represents a chosen structural property of the network (default to **Number of Edges ($M$)** on a $\log_{10}$ scale).
* **Y-Axis:** Represents a performance metric (default to **Execution Time in seconds** on a $\log_{10}$ scale).


* **Data Representation:**
* Each network must be represented as a discrete data point (marker).
* Distinguish different Infomap versions (e.g., `v1.7.1`, `v2.0.0`, `v2.15.1`) using distinct colors or marker styles on the same canvas.


* **Hover Interactivity (Tooltips):**
* Individual data point labels must **not** be displayed on the canvas to prevent visual clutter.
* When hovering over any point with the cursor, display a rich pop-up tooltip showing:
* Network Name / Identifier
* Number of Nodes ($N$) and Number of Edges ($M$)
* Exact value for the currently displayed Y-axis metric for each version
* Relative performance ratio (e.g., speedup factor or memory difference compared to the baseline version)





##### 2. On-Screen Interactive Controls & Dynamic Sorting

* **Metric Selectors (Dropdowns):**
* Include a dropdown menu to dynamically update the **Y-Axis metric** between *Execution Time (s)*, *Peak Memory Usage (MB)*, and *Map Equation Codelength (bits)*.
* Include a dropdown menu to dynamically update the **X-Axis metric** between *Number of Edges ($M$)*, *Number of Nodes ($N$)*, and *Network Density*.


* **Sorting & Ordering Options:**
* Allow ordering of the X-axis points based on continuous parameters (e.g., sort networks sequentially from smallest to largest node/edge count).
* Provide an option to color-code or filter points based on performance delta (e.g., highlight networks with the highest speedup factor).


* **Scale Toggles:**
* Include a toggle control to switch both X and Y axes between **Linear** and **Logarithmic ($\log_{10}$)** scales.


* **Range Sliders / Filters:**
* Add a filter slider allowing users to isolate networks within a specific size range (e.g., filtering by edge count $M$).



---

#### Optional / "Maybe Later" Features (Do NOT Implement Now)

##### 3. Linked Interactive Ranking Table (Future Phase)

* *Note: Do not generate code for this yet, but structure the file so this can be added later.*
* A searchable, sortable HTML data table below the plot displaying all raw network metrics side-by-side.
* Bidirectional interactivity: Clicking a row in the table highlights the corresponding point on the scatter plot, and clicking a scatter point scrolls to and highlights its row in the table.
* Column headers allowing instant sorting (ascending/descending) by Network Name, Size, Execution Time, or Speedup Ratio.

---

**Output Requirement:** Produce a clean, runnable Python script that takes a pandas DataFrame or CSV file of benchmark results as input and exports a single, fully offline `.html` file.

Decoupling the **benchmarking execution** from the **visualization step** using a centralized CSV or JSON file is the gold standard for benchmarking workflows.

Running Infomap across dozens or hundreds of networks takes compute time, whereas rendering an interactive HTML plot takes milliseconds. Keeping them separate means you run the benchmark once, record everything to a structured dataset, and then re-generate or tweak your HTML dashboard instantly whenever needed.

Here is a practical architecture to structure this pipeline effectively:

---

### Recommended Pipeline Architecture

1. **Benchmark Execution & Data Collection (`run_benchmarks.py`):**
* Downloads 2 datasets from each subpackage in `mapequation-networks`.


* Converts them to a standard network format (e.g., `.net` or edgelist).
* Runs each Infomap binary (`v1.7.1`, `v2.0.0`, `v2.15.1`, etc.) $N$ times per network (to capture runtime variance and minimal vs. average codelength).
* Calculates structural network properties (Nodes, Edges, Density, Directedness).
* Saves the raw aggregated metrics into a master CSV file: `benchmark_results.csv`.


2. **Interactive Visualization (`build_dashboard.py`):**
* Reads `benchmark_results.csv`.
* Generates the interactive HTML plot (Plotly/Bokeh) using the exact prompt specifications we defined earlier.



---

### Dataset Selection Strategy (2 per Subpackage)

To ensure a balanced sample spanning small, medium, and higher-order networks across the 7 indexed sources shown in the package documentation:

| Source Subpackage | Dataset Strengths

 | Selection Strategy (2 per set) |
| --- | --- | --- |
| `networks.snap`<br> | Large social / web / tech networks

 | 1 small social network, 1 medium web graph |
| `networks.netzschleuder`<br> | Domain-tagged, biological, transport

 | 1 biological network, 1 transportation network |
| `networks.konect`<br> | Temporal, signed, diverse edge types

 | 1 directed network, 1 undirected network |
| `networks.ogb`<br> | Graph-learning benchmarks

 | 1 citation network, 1 molecular/protein graph |
| `networks.pyg`<br> | Heterophilous, citation, web corpus

 | 1 small citation graph, 1 co-authorship graph |
| `networks.paths`<br> | Path data for memory networks

 | 2 curated path datasets (e.g., flight itineraries)

 |
| `networks.ahorn`<br> | Higher-order / hypergraphs

 | 1 simplicial complex, 1 hypergraph

 |

*Total: 14 diverse benchmark networks.*

---

### Core Data Schema (`benchmark_results.csv`)

To ensure your HTML plot generator has all necessary attributes, the master output file should follow this structure:

| Column Header | Description |
| --- | --- |
| `network_name` | Name / ID of the dataset |
| `source_package` | Subpackage source (e.g., `snap`, `netzschleuder`)

 |
| `num_nodes` ($N$) | Total node count |
| `num_edges` ($M$) | Total edge count |
| `density` | Graph density $2M / (N(N-1))$ |
| `version` | Infomap version tag (`v1.7.1`, `v2.0.0`, `v2.15.1`) |
| `num_trials` | Number of independent runs (e.g., 5 or 10) |
| `codelength_min` | Minimum codelength found across trials (best solution quality) |
| `codelength_avg` | Average codelength across trials (search stability) |
| `codelength_std` | Standard deviation of codelength |
| `runtime_avg_sec` | Average execution time in seconds |
| `peak_memory_mb` | Peak RAM usage during execution |

---

### Prompt for Claude / AI Code Generation

Here is a comprehensive prompt you can pass to Claude to implement the **data collection script**:

---

```text
Task: Write a Python script (`run_benchmarks.py`) that uses `mapequation-networks` to download benchmark datasets, execute multiple Infomap binaries, analyze network metrics, and export the aggregated results into a CSV file.

### Requirements:

1. Dataset Loading:
   - Import 2 datasets from each of the 7 available subpackages in `mapequation-networks`:
     `snap`, `netzschleuder`, `konect`, `ogb`, `pyg`, `paths`, and `ahorn`.
   - Select small-to-medium sized networks to keep total execution time reasonable.

2. Benchmark Execution:
   - For each dataset, compute core structural statistics:
     * Number of nodes (N)
     * Number of edges (M)
     * Graph density
     * Directed / Undirected status
   - Execute all compiled Infomap binaries stored in the `./bin/` directory (e.g., `infomap_v1.7.1.exe`, `infomap_v2.0.0.exe`, `infomap_v2.15.1.exe`) against each network.
   - Run each Infomap version multiple times (e.g., 5 trials) per network to gather statistical confidence.

3. Metric Analysis:
   For each (Network, Version) pair, compute and collect:
   - Minimal Codelength found across all trials
   - Average Codelength across trials
   - Codelength Standard Deviation
   - Average Runtime (seconds)
   - Peak RAM usage (MB) if accessible via process monitoring (e.g., `psutil`), or total process wall-time.

4. Output Export:
   - Save all aggregated metrics into a clean CSV file named `benchmark_results.csv`.
   - Ensure the CSV structure is flat and easily parsable by pandas for subsequent visualization generation.

Constraints:
- Include proper error handling in case a specific network download fails or a specific Infomap version crashes on a higher-order/directed network format.
- Do not generate any visualization or HTML rendering code in this script—focus strictly on data downloading, execution, analysis, and CSV export.

```