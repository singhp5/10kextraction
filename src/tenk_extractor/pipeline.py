"""End-to-end instrumented pipeline orchestrator: parse -> locate -> extract -> normalize -> verify."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Optional

from .extractor import run_extract_stage, run_llm_verifier_stage
from .llm_client import InstrumentedGeminiClient
from .locator import locate_cover_and_income_statement, locate_geographic_pages
from .normalizer import normalize_and_verify, reconcile_across_filings
from .parser import enrich_pages_with_layout_tables, parse_pdf_fast
from .schemas import (
    ConsolidatedRecord,
    FilingExtractionResult,
    LLMCallLog,
    PipelineConfig,
    StageTiming,
)


def run_filing_pipeline(
    pdf_path: str | Path,
    config: PipelineConfig,
    llm_client: InstrumentedGeminiClient,
    filing_date_override: Optional[str] = None,
) -> FilingExtractionResult:
    """Run the full 5-stage pipeline on a single 10-K PDF with full latency & token telemetry."""
    pdf_p = Path(pdf_path)
    filing_id = pdf_p.stem
    t_total_start = time.perf_counter()

    stage_timings: list[StageTiming] = []
    llm_calls: list[LLMCallLog] = []

    try:
        # --- Stage 1: Fast full-document PDF text parse ---
        t0 = time.perf_counter()
        pages = parse_pdf_fast(pdf_p)
        stage_timings.append(
            StageTiming(stage="parse_fast", wall_clock_ms=round((time.perf_counter() - t0) * 1000.0, 2))
        )

        # --- Stage 2: Locate Cover, Income Statement, and Candidate Geographic Note pages ---
        t0 = time.perf_counter()
        cover_pages, is_pages = locate_cover_and_income_statement(pages)
        geo_cands, loc_llm_logs = locate_geographic_pages(
            pages,
            strategy=config.locator_strategy,
            top_k=config.top_k_pages,
            expand_neighbor_page=config.expand_neighbor_page,
            is_pages=is_pages,
            llm_client=llm_client,
            rerank_model=config.rerank_model,
        )
        llm_calls.extend(loc_llm_logs)
        stage_timings.append(
            StageTiming(stage="locate", wall_clock_ms=round((time.perf_counter() - t0) * 1000.0, 2))
        )

        geo_page_nums = [c.page_num for c in geo_cands]

        # --- Stage 1b: Targeted pdfplumber table extraction ONLY on top-3 candidate geo pages ---
        if config.use_pdfplumber_tables:
            t0 = time.perf_counter()
            enrich_pages_with_layout_tables(pdf_p, pages, geo_page_nums[:3])
            stage_timings.append(
                StageTiming(
                    stage="parse_tables_targeted",
                    wall_clock_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                )
            )

        # --- Stage 3: LLM Structured Extraction ---
        t0 = time.perf_counter()
        raw_ext, ext_log = run_extract_stage(
            llm_client=llm_client,
            pages=pages,
            cover_pages=cover_pages,
            is_pages=is_pages,
            geo_pages=geo_page_nums,
            model=config.model,
            prompt_version=config.prompt_version,
            use_formatted=config.use_pdfplumber_tables,
            thinking_budget=config.thinking_budget,
        )
        llm_calls.append(ext_log)
        stage_timings.append(
            StageTiming(stage="extract", wall_clock_ms=round((time.perf_counter() - t0) * 1000.0, 2))
        )

        # --- Optional Stage 3b: LLM Verification Pass ---
        if config.enable_llm_verifier and raw_ext.geographic_revenue_reported:
            t0 = time.perf_counter()
            verdict, ver_log = run_llm_verifier_stage(
                llm_client=llm_client,
                pages=pages,
                raw_extraction=raw_ext,
                geo_pages=geo_page_nums,
                is_pages=is_pages,
                model=config.model,
                use_formatted=config.use_pdfplumber_tables,
                thinking_budget=config.thinking_budget,
            )
            llm_calls.append(ver_log)
            if not verdict.is_valid and verdict.corrected_extraction is not None:
                raw_ext = verdict.corrected_extraction
            raw_ext.model_confidence = max(
                0.0, min(1.0, raw_ext.model_confidence + verdict.confidence_adjustment)
            )
            stage_timings.append(
                StageTiming(
                    stage="verify_llm",
                    wall_clock_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                )
            )

        # --- Stage 4 & 5: Deterministic Normalization + Label-Free Quality Signal ---
        t0 = time.perf_counter()
        records, quality = normalize_and_verify(
            filing_id=filing_id,
            filing_date_override=filing_date_override,
            raw=raw_ext,
            pages=pages,
            abstention_threshold=config.abstention_threshold,
        )
        stage_timings.append(
            StageTiming(
                stage="normalize_and_verify",
                wall_clock_ms=round((time.perf_counter() - t0) * 1000.0, 2),
            )
        )

        total_ms = round((time.perf_counter() - t_total_start) * 1000.0, 2)
        total_tokens = sum(c.total_tokens for c in llm_calls)
        total_cost = round(sum(c.estimated_cost_usd for c in llm_calls), 6)

        return FilingExtractionResult(
            filing_id=filing_id,
            pdf_path=str(pdf_p),
            company=raw_ext.company_name.strip() or filing_id,
            filing_date=filing_date_override or raw_ext.filing_date_text,
            num_pages=len(pages),
            config_name=config.name,
            located_geo_pages=geo_cands,
            located_is_pages=is_pages,
            raw_extraction=raw_ext,
            records=records,
            quality=quality,
            stage_timings=stage_timings,
            llm_calls=llm_calls,
            total_wall_clock_ms=total_ms,
            total_tokens=total_tokens,
            total_cost_usd=total_cost,
        )

    except Exception as exc:  # noqa: BLE001
        total_ms = round((time.perf_counter() - t_total_start) * 1000.0, 2)
        return FilingExtractionResult(
            filing_id=filing_id,
            pdf_path=str(pdf_p),
            company=filing_id,
            filing_date=filing_date_override,
            num_pages=0,
            config_name=config.name,
            stage_timings=stage_timings,
            llm_calls=llm_calls,
            total_wall_clock_ms=total_ms,
            total_tokens=sum(c.total_tokens for c in llm_calls),
            total_cost_usd=round(sum(c.estimated_cost_usd for c in llm_calls), 6),
            error=f"{type(exc).__name__}: {exc}",
        )


def run_directory_pipeline(
    input_dir: str | Path,
    config: PipelineConfig,
    llm_client: InstrumentedGeminiClient,
) -> tuple[list[FilingExtractionResult], list[ConsolidatedRecord]]:
    """Run sequentially over every PDF in a directory (simulating single-upload latency per file)."""
    in_path = Path(input_dir)
    pdfs = sorted(in_path.glob("*.pdf"))
    if not pdfs:
        raise FileNotFoundError(f"No .pdf files found in {in_path}")

    # Load optional manifest.json ONLY for authoritative SEC filing_date metadata if present
    filing_dates: dict[str, str] = {}
    manifest_p = in_path / "manifest.json"
    if manifest_p.exists():
        try:
            for item in json.loads(manifest_p.read_text()):
                if item.get("label") and item.get("filing_date"):
                    filing_dates[item["label"]] = item["filing_date"]
        except Exception:  # noqa: BLE001
            pass

    results: list[FilingExtractionResult] = []
    for pdf in pdfs:
        res = run_filing_pipeline(
            pdf_path=pdf,
            config=config,
            llm_client=llm_client,
            filing_date_override=filing_dates.get(pdf.stem),
        )
        results.append(res)

    consolidated = reconcile_across_filings(results)
    return results, consolidated
