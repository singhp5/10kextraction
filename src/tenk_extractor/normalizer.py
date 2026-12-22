"""Stage 4 (Normalize) & Stage 5 (Label-Free Quality Verification + Cross-Filing Reconciliation)."""

from __future__ import annotations

import re
from collections import defaultdict
from typing import Optional

from .parser import ParsedPage
from .schemas import (
    ConsolidatedRecord,
    FieldRecord,
    FilingExtractionResult,
    QualityCheckDetail,
    RawFilingGeoExtraction,
    UnitScale,
)

UNIT_MULTIPLIERS_TO_MILLIONS: dict[str, float] = {
    "dollars": 1e-6,
    "thousands": 1e-3,
    "millions": 1.0,
    "billions": 1e3,
    "unknown": 1.0,
}

BUNDLED_REGION_RE = re.compile(
    r"\b(?:americas|north\s+america|u\.s\.\s+and\s+canada|united\s+states\s+and\s+canada|"
    r"western\s+hemisphere|u\.s\.\s*&\s*canada|united\s+states\s*&\s*canada)\b",
    re.IGNORECASE,
)


def scale_to_millions(value: Optional[float], unit: UnitScale) -> Optional[float]:
    if value is None:
        return None
    mult = UNIT_MULTIPLIERS_TO_MILLIONS.get(unit, 1.0)
    return round(float(value) * mult, 2)


def _canonicalize_fy(fy_str: str, period_end_date: Optional[str] = None) -> str:
    """Enforce Field Spec Sec 2.1 deterministically: FY{YYYY} from period_end_date (Jan 1-7 rollback)."""
    if period_end_date:
        m = re.match(r"^\s*(20[12]\d)-(\d{2})-(\d{2})\s*$", period_end_date)
        if m:
            yr, mo, dy = int(m.group(1)), int(m.group(2)), int(m.group(3))
            if mo == 1 and dy <= 7:
                yr -= 1
            return f"FY{yr}"
    s = fy_str.strip().upper()
    m = re.search(r"20[12]\d", s)
    if m:
        return f"FY{m.group(0)}"
    return s


def _format_number_variants(val: float) -> list[str]:
    variants = set()
    if abs(val - round(val)) < 1e-6:
        iv = int(round(val))
        variants.add(f"{iv:,}")
        variants.add(str(iv))
    else:
        for dec in (1, 2):
            variants.add(f"{val:,.{dec}f}")
            variants.add(f"{val:.{dec}f}")
        variants.add(f"{val:g}")
    return list(variants)


def _check_verbatim_on_page(page_text: str, raw_values: list[float]) -> bool:
    if not raw_values:
        return False
    found_count = 0
    for val in raw_values:
        if any(v in page_text for v in _format_number_variants(val)):
            found_count += 1
    return found_count >= max(1, int(0.75 * len(raw_values)))


def _check_column_order_on_page(page_text: str, raw: RawFilingGeoExtraction) -> Optional[bool]:
    """Verify extracted U.S. numbers follow the same left-to-right year order as table headers."""
    dated_periods = [
        p
        for p in raw.periods
        if p.us_revenue_raw is not None and re.search(r"20[12]\d", p.raw_period_label or p.fiscal_period)
    ]
    if len(dated_periods) < 2:
        return None

    us_vals = []
    for p in dated_periods:
        m = re.search(r"20[12]\d", p.raw_period_label) or re.search(r"20[12]\d", p.fiscal_period)
        if m and p.us_revenue_raw is not None:
            us_vals.append((m.group(0), p.us_revenue_raw))
    if len(us_vals) < 2:
        return None

    matching_line = None
    for ln in page_text.splitlines():
        hits = []
        for yr, val in us_vals:
            pos = -1
            for var in _format_number_variants(val):
                idx = ln.find(var)
                if idx != -1:
                    pos = idx
                    break
            if pos != -1:
                hits.append((pos, yr, val))
        if len(hits) >= 2:
            matching_line = sorted(hits, key=lambda x: x[0])
            break

    if matching_line is None:
        return None

    target_years = [yr for _, yr, _ in matching_line]
    header_order = None
    for ln in page_text.splitlines():
        y_hits = []
        for yr in set(target_years):
            idx = ln.find(yr)
            if idx != -1:
                y_hits.append((idx, yr))
        if len(y_hits) >= 2:
            y_hits.sort(key=lambda x: x[0])
            header_order = [yr for _, yr in y_hits]
            if len(ln.strip()) < 130:
                break

    if header_order is None or len(header_order) < 2:
        return None

    val_years = [yr for _, yr, _ in matching_line]
    val_desc = val_years[0] > val_years[-1]
    hdr_desc = header_order[0] > header_order[-1]
    return val_desc == hdr_desc


def normalize_and_verify(
    *,
    filing_id: str,
    filing_date_override: Optional[str],
    raw: RawFilingGeoExtraction,
    pages: list[ParsedPage],
    abstention_threshold: float = 0.0,
) -> tuple[list[FieldRecord], QualityCheckDetail]:
    """Deterministically normalize raw LLM outputs per Field Spec and compute label-free quality."""
    company = raw.company_name.strip() or filing_id
    filing_date = filing_date_override or raw.filing_date_text
    flags: list[str] = []

    # Step 1: Enforce Field Spec bundled-region guard
    bundled_violation = raw.is_bundled_region_only
    for p in raw.periods:
        if p.us_row_label and BUNDLED_REGION_RE.search(p.us_row_label):
            bundled_violation = True
            flags.append(f"bundled_region_blocked:{p.us_row_label}")

    geo_valid = raw.geographic_revenue_reported and not bundled_violation

    # Step 2: Deduplicate periods by canonical FY{YYYY} (enforcing period-end date + Jan 1-7 rollback!)
    dedup_periods = {}
    for p in raw.periods:
        key = _canonicalize_fy(p.fiscal_period, p.period_end_date)
        if not key:
            continue
        if key not in dedup_periods:
            dedup_periods[key] = p
        else:
            flags.append(f"dedup_period:{key}")

    additivity_diffs: list[float] = []
    is_diffs: list[float] = []
    raw_nums_to_ground: list[float] = []
    us_series_m: list[tuple[str, float]] = []
    normalized_period_data: list[dict] = []

    for fy_key in sorted(dedup_periods.keys(), reverse=True):
        p = dedup_periods[fy_key]
        if not geo_valid:
            normalized_period_data.append(
                {
                    "fiscal_period": fy_key,
                    "raw_period_label": p.raw_period_label,
                    "period_end_date": p.period_end_date,
                    "us_m": None,
                    "non_us_m": None,
                    "share_pct": None,
                    "evidence": raw.notes or "Geographic revenue not reported per Field Spec",
                }
            )
            continue

        # Scale U.S. revenue (honoring separate us_revenue_unit when narrative mixes units, e.g. billions!)
        us_unit = p.us_revenue_unit or raw.reported_unit
        us_m = scale_to_millions(p.us_revenue_raw, us_unit)
        if p.us_revenue_raw is not None:
            raw_nums_to_ground.append(p.us_revenue_raw)

        # Compute total consolidated revenue in USD_M (from geographic table total or IS total)
        tbl_tot_m = scale_to_millions(p.table_total_revenue_raw, raw.reported_unit)
        is_unit = p.consolidated_is_unit or raw.reported_unit
        is_tot_m = scale_to_millions(p.consolidated_is_revenue_raw, is_unit)

        # Scale Non-U.S. revenue:
        # Priority 1: Deterministic Python sum of explicit non_us_components
        # Priority 2: Explicit non_us_revenue_raw
        # Priority 3: Residual derivation (Total Consolidated Revenue - U.S. Revenue) per Field Spec Sec 3.3(c)
        derivation_mode = "explicit"
        if p.non_us_components:
            non_us_raw = sum(c.value_raw for c in p.non_us_components)
            non_us_m = scale_to_millions(non_us_raw, raw.reported_unit)
            for c in p.non_us_components:
                raw_nums_to_ground.append(c.value_raw)
            derivation_mode = "sum_components" if len(p.non_us_components) > 1 else "explicit_row"
        elif p.non_us_revenue_raw is not None:
            non_us_m = scale_to_millions(p.non_us_revenue_raw, raw.reported_unit)
            raw_nums_to_ground.append(p.non_us_revenue_raw)
            derivation_mode = "explicit_raw"
        elif us_m is not None and (tbl_tot_m is not None or is_tot_m is not None):
            ref_tot = tbl_tot_m if tbl_tot_m is not None else is_tot_m
            assert ref_tot is not None
            if ref_tot > us_m:
                non_us_m = round(ref_tot - us_m, 2)
                derivation_mode = "residual_total_minus_us"
                flags.append(f"non_us_derived_residual:{fy_key}")
            else:
                non_us_m = None
        else:
            non_us_m = None

        if us_m is not None and us_m < 0:
            flags.append(f"negative_us_rev:{fy_key}")
        if non_us_m is not None and non_us_m < 0:
            flags.append(f"negative_non_us_rev:{fy_key}")

        # Derived field: strictly computed in Python from normalized direct fields
        if us_m is not None and non_us_m is not None and (us_m + non_us_m) > 0:
            share_pct = round((non_us_m / (us_m + non_us_m)) * 100.0, 2)
        else:
            share_pct = None

        # Check 1: Table additivity
        if us_m is not None and non_us_m is not None and tbl_tot_m and tbl_tot_m > 0:
            diff_pct = abs((us_m + non_us_m) - tbl_tot_m) / tbl_tot_m * 100.0
            additivity_diffs.append(diff_pct)

        # Check 2: Income Statement reconciliation
        if us_m is not None and non_us_m is not None and is_tot_m and is_tot_m > 0:
            is_diff = abs((us_m + non_us_m) - is_tot_m) / is_tot_m * 100.0
            is_diffs.append(is_diff)

        if us_m is not None and us_m > 0:
            us_series_m.append((fy_key, us_m))

        comp_str = ", ".join(f"{c.label}={c.value_raw}" for c in p.non_us_components)
        ev = (
            f"Page {raw.source_page} ({raw.reported_unit}, mode={derivation_mode}): "
            f"US={p.us_revenue_raw} ({us_unit}); Non-US=[{comp_str or non_us_m}]"
        )
        normalized_period_data.append(
            {
                "fiscal_period": fy_key,
                "raw_period_label": p.raw_period_label,
                "period_end_date": p.period_end_date,
                "us_m": us_m,
                "non_us_m": non_us_m,
                "share_pct": share_pct,
                "evidence": ev,
            }
        )

    # --- Stage 5: Compute Label-Free Quality Signal (NO ground truth used!) ---
    quality = QualityCheckDetail(flags=flags)

    if not geo_valid:
        quality.quality_score = round(min(0.95, max(0.3, raw.model_confidence)), 3)
        if bundled_violation:
            quality.flags.append("not_found_bundled_region_only")
        else:
            quality.flags.append("not_found_omitted_in_filing")
    else:
        score_components: list[tuple[float, float]] = []

        # 1. Table Additivity (weight 0.30)
        if additivity_diffs:
            max_add = max(additivity_diffs)
            quality.additivity_diff_pct = round(max_add, 3)
            quality.additivity_ok = max_add <= 1.0
            score_components.append(
                (0.30, 1.0 if quality.additivity_ok else max(0.0, 1.0 - max_add / 25.0))
            )
            if not quality.additivity_ok:
                quality.flags.append(f"additivity_mismatch:{max_add:.2f}%")
        else:
            score_components.append((0.15, 0.7))

        # 2. Income Statement Reconciliation (weight 0.25)
        if is_diffs:
            max_is = max(is_diffs)
            quality.is_diff_pct = round(max_is, 3)
            quality.reconciles_to_is = max_is <= 3.0
            score_components.append(
                (0.25, 1.0 if quality.reconciles_to_is else max(0.0, 1.0 - max_is / 30.0))
            )
            if not quality.reconciles_to_is:
                quality.flags.append(f"is_reconciliation_mismatch:{max_is:.2f}%")
        else:
            score_components.append((0.10, 0.7))

        # 3. Verbatim Grounding on Cited Page (weight 0.25)
        if raw.source_page and 1 <= raw.source_page <= len(pages):
            src_text = pages[raw.source_page - 1].text
            grounded = _check_verbatim_on_page(src_text, raw_nums_to_ground)
            quality.verbatim_grounded = grounded
            score_components.append((0.25, 1.0 if grounded else 0.1))
            if not grounded:
                quality.flags.append(f"ungrounded_on_page_{raw.source_page}")

            # 4. Column Order Check (weight 0.10)
            col_ok = _check_column_order_on_page(src_text, raw)
            quality.column_order_valid = col_ok
            if col_ok is not None:
                score_components.append((0.10, 1.0 if col_ok else 0.0))
                if not col_ok:
                    quality.flags.append("column_order_inversion_suspected")
        else:
            quality.verbatim_grounded = False
            score_components.append((0.25, 0.0))
            quality.flags.append("missing_or_invalid_source_page")

        # 5. Cross-Period Scale Plausibility (weight 0.10)
        if len(us_series_m) >= 2:
            vals = [v for _, v in us_series_m]
            ratio = max(vals) / max(min(vals), 1e-6)
            # Note: Hypergrowth firms like NVDA grew ~7.4x in 2 years (8.3B -> 61.3B), so threshold is 25x (catches 1000x unit bugs!)
            plausible = ratio < 25.0
            quality.yoy_plausible = plausible
            score_components.append((0.10, 1.0 if plausible else 0.1))
            if not plausible:
                quality.flags.append(f"scale_jump_suspected:{ratio:.1f}x")
        else:
            quality.yoy_plausible = True
            score_components.append((0.05, 0.85))

        total_w = sum(w for w, _ in score_components)
        quality.quality_score = round(
            sum(w * s for w, s in score_components) / max(total_w, 1e-9), 3
        )

    if geo_valid:
        calibrated_conf = round(0.4 * raw.model_confidence + 0.6 * quality.quality_score, 3)
    else:
        calibrated_conf = round(raw.model_confidence, 3)

    records: list[FieldRecord] = []
    for item in normalized_period_data:
        for field_name, val, unit in [
            ("us_revenue", item["us_m"], "USD_M"),
            ("non_us_revenue", item["non_us_m"], "USD_M"),
            ("non_us_revenue_share_pct", item["share_pct"], "PCT_0_100"),
        ]:
            if val is None:
                status = "not_found"
                out_val = None
                src_p = None
            elif abstention_threshold > 0.0 and calibrated_conf < abstention_threshold:
                status = "abstained"
                out_val = None
                src_p = raw.source_page
            else:
                status = "found"
                out_val = val
                src_p = raw.source_page

            records.append(
                FieldRecord(
                    filing_id=filing_id,
                    company=company,
                    filing_date=filing_date,
                    field=field_name,  # type: ignore[arg-type]
                    fiscal_period=item["fiscal_period"],
                    raw_period_label=item["raw_period_label"],
                    period_end_date=item["period_end_date"],
                    value=out_val,
                    unit=unit,
                    status=status,  # type: ignore[arg-type]
                    source_page=src_p,
                    confidence=calibrated_conf,
                    quality_score=quality.quality_score,
                    evidence=item["evidence"],
                )
            )

    return records, quality


def _normalize_company_key(name: str) -> str:
    s = name.lower()
    s = re.sub(r"\b(inc\.?|corp\.?|corporation|company|co\.?|ltd\.?|llc|plc)\b", "", s)
    s = re.sub(r"[^a-z0-9]+", " ", s).strip()
    return s


def reconcile_across_filings(results: list[FilingExtractionResult]) -> list[ConsolidatedRecord]:
    """Reconcile overlapping periods across multiple 10-Ks for the same company (Latest-Filing Rule)."""
    grouped: dict[tuple[str, str, str], list[FieldRecord]] = defaultdict(list)
    display_name: dict[str, str] = {}

    for res in results:
        for rec in res.records:
            ckey = _normalize_company_key(rec.company)
            display_name[ckey] = rec.company
            grouped[(ckey, rec.field, rec.fiscal_period)].append(rec)

    consolidated: list[ConsolidatedRecord] = []
    for (ckey, field, fy), obs in sorted(grouped.items()):
        obs_sorted = sorted(
            obs,
            key=lambda r: (r.filing_date or "0000-00-00", r.filing_id),
            reverse=True,
        )
        canonical = obs_sorted[0]
        superseded = []
        disagreement = False
        for older in obs_sorted[1:]:
            differs = False
            if canonical.value is None and older.value is None:
                differs = False
            elif canonical.value is None or older.value is None:
                differs = True
            else:
                tol = max(1.0, abs(canonical.value) * 0.005)
                differs = abs(canonical.value - older.value) > tol
            if differs:
                disagreement = True
            superseded.append(
                {
                    "filing_id": older.filing_id,
                    "filing_date": older.filing_date,
                    "value": older.value,
                    "status": older.status,
                    "source_page": older.source_page,
                    "differs_from_canonical": differs,
                }
            )

        consolidated.append(
            ConsolidatedRecord(
                company=display_name[ckey],
                field=canonical.field,
                fiscal_period=fy,
                value=canonical.value,
                unit=canonical.unit,
                status=canonical.status,
                canonical_filing_id=canonical.filing_id,
                canonical_filing_date=canonical.filing_date,
                source_page=canonical.source_page,
                confidence=canonical.confidence,
                quality_score=canonical.quality_score,
                disagreement_detected=disagreement,
                superseded_observations=superseded,
            )
        )

    return consolidated
