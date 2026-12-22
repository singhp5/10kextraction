# 10-K Geographic Revenue Extraction Under Constraints: Technical Write-Up

## 1. Problem Framing, Dataset & Pipeline Architecture

We extract three numerical fields—**U.S. Revenue (`us_revenue`)**, **Non-U.S. Revenue (`non_us_revenue`)**, and derived **Non-U.S. Revenue Share (`non_us_revenue_share_pct`)**—for every fiscal period presented in USD-denominated SEC Form 10-K PDFs, strictly governed by our 1-page [Field Specification](field_spec.md). To eliminate cross-company fiscal-calendar ambiguity, periods are keyed as `FY{YYYY}` using the calendar year of the cover-page period-end date with a Jan 1–7 rollback rule (aligning Walmart's Jan 31, 2025, NVIDIA's Jan 26, 2025, and Target's Feb 1, 2025 as `FY2025`, while keeping J&J's Jan 1, 2023 close as `FY2022`). Overlapping prior-year filings resolve via the **Latest-Filing ("As-Restated") Rule**.

**Dataset (12 authentic SEC EDGAR 10-K PDFs; 10 companies; 77–224 pages; 108 per-filing & 96 consolidated ground-truth records):** Spans 10 industries and 5 fiscal year-end months (`AAPL` FY23+FY24, `MSFT`, `NVDA`, `WMT`, `MMM` FY23+FY24, `JNJ`, `XOM`, `NKE`, `V`, `TGT`). Deliberately stresses real-world failure modes: prior-year Solventum spin-off restatements (`MMM` FY23/FY22 differ by \$4.5B across filings), multi-country row summation (`NVDA` 4 foreign rows; `AAPL` China + Other), segment-vs.-country traps (`AAPL` Americas, `WMT` Walmart U.S. + Sam's Club, `NKE` North America), mixed-unit narrative disclosures (`MMM` billions text beneath millions table), subset double-counting (`XOM`), multi-page product tables (`JNJ` p.92–96 before Worldwide total p.97–98), note splits (`V` Note 3 p.116 vs. Note 14 assets p.139), and a **legitimately unreported** domestic retailer (`TGT` Note 25 p.70).

**Five-Stage Generalizable Pipeline (Zero Company Hardcoding):**
1. **`parse_fast`**: Full-document text extraction via C-backed `pypdfium2` (~0.8s for 150 pages).
2. **`locate`**: Deterministic structural scorer locating Cover Page, Consolidated Income Statement, and top-4 geographic footnote pages. Crucially, `structural_v2` introduces **Income-Statement Revenue Anchoring**: it parses the filing's own consolidated revenue numbers from the Income Statement and boosts post-IS pages echoing those totals alongside U.S./International signals while suppressing TOC, Risk Factors, Tax, Long-Lived Assets, and Marketable Securities (`U.S. Treasury/Agency`) distractors.
3. **`parse_tables_targeted`**: Runs `pdfplumber.extract_tables()` *only* on the top-3 located geographic pages (~0.9s vs. ~20s full-PDF), preserving strict multi-column alignment without blowing latency.
4. **`extract`**: Single structured JSON call (`response_schema`, `temperature=0`, `MINIMAL` thinking) on Cover + IS + top-4 geographic pages.
5. **`normalize_and_verify`**: Deterministic Python unit scaling, foreign-component summation, residual `Total − U.S.` derivation, bundled-region blocking, cover-page `FY{YYYY}` enforcement, cross-filing reconciliation, and a **label-free quality signal (`quality_score` ∈ [0,1])** combining 5 zero-ground-truth checks: table additivity, Income Statement reconciliation, verbatim number grounding on cited page, left-to-right column order, and cross-period scale plausibility.

---

## 2. Latency & Token Budgets (Derivation & Compliance)

**Scenario:** An analyst uploads a single 10-K PDF and waits interactively for extracted fields.
- **Latency Budget: p95 ≤ 10.0s end-to-end (upload to normalized JSON).** Derived from Jakob Nielsen's 10-second interactive attention-retention threshold; full-PDF LLM ingestion of a 150–220 page 10-K takes 20–45s and breaks interactive flow. Budget allocation: `parse_fast` ≤ 1.5s, `locate` ≤ 0.2s, `parse_tables_targeted` ≤ 1.3s, `extract` ≤ 7.0s, `normalize_and_verify` < 0.01s.
- **Token Budget: Mean ≤ 12,000 tokens/doc (p95 ≤ 20,000 tokens/doc).** Full 10-K PDFs average 120k–180k tokens (~\$0.04–\$0.08/doc). Sending Cover (0.7k) + IS (1.5k) + 4–5 candidate geographic pages (6.5k–8.5k) + system spec (0.9k) + JSON output (0.6k) targets ~10k mean tokens—a **>12× token reduction** (~**\$0.0008/doc** on `gemini-3.1-flash-lite`).

**Compliance (`cfg_a_fast_lite` ★):** Achieves **5.41s mean / 4.83s p50 / 8.95s p95 latency** and **9,793 mean / 11,888 p95 tokens** (**\$0.0094 total for all 12 filings**), meeting both budgets with margin. Stage breakdown (mean / p95): `parse_fast` 0.80s / 1.39s, `locate` 0.11s / 0.17s, `parse_tables_targeted` 0.94s / 1.20s, `extract` 3.56s / 7.38s, `normalize_and_verify` 0.0005s / 0.0008s.

![Latency Breakdown by Stage](figures/stage_latency_breakdown.png)

---

## 3. Multi-Stage Evaluation, Trade-Offs & Operating Point Selection

We evaluated **7 configurations** spanning two Gemini model tiers (`gemini-3.1-flash-lite`, `gemini-3.5-flash-lite`), four retrieval strategies (`naive_keyword`, `structural_v1`, `structural_v2`, `llm_rerank`), targeted `pdfplumber` table parsing on/off, 2-pass LLM auditing, and `MEDIUM` thinking tokens.

| Configuration | Model | Locator / Prompt | E2E Acc (108) | Cons. Acc (96) | Locate Recall | Ext\|Loc | p95 Lat. | Mean Tok. | Cost (12) | Q-AUROC |
| :--- | :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `iter0_baseline` | `3.1-flash-lite` | `naive_kw` / `v1` | 52.8% (57) | 50.0% | 36.4% | 90.0% | 3.92s | 7,252 | \$0.0086 | 0.742 |
| `iter1_structural_v1` | `3.1-flash-lite` | `struct_v1` / `v1` | 80.6% (87) | 79.2% | 90.9% | 90.9% | 8.33s | 10,454 | \$0.0117 | 0.840 |
| `cfg_a_lean_lite` | `3.1-flash-lite` | `struct_v2` / `v2` (no plumber) | 86.1% (93) | 84.4% | **100.0%** | 87.5% | **6.40s** | **8,370** | \$0.0092 | **0.974** |
| **`cfg_a_fast_lite` ★** | **`3.1-flash-lite`** | **`struct_v2` / `v2` + plumber** | **100.0% (108)** | **100.0%** | **100.0%** | **100.0%** | **8.95s ✓** | **9,793 ✓** | **\$0.0094** | *(0 err)* |
| `cfg_b_balanced_flash` | `3.5-flash-lite` | `struct_v2` / `v2` + plumber | 98.2% (106) | 94.8% | **100.0%** | 97.2% | 17.56s ✗ | 11,145 | \$0.0164 | **0.967** |
| `cfg_c_verified_flash` | `3.5-flash-lite` | `struct_v2` + LLM Audit | 98.2% (106) | 94.8% | **100.0%** | 97.2% | 14.60s ✗ | 17,553 ✗ | \$0.0221 | **0.967** |
| `exp_llm_rerank_wide` | `3.1-flash-lite` | `llm_rerank` Top-8 + Think | 100.0% (108) | 96.9% | **100.0%** | **100.0%** | 13.94s ✗ | 20,341 ✗ | \$0.0235 | *(0 err)* |

*Wrong-period-column errors: **0** across all 7 configurations. Cross-filing disagreements resolved (`MMM` Solventum restatement): **6/6** on `cfg_a_fast_lite`.*

**Operating Point Justification (`cfg_a_fast_lite` ★):** Strictly **Pareto-dominates** every heavier configuration—achieving **100.0% per-filing (108/108)** and **100.0% consolidated (96/96)** accuracy while staying under both the 10.0s p95 SLA (8.95s) and 12k token budget (9,793) at **\$0.00078/doc**. Removing targeted `pdfplumber` (`cfg_a_lean_lite`) saves 2.55s p95 but loses 13.9 percentage points of accuracy on complex tables (`MMM`, `XOM`); upgrading to `gemini-3.5-flash-lite` (`cfg_b`) doubled p95 latency (17.56s due to higher tail variance/503 retries) and introduced 2 false positives on Target's qualitative domestic disclosure.

![Accuracy-Latency-Token Trade-offs](figures/tradeoff_plot.png)

**Derived Field Error Propagation:** Because `non_us_revenue_share_pct` is computed deterministically in Python from normalized direct fields, **0 errors** ever originated in the formula itself (`both_inputs_ok → derived_err = 0` across all 7 runs). Every single derived error propagated 1-to-1 from an upstream input error: e.g., in `iter1_structural_v1`, 27/36 derived values were exact when both inputs were right, 6 failed solely due to `non_us_revenue` errors (`XOM`, `MMM`), and 3 due to `locate_miss` (`JNJ`). Notably, in `cfg_b_balanced_flash`, Target's 2 `us_revenue` false positives still left `non_us_revenue = null`, so our derived guard safely emitted `not_found` (`us_err_only → derived_ok = 2`).

**Label-Free Quality Signal & Abstention:** Across every configuration that made errors, our zero-ground-truth `quality_score` strongly separated correct from incorrect extractions: **AUROC = 0.840** (`r = 0.482`) on `iter1`, **AUROC = 0.974** (`r = 0.831`; **100.0% accuracy** on `Q ≥ 0.85` [81/81] vs. **44.4%** on `Q < 0.85` [12/27]) on `cfg_a_lean_lite`, and **AUROC = 0.967** on `cfg_b` (scoring Target's false positives `Q = 0.893` vs. `1.000` for valid rows). Sweeping confidence threshold `τ` under risk-adjusted utility (`+1` right, `0` abstain, `-2` wrong) proves abstention consistently improves reliability: on `cfg_a_lean_lite`, abstaining at `τ = 0.85` trades 19.4% coverage to lift selective accuracy **86.1% → 93.1%** and utility **0.583 → 0.639**; on `cfg_b`, `τ = 0.95` lifts accuracy **98.2% → 100.0%** at 98.2% coverage (utility **0.944 → 0.982**).

![Abstention Curves](figures/abstention_curve.png)

---

## 4. Iterative Error Analysis, Failure Taxonomy & Changes That Didn't Help

Every refinement was driven directly by observed failures (with first-stage error attribution):

| Failure Category | First Stage | Iter 0 (Baseline) | Iter 1 (Struct-v1) | Cfg A0 (Lean) | Iter 2 (`cfg_a_fast_lite` ★) | Concrete Filing & Page Example |
| :--- | :--- | :---: | :---: | :---: | :---: | :--- |
| `locate_miss` | `locate` | **45** | **9** | 0 | **0** | Iter 0: `WMT_FY2025` p.123 missed (Risk Factors p.37 ranked higher). Iter 1: `JNJ_FY2024` p.97–98 crowded out by 5 product pages (p.92–96). |
| `distractor_table_error` / `incomplete_foreign_sum` | `extract` | **3** | **3** | **3** | **0** | `XOM_FY2024` p.187: summed `"Significant non-U.S. countries"` subset (Canada+UK+SG+FR = \$79,793M) instead of explicit `Non-U.S.` total (\$200,590M). |
| `other_value_error` (double-count Americas) | `extract` | 0 | **3** | 0 | **0** | `MMM_FY2023` p.87: summed `Americas+APAC+EMEA` (\$32,681M = Worldwide) as Non-U.S., double-counting U.S. (\$15.1B) inside Americas. |
| `unit_scale_error` / `false_negative_missed` | `normalize` / `extract` | 0 | 0 | **6** | **0** | `MMM_FY2024` p.91 (no `pdfplumber`): double-scaled `$10.8B` → `10,800,000M` (`us_raw=10800` tagged `billions`); broke residual subtraction. |
| `derived_input_propagation` | `extract` | **3** | **6** | **6** | **0** | `MMM_FY2023` p.87: Non-U.S. share inflated from 53.80% → 68.40% due to Americas double-count; `XOM` p.187 dropped 59.13% → 36.53%. |
| `false_positive_not_found` | `extract` | 0 | 0 | 0 | **0** *(2 in Cfg B)* | `TGT_FY2024` p.70 (`3.5-flash-lite` only): treated qualitative *"virtually all revenues in U.S."* as `us_revenue = 106,566M` despite no split. |
| `wrong_period_column` | `extract` | 0 | 0 | 0 | **0** | Tracked explicitly across all periods; 0 column-inversion errors observed. |
| **Total Errors (of 108)** | — | **51** | **21** | **15** | **0** | *(Plus retail-shift consolidated fix on `TGT` `2025-02-01` → `FY2025` lifting consolidated accuracy 96.9% → 100.0%.)* |

![Failure Taxonomy Across Iterations](figures/iteration_taxonomy.png)

**What Helped:** (1) Structural Item-8 scoring + tax/asset/securities suppression lifted locate recall **36.4% → 90.9%** (51 → 21 errors). (2) **Income-Statement Revenue Anchoring** (`structural_v2`) solved multi-page product crowding (`JNJ` p.97–98) and note splits (`V` p.116), hitting **100% Top-1 locate recall**. (3) Explicit Case A/B/C Non-U.S. prompt rules + targeted `pdfplumber` on top-3 geo pages eliminated `XOM` subset-summing and `MMM` Americas double-counting, while deterministic cover-page `FY{YYYY}` normalization fixed retail-shift consolidation (`TGT`).

**Two Changes That Did NOT Help (and Why):**
1. **Adding a 2nd LLM Auditor Verification Pass (`cfg_c_verified_flash`):** Increased mean tokens **+57%** (11,145 → 17,553), cost **+35%** (\$0.0164 → \$0.0221), and breached our 10s latency SLA (p95 **14.60s**), yet delivered **0% accuracy gain** (stuck at 98.2%, failing to catch the exact same 2 Target p.70 false positives). *Why:* Asking the same model family to audit its own semantic interpretation suffers from correlated confirmation bias—whereas deterministic math checks (`quality_score`) caught those exact errors at **0.967 AUROC** in **0.5ms** and **0 tokens**.
2. **LLM Page Reranker + Wide Top-8 Context + MEDIUM Thinking (`exp_llm_rerank_wide`):** Nearly doubled mean tokens (**+108%**, 9,793 → 20,341), cost (**+150%**, \$0.0094 → \$0.0235), and p95 latency (8.95s → **13.94s**, violating both budgets) with **zero accuracy gain** over `cfg_a_fast_lite` (both 100.0%). *Why:* Once deterministic IS-revenue-anchored retrieval already puts the exact geographic table at Rank #1 (11/11), adding an extra LLM routing hop, 4 irrelevant distractor pages, and reasoning tokens only adds latency and token overhead.
