"""Deterministic one-NIP product report: MF VAT + KRS Open API -> evidence -> JSON/MD/HTML + log."""

# ruff: noqa: E501 - embedded CSS/HTML/report copy intentionally uses long lines

from __future__ import annotations

import html
import json
import os
import re
import threading
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from time import monotonic
from typing import Literal, Self
from urllib.parse import quote, urlsplit
from zoneinfo import ZoneInfo

from pydantic import AwareDatetime, Field, HttpUrl, StrictStr, model_validator

from company_bi.models import (
    NIP,
    EvidenceRef,
    EvidenceState,
    Fact,
    Model,
    NonNegativeInt,
    PositiveInt,
    Source,
    Text,
)
from company_bi.nip import InvalidNIP, validate_nip
from company_bi.registry import (
    KrsCompany,
    KrsLookupOutcome,
    RegistryCompany,
    RegistryLookupError,
    lookup_krs_company,
    lookup_registry_company,
)

LOG_FILENAME = "execution_log.jsonl"
REPORT_SCHEMA_VERSION: Literal["1.0"] = "1.0"
_SAFE_NIP_RE = re.compile(r"^[0-9]{10}$")
_SAFE_RUN_ID_RE = re.compile(r"^[0-9]{8}T[0-9]{6}[0-9]+Z-[0-9a-f]{8}$")
_ADDR_PREFIX_RE = re.compile(r"\b(?:UL|ULICA|AL|ALEJA|PL|PLAC|OS|OSIEDLE)\b\.?", re.IGNORECASE)
_NON_ALNUM_RE = re.compile(r"[^\w\s]", re.UNICODE)
_POSTAL_RE = re.compile(r"\b([0-9]{2})-?([0-9]{3})\b")


class ReportSource(Model):
    """Provenance for a retrieved source used by the report."""

    source_id: Text
    title: Text
    url: HttpUrl
    retrieved_at: AwareDatetime
    kind: Literal["registry_mf", "registry_krs"]


class ReportFact(Fact[Text]):
    """One displayed field with an explicit evidence state."""

    key: Text
    label: Text


class Completeness(Model):
    status: Literal["complete", "partial"]
    supported_fields: NonNegativeInt
    uncertain_fields: NonNegativeInt = 0
    unknown_fields: NonNegativeInt = 0
    total_fields: PositiveInt
    missing_fields: list[Text] = Field(default_factory=list)


class CompanyReport(Model):
    """Published deterministic report for one NIP."""

    schema_version: Literal["1.0"] = REPORT_SCHEMA_VERSION
    run_id: Text
    nip: NIP
    generated_at: AwareDatetime
    company_name: Text
    facts: list[ReportFact] = Field(min_length=1)
    sources: list[ReportSource] = Field(min_length=1)
    completeness: Completeness
    limitations: list[Text] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_report_contract(self) -> Self:
        keys = [fact.key for fact in self.facts]
        if len(set(keys)) != len(keys):
            raise ValueError("report field keys must be unique")
        source_ids = {source.source_id for source in self.sources}
        if len(source_ids) != len(self.sources):
            raise ValueError("report source IDs must be unique")
        for fact in self.facts:
            for ref in fact.evidence:
                if ref.source_id not in source_ids:
                    raise ValueError("report evidence must reference a listed source")
        if any(source.retrieved_at > self.generated_at for source in self.sources):
            raise ValueError("a source cannot be retrieved after report generation")
        legal_name = next((fact for fact in self.facts if fact.key == "legal_name"), None)
        if (
            legal_name is None
            or legal_name.state not in {"supported", "uncertain"}
            or legal_name.value != self.company_name
        ):
            raise ValueError("report requires a legal name matching company_name")
        if self.completeness.total_fields != len(self.facts):
            raise ValueError("completeness total must match fact count")
        supported = sum(fact.state == "supported" for fact in self.facts)
        uncertain = sum(fact.state == "uncertain" for fact in self.facts)
        unknown = sum(fact.state == "unknown" for fact in self.facts)
        if self.completeness.supported_fields != supported:
            raise ValueError("completeness supported count must match facts")
        if self.completeness.uncertain_fields != uncertain:
            raise ValueError("completeness uncertain count must match facts")
        if self.completeness.unknown_fields != unknown:
            raise ValueError("completeness unknown count must match facts")
        expected_missing = [fact.key for fact in self.facts if fact.state != "supported"]
        if self.completeness.missing_fields != expected_missing:
            raise ValueError("completeness missing fields must match facts")
        expected_status = "complete" if not expected_missing else "partial"
        if self.completeness.status != expected_status:
            raise ValueError("completeness status must match missing fields")
        return self


class ExecutionRecord(Model):
    """One append-only execution log line; null cost/token fields mean no data."""

    run_id: Text
    trigger: Literal["cli", "web"]
    started_at: AwareDatetime
    duration_ms: NonNegativeInt
    nip_input: StrictStr
    nip: NIP | None = None
    status: Literal["success", "invalid_nip", "company_not_found", "source_error"]
    completeness_status: Literal["complete", "partial"] | None = None
    supported_fields: NonNegativeInt | None = None
    uncertain_fields: NonNegativeInt | None = None
    unknown_fields: NonNegativeInt | None = None
    total_fields: PositiveInt | None = None
    sources: list[ReportSource] = Field(default_factory=list)
    error_code: Text | None = None
    error_message: Text | None = None
    model: Text | None = None
    tokens: NonNegativeInt | None = None
    cost_usd: Decimal | None = None


class SavedReportSummary(Model):
    """Lightweight metadata for saved-report history in the local UI."""

    run_id: Text
    nip: NIP
    company_name: Text
    generated_at: AwareDatetime
    completeness_status: Literal["complete", "partial"]
    supported_fields: NonNegativeInt
    total_fields: PositiveInt


@dataclass(frozen=True, slots=True)
class ReportOutcome:
    ok: bool
    report: CompanyReport | None
    error_code: str | None
    error_message: str | None
    record: ExecutionRecord
    html: str | None = None
    markdown: str | None = None
    report_dir: Path | None = None


_LOG_LOCK = threading.Lock()


def csv_safe_cell(value: object) -> str:
    """Neutralize spreadsheet formula-injection prefixes and control characters."""
    if value is None:
        return ""
    if isinstance(value, int | float) and not isinstance(value, bool):
        return str(value)
    text = str(value)
    if not text:
        return ""
    stripped = text.lstrip()
    if (
        text[0] in {"=", "+", "-", "@", "\t", "\r", "\n"}
        or ord(text[0]) < 0x20
        or (stripped and stripped[0] in {"=", "+", "-", "@"})
    ):
        return "'" + text
    return text


def _append_log(log_path: Path, record: ExecutionRecord) -> None:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    line = record.model_dump_json() + "\n"
    with _LOG_LOCK, log_path.open("a", encoding="utf-8") as handle:
        handle.write(line)
    try:
        os.chmod(log_path, 0o600)
    except OSError:
        pass


def _report_source(source: Source, kind: Literal["registry_mf", "registry_krs"]) -> ReportSource:
    return ReportSource(
        source_id=source.source_id,
        title=source.title,
        url=source.url,
        retrieved_at=source.retrieved_at,
        kind=kind,
    )


def _supported(
    key: str,
    label: str,
    value: str,
    evidence: list[EvidenceRef],
) -> ReportFact:
    return ReportFact(
        key=key,
        label=label,
        state="supported",
        value=value,
        evidence=evidence,
    )


def _uncertain(
    key: str,
    label: str,
    value: str | None,
    evidence: list[EvidenceRef],
    reason: str,
) -> ReportFact:
    return ReportFact(
        key=key,
        label=label,
        state="uncertain",
        value=value,
        evidence=evidence,
        reason=reason,
    )


def _unknown(key: str, label: str, reason: str) -> ReportFact:
    return ReportFact(key=key, label=label, state="unknown", reason=reason)


def _ref(source_id: str, field_name: str, value: object) -> EvidenceRef:
    return EvidenceRef(
        source_id=source_id,
        excerpt=f"{field_name}: {json.dumps(value, ensure_ascii=False)}",
    )


def _norm_name(value: str) -> str:
    stripped = re.sub(r"[\"'„”«»]", "", value)
    return re.sub(r"\s+", " ", stripped).strip().casefold()


def _regons_match(mf_regon: str, krs_regon: str) -> bool:
    if mf_regon == krs_regon:
        return True
    if len(mf_regon) == 9 and len(krs_regon) == 14:
        return krs_regon == f"{mf_regon}00000"
    if len(krs_regon) == 9 and len(mf_regon) == 14:
        return mf_regon == f"{krs_regon}00000"
    return False


def _addresses_match(mf_addr: str, krs_addr: str) -> bool:
    mf_postal = _POSTAL_RE.search(mf_addr)
    krs_postal = _POSTAL_RE.search(krs_addr)
    if mf_postal and krs_postal and mf_postal.groups() != krs_postal.groups():
        return False

    def tokens(text: str) -> set[str]:
        no_prefix = _ADDR_PREFIX_RE.sub(" ", text)
        cleaned = _NON_ALNUM_RE.sub(" ", no_prefix)
        return {tok.casefold() for tok in cleaned.split() if tok}

    t_mf = tokens(mf_addr)
    t_krs = tokens(krs_addr)
    if not t_mf or not t_krs:
        return False
    return t_mf.issubset(t_krs) or t_krs.issubset(t_mf)


def _normalize_website(raw: str | None) -> str | None:
    if raw is None or not raw.strip():
        return None
    candidate = raw.strip()
    if not candidate.lower().startswith(("http://", "https://")):
        candidate = f"https://{candidate}"
    parsed = urlsplit(candidate)
    if (
        parsed.scheme.lower() not in {"http", "https"}
        or not parsed.netloc
        or "." not in parsed.netloc
    ):
        return None
    path = parsed.path or ""
    query = f"?{parsed.query}" if parsed.query else ""
    return f"{parsed.scheme.lower()}://{parsed.netloc.lower()}{path}{query}"


def _build_facts(
    mf: RegistryCompany,
    mf_source_id: str,
    krs_outcome: KrsLookupOutcome | None,
) -> tuple[list[ReportFact], list[str]]:
    limitations: list[str] = [
        "Authoritative registry sources queried: Polish Ministry of Finance VAT register (wykazpodatnikowvat.mf.gov.pl)"
        + (
            " and Ministry of Justice KRS Open API (api-krs.ms.gov.pl)."
            if krs_outcome and krs_outcome.company
            else "."
        ),
        "SUPPORTED means verified directly from an authoritative retrieved registry field; UNCERTAIN indicates a cross-source conflict or risk flag; UNKNOWN means the source does not supply the field.",
    ]

    krs_data: KrsCompany | None = None
    krs_source_id: str | None = None
    krs_nip_conflict = False

    if (
        krs_outcome is not None
        and krs_outcome.company is not None
        and krs_outcome.source is not None
    ):
        if krs_outcome.company.nip is not None and krs_outcome.company.nip != mf.nip:
            krs_nip_conflict = True
            limitations.append(
                f"KRS lookup for {mf.krs} returned mismatched NIP {krs_outcome.company.nip}; KRS enrichment was rejected."
            )
        else:
            krs_data = krs_outcome.company
            krs_source_id = krs_outcome.source.source_id
    elif krs_outcome is not None and krs_outcome.error_message:
        limitations.append(f"KRS Open API enrichment unavailable: {krs_outcome.error_message}")

    facts: list[ReportFact] = []

    # 1. Legal name
    mf_name_ref = _ref(mf_source_id, "name", mf.name)
    if krs_data and krs_data.legal_name and krs_source_id:
        krs_name_ref = _ref(krs_source_id, "danePodmiotu.nazwa", krs_data.legal_name)
        if _norm_name(mf.name) == _norm_name(krs_data.legal_name):
            facts.append(
                _supported("legal_name", "Legal name", mf.name, [mf_name_ref, krs_name_ref])
            )
        else:
            facts.append(
                _uncertain(
                    "legal_name",
                    "Legal name",
                    mf.name,
                    [mf_name_ref, krs_name_ref],
                    f"MF VAT register ({mf.name}) and KRS ({krs_data.legal_name}) report differing legal names.",
                )
            )
    else:
        facts.append(_supported("legal_name", "Legal name", mf.name, [mf_name_ref]))

    # 2. NIP
    nip_refs = [_ref(mf_source_id, "nip", mf.nip)]
    if krs_data and krs_data.nip == mf.nip and krs_source_id:
        nip_refs.append(_ref(krs_source_id, "danePodmiotu.identyfikatory.nip", krs_data.nip))
    facts.append(_supported("nip", "NIP", mf.nip, nip_refs))

    # 3. REGON
    if mf.regon and krs_data and krs_data.regon and krs_source_id:
        mf_reg_ref = _ref(mf_source_id, "regon", mf.regon)
        krs_reg_ref = _ref(krs_source_id, "danePodmiotu.identyfikatory.regon", krs_data.regon)
        if _regons_match(mf.regon, krs_data.regon):
            facts.append(_supported("regon", "REGON", mf.regon, [mf_reg_ref, krs_reg_ref]))
        else:
            facts.append(
                _uncertain(
                    "regon",
                    "REGON",
                    mf.regon,
                    [mf_reg_ref, krs_reg_ref],
                    f"MF REGON ({mf.regon}) differs from KRS REGON ({krs_data.regon}).",
                )
            )
    elif mf.regon:
        facts.append(
            _supported("regon", "REGON", mf.regon, [_ref(mf_source_id, "regon", mf.regon)])
        )
    elif krs_data and krs_data.regon and krs_source_id:
        facts.append(
            _supported(
                "regon",
                "REGON",
                krs_data.regon,
                [_ref(krs_source_id, "danePodmiotu.identyfikatory.regon", krs_data.regon)],
            )
        )
    else:
        facts.append(_unknown("regon", "REGON", "Neither MF VAT register nor KRS provided REGON."))

    # 4. KRS
    if mf.krs:
        mf_krs_ref = _ref(mf_source_id, "krs", mf.krs)
        if krs_nip_conflict and krs_outcome and krs_outcome.source and krs_outcome.company:
            facts.append(
                _uncertain(
                    "krs",
                    "KRS",
                    mf.krs,
                    [
                        mf_krs_ref,
                        _ref(
                            krs_outcome.source.source_id,
                            "danePodmiotu.identyfikatory.nip",
                            krs_outcome.company.nip,
                        ),
                    ],
                    f"MF lists KRS {mf.krs}, but KRS returned NIP {krs_outcome.company.nip} instead of {mf.nip}.",
                )
            )
        elif krs_data and krs_source_id:
            facts.append(
                _supported(
                    "krs",
                    "KRS",
                    f"{krs_data.krs} (Rejestr {krs_data.register_type})",
                    [mf_krs_ref, _ref(krs_source_id, "naglowekA.numerKRS", krs_data.krs)],
                )
            )
        elif krs_outcome and krs_outcome.error_code == "KRS_NOT_FOUND" and krs_outcome.source:
            facts.append(
                _uncertain(
                    "krs",
                    "KRS",
                    mf.krs,
                    [mf_krs_ref],
                    f"MF lists KRS {mf.krs}, but KRS Open API returned 404 in registers P and S.",
                )
            )
        else:
            facts.append(_supported("krs", "KRS", mf.krs, [mf_krs_ref]))
    else:
        facts.append(
            _unknown(
                "krs",
                "KRS",
                "Entity has no KRS number in the MF VAT register (typical for sole proprietorships / CEIDG or civil partnerships).",
            )
        )
        limitations.append(
            "No KRS number in MF VAT register (non-KRS entity, e.g. JDG); CEIDG API is not integrated in v0.1.0, and sole-proprietor records may constitute personal data."
        )

    # 5. Legal form
    if krs_data and krs_data.legal_form and krs_source_id:
        facts.append(
            _supported(
                "legal_form",
                "Legal form",
                krs_data.legal_form,
                [_ref(krs_source_id, "danePodmiotu.formaPrawna", krs_data.legal_form)],
            )
        )
    else:
        reason = (
            "KRS Open API data unavailable for this entity; legal form is never inferred from company name."
            if mf.krs
            else "MF VAT register does not provide legal form and entity has no KRS number; never guessed from name."
        )
        facts.append(_unknown("legal_form", "Legal form", reason))

    # 6. Activity & VAT / registry status
    status_parts: list[str] = []
    status_refs: list[EvidenceRef] = []
    has_risk_flag = False
    if mf.vat_status:
        status_parts.append(f"VAT: {mf.vat_status}")
        status_refs.append(_ref(mf_source_id, "statusVat", mf.vat_status))
    if mf.removal_date:
        restored = mf.restoration_date is not None and mf.restoration_date >= mf.removal_date
        if not restored:
            has_risk_flag = True
        status_parts.append(f"MF removalDate: {mf.removal_date.isoformat()}")
        status_refs.append(_ref(mf_source_id, "removalDate", mf.removal_date.isoformat()))
    if krs_data and krs_source_id:
        if krs_data.dzial6_flags:
            has_risk_flag = True
            flags_str = ", ".join(krs_data.dzial6_flags)
            status_parts.append(f"KRS dzial6 flags: {flags_str}")
            status_refs.append(_ref(krs_source_id, "dzial6", krs_data.dzial6_flags))
        elif krs_data.last_entry_date:
            entry_info = (
                f"KRS active entry #{krs_data.last_entry_no} ({krs_data.last_entry_date.isoformat()})"
                if krs_data.last_entry_no is not None
                else f"KRS active entry ({krs_data.last_entry_date.isoformat()})"
            )
            if krs_data.dzial6_mergers:
                entry_info += "; M&A/transformation history in KRS dzial6"
            status_parts.append(entry_info)
            status_refs.append(
                _ref(
                    krs_source_id,
                    "naglowekA.dataOstatniegoWpisu",
                    krs_data.last_entry_date.isoformat(),
                )
            )
    if status_parts:
        status_value = "; ".join(status_parts)
        if has_risk_flag:
            facts.append(
                _uncertain(
                    "activity_status",
                    "Activity & registry status",
                    status_value,
                    status_refs,
                    "Registry returned VAT removal or KRS section 6 (liquidation/restructuring/insolvency) markers; verify manually.",
                )
            )
        else:
            facts.append(
                _supported(
                    "activity_status", "Activity & registry status", status_value, status_refs
                )
            )
    else:
        facts.append(
            _unknown(
                "activity_status",
                "Activity & registry status",
                "Neither MF VAT register nor KRS provided status information.",
            )
        )

    # 7. Registered address (MF workingAddress -> residenceAddress, cross-checked against KRS)
    mf_addr_field = "workingAddress" if mf.working_address else "residenceAddress"
    mf_addr = mf.working_address or mf.residence_address
    if mf_addr and krs_data and krs_data.address and krs_source_id:
        mf_addr_ref = _ref(mf_source_id, mf_addr_field, mf_addr)
        krs_addr_ref = _ref(krs_source_id, "siedzibaIAdres.adres", krs_data.address)
        if _addresses_match(mf_addr, krs_data.address):
            facts.append(
                _supported("address", "Registered address", mf_addr, [mf_addr_ref, krs_addr_ref])
            )
        else:
            facts.append(
                _uncertain(
                    "address",
                    "Registered address",
                    mf_addr,
                    [mf_addr_ref, krs_addr_ref],
                    f"MF {mf_addr_field} ({mf_addr}) differs from KRS address ({krs_data.address}).",
                )
            )
    elif mf_addr:
        facts.append(
            _supported(
                "address",
                "Registered address",
                mf_addr,
                [_ref(mf_source_id, mf_addr_field, mf_addr)],
            )
        )
    elif krs_data and krs_data.address and krs_source_id:
        facts.append(
            _supported(
                "address",
                "Registered address",
                krs_data.address,
                [_ref(krs_source_id, "siedzibaIAdres.adres", krs_data.address)],
            )
        )
    else:
        facts.append(
            _unknown(
                "address",
                "Registered address",
                "Neither MF VAT register nor KRS provided a registered address.",
            )
        )

    # 8. City & region (never parsed from free-form address)
    if krs_data and krs_data.city and krs_source_id:
        loc_val = (
            f"{krs_data.city} (woj. {krs_data.voivodeship})"
            if krs_data.voivodeship
            else krs_data.city
        )
        facts.append(
            _supported(
                "location",
                "Registered city & region",
                loc_val,
                [_ref(krs_source_id, "siedzibaIAdres.siedziba", loc_val)],
            )
        )
    else:
        facts.append(
            _unknown(
                "location",
                "Registered city & region",
                "MF VAT register provides no separate city/voivodeship field; city is never parsed from free-form address text.",
            )
        )

    # 9. PKD / statutory business purpose
    if krs_data and krs_data.primary_pkd and krs_source_id:
        pkd_val = krs_data.primary_pkd
        if krs_data.secondary_pkd_count > 0:
            pkd_val = f"{pkd_val} (+ {krs_data.secondary_pkd_count} secondary PKD codes in KRS)"
        facts.append(
            _supported(
                "pkd",
                "Business activity (PKD / KRS)",
                pkd_val,
                [
                    _ref(
                        krs_source_id,
                        "dzial3.przedmiotPrzewazajacejDzialalnosci",
                        krs_data.primary_pkd,
                    )
                ],
            )
        )
    elif krs_data and krs_data.organization_purpose and krs_source_id:
        facts.append(
            _supported(
                "pkd",
                "Business activity (PKD / KRS)",
                f"Statutory purpose (Rejestr S): {krs_data.organization_purpose}",
                [
                    _ref(
                        krs_source_id,
                        "dzial3.celDzialaniaOrganizacji.celDzialania",
                        krs_data.organization_purpose,
                    )
                ],
            )
        )
    else:
        reason = (
            "KRS Open API did not return PKD or statutory activity description."
            if mf.krs
            else "MF VAT register does not provide PKD codes and no KRS/CEIDG source is available."
        )
        facts.append(_unknown("pkd", "Business activity (PKD / KRS)", reason))

    # 10. Registration & VAT dates
    date_parts: list[str] = []
    date_refs: list[EvidenceRef] = []
    if krs_data and krs_data.krs_registration_date and krs_source_id:
        krs_date = krs_data.krs_registration_date.isoformat()
        date_parts.append(f"KRS registration: {krs_date}")
        date_refs.append(_ref(krs_source_id, "naglowekA.dataRejestracjiWKRS", krs_date))
    if mf.registration_date:
        mf_date = mf.registration_date.isoformat()
        date_parts.append(f"VAT legal date (MF): {mf_date}")
        date_refs.append(_ref(mf_source_id, "registrationLegalDate", mf_date))
    if date_parts:
        facts.append(
            _supported("registration_dates", "Registration dates", "; ".join(date_parts), date_refs)
        )
    else:
        facts.append(
            _unknown(
                "registration_dates",
                "Registration dates",
                "Neither KRS registration date nor MF VAT registration date was provided.",
            )
        )

    # 11. Official website (from KRS only — never guessed)
    normalized_url = _normalize_website(krs_data.website if krs_data else None)
    if normalized_url and krs_data and krs_data.website and krs_source_id:
        facts.append(
            _supported(
                "website",
                "Official website",
                normalized_url,
                [_ref(krs_source_id, "siedzibaIAdres.adresStronyInternetowej", krs_data.website)],
            )
        )
    else:
        reason = (
            "No website recorded in KRS Open API (no automated web search performed in P0)."
            if krs_data
            else "MF VAT register provides no website and KRS website data is unavailable."
        )
        facts.append(_unknown("website", "Official website", reason))

    # 12. Share capital & latest annual financial filing metadata (from KRS)
    cap_parts: list[str] = []
    cap_refs: list[EvidenceRef] = []
    if krs_data and krs_data.share_capital and krs_source_id:
        cap_parts.append(f"Share capital: {krs_data.share_capital}")
        cap_refs.append(
            _ref(
                krs_source_id, "dzial1.kapital.wysokoscKapitaluZakladowego", krs_data.share_capital
            )
        )
    if krs_data and krs_data.latest_financial_filing and krs_source_id:
        cap_parts.append(f"Latest annual report filed: {krs_data.latest_financial_filing}")
        cap_refs.append(
            _ref(
                krs_source_id,
                "dzial3.wzmiankaOZlozeniuRocznegoSprawozdaniaFinansowego",
                krs_data.latest_financial_filing,
            )
        )
    if cap_parts:
        facts.append(
            _supported(
                "capital_and_filings",
                "Capital & latest KRS filing",
                "; ".join(cap_parts),
                cap_refs,
            )
        )
    else:
        reason = (
            "KRS extract did not list share capital or annual financial statement filings."
            if krs_data
            else "Not available without KRS Open API data (financial values are never fabricated)."
        )
        facts.append(_unknown("capital_and_filings", "Capital & latest KRS filing", reason))

    return facts, limitations


def _build_report(
    mf: RegistryCompany,
    mf_source: ReportSource,
    krs_outcome: KrsLookupOutcome | None,
    *,
    run_id: str,
    generated_at: datetime,
) -> CompanyReport:
    sources: list[ReportSource] = [mf_source]
    if krs_outcome is not None and krs_outcome.source is not None:
        sources.append(_report_source(krs_outcome.source, "registry_krs"))

    facts, limitations = _build_facts(mf, mf_source.source_id, krs_outcome)
    missing = [fact.key for fact in facts if fact.state != "supported"]
    supported_count = sum(fact.state == "supported" for fact in facts)
    uncertain_count = sum(fact.state == "uncertain" for fact in facts)
    unknown_count = sum(fact.state == "unknown" for fact in facts)
    completeness = Completeness(
        status="complete" if not missing else "partial",
        supported_fields=supported_count,
        uncertain_fields=uncertain_count,
        unknown_fields=unknown_count,
        total_fields=len(facts),
        missing_fields=missing,
    )
    return CompanyReport(
        schema_version=REPORT_SCHEMA_VERSION,
        run_id=run_id,
        nip=mf.nip,
        generated_at=generated_at,
        company_name=mf.name,
        facts=facts,
        sources=sources,
        completeness=completeness,
        limitations=limitations,
    )


def generate_report(
    nip_input: object,
    *,
    output_dir: Path,
    trigger: Literal["cli", "web"] = "cli",
) -> ReportOutcome:
    """Validate NIP, query MF VAT + KRS Open API, write JSON/MD/HTML reports, and log the run."""
    started_at = datetime.now(UTC)
    started = monotonic()
    run_id = f"{started_at.strftime('%Y%m%dT%H%M%S%fZ')}-{uuid.uuid4().hex[:8]}"
    raw_input = "" if nip_input is None else str(nip_input)
    log_path = output_dir / LOG_FILENAME

    def failure(
        status: Literal["invalid_nip", "company_not_found", "source_error"],
        code: str,
        message: str,
        *,
        nip: str | None = None,
        sources: list[ReportSource] | None = None,
    ) -> ReportOutcome:
        record = ExecutionRecord(
            run_id=run_id,
            trigger=trigger,
            started_at=started_at,
            duration_ms=max(0, int((monotonic() - started) * 1000)),
            nip_input=raw_input[:128],
            nip=nip,
            status=status,
            sources=sources or [],
            error_code=code,
            error_message=message[:500],
        )
        _append_log(log_path, record)
        return ReportOutcome(
            ok=False,
            report=None,
            error_code=code,
            error_message=message,
            record=record,
        )

    try:
        nip = validate_nip(nip_input)
    except InvalidNIP as error:
        return failure("invalid_nip", "INVALID_NIP", f"Invalid Polish NIP: {error}")

    try:
        mf_company, mf_source_raw = lookup_registry_company(
            nip, datetime.now(ZoneInfo("Europe/Warsaw")).date()
        )
    except RegistryLookupError as error:
        return failure("source_error", error.code, str(error), nip=nip)

    mf_source = _report_source(mf_source_raw, "registry_mf")
    if mf_company is None:
        return failure(
            "company_not_found",
            "COMPANY_NOT_FOUND",
            f"No company found in the MF VAT registry for NIP {nip}.",
            nip=nip,
            sources=[mf_source],
        )

    krs_outcome: KrsLookupOutcome | None = None
    if mf_company.krs:
        krs_outcome = lookup_krs_company(mf_company.krs)

    report = _build_report(
        mf_company,
        mf_source,
        krs_outcome,
        run_id=run_id,
        generated_at=datetime.now(UTC),
    )
    markdown = render_markdown(report)
    html_text = render_html(report)
    reports_root = output_dir / "reports"
    nip_dir = reports_root / report.nip
    report_dir = nip_dir / report.run_id
    report_dir.mkdir(parents=True, exist_ok=False)
    for dpath in (reports_root, nip_dir, report_dir):
        try:
            os.chmod(dpath, 0o700)
        except OSError:
            pass
    for fname, content in (
        ("report.json", report.model_dump_json(indent=2) + "\n"),
        ("report.md", markdown),
        ("report.html", html_text),
    ):
        fpath = report_dir / fname
        fpath.write_text(content, encoding="utf-8")
        try:
            os.chmod(fpath, 0o600)
        except OSError:
            pass
    snapshot_payload = {
        "mf_company": mf_company.model_dump(mode="json", by_alias=True),
        "mf_source": mf_source_raw.model_dump(mode="json"),
        "krs_outcome": krs_outcome.model_dump(mode="json") if krs_outcome is not None else None,
    }
    snap_id_path = report_dir / "snapshot_identity.json"
    snap_id_path.write_text(
        json.dumps(snapshot_payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    try:
        snap_id_path.chmod(0o600)
    except OSError:
        pass

    secondary_error_code = (
        krs_outcome.error_code
        if krs_outcome is not None and krs_outcome.company is None and krs_outcome.error_code
        else None
    )
    secondary_error_message = (
        krs_outcome.error_message[:500]
        if krs_outcome is not None and krs_outcome.company is None and krs_outcome.error_message
        else None
    )
    record = ExecutionRecord(
        run_id=run_id,
        trigger=trigger,
        started_at=started_at,
        duration_ms=max(0, int((monotonic() - started) * 1000)),
        nip_input=raw_input[:128],
        nip=nip,
        status="success",
        completeness_status=report.completeness.status,
        supported_fields=report.completeness.supported_fields,
        uncertain_fields=report.completeness.uncertain_fields,
        unknown_fields=report.completeness.unknown_fields,
        total_fields=report.completeness.total_fields,
        sources=report.sources,
        error_code=secondary_error_code,
        error_message=secondary_error_message,
    )
    _append_log(log_path, record)
    return ReportOutcome(
        ok=True,
        report=report,
        error_code=None,
        error_message=None,
        record=record,
        html=html_text,
        markdown=markdown,
        report_dir=report_dir,
    )


def list_recent_reports(output_dir: Path, *, limit: int = 20) -> list[SavedReportSummary]:
    """Read recent persisted report summaries from `output_dir/reports` safely."""
    reports_root = output_dir / "reports"
    if not reports_root.is_dir():
        return []
    items: list[SavedReportSummary] = []
    for nip_dir in reports_root.iterdir():
        if not nip_dir.is_dir() or _SAFE_NIP_RE.fullmatch(nip_dir.name) is None:
            continue
        for run_dir in nip_dir.iterdir():
            if not run_dir.is_dir() or _SAFE_RUN_ID_RE.fullmatch(run_dir.name) is None:
                continue
            json_path = run_dir / "report.json"
            if not json_path.is_file():
                continue
            try:
                report = CompanyReport.model_validate_json(json_path.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, ValueError):
                continue
            items.append(
                SavedReportSummary(
                    run_id=report.run_id,
                    nip=report.nip,
                    company_name=report.company_name,
                    generated_at=report.generated_at,
                    completeness_status=report.completeness.status,
                    supported_fields=report.completeness.supported_fields,
                    total_fields=report.completeness.total_fields,
                )
            )
    items.sort(key=lambda item: item.generated_at, reverse=True)
    return items[:limit]


def load_saved_report(output_dir: Path, nip: str, run_id: str) -> CompanyReport | None:
    """Safely load one previously saved report without allowing path traversal."""
    if _SAFE_NIP_RE.fullmatch(nip) is None or _SAFE_RUN_ID_RE.fullmatch(run_id) is None:
        return None
    json_path = output_dir / "reports" / nip / run_id / "report.json"
    if not json_path.is_file():
        return None
    try:
        return CompanyReport.model_validate_json(json_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        return None


def _md(value: object) -> str:
    text = str(value).replace("\r\n", " ").replace("\r", " ").replace("\n", " ")
    return "".join("\\" + char if char in r"\`*_{}[]<>()#+!|" else char for char in text)


def _link(label: object, url: str) -> str:
    safe_url = quote(url, safe=":/?#@&=+$,;%~.*!-_")
    return f"[{_md(label)}]({safe_url})"


def _state_label(state: EvidenceState) -> str:
    return state.upper()


def render_markdown(report: CompanyReport) -> str:
    """Render the human-readable Markdown report."""
    sources = {source.source_id: source for source in report.sources}
    labels = {fact.key: fact.label for fact in report.facts}
    missing = ", ".join(labels.get(key, key) for key in report.completeness.missing_fields)
    lines = [
        f"# {_md(report.company_name)}",
        "",
        f"- **Run ID:** {_md(report.run_id)}",
        f"- **NIP:** {_md(report.nip)}",
        f"- **Generated at:** {_md(report.generated_at.isoformat())}",
        f"- **Completeness:** {_md(report.completeness.status)} "
        f"({report.completeness.supported_fields}/{report.completeness.total_fields} supported, "
        f"{report.completeness.uncertain_fields} uncertain, {report.completeness.unknown_fields} unknown)",
        f"- **Non-supported fields:** {_md(missing) if missing else 'none'}",
        "",
        "## Company data",
        "",
        "| Field | State | Value / reason | Evidence |",
        "| --- | --- | --- | --- |",
    ]
    for fact in report.facts:
        if fact.state == "supported" and fact.value is not None:
            value = fact.value
        elif fact.value is not None and fact.reason is not None:
            value = f"{fact.value} — {fact.reason}"
        elif fact.reason is not None:
            value = fact.reason
        else:
            value = "-"
        evidence_parts: list[str] = []
        for ref in fact.evidence:
            source = sources[ref.source_id]
            evidence_parts.append(f"{_link(ref.source_id, str(source.url))}: `{_md(ref.excerpt)}`")
        evidence = "<br>".join(evidence_parts) if evidence_parts else "-"
        lines.append(
            f"| {_md(fact.label)} | **{_state_label(fact.state)}** | {_md(value)} | {evidence} |"
        )
    lines.extend(["", "## Sources"])
    for source in report.sources:
        lines.extend(
            [
                f"- **{_md(source.source_id)}** — {_link(source.title, str(source.url))}",
                f"  - Kind: {_md(source.kind)}",
                f"  - Retrieved: {_md(source.retrieved_at.isoformat())}",
            ]
        )
    lines.extend(["", "## Limitations"])
    lines.extend(f"- {_md(item)}" for item in report.limitations)
    lines.extend(
        [
            "",
            "---",
            "Generated deterministically by NIPtoCompanyBI v0.1.0. No AI model was used.",
            "",
        ]
    )
    return "\n".join(lines)


REPORT_CSS = """
:root { color-scheme: light; }
* { box-sizing: border-box; }
body { margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Arial, sans-serif;
  color: #0f172a; background: #f1f5f9; line-height: 1.5; }
.report { max-width: 1080px; margin: 0 auto; padding: 24px 20px 44px; }
.report-card { background: #ffffff; border: 1px solid #e2e8f0; border-radius: 14px; padding: 28px;
  box-shadow: 0 1px 3px rgba(15,23,42,.06); }
.eyebrow { margin: 0 0 6px; font-size: 12px; letter-spacing: .08em; text-transform: uppercase; color: #64748b; font-weight: 700; }
h1 { margin: 0 0 10px; font-size: 26px; line-height: 1.25; }
.meta { display: flex; flex-wrap: wrap; gap: 8px 20px; color: #475569; font-size: 13px; margin: 0 0 18px; }
.meta strong { color: #0f172a; }
.completeness { border: 1px solid #e2e8f0; border-radius: 10px; padding: 14px 16px; margin-bottom: 22px; background: #f8fafc; }
.completeness p { margin: 0; }
.completeness .missing { margin-top: 4px; color: #64748b; font-size: 13px; }
h2 { font-size: 16px; margin: 26px 0 10px; color: #0f172a; }
table { width: 100%; border-collapse: collapse; font-size: 14px; }
th { text-align: left; color: #64748b; font-size: 12px; text-transform: uppercase; letter-spacing: .04em; border-bottom: 1px solid #e2e8f0; padding: 8px 10px; }
td { vertical-align: top; border-bottom: 1px solid #f1f5f9; padding: 10px; }
td:first-child { font-weight: 600; width: 22%; }
td:nth-child(2) { width: 13%; }
td:nth-child(3) { width: 34%; }
.badge { display: inline-block; font-size: 11px; font-weight: 700; letter-spacing: .03em; padding: 3px 8px; border-radius: 999px; }
.state-supported { color: #166534; background: #dcfce7; }
.state-uncertain { color: #92400e; background: #fef3c7; }
.state-unknown { color: #475569; background: #e2e8f0; }
.muted { color: #64748b; font-size: 13px; }
.evidence { font-size: 12px; color: #475569; overflow-wrap: anywhere; }
.evidence code, td code { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 12px; background: #f1f5f9; padding: 1px 4px; border-radius: 4px; }
a { color: #1d4ed8; text-decoration: none; }
a:hover { text-decoration: underline; }
.sources { margin: 0; padding-left: 18px; }
.sources li { margin-bottom: 8px; }
.limitations { margin: 0; padding-left: 18px; color: #475569; font-size: 14px; }
.footer { margin-top: 24px; padding-top: 14px; border-top: 1px solid #f1f5f9; color: #64748b; font-size: 12px; }
@media print { body { background: #fff; } .report { padding: 0; } .report-card { border: none; box-shadow: none; padding: 0; } }
""".strip()


def _badge(state: EvidenceState) -> str:
    return f'<span class="badge state-{state}">{_state_label(state)}</span>'


def render_html_fragment(report: CompanyReport) -> str:
    """Render the escaped report body, suitable for embedding or standalone wrapping."""
    escape = html.escape
    sources = {source.source_id: source for source in report.sources}
    labels = {fact.key: fact.label for fact in report.facts}
    missing = ", ".join(labels.get(key, key) for key in report.completeness.missing_fields)
    rows: list[str] = []
    for fact in report.facts:
        if fact.state == "supported" and fact.value is not None:
            if fact.key == "website" and fact.value.startswith(("http://", "https://")):
                value_html = (
                    f'<a href="{escape(fact.value, quote=True)}" target="_blank" '
                    f'rel="noreferrer"><strong>{escape(fact.value)}</strong></a>'
                )
            else:
                value_html = f"<strong>{escape(fact.value)}</strong>"
        else:
            value_html = f'<span class="muted">{escape(fact.reason or "Unknown")}</span>'
            if fact.value is not None:
                value_html = f"<strong>{escape(fact.value)}</strong><br>{value_html}"
        evidence_parts: list[str] = []
        for ref in fact.evidence:
            source = sources[ref.source_id]
            evidence_parts.append(
                f'<a href="{escape(str(source.url), quote=True)}" target="_blank" '
                f'rel="noreferrer">{escape(ref.source_id)}</a>: '
                f"<code>{escape(ref.excerpt)}</code>"
            )
        evidence_html = "<br>".join(evidence_parts) if evidence_parts else "—"
        rows.append(
            "<tr>"
            f"<td>{escape(fact.label)}</td>"
            f"<td>{_badge(fact.state)}</td>"
            f"<td>{value_html}</td>"
            f'<td class="evidence">{evidence_html}</td>'
            "</tr>"
        )
    source_items = []
    for source in report.sources:
        source_items.append(
            "<li>"
            f"<strong>{escape(source.source_id)}</strong> — "
            f'<a href="{escape(str(source.url), quote=True)}" target="_blank" rel="noreferrer">'
            f"{escape(source.title)}</a><br>"
            f'<span class="muted">Kind: {escape(source.kind)} · '
            f"Retrieved: {escape(source.retrieved_at.isoformat())}</span>"
            "</li>"
        )
    limitation_items = "".join(f"<li>{escape(item)}</li>" for item in report.limitations)
    missing_html = f'<p class="missing">Non-supported: {escape(missing)}</p>' if missing else ""
    return (
        '<div class="report"><div class="report-card">'
        '<p class="eyebrow">NIPtoCompanyBI · deterministic company report</p>'
        f"<h1>{escape(report.company_name)}</h1>"
        '<div class="meta">'
        f"<span><strong>NIP:</strong> {escape(report.nip)}</span>"
        f"<span><strong>Generated:</strong> {escape(report.generated_at.isoformat())}</span>"
        f"<span><strong>Run ID:</strong> {escape(report.run_id)}</span>"
        "</div>"
        '<div class="completeness">'
        f"<p><strong>Completeness: {escape(report.completeness.status)}</strong> — "
        f"{report.completeness.supported_fields}/{report.completeness.total_fields} supported · "
        f"{report.completeness.uncertain_fields} uncertain · "
        f"{report.completeness.unknown_fields} unknown</p>"
        f"{missing_html}</div>"
        "<h2>Company data</h2>"
        "<table><thead><tr><th>Field</th><th>State</th><th>Value / reason</th><th>Evidence</th></tr></thead>"
        f"<tbody>{''.join(rows)}</tbody></table>"
        "<h2>Sources</h2>"
        f'<ul class="sources">{"".join(source_items)}</ul>'
        "<h2>Limitations</h2>"
        f'<ul class="limitations">{limitation_items}</ul>'
        '<p class="footer">Generated deterministically by NIPtoCompanyBI v0.1.0. No AI model was used. '
        "SUPPORTED = verified from cited registry source; UNCERTAIN = conflict or risk flag; "
        "UNKNOWN = not available from queried sources.</p>"
        "</div></div>"
    )


def render_html(report: CompanyReport) -> str:
    """Render a standalone HTML report."""
    return (
        "<!doctype html>\n"
        '<html lang="en">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{html.escape(report.company_name)} — NIP {html.escape(report.nip)} — Company Report</title>\n"
        f"<style>{REPORT_CSS}</style>\n"
        "</head>\n<body>\n"
        f"{render_html_fragment(report)}"
        "\n</body>\n</html>\n"
    )
