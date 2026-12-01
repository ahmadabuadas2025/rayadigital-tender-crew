"""Pydantic v2 models for every agent output."""
from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, Field

Sector = Literal["federal", "state", "local", "education", "private", "other"]
Route = Literal["PRIME", "PRIME_WITH_SUB", "SUBCONTRACTOR", "NOT_ELIGIBLE"]


# ---- Agent 1: Opportunity Scout --------------------------------------------
class Tender(BaseModel):
    tender_ref: str | None = None
    title: str
    buyer_name: str
    buyer_type: Sector
    source: str
    source_url: str | None = None
    notice_type: str | None = None            # Solicitation, Sources Sought, RFP, ITB, ITN, RFI, RFQ ...
    set_aside: str | None = None              # e.g. "Total Small Business Set-Aside (FAR 19.5)"
    naics_code: str | None = None
    psc_code: str | None = None
    published_date: date | None = None
    questions_deadline: date | None = None
    submission_deadline: date | None = None
    place_of_performance: str | None = None   # "Tampa, FL" or "Remote"
    estimated_value_usd: float | None = None
    contract_type: str | None = None          # firm-fixed-price, T&M, IDIQ ...
    period_of_performance: str | None = None
    contact_name: str | None = None
    contact_email: str | None = None
    contact_phone: str | None = None
    requested_items: list[str] = Field(default_factory=list)   # scope requirements, one per entry
    raw_text_excerpt: str = ""
    notes: str | None = None


class TenderList(BaseModel):
    tenders: list[Tender]
    searched_sources: list[str]
    search_date: date


# ---- Agent 2: Buyer & Solicitation Verifier --------------------------------
class BuyerVerification(BaseModel):
    tender_ref: str | None = None
    buyer_name: str
    matched_known_buyer: str | None = None
    official_domain: str | None = None
    contact_domain_ok: bool | None = None
    found_on_official_source: bool | None = None
    deadline_ok: bool
    red_flags: list[str] = Field(default_factory=list)
    trust_level: Literal["verified", "likely", "unverified", "suspicious"]
    recommendation: Literal["proceed", "proceed_with_caution", "stop"]
    evidence: list[str] = Field(default_factory=list)


# ---- Agent 3: Capability Matcher -------------------------------------------
class LineMatch(BaseModel):
    requested_item: str
    service_id: str | None = None
    service_name: str | None = None
    match_level: Literal["full", "partial", "none"]
    match_score: int = Field(ge=0, le=100)
    delivery: Literal["in_house", "bench", "teaming_partner", "none"] = "in_house"
    gaps: list[str] = Field(default_factory=list)
    approach: str | None = None


class FitReport(BaseModel):
    tender_ref: str | None = None
    lines: list[LineMatch]
    coverage_percent: float
    overall_fit: Literal["strong", "moderate", "weak"]
    questions_for_team: list[str] = Field(default_factory=list)


# ---- Agent 4: Compliance & Eligibility Officer -----------------------------
class Requirement(BaseModel):
    rule_id: str
    description: str
    applies: bool
    status: Literal["met", "not_met", "unknown", "not_applicable"]
    action_needed: str | None = None
    owner: Literal["COMPANY", "TEAMING_PARTNER", "BUYER"] | None = None
    blocking: bool


class ComplianceReport(BaseModel):
    tender_ref: str | None = None
    bidder_route: Route
    route_reason: str
    requirements: list[Requirement]
    blocking_issues: list[str] = Field(default_factory=list)
    documents_to_prepare: list[str] = Field(default_factory=list)
    set_aside_eligibility: str
    past_performance_strategy: str


# ---- Agent 5: Pricing Analyst ----------------------------------------------
class PriceLine(BaseModel):
    service_id: str
    description: str
    labor_category: str | None = None        # None for a fixed-price package line
    unit: Literal["hour", "month", "each"] = "hour"
    quantity: float                          # hours, months or units
    direct_rate_usd: float | None = None
    unit_price_usd: float | None = None
    line_total_usd: float | None = None
    status: Literal["priced", "NEEDS_RATE"]


class PriceQuote(BaseModel):
    tender_ref: str | None = None
    currency: Literal["USD"] = "USD"
    lines: list[PriceLine]
    odc_usd: float = 0.0
    labor_total_usd: float | None = None
    total_usd: float | None = None
    total_cost_usd: float | None = None
    gross_margin_usd: float | None = None
    gross_margin_percent: float | None = None
    total_hours: float | None = None
    rates_verified: bool = False
    market_check: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    missing_costs: list[str] = Field(default_factory=list)
    complete: bool


# ---- Agent 6: Proposal Writer ----------------------------------------------
class ProposalDraft(BaseModel):
    tender_ref: str | None = None
    cover_letter_md: str
    technical_proposal_md: str
    financial_proposal_md: str
    compliance_matrix_md: str
    capability_statement_md: str | None = None
    placeholders: list[str] = Field(default_factory=list)
    attachments_needed: list[str] = Field(default_factory=list)


# ---- Agent 7: Bid Manager --------------------------------------------------
class GoNoGoMemo(BaseModel):
    tender_ref: str | None = None
    recommendation: Literal["GO", "GO_WITH_CONDITIONS", "NO_GO"]
    score: int = Field(ge=0, le=100)
    scorecard: dict[str, int]
    reasons: list[str] = Field(default_factory=list)
    conditions: list[str] = Field(default_factory=list)
    open_questions: list[str] = Field(default_factory=list)
    consistency_errors: list[str] = Field(default_factory=list)
    deadline_summary: str
    next_human_steps: list[str] = Field(default_factory=list)
