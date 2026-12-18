"""Schemas for the AI-powered multi-source 10-section Company Intelligence report."""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Literal, Self

from pydantic import AwareDatetime, Field, HttpUrl, StrictStr, model_validator

from company_bi.models import (
    NIP,
    EvidenceRef,
    EvidenceState,
    Model,
    NonNegativeInt,
    PositiveInt,
    Text,
)
from company_bi.report import Completeness, ReportFact

SourceKind = Literal["registry_mf", "registry_krs", "official_website", "web_search", "web_page"]


class BISource(Model):
    """One retrieved source attached to a BI report (full text or discovery snippet)."""

    source_id: Text
    title: Text
    url: HttpUrl
    retrieved_at: AwareDatetime
    kind: SourceKind
    full_text: bool = False
    final_url: HttpUrl | None = None
    fetch_status: Text | None = None
    truncated: bool = False
    content_sha256: Text | None = None
    archive_file: Text | None = None


class FinancialItem(Model):
    """Structured financial metric with mandatory period and source evidence when asserted."""

    metric: Text
    period: Text
    value: Text
    currency: Text | None = None
    state: EvidenceState = "supported"
    evidence: list[EvidenceRef] = Field(default_factory=list)
    reason: Text | None = None

    @model_validator(mode="after")
    def check_financial_item(self) -> Self:
        if self.state == "supported" and not self.evidence:
            raise ValueError("supported financial item requires evidence")
        if self.state == "unknown" and (self.evidence or self.value):
            raise ValueError("unknown financial item cannot assert a value or evidence")
        if self.state == "uncertain" and self.reason is None:
            raise ValueError("uncertain financial item requires a reason")
        return self


class EventItem(Model):
    """A dated business/market development extracted from retrieved sources."""

    title: Text
    summary: Text
    event_date: Text | None = None
    state: Literal["supported", "uncertain"] = "supported"
    evidence: list[EvidenceRef] = Field(default_factory=list)
    reason: Text | None = None

    @model_validator(mode="after")
    def check_event_item(self) -> Self:
        if self.state == "supported" and not self.evidence:
            raise ValueError("supported event requires evidence")
        if self.state == "uncertain" and self.reason is None:
            raise ValueError("uncertain event requires a reason")
        return self


class AnalysisItem(Model):
    """AI interpretation, observation, signal, or hypothesis (distinct from verified facts)."""

    text: Text
    kind: Literal["observation", "interpretation", "hypothesis", "signal", "opportunity"]
    basis_source_ids: list[Text] = Field(default_factory=list)
    supporting_fact_ids: list[Text] = Field(default_factory=list)


class GapItem(Model):
    """Explicit gap, uncertainty, or source limitation."""

    area: Text
    description: Text
    kind: Literal["missing_data", "source_failure", "uncertain", "ai_limited"] = "missing_data"


class BusinessProfileSection(Model):
    what_company_does: ReportFact
    products_services: list[ReportFact] = Field(default_factory=list)
    industries: list[ReportFact] = Field(default_factory=list)
    customer_segments: list[ReportFact] = Field(default_factory=list)
    markets: list[ReportFact] = Field(default_factory=list)
    business_model: list[ReportFact] = Field(default_factory=list)


class FinancialSection(Model):
    facts: list[FinancialItem] = Field(default_factory=list)
    interpretation: list[AnalysisItem] = Field(default_factory=list)
    gaps: list[Text] = Field(default_factory=list)


class OrganizationalSection(Model):
    facts: list[ReportFact] = Field(default_factory=list)
    notes: list[AnalysisItem] = Field(default_factory=list)


class MarketActivitySection(Model):
    events: list[EventItem] = Field(default_factory=list)
    gaps: list[Text] = Field(default_factory=list)


class SignalsSection(Model):
    signals: list[AnalysisItem] = Field(default_factory=list)
    opportunities: list[AnalysisItem] = Field(default_factory=list)


class RunMetadata(Model):
    model: Text
    model_requests: NonNegativeInt = 0
    input_tokens: NonNegativeInt = 0
    output_tokens: NonNegativeInt = 0
    cost_usd: Decimal | None = None
    duration_ms: NonNegativeInt
    search_provider: Literal["tavily", "bing", "none"] = "none"
    pages_fetched: NonNegativeInt = 0
    search_results: NonNegativeInt = 0
    ai_status: Literal["ok", "partial", "failed", "skipped"] = "ok"
    execution_stage: (
        Literal["SNAPSHOT_READY", "DEEP_RUNNING", "DEEP_COMPLETE", "DEEP_PARTIAL", "DEEP_FAILED"]
        | None
    ) = None
    snapshot_run_id: Text | None = None
    verification_status: Literal["ok", "partial", "failed", "skipped"] | None = None
    verification_requests: NonNegativeInt | None = None
    verification_duration_ms: NonNegativeInt | None = None
    verification_accepted: NonNegativeInt | None = None
    verification_rejected_or_downgraded: NonNegativeInt | None = None
    verification_reasons: list[Text] = Field(default_factory=list)
    synthesis_stage: (
        Literal[
            "SYNTHESIS_COMPLETE",
            "SYNTHESIS_PARTIAL",
            "SYNTHESIS_FALLBACK",
            "SYNTHESIS_SKIPPED",
        ]
        | None
    ) = None
    synthesis_verification_status: Literal["ok", "partial", "failed", "skipped"] | None = None
    synthesis_accepted: NonNegativeInt | None = None
    synthesis_rejected: NonNegativeInt | None = None
    synthesis_rejection_reasons: list[Text] = Field(default_factory=list)
    stage_telemetry: dict[str, dict[str, Any]] = Field(default_factory=dict)


class CompanyIntelligenceReport(Model):
    """Portfolio-ready 10-section AI-powered Company Intelligence report."""

    schema_version: Literal["2.0"] = "2.0"
    run_id: Text
    nip: NIP
    generated_at: AwareDatetime
    company_name: Text
    executive_summary: Text
    key_observations: list[AnalysisItem] = Field(default_factory=list)
    identity: list[ReportFact] = Field(min_length=1)
    business_profile: BusinessProfileSection
    financial_intelligence: FinancialSection
    organizational_intelligence: OrganizationalSection
    market_activity: MarketActivitySection
    signals_and_opportunities: SignalsSection
    discovery_questions: list[Text] = Field(default_factory=list)
    information_gaps: list[GapItem] = Field(default_factory=list)
    sources: list[BISource] = Field(min_length=1)
    limitations: list[Text] = Field(default_factory=list)
    completeness: Completeness
    execution: RunMetadata

    @model_validator(mode="after")
    def check_bi_contract(self) -> Self:
        source_ids = {source.source_id for source in self.sources}
        if len(source_ids) != len(self.sources):
            raise ValueError("BI source IDs must be unique")

        def check_evidence(evidence: list[EvidenceRef]) -> None:
            for ref in evidence:
                if ref.source_id not in source_ids:
                    raise ValueError(f"BI evidence references unknown source ID: {ref.source_id}")

        for fact in [
            *self.identity,
            self.business_profile.what_company_does,
            *self.business_profile.products_services,
            *self.business_profile.industries,
            *self.business_profile.customer_segments,
            *self.business_profile.markets,
            *self.business_profile.business_model,
            *self.organizational_intelligence.facts,
        ]:
            check_evidence(fact.evidence)
        for financial in self.financial_intelligence.facts:
            check_evidence(financial.evidence)
        for event in self.market_activity.events:
            check_evidence(event.evidence)
        for analysis in [
            *self.key_observations,
            *self.financial_intelligence.interpretation,
            *self.organizational_intelligence.notes,
            *self.signals_and_opportunities.signals,
            *self.signals_and_opportunities.opportunities,
        ]:
            if any(source_id not in source_ids for source_id in analysis.basis_source_ids):
                raise ValueError("AI analysis cites an unknown source ID")
        if any(source.retrieved_at > self.generated_at for source in self.sources):
            raise ValueError("a source cannot be retrieved after report generation")
        return self


class VerifiedFact(Model):
    """Canonical verified fact entry shared across synthesis, verification, and rendering."""

    fact_id: Text
    subject_nip: NIP
    section: Text
    category: Text
    label: Text
    statement: Text
    source_ids: list[Text] = Field(default_factory=list)
    evidence_quotes: list[Text] = Field(default_factory=list)
    metric: Text | None = None
    value: Text | None = None
    currency: Text | None = None
    period: Text | None = None
    scope: Literal["legal_entity", "capital_group_or_consolidated", "registry"] | None = None
    event_date: Text | None = None


class DraftInsight(Model):
    text: Text
    basis_source_ids: list[Text] = Field(default_factory=list)
    supporting_fact_ids: list[Text] = Field(default_factory=list)
    item_type: (
        Literal["FACTUAL_SUMMARY", "INTERPRETATION", "HYPOTHESIS", "DISCOVERY_QUESTION"] | None
    ) = None


class DiscoveryQuestionDraft(Model):
    question: Text
    supporting_fact_ids: list[Text] = Field(default_factory=list)


class SynthesisItem(Model):
    """Atomic synthesis element checked deterministically and semantically before publication."""

    item_id: Text
    item_type: Literal["FACTUAL_SUMMARY", "INTERPRETATION", "HYPOTHESIS", "DISCOVERY_QUESTION"]
    section: Text
    text: Text
    supporting_fact_ids: list[Text] = Field(default_factory=list)
    basis_source_ids: list[Text] = Field(default_factory=list)


class SynthesisVerdict(Model):
    """Structured verdict for one synthesis element from batch synthesis verification."""

    item_id: Text
    verdict: Literal["ACCEPTED", "UNSUPPORTED", "CONTRADICTED", "FALSE_PREMISE", "MISCLASSIFIED"]
    reason: Text


class BatchSynthesisVerificationDraft(Model):
    """Single-call semantic grounding verification for narrative synthesis items."""

    item_verdicts: list[SynthesisVerdict] = Field(default_factory=list)


class ExtractedClaim(Model):
    field: Literal[
        "what_company_does",
        "products_services",
        "industries",
        "customer_segments",
        "markets",
        "business_model",
        "employees",
        "locations",
        "management",
        "parent_company",
        "subsidiaries",
        "related_entities",
    ]
    statement: Text
    source_ids: list[Text] = Field(min_length=1)
    quote: Text


class ExtractedFinancial(Model):
    metric: Text
    period: Text
    value: Text
    currency: Text | None = None
    source_ids: list[Text] = Field(min_length=1)
    quote: Text


class ExtractedEvent(Model):
    title: Text
    summary: Text
    event_date: Text | None = None
    source_ids: list[Text] = Field(min_length=1)
    quote: Text


class ExtractionDraft(Model):
    """Structured facts extracted by AI strictly with source IDs and verbatim quotes."""

    discovered_official_website: Text | None = None
    business_claims: list[ExtractedClaim] = Field(default_factory=list)
    financial_facts: list[ExtractedFinancial] = Field(default_factory=list)
    organizational_claims: list[ExtractedClaim] = Field(default_factory=list)
    events: list[ExtractedEvent] = Field(default_factory=list)


class SynthesisDraft(Model):
    """AI analytical synthesis built from verified facts and explicit gaps."""

    executive_summary: Text = ""
    executive_summary_fact_ids: list[Text] = Field(default_factory=list)
    key_observations: list[DraftInsight] = Field(default_factory=list)
    financial_interpretation: list[DraftInsight] = Field(default_factory=list)
    organizational_notes: list[DraftInsight] = Field(default_factory=list)
    signals: list[DraftInsight] = Field(default_factory=list)
    opportunities: list[DraftInsight] = Field(default_factory=list)
    discovery_questions: list[Text] = Field(default_factory=list)
    structured_questions: list[DiscoveryQuestionDraft] = Field(default_factory=list)
    information_gaps: list[GapItem] = Field(default_factory=list)


class ClaimVerdict(Model):
    """Structured verdict for one candidate claim from batch semantic verification."""

    claim_id: Text
    verdict: Literal["ENTAILED", "CONTRADICTED", "INSUFFICIENT_EVIDENCE", "WRONG_ENTITY"]
    reason: Text


class BatchVerificationDraft(Model):
    """Single-call structured semantic entailment verification output."""

    verdicts: list[ClaimVerdict] = Field(default_factory=list)


class BIExecutionRecord(Model):
    """Append-only log record for both registry-only and AI BI runs."""

    run_id: Text
    trigger: Literal["cli", "web"]
    mode: Literal["bi_ai", "bi_no_ai", "registry"] = "bi_ai"
    execution_stage: (
        Literal["SNAPSHOT_READY", "DEEP_RUNNING", "DEEP_COMPLETE", "DEEP_PARTIAL", "DEEP_FAILED"]
        | None
    ) = None
    snapshot_run_id: Text | None = None
    started_at: AwareDatetime
    duration_ms: NonNegativeInt
    nip_input: StrictStr
    nip: NIP | None = None
    status: Literal["success", "partial", "invalid_nip", "company_not_found", "source_error"]
    completeness_status: Literal["complete", "partial"] | None = None
    supported_fields: NonNegativeInt | None = None
    uncertain_fields: NonNegativeInt | None = None
    unknown_fields: NonNegativeInt | None = None
    total_fields: PositiveInt | None = None
    sources: list[BISource] = Field(default_factory=list)
    error_code: Text | None = None
    error_message: Text | None = None
    model: Text | None = None
    model_requests: NonNegativeInt | None = None
    input_tokens: NonNegativeInt | None = None
    output_tokens: NonNegativeInt | None = None
    cost_usd: Decimal | None = None
    search_provider: Literal["tavily", "bing", "none"] | None = None
    pages_fetched: NonNegativeInt | None = None
    search_results: NonNegativeInt | None = None
    ai_status: Literal["ok", "partial", "failed", "skipped"] | None = None
    verification_status: Literal["ok", "partial", "failed", "skipped"] | None = None
    verification_requests: NonNegativeInt | None = None
    verification_duration_ms: NonNegativeInt | None = None
    verification_accepted: NonNegativeInt | None = None
    verification_rejected_or_downgraded: NonNegativeInt | None = None
    verification_reasons: list[Text] = Field(default_factory=list)
    synthesis_stage: (
        Literal[
            "SYNTHESIS_COMPLETE",
            "SYNTHESIS_PARTIAL",
            "SYNTHESIS_FALLBACK",
            "SYNTHESIS_SKIPPED",
        ]
        | None
    ) = None
    synthesis_verification_status: Literal["ok", "partial", "failed", "skipped"] | None = None
    synthesis_accepted: NonNegativeInt | None = None
    synthesis_rejected: NonNegativeInt | None = None
    synthesis_rejection_reasons: list[Text] = Field(default_factory=list)
    stage_telemetry: dict[str, dict[str, Any]] = Field(default_factory=dict)
