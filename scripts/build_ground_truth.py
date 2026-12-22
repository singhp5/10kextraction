"""Generate human-verified ground_truth.json directly from inspected 10-K PDF tables.

Every single figure and 1-indexed PDF page number below was manually verified against
the rendered PDF pages in data/filings/ following docs/field_spec.md.
"""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

# Verified per-filing entries:
# (filing_id, company, company_key, filing_date, source_page, alt_valid_pages, periods)
# Each period tuple: (fiscal_period, raw_col_label, us_m, non_us_m, status, note)
VERIFIED_FILINGS = [
    (
        "AAPL_FY2023_10K",
        "Apple Inc.",
        "apple",
        "2023-11-03",
        64,
        [64],
        [
            ("FY2023", "2023", 138573.0, 72559.0 + 172153.0, "found", "China (72,559) + Other countries (172,153)"),
            ("FY2022", "2022", 147859.0, 74200.0 + 172269.0, "found", "China (74,200) + Other countries (172,269)"),
            ("FY2021", "2021", 133803.0, 68366.0 + 163648.0, "found", "China (68,366) + Other countries (163,648)"),
        ],
    ),
    (
        "AAPL_FY2024_10K",
        "Apple Inc.",
        "apple",
        "2024-11-01",
        68,
        [68],
        [
            ("FY2024", "2024", 142196.0, 66952.0 + 181887.0, "found", "China (66,952) + Other countries (181,887)"),
            ("FY2023", "2023", 138573.0, 72559.0 + 172153.0, "found", "Agrees with FY2023 10-K"),
            ("FY2022", "2022", 147859.0, 74200.0 + 172269.0, "found", "Agrees with FY2023 10-K"),
        ],
    ),
    (
        "MSFT_FY2024_10K",
        "Microsoft Corporation",
        "microsoft",
        "2024-07-30",
        141,
        [141],
        [
            ("FY2024", "2024", 124704.0, 120418.0, "found", "United States vs Other countries (FYE Jun 30)"),
            ("FY2023", "2023", 106744.0, 105171.0, "found", "United States vs Other countries"),
            ("FY2022", "2022", 100218.0, 98052.0, "found", "United States vs Other countries"),
        ],
    ),
    (
        "NVDA_FY2025_10K",
        "NVIDIA Corporation",
        "nvidia",
        "2025-02-26",
        122,
        [122],
        [
            ("FY2025", "Jan 26, 2025", 61257.0, 23684.0 + 20573.0 + 17108.0 + 7875.0, "found", "Sum of Singapore, Taiwan, China, Other"),
            ("FY2024", "Jan 28, 2024", 26966.0, 6831.0 + 13405.0 + 10306.0 + 3414.0, "found", "Sum of Singapore, Taiwan, China, Other"),
            ("FY2023", "Jan 29, 2023", 8292.0, 2288.0 + 6986.0 + 5785.0 + 3623.0, "found", "Sum of Singapore, Taiwan, China, Other"),
        ],
    ),
    (
        "WMT_FY2025_10K",
        "Walmart Inc.",
        "walmart",
        "2025-03-14",
        123,
        [123],
        [
            ("FY2025", "2025", 557622.0, 123363.0, "found", "U.S. operations vs Non-U.S. operations (FYE Jan 31)"),
            ("FY2024", "2024", 532076.0, 116049.0, "found", "U.S. operations vs Non-U.S. operations"),
            ("FY2023", "2023", 508685.0, 102604.0, "found", "U.S. operations vs Non-U.S. operations"),
        ],
    ),
    (
        "MMM_FY2023_10K",
        "3M Company",
        "3m",
        "2024-02-07",
        87,
        [87],
        [
            ("FY2023", "2023", 15100.0, 32681.0 - 15100.0, "found", "Pre-Solventum spin-off: Worldwide $32,681M minus US $15.1B ($15,100M)"),
            ("FY2022", "2022", 15000.0, 34229.0 - 15000.0, "found", "Pre-Solventum spin-off: Worldwide $34,229M minus US $15.0B ($15,000M)"),
            ("FY2021", "2021", 15000.0, 35355.0 - 15000.0, "found", "Pre-Solventum spin-off: Worldwide $35,355M minus US $15.0B ($15,000M)"),
        ],
    ),
    (
        "MMM_FY2024_10K",
        "3M Company",
        "3m",
        "2025-02-05",
        91,
        [91],
        [
            ("FY2024", "2024", 10800.0, 24575.0 - 10800.0, "found", "Continuing ops: Worldwide $24,575M minus US $10.8B ($10,800M)"),
            ("FY2023", "2023", 10600.0, 24610.0 - 10600.0, "found", "RESTATED post-Solventum spin-off: Worldwide $24,610M minus US $10.6B"),
            ("FY2022", "2022", 10700.0, 26161.0 - 10700.0, "found", "RESTATED post-Solventum spin-off: Worldwide $26,161M minus US $10.7B"),
        ],
    ),
    (
        "JNJ_FY2024_10K",
        "Johnson & Johnson",
        "johnson",
        "2025-02-13",
        97,
        [97, 98],
        [
            ("FY2024", "2024", 50302.0, 38519.0, "found", "Worldwide U.S. vs International (p.97) / sum of regions (p.98)"),
            ("FY2023", "2023", 46444.0, 38715.0, "found", "Worldwide U.S. vs International (p.97/98)"),
            ("FY2022", "2022", 41981.0, 38009.0, "found", "52-wk FY2022 ended Jan 1, 2023 -> FY2022 per Jan 1-7 rollback"),
        ],
    ),
    (
        "XOM_FY2024_10K",
        "Exxon Mobil Corporation",
        "exxon",
        "2025-02-19",
        187,
        [187],
        [
            ("FY2024", "2024", 138657.0, 200590.0, "found", "Sales and other operating revenue: United States vs Non-U.S."),
            ("FY2023", "2023", 127374.0, 207323.0, "found", "Sales and other operating revenue: United States vs Non-U.S."),
            ("FY2022", "2022", 149225.0, 249450.0, "found", "Sales and other operating revenue: United States vs Non-U.S."),
        ],
    ),
    (
        "NKE_FY2024_10K",
        "NIKE, Inc.",
        "nike",
        "2024-07-25",
        122,
        [122],
        [
            ("FY2024", "2024", 21551.0, 51362.0 - 21551.0, "found", "Total revenues $51,362M (IS p.81) minus US $21,551M (Note 17 p.122)"),
            ("FY2023", "2023", 22007.0, 51217.0 - 22007.0, "found", "Total revenues $51,217M minus US $22,007M"),
            ("FY2022", "2022", 18749.0, 46710.0 - 18749.0, "found", "Total revenues $46,710M minus US $18,749M"),
        ],
    ),
    (
        "V_FY2024_10K",
        "Visa Inc.",
        "visa",
        "2024-11-13",
        116,
        [116],
        [
            ("FY2024", "2024", 14780.0, 21146.0, "found", "Note 3 (p.116): U.S. vs International Net revenue (NOT Note 14 p.139 assets)"),
            ("FY2023", "2023", 14138.0, 18515.0, "found", "Note 3 (p.116): U.S. vs International Net revenue"),
            ("FY2022", "2022", 12851.0, 16459.0, "found", "Note 3 (p.116): U.S. vs International Net revenue"),
        ],
    ),
    (
        "TGT_FY2024_10K",
        "Target Corporation",
        "target",
        "2025-03-12",
        None,
        [],
        [
            ("FY2025", "2024", None, None, "not_found", "Legitimately not reported: single domestic segment (FY ended Feb 1, 2025 -> FY2025)"),
            ("FY2024", "2023", None, None, "not_found", "Legitimately not reported (FY ended Feb 3, 2024 -> FY2024)"),
            ("FY2023", "2022", None, None, "not_found", "Legitimately not reported (FY ended Jan 28, 2023 -> FY2023)"),
        ],
    ),
]


def main() -> None:
    per_filing_records = []
    grouped = defaultdict(list)

    for fid, company, ckey, fdate, src_page, alt_pages, periods in VERIFIED_FILINGS:
        for fy, raw_col, us_m, non_us_m, status, note in periods:
            if status == "found":
                assert us_m is not None and non_us_m is not None
                share_pct = round((non_us_m / (us_m + non_us_m)) * 100.0, 2)
            else:
                share_pct = None

            for field, val, unit in [
                ("us_revenue", us_m, "USD_M"),
                ("non_us_revenue", non_us_m, "USD_M"),
                ("non_us_revenue_share_pct", share_pct, "PCT_0_100"),
            ]:
                rec = {
                    "filing_id": fid,
                    "company": company,
                    "company_match_key": ckey,
                    "filing_date": fdate,
                    "field": field,
                    "fiscal_period": fy,
                    "raw_column_label": raw_col,
                    "value": round(val, 2) if val is not None else None,
                    "unit": unit,
                    "status": status,
                    "source_page": src_page if status == "found" else None,
                    "valid_pages": alt_pages if status == "found" else [],
                    "note": note,
                }
                per_filing_records.append(rec)
                grouped[(ckey, field, fy)].append(rec)

    consolidated_records = []
    for (ckey, field, fy), obs in sorted(grouped.items()):
        obs_sorted = sorted(obs, key=lambda x: x["filing_date"], reverse=True)
        canon = obs_sorted[0]
        disagrees = False
        for older in obs_sorted[1:]:
            if canon["value"] != older["value"]:
                disagrees = True
        consolidated_records.append(
            {
                "company": canon["company"],
                "company_match_key": ckey,
                "field": field,
                "fiscal_period": fy,
                "value": canon["value"],
                "unit": canon["unit"],
                "status": canon["status"],
                "canonical_filing_id": canon["filing_id"],
                "canonical_filing_date": canon["filing_date"],
                "source_page": canon["source_page"],
                "has_cross_filing_disagreement": disagrees,
                "prior_filing_values": [
                    {"filing_id": o["filing_id"], "filing_date": o["filing_date"], "value": o["value"]}
                    for o in obs_sorted[1:]
                ],
            }
        )

    out_path = Path(__file__).resolve().parent.parent / "data" / "ground_truth.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "spec_version": "1.0",
        "period_convention": "FY{YYYY} where YYYY = calendar year of fiscal period-end date (Jan 1-7 rolled back 1 year)",
        "reconciliation_rule": "Latest SEC filing_date wins (as-restated / continuing operations)",
        "num_filings": len(VERIFIED_FILINGS),
        "num_companies": len({x[2] for x in VERIFIED_FILINGS}),
        "total_per_filing_records": len(per_filing_records),
        "total_consolidated_records": len(consolidated_records),
        "per_filing_records": per_filing_records,
        "consolidated_records": consolidated_records,
    }
    out_path.write_text(json.dumps(payload, indent=2))
    dis_cnt = sum(1 for c in consolidated_records if c["has_cross_filing_disagreement"])
    print(
        f"Wrote {out_path}: {len(VERIFIED_FILINGS)} filings, "
        f"{len(per_filing_records)} per-filing records, "
        f"{len(consolidated_records)} consolidated records ({dis_cnt} cross-filing disagreements)."
    )


if __name__ == "__main__":
    main()
