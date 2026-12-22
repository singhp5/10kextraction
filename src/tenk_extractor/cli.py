"""One-command CLI for running the 10-K extraction pipeline on any directory of PDFs.

Example:
    python -m tenk_extractor.cli --input-dir data/filings --output-dir outputs/run_default
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .evaluator import evaluate_run
from .llm_client import InstrumentedGeminiClient
from .pipeline import run_directory_pipeline
from .schemas import PipelineConfig

PRESET_CONFIGS: dict[str, PipelineConfig] = {
    # Iteration 0 baseline (naive locator, simple prompt, no pdfplumber table formatting, 3.1-flash-lite)
    "iter0_baseline": PipelineConfig(
        name="iter0_baseline",
        model="gemini-3.1-flash-lite",
        locator_strategy="naive_keyword",
        prompt_version="v1_baseline",
        top_k_pages=4,
        expand_neighbor_page=False,
        use_pdfplumber_tables=False,
        thinking_budget=0,
        enable_llm_verifier=False,
    ),
    # Iteration 1 (structural v1 locator + pdfplumber tables, still v1 prompt)
    "iter1_structural_v1": PipelineConfig(
        name="iter1_structural_v1",
        model="gemini-3.1-flash-lite",
        locator_strategy="structural_v1",
        prompt_version="v1_baseline",
        top_k_pages=4,
        expand_neighbor_page=True,
        use_pdfplumber_tables=True,
        thinking_budget=0,
        enable_llm_verifier=False,
    ),
    # Trade-off Config A0 (RECOMMENDED Pareto-optimal): structural v2 + v2 prompt + pypdfium2-only + 3.1-flash-lite
    "cfg_a_lean_lite": PipelineConfig(
        name="cfg_a_lean_lite",
        model="gemini-3.1-flash-lite",
        locator_strategy="structural_v2",
        prompt_version="v2_refined",
        top_k_pages=4,
        expand_neighbor_page=True,
        use_pdfplumber_tables=False,
        thinking_budget=0,
        enable_llm_verifier=False,
    ),
    # Trade-off Config A (with targeted pdfplumber tables): structural v2 + v2 prompt + Gemini 3.1 Flash-Lite
    "cfg_a_fast_lite": PipelineConfig(
        name="cfg_a_fast_lite",
        model="gemini-3.1-flash-lite",
        locator_strategy="structural_v2",
        prompt_version="v2_refined",
        top_k_pages=4,
        expand_neighbor_page=True,
        use_pdfplumber_tables=True,
        thinking_budget=0,
        enable_llm_verifier=False,
    ),
    # Trade-off Config B (RECOMMENDED operating point): structural v2 + v2 prompt + Gemini 3.5 Flash-Lite
    "cfg_b_balanced_flash": PipelineConfig(
        name="cfg_b_balanced_flash",
        model="gemini-3.5-flash-lite",
        locator_strategy="structural_v2",
        prompt_version="v2_refined",
        top_k_pages=4,
        expand_neighbor_page=True,
        use_pdfplumber_tables=True,
        thinking_budget=0,
        enable_llm_verifier=False,
    ),
    # Trade-off Config C (High-cost verified): Gemini 3.5 Flash-Lite + 2nd LLM Auditor Verification pass
    "cfg_c_verified_flash": PipelineConfig(
        name="cfg_c_verified_flash",
        model="gemini-3.5-flash-lite",
        locator_strategy="structural_v2",
        prompt_version="v2_refined",
        top_k_pages=4,
        expand_neighbor_page=True,
        use_pdfplumber_tables=True,
        thinking_budget=0,
        enable_llm_verifier=True,
    ),
    # Negative Experiment: LLM Reranker + wide Top-8 context + MEDIUM thinking tokens
    "exp_llm_rerank_wide": PipelineConfig(
        name="exp_llm_rerank_wide",
        model="gemini-3.1-flash-lite",
        rerank_model="gemini-3.1-flash-lite",
        locator_strategy="llm_rerank",
        prompt_version="v2_refined",
        top_k_pages=8,
        expand_neighbor_page=True,
        use_pdfplumber_tables=True,
        thinking_budget=1024,
        enable_llm_verifier=False,
    ),
}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Extract U.S. & Non-U.S. Geographic Revenue from a directory of 10-K PDFs."
    )
    parser.add_argument(
        "--input-dir",
        type=Path,
        required=True,
        help="Directory containing 10-K PDF files.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("outputs/latest"),
        help="Directory to write extraction JSON, telemetry, and optional evaluation report.",
    )
    parser.add_argument(
        "--config",
        type=str,
        default="cfg_a_fast_lite",
        choices=sorted(PRESET_CONFIGS.keys()),
        help="Preset pipeline configuration name (default: Pareto-optimal cfg_a_fast_lite).",
    )
    parser.add_argument("--model", type=str, default=None, help="Override Gemini model name.")
    parser.add_argument("--top-k", type=int, default=None, help="Override top-K candidate pages.")
    parser.add_argument(
        "--abstention-threshold",
        type=float,
        default=None,
        help="Override confidence abstention threshold in [0.0, 1.0].",
    )
    parser.add_argument(
        "--ground-truth",
        type=Path,
        default=None,
        help="Optional path to ground_truth.json to run full multi-stage evaluation.",
    )

    args = parser.parse_args(argv)
    cfg = PRESET_CONFIGS[args.config].model_copy(deep=True)
    if args.model:
        cfg.model = args.model
    if args.top_k is not None:
        cfg.top_k_pages = args.top_k
    if args.abstention_threshold is not None:
        cfg.abstention_threshold = args.abstention_threshold

    args.output_dir.mkdir(parents=True, exist_ok=True)
    llm_client = InstrumentedGeminiClient()

    print(f"Running config '{cfg.name}' (model={cfg.model}, locator={cfg.locator_strategy}, top_k={cfg.top_k_pages}) on {args.input_dir}...")
    results, consolidated = run_directory_pipeline(args.input_dir, cfg, llm_client)

    per_filing_path = args.output_dir / "per_filing_results.json"
    consolidated_path = args.output_dir / "consolidated_results.json"
    config_path = args.output_dir / "config.json"

    per_filing_path.write_text(
        json.dumps([r.model_dump() for r in results], indent=2)
    )
    consolidated_path.write_text(
        json.dumps([c.model_dump() for c in consolidated], indent=2)
    )
    config_path.write_text(cfg.model_dump_json(indent=2))

    # Print crisp per-filing summary table
    print("\n--- Extraction Summary ---")
    for r in results:
        status = f"ERR: {r.error}" if r.error else f"OK ({len(r.records)} recs, Q={r.quality.quality_score:.2f})"
        print(
            f"  {r.filing_id:20s} | {r.total_wall_clock_ms/1000:5.2f}s | {r.total_tokens:6d} tok | ${r.total_cost_usd:.5f} | {status}"
        )

    if args.ground_truth and args.ground_truth.exists():
        eval_report = evaluate_run(results, consolidated, args.ground_truth)
        eval_path = args.output_dir / "evaluation_report.json"
        eval_path.write_text(json.dumps(eval_report, indent=2))
        s = eval_report["summary"]
        t = eval_report["telemetry"]
        print("\n--- Evaluation Metrics ---")
        print(
            f"  End-to-End Acc: {s['end_to_end_accuracy']*100:.1f}% ({s['total_correct']}/{s['total_records']}) | "
            f"Direct: {s['direct_accuracy']*100:.1f}% | Derived: {s['derived_accuracy']*100:.1f}%"
        )
        print(
            f"  Locate Recall:  {s['locate_recall']*100:.1f}% ({s['locate_hits']}/{s['locate_total']}) | "
            f"Extract|Locate: {s['extract_accuracy_given_locate']*100:.1f}% | Wrong-Col: {s['wrong_period_column_count']}"
        )
        print(
            f"  Latency p95:    {t['latency_p95_s']:.2f}s (mean {t['latency_mean_s']:.2f}s) | "
            f"Tokens mean: {t['tokens_mean']:.0f} (p95 {t['tokens_p95']:.0f}) | Total Cost: ${t['cost_total_usd']:.4f}"
        )

    print(f"\nOutputs written to {args.output_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
