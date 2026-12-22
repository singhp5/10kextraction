"""Pydantic data schemas and pipeline configuration models."""

from __future__ import annotations

from typing import Literal, Optional
from pydantic import BaseModel, Field


FieldName = Literal["us_revenue", "non_us_revenue", "non_us_revenue_share_pct"]
ExtractionStatus = Literal["found", "not_found", "abstained"]
UnitScale = Literal["dollars", "thousands", "millions", "billions", "unknown"]
LocatorStrategy = Literal["naive_keyword", "structural_v1", "structural_v2", "llm_rerank"]
PromptVersion = Literal["v1_baseline", "v2_refined"]


class PipelineConfig(BaseModel):
    """Configurable operating point for benchmarking trade-offs and iterations."""

    name: str = "default"
    model: str = "gemini-3.5-flash-lite"
    rerank_model: str = "gemini-3.1-flash-lite"
    locator_strategy: LocatorStrategy = "structural_v2"
    prompt_version: PromptVersion = "v2_refined"
    top_k_pages: int = 4
    expand_neighbor_page: bool = True
    use_pdfplumber_tables: bool = True
    thinking_budget: int = 0
    enable_llm_verifier: bool = False
    abstention_threshold: float = 0.0
    latency_target_p95_s: float = 10.0
    token_budget_mean: int = 12000
    token_budget_p95: int = 20000


class LLMCallLog(BaseModel):
    """Mandatory per-call LLM telemetry."""

    stage: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0
    total_tokens: int = 0
    wall_clock_ms: float = 0.0
    estimated_cost_usd: float = 0.0


class StageTiming(BaseModel):
    stage: str
    wall_clock_ms: float


class PageCandidate(BaseModel):
    page_num: int  # 1-indexed
    score: float
    signals: list[str] = Field(default_factory=list)


# --- Structured Output Schemas sent directly to Gemini ---


class GeoComponentRow(BaseModel):
    label: str = Field(
        description="Exact row label from the geographic table (e.g., 'China', 'Europe', 'Other countries')."
    )
    value_raw: float = Field(
        description="Numeric value exactly as printed in the table for this period (before unit scaling)."
    )


class RawPeriodGeoExtraction(BaseModel):
    raw_period_label: str = Field(
        description="Column header label as printed in the table (e.g., '2024', 'Jan 26, 2025')."
    )
    fiscal_period: str = Field(
        description="Canonical period key FY{YYYY} where YYYY is the calendar year of the fiscal period-end date from the Cover Page/IS (rolling back Jan 1-7 to YYYY-1). E.g. 'FY2024', 'FY2025'."
    )
    period_end_date: Optional[str] = Field(
        default=None,
        description="Exact fiscal period-end date YYYY-MM-DD if printed on Cover Page or Income Statement.",
    )
    us_revenue_raw: Optional[float] = Field(
        default=None,
        description="United States standalone revenue exactly as printed (null if U.S. is not separately disclosed or only bundled in Americas/North America).",
    )
    us_revenue_unit: Optional[UnitScale] = Field(
        default=None,
        description="Monetary unit of us_revenue_raw if different from the table unit (e.g., 'billions' when a footnote sentence says '$10.8 billion' beneath a millions table).",
    )
    us_row_label: Optional[str] = Field(
        default=None,
        description="Exact row label or text phrase used for U.S. revenue (e.g., 'United States', 'U.S.', 'U.S. operations').",
    )
    non_us_revenue_raw: Optional[float] = Field(
        default=None,
        description="Explicit Non-U.S./International revenue as printed, OR sum of foreign country rows. Leave null if the filing only gives Total Revenue and U.S. revenue (residual will be computed deterministically).",
    )
    non_us_components: list[GeoComponentRow] = Field(
        default_factory=list,
        description="Every non-U.S. geographic row contributing to non_us_revenue. Leave empty if non_us_revenue must be derived as Total - U.S., and NEVER double-count 'Significant non-U.S. countries include...' subsets when a Non-U.S. total row already exists.",
    )
    table_total_revenue_raw: Optional[float] = Field(
        default=None,
        description="Total / Worldwide consolidated revenue row printed in the same geographic table, if present.",
    )
    consolidated_is_revenue_raw: Optional[float] = Field(
        default=None,
        description="Consolidated total revenue / net sales from the Consolidated Statement of Operations for this same period.",
    )
    consolidated_is_unit: Optional[UnitScale] = Field(
        default=None,
        description="Monetary unit of consolidated_is_revenue_raw.",
    )


class RawFilingGeoExtraction(BaseModel):
    company_name: str = Field(description="Registrant legal name from cover page.")
    filing_period_end_date: Optional[str] = Field(
        default=None,
        description="Most recent fiscal year-end date on the 10-K cover page in YYYY-MM-DD.",
    )
    filing_date_text: Optional[str] = Field(
        default=None,
        description="Filing or signature date if visible in provided context (YYYY-MM-DD).",
    )
    geographic_revenue_reported: bool = Field(
        description="True ONLY if the filing discloses standalone United States revenue alongside total or non-U.S. geographic revenue in Item 8; False if 100% domestic / omitted / bundled region only."
    )
    is_bundled_region_only: bool = Field(
        default=False,
        description="True if the filing only reports bundled multi-country regions (e.g., 'Americas', 'North America', 'U.S. and Canada') without breaking out U.S. standalone.",
    )
    source_page: Optional[int] = Field(
        default=None,
        description="1-indexed PDF page number ([PAGE N]) containing the primary Item 8 geographic revenue disclosure (null if not reported).",
    )
    table_title: Optional[str] = Field(
        default=None,
        description="Heading or title of the geographic revenue table/note used.",
    )
    reported_unit: UnitScale = Field(
        default="millions",
        description="Monetary unit scale of the geographic revenue table ('dollars', 'thousands', 'millions', or 'billions').",
    )
    periods: list[RawPeriodGeoExtraction] = Field(
        default_factory=list,
        description="One entry for EVERY fiscal period presented in the filing's financial statements / geographic table (typically 3 fiscal years).",
    )
    model_confidence: float = Field(
        ge=0.0,
        le=1.0,
        description="Calibrated confidence in [0.0, 1.0] that the extraction strictly obeys the Field Specification.",
    )
    notes: str = Field(
        default="",
        description="Brief 1-2 sentence rationale noting any summation, residual derivation, mixed units, or reason for not_found.",
    )


class PageRerankSelection(BaseModel):
    selected_pages: list[int] = Field(
        description="1-indexed PDF page numbers most likely to contain the Item 8 entity-wide geographic revenue disclosure (up to top_k pages)."
    )
    rationale: str = Field(default="")


class VerificationJudgment(BaseModel):
    is_valid: bool = Field(
        description="True if extracted values, period column alignment, units, and U.S. vs region rules match the source page text."
    )
    corrected_extraction: Optional[RawFilingGeoExtraction] = Field(
        default=None,
        description="If is_valid is False, provide the corrected full extraction; otherwise null.",
    )
    issues_found: list[str] = Field(default_factory=list)
    confidence_adjustment: float = Field(default=0.0, ge=-0.5, le=0.2)


# --- Final Normalized & Quality-Scored Output Schemas ---


class QualityCheckDetail(BaseModel):
    additivity_ok: Optional[bool] = None
    additivity_diff_pct: Optional[float] = None
    reconciles_to_is: Optional[bool] = None
    is_diff_pct: Optional[float] = None
    verbatim_grounded: Optional[bool] = None
    column_order_valid: Optional[bool] = None
    yoy_plausible: Optional[bool] = None
    quality_score: float = 0.0
    flags: list[str] = Field(default_factory=list)


class FieldRecord(BaseModel):
    filing_id: str
    company: str
    filing_date: Optional[str] = None
    field: FieldName
    fiscal_period: str  # Canonical FY{YYYY}
    raw_period_label: str = ""
    period_end_date: Optional[str] = None
    value: Optional[float] = None
    unit: str  # "USD_M" or "PCT_0_100"
    status: ExtractionStatus
    source_page: Optional[int] = None
    confidence: float = 0.0
    quality_score: float = 0.0
    evidence: str = ""


class FilingExtractionResult(BaseModel):
    filing_id: str
    pdf_path: str
    company: str
    filing_date: Optional[str] = None
    num_pages: int
    config_name: str
    located_geo_pages: list[PageCandidate] = Field(default_factory=list)
    located_is_pages: list[int] = Field(default_factory=list)
    raw_extraction: Optional[RawFilingGeoExtraction] = None
    records: list[FieldRecord] = Field(default_factory=list)
    quality: QualityCheckDetail = Field(default_factory=QualityCheckDetail)
    stage_timings: list[StageTiming] = Field(default_factory=list)
    llm_calls: list[LLMCallLog] = Field(default_factory=list)
    total_wall_clock_ms: float = 0.0
    total_tokens: int = 0
    total_cost_usd: float = 0.0
    error: Optional[str] = None


class ConsolidatedRecord(BaseModel):
    company: str
    field: FieldName
    fiscal_period: str
    value: Optional[float] = None
    unit: str
    status: ExtractionStatus
    canonical_filing_id: str
    canonical_filing_date: Optional[str] = None
    source_page: Optional[int] = None
    confidence: float = 0.0
    quality_score: float = 0.0
    disagreement_detected: bool = False
    superseded_observations: list[dict] = Field(default_factory=list)
