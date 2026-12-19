"""Deterministic Polish public-registry lookups (MF VAT register + KRS Open API)."""

from __future__ import annotations

import json
import re
import ssl
from datetime import UTC, date, datetime
from typing import Any, Literal
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl,
    StrictStr,
    ValidationError,
    field_validator,
)

from company_bi.models import (
    KRS,
    NIP,
    REGON,
    CompanyIdentity,
    EvidenceRef,
    Fact,
    Source,
    Text,
)
from company_bi.nip import validate_nip

_MF_API = "https://wykazpodatnikowvat.mf.gov.pl/api/search/nip"
_API = _MF_API
_KRS_API = "https://api-krs.ms.gov.pl/api/krs/OdpisAktualny"
_TIMEOUT_SECONDS = 10
_HEADERS = {"Accept": "application/json", "User-Agent": "company-bi/0.1"}
_STDLIB_URLOPEN = urlopen


def _build_ssl_context() -> ssl.SSLContext:
    try:
        import certifi

        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


_SSL_CONTEXT = _build_ssl_context()


def _open_url(request: Request, timeout: float) -> Any:
    # Keep 2-arg calls when tests monkeypatch company_bi.registry.urlopen;
    # otherwise supply certifi's CA bundle so standalone uv Python verifies gov.pl TLS chains.
    if urlopen is _STDLIB_URLOPEN:
        return urlopen(request, timeout=timeout, context=_SSL_CONTEXT)
    return urlopen(request, timeout=timeout)


class RegistryLookupError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class RegistryCompany(BaseModel):
    """Subset of the MF VAT-register subject payload used deterministically."""

    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    name: Text
    nip: NIP
    regon: REGON | None = None
    krs: KRS | None = None
    working_address: StrictStr | None = Field(default=None, alias="workingAddress")
    residence_address: StrictStr | None = Field(default=None, alias="residenceAddress")
    vat_status: StrictStr | None = Field(default=None, alias="statusVat")
    registration_date: date | None = Field(default=None, alias="registrationLegalDate")
    removal_date: date | None = Field(default=None, alias="removalDate")
    removal_basis: StrictStr | None = Field(default=None, alias="removalBasis")
    restoration_date: date | None = Field(default=None, alias="restorationDate")

    @field_validator(
        "regon",
        "krs",
        "working_address",
        "residence_address",
        "vat_status",
        "registration_date",
        "removal_date",
        "removal_basis",
        "restoration_date",
        mode="before",
    )
    @classmethod
    def blank_optional_to_none(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value


class _Result(BaseModel):
    subject: RegistryCompany | None


class _Response(BaseModel):
    result: _Result


class KrsProceeding(BaseModel):
    """Structured KRS section 6 proceeding (active vs concluded/historical)."""

    category: Literal["bankruptcy", "liquidation", "restructuring", "suspension", "other"]
    status: Literal["active", "historical"]
    label: str
    source_field: str
    event_date: str | None = None
    end_date: str | None = None
    trustee: str | None = None
    details: str | None = None


class KrsCompany(BaseModel):
    """Structured subset extracted deterministically from KRS Open API OdpisAktualny."""

    model_config = ConfigDict(extra="ignore")

    register_type: Literal["P", "S"]
    krs: KRS
    nip: str | None = None
    regon: str | None = None
    legal_name: str | None = None
    legal_form: str | None = None
    krs_registration_date: date | None = None
    last_entry_date: date | None = None
    last_entry_no: int | None = None
    snapshot_date: date | None = None
    registry_court: str | None = None
    city: str | None = None
    voivodeship: str | None = None
    address: str | None = None
    website: str | None = None
    share_capital: str | None = None
    primary_pkd: str | None = None
    secondary_pkd_count: int = 0
    secondary_pkd_sample: list[str] = Field(default_factory=list)
    organization_purpose: str | None = None
    latest_financial_filing: str | None = None
    management_body: str | None = None
    representation_rule: str | None = None
    dzial6_flags: list[str] = Field(default_factory=list)
    dzial6_proceedings: list[KrsProceeding] = Field(default_factory=list)
    dzial6_mergers: bool = False


class KrsLookupOutcome(BaseModel):
    """Non-throwing outcome for secondary KRS enrichment."""

    company: KrsCompany | None = None
    source: Source | None = None
    error_code: str | None = None
    error_message: str | None = None


def _clean_str(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = re.sub(r"\s+", " ", value).strip()
    return cleaned or None


def _parse_pl_date(value: object) -> date | None:
    text = _clean_str(value)
    if text is None:
        return None
    for fmt in ("%d.%m.%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def _format_pkd_item(item: object) -> str | None:
    if not isinstance(item, dict):
        return None
    parts = [
        part
        for key in ("kodDzial", "kodKlasa", "kodPodklasa")
        if (part := _clean_str(item.get(key))) is not None
    ]
    code = ".".join(parts)
    opis = _clean_str(item.get("opis"))
    if code and opis:
        return f"{code} — {opis}"
    return code or opis


def _format_krs_address(adres: object) -> str | None:
    if not isinstance(adres, dict):
        return None
    street = _clean_str(adres.get("ulica"))
    house = _clean_str(adres.get("nrDomu"))
    flat = _clean_str(adres.get("nrLokalu"))
    postal = _clean_str(adres.get("kodPocztowy"))
    city = _clean_str(adres.get("miejscowosc"))

    number = house or ""
    if house and flat:
        number = f"{house}/{flat}"
    street_part = " ".join(part for part in (street, number) if part).strip()
    city_part = " ".join(part for part in (postal, city) if part).strip()
    parts = [part for part in (street_part, city_part) if part]
    return ", ".join(parts) if parts else None


def _as_dict(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _extract_management(dzial2: object) -> tuple[str | None, str | None]:
    """Extract governance body structure and roles (never unmasked/masked personal IDs)."""
    section = _as_dict(dzial2)
    parts: list[str] = []
    rep_rule: str | None = None
    for key in ("reprezentacja", "organNadzoru"):
        body = section.get(key)
        bodies = body if isinstance(body, list) else ([body] if body is not None else [])
        for item in bodies:
            item_dict = _as_dict(item)
            organ = _clean_str(item_dict.get("nazwaOrganu"))
            if key == "reprezentacja" and rep_rule is None:
                rep_rule = _clean_str(item_dict.get("sposobReprezentacji"))
            sklad = item_dict.get("sklad")
            members = sklad if isinstance(sklad, list) else []
            roles: list[str] = []
            for member in members:
                role = _clean_str(_as_dict(member).get("funkcjaWOrganie"))
                if role and role not in roles:
                    roles.append(role)
            if organ and roles:
                parts.append(f"{organ} ({len(members)}): {', '.join(roles)}")
            elif organ and members:
                parts.append(f"{organ} ({len(members)} members)")
            elif organ:
                parts.append(organ)
    return ("; ".join(dict.fromkeys(parts)) or None), rep_rule


def _as_items(value: object) -> list[dict[str, Any]]:
    if isinstance(value, list):
        return [v for v in value if isinstance(v, dict)]
    if isinstance(value, dict) and value:
        return [value]
    return []


def _extract_trustee_label(raw_trustees: object) -> str | None:
    names: list[str] = []
    for item in _as_items(raw_trustees):
        org_name = _clean_str(item.get("nazwa"))
        if org_name:
            names.append(org_name)
        elif item.get("nazwisko") or item.get("imiona"):
            # Do not expose personal names of natural-person court officers
            names.append("syndyk ustanowiony")
    return ", ".join(dict.fromkeys(names)) or None


def _parse_dzial6_proceedings(
    dzial6: dict[str, Any],
) -> tuple[list[str], list[KrsProceeding], bool]:
    """Parse KRS section 6 entries into dated active/historical proceedings without raw API keys."""
    dzial6_mergers = dzial6.get("polaczeniePodzialPrzeksztalcenie") not in (
        None,
        {},
        [],
        "",
        False,
    )
    active_flags: list[str] = []
    proceedings: list[KrsProceeding] = []

    for item in _as_items(dzial6.get("postepowanieUpadlosciowe")):
        info = _as_dict(item.get("informacjaOOgloszeniuUpadlosci"))
        dt = _parse_pl_date(info.get("data") or item.get("data"))
        end_info = _as_dict(item.get("opisZakonczeniaProcesuUpadlosci"))
        end_dt = _parse_pl_date(end_info.get("data") or item.get("dataZakonczenia"))
        end_desc = _clean_str(
            end_info.get("opis") or end_info.get("opisZakonczeniaProcesuUpadlosci")
        )
        concluded = bool(end_info) or end_dt is not None or end_desc is not None
        sygn = _clean_str(info.get("sygnatura"))
        trustee = _extract_trustee_label(item.get("daneSyndyka"))
        if not concluded:
            active_flags.append("postepowanieUpadlosciowe")
        proceedings.append(
            KrsProceeding(
                category="bankruptcy",
                status="historical" if concluded else "active",
                label="Upadłość" if not concluded else "Upadłość (zakończona)",
                source_field="KRS dział 6 — ogłoszenie upadłości",
                event_date=dt.isoformat() if dt else None,
                end_date=end_dt.isoformat() if end_dt else None,
                trustee=trustee,
                details=(
                    f"sygn. {sygn}"
                    if sygn and not end_desc
                    else (f"{end_desc}; sygn. {sygn}" if end_desc and sygn else end_desc)
                ),
            )
        )

    for item in _as_items(dzial6.get("likwidacja")):
        open_info = _as_dict(item.get("otwarcieLikwidacji"))
        dt = _parse_pl_date(
            open_info.get("data") or item.get("dataOtwarciaLikwidacji") or item.get("data")
        )
        end_info = _as_dict(item.get("zakonczenieLikwidacji"))
        end_dt = _parse_pl_date(end_info.get("data") or item.get("dataZakonczeniaLikwidacji"))
        concluded = bool(end_info) or end_dt is not None or bool(item.get("uchylenieLikwidacji"))
        if not concluded:
            active_flags.append("likwidacja")
        proceedings.append(
            KrsProceeding(
                category="liquidation",
                status="historical" if concluded else "active",
                label="Likwidacja" if not concluded else "Likwidacja (zakończona)",
                source_field="KRS dział 6 — likwidacja",
                event_date=dt.isoformat() if dt else None,
                end_date=end_dt.isoformat() if end_dt else None,
            )
        )

    restruct_keys = (
        "postepowanieRestrukturyzacyjneNaprawczePrzymusowaRestrukturyzacjaUporzadkowanaLikwidacja",
        "postepowanieUkladowe",
    )
    for rkey in restruct_keys:
        for item in _as_items(dzial6.get(rkey)):
            open_info = _as_dict(
                item.get(
                    "otwarciePostepowaniaRestrukturyzacyjnegoNaprawczego"
                    "PrzymusowejRestrukturyzacjiUporzadkowanejLikwidacji"
                )
                or item.get("otwarciePostepowaniaUkladowego")
            )
            open_dt = _parse_pl_date(
                open_info.get("data")
                or open_info.get("dataNadaniaKlauzuliWykonalnosci")
                or item.get("dataOtwarcia")
            )
            end_info = _as_dict(
                item.get(
                    "zakonczeniePostepowaniaRestrukturyzacyjnegoNaprawczego"
                    "PrzymusowejRestrukturyzacjiUporzadkowanejLikwidacji"
                )
                or item.get("zakonczeniePostepowaniaUkladowego")
            )
            end_dt = _parse_pl_date(end_info.get("data") or item.get("dataZakonczenia"))
            end_desc = _clean_str(end_info.get("opis"))
            revoked_info = _as_dict(item.get("uchylenieUkladu"))
            revoked_dt = _parse_pl_date(
                revoked_info.get("dataNadaniaKlauzuliWykonalnosci") or revoked_info.get("data")
            )
            concluded = bool(end_info) or end_dt is not None or end_desc is not None
            revoked_note = f"uchylenie układu {revoked_dt.isoformat()}" if revoked_dt else None
            details_parts = [p for p in (end_desc, revoked_note) if p]
            if not concluded:
                active_flags.append("postepowanieRestrukturyzacyjne")
            proceedings.append(
                KrsProceeding(
                    category="restructuring",
                    status="historical" if concluded else "active",
                    label="Restrukturyzacja" if not concluded else "Restrukturyzacja (zakończona)",
                    source_field="KRS dział 6 — postępowanie restrukturyzacyjne",
                    event_date=open_dt.isoformat() if open_dt else None,
                    end_date=end_dt.isoformat() if end_dt else None,
                    details="; ".join(details_parts) or None,
                )
            )

    for item in _as_items(dzial6.get("zawieszenieWznowienie")):
        susp_dt = _parse_pl_date(item.get("dataZawieszenia"))
        res_dt = _parse_pl_date(item.get("dataWznowienia"))
        concluded = res_dt is not None and (susp_dt is None or res_dt >= susp_dt)
        if not concluded:
            active_flags.append("zawieszenieWznowienie")
        proceedings.append(
            KrsProceeding(
                category="suspension",
                status="historical" if concluded else "active",
                label=(
                    "Zawieszenie działalności (wznowiona)"
                    if concluded
                    else "Zawieszenie działalności"
                ),
                source_field="KRS dział 6 — zawieszenie działalności",
                event_date=susp_dt.isoformat() if susp_dt else None,
                end_date=res_dt.isoformat() if res_dt else None,
            )
        )

    known_keys = {
        "polaczeniePodzialPrzeksztalcenie",
        "postepowanieUpadlosciowe",
        "likwidacja",
        *restruct_keys,
        "zawieszenieWznowienie",
    }
    for key, value in dzial6.items():
        if key not in known_keys and value not in (None, {}, [], "", False):
            active_flags.append("other_dzial6")
            proceedings.append(
                KrsProceeding(
                    category="other",
                    status="active",
                    label="Szczególny wpis w dziale 6 KRS",
                    source_field="KRS dział 6",
                )
            )

    return list(dict.fromkeys(active_flags)), proceedings, dzial6_mergers


def _format_proceeding_summary(proc: KrsProceeding) -> str:
    prefix = "HISTORYCZNE (zakończone)" if proc.status == "historical" else "AKTYWNE"
    date_part = f" od {proc.event_date}" if proc.event_date else ""
    end_part = f" do {proc.end_date}" if proc.end_date else ""
    extras: list[str] = []
    if proc.trustee:
        extras.append(f"syndyk: {proc.trustee}")
    if proc.details:
        extras.append(proc.details)
    extra_str = f" ({'; '.join(extras)})" if extras else ""
    return f"{prefix} — {proc.label}{date_part}{end_part}{extra_str} (źródło: {proc.source_field})"


def build_registry_activity_status(
    mf: RegistryCompany,
    mf_source_id: str,
    krs_data: KrsCompany | None,
    krs_source_id: str | None,
) -> tuple[list[str], list[tuple[str, str, object]], bool, list[str]]:
    """Build dated, human-readable VAT + KRS status lines with active vs historical separation."""
    parts: list[str] = []
    refs: list[tuple[str, str, object]] = []
    has_active_risk = False
    active_alerts: list[str] = []

    if mf.vat_status:
        parts.append(f"VAT: {mf.vat_status}")
        refs.append((mf_source_id, "Wykaz VAT MF (statusVat)", mf.vat_status))

    if mf.removal_date:
        restored = mf.restoration_date is not None and mf.restoration_date >= mf.removal_date
        basis_txt = f", {mf.removal_basis}" if mf.removal_basis else ""
        if not restored:
            has_active_risk = True
            msg = (
                f"AKTYWNE — Wykreślenie z rejestru VAT od {mf.removal_date.isoformat()}"
                f"{basis_txt} (źródło: Wykaz VAT MF — data wykreślenia)"
            )
            parts.append(msg)
            active_alerts.append(msg)
            refs.append(
                (mf_source_id, "Wykaz VAT MF (data wykreślenia)", mf.removal_date.isoformat())
            )
        else:
            rest_iso = mf.restoration_date.isoformat() if mf.restoration_date else ""
            parts.append(
                f"HISTORYCZNE (zakończone) — Wykreślenie z VAT {mf.removal_date.isoformat()}, "
                f"przywrócono {rest_iso} (źródło: Wykaz VAT MF — data przywrócenia)"
            )
            refs.append((mf_source_id, "Wykaz VAT MF (data przywrócenia)", rest_iso))

    if krs_data and krs_source_id:
        active_procs = [p for p in krs_data.dzial6_proceedings if p.status == "active"]
        hist_procs = [p for p in krs_data.dzial6_proceedings if p.status == "historical"]
        # Backward compatibility for manually constructed KrsCompany(dzial6_flags=...)
        if not active_procs and krs_data.dzial6_flags:
            has_active_risk = True
            msg = "AKTYWNE — Aktywne postępowanie w dziale 6 KRS (źródło: KRS dział 6)"
            parts.append(msg)
            active_alerts.append(msg)
            refs.append((krs_source_id, "KRS dział 6", list(krs_data.dzial6_flags)))
        for proc in active_procs:
            has_active_risk = True
            msg = _format_proceeding_summary(proc)
            parts.append(msg)
            active_alerts.append(msg)
            refs.append((krs_source_id, proc.source_field, proc.event_date or proc.label))
        if not active_procs and not krs_data.dzial6_flags and krs_data.last_entry_date:
            entry_info = (
                f"KRS active entry #{krs_data.last_entry_no} "
                f"({krs_data.last_entry_date.isoformat()})"
                if krs_data.last_entry_no is not None
                else f"KRS active entry ({krs_data.last_entry_date.isoformat()})"
            )
            if krs_data.dzial6_mergers:
                entry_info += "; M&A/transformation history in KRS dzial6"
            parts.append(entry_info)
            refs.append(
                (
                    krs_source_id,
                    "KRS nagłówek (data ostatniego wpisu)",
                    krs_data.last_entry_date.isoformat(),
                )
            )
        for proc in hist_procs:
            parts.append(_format_proceeding_summary(proc))
            refs.append(
                (
                    krs_source_id,
                    proc.source_field,
                    proc.end_date or proc.event_date or proc.label,
                )
            )

    return parts, refs, has_active_risk, active_alerts


def _parse_krs_odpis(
    raw_body: bytes, *, expected_krs: str, register_type: Literal["P", "S"]
) -> KrsCompany:
    payload = json.loads(raw_body.decode("utf-8"))
    if not isinstance(payload, dict) or not isinstance(payload.get("odpis"), dict):
        raise ValueError("KRS payload missing odpis object")
    odpis = _as_dict(payload.get("odpis"))
    naglowek = _as_dict(odpis.get("naglowekA"))
    dane = _as_dict(odpis.get("dane"))
    dzial1 = _as_dict(dane.get("dzial1"))
    dzial2 = _as_dict(dane.get("dzial2"))
    dzial3 = _as_dict(dane.get("dzial3"))
    dzial6 = _as_dict(dane.get("dzial6"))
    management_body, representation_rule = _extract_management(dzial2)

    numer_krs = _clean_str(naglowek.get("numerKRS")) or expected_krs
    if numer_krs != expected_krs:
        raise RegistryLookupError(
            "KRS_IDENTITY_MISMATCH",
            f"KRS API returned {numer_krs} instead of requested {expected_krs}",
        )

    podmiot = _as_dict(dzial1.get("danePodmiotu"))
    ids = _as_dict(podmiot.get("identyfikatory"))
    siedziba_adres = _as_dict(dzial1.get("siedzibaIAdres"))
    siedziba = _as_dict(siedziba_adres.get("siedziba"))
    kapital = _as_dict(dzial1.get("kapital"))
    zakladowy = _as_dict(kapital.get("wysokoscKapitaluZakladowego"))
    cap_val = _clean_str(zakladowy.get("wartosc"))
    cap_cur = _clean_str(zakladowy.get("waluta"))
    share_capital = f"{cap_val} {cap_cur}".strip() if cap_val and cap_cur else cap_val

    przedmiot = _as_dict(dzial3.get("przedmiotDzialalnosci"))
    main_pkd_list = przedmiot.get("przedmiotPrzewazajacejDzialalnosci")
    primary_pkd: str | None = None
    if isinstance(main_pkd_list, list) and main_pkd_list:
        primary_pkd = _format_pkd_item(main_pkd_list[0])

    other_pkd_raw = przedmiot.get("przedmiotPozostalejDzialalnosci")
    other_pkd_items: list[str] = []
    if isinstance(other_pkd_raw, list):
        for item in other_pkd_raw:
            formatted = _format_pkd_item(item)
            if formatted:
                other_pkd_items.append(formatted)

    cel_dict = _as_dict(dzial3.get("celDzialaniaOrganizacji"))
    org_purpose = _clean_str(cel_dict.get("celDzialania"))

    wzmianki = _as_dict(dzial3.get("wzmiankiOZlozonychDokumentach"))
    filings = wzmianki.get("wzmiankaOZlozeniuRocznegoSprawozdaniaFinansowego")
    latest_filing: str | None = None
    if isinstance(filings, list) and filings:
        last_filing = filings[-1]
        if isinstance(last_filing, dict):
            period = _clean_str(last_filing.get("zaOkresOdDo"))
            filed_on = _clean_str(last_filing.get("dataZlozenia"))
            if period and filed_on:
                latest_filing = f"{period} (filed {filed_on})"
            else:
                latest_filing = period or filed_on

    dzial6_flags, dzial6_proceedings, dzial6_mergers = _parse_dzial6_proceedings(dzial6)

    last_entry_no = naglowek.get("numerOstatniegoWpisu")
    if not isinstance(last_entry_no, int) or isinstance(last_entry_no, bool):
        last_entry_no = None

    return KrsCompany(
        register_type=register_type,
        krs=numer_krs,
        nip=_clean_str(ids.get("nip")),
        regon=_clean_str(ids.get("regon")),
        legal_name=_clean_str(podmiot.get("nazwa")),
        legal_form=_clean_str(podmiot.get("formaPrawna")),
        krs_registration_date=_parse_pl_date(naglowek.get("dataRejestracjiWKRS")),
        last_entry_date=_parse_pl_date(naglowek.get("dataOstatniegoWpisu")),
        last_entry_no=last_entry_no,
        snapshot_date=_parse_pl_date(naglowek.get("stanZDnia")),
        registry_court=_clean_str(naglowek.get("oznaczenieSaduDokonujacegoOstatniegoWpisu")),
        city=_clean_str(siedziba.get("miejscowosc")),
        voivodeship=_clean_str(siedziba.get("wojewodztwo")),
        address=_format_krs_address(siedziba_adres.get("adres")),
        website=_clean_str(siedziba_adres.get("adresStronyInternetowej")),
        share_capital=share_capital,
        primary_pkd=primary_pkd,
        secondary_pkd_count=len(other_pkd_items),
        secondary_pkd_sample=other_pkd_items[:5],
        organization_purpose=org_purpose,
        latest_financial_filing=latest_filing,
        management_body=management_body,
        representation_rule=representation_rule,
        dzial6_flags=dzial6_flags,
        dzial6_proceedings=dzial6_proceedings,
        dzial6_mergers=dzial6_mergers,
    )


def lookup_krs_company(krs: str) -> KrsLookupOutcome:
    """Fetch KRS Open API current extract (`rejestr=P`, falling back to `S` on 404)."""
    if re.fullmatch(r"[0-9]{10}", krs) is None:
        return KrsLookupOutcome(
            error_code="KRS_INVALID_NUMBER",
            error_message="KRS number is not 10 ASCII digits.",
        )

    last_not_found_source: Source | None = None
    for register_type in ("P", "S"):
        reg_literal: Literal["P", "S"] = register_type
        url = f"{_KRS_API}/{krs}?rejestr={register_type}&format=json"
        request = Request(url, headers=_HEADERS)
        try:
            with _open_url(request, timeout=_TIMEOUT_SECONDS) as response:
                body = response.read()
        except HTTPError as error:
            if error.code == 404:
                retrieved_at = datetime.now(UTC)
                last_not_found_source = Source(
                    source_id=f"krs-{register_type.lower()}-{krs}-{retrieved_at.strftime('%Y%m%dT%H%M%S%fZ')}",
                    url=HttpUrl(url),
                    title=f"KRS Open API (Rejestr {register_type})",
                    retrieved_at=retrieved_at,
                )
                continue
            return KrsLookupOutcome(
                error_code="KRS_HTTP_ERROR",
                error_message=f"KRS Open API returned HTTP {error.code}.",
            )
        except (URLError, TimeoutError, OSError):
            return KrsLookupOutcome(
                error_code="KRS_NETWORK_ERROR",
                error_message="KRS Open API request failed due to a network or timeout error.",
            )

        retrieved_at = datetime.now(UTC)
        source = Source(
            source_id=f"krs-{register_type.lower()}-{krs}-{retrieved_at.strftime('%Y%m%dT%H%M%S%fZ')}",
            url=HttpUrl(url),
            title=f"Ministerstwo Sprawiedliwości — KRS Open API (Rejestr {register_type})",
            retrieved_at=retrieved_at,
        )
        try:
            company = _parse_krs_odpis(body, expected_krs=krs, register_type=reg_literal)
        except RegistryLookupError as error:
            return KrsLookupOutcome(
                source=source,
                error_code=error.code,
                error_message=str(error),
            )
        except (UnicodeDecodeError, json.JSONDecodeError, ValidationError, ValueError):
            return KrsLookupOutcome(
                source=source,
                error_code="KRS_INVALID_RESPONSE",
                error_message="KRS Open API returned an unreadable or invalid JSON structure.",
            )
        return KrsLookupOutcome(company=company, source=source)

    return KrsLookupOutcome(
        source=last_not_found_source,
        error_code="KRS_NOT_FOUND",
        error_message=f"KRS {krs} was not found in KRS registers P or S.",
    )


def lookup_registry_company(nip: str, as_of: date) -> tuple[RegistryCompany | None, Source]:
    """Fetch one MF VAT-register snapshot; return mapped fields and source metadata."""
    nip = validate_nip(nip)
    url = f"{_MF_API}/{nip}?date={as_of.isoformat()}"
    request = Request(url, headers={"Accept": "application/json"})
    try:
        with _open_url(request, timeout=_TIMEOUT_SECONDS) as response:
            body = response.read()
    except HTTPError as error:
        raise RegistryLookupError(
            "REGISTRY_HTTP_ERROR", f"MF registry returned HTTP {error.code}"
        ) from error
    except (URLError, TimeoutError, OSError) as error:
        raise RegistryLookupError(
            "REGISTRY_NETWORK_ERROR", "MF registry request failed due to a network or timeout error"
        ) from error
    retrieved_at = datetime.now(UTC)
    try:
        result = _Response.model_validate_json(body).result
    except ValidationError as error:
        raise RegistryLookupError(
            "REGISTRY_INVALID_RESPONSE", "MF registry returned invalid JSON or identity structure"
        ) from error
    source = Source(
        source_id=f"mf-vat-{nip}-{retrieved_at.strftime('%Y%m%dT%H%M%S%fZ')}",
        url=HttpUrl(url),
        title="Ministerstwo Finansów — Wykaz podatników VAT",
        retrieved_at=retrieved_at,
    )
    subject = result.subject
    if subject is None:
        return None, source
    if subject.nip != nip:
        raise RegistryLookupError(
            "REGISTRY_IDENTITY_MISMATCH",
            "MF registry returned a different NIP; no identity selected",
        )
    return subject, source


def _field_fact(value: str | None, source_id: str, missing_reason: str) -> Fact[Text]:
    if value is None or not value.strip():
        return Fact[Text](state="unknown", reason=missing_reason)
    return Fact[Text](
        state="supported",
        value=value,
        evidence=[EvidenceRef(source_id=source_id, excerpt=json.dumps(value, ensure_ascii=False))],
    )


def lookup_company(nip: str, as_of: date) -> tuple[CompanyIdentity | None, Source]:
    """Resolve the legal identity anchor used by existing resolve/research/batch commands."""
    subject, source = lookup_registry_company(nip, as_of)
    if subject is None:
        return None, source
    address = subject.working_address or subject.residence_address
    try:
        identity = CompanyIdentity(
            nip=subject.nip,
            legal_name=_field_fact(
                subject.name, source.source_id, "Registry did not provide a legal name"
            ),
            krs=_field_fact(subject.krs, source.source_id, "Registry did not provide KRS"),
            regon=_field_fact(subject.regon, source.source_id, "Registry did not provide REGON"),
            registered_address=_field_fact(
                address,
                source.source_id,
                "Registry did not provide a registration address",
            ),
            registered_city=Fact[Text](
                state="unknown",
                reason="Registry provides no separate city field; no city inferred from address",
            ),
            website=Fact[HttpUrl](
                state="unknown",
                reason="This registry supplies no website; no website verification performed",
            ),
            resolved_at=datetime.now(UTC),
        )
    except ValidationError as error:
        raise RegistryLookupError(
            "REGISTRY_INVALID_RESPONSE", "MF registry returned invalid legal identity fields"
        ) from error
    return identity, source
