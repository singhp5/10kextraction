# Field Specification: 10-K Entity-Wide Geographic Revenue Extraction

This specification defines three numerical fields extracted from USD-denominated SEC Form 10-K filings so any two analysts—or an automated system and a human auditor—record the identical value for every `(company, field, fiscal_period)`.

## 1. Target Fields, Units, Scale & Sign Conventions

| Field Key | Type | Definition | Unit & Scale | Precision & Sign |
| :--- | :--- | :--- | :--- | :--- |
| `us_revenue` | Direct (Note/Table) | Consolidated external revenue attributed to the **United States** in Item 8 ASC 280 entity-wide geographic disclosures. | USD Millions (`USD_M`) | Positive; 2 decimal places (exact when reported in millions). |
| `non_us_revenue` | Direct (Note/Table) | Consolidated external revenue attributed to **all countries outside the United States** in the same Item 8 geographic disclosure. | USD Millions (`USD_M`) | Positive; 2 decimal places. |
| `non_us_revenue_share_pct` | Derived | Non-U.S. share of total geographic revenue: `non_us_revenue / (us_revenue + non_us_revenue) * 100`. | Percentage (`0–100` scale) | `0.00`–`100.00`; 2 decimal places. |

**Unit normalization:** Convert all figures to USD millions (`$ in thousands` ÷ 1,000; `$ in billions` × 1,000; exact `$` ÷ 1,000,000). When a filing mixes units within the same footnote (e.g., table in millions, accompanying U.S. sentence in billions), convert each figure to `USD_M` before any arithmetic.

## 2. Fiscal Period Identification, Deduplication & Multi-Filing Reconciliation

1. **Canonical Period Key (`FY{YYYY}`):** Label every fiscal period as `FY{YYYY}`, where `{YYYY}` is the **calendar year of the fiscal period-end date** stated on the 10-K Cover Page / Consolidated Statements of Operations—with a **Jan 1–7 rollback rule** (a 52/53-week December fiscal year ending Jan 1–7 maps to `YYYY − 1`, e.g., J&J period ended Jan 1, 2023 → `FY2022`). Comparative prior columns step back by one year (`FY{YYYY-1}`, `FY{YYYY-2}`). This guarantees cross-company consistency across calendar-year (`Dec 31`), non-December (`May 31`, `Jun 30`, `Sep 30`), 52/53-week, and retail-shift calendars (e.g., Walmart ended Jan 31, 2025, NVIDIA ended Jan 26, 2025, and Target ended Feb 1, 2025 all align as `FY2025`, even though Target labels its column "2024").
2. **All Presented Periods & Within-Filing Deduplication:** Extract every fiscal period presented in the filing's financial statements/geographic disclosure (typically 3 years). If geographic revenue appears in multiple tables within one 10-K (e.g., Item 7 MD&A showing 2 years and Item 8 Note showing 3 years), take the **Item 8 footnote** and output exactly one value per `(company, field, fiscal_period)`.
3. **Cross-Filing Disagreement (Latest-Filing / As-Restated Rule):** When the same `(company, field, fiscal_period)` appears in both a prior-year 10-K and a newer 10-K with different numbers (due to discontinued operations, spin-offs, restatements, or reclassifications—e.g., 3M's 2024 Solventum spin-off), the value in the **filing with the latest SEC `filing_date`** is canonical for consolidated company-level reporting. Per-filing evaluations score each PDF against what that filing itself reports.

## 3. Disambiguation Rules (Multiple Candidates & Edge Cases)

1. **Source Priority & Distractor Exclusion:** Use Item 8 *Entity-Wide Geographic Information* (ASC 280-10-50-41, inside the *Segment Information* or *Revenue* note). Extract **consolidated external revenue** (*Net sales*, *Total revenues*, *Sales and other operating revenue*). Never extract adjacent *Long-lived assets*, *Property, plant and equipment*, or *Income before income taxes (Domestic/Foreign)* tables, nor rounded narrative percentages when an exact dollar table exists.
2. **Strict U.S. Standalone vs. Multi-Country Segments:** `us_revenue` must reflect **United States standalone** revenue (*"United States"*, *"U.S."*, or *"Domestic"* when defined as U.S.). Never substitute multi-country segments (*"Americas"*, *"North America"*, *"U.S. and Canada"*) or partial domestic segments (*"Walmart U.S."* excluding Sam's Club U.S.). If only bundled multi-country regions are disclosed without a U.S. breakout, output `not_found`.
3. **Determining `non_us_revenue`:** (a) If an explicit *"International"*, *"Non-U.S."*, *"Outside the United States"*, or *"Other countries"* total row covers all foreign revenue, take that exact figure—ignoring any *"Significant non-U.S. countries include..."* subset breakdown below it. (b) If individual foreign countries/regions are listed without an International subtotal, sum all non-U.S. rows. (c) If the geographic note discloses Consolidated/Worldwide total revenue alongside standalone U.S. revenue (e.g., in the accompanying text sentence) without a separate Non-U.S. line, compute `non_us_revenue = Total Consolidated Revenue − us_revenue`.

## 4. Missing / Legitimately Not Reported Convention

When a field is legitimately omitted (e.g., a purely domestic registrant stating *"virtually all revenues are generated in the United States"* with no geographic disaggregation, or bundled multi-country regions without a U.S. breakout), output `value: null`, `status: "not_found"`, `source_page: null`, and a calibrated `confidence` score in `[0.0, 1.0]`. If either direct field is `not_found` (or `us_revenue + non_us_revenue <= 0`), `non_us_revenue_share_pct` MUST also be `not_found` (`value: null`), never `0.0`.
