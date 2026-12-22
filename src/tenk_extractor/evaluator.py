"""Comprehensive multi-stage evaluation, failure taxonomy, abstention curves, and quality validation."""

from __future__ import annotations

import json
import math
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Optional

import numpy as np

from .schemas import ConsolidatedRecord, FieldRecord, FilingExtractionResult

DIRECT_FIELDS = ("us_revenue", "non_us_revenue")
DERIVED_FIELD = "non_us_revenue_share_pct"


def values_match(gt_val: Optional[float], pred_val: Optional[float], field: str) -> bool:
    if gt_val is None and pred_val is None:
        return True
    if gt_val is None or pred_val is None:
        return False
    if field == DERIVED_FIELD:
        return abs(gt_val - pred_val) <= 0.25  # handles rounding from $0.1B disclosures like 3M
    tol = max(1.5, abs(gt_val) * 0.005)  # 0.5% or $1.5M rounding tolerance
    return abs(gt_val - pred_val) <= tol


def _is_unit_scale_error(gt_val: float, pred_val: float) -> bool:
    if gt_val == 0 or pred_val == 0:
        return False
    ratio = abs(pred_val / gt_val)
    for factor in (1000.0, 0.001, 1e6, 1e-6, 100.0, 0.01):
        if 0.92 * factor <= ratio <= 1.08 * factor:
            return True
    return False


def _compute_auroc(scores: list[float], labels: list[int]) -> Optional[float]:
    pos = [s for s, y in zip(scores, labels) if y == 1]
    neg = [s for s, y in zip(scores, labels) if y == 0]
    if not pos or not neg:
        return None
    wins = 0.0
    for p in pos:
        for n in neg:
            if p > n:
                wins += 1.0
            elif p == n:
                wins += 0.5
    return round(wins / (len(pos) * len(neg)), 4)


def _point_biserial(scores: list[float], labels: list[int]) -> Optional[float]:
    if len(scores) < 3 or len(set(labels)) < 2 or len(set(scores)) < 2:
        return None
    x = np.array(scores, dtype=float)
    y = np.array(labels, dtype=float)
    if float(np.std(x)) == 0 or float(np.std(y)) == 0:
        return None
    corr = float(np.corrcoef(x, y)[0, 1])
    return round(corr, 4) if not math.isnan(corr) else None


def evaluate_run(
    results: list[FilingExtractionResult],
    consolidated: list[ConsolidatedRecord],
    ground_truth_path: str | Path,
) -> dict[str, Any]:
    """Evaluate pipeline run against verified ground truth with full per-stage & taxonomy metrics."""
    gt_data = json.loads(Path(ground_truth_path).read_text())
    gt_records: list[dict] = gt_data["per_filing_records"]
    gt_consolidated: list[dict] = gt_data.get("consolidated_records", [])

    res_by_filing = {r.filing_id: r for r in results}
    pred_lookup: dict[tuple[str, str, str], FieldRecord] = {}
    for res in results:
        for rec in res.records:
            pred_lookup[(res.filing_id, rec.field, rec.fiscal_period)] = rec

    gt_by_filing_field: dict[tuple[str, str], dict[str, Optional[float]]] = defaultdict(dict)
    for g in gt_records:
        gt_by_filing_field[(g["filing_id"], g["field"])][g["fiscal_period"]] = g["value"]

    # --- 1. Locate Stage Metrics ---
    locate_total = 0
    locate_hits = 0
    locate_details: list[dict] = []
    filing_located_ok: dict[str, bool] = {}

    filings_valid_pages: dict[str, set[int]] = defaultdict(set)
    for g in gt_records:
        if g["status"] == "found":
            for vp in g.get("valid_pages") or ([g["source_page"]] if g.get("source_page") else []):
                filings_valid_pages[g["filing_id"]].add(int(vp))

    for fid, res in sorted(res_by_filing.items()):
        expected_pages = filings_valid_pages.get(fid, set())
        surfaced = {c.page_num for c in res.located_geo_pages}
        if expected_pages:
            locate_total += 1
            hit = bool(expected_pages & surfaced)
            if hit:
                locate_hits += 1
            filing_located_ok[fid] = hit
            locate_details.append(
                {
                    "filing_id": fid,
                    "expected_pages": sorted(expected_pages),
                    "surfaced_pages": [c.page_num for c in res.located_geo_pages],
                    "hit": hit,
                }
            )
        else:
            filing_located_ok[fid] = True
            locate_details.append(
                {
                    "filing_id": fid,
                    "expected_pages": [],
                    "surfaced_pages": [c.page_num for c in res.located_geo_pages],
                    "hit": True,
                }
            )

    # --- 2. Record-Level Evaluation, First-Stage Attribution & Failure Taxonomy ---
    record_evals: list[dict] = []
    first_stage_failures: Counter[str] = Counter()
    taxonomy_counts: Counter[str] = Counter()
    taxonomy_examples: dict[str, list[dict]] = defaultdict(list)

    direct_given_locate_total = 0
    direct_given_locate_correct = 0

    for g in gt_records:
        fid = g["filing_id"]
        field = g["field"]
        period = g["fiscal_period"]
        gt_val = g["value"]
        gt_status = g["status"]
        gt_page = g.get("source_page")
        valid_pages = set(g.get("valid_pages") or ([gt_page] if gt_page else []))

        res = res_by_filing.get(fid)
        pred = pred_lookup.get((fid, field, period))
        pred_val = pred.value if pred else None
        pred_status = pred.status if pred else "not_found"
        pred_page = pred.source_page if pred else None
        conf = pred.confidence if pred else 0.0
        q_score = res.quality.quality_score if res else 0.0

        if gt_status == "not_found":
            is_correct = pred_status in ("not_found", "abstained") and pred_val is None
        else:
            is_correct = pred_status == "found" and values_match(gt_val, pred_val, field)

        loc_ok = filing_located_ok.get(fid, False)
        if field in DIRECT_FIELDS and loc_ok:
            direct_given_locate_total += 1
            if is_correct:
                direct_given_locate_correct += 1

        first_stage_failed: Optional[str] = None
        error_category: Optional[str] = None

        if not is_correct:
            if res is None or res.error is not None or res.num_pages == 0:
                first_stage_failed = "parse"
                error_category = "parse_or_runtime_error"
            elif gt_status == "found" and not loc_ok:
                first_stage_failed = "locate"
                error_category = "locate_miss"
            else:
                # Check wrong_period_column explicitly (required by prompt!)
                other_period_match = None
                if gt_status == "found" and pred_val is not None:
                    for other_p, other_v in gt_by_filing_field[(fid, field)].items():
                        if other_p != period and other_v is not None:
                            if values_match(other_v, pred_val, field):
                                other_period_match = other_p
                                break

                if field == DERIVED_FIELD:
                    us_p = pred_lookup.get((fid, "us_revenue", period))
                    non_us_p = pred_lookup.get((fid, "non_us_revenue", period))
                    us_gt = gt_by_filing_field[(fid, "us_revenue")].get(period)
                    non_us_gt = gt_by_filing_field[(fid, "non_us_revenue")].get(period)
                    us_ok = values_match(us_gt, us_p.value if us_p else None, "us_revenue")
                    non_us_ok = values_match(
                        non_us_gt, non_us_p.value if non_us_p else None, "non_us_revenue"
                    )
                    if not (us_ok and non_us_ok):
                        first_stage_failed = "extract"
                        error_category = (
                            "wrong_period_column"
                            if other_period_match
                            else "derived_input_propagation"
                        )
                    else:
                        first_stage_failed = "normalize"
                        error_category = "derived_formula_error"
                elif gt_status == "not_found" and pred_val is not None:
                    first_stage_failed = "extract"
                    error_category = "false_positive_not_found"
                elif gt_status == "found" and pred_val is None:
                    first_stage_failed = "extract"
                    error_category = "false_negative_missed"
                elif other_period_match is not None:
                    first_stage_failed = "extract"
                    error_category = "wrong_period_column"
                elif gt_val is not None and pred_val is not None and _is_unit_scale_error(gt_val, pred_val):
                    first_stage_failed = "normalize"
                    error_category = "unit_scale_error"
                elif pred_page is not None and valid_pages and pred_page not in valid_pages:
                    first_stage_failed = "extract"
                    title = (res.raw_extraction.table_title or "").lower() if res.raw_extraction else ""
                    if any(w in title for w in ("segment", "americas", "north america")):
                        error_category = "segment_vs_geo_confusion"
                    else:
                        error_category = "distractor_table_error"
                elif field == "non_us_revenue" and gt_val is not None and pred_val is not None and pred_val < gt_val * 0.98:
                    first_stage_failed = "extract"
                    error_category = "incomplete_foreign_sum"
                else:
                    first_stage_failed = "extract"
                    error_category = "other_value_error"

            if first_stage_failed:
                first_stage_failures[first_stage_failed] += 1
            if error_category:
                taxonomy_counts[error_category] += 1
                if len(taxonomy_examples[error_category]) < 3:
                    taxonomy_examples[error_category].append(
                        {
                            "filing_id": fid,
                            "field": field,
                            "fiscal_period": period,
                            "gt_value": gt_val,
                            "pred_value": pred_val,
                            "gt_page": gt_page,
                            "pred_page": pred_page,
                        }
                    )

        record_evals.append(
            {
                "filing_id": fid,
                "company": g["company"],
                "field": field,
                "fiscal_period": period,
                "gt_status": gt_status,
                "gt_value": gt_val,
                "gt_page": gt_page,
                "pred_status": pred_status,
                "pred_value": pred_val,
                "pred_page": pred_page,
                "is_correct": is_correct,
                "first_stage_failed": first_stage_failed,
                "error_category": error_category,
                "confidence": conf,
                "quality_score": q_score,
            }
        )

    total_records = len(record_evals)
    total_correct = sum(1 for r in record_evals if r["is_correct"])
    direct_evals = [r for r in record_evals if r["field"] in DIRECT_FIELDS]
    derived_evals = [r for r in record_evals if r["field"] == DERIVED_FIELD]

    # --- 3. Derived Field Error Propagation ---
    eval_idx = {(r["filing_id"], r["field"], r["fiscal_period"]): r for r in record_evals}
    prop = Counter()
    for d in derived_evals:
        fid, period = d["filing_id"], d["fiscal_period"]
        us_ok = eval_idx[(fid, "us_revenue", period)]["is_correct"]
        non_us_ok = eval_idx[(fid, "non_us_revenue", period)]["is_correct"]
        der_ok = d["is_correct"]
        if us_ok and non_us_ok:
            prop["both_inputs_ok__derived_ok" if der_ok else "both_inputs_ok__derived_err"] += 1
        elif (not us_ok) and non_us_ok:
            prop["us_err_only__derived_ok" if der_ok else "us_err_only__derived_err"] += 1
        elif us_ok and (not non_us_ok):
            prop["non_us_err_only__derived_ok" if der_ok else "non_us_err_only__derived_err"] += 1
        else:
            prop["both_inputs_err__derived_ok" if der_ok else "both_inputs_err__derived_err"] += 1

    # --- 4. Label-Free Quality Signal Validation ---
    q_scores = [r["quality_score"] for r in record_evals]
    y_correct = [1 if r["is_correct"] else 0 for r in record_evals]
    high_q = [r for r in record_evals if r["quality_score"] >= 0.85]
    low_q = [r for r in record_evals if r["quality_score"] < 0.85]
    quality_validation = {
        "auroc": _compute_auroc(q_scores, y_correct),
        "point_biserial_r": _point_biserial(q_scores, y_correct),
        "high_quality_count": len(high_q),
        "high_quality_accuracy": round(sum(r["is_correct"] for r in high_q) / len(high_q), 4)
        if high_q
        else None,
        "low_quality_count": len(low_q),
        "low_quality_accuracy": round(sum(r["is_correct"] for r in low_q) / len(low_q), 4)
        if low_q
        else None,
    }

    # --- 5. Abstention & Coverage-Accuracy Curve ---
    thresholds = sorted(set([0.0, 0.3, 0.5, 0.65, 0.75, 0.8, 0.85, 0.9, 0.95, 0.98, 1.01]))
    abstention_curve = []
    for tau in thresholds:
        answered = 0
        correct_ans = 0
        wrong_ans = 0
        abstained_cnt = 0
        for r in record_evals:
            if r["confidence"] < tau and r["pred_status"] == "found":
                abstained_cnt += 1
                continue
            answered += 1
            if r["is_correct"]:
                correct_ans += 1
            else:
                wrong_ans += 1
        cov = answered / total_records if total_records else 0.0
        sel_acc = correct_ans / answered if answered else 1.0
        utility = (1.0 * correct_ans - 2.0 * wrong_ans) / total_records if total_records else 0.0
        abstention_curve.append(
            {
                "threshold": tau,
                "coverage": round(cov, 4),
                "selective_accuracy": round(sel_acc, 4),
                "wrong_rate": round(wrong_ans / total_records, 4) if total_records else 0.0,
                "abstained_count": abstained_cnt,
                "utility_score": round(utility, 4),
            }
        )

    # --- 6. Consolidated Cross-Filing Reconciliation Accuracy ---
    cons_total = len(gt_consolidated)
    cons_correct = 0
    cons_disagreements_gt = 0
    cons_disagreements_resolved = 0
    for cg in gt_consolidated:
        matched = None
        for c in consolidated:
            if c.field == cg["field"] and c.fiscal_period == cg["fiscal_period"]:
                if cg["company_match_key"].lower() in c.company.lower():
                    matched = c
                    break
        ok = False
        if matched is not None:
            if cg["status"] == "not_found":
                ok = matched.status in ("not_found", "abstained") and matched.value is None
            else:
                ok = matched.status == "found" and values_match(cg["value"], matched.value, cg["field"])
        if ok:
            cons_correct += 1
        if cg.get("has_cross_filing_disagreement"):
            cons_disagreements_gt += 1
            if ok and matched is not None and matched.disagreement_detected:
                cons_disagreements_resolved += 1

    # --- 7. Latency, Token & Cost Telemetry ---
    wall_s = [r.total_wall_clock_ms / 1000.0 for r in results]
    toks = [r.total_tokens for r in results]
    costs = [r.total_cost_usd for r in results]

    stage_ms_agg: dict[str, list[float]] = defaultdict(list)
    for r in results:
        for st in r.stage_timings:
            stage_ms_agg[st.stage].append(st.wall_clock_ms)
    stage_breakdown = {
        st: {
            "mean_ms": round(float(np.mean(vals)), 1),
            "p95_ms": round(float(np.percentile(vals, 95)), 1),
        }
        for st, vals in stage_ms_agg.items()
    }

    telemetry = {
        "num_filings": len(results),
        "latency_mean_s": round(float(np.mean(wall_s)), 3) if wall_s else 0.0,
        "latency_p50_s": round(float(np.percentile(wall_s, 50)), 3) if wall_s else 0.0,
        "latency_p95_s": round(float(np.percentile(wall_s, 95)), 3) if wall_s else 0.0,
        "latency_max_s": round(float(np.max(wall_s)), 3) if wall_s else 0.0,
        "tokens_mean": round(float(np.mean(toks)), 1) if toks else 0.0,
        "tokens_p95": round(float(np.percentile(toks, 95)), 1) if toks else 0.0,
        "tokens_total": int(sum(toks)),
        "cost_mean_usd": round(float(np.mean(costs)), 6) if costs else 0.0,
        "cost_total_usd": round(float(sum(costs)), 6),
        "stage_breakdown": stage_breakdown,
    }

    return {
        "summary": {
            "end_to_end_accuracy": round(total_correct / total_records, 4) if total_records else 0.0,
            "direct_accuracy": round(
                sum(r["is_correct"] for r in direct_evals) / len(direct_evals), 4
            )
            if direct_evals
            else 0.0,
            "derived_accuracy": round(
                sum(r["is_correct"] for r in derived_evals) / len(derived_evals), 4
            )
            if derived_evals
            else 0.0,
            "locate_recall": round(locate_hits / locate_total, 4) if locate_total else 1.0,
            "locate_hits": locate_hits,
            "locate_total": locate_total,
            "extract_accuracy_given_locate": round(
                direct_given_locate_correct / direct_given_locate_total, 4
            )
            if direct_given_locate_total
            else 0.0,
            "total_records": total_records,
            "total_correct": total_correct,
            "wrong_period_column_count": taxonomy_counts.get("wrong_period_column", 0),
            "consolidated_accuracy": round(cons_correct / cons_total, 4) if cons_total else None,
            "cross_filing_disagreements_resolved": f"{cons_disagreements_resolved}/{cons_disagreements_gt}",
        },
        "telemetry": telemetry,
        "first_stage_attribution": dict(first_stage_failures),
        "failure_taxonomy": {
            cat: {"count": cnt, "examples": taxonomy_examples[cat]}
            for cat, cnt in taxonomy_counts.most_common()
        },
        "derived_error_propagation": dict(prop),
        "quality_signal_validation": quality_validation,
        "abstention_curve": abstention_curve,
        "locate_details": locate_details,
        "record_evals": record_evals,
    }
