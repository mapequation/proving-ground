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
                "directed": r["directed"] == "True",
            }
            for r in rows
        },
        "versions": versions,
        "metrics": {key: series_for(key) for key, _ in METRICS},
    }


def render_html(rows: list[dict], chart_data: dict, csv_name: str) -> str:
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
{source_css_vars(0)}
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
{source_css_vars(1)}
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
{source_css_vars(1)}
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
  .intro a {{ color: var(--link); }}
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
  #source-filter label {{ cursor: pointer; display: flex; align-items: center; gap: 0.45rem; }}
  .swatch {{
    width: 0.8rem;
    height: 0.8rem;
    border-radius: 50%;
    flex: none;
    box-shadow: 0 0 0 2px var(--surface-2);
  }}
  .count {{ color: var(--text-secondary); font-size: 0.8rem; margin-left: auto; }}
  .btn-row {{ display: flex; gap: 0.5rem; margin-top: 0.4rem; }}
  #sort-controls {{ display: flex; flex-direction: column; gap: 0.5rem; }}
  #sort-key, #group-key {{ width: 100%; }}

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
  .chart-head {{ display: flex; align-items: center; gap: 0.75rem; margin-bottom: 0.25rem; }}
  .chart-head h2 {{ font-size: 1rem; margin: 0; flex: 1; }}
  .zoom-btns {{ display: flex; gap: 0.3rem; }}
  .zoom-btns button {{ padding: 0.15rem 0.55rem; background: var(--surface-1); }}
  .hint {{ color: var(--text-secondary); font-size: 0.78rem; margin: 0 0 0.5rem; }}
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
  <p class="subtitle">{len(rows)} (dataset, version) rows &middot; generated from {csv_name}</p>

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
    <p>Each network is one position on the horizontal axis; hover over a point to see its name and
    all versions' values. <strong>Colour</strong> shows the network source and <strong>marker
    shape</strong> the Infomap version (see each chart's legend). Use the panel on the left to show
    only some sources (hover a source to highlight its networks), to group the networks by source
    or by directed / undirected, and to order them, for example by size or by how one version
    performed (inside each group when grouped). In each chart, drag a rectangle to zoom in,
    Ctrl + scroll to zoom, Shift + drag to pan, and <em>Reset</em> to return to the full view.
    The full numbers are in the table at the bottom.</p>
  </div>

  <div class="layout">
    <aside class="sidebar">
      <div class="panel-section">
        <h3>Source</h3>
        <div id="source-filter"></div>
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
        <h3>Order by</h3>
        <div id="sort-controls">
          <select id="sort-key"></select>
          <button id="sort-dir" data-dir="asc">Ascending &uarr;</button>
        </div>
      </div>
    </aside>

    <main id="charts">{f'<p class="empty">No rows in {csv_name} yet.</p>' if not rows else ''}</main>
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

// Version identity: marker shape + line dash (colour is reserved for source).
const VERSION_STYLES = [
  {{ point: "circle", dash: [] }},
  {{ point: "triangle", dash: [6, 4] }},
  {{ point: "rect", dash: [2, 3] }},
  {{ point: "rectRot", dash: [10, 3, 2, 3] }},
];

const charts = [];
const selectedSources = new Set(CHART_DATA.sources || []);
let highlightedSource = null;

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

function versionStyle(i) {{
  return VERSION_STYLES[i % VERSION_STYLES.length];
}}

function formatValue(v) {{
  if (v == null) return "–";
  return Math.abs(v) >= 100 ? v.toFixed(0) : Math.abs(v) >= 1 ? v.toFixed(3) : v.toPrecision(3);
}}

function setHighlight(source) {{
  highlightedSource = source;
  charts.forEach((c) => c.update("none"));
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
  document.getElementById("group-key").addEventListener("change", applyFilter);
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

// [label, original index] pairs for the selected sources, in the chosen order:
// by group first (if any), then by the sort key. Missing values always sink to
// the end of their group regardless of direction.
function orderedDatasets() {{
  const asc = document.getElementById("sort-dir").dataset.dir === "asc";
  return CHART_DATA.datasets
    .map((label, i) => [label, i, sortValue(label, i), groupRank(label)])
    .filter(([label]) => selectedSources.has(sourceOf(label)))
    .sort((a, b) => {{
      if (a[3] !== b[3]) return a[3] - b[3];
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
  const ink = cssVar("--text-secondary");
  const surface = cssVar("--surface-2");
  const border = cssVar("--border");

  // Contiguous runs of one group, marked on every chart by dividers + names.
  const groups = [];
  labels.forEach((label, index) => {{
    const name = groupOf(label);
    if (name === null) return;
    const last = groups[groups.length - 1];
    if (last && last.name === name) last.end = index;
    else groups.push({{ name, start: index, end: index }});
  }});

  const groupDividers = {{
    id: "groupDividers",
    afterDatasetsDraw(chart) {{
      if (!groups.length) return;
      const {{ ctx, chartArea: area, scales: {{ x }} }} = chart;
      // Pixel halfway between network index-1 and index.
      const edge = (index) => (x.getPixelForValue(index - 1) + x.getPixelForValue(index)) / 2;
      ctx.save();
      ctx.beginPath();
      ctx.rect(area.left, area.top, area.right - area.left, area.bottom - area.top);
      ctx.clip();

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

      // Names centred over the visible part of each group, with a surface
      // halo so they stay readable over points; skipped when too narrow.
      ctx.setLineDash([]);
      ctx.font = "600 12px system-ui, sans-serif";
      ctx.textAlign = "center";
      ctx.textBaseline = "top";
      ctx.lineWidth = 4;
      ctx.lineJoin = "round";
      ctx.strokeStyle = surface;
      ctx.fillStyle = ink;
      for (const group of groups) {{
        const left = Math.max(group.start === 0 ? area.left : edge(group.start), area.left);
        const right = Math.min(group.end === labels.length - 1 ? area.right : edge(group.end + 1), area.right);
        if (right - left < ctx.measureText(group.name).width + 12) continue;
        ctx.strokeText(group.name, (left + right) / 2, area.top + 4);
        ctx.fillText(group.name, (left + right) / 2, area.top + 4);
      }}
      ctx.restore();
    }},
  }};

  const pointFill = (ctx) => {{
    const source = sourceOf(labels[ctx.dataIndex] || "");
    const color = sourceColor(source);
    return highlightedSource && source !== highlightedSource ? withAlpha(color, 0.25) : color;
  }};

  for (const {{ key, title }} of METRICS) {{
    const box = document.createElement("div");
    box.className = key === METRICS[0].key ? "chart-box wide" : "chart-box";
    box.innerHTML = `
      <div class="chart-head">
        <h2>${{title}}</h2>
        <div class="zoom-btns">
          <button data-zoom="in" title="Zoom in">+</button>
          <button data-zoom="out" title="Zoom out">&minus;</button>
          <button data-zoom="reset" title="Back to the full view">Reset</button>
        </div>
      </div>
      <p class="hint">Drag to zoom into an area · Ctrl + scroll to zoom · Shift + drag to pan</p>
      <div class="canvas-wrap"><canvas></canvas></div>`;
    container.appendChild(box);

    const series = CHART_DATA.metrics[key];
    const datasets = CHART_DATA.versions.map((version, vi) => ({{
      label: version,
      data: keep.map(([, i]) => series[version][i]),
      showLine: true,
      fill: false,
      borderColor: withAlpha(ink, 0.45),
      borderWidth: 1.5,
      borderDash: versionStyle(vi).dash,
      pointStyle: versionStyle(vi).point,
      pointRadius: 4,
      pointHoverRadius: 7,
      pointBackgroundColor: pointFill,
      pointBorderColor: surface,
      pointBorderWidth: 1,
      pointHoverBorderColor: cssVar("--text-primary"),
    }}));

    const chart = new Chart(box.querySelector("canvas"), {{
      type: "line",
      data: {{ labels, datasets }},
      plugins: [groupDividers],
      options: {{
        responsive: true,
        maintainAspectRatio: false,
        animation: false,
        interaction: {{ mode: "index", intersect: false }},
        plugins: {{
          legend: {{
            display: true,
            position: "top",
            title: {{ display: true, text: "Infomap version", font: {{ weight: "bold" }}, color: cssVar("--text-primary") }},
            labels: {{
              usePointStyle: true,
              color: cssVar("--text-primary"),
              generateLabels: (c) =>
                c.data.datasets.map((ds, i) => ({{
                  text: ds.label,
                  datasetIndex: i,
                  hidden: !c.isDatasetVisible(i),
                  pointStyle: ds.pointStyle,
                  fillStyle: ink,
                  strokeStyle: ink,
                  lineWidth: 1,
                  fontColor: cssVar("--text-primary"),
                }})),
            }},
          }},
          tooltip: {{
            usePointStyle: true,
            callbacks: {{
              title: (items) => (items.length ? labels[items[0].dataIndex] : ""),
              afterTitle: (items) => {{
                if (!items.length) return "";
                const info = CHART_DATA.info[labels[items[0].dataIndex]] || {{}};
                return `${{info.nodes ?? "?"}} nodes · ${{info.edges ?? "?"}} edges`;
              }},
              label: (item) => `Infomap ${{item.dataset.label}}: ${{formatValue(item.raw)}}`,
              labelColor: (item) => ({{
                borderColor: surface,
                backgroundColor: sourceColor(sourceOf(labels[item.dataIndex] || "")),
              }}),
            }},
          }},
          zoom: {{
            limits: {{ x: {{ min: "original", max: "original" }}, y: {{ min: "original", max: "original" }} }},
            zoom: {{
              mode: "xy",
              drag: {{ enabled: true, backgroundColor: withAlpha(ink, 0.12), borderColor: ink, borderWidth: 1 }},
              wheel: {{ enabled: true, modifierKey: "ctrl" }},
            }},
            pan: {{ enabled: true, mode: "xy", modifierKey: "shift" }},
          }},
        }},
        scales: {{
          x: {{
            offset: true,
            ticks: {{ display: false }},
            grid: {{ display: false }},
            title: {{ display: true, text: `Networks (${{labels.length}}) — hover a point for its name`, color: ink }},
          }},
          y: {{
            beginAtZero: true,
            grid: {{ color: border }},
            ticks: {{ color: ink }},
          }},
        }},
      }},
    }});
    box.querySelector('[data-zoom="in"]').addEventListener("click", () => chart.zoom(1.5));
    box.querySelector('[data-zoom="out"]').addEventListener("click", () => chart.zoom(1 / 1.5));
    box.querySelector('[data-zoom="reset"]').addEventListener("click", () => chart.resetZoom());
    charts.push(chart);
  }}
}}

if (window.ChartZoom) Chart.register(window.ChartZoom);

document.getElementById("theme-toggle").addEventListener("click", () => {{
  const root = document.documentElement;
  const current = root.getAttribute("data-theme");
  root.setAttribute("data-theme", current === "dark" ? "light" : "dark");
  renderFilter();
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
    out_path.write_text(render_html(rows, chart_data, csv_path.name), encoding="utf-8")
    print(f"Wrote {out_path} ({len(rows)} rows)")


if __name__ == "__main__":
    main()
