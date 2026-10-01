"""Render benchmark_results.csv as a standalone HTML comparison report.

Reads whatever rows are currently in the CSV -- any number of datasets or
Infomap versions -- so it can be rerun as-is after a bigger run later; nothing
here is sized to today's 3-dataset pass specifically.

Usage: python generate_report.py [csv_path] [html_out_path]
"""

from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent
DEFAULT_CSV = REPO_ROOT / "benchmark_results.csv"
DEFAULT_OUT = REPO_ROOT / "benchmark_report.html"

METRICS = [
    ("avg_codelength", "Average codelength (bits, lower is better)"),
    ("avg_runtime_s", "Average runtime (s, lower is better)"),
    ("avg_peak_ram_mb", "Average peak RAM (MB, lower is better)"),
]

# references/palette.md categorical slots 1-4 (light / dark). Three Infomap
# versions is the common case; a 4th still validates, a 5th+ should fold into
# "Other" or facet per the dataviz skill's series-count ladder.
SLOT_COLORS_LIGHT = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100"]
SLOT_COLORS_DARK = ["#3987e5", "#d95926", "#199e70", "#c98500"]


def load_rows(csv_path: Path) -> list[dict]:
    with open(csv_path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def to_number(value: str) -> float | None:
    if value in (None, ""):
        return None
    return float(value)


def build_chart_data(rows: list[dict]) -> dict:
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

    return {
        "datasets": dataset_labels,
        "sources": sorted({r["source"] for r in rows}),
        "info": {
            f"{r['source']}/{r['dataset']}": {
                "nodes": to_number(r["nodes"]),
                "edges": to_number(r["edges"]),
                "density": to_number(r["density"]),
            }
            for r in rows
        },
        "versions": versions,
        "metrics": {key: series_for(key) for key, _ in METRICS},
    }


def render_html(rows: list[dict], chart_data: dict) -> str:
    fieldnames = list(rows[0].keys()) if rows else []
    table_header = "".join(f"<th>{name}</th>" for name in fieldnames)
    table_rows = "\n".join(
        f'<tr data-source="{row["source"]}" data-label="{row["source"]}/{row["dataset"]}">' + "".join(f"<td>{row.get(name, '')}</td>" for name in fieldnames) + "</tr>"
        for row in rows
    )
    metrics_json = json.dumps([{"key": key, "title": title} for key, title in METRICS])
    data_json = json.dumps(chart_data)

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<title>Infomap Benchmark Report</title>
<script src="https://cdn.jsdelivr.net/npm/chart.js@4"></script>
<style>
  .viz-root {{
    color-scheme: light;
    --surface-1: #fcfcfb;
    --surface-2: #f0efec;
    --text-primary: #0b0b0b;
    --text-secondary: #52514e;
    --border: #dedcd6;
    --slot-1: {SLOT_COLORS_LIGHT[0]};
    --slot-2: {SLOT_COLORS_LIGHT[1]};
    --slot-3: {SLOT_COLORS_LIGHT[2]};
    --slot-4: {SLOT_COLORS_LIGHT[3]};
  }}
  @media (prefers-color-scheme: dark) {{
    :root:where(:not([data-theme="light"])) .viz-root {{
      color-scheme: dark;
      --surface-1: #1a1a19;
      --surface-2: #232320;
      --text-primary: #ffffff;
      --text-secondary: #c3c2b7;
      --border: #3a3a36;
      --slot-1: {SLOT_COLORS_DARK[0]};
      --slot-2: {SLOT_COLORS_DARK[1]};
      --slot-3: {SLOT_COLORS_DARK[2]};
      --slot-4: {SLOT_COLORS_DARK[3]};
    }}
  }}
  :root[data-theme="dark"] .viz-root {{
    color-scheme: dark;
    --surface-1: #1a1a19;
    --surface-2: #232320;
    --text-primary: #ffffff;
    --text-secondary: #c3c2b7;
    --border: #3a3a36;
    --slot-1: {SLOT_COLORS_DARK[0]};
    --slot-2: {SLOT_COLORS_DARK[1]};
    --slot-3: {SLOT_COLORS_DARK[2]};
    --slot-4: {SLOT_COLORS_DARK[3]};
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
  .intro {{
    max-width: 75ch;
    line-height: 1.5;
    color: var(--text-secondary);
    margin-bottom: 1.5rem;
  }}
  .intro p {{ margin: 0 0 0.6rem; }}
  .intro ul {{ margin: 0 0 0.6rem; padding-left: 1.25rem; }}
  .intro strong {{ color: var(--text-primary); }}
  .intro a {{ color: var(--slot-1); }}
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
  #source-filter {{ display: flex; flex-direction: column; gap: 0.4rem; }}
  #source-filter label {{ cursor: pointer; }}
  .btn-row {{ display: flex; gap: 0.5rem; margin-top: 0.4rem; }}
  #sort-controls {{ display: flex; flex-direction: column; gap: 0.5rem; }}
  #sort-key {{ width: 100%; }}

  #charts {{
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 1.5rem;
  }}
  .chart-box {{
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 1rem;
    background: var(--surface-2);
    min-width: 0;
  }}
  .chart-box.wide {{ grid-column: 1 / -1; }}
  .chart-box h2 {{ font-size: 1rem; margin: 0 0 0.75rem; }}
  .chart-box .canvas-wrap {{ position: relative; height: 320px; }}
  .chart-box.wide .canvas-wrap {{ height: 360px; }}

  .results {{
    margin-top: 2.5rem;
    padding-top: 1.5rem;
    border-top: 2px solid var(--border);
  }}
  .results h2 {{ font-size: 1.1rem; margin: 0 0 0.75rem; }}
  .table-wrap {{ overflow-x: auto; border: 1px solid var(--border); border-radius: 8px; }}
  table {{ border-collapse: collapse; width: 100%; font-size: 0.85rem; }}
  th, td {{ border-bottom: 1px solid var(--border); padding: 0.4rem 0.6rem; text-align: left; white-space: nowrap; }}
  th {{ background: var(--surface-2); color: var(--text-secondary); position: sticky; top: 0; }}
  .empty {{ color: var(--text-secondary); font-style: italic; }}

  @media (max-width: 900px) {{
    .layout {{ grid-template-columns: minmax(0, 1fr); }}
    .sidebar {{ position: static; }}
    #charts {{ grid-template-columns: minmax(0, 1fr); }}
  }}
</style>
</head>
<body>
<div class="viz-root">
  <button id="theme-toggle">Toggle theme</button>
  <h1>Infomap Benchmark Report</h1>
  <p class="subtitle">{len(rows)} (dataset, version) rows &middot; generated from benchmark_results.csv</p>

  <div class="intro">
    <p>Welcome! This report compares how different releases of
    <a href="https://www.mapequation.org/infomap/" target="_blank" rel="noopener">Infomap</a>
    perform on the same set of real-world networks. Each network was clustered several times with
    every version, and the results were averaged.</p>
    <ul>
      <li><strong>Average codelength</strong> (bits): the quality of the community partition found.
      Lower means a better compression of random-walk flow, so a better partition.</li>
      <li><strong>Average runtime</strong> (s): wall-clock time per run.</li>
      <li><strong>Average peak RAM</strong> (MB): highest memory use during a run.</li>
    </ul>
    <p>Networks are on the horizontal axis and each colour is one Infomap version. Use the panel
    on the left to show only some network sources or to re-order the networks, for example by
    size or by how one version performed. The full numbers are in the table at the bottom.</p>
  </div>

  <div class="layout">
    <aside class="sidebar">
      <div class="panel-section">
        <h3>Source</h3>
        <div id="source-filter"></div>
      </div>
      <div class="panel-section">
        <h3>Order by</h3>
        <div id="sort-controls">
          <select id="sort-key"></select>
          <button id="sort-dir" data-dir="asc">Ascending &uarr;</button>
        </div>
      </div>
    </aside>

    <main id="charts">{'<p class="empty">No rows in benchmark_results.csv yet.</p>' if not rows else ''}</main>
  </div>

  <section class="results">
    <h2>Full results table</h2>
    <div class="table-wrap">
      <table>
        <thead><tr>{table_header}</tr></thead>
        <tbody>
{table_rows}
        </tbody>
      </table>
    </div>
  </section>
</div>

<script>
const CHART_DATA = {data_json};
const METRICS = {metrics_json};
const SLOT_VARS = ["--slot-1", "--slot-2", "--slot-3", "--slot-4"];

function slotColor(index) {{
  return getComputedStyle(document.querySelector(".viz-root")).getPropertyValue(
    SLOT_VARS[index % SLOT_VARS.length]
  ).trim();
}}

const charts = [];
const selectedSources = new Set(CHART_DATA.sources || []);

function sourceOf(label) {{
  return label.split("/")[0];
}}

function renderFilter() {{
  const bar = document.getElementById("source-filter");
  if (!CHART_DATA.sources || !CHART_DATA.sources.length) {{
    bar.style.display = "none";
    return;
  }}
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
    label.append(box, " " + source);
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
  const options = [
    ["csv", "CSV order"],
    ["nodes", "Number of nodes"],
    ["edges", "Number of edges"],
    ["density", "Density"],
  ];
  for (const {{ key, title }} of METRICS) {{
    for (const version of CHART_DATA.versions) {{
      options.push([`metric:${{key}}:${{version}}`, `${{title.split(" (")[0]}} — Infomap ${{version}}`]);
    }}
  }}
  select.innerHTML = options.map(([v, t]) => `<option value="${{v}}">${{t}}</option>`).join("");
  select.addEventListener("change", applyFilter);
  const dirBtn = document.getElementById("sort-dir");
  dirBtn.addEventListener("click", () => {{
    const asc = dirBtn.dataset.dir !== "asc";
    dirBtn.dataset.dir = asc ? "asc" : "desc";
    dirBtn.innerHTML = asc ? "Ascending &uarr;" : "Descending &darr;";
    applyFilter();
  }});
}}

function sortValue(label, i) {{
  const key = document.getElementById("sort-key").value;
  if (key === "csv") return i;
  if (key.startsWith("metric:")) {{
    const [, metric, version] = key.split(":");
    return CHART_DATA.metrics[metric][version][i];
  }}
  return CHART_DATA.info[label][key];
}}

// [label, original index] pairs for the selected sources, in the chosen order.
// Missing values always sink to the end regardless of direction.
function orderedDatasets() {{
  const asc = document.getElementById("sort-dir").dataset.dir === "asc";
  return CHART_DATA.datasets
    .map((label, i) => [label, i, sortValue(label, i)])
    .filter(([label]) => selectedSources.has(sourceOf(label)))
    .sort((a, b) => {{
      if (a[2] == null) return b[2] == null ? a[1] - b[1] : 1;
      if (b[2] == null) return -1;
      return (asc ? a[2] - b[2] : b[2] - a[2]) || a[1] - b[1];
    }})
    .map(([label, i]) => [label, i]);
}}

function applyFilter() {{
  document.querySelectorAll("tbody tr[data-source]").forEach((tr) => {{
    tr.style.display = selectedSources.has(tr.dataset.source) ? "" : "none";
  }});
  const tbody = document.querySelector("tbody");
  const rank = new Map(orderedDatasets().map(([label], pos) => [label, pos]));
  Array.from(tbody.rows)
    .sort((a, b) => (rank.get(a.dataset.label) ?? Infinity) - (rank.get(b.dataset.label) ?? Infinity))
    .forEach((tr) => tbody.appendChild(tr));
  renderCharts();
}}

function renderCharts() {{
  const container = document.getElementById("charts");
  if (!CHART_DATA.datasets || !CHART_DATA.datasets.length) return;

  charts.forEach((c) => c.destroy());
  charts.length = 0;
  container.innerHTML = "";

  const keep = orderedDatasets();
  if (!keep.length) {{
    container.innerHTML = '<p class="empty">No sources selected.</p>';
    return;
  }}
  const labels = keep.map(([label]) => label);

  for (const {{ key, title }} of METRICS) {{
    const box = document.createElement("div");
    box.className = key === METRICS[0].key ? "chart-box wide" : "chart-box";
    box.innerHTML = `<h2>${{title}}</h2><div class="canvas-wrap"><canvas></canvas></div>`;
    container.appendChild(box);

    const series = CHART_DATA.metrics[key];
    const datasets = CHART_DATA.versions.map((version, i) => ({{
      label: version,
      data: keep.map(([, i]) => series[version][i]),
      backgroundColor: slotColor(i),
      borderColor: slotColor(i),
      showLine: true,
      borderWidth: 2,
      fill: false,
      pointRadius: 6,
      pointHoverRadius: 8,
    }}));

    const chart = new Chart(box.querySelector("canvas"), {{
      type: "line",
      data: {{ labels, datasets }},
      options: {{
        responsive: true,
        maintainAspectRatio: false,
        plugins: {{
          legend: {{
            display: true,
            position: "top",
            title: {{ display: true, text: "Infomap version", font: {{ weight: "bold" }} }},
          }},
        }},
        scales: {{
          x: {{ offset: true, ticks: {{ autoSkip: false, maxRotation: 30, minRotation: 0 }} }},
          y: {{ beginAtZero: true }},
        }},
      }},
    }});
    charts.push(chart);
  }}
}}

document.getElementById("theme-toggle").addEventListener("click", () => {{
  const root = document.documentElement;
  const current = root.getAttribute("data-theme");
  root.setAttribute("data-theme", current === "dark" ? "light" : "dark");
  renderCharts();
}});

renderFilter();
renderSortControls();
applyFilter();
</script>
</body>
</html>
"""


def main() -> None:
    csv_path = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_CSV
    out_path = Path(sys.argv[2]) if len(sys.argv) > 2 else DEFAULT_OUT

    if not csv_path.exists():
        print(f"{csv_path} does not exist yet -- run run_benchmarks.py first.", file=sys.stderr)
        sys.exit(1)

    rows = load_rows(csv_path)
    chart_data = build_chart_data(rows)
    out_path.write_text(render_html(rows, chart_data), encoding="utf-8")
    print(f"Wrote {out_path} ({len(rows)} rows)")


if __name__ == "__main__":
    main()
