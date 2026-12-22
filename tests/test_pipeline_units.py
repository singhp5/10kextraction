"""Unit tests for deterministic normalization, quality checks, reconciliation, and evaluation."""

from __future__ import annotations

from tenk_extractor.normalizer import normalize_and_verify, reconcile_across_filings
from tenk_extractor.parser import ParsedPage
from tenk_extractor.schemas import (
    FilingExtractionResult,
    GeoComponentRow,
    RawFilingGeoExtraction,
    RawPeriodGeoExtraction,
)


def test_normalize_sums_foreign_components_and_computes_derived_share():
    pages = [
        ParsedPage(
            page_num=1,
            text="Geographic Revenue (in millions)\n2025 2024\nUnited States 61,257 26,966\nSingapore 23,684 6,831\nTaiwan 20,573 13,405\nTotal 105,514 47,202",
        )
    ]
    raw = RawFilingGeoExtraction(
        company_name="Test Semi Inc.",
        geographic_revenue_reported=True,
        source_page=1,
        reported_unit="millions",
        model_confidence=0.95,
        periods=[
            RawPeriodGeoExtraction(
                raw_period_label="2025",
                fiscal_period="FY2025",
                us_revenue_raw=61257,
                us_row_label="United States",
                non_us_revenue_raw=99999,  # Wrong LLM arithmetic; normalizer must sum components!
                non_us_components=[
                    GeoComponentRow(label="Singapore", value_raw=23684),
                    GeoComponentRow(label="Taiwan", value_raw=20573),
                ],
                table_total_revenue_raw=105514,
                consolidated_is_revenue_raw=105514,
                consolidated_is_unit="millions",
            )
        ],
    )
    recs, qual = normalize_and_verify(
        filing_id="TEST_FY2025", filing_date_override="2025-02-26", raw=raw, pages=pages
    )
    by_field = {r.field: r for r in recs}
    assert by_field["us_revenue"].value == 61257.0
    assert by_field["non_us_revenue"].value == 44257.0  # Exact Python sum
    assert by_field["non_us_revenue_share_pct"].value == round(44257 / 105514 * 100, 2)
    assert qual.additivity_ok is True
    assert qual.reconciles_to_is is True
    assert qual.verbatim_grounded is True
    assert qual.quality_score >= 0.9


def test_normalize_mixed_units_and_residual_non_us():
    pages = [
        ParsedPage(
            page_num=1,
            text="Worldwide $ 24,575\nAmericas included United States net sales of $10.8 billion in 2024.",
        )
    ]
    raw = RawFilingGeoExtraction(
        company_name="3M Company",
        geographic_revenue_reported=True,
        source_page=1,
        reported_unit="millions",
        model_confidence=0.92,
        periods=[
            RawPeriodGeoExtraction(
                raw_period_label="2024",
                fiscal_period="FY2024",
                us_revenue_raw=10.8,
                us_revenue_unit="billions",
                us_row_label="United States",
                non_us_revenue_raw=None,
                table_total_revenue_raw=24575,
                consolidated_is_revenue_raw=24575,
                consolidated_is_unit="millions",
            )
        ],
    )
    recs, qual = normalize_and_verify(
        filing_id="MMM_FY2024", filing_date_override="2025-02-05", raw=raw, pages=pages
    )
    by_field = {r.field: r for r in recs}
    assert by_field["us_revenue"].value == 10800.0
    assert by_field["non_us_revenue"].value == 13775.0
    assert by_field["non_us_revenue_share_pct"].value == round(13775 / 24575 * 100, 2)
    assert qual.additivity_ok is True


def test_bundled_region_guard_enforces_not_found():
    pages = [ParsedPage(page_num=1, text="Americas 167,045\nEurope 101,328")]
    raw = RawFilingGeoExtraction(
        company_name="Bundled Corp",
        geographic_revenue_reported=True,
        source_page=1,
        reported_unit="millions",
        model_confidence=0.8,
        periods=[
            RawPeriodGeoExtraction(
                raw_period_label="2024",
                fiscal_period="FY2024",
                us_revenue_raw=167045,
                us_row_label="Americas",
                non_us_revenue_raw=101328,
            )
        ],
    )
    recs, qual = normalize_and_verify(
        filing_id="BUNDLED_FY2024", filing_date_override="2024-11-01", raw=raw, pages=pages
    )
    assert all(r.status == "not_found" and r.value is None for r in recs)
    assert any("bundled_region_blocked" in f for f in qual.flags)


def test_cross_filing_reconciliation_prefers_latest_filing_date():
    pages = [ParsedPage(page_num=1, text="Worldwide 24,610\nUnited States 10.6 billion")]
    raw_old = RawFilingGeoExtraction(
        company_name="3M Company",
        geographic_revenue_reported=True,
        source_page=1,
        reported_unit="millions",
        model_confidence=0.95,
        periods=[
            RawPeriodGeoExtraction(
                raw_period_label="2023",
                fiscal_period="FY2023",
                us_revenue_raw=15100,
                us_row_label="United States",
                non_us_revenue_raw=17581,
            )
        ],
    )
    raw_new = RawFilingGeoExtraction(
        company_name="3M Company",
        geographic_revenue_reported=True,
        source_page=1,
        reported_unit="millions",
        model_confidence=0.95,
        periods=[
            RawPeriodGeoExtraction(
                raw_period_label="2023",
                fiscal_period="FY2023",
                us_revenue_raw=10600,
                us_row_label="United States",
                non_us_revenue_raw=14010,
            )
        ],
    )
    r_old, q_old = normalize_and_verify(
        filing_id="MMM_FY2023_10K", filing_date_override="2024-02-07", raw=raw_old, pages=pages
    )
    r_new, q_new = normalize_and_verify(
        filing_id="MMM_FY2024_10K", filing_date_override="2025-02-05", raw=raw_new, pages=pages
    )
    res_old = FilingExtractionResult(
        filing_id="MMM_FY2023_10K",
        pdf_path="old.pdf",
        company="3M Company",
        filing_date="2024-02-07",
        num_pages=1,
        config_name="test",
        records=r_old,
        quality=q_old,
    )
    res_new = FilingExtractionResult(
        filing_id="MMM_FY2024_10K",
        pdf_path="new.pdf",
        company="3M Company",
        filing_date="2025-02-05",
        num_pages=1,
        config_name="test",
        records=r_new,
        quality=q_new,
    )
    cons = reconcile_across_filings([res_old, res_new])
    us_rec = [c for c in cons if c.field == "us_revenue"][0]
    assert us_rec.value == 10600.0
    assert us_rec.canonical_filing_id == "MMM_FY2024_10K"
    assert us_rec.disagreement_detected is True
    assert len(us_rec.superseded_observations) == 1
    assert us_rec.superseded_observations[0]["value"] == 15100.0


def test_deterministic_fy_canonicalization_retail_shift_and_jan_rollback():
    from tenk_extractor.normalizer import _canonicalize_fy

    # Target FY2024 ended Feb 1, 2025 -> canonical FY2025 (aligns with Walmart/NVDA Jan 2025)
    assert _canonicalize_fy("FY2024", "2025-02-01") == "FY2025"
    # J&J 52-week FY2022 ended Jan 1, 2023 -> Jan 1-7 rollback -> FY2022
    assert _canonicalize_fy("FY2022", "2023-01-01") == "FY2022"
    # Standard non-Dec FYE (Apple Sep 28, 2024)
    assert _canonicalize_fy("FY2024", "2024-09-28") == "FY2024"

