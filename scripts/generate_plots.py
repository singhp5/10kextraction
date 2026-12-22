"""Generate publication-quality evaluation plots from outputs/experiments/comparison_summary.json."""

from __future__ import annotations

import json
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
EXP_DIR = ROOT / "outputs" / "experiments"
FIG_DIR = ROOT / "docs" / "figures"

SHORT_LABELS = {
    "iter0_baseline": "Iter 0: Baseline",
    "iter1_structural_v1": "Iter 1: Struct-v1",
    "cfg_a_lean_lite": "Cfg A0: Lean (no pdfplumber)",
    "cfg_a_fast_lite": "Cfg A: Optimal ★ (3.1-Lite)",
    "cfg_b_balanced_flash": "Cfg B: 3.5-Lite",
    "cfg_c_verified_flash": "Cfg C: 3.5-Lite + Audit",
    "exp_llm_rerank_wide": "Neg Exp: Rerank+Top8+Think",
}

MULTI_LABELS = {
    "iter0_baseline": "Iter 0: Baseline\n(Naive + 3.1-Lite)",
    "iter1_structural_v1": "Iter 1: Struct-v1\n(3.1-Lite)",
    "cfg_a_lean_lite": "Cfg A0: Lean\n(No pdfplumber)",
    "cfg_a_fast_lite": "Cfg A: Optimal ★\n(Struct-v2 + 3.1-Lite)",
    "cfg_b_balanced_flash": "Cfg B: 3.5-Lite\n(Struct-v2 + 3.5-Lite)",
    "cfg_c_verified_flash": "Cfg C: Verified\n(3.5-Lite + Audit)",
    "exp_llm_rerank_wide": "Neg Exp: Rerank+Wide\n(Top-8 + Thinking)",
}

COLORS = {
    "iter0_baseline": "#94a3b8",
    "iter1_structural_v1": "#64748b",
    "cfg_a_lean_lite": "#f59e0b",
    "cfg_a_fast_lite": "#10b981",
    "cfg_b_balanced_flash": "#0ea5e9",
    "cfg_c_verified_flash": "#8b5cf6",
    "exp_llm_rerank_wide": "#ef4444",
}


def main() -> None:
    summary = json.loads((EXP_DIR / "comparison_summary.json").read_text())
    FIG_DIR.mkdir(parents=True, exist_ok=True)
    plt.rcParams.update(
        {
            "font.family": "sans-serif",
            "axes.edgecolor": "#cbd5e1",
            "axes.linewidth": 0.8,
            "grid.color": "#e2e8f0",
            "grid.linestyle": "--",
        }
    )

    # Custom non-overlapping label offsets (dx, dy) in points for each panel
    lat_offsets = {
        "iter0_baseline": (10, -4),
        "iter1_structural_v1": (10, -6),
        "cfg_a_lean_lite": (-48, 12),
        "cfg_a_fast_lite": (-58, 12),
        "exp_llm_rerank_wide": (-24, 14),
        "cfg_c_verified_flash": (-52, -26),
        "cfg_b_balanced_flash": (-22, 14),
    }
    tok_offsets = {
        "iter0_baseline": (10, -4),
        "iter1_structural_v1": (10, -6),
        "cfg_a_lean_lite": (10, -2),
        "cfg_a_fast_lite": (-56, 12),
        "cfg_b_balanced_flash": (10, -14),
        "cfg_c_verified_flash": (-52, -24),
        "exp_llm_rerank_wide": (-82, 12),
    }

    # --- 1. Trade-off Plot ---
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(13.2, 5.4), dpi=160)

    for row in summary:
        c = row["config"]
        acc = row["summary"]["end_to_end_accuracy"] * 100
        lat = row["telemetry"]["latency_p95_s"]
        tok = row["telemetry"]["tokens_mean"] / 1000.0
        size = max(110, tok * 24)
        col = COLORS.get(c, "#334155")
        marker = "*" if c == "cfg_a_fast_lite" else "o"
        msize = size * 1.9 if marker == "*" else size
        lbl = SHORT_LABELS.get(c, c)
        weight = "bold" if c == "cfg_a_fast_lite" else "normal"

        ax1.scatter(lat, acc, s=msize, color=col, alpha=0.92, edgecolors="#0f172a", linewidth=1.0, marker=marker, zorder=5)
        ax1.annotate(
            lbl,
            (lat, acc),
            xytext=lat_offsets.get(c, (8, 6)),
            textcoords="offset points",
            fontsize=8.2,
            fontweight=weight,
            color="#0f172a",
            arrowprops={"arrowstyle": "-", "color": "#94a3b8", "lw": 0.7} if acc >= 95 else None,
        )

        ax2.scatter(tok, acc, s=msize, color=col, alpha=0.92, edgecolors="#0f172a", linewidth=1.0, marker=marker, zorder=5)
        ax2.annotate(
            lbl,
            (tok, acc),
            xytext=tok_offsets.get(c, (8, 6)),
            textcoords="offset points",
            fontsize=8.2,
            fontweight=weight,
            color="#0f172a",
            arrowprops={"arrowstyle": "-", "color": "#94a3b8", "lw": 0.7} if acc >= 95 else None,
        )

    ax1.axvline(10.0, color="#dc2626", linestyle="--", linewidth=1.3, label="Latency SLA (p95 = 10.0s)")
    ax1.axvspan(0, 10.0, color="#ecfdf5", alpha=0.45, zorder=0)
    ax1.set_xlabel("End-to-End p95 Latency (seconds / 10-K)", fontsize=10, fontweight="bold")
    ax1.set_ylabel("End-to-End Accuracy (%)", fontsize=10, fontweight="bold")
    ax1.set_title("Accuracy vs. p95 Latency (bubble size = mean tokens)", fontsize=11, fontweight="bold")
    ax1.set_xlim(2.5, 20.0)
    ax1.set_ylim(42, 112)
    ax1.grid(True, alpha=0.7)
    ax1.legend(loc="lower right", fontsize=8.5)

    ax2.axvline(12.0, color="#2563eb", linestyle="--", linewidth=1.3, label="Token Budget (mean = 12k)")
    ax2.axvspan(0, 12.0, color="#eff6ff", alpha=0.45, zorder=0)
    ax2.set_xlabel("Mean Tokens per 10-K (thousands)", fontsize=10, fontweight="bold")
    ax2.set_ylabel("End-to-End Accuracy (%)", fontsize=10, fontweight="bold")
    ax2.set_title("Accuracy vs. Token Consumption", fontsize=11, fontweight="bold")
    ax2.set_xlim(5.5, 22.8)
    ax2.set_ylim(42, 112)
    ax2.grid(True, alpha=0.7)
    ax2.legend(loc="lower right", fontsize=8.5)

    fig.suptitle("10-K Geographic Revenue Extraction: Accuracy–Latency–Token Trade-offs", fontsize=12.5, fontweight="bold")
    fig.tight_layout()
    fig.savefig(FIG_DIR / "tradeoff_plot.png", bbox_inches="tight")
    plt.close(fig)

    # --- 2. Stage Latency Breakdown ---
    fig, ax = plt.subplots(figsize=(11.0, 5.2), dpi=160)
    stages = ["parse_fast", "locate", "parse_tables_targeted", "extract", "verify_llm", "normalize_and_verify"]
    stage_colors = ["#38bdf8", "#818cf8", "#fbbf24", "#10b981", "#a855f7", "#94a3b8"]
    y_labels = [SHORT_LABELS.get(r["config"], r["config"]) for r in summary]
    y_pos = np.arange(len(summary))
    lefts = np.zeros(len(summary))

    for st, scol in zip(stages, stage_colors):
        vals = np.array([r["telemetry"]["stage_breakdown"].get(st, {}).get("mean_ms", 0.0) / 1000.0 for r in summary])
        if np.any(vals > 0):
            ax.barh(y_pos, vals, left=lefts, label=st, color=scol, edgecolor="white", height=0.58)
            lefts += vals

    for idx, r in enumerate(summary):
        p95 = r["telemetry"]["latency_p95_s"]
        flag = " ✓" if p95 <= 10.0 else " ✗"
        ax.text(
            lefts[idx] + 0.18,
            idx,
            f"mean {lefts[idx]:.2f}s | p95 {p95:.2f}s{flag}",
            va="center",
            fontsize=8.6,
            fontweight="bold" if r["config"] == "cfg_a_fast_lite" else "normal",
            color="#0f172a",
        )

    ax.axvline(10.0, color="#dc2626", linestyle="--", linewidth=1.2, label="p95 SLA (10.0s)")
    ax.set_yticks(y_pos)
    ax.set_yticklabels(y_labels, fontsize=9.0)
    ax.invert_yaxis()
    ax.set_xlabel("Mean Wall-Clock Time per 10-K (seconds)", fontsize=10, fontweight="bold")
    ax.set_title("End-to-End Latency Breakdown by Pipeline Stage", fontsize=11.5, fontweight="bold", pad=46)
    ax.set_xlim(0, max(13.5, float(np.max(lefts)) * 1.44))
    ax.grid(True, axis="x", alpha=0.6)
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, 1.15), ncol=4, fontsize=8.2, frameon=True)
    fig.tight_layout()
    fig.savefig(FIG_DIR / "stage_latency_breakdown.png", bbox_inches="tight")
    plt.close(fig)

    # --- 3. Abstention: Accuracy vs Coverage Curve ---
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(11.8, 4.6), dpi=160)
    for row in summary:
        c = row["config"]
        if c not in ("iter0_baseline", "iter1_structural_v1", "cfg_a_lean_lite", "cfg_a_fast_lite", "cfg_b_balanced_flash"):
            continue
        # Plot thresholds up to 0.99 (operative abstention sweep; excludes degenerate tau>1.0)
        curve = [pt for pt in row["abstention_curve"] if pt["threshold"] <= 0.99]
        covs = [pt["coverage"] * 100 for pt in curve]
        accs = [pt["selective_accuracy"] * 100 for pt in curve]
        utils = [pt["utility_score"] for pt in curve]
        ax1.plot(covs, accs, marker="o", linewidth=2.1, label=SHORT_LABELS.get(c, c), color=COLORS[c])
        ax2.plot(covs, utils, marker="s", linewidth=2.1, label=SHORT_LABELS.get(c, c), color=COLORS[c])

    ax1.set_xlabel("Coverage (% of records answered)", fontsize=9.5, fontweight="bold")
    ax1.set_ylabel("Selective Accuracy (%)", fontsize=9.5, fontweight="bold")
    ax1.set_title("Selective Accuracy vs. Coverage (Abstention Sweep)", fontsize=10.5, fontweight="bold")
    ax1.set_xlim(62, 103)
    ax1.set_ylim(45, 104)
    ax1.grid(True, alpha=0.7)
    ax1.legend(loc="lower left", fontsize=8.2)

    ax2.set_xlabel("Coverage (% of records answered)", fontsize=9.5, fontweight="bold")
    ax2.set_ylabel("Risk-Adjusted Utility (+1 right, 0 abstain, -2 wrong)", fontsize=9.5, fontweight="bold")
    ax2.set_title("Risk-Adjusted Utility vs. Coverage", fontsize=10.5, fontweight="bold")
    ax2.set_xlim(62, 103)
    ax2.set_ylim(-0.55, 1.08)
    ax2.grid(True, alpha=0.7)
    ax2.legend(loc="lower left", fontsize=8.2)

    fig.tight_layout()
    fig.savefig(FIG_DIR / "abstention_curve.png", bbox_inches="tight")
    plt.close(fig)

    # --- 4. Failure Taxonomy Across Iterations ---
    iter_cfgs = ["iter0_baseline", "iter1_structural_v1", "cfg_a_lean_lite", "cfg_a_fast_lite"]
    iter_rows = [r for r in summary if r["config"] in iter_cfgs]
    all_cats = sorted({cat for r in iter_rows for cat in r["failure_taxonomy"].keys()})
    fig, ax = plt.subplots(figsize=(10.2, 4.6), dpi=160)
    x = np.arange(len(iter_rows))
    bottoms = np.zeros(len(iter_rows))
    cat_palette = plt.cm.tab10(np.linspace(0, 1, max(1, len(all_cats))))

    for cat, col in zip(all_cats, cat_palette):
        vals = np.array([r["failure_taxonomy"].get(cat, {}).get("count", 0) for r in iter_rows])
        ax.bar(x, vals, bottom=bottoms, label=cat, color=col, width=0.50)
        bottoms += vals

    for idx, tot in enumerate(bottoms):
        ax.text(idx, tot + 1.1, f"{int(tot)} errors", ha="center", fontweight="bold", fontsize=9.2)

    ax.set_xticks(x)
    ax.set_xticklabels([MULTI_LABELS.get(r["config"], r["config"]) for r in iter_rows], fontsize=8.8)
    ax.set_ylabel("Error Count (out of 108 records)", fontsize=10, fontweight="bold")
    ax.set_title("Failure Taxonomy Progression Across Refinement Iterations", fontsize=11.5, fontweight="bold")
    ax.set_ylim(0, max(12, float(np.max(bottoms)) * 1.24))
    ax.grid(True, axis="y", alpha=0.6)
    if all_cats:
        ax.legend(loc="upper right", fontsize=8.2, ncol=2)
    fig.tight_layout()
    fig.savefig(FIG_DIR / "iteration_taxonomy.png", bbox_inches="tight")
    plt.close(fig)

    print(f"Regenerated 4 polished plots in {FIG_DIR}")


if __name__ == "__main__":
    main()
