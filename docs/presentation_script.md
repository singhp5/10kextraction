# Full First-Person Presentation Script (20 Minutes)

**Open before starting (5 tabs):**
1. `docs/field_spec.md`
2. `docs/figures/stage_latency_breakdown.png`
3. `docs/figures/iteration_taxonomy.png`
4. `docs/figures/tradeoff_plot.png` and `docs/figures/abstention_curve.png`
5. `dashboard/index.html` + terminal in `/Users/tsst/Documents/projecttest`

---

## Part 1: Intro & Field Specification `[0:00 – 3:30]`
*(Screen: `docs/field_spec.md`)*

Hi everyone, thanks for having me. Today I’m going to walk through the 10-K extraction system I built. I’ll cover the specification decisions I made before writing any code, how I derived and met my latency and token budgets, how my pipeline evolved through real error analysis, what changes I tried that didn’t help, and finally a quick live walkthrough of the dashboard and CLI before we run it on your unseen filings.

I started with the **Field Specification** first, because in 10-K extraction, most apparent model failures are actually spec ambiguities. I picked three numerical fields from Item 8 entity-wide geographic disclosures under ASC 280:
- First, **`us_revenue`**—standalone United States external revenue in USD millions.
- Second, **`non_us_revenue`**—all external revenue outside the United States in USD millions.
- And third, a derived field, **`non_us_revenue_share_pct`**, which combines both extracted values: `non_us_revenue / (us_revenue + non_us_revenue) * 100`.

Before extracting anything, I forced myself to settle four ambiguities so two analysts reading the same 10-K would always write down the exact same number.

First, **period labeling across non-December fiscal year-ends**. A lot of pipelines just copy the table header like `'2024'`, which immediately breaks across companies. Target’s fiscal year ended February 1, 2025, and Target labels that column `'2024'`. Walmart ended January 31, 2025, and labels it `'2025'`. NVIDIA ended January 26, 2025, and labels it `'2025'`. Meanwhile, Johnson & Johnson is on a 52/53-week calendar where fiscal 2022 ended January 1, 2023. So I defined one deterministic rule: **every period is keyed as `FY{YYYY}` using the calendar year of the cover-page period-end date, with a January 1–7 rollback to `YYYY minus 1`**. That aligns Walmart, NVIDIA, and Target cleanly as `FY2025`, and keeps J&J’s January 1, 2023 close as `FY2022` with zero collisions.

Second, **how to resolve disagreements across filings**. I included two prior-year 10-K pairs: Apple FY23 and FY24, where overlapping years match, and **3M FY23 and FY24**, where they heavily disagree because 3M spun off Solventum in April 2024. For `FY2023`, 3M’s 2023 10-K reported \$15.1 billion in U.S. net sales, whereas the 2024 10-K recast `FY2023` continuing operations to \$10.6 billion—a **\$4.5 billion difference** for the exact same fiscal period. My spec adopts the **Latest-Filing ('As-Restated') Rule** for consolidated company reporting, because analysts comparing 2024 against 2023 need a consistent continuing-operations basis—while my per-filing evaluation still grades each PDF against what that PDF itself states.

Third, **strict U.S. standalone versus multi-country segments**. Apple has an `'Americas'` segment and separately reports `'U.S.'` in the entity-wide note. Nike reports `'North America'` and separately discloses `'United States'` revenue in a sentence. Walmart has `'Walmart U.S.'` and `'Sam’s Club U.S.'`, and then reports combined `'U.S. operations'` in the geographic table. My spec strictly requires standalone U.S. revenue. If a company only reports bundled multi-country regions like `'Americas'` or `'U.S. and Canada'` without breaking out the U.S., my system outputs `not_found`.

Fourth, **legitimately missing data**. I included **Target**, a purely domestic retailer whose Note 25 says *'virtually all of our consolidated revenues are generated in the United States'* with no geographic split. Under my spec, all three fields must be `not_found`—never `0.0%` by assumption.

To test all of this, I downloaded **12 authentic SEC EDGAR Form 10-K filings**—10 public companies across 10 industries, 5 fiscal year-end months, ranging from 77 to 224 pages—and manually verified every value and 1-indexed PDF page number into `data/ground_truth.json`: **108 per-filing records** and **96 consolidated records**.

---

## Part 2: Budgets & Pipeline Design `[3:30 – 7:30]`
*(Screen: `docs/figures/stage_latency_breakdown.png`)*

Next, I defined my latency and token budgets around the actual user scenario: an analyst uploads one 10-K PDF and waits interactively for the three fields.

- For **latency**, I set a target of **p95 ≤ 10.0 seconds end-to-end**, from raw PDF upload to normalized JSON, including parsing. I chose 10 seconds because that’s the interactive attention-retention threshold—past 10 seconds on a single upload, analysts switch tabs. Sending an entire 150-to-220-page 10-K directly into an LLM takes 20 to 45 seconds, so full-document ingestion was off the table immediately.
- For **tokens**, I set a budget of **≤ 12,000 mean tokens per filing** (and **≤ 20,000 p95**). A full 10-K is 120,000 to 180,000 tokens. By sending only the cover page, Consolidated Income Statement, and top 4 geographic candidate pages plus a tight JSON schema, I aimed for a **more than 12× token reduction**, keeping cost below a tenth of a cent per filing.

To meet those budgets without hardcoding anything for my 10 companies, I built a **five-stage instrumented pipeline**, logging wall-clock time for every stage and exact input, output, and cached tokens for every LLM call:

1. **Stage 1 — `parse_fast`**: I extract full-document text using `pypdfium2`, a C-backed PDFium binding. Across 77-to-224-page 10-Ks, this averages **0.80 seconds** (1.39s p95).
2. **Stage 2 — `locate`**: A deterministic, zero-LLM locator taking **0.11 seconds** mean. First, it finds the Cover Page and Consolidated Statement of Operations. Then—and this was my biggest breakthrough—I added **Income-Statement Revenue Anchoring**. It deterministically grabs the filing’s own consolidated top-line revenue numbers off the Income Statement and boosts post-IS footnote pages that echo at least two of those numbers next to U.S./International signals, while penalizing Tables of Contents, Risk Factors, Income Tax footnotes (`Domestic vs. Foreign pre-tax income`), Long-Lived Assets tables, and Marketable Securities tables (`U.S. Treasury` and `U.S. Agency` rows). There are zero company names and zero note numbers anywhere in the code—it works purely off ASC 280 financial structure.
3. **Stage 1b — `parse_tables_targeted`**: Running `pdfplumber` across a full 180-page PDF takes 15 to 30 seconds and would blow my entire 10-second SLA by itself. Instead, I run `pdfplumber.extract_tables()` **only on the top 3 located geographic pages**, appending structured markdown tables to the fast `pypdfium2` text. That costs just **0.94 seconds mean** (1.20s p95) while preserving strict column boundaries.
4. **Stage 3 — `extract`**: One Gemini structured-output call (`temperature=0`, `MINIMAL` thinking, strict Pydantic schema) averaging **3.56 seconds** (7.38s p95). Crucially, I ask the LLM for raw printed values, explicit foreign row components, unit scales, and the exact PDF page number—never mental arithmetic.
5. **Stages 4 & 5 — `normalize_and_verify`**: Pure Python taking **under 1 millisecond**. It scales units to `USD_M` (including mixed units like 3M’s billions sentence below a millions table), sums `non_us_components` deterministically, computes residual `Total − U.S.` when a filing only states Worldwide and U.S. revenue (as in 3M and Nike), enforces my bundled-region guard and cover-page `FY{YYYY}` rule, computes `non_us_revenue_share_pct`, reconciles overlapping filings, and computes a **label-free quality score** with zero ground truth.

---

## Part 3: Iterative Error Analysis & Failure Taxonomy `[7:30 – 12:00]`
*(Screen: `docs/figures/iteration_taxonomy.png`)*

Now let me show you how the system actually improved across iterations. I tracked a structured failure taxonomy across every run, attributing every single error to the **first stage that failed** and scoring wrong-period-column errors as their own explicit category.

- I started with **Iteration 0 (`iter0_baseline`)**: a naive keyword locator, a simple baseline prompt, raw `pypdfium2` text without `pdfplumber`, and `gemini-3.1-flash-lite`.
  - It ran fast—3.92 seconds p95—but got only **52.8% accuracy (57 out of 108 records)**, with **51 errors**.
  - First-stage attribution made the diagnosis crystal clear: **45 of those 51 errors were `locate_miss`** (locate recall was only **36.4%**, 4 out of 11). Whenever the locator *did* surface the right page, `Extract|Locate` was already **90.0%**. For example, on **Walmart FY2025**, Risk Factors on page 37 mentioned `'United States'` and `'international'` so often that it outranked the actual geographic table on page 123.
  - The other 6 errors were on **ExxonMobil page 187**. Right underneath the `United States / Non-U.S. / Total` table, Exxon lists *'Significant non-U.S. revenue sources include: Canada, UK, Singapore, France.'* The baseline prompt summed those 4 subset countries (\$79,793M) instead of using the explicit `Non-U.S.` total (\$200,590M), and that error carried straight into the derived share—dropping it from 59.13% down to 36.53%.

- In **Iteration 1 (`iter1_structural_v1`)**, I replaced naive keywords with structural Item-8 scoring, tax and asset distractor penalties, and targeted `pdfplumber` tables.
  - End-to-end accuracy jumped from **52.8% to 80.6% (87 out of 108)**, locate recall jumped from **36.4% to 90.9% (10 out of 11)**, and total errors fell from 51 to **21**.
  - Looking closely at those remaining 21 errors gave me three exact engineering insights:
    1. **9 `locate_miss` errors on Johnson & Johnson**: Note 17 spans pages 92 through 98. Pages 92 to 96 list over 30 individual drugs, each with `U.S.` and `International` rows. Those 5 product pages maxed out my row-count score and pushed the actual **Worldwide summary on pages 97 and 98** out of the top 4.
    2. **3 `other_value_error` plus 3 derived propagation errors on 3M FY2023 page 87**: 3M’s table shows `Americas`, `Asia Pacific`, and `EMEA` summing to Worldwide (\$32,681M), with U.S. (\$15.1B) in the footnote sentence below. The v1 prompt put `Americas + APAC + EMEA` into `non_us_components`, double-counting U.S. inside Americas and inflating Non-U.S. share from 53.80% to 68.40%.
    3. **3 `incomplete_foreign_sum` plus 3 derived errors on ExxonMobil page 187**: the same 4-country subset trap.

- That drove **Iteration 2 (`cfg_a_fast_lite`)**, where I made three generalizable improvements:
  1. I added **Income-Statement Revenue Anchoring** and marketable-securities suppression (`structural_v2`). Because J&J pages 97–98 echo consolidated revenue `88,821` (and Visa page 116 echoes `35,926`, beating Note 14 assets on page 139), locate recall hit **100.0% Top-1 (11 out of 11)**.
  2. I upgraded the prompt (`v2_refined`) with explicit Case A, B, and C rules for `non_us_revenue`: take an explicit `Non-U.S.` total and ignore `'Significant non-U.S. countries'` subsets; sum foreign rows when no subtotal exists; and leave `non_us_components` empty for deterministic `Total − U.S.` residual computation when U.S. is disclosed inside Americas.
  3. When I audited consolidated accuracy, I caught one last edge case: Target’s table said `'2024'` while its cover page said `'February 1, 2025'`, causing consolidated accuracy to sit at 96.9% (93/96). Moving `period_end_date → FY{YYYY}` normalization deterministically into `normalizer.py` lifted consolidated accuracy to **100.0% (96/96)**.

With those changes, **`cfg_a_fast_lite`** reached **100.0% per-filing accuracy (108/108)**, **100.0% consolidated accuracy (96/96)**, **0 wrong-period-column errors**, and **6/6 cross-filing restatements resolved**—at **8.95s p95 latency** (5.41s mean), **9,793 mean tokens**, and **\$0.0094 total cost across all 12 filings**.

---

## Part 4: Trade-Offs, Quality Signal, Abstention & What Didn't Help `[12:00 – 16:30]`
*(Screen: `docs/figures/tradeoff_plot.png`, then `docs/figures/abstention_curve.png`)*

To make sure I picked the right operating point—not just the first thing that worked—I benchmarked **7 configurations** across models, retrieval strategies, table parsing, verification passes, and thinking budgets.

Looking at the trade-off plot, my chosen operating point—**`cfg_a_fast_lite`**, the green star—sits comfortably inside both budgets (8.95s p95 vs. 10.0s SLA, 9,793 mean tokens vs. 12k budget) and **Pareto-dominates** every heavier option:

- I ran an ablation **dropping `pdfplumber` completely (`cfg_a_lean_lite`, the orange dot)**. It ran faster—**6.40s p95** and **8,370 mean tokens**—but accuracy dropped from **100.0% down to 86.1% (93/108)**. Without table structure, Exxon page 187 slipped back into the subset-sum trap, and 3M FY2024 page 91 double-scaled `$10.8B` into `10,800,000M`. That proved targeted `pdfplumber` on the top 3 geographic pages is well worth its 0.94 seconds.
- I tested **upgrading the model to `gemini-3.5-flash-lite` (`cfg_b_balanced_flash`, the blue dot)**. Interestingly, newer performed worse here: p95 latency spiked to **17.56s** due to higher tail variance and transient 503 retries, cost rose 74%, and accuracy dipped to **98.2% (106/108)** because `3.5-flash-lite` got over-eager on Target page 70 and extracted Consolidated Net Sales as `us_revenue` despite Note 25 being purely qualitative.

I also want to call out **two changes I tested that did NOT help, and why**:

1. **First, adding a 2nd LLM Auditor verification pass (`cfg_c_verified_flash`, purple dot).** It increased mean tokens by **57%** (to 17,553), raised cost by **35%**, and violated my latency budget at **14.60s p95**—yet produced **zero accuracy improvement** (stuck at 98.2%, failing on the exact same two Target rows). The reason is **correlated self-confirmation bias**: when the same model family decides on pass 1 that *'virtually all'* means `us_revenue = Total Net Sales`, it approves its own reasoning on pass 2.
2. **Second, adding an LLM page reranker, widening context to Top-8 pages, and turning on `MEDIUM` thinking tokens (`exp_llm_rerank_wide`, red dot).** That doubled mean tokens (**+108%**, to 20,341), increased cost **+150%**, and pushed p95 latency to **13.94s**—again for **zero accuracy gain** over `cfg_a_fast_lite`. Once deterministic IS-revenue-anchored retrieval already puts the exact page at Rank #1 on 11 of 11 filings, extra routing hops, irrelevant distractor pages, and reasoning tokens only burn latency and tokens.

*(Switch to `docs/figures/abstention_curve.png`)*

Now, on an unseen filing with no ground truth, how do I know whether an extraction is trustworthy?

In Stage 5, I compute a **label-free quality signal (`quality_score`)** from five zero-ground-truth mathematical checks:
1. Table additivity (`us_revenue + non_us_revenue` vs. the geographic table’s `Total` row within 1%).
2. Income Statement reconciliation (`us + non_us` vs. Consolidated Revenue within 3%).
3. Verbatim grounding (do the raw extracted numbers literally appear on the cited PDF page?).
4. Left-to-right column order alignment relative to the year header row.
5. Cross-period scale plausibility (catching 1000× unit bugs).

Across every run that made errors, this label-free signal strongly predicted actual correctness:
- On **`iter1_structural_v1`**, it achieved **AUROC = 0.840** (`r = 0.482`).
- On **`cfg_a_lean_lite`**, it achieved **AUROC = 0.974** (`r = 0.831`)—records with `Q ≥ 0.85` were **100.0% accurate (81 out of 81)** while `Q < 0.85` fell to **44.4% (12 out of 27)**, instantly catching both the `MMM` unit bug (`Q = 0.50`) and the `XOM` subset bug (`Q = 0.45`).
- On **`cfg_b_balanced_flash`**, it achieved **AUROC = 0.967**, scoring Target’s two false positives at `0.893` versus `1.000` for every valid record.

Because a wrong number is scored worse than `'not found'`, I evaluated abstention under a risk-adjusted utility (`+1` correct, `0` abstain, `-2` wrong). As the curve shows, abstaining on low-confidence outputs smoothly raises selective accuracy and utility—on `cfg_a_lean_lite`, abstaining at `τ = 0.85` lifts accuracy from **86.1% to 93.1%** (utility `0.583 → 0.639`), and on `cfg_b`, abstaining at `τ = 0.95` lifts accuracy from **98.2% to 100.0%** at 98.2% coverage (utility `0.944 → 0.982`). And on the derived field, because the formula runs deterministically in Python, **zero errors** ever originated in the derived calculation itself—every single derived error propagated 1-to-1 from an upstream direct input.

---

## Part 5: Live Dashboard Demo & Transition to Live Test `[16:30 – 20:00]`
*(Screen: `dashboard/index.html`, then terminal)*

Let me wrap up with a quick tour of the interactive dashboard I built from the pipeline’s real outputs.

- Up top are the live KPIs for `cfg_a_fast_lite`: **100.0% accuracy (108/108)**, **100.0% locate recall (11/11)**, **8.95s p95 latency**, **9,793 mean tokens**, **\$0.0094 total spend**, and **6/6 cross-filing restatements resolved**.
- *(Click **Extracted Values Across Companies**)* Here are all 10 companies across all fiscal periods. If I check **'Show Cross-Filing Disagreements Only'**, you immediately see 3M’s FY2023 and FY2022 rows badged as **Restated**, showing the canonical post-Solventum figure alongside the superseded FY2023 10-K value (`10,600` vs. prior `15,100`). And filtering to **Target Corporation** shows clean `not_found` badges for `FY2025`, `FY2024`, and `FY2023`.
- *(Click **Iterations & Trade-offs**)* Shows the full 7-configuration comparison across accuracy, per-stage recall, latency, tokens, and cost.
- *(Click **Failure Taxonomy & Error Audit**)* Lets me inspect exact error categories, first-stage attribution, and `(filing, page)` examples across iterations.
- *(Click **Abstention & Quality Signal**)* Shows the label-free quality AUROC and exact threshold sweep.

*(Switch to terminal)*

Finally, the whole system runs with one command on any unseen directory of PDFs:
```bash
PYTHONPATH=src .venv/bin/python -m tenk_extractor.cli --input-dir <PDF_DIR> --output-dir outputs/live_test
```

That’s my walkthrough. I’m happy to answer any questions about my design decisions, or jump straight into running on your unseen filings and making live modifications.
