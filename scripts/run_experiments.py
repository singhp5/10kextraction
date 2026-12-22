"""Run full iteration and trade-off benchmark matrix across all 12 10-K filings."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tenk_extractor.cli import PRESET_CONFIGS  # noqa: E402
from tenk_extractor.evaluator import evaluate_run  # noqa: E402
from tenk_extractor.llm_client import InstrumentedGeminiClient  # noqa: E402
from tenk_extractor.pipeline import run_directory_pipeline  # noqa: E402

EXPERIMENT_ORDER = [
    "iter0_baseline",
    "iter1_structural_v1",
    "cfg_a_lean_lite",
    "cfg_a_fast_lite",
    "cfg_b_balanced_flash",
    "cfg_c_verified_flash",
    "exp_llm_rerank_wide",
]


def main() -> None:
    filings_dir = ROOT / "data" / "filings"
    gt_path = ROOT / "data" / "ground_truth.json"
    exp_root = ROOT / "outputs" / "experiments"
    exp_root.mkdir(parents=True, exist_ok=True)

    only = set(sys.argv[1:]) if len(sys.argv) > 1 else None
    client = InstrumentedGeminiClient()
    summary_rows = []

    for cfg_name in EXPERIMENT_ORDER:
        if only and cfg_name not in only:
            continue
        cfg = PRESET_CONFIGS[cfg_name]
        out_dir = exp_root / cfg_name
        out_dir.mkdir(parents=True, exist_ok=True)

        print(f"\n================ RUNNING {cfg_name} ================")
        results, consolidated = run_directory_pipeline(filings_dir, cfg, client)
        eval_report = evaluate_run(results, consolidated, gt_path)

        (out_dir / "config.json").write_text(cfg.model_dump_json(indent=2))
        (out_dir / "per_filing_results.json").write_text(
            json.dumps([r.model_dump() for r in results], indent=2)
        )
        (out_dir / "consolidated_results.json").write_text(
            json.dumps([c.model_dump() for c in consolidated], indent=2)
        )
        (out_dir / "evaluation_report.json").write_text(json.dumps(eval_report, indent=2))

        s = eval_report["summary"]
        t = eval_report["telemetry"]
        q = eval_report["quality_signal_validation"]
        print(
            f"  Acc={s['end_to_end_accuracy']*100:.1f}% ({s['total_correct']}/{s['total_records']}) | "
            f"Loc={s['locate_recall']*100:.1f}% | Ext|Loc={s['extract_accuracy_given_locate']*100:.1f}% | "
            f"WrongCol={s['wrong_period_column_count']} | "
            f"p95={t['latency_p95_s']:.2f}s | meanTok={t['tokens_mean']:.0f} | cost=${t['cost_total_usd']:.4f} | "
            f"Q-AUROC={q['auroc']}"
        )
        summary_rows.append(
            {
                "config": cfg_name,
                "model": cfg.model,
                "locator": cfg.locator_strategy,
                "prompt": cfg.prompt_version,
                "summary": s,
                "telemetry": t,
                "first_stage_attribution": eval_report["first_stage_attribution"],
                "failure_taxonomy": eval_report["failure_taxonomy"],
                "derived_error_propagation": eval_report["derived_error_propagation"],
                "quality_signal_validation": q,
            }
        )

    # Rebuild full comparison summary across all completed experiment folders
    all_rows = []
    for cfg_name in EXPERIMENT_ORDER:
        eval_p = exp_root / cfg_name / "evaluation_report.json"
        cfg_p = exp_root / cfg_name / "config.json"
        if eval_p.exists() and cfg_p.exists():
            ev = json.loads(eval_p.read_text())
            cf = json.loads(cfg_p.read_text())
            all_rows.append(
                {
                    "config": cfg_name,
                    "model": cf["model"],
                    "locator": cf["locator_strategy"],
                    "prompt": cf["prompt_version"],
                    "top_k_pages": cf["top_k_pages"],
                    "enable_llm_verifier": cf["enable_llm_verifier"],
                    "thinking_budget": cf["thinking_budget"],
                    "summary": ev["summary"],
                    "telemetry": ev["telemetry"],
                    "first_stage_attribution": ev["first_stage_attribution"],
                    "failure_taxonomy": ev["failure_taxonomy"],
                    "derived_error_propagation": ev["derived_error_propagation"],
                    "quality_signal_validation": ev["quality_signal_validation"],
                    "abstention_curve": ev["abstention_curve"],
                }
            )
    (exp_root / "comparison_summary.json").write_text(json.dumps(all_rows, indent=2))
    print(f"\nSaved comparison_summary.json with {len(all_rows)} configurations.")


if __name__ == "__main__":
    main()
