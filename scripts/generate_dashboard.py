"""Generate self-contained interactive HTML/JS Dashboard (Bonus Deliverable)."""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXP_DIR = ROOT / "outputs" / "experiments"
DASH_PATH = ROOT / "dashboard" / "index.html"


def main() -> None:
    comparison = json.loads((EXP_DIR / "comparison_summary.json").read_text())
    best_cfg = "cfg_a_fast_lite"
    if not (EXP_DIR / best_cfg / "consolidated_results.json").exists():
        best_cfg = comparison[0]["config"]

    consolidated = json.loads((EXP_DIR / best_cfg / "consolidated_results.json").read_text())
    best_eval = json.loads((EXP_DIR / best_cfg / "evaluation_report.json").read_text())
    gt = json.loads((ROOT / "data" / "ground_truth.json").read_text())

    embedded_data = {
        "best_config": best_cfg,
        "comparison": comparison,
        "consolidated": consolidated,
        "best_eval": best_eval,
        "ground_truth_meta": {
            "num_filings": gt["num_filings"],
            "num_companies": gt["num_companies"],
            "total_per_filing_records": gt["total_per_filing_records"],
            "total_consolidated_records": gt["total_consolidated_records"],
        },
    }

    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>10-K Geographic Revenue Extractor — Analytics Dashboard</title>
<style>
  :root {{
    --bg: #0b1120; --surface: #111827; --surface2: #1e293b; --border: #334155;
    --text: #f8fafc; --muted: #94a3b8; --accent: #10b981; --blue: #38bdf8;
    --purple: #a78bfa; --amber: #fbbf24; --red: #f87171;
  }}
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{ font-family: -apple-system, BlinkMacSystemFont, "Inter", "Segoe UI", sans-serif; background: var(--bg); color: var(--text); line-height: 1.5; padding: 24px; }}
  .container {{ max-width: 1320px; margin: 0 auto; }}
  header {{ display: flex; justify-content: space-between; align-items: flex-end; border-bottom: 1px solid var(--border); padding-bottom: 16px; margin-bottom: 24px; flex-wrap: wrap; gap: 12px; }}
  h1 {{ font-size: 1.65rem; font-weight: 700; letter-spacing: -0.02em; }}
  .subtitle {{ color: var(--muted); font-size: 0.92rem; margin-top: 4px; }}
  .badge {{ display: inline-block; padding: 4px 10px; border-radius: 999px; font-size: 0.78rem; font-weight: 600; background: rgba(16,185,129,0.16); color: var(--accent); border: 1px solid rgba(16,185,129,0.4); }}
  .badge-warn {{ background: rgba(251,191,36,0.15); color: var(--amber); border-color: rgba(251,191,36,0.4); }}
  .badge-err {{ background: rgba(248,113,113,0.15); color: var(--red); border-color: rgba(248,113,113,0.4); }}
  .badge-muted {{ background: rgba(148,163,184,0.15); color: var(--muted); border-color: rgba(148,163,184,0.35); }}
  .kpi-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 16px; margin-bottom: 24px; }}
  .card {{ background: var(--surface); border: 1px solid var(--border); border-radius: 12px; padding: 18px; }}
  .kpi-label {{ color: var(--muted); font-size: 0.8rem; text-transform: uppercase; letter-spacing: 0.05em; }}
  .kpi-val {{ font-size: 1.8rem; font-weight: 700; margin-top: 6px; }}
  .kpi-sub {{ font-size: 0.8rem; color: var(--muted); margin-top: 4px; }}
  .tabs {{ display: flex; gap: 8px; margin-bottom: 18px; flex-wrap: wrap; }}
  .tab {{ padding: 8px 16px; border-radius: 8px; border: 1px solid var(--border); background: var(--surface); color: var(--muted); cursor: pointer; font-weight: 600; font-size: 0.88rem; transition: all 0.15s; }}
  .tab.active {{ background: var(--accent); color: #052e16; border-color: var(--accent); }}
  .panel {{ display: none; }}
  .panel.active {{ display: block; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 0.86rem; }}
  th, td {{ padding: 10px 12px; text-align: left; border-bottom: 1px solid var(--border); }}
  th {{ color: var(--muted); font-weight: 600; font-size: 0.78rem; text-transform: uppercase; letter-spacing: 0.04em; background: var(--surface2); position: sticky; top: 0; }}
  tr:hover td {{ background: rgba(255,255,255,0.03); }}
  .num {{ text-align: right; font-variant-numeric: tabular-nums; }}
  .grid-2 {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(460px, 1fr)); gap: 18px; margin-bottom: 20px; }}
  .bar-row {{ display: flex; align-items: center; gap: 10px; margin: 10px 0; }}
  .bar-label {{ width: 195px; font-size: 0.84rem; color: var(--text); flex-shrink: 0; }}
  .bar-track {{ flex: 1; height: 22px; background: var(--surface2); border-radius: 6px; overflow: hidden; position: relative; }}
  .bar-fill {{ height: 100%; border-radius: 6px; transition: width 0.3s; }}
  .bar-val {{ width: 82px; text-align: right; font-size: 0.84rem; font-variant-numeric: tabular-nums; color: var(--muted); }}
  .controls {{ display: flex; gap: 12px; margin-bottom: 14px; flex-wrap: wrap; align-items: center; }}
  select, input {{ background: var(--surface2); border: 1px solid var(--border); color: var(--text); padding: 7px 11px; border-radius: 8px; font-size: 0.86rem; }}
  .table-wrap {{ max-height: 540px; overflow: auto; border: 1px solid var(--border); border-radius: 10px; }}
  h2 {{ font-size: 1.08rem; margin-bottom: 12px; font-weight: 600; }}
</style>
</head>
<body>
<div class="container">
  <header>
    <div>
      <h1>10-K Geographic Revenue Extraction Dashboard</h1>
      <div class="subtitle">Multi-Stage Pipeline Telemetry, Cross-Company Extracted Data &amp; Iteration Analysis (12 Filings / 10 Public Companies)</div>
    </div>
    <div id="header-badge" class="badge">Recommended Operating Point</div>
  </header>

  <div class="kpi-grid" id="kpi-grid"></div>

  <div class="tabs">
    <button class="tab active" onclick="showTab('companies', this)">Extracted Values Across Companies</button>
    <button class="tab" onclick="showTab('iterations', this)">Iterations &amp; Trade-offs</button>
    <button class="tab" onclick="showTab('taxonomy', this)">Failure Taxonomy &amp; Error Audit</button>
    <button class="tab" onclick="showTab('abstention', this)">Abstention &amp; Quality Signal</button>
  </div>

  <div id="panel-companies" class="panel active">
    <div class="card">
      <div class="controls">
        <label style="color:var(--muted);font-size:0.85rem;">Filter Company:
          <select id="companyFilter" onchange="renderCompanyTable()"><option value="ALL">All Companies (10)</option></select>
        </label>
        <label style="color:var(--muted);font-size:0.85rem;">
          <input type="checkbox" id="disagreeOnly" onchange="renderCompanyTable()" /> Show Cross-Filing Disagreements Only
        </label>
      </div>
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Company</th>
              <th>Fiscal Period</th>
              <th class="num">U.S. Revenue ($M)</th>
              <th class="num">Non-U.S. Revenue ($M)</th>
              <th class="num">Non-U.S. Share (%)</th>
              <th>Canonical Filing</th>
              <th>Page</th>
              <th>Quality / Reconciliation</th>
            </tr>
          </thead>
          <tbody id="company-tbody"></tbody>
        </table>
      </div>
    </div>
  </div>

  <div id="panel-iterations" class="panel">
    <div class="grid-2">
      <div class="card">
        <h2>End-to-End Accuracy Across Configurations (%)</h2>
        <div id="chart-acc"></div>
      </div>
      <div class="card">
        <h2>p95 End-to-End Latency (Target ≤ 10.0s)</h2>
        <div id="chart-lat"></div>
      </div>
    </div>
    <div class="card">
      <h2>Full Configuration Comparison (Accuracy, Per-Stage Recall, Tokens, Latency &amp; Cost)</h2>
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Configuration</th>
              <th>Model</th>
              <th>Locator</th>
              <th class="num">E2E Acc</th>
              <th class="num">Locate Recall</th>
              <th class="num">Extract|Loc</th>
              <th class="num">Wrong-Col</th>
              <th class="num">p95 Latency</th>
              <th class="num">Mean Tokens</th>
              <th class="num">Total Cost</th>
            </tr>
          </thead>
          <tbody id="iter-tbody"></tbody>
        </table>
      </div>
    </div>
  </div>

  <div id="panel-taxonomy" class="panel">
    <div class="card" style="margin-bottom:18px;">
      <div class="controls">
        <label style="color:var(--muted);font-size:0.85rem;">Inspect Configuration:
          <select id="taxConfigSelect" onchange="renderTaxonomy()"></select>
        </label>
      </div>
      <h2>Failure Taxonomy Breakdown &amp; First-Stage Attribution</h2>
      <div id="tax-summary" style="margin-bottom:14px;"></div>
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Error Category</th>
              <th class="num">Count</th>
              <th>Example Filing, Field &amp; Period</th>
              <th class="num">Ground Truth</th>
              <th class="num">Predicted</th>
              <th>GT Page → Pred Page</th>
            </tr>
          </thead>
          <tbody id="tax-tbody"></tbody>
        </table>
      </div>
    </div>
  </div>

  <div id="panel-abstention" class="panel">
    <div class="grid-2">
      <div class="card">
        <h2>Label-Free Quality Signal Validation</h2>
        <div id="quality-stats"></div>
      </div>
      <div class="card">
        <h2>Abstention Sweep (Wrong = -2, Abstain = 0, Right = +1)</h2>
        <div class="controls">
          <label style="color:var(--muted);font-size:0.85rem;">Config:
            <select id="absConfigSelect" onchange="renderAbstention()"></select>
          </label>
        </div>
        <div class="table-wrap" style="max-height:360px;">
          <table>
            <thead>
              <tr>
                <th class="num">Conf. Threshold</th>
                <th class="num">Coverage</th>
                <th class="num">Selective Acc</th>
                <th class="num">Wrong Rate</th>
                <th class="num">Utility Score</th>
              </tr>
            </thead>
            <tbody id="abs-tbody"></tbody>
          </table>
        </div>
      </div>
    </div>
  </div>
</div>

<script>
const DATA = {json.dumps(embedded_data)};

function fmtNum(v) {{
  if (v === null || v === undefined) return '<span class="badge badge-muted">not_found</span>';
  return Number(v).toLocaleString('en-US', {{ minimumFractionDigits: 1, maximumFractionDigits: 2 }});
}}

function showTab(id, btn) {{
  document.querySelectorAll('.panel').forEach(p => p.classList.remove('active'));
  document.querySelectorAll('.tab').forEach(t => t.classList.remove('active'));
  document.getElementById('panel-' + id).classList.add('active');
  btn.classList.add('active');
}}

function init() {{
  const best = DATA.comparison.find(c => c.config === DATA.best_config) || DATA.comparison[0];
  document.getElementById('header-badge').textContent = 'Operating Point: ' + best.config + ' (' + best.model + ')';

  const kpis = [
    {{ label: 'End-to-End Accuracy', val: (best.summary.end_to_end_accuracy * 100).toFixed(1) + '%', sub: best.summary.total_correct + ' / ' + best.summary.total_records + ' records' }},
    {{ label: 'Locate Recall@4', val: (best.summary.locate_recall * 100).toFixed(1) + '%', sub: best.summary.locate_hits + ' / ' + best.summary.locate_total + ' filings' }},
    {{ label: 'p95 Latency', val: best.telemetry.latency_p95_s.toFixed(2) + 's', sub: 'Target ≤ 10.0s (mean ' + best.telemetry.latency_mean_s.toFixed(2) + 's)' }},
    {{ label: 'Mean Tokens / 10-K', val: Math.round(best.telemetry.tokens_mean).toLocaleString(), sub: 'Budget ≤ 12,000 (p95 ' + Math.round(best.telemetry.tokens_p95).toLocaleString() + ')' }},
    {{ label: 'Cost / 12 Filings', val: '$' + best.telemetry.cost_total_usd.toFixed(4), sub: '$' + best.telemetry.cost_mean_usd.toFixed(5) + ' per 10-K' }},
    {{ label: 'Restatements Resolved', val: best.summary.cross_filing_disagreements_resolved, sub: 'Latest filing_date wins (3M)' }},
  ];
  document.getElementById('kpi-grid').innerHTML = kpis.map(k => `
    <div class="card">
      <div class="kpi-label">${{k.label}}</div>
      <div class="kpi-val">${{k.val}}</div>
      <div class="kpi-sub">${{k.sub}}</div>
    </div>`).join('');

  // Populate company dropdown
  const companies = [...new Set(DATA.consolidated.map(r => r.company))].sort();
  const cSel = document.getElementById('companyFilter');
  companies.forEach(c => {{ const o = document.createElement('option'); o.value = c; o.textContent = c; cSel.appendChild(o); }});

  // Populate config dropdowns
  ['taxConfigSelect', 'absConfigSelect'].forEach(selId => {{
    const sel = document.getElementById(selId);
    DATA.comparison.forEach(r => {{
      const o = document.createElement('option');
      o.value = r.config;
      o.textContent = r.config + ' (' + (r.summary.end_to_end_accuracy * 100).toFixed(1) + '%)';
      sel.appendChild(o);
    }});
    if (selId === 'taxConfigSelect') sel.value = DATA.comparison[0].config;
    if (selId === 'absConfigSelect') sel.value = DATA.best_config;
  }});

  renderCompanyTable();
  renderIterations();
  renderTaxonomy();
  renderAbstention();
}}

function renderCompanyTable() {{
  const filter = document.getElementById('companyFilter').value;
  const disOnly = document.getElementById('disagreeOnly').checked;
  const grouped = {{}};
  DATA.consolidated.forEach(r => {{
    const k = r.company + '||' + r.fiscal_period;
    if (!grouped[k]) grouped[k] = {{ company: r.company, fy: r.fiscal_period, filing: r.canonical_filing_id, page: r.source_page, q: r.quality_score, disagree: false, superseded: [] }};
    grouped[k][r.field] = r.value;
    if (r.disagreement_detected) {{
      grouped[k].disagree = true;
      if (r.field === 'us_revenue') grouped[k].superseded = r.superseded_observations;
    }}
  }});

  const rows = Object.values(grouped)
    .filter(r => (filter === 'ALL' || r.company === filter) && (!disOnly || r.disagree))
    .sort((a, b) => a.company.localeCompare(b.company) || b.fy.localeCompare(a.fy));

  document.getElementById('company-tbody').innerHTML = rows.map(r => {{
    let badges = `<span class="badge">Q=${{(r.q || 0).toFixed(2)}}</span>`;
    if (r.disagree) {{
      const oldVal = r.superseded && r.superseded[0] ? r.superseded[0].value : '?';
      badges += ` <span class="badge badge-warn" title="Prior 10-K US Rev: ${{oldVal}}">Restated (prior: ${{oldVal}})</span>`;
    }}
    return `<tr>
      <td><strong>${{r.company}}</strong></td>
      <td>${{r.fy}}</td>
      <td class="num">${{fmtNum(r.us_revenue)}}</td>
      <td class="num">${{fmtNum(r.non_us_revenue)}}</td>
      <td class="num">${{r.non_us_revenue_share_pct != null ? r.non_us_revenue_share_pct.toFixed(2) + '%' : fmtNum(null)}}</td>
      <td>${{r.filing}}</td>
      <td>${{r.page ? 'p.' + r.page : '—'}}</td>
      <td>${{badges}}</td>
    </tr>`;
  }}).join('');
}}

function renderIterations() {{
  const maxLat = Math.max(12, ...DATA.comparison.map(r => r.telemetry.latency_p95_s));
  document.getElementById('chart-acc').innerHTML = DATA.comparison.map(r => {{
    const pct = (r.summary.end_to_end_accuracy * 100).toFixed(1);
    const col = r.config === DATA.best_config ? 'var(--accent)' : (r.config.startsWith('exp_') ? 'var(--red)' : 'var(--blue)');
    return `<div class="bar-row">
      <div class="bar-label">${{r.config}}</div>
      <div class="bar-track"><div class="bar-fill" style="width:${{pct}}%;background:${{col}};"></div></div>
      <div class="bar-val">${{pct}}%</div>
    </div>`;
  }}).join('');

  document.getElementById('chart-lat').innerHTML = DATA.comparison.map(r => {{
    const lat = r.telemetry.latency_p95_s;
    const w = Math.min(100, (lat / maxLat) * 100).toFixed(1);
    const col = lat <= 10.0 ? 'var(--accent)' : 'var(--red)';
    return `<div class="bar-row">
      <div class="bar-label">${{r.config}}</div>
      <div class="bar-track"><div class="bar-fill" style="width:${{w}}%;background:${{col}};"></div></div>
      <div class="bar-val">${{lat.toFixed(2)}}s</div>
    </div>`;
  }}).join('');

  document.getElementById('iter-tbody').innerHTML = DATA.comparison.map(r => `<tr>
    <td><strong>${{r.config}}</strong>${{r.config === DATA.best_config ? ' <span class="badge">★</span>' : ''}}</td>
    <td>${{r.model}}</td>
    <td>${{r.locator}}</td>
    <td class="num">${{(r.summary.end_to_end_accuracy*100).toFixed(1)}}%</td>
    <td class="num">${{(r.summary.locate_recall*100).toFixed(1)}}%</td>
    <td class="num">${{(r.summary.extract_accuracy_given_locate*100).toFixed(1)}}%</td>
    <td class="num">${{r.summary.wrong_period_column_count}}</td>
    <td class="num">${{r.telemetry.latency_p95_s.toFixed(2)}}s</td>
    <td class="num">${{Math.round(r.telemetry.tokens_mean).toLocaleString()}}</td>
    <td class="num">$${{r.telemetry.cost_total_usd.toFixed(4)}}</td>
  </tr>`).join('');
}}

function renderTaxonomy() {{
  const cfgName = document.getElementById('taxConfigSelect').value;
  const row = DATA.comparison.find(c => c.config === cfgName);
  const fsa = Object.entries(row.first_stage_attribution || {{}}).map(([k, v]) => `<span class="badge badge-err" style="margin-right:8px;">${{k}}: ${{v}}</span>`).join('');
  document.getElementById('tax-summary').innerHTML = fsa || '<span class="badge">Zero errors!</span>';

  const entries = Object.entries(row.failure_taxonomy || {{}});
  if (!entries.length) {{
    document.getElementById('tax-tbody').innerHTML = '<tr><td colspan="6" style="text-align:center;color:var(--accent);">No errors recorded in this configuration.</td></tr>';
    return;
  }}
  document.getElementById('tax-tbody').innerHTML = entries.map(([cat, info]) => {{
    const ex = info.examples[0] || {{}};
    return `<tr>
      <td><strong>${{cat}}</strong></td>
      <td class="num">${{info.count}}</td>
      <td>${{ex.filing_id || ''}} · ${{ex.field || ''}} · ${{ex.fiscal_period || ''}}</td>
      <td class="num">${{fmtNum(ex.gt_value)}}</td>
      <td class="num">${{fmtNum(ex.pred_value)}}</td>
      <td>p.${{ex.gt_page || '—'}} → p.${{ex.pred_page || '—'}}</td>
    </tr>`;
  }}).join('');
}}

function renderAbstention() {{
  const cfgName = document.getElementById('absConfigSelect').value;
  const row = DATA.comparison.find(c => c.config === cfgName);
  const q = row.quality_signal_validation;
  document.getElementById('quality-stats').innerHTML = `
    <p style="margin-bottom:10px;color:var(--muted);font-size:0.9rem;">Computed purely from document-internal checks (table additivity, IS reconciliation, verbatim page grounding, column order, YoY scale) — <strong>zero ground truth required</strong>.</p>
    <table>
      <tr><td>Quality Score AUROC</td><td class="num"><strong>${{q.auroc !== null ? q.auroc : 'N/A (all correct)'}}</strong></td></tr>
      <tr><td>Point-Biserial Correlation (r)</td><td class="num"><strong>${{q.point_biserial_r !== null ? q.point_biserial_r : 'N/A'}}</strong></td></tr>
      <tr><td>Accuracy when Quality ≥ 0.85</td><td class="num"><strong>${{q.high_quality_accuracy !== null ? (q.high_quality_accuracy*100).toFixed(1) + '% (n=' + q.high_quality_count + ')' : 'N/A'}}</strong></td></tr>
      <tr><td>Accuracy when Quality &lt; 0.85</td><td class="num"><strong>${{q.low_quality_accuracy !== null ? (q.low_quality_accuracy*100).toFixed(1) + '% (n=' + q.low_quality_count + ')' : 'N/A'}}</strong></td></tr>
    </table>`;

  document.getElementById('abs-tbody').innerHTML = row.abstention_curve.map(pt => `<tr>
    <td class="num">${{pt.threshold.toFixed(2)}}</td>
    <td class="num">${{(pt.coverage*100).toFixed(1)}}%</td>
    <td class="num">${{(pt.selective_accuracy*100).toFixed(1)}}%</td>
    <td class="num">${{(pt.wrong_rate*100).toFixed(1)}}%</td>
    <td class="num">${{pt.utility_score.toFixed(3)}}</td>
  </tr>`).join('');
}}

init();
</script>
</body>
</html>
"""
    DASH_PATH.parent.mkdir(parents=True, exist_ok=True)
    DASH_PATH.write_text(html, encoding="utf-8")
    print(f"Generated interactive dashboard at {DASH_PATH}")


if __name__ == "__main__":
    main()
