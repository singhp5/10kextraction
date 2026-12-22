# 10-K Entity-Wide Geographic Revenue Extraction Under Constraints

A modular, fully instrumented multi-stage extraction system for extracting **U.S. Revenue**, **Non-U.S. Revenue**, and **Non-U.S. Revenue Share (%)** across all fiscal periods from SEC Form 10-K PDFs under strict latency (**p95 ≤ 10.0s**) and token (**mean ≤ 12,000 tokens/doc**) budgets.

## Repository Layout

```
├── docs/
│   ├── field_spec.md              # Deliverable 2: 1-page Field Specification
│   ├── writeup.md                 # Deliverable 4: ≤3-page Technical Write-up
│   └── figures/                   # Trade-off, latency breakdown, abstention & taxonomy plots
├── data/
│   ├── filings/                   # 12 authentic SEC EDGAR 10-K PDFs (10 companies + 2 prior-year)
│   └── ground_truth.json          # Deliverable 3: 108 verified records + page numbers
├── src/tenk_extractor/            # Deliverable 1: Multi-stage pipeline & evaluation harness
│   ├── parser.py                  # Stage 1: Fast pypdfium2 + targeted pdfplumber tables
│   ├── locator.py                 # Stage 2: Structural + Income-Statement Revenue Anchoring
│   ├── extractor.py               # Stage 3: Gemini Structured Outputs (+ optional LLM audit)
│   ├── normalizer.py              # Stage 4 & 5: Deterministic normalization + label-free quality
│   ├── pipeline.py                # End-to-end orchestrator + telemetry
│   ├── evaluator.py               # Per-stage metrics, first-stage attribution, taxonomy, abstention
│   └── cli.py                     # One-command CLI for any unseen directory of PDFs
├── scripts/
│   ├── fetch_10k_pdfs.py          # Reproducible SEC EDGAR 10-K downloader & renderer
│   ├── build_ground_truth.py      # Verified ground truth builder
│   ├── run_experiments.py         # Runs full iteration & trade-off benchmark matrix
│   ├── generate_plots.py          # Produces matplotlib charts in docs/figures/
│   └── generate_dashboard.py      # Generates self-contained interactive HTML dashboard
├── dashboard/index.html           # Deliverable 5 (Bonus): Interactive analytics dashboard
└── tests/test_pipeline_units.py   # Unit tests for normalization, guards & reconciliation
```

## Quick Start (One Command on Any Directory of PDFs)

1. Set your Google Gemini API key in `.env`:
   ```bash
   cp .env.example .env
   # Edit .env and set GEMINI_API_KEY=...
   ```
2. Run on any directory of 10-K PDFs:
   ```bash
   PYTHONPATH=src .venv/bin/python -m tenk_extractor.cli \
     --input-dir data/filings \
     --output-dir outputs/run_default \
     --config cfg_a_fast_lite \
     --ground-truth data/ground_truth.json
   ```
   Omit `--ground-truth` when running on unseen filings without labels. Outputs include:
   - `per_filing_results.json`: Per-filing extractions, stage timings, per-call LLM token/cost telemetry, and label-free quality scores.
   - `consolidated_results.json`: Company-level deduplicated table reconciling overlapping prior-year 10-Ks via the Latest-Filing ("As-Restated") rule.
   - `evaluation_report.json` (when `--ground-truth` is supplied): Per-stage metrics, wrong-period-column tracking, failure taxonomy, derived-field error propagation, quality-signal validation, and abstention curves.

## Reproducing Benchmarks, Plots & Dashboard

```bash
# Unit tests
.venv/bin/pytest -q

# Run all 6 configurations across all 12 filings
.venv/bin/python scripts/run_experiments.py

# Regenerate plots and interactive HTML dashboard
.venv/bin/python scripts/generate_plots.py
.venv/bin/python scripts/generate_dashboard.py
open dashboard/index.html
```
