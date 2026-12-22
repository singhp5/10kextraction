"""Fetch authentic SEC EDGAR Form 10-K filings and render them to multi-page PDFs.

Uses official SEC EDGAR submissions API (data.sec.gov) to download primary 10-K HTML
documents and renders them via headless Google Chrome into text-selectable PDFs.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import requests

SEC_HEADERS = {
    "User-Agent": "Segmental10KResearch/1.0 (eval-dataset@example.com)",
    "Accept-Encoding": "gzip, deflate",
}

CHROME_BIN = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"


@dataclass(frozen=True)
class FilingTarget:
    ticker: str
    company_name: str
    cik: str
    target_report_year: int  # Calendar year of reportDate (e.g. 2024 or 2025)
    label: str  # Output filename stem, e.g., AAPL_FY2024_10K


TARGETS: list[FilingTarget] = [
    FilingTarget("AAPL", "Apple Inc.", "0000320193", 2024, "AAPL_FY2024_10K"),
    FilingTarget("AAPL", "Apple Inc.", "0000320193", 2023, "AAPL_FY2023_10K"),
    FilingTarget("MSFT", "Microsoft Corporation", "0000789019", 2024, "MSFT_FY2024_10K"),
    FilingTarget("NVDA", "NVIDIA Corporation", "0001045810", 2025, "NVDA_FY2025_10K"),
    FilingTarget("WMT", "Walmart Inc.", "0000104169", 2025, "WMT_FY2025_10K"),
    FilingTarget("MMM", "3M Company", "0000066740", 2024, "MMM_FY2024_10K"),
    FilingTarget("MMM", "3M Company", "0000066740", 2023, "MMM_FY2023_10K"),
    FilingTarget("JNJ", "Johnson & Johnson", "0000200406", 2024, "JNJ_FY2024_10K"),
    FilingTarget("XOM", "Exxon Mobil Corporation", "0000034088", 2024, "XOM_FY2024_10K"),
    FilingTarget("NKE", "NIKE, Inc.", "0000320187", 2024, "NKE_FY2024_10K"),
    FilingTarget("V", "Visa Inc.", "0001403161", 2024, "V_FY2024_10K"),
    FilingTarget("TGT", "Target Corporation", "0000027419", 2025, "TGT_FY2024_10K"),
]


def find_10k_filing(cik: str, target_report_year: int) -> dict:
    url = f"https://data.sec.gov/submissions/CIK{cik}.json"
    resp = requests.get(url, headers=SEC_HEADERS, timeout=30)
    resp.raise_for_status()
    data = resp.json()
    recent = data["filings"]["recent"]
    forms = recent["form"]
    report_dates = recent["reportDate"]
    filing_dates = recent["filingDate"]
    accessions = recent["accessionNumber"]
    primary_docs = recent["primaryDocument"]

    candidates = []
    for i, form in enumerate(forms):
        if form != "10-K":
            continue
        rdate = report_dates[i]
        if rdate.startswith(str(target_report_year)):
            candidates.append(
                {
                    "form": form,
                    "reportDate": rdate,
                    "filingDate": filing_dates[i],
                    "accessionNumber": accessions[i],
                    "primaryDocument": primary_docs[i],
                }
            )
    if not candidates:
        available = [
            (forms[i], report_dates[i], filing_dates[i])
            for i in range(len(forms))
            if forms[i] == "10-K"
        ][:6]
        raise RuntimeError(
            f"No 10-K with reportDate in {target_report_year} for CIK {cik}. Available: {available}"
        )
    return candidates[0]


def download_and_render(target: FilingTarget, out_dir: Path) -> dict:
    pdf_path = out_dir / f"{target.label}.pdf"
    meta_path = out_dir / "manifest.json"
    if pdf_path.exists() and pdf_path.stat().st_size > 100_000:
        print(f"[SKIP] {pdf_path.name} already exists ({pdf_path.stat().st_size:,} bytes)")
        return {"label": target.label, "pdf": pdf_path.name, "skipped": True}

    print(f"[FETCH] {target.label} (CIK {target.cik}, report year {target.target_report_year})...")
    info = find_10k_filing(target.cik, target.target_report_year)
    acc_clean = info["accessionNumber"].replace("-", "")
    cik_int = str(int(target.cik))
    doc_url = (
        f"https://www.sec.gov/Archives/edgar/data/{cik_int}/{acc_clean}/{info['primaryDocument']}"
    )
    time.sleep(0.25)  # Respect SEC EDGAR rate limit (<10 req/sec)
    resp = requests.get(doc_url, headers=SEC_HEADERS, timeout=60)
    resp.raise_for_status()

    with tempfile.TemporaryDirectory() as tmpdir:
        html_path = Path(tmpdir) / f"{target.label}.html"
        # Inject clean print CSS so tables never clip horizontally and fonts stay readable
        raw_html = resp.text
        print_style = (
            "<style>"
            "@page { size: letter; margin: 0.45in; }"
            "body { max-width: 100% !important; }"
            "table { max-width: 100% !important; font-size: 8.5pt; }"
            "</style>"
        )
        if "</head>" in raw_html.lower():
            idx = raw_html.lower().index("</head>")
            raw_html = raw_html[:idx] + print_style + raw_html[idx:]
        else:
            raw_html = print_style + raw_html
        html_path.write_text(raw_html, encoding="utf-8")

        cmd = [
            CHROME_BIN,
            "--headless=new",
            "--disable-gpu",
            "--no-sandbox",
            "--disable-extensions",
            "--no-pdf-header-footer",
            f"--print-to-pdf={pdf_path}",
            f"file://{html_path}",
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
        if res.returncode != 0 or not pdf_path.exists():
            raise RuntimeError(
                f"Chrome print-to-pdf failed for {target.label}: {res.stderr[:500]}"
            )

    size_mb = pdf_path.stat().st_size / (1024 * 1024)
    print(
        f"[OK] {pdf_path.name} ({size_mb:.1f} MB) | reportDate={info['reportDate']} filingDate={info['filingDate']}"
    )
    return {
        "label": target.label,
        "ticker": target.ticker,
        "company_name": target.company_name,
        "cik": target.cik,
        "pdf": pdf_path.name,
        "report_date": info["reportDate"],
        "filing_date": info["filingDate"],
        "accession_number": info["accessionNumber"],
        "source_url": doc_url,
    }


def main() -> None:
    out_dir = Path(__file__).resolve().parent.parent / "data" / "filings"
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = out_dir / "manifest.json"
    existing: dict[str, dict] = {}
    if manifest_path.exists():
        for entry in json.loads(manifest_path.read_text()):
            existing[entry["label"]] = entry

    results = []
    for target in TARGETS:
        rec = download_and_render(target, out_dir)
        if rec.get("skipped") and target.label in existing:
            results.append(existing[target.label])
        else:
            results.append(rec)

    manifest_path.write_text(json.dumps(results, indent=2))
    print(f"\nSaved {len(results)} filings and manifest to {out_dir}")


if __name__ == "__main__":
    main()
