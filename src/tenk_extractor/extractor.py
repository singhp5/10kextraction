"""Stage 3: Structured LLM extraction (and optional verification pass) via Gemini."""

from __future__ import annotations

from .llm_client import InstrumentedGeminiClient
from .parser import ParsedPage
from .schemas import (
    LLMCallLog,
    PromptVersion,
    RawFilingGeoExtraction,
    VerificationJudgment,
)

SYSTEM_PROMPT_V1_BASELINE = """You are a financial analyst extracting geographic revenue from SEC Form 10-K filings.
Extract U.S. revenue and Non-U.S. (international) revenue for every fiscal year shown in the provided pages.
Return exact values as printed in the table along with the table's monetary unit scale and source page number.
If geographic revenue is not reported, set geographic_revenue_reported to false and return periods with null revenue values.
Label periods as FY{YYYY} based on the fiscal year-end date on the cover page."""

SYSTEM_PROMPT_V2_REFINED = """You are a precision SEC Form 10-K data extraction engine strictly enforcing the Field Specification for Entity-Wide Geographic Revenue (ASC 280-10-50-41).

CRITICAL RULES — FOLLOW EXACTLY:
1. STRICT U.S. STANDALONE vs. MULTI-COUNTRY SEGMENTS:
   - `us_revenue_raw` MUST be United States standalone revenue ("United States", "U.S.", "U.S. operations", or "Domestic" explicitly defined as U.S.).
   - NEVER substitute multi-country operating segments ("Americas", "North America", "U.S. and Canada") or a partial domestic segment ("Walmart U.S." without Sam's Club U.S.) when standalone U.S. revenue is disclosed.
   - Standalone U.S. revenue may appear EITHER as a row in a geographic table OR in an accompanying narrative sentence inside the Item 8 geographic note (e.g., "Americas included United States net sales to customers of $10.8 billion..." or "Revenues derived in the United States were $21,551 million...").
   - If the filing ONLY reports bundled multi-country regions without breaking out U.S. standalone, set `geographic_revenue_reported = false` and `is_bundled_region_only = true`.
   - If the registrant is 100% domestic (e.g. states "virtually all revenues are generated in the United States" with no geographic split), set `geographic_revenue_reported = false` and still list the filing's fiscal periods from the Income Statement with null revenue values.

2. NON-U.S. REVENUE (3 CASES — NEVER DOUBLE-COUNT):
   - Case A (Explicit International/Non-U.S. Total Row): If the geographic revenue table has an explicit row covering all non-U.S. revenue ("International", "Non-U.S.", "Non-U.S. operations", "Outside the United States", or "Other countries" when only U.S. + Other countries exist), put ONLY that 1 row in `non_us_components` and `non_us_revenue_raw`. IGNORE any "Significant non-U.S. revenue sources include: Canada, UK..." subset breakdown listed beneath it!
   - Case B (Disaggregated Foreign Countries/Regions): If the table lists individual foreign countries/regions (e.g. China + Other countries; Singapore + Taiwan + China + Other; Europe + Western Hemisphere excl. U.S. + Asia-Pacific/Africa) WITHOUT an explicit International total row, list EVERY non-U.S. row in `non_us_components` (never include U.S. or Total) and set `non_us_revenue_raw` to their sum.
   - Case C (Residual Derivation): If the Item 8 geographic disclosure provides Total Consolidated/Worldwide Revenue AND standalone U.S. revenue (e.g. in a sentence below the table) without listing a separate Non-U.S. figure, leave `non_us_components` empty and `non_us_revenue_raw = null`, while populating `us_revenue_raw`, `us_revenue_unit`, `table_total_revenue_raw`, and `consolidated_is_revenue_raw` — the normalizer will compute `Total - U.S.` deterministically!

3. REVENUE vs. DISTRACTOR TABLES:
   - Extract ONLY consolidated external REVENUE (Net sales, Total revenues, Sales and other operating revenue).
   - IGNORE adjacent "Long-lived assets", "Property, plant and equipment", "Accounts receivable", "Inventories", or "Income before income taxes (Domestic vs. Foreign)" tables.
   - IGNORE rounded prose percentages (e.g., "approximately 41%") if an exact dollar geographic revenue table exists in the provided pages.
   - Always use Consolidated / Worldwide entity-wide totals, NEVER a single product line or single operating segment subtotal.

4. CANONICAL PERIOD LABELING (`FY{YYYY}`) & COLUMN ALIGNMENT:
   - Determine the latest fiscal year from the Cover Page ("For the fiscal year ended <DATE>"): take the calendar year of that period-end date, rolling back Jan 1–7 to YYYY-1 (e.g., Dec 29, 2024 -> FY2024; Jan 26, 2025 -> FY2025; Jan 31, 2025 -> FY2025; Feb 1, 2025 -> FY2025 even if the table header says "2024"!).
   - Prior comparative columns step back 1 year each (e.g., FY2025, FY2024, FY2023).
   - Verify left-to-right column order carefully so every number matches its exact fiscal period column.
   - Always populate `consolidated_is_revenue_raw` and `consolidated_is_unit` from the Consolidated Statement of Operations page.

5. MIXED UNITS & SOURCE PAGE:
   - Check unit scale carefully ("in millions", "in thousands", "in billions"). If a narrative sentence quotes U.S. revenue in **billions** (e.g., "$10.8 billion") beneath a table in **millions**, set `reported_unit = "millions"`, `us_revenue_raw = 10.8`, and `us_revenue_unit = "billions"`.
   - `source_page` MUST be the exact integer N from the `[PAGE N]` marker containing the geographic revenue disclosure."""


def _render_page_block(page: ParsedPage, use_formatted: bool, max_chars: int = 8500) -> str:
    content = (
        page.formatted_tables
        if (use_formatted and page.formatted_tables)
        else page.text
    )
    if len(content) > max_chars:
        content = content[:max_chars] + "\n...[TRUNCATED]..."
    return f"=== [PAGE {page.page_num}] ===\n{content}"


def build_extraction_prompt(
    pages: list[ParsedPage],
    cover_pages: list[int],
    is_pages: list[int],
    geo_pages: list[int],
    use_formatted: bool = True,
) -> str:
    """Assemble compact, cleanly segmented context with explicit [PAGE N] markers."""
    sections: list[str] = []

    cover_blocks = []
    for pnum in cover_pages:
        p = pages[pnum - 1]
        cover_blocks.append(f"=== [PAGE {p.page_num} - COVER] ===\n{p.text[:2200]}")
    if cover_blocks:
        sections.append("## FILING COVER PAGE\n" + "\n\n".join(cover_blocks))

    is_blocks = []
    for pnum in is_pages:
        if pnum in cover_pages:
            continue
        p = pages[pnum - 1]
        is_blocks.append(_render_page_block(p, use_formatted=use_formatted, max_chars=4500))
    if is_blocks:
        sections.append(
            "## CONSOLIDATED STATEMENT OF OPERATIONS (Use for fiscal calendar & consolidated total revenue)\n"
            + "\n\n".join(is_blocks)
        )

    geo_blocks = []
    for pnum in geo_pages:
        p = pages[pnum - 1]
        geo_blocks.append(_render_page_block(p, use_formatted=use_formatted, max_chars=8500))
    if geo_blocks:
        sections.append(
            "## CANDIDATE GEOGRAPHIC REVENUE FOOTNOTE PAGES\n" + "\n\n".join(geo_blocks)
        )
    else:
        sections.append(
            "## CANDIDATE GEOGRAPHIC REVENUE FOOTNOTE PAGES\n(No candidate geographic revenue tables were located in this filing.)"
        )

    return "\n\n".join(sections)


def run_extract_stage(
    *,
    llm_client: InstrumentedGeminiClient,
    pages: list[ParsedPage],
    cover_pages: list[int],
    is_pages: list[int],
    geo_pages: list[int],
    model: str,
    prompt_version: PromptVersion = "v2_refined",
    use_formatted: bool = True,
    thinking_budget: int = 0,
) -> tuple[RawFilingGeoExtraction, LLMCallLog]:
    system_prompt = (
        SYSTEM_PROMPT_V1_BASELINE
        if prompt_version == "v1_baseline"
        else SYSTEM_PROMPT_V2_REFINED
    )
    user_prompt = build_extraction_prompt(
        pages=pages,
        cover_pages=cover_pages,
        is_pages=is_pages,
        geo_pages=geo_pages,
        use_formatted=use_formatted,
    )
    return llm_client.generate_structured(
        stage="extract",
        model=model,
        system_instruction=system_prompt,
        user_prompt=user_prompt,
        response_schema=RawFilingGeoExtraction,
        thinking_budget=thinking_budget,
        temperature=0.0,
    )


def run_llm_verifier_stage(
    *,
    llm_client: InstrumentedGeminiClient,
    pages: list[ParsedPage],
    raw_extraction: RawFilingGeoExtraction,
    geo_pages: list[int],
    is_pages: list[int],
    model: str,
    use_formatted: bool = True,
    thinking_budget: int = 0,
) -> tuple[VerificationJudgment, LLMCallLog]:
    """Optional LLM verification pass checking column alignment, units, and U.S. vs region rules."""
    cited_pages = []
    if raw_extraction.source_page and 1 <= raw_extraction.source_page <= len(pages):
        cited_pages.append(raw_extraction.source_page)
    for p in geo_pages:
        if p not in cited_pages and len(cited_pages) < 3:
            cited_pages.append(p)
    for p in is_pages[:1]:
        if p not in cited_pages:
            cited_pages.append(p)

    page_blocks = [
        _render_page_block(pages[p - 1], use_formatted=use_formatted, max_chars=7000)
        for p in cited_pages
    ]

    sys_prompt = (
        "You are a strict financial auditor verifying an automated 10-K geographic revenue extraction. "
        "Check: (1) column-to-period alignment and canonical FY{YYYY} key (calendar year of cover page period-end, rolling back Jan 1-7), "
        "(2) unit scale including mixed units (e.g. billions in narrative vs millions in table), "
        "(3) U.S. standalone vs bundled region ('Americas', 'North America', 'U.S. and Canada' are NOT U.S. standalone), "
        "(4) non_us_components completeness without double-counting 'Significant non-U.S. countries include...' subsets, "
        "(5) consolidated revenue table vs product-line subtotal, long-lived assets, or income tax table. "
        "If anything is wrong, set is_valid=false and provide corrected_extraction."
    )
    user_prompt = (
        "## CANDIDATE EXTRACTION TO AUDIT\n"
        + raw_extraction.model_dump_json(indent=2)
        + "\n\n## SOURCE PAGES\n"
        + "\n\n".join(page_blocks)
    )
    return llm_client.generate_structured(
        stage="verify_llm",
        model=model,
        system_instruction=sys_prompt,
        user_prompt=user_prompt,
        response_schema=VerificationJudgment,
        thinking_budget=thinking_budget,
        temperature=0.0,
    )
