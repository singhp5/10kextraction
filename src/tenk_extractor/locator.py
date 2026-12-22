"""Stage 2: Generalizable page locator for Fiscal Calendar (Cover + IS) and Geographic Revenue Notes.

Zero company-specific hardcoding. Relies purely on ASC 280 financial reporting structure,
tabular density, geographic-revenue phrase co-occurrence, and distractor suppression.
"""

from __future__ import annotations

import re
from typing import Optional

from .llm_client import InstrumentedGeminiClient
from .parser import ParsedPage
from .schemas import LLMCallLog, LocatorStrategy, PageCandidate, PageRerankSelection

RE_FIN_NUM = re.compile(r"\b\d{1,3}(?:,\d{3})+(?:\.\d+)?\b|\$\s*\d+(?:,\d{3})*(?:\.\d+)?")
RE_YEAR = re.compile(r"\b20[12]\d\b")
RE_TOC_DOTTED = re.compile(r"\.{4,}")

IS_HEADING_PATTERNS = [
    r"consolidated statements? of (?:operations|income|earnings)",
    r"statements? of consolidated (?:operations|income|earnings)",
    r"consolidated income statements?",
]

GEO_HEADING_PATTERNS = [
    r"geographic\s+(?:information|data|areas|disclosures?|revenues?|net sales|breakdown|disaggregation)",
    r"(?:net sales|revenues?|sales)\s+by\s+(?:geographic|country|region|geography)",
    r"entity[- ]wide\s+(?:information|disclosures?)",
    r"disaggregation\s+of\s+(?:revenue|net sales)",
    r"international\s+operations",
]

GEO_ROW_PATTERNS = [
    r"\bunited\s+states\b",
    r"\bu\.s\.(?:\s|$|,)",
    r"\binternational\b",
    r"\boutside\s+(?:the\s+)?(?:united\s+states|u\.s\.)\b",
    r"\bother\s+(?:countries|international|foreign)\b",
    r"\bnon[- ]u\.s\.\b",
    r"\bforeign\s+(?:countries|operations|revenues?|sales)\b",
]

# Financial-instrument / securities rows that mention "U.S." but are NOT geographic revenue
SECURITIES_ROW_RE = re.compile(
    r"\bu\.s\.\s+(?:treasury|agency|government|sovereign|federal|municipal|litigation|dollar)",
    re.IGNORECASE,
)

TAX_DISTRACTOR_PATTERNS = [
    r"income\s+before\s+(?:provision\s+for\s+)?income\s+taxes",
    r"provision\s+for\s+income\s+taxes",
    r"components\s+of\s+(?:earnings|income)\s+before\s+income\s+taxes",
    r"deferred\s+(?:income\s+)?tax(?:es)?",
    r"effective\s+(?:income\s+)?tax\s+rate",
    r"undistributed\s+earnings\s+of\s+foreign",
]

ASSET_ONLY_PATTERNS = [
    r"long[- ]lived\s+assets",
    r"property,\s+plant\s+and\s+equipment",
    r"identifiable\s+assets",
]

SECURITIES_PAGE_PATTERNS = [
    r"amortized\s+cost",
    r"gross\s+unrealized",
    r"fair\s+value\s+hierarchy",
    r"available[- ]for[- ]sale",
    r"marketable\s+securities",
]


def _is_toc_page(text_lower: str) -> bool:
    item_hits = sum(
        1
        for k in ("item 1.", "item 1a", "item 7.", "item 7a", "item 8.", "item 9.")
        if k in text_lower
    )
    if item_hits >= 4:
        return True
    if "table of contents" in text_lower and len(RE_TOC_DOTTED.findall(text_lower)) >= 3:
        return True
    return False


def _numeric_table_lines(text: str) -> list[str]:
    rows = []
    for ln in text.splitlines():
        if len(RE_FIN_NUM.findall(ln)) >= 2:
            rows.append(ln)
    return rows


def locate_cover_and_income_statement(pages: list[ParsedPage]) -> tuple[list[int], list[int]]:
    """Locate Cover Page(s) and Consolidated Statement of Operations page(s)."""
    n = len(pages)
    if n == 0:
        return [], []

    cover_pages = [1]
    if n >= 2 and len(pages[0].text) < 2500:
        cover_pages.append(2)

    is_scores: list[tuple[float, int]] = []
    for p in pages:
        if p.page_num <= 2:
            continue
        tl = p.text.lower()
        if _is_toc_page(tl):
            continue
        score = 0.0
        has_heading = any(re.search(pat, tl) for pat in IS_HEADING_PATTERNS)
        if has_heading:
            score += 12.0
        for term, w in [
            ("net income", 3.0),
            ("operating income", 2.5),
            ("gross margin", 1.5),
            ("gross profit", 1.5),
            ("total revenues", 3.0),
            ("total net sales", 3.0),
            ("net sales", 2.0),
            ("diluted", 2.0),
            ("basic", 1.0),
            ("per share", 2.0),
            ("year ended", 3.0),
            ("years ended", 3.0),
            ("fiscal years ended", 3.0),
        ]:
            if term in tl:
                score += w
        num_lines = _numeric_table_lines(p.text)
        years = set(RE_YEAR.findall(p.text))
        if len(num_lines) >= 6 and len(years) >= 2:
            score += min(len(num_lines), 20) * 0.4
        else:
            score -= 8.0
        if "consolidated statements of cash flows" in tl or "operating activities" in tl:
            score -= 8.0
        if "consolidated balance sheets" in tl or "total current assets" in tl:
            score -= 8.0
        if "consolidated statements of comprehensive" in tl and not has_heading:
            score -= 5.0
        if len(p.text) > 5500 and not has_heading:
            score -= 4.0

        if score > 8.0:
            is_scores.append((score, p.page_num))

    is_scores.sort(key=lambda x: (-x[0], x[1]))
    is_pages = [pnum for _, pnum in is_scores[:2]]
    return cover_pages, is_pages


def _score_pages_naive_keyword(pages: list[ParsedPage]) -> list[PageCandidate]:
    """Iteration 0 baseline: naive keyword frequency without structural or distractor filtering."""
    keywords = [
        ("geographic", 3.0),
        ("united states", 2.5),
        ("u.s.", 1.5),
        ("international", 2.0),
        ("outside the united states", 3.0),
        ("other countries", 2.5),
        ("net sales", 1.5),
        ("revenue", 1.0),
    ]
    cands: list[PageCandidate] = []
    for p in pages:
        tl = p.text.lower()
        score = 0.0
        signals = []
        for kw, w in keywords:
            cnt = tl.count(kw)
            if cnt > 0:
                score += min(cnt, 5) * w
                signals.append(f"{kw}:{cnt}")
        if score > 0:
            cands.append(PageCandidate(page_num=p.page_num, score=round(score, 2), signals=signals))
    cands.sort(key=lambda c: (-c.score, c.page_num))
    return cands


def extract_is_revenue_anchors(pages: list[ParsedPage], is_pages: Optional[list[int]]) -> set[str]:
    """Deterministically extract consolidated top-line revenue tokens from the Income Statement.

    Used by structural_v2 to anchor entity-wide geographic revenue tables against product-level
    breakdowns, long-lived asset tables, and tax footnotes — zero company hardcoding.
    """
    anchors: set[str] = set()
    if not is_pages:
        return anchors

    rev_line_re = re.compile(
        r"(?:total\s+(?:net\s+sales|revenues?|revenue)|"
        r"^\s*(?:net\s+sales|net\s+revenue|revenues?|sales\s+to\s+customers|sales\s+and\s+other\s+operating\s+revenue)\b)",
        re.IGNORECASE,
    )
    for pnum in is_pages[:1]:
        if not (1 <= pnum <= len(pages)):
            continue
        lines = pages[pnum - 1].text.splitlines()
        for idx, ln in enumerate(lines):
            if rev_line_re.search(ln):
                # Check current line and next line (handles wrapped label -> numbers lines like XOM)
                window = ln + " " + (lines[idx + 1] if idx + 1 < len(lines) else "")
                nums = re.findall(r"\b\d{1,3}(?:,\d{3})+\b", window)
                if len(nums) >= 2:
                    anchors.update(nums[:3])
    return anchors


def _score_pages_structural(
    pages: list[ParsedPage],
    is_start_page: Optional[int] = None,
    *,
    v2_enhancements: bool = True,
    is_revenue_anchors: Optional[set[str]] = None,
) -> list[PageCandidate]:
    """Structural financial-note locator.

    v1: Item-8 position + numeric geo rows + tax/asset suppression.
    v2: Adds securities-table suppression ('U.S. Treasury/Agency'), caps repetitive
        product-line row inflation, and boosts entity-wide consolidated/worldwide summary tables
        and narrative U.S. revenue sentences paired with Worldwide revenue tables.
    """
    n = len(pages)
    cands: list[PageCandidate] = []

    for p in pages:
        tl = p.text.lower()
        if p.page_num <= 2 or _is_toc_page(tl):
            continue

        score = 0.0
        signals: list[str] = []

        # 1. Geographic heading signal
        heading_hits = [pat for pat in GEO_HEADING_PATTERNS if re.search(pat, tl)]
        if heading_hits:
            score += 9.0 + min(len(heading_hits) - 1, 2) * 3.0
            signals.append(f"geo_heading:{len(heading_hits)}")

        # 2. Numeric table rows + geographic row co-occurrence
        lines = p.text.splitlines()
        num_lines = _numeric_table_lines(p.text)
        geo_num_rows = 0
        us_num_rows = 0
        intl_num_rows = 0

        for idx, ln in enumerate(lines):
            ln_l = ln.lower()
            # In v2, ignore U.S. Treasury / Agency / Government securities rows!
            if v2_enhancements and SECURITIES_ROW_RE.search(ln_l):
                continue
            window = ln_l + " " + (lines[idx + 1].lower() if idx + 1 < len(lines) else "")
            has_nums = len(RE_FIN_NUM.findall(window)) >= 2
            if not has_nums:
                continue
            if re.search(r"\bunited\s+states\b|\bu\.s\.(?:\s|$|,)", ln_l):
                us_num_rows += 1
                geo_num_rows += 1
            elif any(re.search(pat, ln_l) for pat in GEO_ROW_PATTERNS[2:]):
                intl_num_rows += 1
                geo_num_rows += 1
            elif re.search(
                r"\b(?:china|europe|japan|taiwan|singapore|canada|mexico|asia|emea|latin america|rest of world|americas)\b",
                ln_l,
            ):
                geo_num_rows += 1

        if v2_enhancements:
            # Cap repeated row counts so multi-page product breakdowns don't drown out entity-wide summary tables
            if us_num_rows > 0:
                score += 8.0 + min(us_num_rows - 1, 1) * 1.0
                signals.append(f"us_num_rows:{us_num_rows}")
            if intl_num_rows > 0:
                score += 6.5 + min(intl_num_rows - 1, 1) * 1.0
                signals.append(f"intl_num_rows:{intl_num_rows}")
            if geo_num_rows >= 2:
                score += min(geo_num_rows, 5) * 1.0
                signals.append(f"geo_num_rows:{geo_num_rows}")
        else:
            if us_num_rows > 0:
                score += 8.0 + min(us_num_rows - 1, 3) * 1.5
                signals.append(f"us_num_rows:{us_num_rows}")
            if intl_num_rows > 0:
                score += 6.0 + min(intl_num_rows - 1, 3) * 1.5
                signals.append(f"intl_num_rows:{intl_num_rows}")
            if geo_num_rows >= 2:
                score += min(geo_num_rows, 8) * 1.2
                signals.append(f"geo_num_rows:{geo_num_rows}")

        # 3. Revenue vocabulary signal
        rev_hits = sum(
            1
            for term in (
                "net sales",
                "total net sales",
                "revenues",
                "total revenue",
                "total revenues",
                "net revenue",
                "sales to customers",
                "sales and other operating revenue",
                "external customers",
                "attributed to",
                "revenues by geography",
                "geographic",
            )
            if term in tl
        )
        if rev_hits > 0:
            score += min(rev_hits, 6) * 2.0
            signals.append(f"rev_terms:{rev_hits}")

        if v2_enhancements:
            # 3b. Income-Statement Revenue Anchor boost: pages echoing consolidated total revenue
            # alongside U.S./International signals are almost certainly entity-wide revenue summaries
            # (separates Worldwide summary pages from product-detail, asset, and tax tables!)
            if is_revenue_anchors:
                anchor_hits = sum(1 for a in is_revenue_anchors if a in p.text)
                if anchor_hits >= 2 and (us_num_rows > 0 or intl_num_rows > 0 or "united states" in tl or "u.s." in tl):
                    score += 14.0
                    signals.append(f"is_rev_anchor:{anchor_hits}:+14")
                elif anchor_hits == 1 and (us_num_rows > 0 or intl_num_rows > 0):
                    score += 6.0
                    signals.append("is_rev_anchor:1:+6")

            # 3c. Narrative U.S. revenue disclosure boost (e.g., "United States net sales ... $10.8 billion" / "Revenues derived in the United States were $21,551")
            if re.search(
                r"(?:united states\s+(?:net\s+sales|revenues?)|revenues?\s+(?:derived\s+in|attributed\s+to|in)\s+the\s+united\s+states)[^.\n]{0,80}\$\s*\d",
                tl,
            ):
                score += 10.0
                signals.append("us_narrative_rev:+10")

        # 4. Position signal: Item 8 footnotes appear AFTER Consolidated Income Statement
        if is_start_page is not None:
            if p.page_num > is_start_page:
                score += 5.0
                signals.append("post_is_note")
            elif p.page_num < is_start_page:
                score -= 3.5
                signals.append("pre_is_penalty")
        else:
            if p.page_num > int(n * 0.45):
                score += 2.5
                signals.append("back_half")

        # 5. Distractor suppression
        tax_hits = sum(1 for pat in TAX_DISTRACTOR_PATTERNS if re.search(pat, tl))
        if tax_hits >= 2 and not heading_hits:
            score -= 14.0
            signals.append("tax_distractor:-14")
        elif tax_hits == 1 and "income taxes" in tl and "net sales" not in tl and "external customers" not in tl:
            score -= 9.0
            signals.append("tax_penalty:-9")

        if v2_enhancements:
            sec_hits = sum(1 for pat in SECURITIES_PAGE_PATTERNS if re.search(pat, tl))
            if sec_hits >= 2 and not heading_hits:
                score -= 14.0
                signals.append("securities_distractor:-14")

        asset_hits = sum(1 for pat in ASSET_ONLY_PATTERNS if re.search(pat, tl))
        has_rev_table = any(
            w in tl
            for w in ("net sales", "total revenue", "total revenues", "sales to customers", "sales and other operating revenue", "revenues derived in the united states")
        )
        if asset_hits >= 1 and not has_rev_table:
            score -= 8.0
            signals.append("asset_only_penalty:-8")

        if "risk factors" in tl and len(num_lines) < 3:
            score -= 10.0
            signals.append("risk_factors:-10")
        if len(num_lines) == 0 and not heading_hits:
            score -= 6.0
        if "signatures" in tl and "pursuant to the requirements" in tl:
            score -= 12.0

        if score > 2.0:
            cands.append(
                PageCandidate(page_num=p.page_num, score=round(score, 2), signals=signals)
            )

    cands.sort(key=lambda c: (-c.score, c.page_num))
    return cands


def _expand_neighbors(
    selected: list[PageCandidate], pages: list[ParsedPage], max_total: int
) -> list[PageCandidate]:
    if not selected:
        return selected
    n = len(pages)
    seen = {c.page_num for c in selected}
    result = list(selected)

    for cand in selected[:2]:
        if len(result) >= max_total:
            break
        nxt = cand.page_num + 1
        if nxt <= n and nxt not in seen:
            nxt_text = pages[nxt - 1].text
            nxt_l = nxt_text.lower()
            if len(_numeric_table_lines(nxt_text)) >= 2 and any(
                k in nxt_l
                for k in (
                    "united states",
                    "u.s.",
                    "international",
                    "other countries",
                    "total",
                    "geographic",
                    "outside",
                )
            ):
                result.append(
                    PageCandidate(
                        page_num=nxt,
                        score=round(cand.score - 0.5, 2),
                        signals=[f"neighbor_of_p{cand.page_num}"],
                    )
                )
                seen.add(nxt)
    return result


def locate_geographic_pages(
    pages: list[ParsedPage],
    *,
    strategy: LocatorStrategy = "structural_v2",
    top_k: int = 4,
    expand_neighbor_page: bool = True,
    is_pages: Optional[list[int]] = None,
    llm_client: Optional[InstrumentedGeminiClient] = None,
    rerank_model: str = "gemini-2.5-flash-lite",
) -> tuple[list[PageCandidate], list[LLMCallLog]]:
    """Run Stage 2 geographic page retrieval under the requested strategy."""
    llm_logs: list[LLMCallLog] = []
    is_start = min(is_pages) if is_pages else None

    if strategy == "naive_keyword":
        ranked = _score_pages_naive_keyword(pages)
        return ranked[:top_k], llm_logs

    if strategy == "structural_v1":
        ranked = _score_pages_structural(pages, is_start_page=is_start, v2_enhancements=False)
        chosen = ranked[:top_k]
        if expand_neighbor_page:
            chosen = _expand_neighbors(chosen, pages, max_total=top_k + 1)
        return chosen, llm_logs

    is_rev_anchors = extract_is_revenue_anchors(pages, is_pages)
    ranked = _score_pages_structural(
        pages,
        is_start_page=is_start,
        v2_enhancements=True,
        is_revenue_anchors=is_rev_anchors,
    )

    if strategy == "llm_rerank" and llm_client is not None and len(ranked) > top_k:
        pool = ranked[:12]
        snippets = []
        for cand in pool:
            p_text = pages[cand.page_num - 1].text
            geo_lines = [
                ln.strip()
                for ln in p_text.splitlines()
                if any(
                    k in ln.lower()
                    for k in (
                        "geographic",
                        "united states",
                        "u.s.",
                        "international",
                        "other countries",
                        "net sales",
                        "revenue",
                        "worldwide",
                        "total",
                    )
                )
            ][:10]
            preview = p_text[:320].replace("\n", " ")
            snippets.append(
                f"[PAGE {cand.page_num}] (heuristic={cand.score}): {preview}\n  Key lines: "
                + " | ".join(geo_lines[:8])
            )

        sys_prompt = (
            "You are a financial document router. Select the 1-indexed PDF page numbers "
            "most likely to contain the Item 8 entity-wide geographic revenue disclosure "
            "(United States vs Non-U.S./International consolidated revenue). Ignore income tax tables, "
            "long-lived asset tables, marketable securities tables, product-only breakdowns, and TOC."
        )
        user_prompt = (
            f"Select up to {top_k} page numbers from these candidates:\n\n"
            + "\n\n".join(snippets)
        )
        selection, log = llm_client.generate_structured(
            stage="locate_rerank",
            model=rerank_model,
            system_instruction=sys_prompt,
            user_prompt=user_prompt,
            response_schema=PageRerankSelection,
            thinking_budget=0,
        )
        llm_logs.append(log)

        cand_by_page = {c.page_num: c for c in pool}
        chosen = []
        for pnum in selection.selected_pages[:top_k]:
            if pnum in cand_by_page:
                c = cand_by_page[pnum]
                chosen.append(
                    PageCandidate(
                        page_num=c.page_num,
                        score=c.score,
                        signals=c.signals + ["llm_reranked"],
                    )
                )
        seen = {c.page_num for c in chosen}
        for c in pool:
            if len(chosen) >= top_k:
                break
            if c.page_num not in seen:
                chosen.append(c)
                seen.add(c.page_num)
        if expand_neighbor_page:
            chosen = _expand_neighbors(chosen, pages, max_total=top_k + 1)
        return chosen, llm_logs

    chosen = ranked[:top_k]
    if expand_neighbor_page:
        chosen = _expand_neighbors(chosen, pages, max_total=top_k + 1)
    return chosen, llm_logs
