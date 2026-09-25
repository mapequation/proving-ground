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
        "versions": versions,
        "metrics": {key: series_for(key) for key, _ in METRICS},
    }


def render_html(rows: list[dict], chart_data: dict) -> str:
    fieldnames = list(rows[0].keys()) if rows else []
    table_header = "".join(f"<th>{name}</th>" for name in fieldnames)
    table_rows = "\n".join(
        "<tr>" + "".join(f"<td>{row.get(name, '')}</td>" for name in fieldnames) + "</tr>"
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
    max-width: 1100px;
    margin: 0 auto;
    padding: 1.5rem 1rem 3rem;
  }}
  h1 {{ font-size: 1.4rem; margin-bottom: 0.25rem; }}
  .subtitle {{ color: var(--text-secondary); margin-top: 0; }}
  #theme-toggle {{
    float: right;
    background: var(--surface-2);
    color: var(--text-primary);
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 0.4rem 0.8rem;
    cursor: pointer;
  }}
  .chart-box {{
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 1rem;
    margin-bottom: 1.5rem;
    background: var(--surface-2);
  }}
  .chart-box h2 {{ font-size: 1rem; margin: 0 0 0.75rem; }}
  table {{ border-collapse: collapse; width: 100%; font-size: 0.85rem; }}
  th, td {{ border: 1px solid var(--border); padding: 0.4rem 0.6rem; text-align: left; }}
  th {{ background: var(--surface-2); color: var(--text-secondary); }}
  .empty {{ color: var(--text-secondary); font-style: italic; }}
</style>
</head>
<body>
<div class="viz-root">
  <button id="theme-toggle">Toggle theme</button>
  <h1>Infomap Benchmark Report</h1>
  <p class="subtitle">{len(rows)} (dataset, version) rows &middot; generated from benchmark_results.csv</p>

  <div id="charts">{'<p class="empty">No rows in benchmark_results.csv yet.</p>' if not rows else ''}</div>

  <h2>Full results table</h2>
  <table>
    <thead><tr>{table_header}</tr></thead>
    <tbody>
{table_rows}
    </tbody>
  </table>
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

function renderCharts() {{
  const container = document.getElementById("charts");
  if (!CHART_DATA.datasets || !CHART_DATA.datasets.length) return;

  charts.forEach((c) => c.destroy());
  charts.length = 0;
  container.innerHTML = "";

  for (const {{ key, title }} of METRICS) {{
    const box = document.createElement("div");
    box.className = "chart-box";
    box.innerHTML = `<h2>${{title}}</h2><canvas></canvas>`;
    container.appendChild(box);

    const series = CHART_DATA.metrics[key];
    const datasets = CHART_DATA.versions.map((version, i) => ({{
      label: version,
      data: series[version],
      backgroundColor: slotColor(i),
    }}));

    const chart = new Chart(box.querySelector("canvas"), {{
      type: "bar",
      data: {{ labels: CHART_DATA.datasets, datasets }},
      options: {{
        plugins: {{ legend: {{ display: true, position: "top" }} }},
        scales: {{
          x: {{ ticks: {{ autoSkip: false, maxRotation: 30, minRotation: 0 }} }},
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

renderCharts();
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
