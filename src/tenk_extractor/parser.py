"""Stage 1: Fast PDF parsing with pypdfium2 + targeted pdfplumber table formatting."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import pdfplumber
import pypdfium2 as pdfium


@dataclass
class ParsedPage:
    page_num: int  # 1-indexed
    text: str
    formatted_tables: Optional[str] = None


def parse_pdf_fast(pdf_path: str | Path) -> list[ParsedPage]:
    """Extract raw text from all pages using pypdfium2 (~3-5ms per page)."""
    pages: list[ParsedPage] = []
    doc = pdfium.PdfDocument(str(pdf_path))
    try:
        n_pages = len(doc)
        for idx in range(n_pages):
            page = doc[idx]
            textpage = page.get_textpage()
            raw_text = textpage.get_text_bounded() or ""
            # Normalize CRLF -> LF while preserving line structure
            clean = raw_text.replace("\r\n", "\n").replace("\r", "\n")
            pages.append(ParsedPage(page_num=idx + 1, text=clean))
            textpage.close()
            page.close()
    finally:
        doc.close()
    return pages


def _format_table_markdown(table: list[list[Optional[str]]]) -> str:
    """Format a pdfplumber extracted table into a compact pipe-delimited markdown block."""
    cleaned_rows: list[list[str]] = []
    for row in table:
        if not row:
            continue
        cells = [" ".join((c or "").split()) for c in row]
        # Drop completely empty rows
        if not any(cells):
            continue
        cleaned_rows.append(cells)

    if len(cleaned_rows) < 2:
        return ""

    # Prune columns that are empty across every row
    max_cols = max(len(r) for r in cleaned_rows)
    padded = [r + [""] * (max_cols - len(r)) for r in cleaned_rows]
    non_empty_col_idxs = [
        j for j in range(max_cols) if any(padded[i][j] for i in range(len(padded)))
    ]
    if not non_empty_col_idxs:
        return ""

    lines = []
    for r in padded:
        vals = [r[j] for j in non_empty_col_idxs]
        lines.append("| " + " | ".join(vals) + " |")
    return "\n".join(lines)


def enrich_pages_with_layout_tables(
    pdf_path: str | Path,
    pages: list[ParsedPage],
    target_page_nums: list[int],
) -> None:
    """Run pdfplumber ONLY on the small subset of located candidate pages.

    This preserves strict column alignment on dense financial tables while avoiding
    the 15-30s latency penalty of running pdfplumber across an entire 150-page 10-K.
    """
    unique_nums = sorted(set(p for p in target_page_nums if 1 <= p <= len(pages)))
    if not unique_nums:
        return

    with pdfplumber.open(str(pdf_path)) as pdf:
        for pnum in unique_nums:
            p_obj = pdf.pages[pnum - 1]
            # Extract structured tables only (reusing fast pypdfium2 text instead of slow layout=True)
            tables = p_obj.extract_tables() or []
            md_tables = []
            for t_idx, tbl in enumerate(tables):
                md = _format_table_markdown(tbl)
                if md:
                    md_tables.append(f"Table {t_idx + 1}:\n{md}")

            if md_tables:
                pages[pnum - 1].formatted_tables = (
                    pages[pnum - 1].text
                    + "\n\n--- PARSED TABLES ---\n"
                    + "\n\n".join(md_tables)
                )
