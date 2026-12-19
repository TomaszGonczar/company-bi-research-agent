"""Offline regression tests for v0.5.1 post-audit fixes using archived snippets."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import HttpUrl
from pydantic_ai.models.function import FunctionModel

from company_bi import bi_sources
from company_bi.bi_gate import (
    _verify_event_deterministically,
    _verify_financial_item_deterministically,
    _verify_general_claim_deterministically,
    annotate_stale_financial_items,
    apply_synthesis_verdicts,
    build_verified_fact_registry,
    detect_newer_full_year_in_sources,
)
from company_bi.bi_models import (
    BatchSynthesisVerificationDraft,
    ExtractedClaim,
    ExtractedEvent,
    ExtractedFinancial,
    ExtractionDraft,
    FinancialItem,
    SynthesisItem,
    SynthesisVerdict,
)
from company_bi.bi_pipeline import _build_corpus_prompt, _verify_extraction, generate_bi_report
from company_bi.bi_render import render_bi_markdown
from company_bi.bi_sources import FetchError
from company_bi.models import EvidenceRef, Source
from company_bi.registry import KrsCompany, KrsLookupOutcome, RegistryCompany, _parse_krs_odpis
from company_bi.report import generate_report


def _async_list(val: Any) -> Any:
    async def _coro() -> Any:
        return val

    return _coro()


def _install_registry_payload_mock(
    monkeypatch: pytest.MonkeyPatch, mf_payload: dict[str, Any], krs_payload: dict[str, Any]
) -> None:
    class _Resp:
        def __init__(self, data: dict[str, Any]) -> None:
            self._data = data

        def read(self) -> bytes:
            return json.dumps(self._data).encode("utf-8")

        def __enter__(self) -> _Resp:
            return self

        def __exit__(self, *args: object) -> None:
            return None

    def fake_urlopen(request: Any, timeout: float = 10.0, **_kwargs: Any) -> _Resp:
        _ = timeout
        url = request.full_url
        if "wykazpodatnikowvat" in url:
            return _Resp(mf_payload)
        return _Resp(krs_payload)

    monkeypatch.setattr("company_bi.registry.urlopen", fake_urlopen)


# --- Archived sanitized registry excerpts from real MF/KRS responses (2026-12-19 audit) ---

_VISTAL_MF_FIXTURE: dict[str, Any] = {
    "result": {
        "subject": {
            "name": "VISTAL GDYNIA SPÓŁKA AKCYJNA W UPADŁOŚCI",
            "nip": "5830003993",
            "statusVat": "Czynny",
            "regon": "190522969",
            "krs": "0000305753",
            "residenceAddress": "HUTNICZA 40, 81-061 GDYNIA",
            "workingAddress": None,
            "registrationLegalDate": "2025-11-21",
            "removalDate": None,
            "restorationDate": None,
        }
    }
}

_VISTAL_KRS_FIXTURE: dict[str, Any] = {
    "odpis": {
        "rodzaj": "Aktualny",
        "naglowekA": {
            "rejestr": "RejP",
            "numerKRS": "0000305753",
            "stanZDnia": "01.12.2026",
            "dataRejestracjiWKRS": "14.05.2008",
            "numerOstatniegoWpisu": 89,
            "dataOstatniegoWpisu": "29.10.2025",
        },
        "dane": {
            "dzial1": {
                "danePodmiotu": {
                    "formaPrawna": "SPÓŁKA AKCYJNA",
                    "identyfikatory": {"regon": "19052296900000", "nip": "5830003993"},
                    "nazwa": "VISTAL GDYNIA SPÓŁKA AKCYJNA W UPADŁOŚCI",
                },
                "siedzibaIAdres": {
                    "siedziba": {"wojewodztwo": "POMORSKIE", "miejscowosc": "GDYNIA"},
                    "adres": {
                        "ulica": "HUTNICZA",
                        "nrDomu": "40",
                        "kodPocztowy": "81-061",
                        "miejscowosc": "GDYNIA",
                    },
                    "adresStronyInternetowej": "WWW.VISTAL.PL",
                },
            },
            "dzial3": {
                "przedmiotDzialalnosci": {
                    "przedmiotPrzewazajacejDzialalnosci": [
                        {
                            "kodDzial": "25",
                            "kodKlasa": "11",
                            "kodPodklasa": "Z",
                            "opis": "PRODUKCJA KONSTRUKCJI METALOWYCH I ICH CZĘŚCI",
                        }
                    ]
                }
            },
            "dzial6": {
                "postepowanieUpadlosciowe": [
                    {
                        "informacjaOOgloszeniuUpadlosci": {
                            "organWydajacy": "POSTANOWIENIE SĄDU REJONOWEGO GDAŃSK-PÓŁNOC",
                            "sygnatura": "GD1G/GU/1206/2023",
                            "data": "24.10.2025",
                        },
                        "opisZakonczeniaProcesuUpadlosci": {},
                        "sposobProwadzeniaPostepowania": "UPADŁOŚĆ",
                        "daneSyndyka": [
                            {
                                "nazwa": '"JKK" SPÓŁKA Z OGRANICZONĄ ODPOWIEDZIALNOŚCIĄ',
                                "krs": {"krs": "0001033093"},
                            }
                        ],
                    }
                ],
                (
                    "postepowanieRestrukturyzacyjneNaprawczePrzymusowaRestrukturyzacja"
                    "UporzadkowanaLikwidacja"
                ): [
                    {
                        (
                            "otwarciePostepowaniaRestrukturyzacyjnegoNaprawczego"
                            "PrzymusowejRestrukturyzacjiUporzadkowanejLikwidacji"
                        ): {
                            "sygnatura": "VI GR 17/17",
                            "dataNadaniaKlauzuliWykonalnosci": "17.11.2017",
                        },
                        (
                            "zakonczeniePostepowaniaRestrukturyzacyjnegoNaprawczego"
                            "PrzymusowejRestrukturyzacjiUporzadkowanejLikwidacji"
                        ): {
                            "data": "25.07.2019",
                            "opis": "ZAKOŃCZENIE PRZEZ ZATWIERDZENIE UKŁADU",
                        },
                        "uchylenieUkladu": {
                            "sygnatura": "VI GREU 14/22",
                            "dataNadaniaKlauzuliWykonalnosci": "28.02.2023",
                        },
                    }
                ],
            },
        },
    }
}

_BLAAKES_MF_FIXTURE: dict[str, Any] = {
    "result": {
        "subject": {
            "name": "THE BLAAKE'S SPÓŁKA Z OGRANICZONĄ ODPOWIEDZIALNOŚCIĄ",
            "nip": "5253000435",
            "statusVat": "Niezarejestrowany",
            "regon": "528400788",
            "krs": "0001100123",
            "residenceAddress": "SMOLNA 13/301, 00-375 WARSZAWA",
            "workingAddress": None,
            "registrationLegalDate": "2024-07-05",
            "removalDate": "2026-03-24",
            "removalBasis": "Art. 96 ust. 9a pkt 1",
            "restorationDate": None,
        }
    }
}

_BLAAKES_KRS_FIXTURE: dict[str, Any] = {
    "odpis": {
        "rodzaj": "Aktualny",
        "naglowekA": {
            "rejestr": "RejP",
            "numerKRS": "0001100123",
            "stanZDnia": "01.12.2026",
            "dataRejestracjiWKRS": "01.04.2024",
            "numerOstatniegoWpisu": 2,
            "dataOstatniegoWpisu": "18.08.2025",
        },
        "dane": {
            "dzial1": {
                "danePodmiotu": {
                    "formaPrawna": "SPÓŁKA Z OGRANICZONĄ ODPOWIEDZIALNOŚCIĄ",
                    "identyfikatory": {"regon": "52840078800000", "nip": "5253000435"},
                    "nazwa": "THE BLAAKE'S SPÓŁKA Z OGRANICZONĄ ODPOWIEDZIALNOŚCIĄ",
                },
                "siedzibaIAdres": {
                    "siedziba": {"wojewodztwo": "MAZOWIECKIE", "miejscowosc": "WARSZAWA"},
                    "adres": {
                        "ulica": "SMOLNA",
                        "nrDomu": "13",
                        "nrLokalu": "301",
                        "kodPocztowy": "00-375",
                        "miejscowosc": "WARSZAWA",
                    },
                },
            },
            "dzial6": {
                "zawieszenieWznowienie": [{"dataZawieszenia": "14.08.2025"}],
            },
        },
    }
}


def test_p1_1_vistal_bankruptcy_and_historical_restructuring_surfaced(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Vistal: active bankruptcy (2025-10-24) and concluded restructuring separated."""
    _install_registry_payload_mock(monkeypatch, _VISTAL_MF_FIXTURE, _VISTAL_KRS_FIXTURE)
    snap = generate_report("5830003993", output_dir=tmp_path / "snap")
    assert snap.ok and snap.report is not None
    status_fact = next(f for f in snap.report.facts if f.key == "activity_status")
    assert status_fact.state == "uncertain"
    val = status_fact.value or ""
    assert "AKTYWNE — Upadłość od 2025-10-24" in val
    assert "JKK" in val
    assert "KRS dział 6" in val
    assert "HISTORYCZNE (zakończone) — Restrukturyzacja" in val
    assert "2019-07-25" in val
    # No raw camelCase KRS JSON key leakage in Snapshot text
    assert "postepowanieRestrukturyzacyjne" not in val
    assert "postepowanieUpadlosciowe" not in val
    assert snap.report.limitations[0].startswith("UWAGA STATUS PRAWNY:")

    # No-AI deterministic summary & observations
    async def empty_collect(**_kwargs: Any) -> bi_sources.CollectedSources:
        return bi_sources.CollectedSources(sources=[], texts={}, search_provider="none")

    monkeypatch.setattr("company_bi.bi_pipeline.collect_web_intelligence", empty_collect)
    bi_noai = generate_bi_report("5830003993", output_dir=tmp_path / "noai", use_ai=False)
    assert bi_noai.ok and bi_noai.report is not None
    summary = bi_noai.report.executive_summary
    assert summary.startswith("UWAGA STATUS PRAWNY:")
    assert "Upadłość od 2025-10-24" in summary
    assert "HISTORYCZNE (zakończone)" in summary
    assert bi_noai.report.key_observations
    assert "Upadłość od 2025-10-24" in bi_noai.report.key_observations[0].text

    # AI synthesis gate safeguard: even if LLM omits status, gate enforces leading alert
    krs_parsed = _parse_krs_odpis(
        json.dumps(_VISTAL_KRS_FIXTURE).encode("utf-8"),
        expected_krs="0000305753",
        register_type="P",
    )
    assert "postepowanieUpadlosciowe" in krs_parsed.dzial6_flags
    reg = build_verified_fact_registry(
        subject_nip="5830003993",
        identity_facts=bi_noai.report.identity,
        profile_sec=bi_noai.report.business_profile,
        fin_sec=bi_noai.report.financial_intelligence,
        org_sec=bi_noai.report.organizational_intelligence,
        market_sec=bi_noai.report.market_activity,
    )
    status_vf = next(vf for vf in reg if vf.fact_id == "id:activity_status")
    assert status_vf.category == "activity_status_alert"
    _stage, _vs, _acc, _rej, _rs, synth_draft, _gaps = apply_synthesis_verdicts(
        items=[
            SynthesisItem(
                item_id="exec_0",
                item_type="FACTUAL_SUMMARY",
                section="executive_summary",
                text="VISTAL GDYNIA S.A. działa w branży konstrukcji metalowych.",
                supporting_fact_ids=["id:legal_name"],
                basis_source_ids=[bi_noai.report.sources[0].source_id],
            )
        ],
        verdicts_draft=BatchSynthesisVerificationDraft(
            item_verdicts=[SynthesisVerdict(item_id="exec_0", verdict="ACCEPTED", reason="ok")]
        ),
        verifier_error=None,
        clean_gaps=[],
        registry=reg,
        company_name="VISTAL GDYNIA SPÓŁKA AKCYJNA W UPADŁOŚCI",
        nip="5830003993",
    )
    assert synth_draft.executive_summary.startswith("UWAGA STATUS PRAWNY:")
    assert "2025-10-24" in synth_draft.executive_summary


def test_p1_1_blaakes_vat_removal_and_suspension_surfaced(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """THE BLAAKE'S: VAT removal (2026-03-24) & suspension (2025-08-14) in Snapshot and BI."""
    _install_registry_payload_mock(monkeypatch, _BLAAKES_MF_FIXTURE, _BLAAKES_KRS_FIXTURE)
    snap = generate_report("5253000435", output_dir=tmp_path / "snap")
    assert snap.ok and snap.report is not None
    status_fact = next(f for f in snap.report.facts if f.key == "activity_status")
    assert status_fact.state == "uncertain"
    val = status_fact.value or ""
    assert "Wykreślenie z rejestru VAT od 2026-03-24" in val
    assert "Art. 96 ust. 9a pkt 1" in val
    assert "Zawieszenie działalności od 2025-08-14" in val
    assert "zawieszenieWznowienie" not in val
    assert "removalDate" not in val

    async def empty_collect(**_kwargs: Any) -> bi_sources.CollectedSources:
        return bi_sources.CollectedSources(sources=[], texts={}, search_provider="none")

    monkeypatch.setattr("company_bi.bi_pipeline.collect_web_intelligence", empty_collect)
    bi_noai = generate_bi_report("5253000435", output_dir=tmp_path / "noai", use_ai=False)
    assert bi_noai.ok and bi_noai.report is not None
    assert bi_noai.report.executive_summary.startswith("UWAGA STATUS PRAWNY:")
    assert "2026-03-24" in bi_noai.report.executive_summary
    assert "2025-08-14" in bi_noai.report.executive_summary


def test_p1_1_concluded_restructuring_only_stays_historical_and_supported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Concluded past restructuring alone does not trigger active distress/UNCERTAIN flag."""
    hist_krs = json.loads(json.dumps(_VISTAL_KRS_FIXTURE))
    hist_krs["odpis"]["dane"]["dzial6"].pop("postepowanieUpadlosciowe", None)
    _install_registry_payload_mock(monkeypatch, _VISTAL_MF_FIXTURE, hist_krs)
    snap = generate_report("5830003993", output_dir=tmp_path / "hist")
    assert snap.ok and snap.report is not None
    status_fact = next(f for f in snap.report.facts if f.key == "activity_status")
    assert status_fact.state == "supported"
    assert "HISTORYCZNE (zakończone) — Restrukturyzacja" in (status_fact.value or "")
    assert "AKTYWNE —" not in (status_fact.value or "")


def test_p1_2_parent_domain_with_subsidiary_privacy_page_blocked_for_lpp_retail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """LPP Retail (5832671977) must not adopt lpp.com (LPP S.A. 5831014898) as SUPPORTED website."""
    mf = RegistryCompany(
        nip="5832671977",
        name="LPP RETAIL SPÓŁKA Z OGRANICZONĄ ODPOWIEDZIALNOŚCIĄ",
        krs="0000188787",
        status_vat="Czynny",
    )
    mf_src = Source(
        source_id="mf-vat-5832671977-20261219T000000000000Z",
        title="MF VAT",
        url=HttpUrl(
            "https://wykazpodatnikowvat.mf.gov.pl/api/search/nip/5832671977?date=2026-12-19"
        ),
        retrieved_at=datetime.now(UTC),
    )
    monkeypatch.setattr("company_bi.bi_pipeline.lookup_registry_company", lambda n, d: (mf, mf_src))
    monkeypatch.setattr(
        "company_bi.bi_pipeline.lookup_krs_company",
        lambda k: KrsLookupOutcome(error_code="KRS_NONE", error_message="no krs website"),
    )
    monkeypatch.setattr(
        "company_bi.bi_sources._validate_public_url",
        lambda u: _async_list(["93.184.216.34"]),
    )

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "polityka-prywatnosci-rekrutacje-lpp-retail" in url:
            return httpx.Response(
                200,
                headers={"content-type": "text/html; charset=utf-8"},
                text=(
                    "<html><head><title>Polityka Prywatności Rekrutacje LPP Retail Sp. z o.o."
                    "</title></head><body><main>"
                    "<p>Administratorem danych jest LPP Retail Sp. z o.o. z siedzibą w Gdańsku, "
                    "NIP 5832671977, KRS 0000188787.</p>"
                    "</main></body></html>"
                ),
            )
        if url.rstrip("/") == "https://www.lpp.com":
            return httpx.Response(
                200,
                headers={"content-type": "text/html; charset=utf-8"},
                text=(
                    "<html><head><title>Oficjalna strona firmy LPP SA</title></head><body>"
                    "<main><p>LPP SA — polska firma odzieżowa.</p></main>"
                    "<footer>LPP S.A., ul. Łąkowa 39/44, Gdańsk, "
                    "NIP: 5831014898, KRS: 0000000778</footer>"
                    "</body></html>"
                ),
            )
        return httpx.Response(404, text="not found")

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))

    async def fake_search(
        _q: str, _c: httpx.AsyncClient, _limit: int
    ) -> tuple[list[bi_sources.SearchResult], str | None]:
        return [
            bi_sources.SearchResult(
                title="Polityka Prywatności Rekrutacje LPP Retail - Oficjalna strona LPP",
                url="https://www.lpp.com/polityka-prywatnosci/polityka-prywatnosci-rekrutacje-lpp-retail-sp-z-o-o",
                snippet="LPP Retail Sp. z o.o. NIP 5832671977",
            )
        ], None

    outcome = generate_bi_report(
        "5832671977",
        output_dir=tmp_path / "lpp",
        use_ai=False,
        http_client=client,
        search_fn=fake_search,
    )
    assert outcome.ok and outcome.report is not None
    site_fact = next(f for f in outcome.report.identity if f.key == "website")
    assert site_fact.state != "supported"
    assert site_fact.value != "https://www.lpp.com"
    assert "witryna podmiotu powiązanego" in (site_fact.reason or "").casefold()
    assert any(
        g.area == "Official website" and "witryna podmiotu powiązanego" in g.description.casefold()
        for g in outcome.report.information_gaps
    )


def test_p1_3_rodo_privacy_cookie_terms_and_job_ads_blocked_from_operations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """LPP Retail web-page-008 RODO/recruitment clause and templates never become SUPPORTED."""
    rodo_quote = (
        "a) przeprowadzenie postępowania rekrutacyjnego w zakresie danych wskazanych przez "
        "przepisy prawa pracy (art. 221 Kodeksu pracy) oraz podjęcie niezbędnych działań w celu "
        "zawarcia umowy z wybranym kandydatem na podstawie art. 6 ust. 1 lit. b RODO;"
    )
    bm_quote = (
        "c) przeprowadzenie analiz oraz testów predyspozycji zawodowych w celu sprawdzenia "
        "umiejętności i zdolności na wybrane stanowiska pracy za pośrednictwem dedykowanych "
        "do tego narzędzi na podstawie art. 6 ust.1 lit. a."
    )
    rodo_page_text = (
        f"Polityka Prywatności Rekrutacje LPP Retail Sp. z o.o. {rodo_quote} {bm_quote}"
    )

    for bad_field, bad_stmt, bad_quote, bad_url, bad_title, bad_text in (
        (
            "what_company_does",
            "LPP Retail prowadzi postępowania rekrutacyjne dla kandydatów.",
            rodo_quote,
            "https://www.lpp.com/polityka-prywatnosci/polityka-prywatnosci-rekrutacje-lpp-retail",
            "Polityka Prywatności Rekrutacje LPP Retail",
            rodo_page_text,
        ),
        (
            "business_model",
            "Spółka wykorzystuje narzędzia do testów predyspozycji zawodowych.",
            bm_quote,
            "https://www.example.pl/o-nas",
            "Informacje ogólne",
            rodo_page_text,
        ),
        (
            "what_company_does",
            "Firma zarządza plikami cookies przeglądarki.",
            "Polityka cookies serwisu określa zasady zapisywania plików cookies w urządzeniu.",
            "https://www.example.pl/cookies",
            "Polityka cookies",
            "Polityka cookies serwisu określa zasady zapisywania plików cookies w urządzeniu.",
        ),
        (
            "what_company_does",
            "Spółka świadczy usługi regulaminowe.",
            "Regulamin serwisu określa zasady korzystania z portalu.",
            "https://www.example.pl/regulamin",
            "Regulamin serwisu",
            "Regulamin serwisu określa zasady korzystania z portalu.",
        ),
    ):
        err = _verify_general_claim_deterministically(
            ExtractedClaim(
                field=bad_field,  # type: ignore[arg-type]
                statement=bad_stmt,
                source_ids=["web-page-008"],
                quote=bad_quote,
            ),
            source_text=bad_text,
            company_name="LPP RETAIL SP. Z O.O.",
            nip="5832671977",
            krs="0000188787",
            source_title=bad_title,
            source_url=bad_url,
        )
        assert err is not None

    # Positive control: genuine company about-page mentioning footer privacy link stays clean
    genuine_quote = "LPP Retail prowadzi sieć stacjonarnych salonów sprzedaży odzieży w Polsce."
    genuine_text = (
        f"{genuine_quote} Dowiedz się więcej o naszej ofercie. Polityka prywatności | Cookies"
    )
    assert (
        _verify_general_claim_deterministically(
            ExtractedClaim(
                field="what_company_does",
                statement="LPP Retail prowadzi stacjonarną sprzedaż odzieży w Polsce.",
                source_ids=["web-page-001"],
                quote=genuine_quote,
            ),
            source_text=genuine_text,
            company_name="LPP RETAIL SP. Z O.O.",
            nip="5832671977",
            krs="0000188787",
            source_title="O nas — LPP Retail",
            source_url="https://retail.example.pl/o-nas",
        )
        is None
    )

    # End-to-end check: rejected RODO claim must never enter synthesis or discovery questions
    mf = RegistryCompany(
        nip="5832671977",
        name="LPP RETAIL SPÓŁKA Z OGRANICZONĄ ODPOWIEDZIALNOŚCIĄ",
        krs="0000188787",
        status_vat="Czynny",
    )
    mf_src = Source(
        source_id="mf-vat-5832671977-20261219T000000000000Z",
        title="MF VAT",
        url=HttpUrl(
            "https://wykazpodatnikowvat.mf.gov.pl/api/search/nip/5832671977?date=2026-12-19"
        ),
        retrieved_at=datetime.now(UTC),
    )
    monkeypatch.setattr("company_bi.bi_pipeline.lookup_registry_company", lambda n, d: (mf, mf_src))
    monkeypatch.setattr(
        "company_bi.bi_pipeline.lookup_krs_company",
        lambda k: KrsLookupOutcome(error_code="KRS_NONE", error_message="no krs"),
    )

    async def fake_collect(**_kwargs: Any) -> bi_sources.CollectedSources:
        src = bi_sources.BISource(
            source_id="web-page-008",
            title="Polityka Prywatności Rekrutacje LPP Retail",
            url=HttpUrl(
                "https://www.lpp.com/polityka-prywatnosci/polityka-prywatnosci-rekrutacje-lpp-retail"
            ),
            retrieved_at=datetime.now(UTC),
            kind="web_page",
            full_text=True,
        )
        return bi_sources.CollectedSources(
            sources=[src], texts={"web-page-008": rodo_page_text}, search_provider="tavily"
        )

    monkeypatch.setattr("company_bi.bi_pipeline.collect_web_intelligence", fake_collect)
    draft_json = ExtractionDraft(
        business_claims=[
            ExtractedClaim(
                field="what_company_does",
                statement="LPP Retail prowadzi postępowania rekrutacyjne.",
                source_ids=["web-page-008"],
                quote=rodo_quote,
            ),
            ExtractedClaim(
                field="business_model",
                statement="Spółka sprzedaje narzędzia do testów predyspozycji kandydatów.",
                source_ids=["web-page-008"],
                quote=bm_quote,
            ),
        ]
    ).model_dump_json()

    stage_calls = 0

    def fake_build_model(_spec: object, **_kw: Any) -> tuple[Any, None, dict[str, float]]:
        async def _model_fn(_msgs: Any, _info: Any) -> Any:
            nonlocal stage_calls
            stage_calls += 1
            from pydantic_ai.messages import ModelResponse, TextPart

            if stage_calls == 1:
                return ModelResponse(parts=[TextPart(content=draft_json)])
            return ModelResponse(parts=[TextPart(content="{}")])

        return FunctionModel(_model_fn), None, {"timeout": 10.0}

    monkeypatch.setattr("company_bi.bi_pipeline._build_model", fake_build_model)
    outcome = generate_bi_report(
        "5832671977", output_dir=tmp_path / "lpp_rodo", model="openai:gpt-test", use_ai=True
    )
    assert outcome.ok and outcome.report is not None
    assert outcome.report.business_profile.what_company_does.state != "supported"
    assert all(f.state != "supported" for f in outcome.report.business_profile.business_model)
    assert "rekrutacy" not in outcome.report.executive_summary.casefold()
    assert not any("predyspozycji" in q.casefold() for q in outcome.report.discovery_questions)


def test_p1_4_aggregator_financials_headcount_and_undated_marketing() -> None:
    """P1-4: Unscoped aggregator financials, undated headcount & marketing are UNCERTAIN."""
    # 1. Aggregator revenue without scope & quote period -> UNCERTAIN
    agg_fin_quote = "LPP RETAIL SP Z O O osiągnęła przychód ok. 768 042 000 PLN."
    agg_fin_text = f"Analiza firmy LPP RETAIL SP Z O O (NIP 5832671977). {agg_fin_quote}"
    fin_err = _verify_financial_item_deterministically(
        ExtractedFinancial(
            metric="Przychody ze sprzedaży",
            period="2024",
            value="768 042 000 PLN",
            currency="PLN",
            source_ids=["web-snippet-002"],
            quote=agg_fin_quote,
        ),
        source_text=agg_fin_text,
        company_name="LPP RETAIL SPÓŁKA Z OGRANICZONĄ ODPOWIEDZIALNOŚCIĄ",
        nip="5832671977",
        krs="0000188787",
        source_title="LPP Retail — profil finansowy 2024 — Bizraport",
        source_url="https://www.bizraport.pl/krs/0000188787",
    )
    assert fin_err is not None
    assert "aggregator" in fin_err.casefold()

    # 2. Undated aggregator employment ("2-5 pracowników") -> UNCERTAIN ("brak daty")
    agg_emp_quote = "LPP Retail Sp. z o.o.: 2-5 pracowników dba o rozwój naszej firmy."
    emp_err = _verify_general_claim_deterministically(
        ExtractedClaim(
            field="employees",
            statement="Spółka zatrudnia 2–5 pracowników.",
            source_ids=["web-snippet-009"],
            quote=agg_emp_quote,
        ),
        source_text=agg_emp_quote,
        company_name="LPP RETAIL SPÓŁKA Z OGRANICZONĄ ODPOWIEDZIALNOŚCIĄ",
        nip="5832671977",
        krs="0000188787",
        source_title="LPP Retail — BiznesFinder",
        source_url="https://www.biznesfinder.pl/firma/lpp-retail",
    )
    assert emp_err is not None
    assert "brak daty" in emp_err.casefold()

    # 3. Undated marketing scale claim ("50 rynków") without date/caveat -> UNCERTAIN
    mkt_quote = "MFO S.A. dostarcza profile stalowe na 50 rynków eksportowych na całym świecie."
    mkt_err = _verify_general_claim_deterministically(
        ExtractedClaim(
            field="markets",
            statement="MFO S.A. działa na 50 rynkach eksportowych.",
            source_ids=["web-page-001"],
            quote=mkt_quote,
        ),
        source_text=mkt_quote,
        company_name="MFO SPÓŁKA AKCYJNA",
        nip="8371605871",
        krs="0000305753",
        source_title="O nas — MFO S.A.",
        source_url="https://mfo.pl/o-nas",
    )
    assert mkt_err is not None
    assert "deklaracja firmy, brak daty" in mkt_err.casefold()

    # 4. Positive control (48644ba Q7 pattern): explicit caveat stays SUPPORTED
    q7_quote = "Laboratorium diagnostyczne obsługuje ponad 400 klientów z branży spożywczej."
    q7_err = _verify_general_claim_deterministically(
        ExtractedClaim(
            field="customer_segments",
            statement=(
                "Według niedatowanej deklaracji na stronie spółki laboratorium "
                "obsługuje ponad 400 klientów z branży spożywczej."
            ),
            source_ids=["web-page-003"],
            quote=q7_quote,
        ),
        source_text=q7_quote,
        company_name="BIO ANALIZA SP. Z O.O.",
        nip="5250001009",
        krs="0000112233",
        source_title="Bio Analiza — Klienci",
        source_url="https://bioanaliza.example.pl/klienci",
    )
    assert q7_err is None


def test_p1_5_stale_financial_period_ranking_and_unquoted_numbers() -> None:
    """P1-5: Older/interim periods are annotated vs newer FY; unquoted figures fail gate."""
    # 1. Search ranking prefers investor annual report URLs over contact/old archive/Q1 news
    candidates = [
        bi_sources.SearchResult(
            title="Contact - Auto Partner",
            url="https://autopartner.com/en/contact",
            snippet="Biuro",
        ),
        bi_sources.SearchResult(
            title="Archiwa 2018 - Auto Partner",
            url="https://autopartner.com/meetings/2018",
            snippet="Historia",
        ),
        bi_sources.SearchResult(
            title="Raporty - Auto Partner",
            url="https://ir.autopartner.com/raporty",
            snippet="Raport roczny 2025",
        ),
        bi_sources.SearchResult(
            title="Auto Partner z ponad 1 mld zł przychodów w I kwartale 2025 r.",
            url="https://strefainwestorow.pl/wiadomosci/20250522/auto-partner-w-i-kwartale-2025-r",
            snippet="Q1 2025",
        ),
    ]
    ranked = sorted(candidates, key=lambda r: bi_sources._search_sort_key(r, "autopartner.com"))
    assert ranked[0].url == "https://ir.autopartner.com/raporty"

    # 2. Unquoted numbers in financial value or event summary never pass as SUPPORTED
    unquoted_fin = _verify_financial_item_deterministically(
        ExtractedFinancial(
            metric="Przychody ze sprzedaży",
            period="2025",
            value="1,07 mld PLN",
            currency="PLN",
            source_ids=["web-page-016"],
            quote="Auto Partner S.A. osiągnął ponad 1 mld zł przychodów w 2025 roku.",
        ),
        source_text="Auto Partner S.A. osiągnął ponad 1 mld zł przychodów w 2025 roku.",
        company_name="AUTO PARTNER SPÓŁKA AKCYJNA",
        nip="6340011017",
        krs="0000291327",
    )
    assert unquoted_fin is not None

    unquoted_pct = _verify_financial_item_deterministically(
        ExtractedFinancial(
            metric="Przychody ze sprzedaży",
            period="2025",
            value="4,42 mld PLN (marża 25%)",
            currency="PLN",
            source_ids=["web-page-018"],
            quote="W 2025 r. Auto Partner S.A. wygenerował 4,42 mld PLN przychodów.",
        ),
        source_text="W 2025 r. Auto Partner S.A. wygenerował 4,42 mld PLN przychodów.",
        company_name="AUTO PARTNER SPÓŁKA AKCYJNA",
        nip="6340011017",
        krs="0000291327",
    )
    assert unquoted_pct is not None and "25" in unquoted_pct

    ev_err = _verify_event_deterministically(
        ExtractedEvent(
            title="Nowe centrum magazynowe",
            summary="Spółka wynajęła 42 tys. mkw. powierzchni.",
            event_date="2025-10",
            source_ids=["web-page-021"],
            quote="W październiku 2025 r. Auto Partner S.A. wynajął nowy magazyn w Bieruniu.",
        ),
        source_text="W październiku 2025 r. Auto Partner S.A. wynajął nowy magazyn w Bieruniu.",
        company_name="AUTO PARTNER SPÓŁKA AKCYJNA",
        nip="6340011017",
        krs="0000291327",
        reference_date=date(2026, 12, 19),
    )
    assert ev_err is not None and "absent from the cited quote" in ev_err

    # 3. Stale Q1 2025 / FY2024 figures annotated & Q1 downgraded when FY2025 exists in KRS/sources
    ir_src = bi_sources.BISource(
        source_id="web-site-002",
        title="Raporty — Auto Partner",
        url=HttpUrl("https://ir.autopartner.com/raporty"),
        retrieved_at=datetime.now(UTC),
        kind="official_website",
        full_text=True,
    )
    q1_src = bi_sources.BISource(
        source_id="web-page-016",
        title="Auto Partner Q1 2025",
        url=HttpUrl("https://autopartner.com/q1-2025"),
        retrieved_at=datetime.now(UTC),
        kind="official_website",
        full_text=True,
    )
    krs_meta = KrsCompany(
        krs="0000291327",
        register_type="P",
        legal_name="AUTO PARTNER SPÓŁKA AKCYJNA",
        latest_financial_filing="OD 01.01.2025 DO 31.12.2025 (filed 13.07.2026)",
    )
    seed_fin = [
        FinancialItem(
            metric="Latest annual financial report filed in KRS",
            period="OD 01.01.2025 DO 31.12.2025 (filed 13.07.2026)",
            value="Filed (metadata only; amounts in RDF XML/PDF)",
            state="supported",
            evidence=[
                EvidenceRef(source_id="krs-p-0000291327", excerpt="OD 01.01.2025 DO 31.12.2025")
            ],
        )
    ]
    ir_text = (
        "Auto Partner S.A. (NIP 6340011017): Skonsolidowany i jednostkowy raport roczny 2025 "
        "opublikowany 15 kwietnia 2026 r."
    )
    q1_text = (
        "Auto Partner S.A. w I kwartale 2025 r. (01.01.2025-31.03.2025) osiągnął przychody "
        "1,07 mld PLN."
    )
    draft = ExtractionDraft(
        financial_facts=[
            ExtractedFinancial(
                metric="Przychody ze sprzedaży",
                period="01.01.2025-31.03.2025",
                value="1,07 mld PLN",
                currency="PLN",
                source_ids=["web-page-016"],
                quote=q1_text,
            )
        ]
    )
    _prof, fin, _org, _mkt, gaps = _verify_extraction(
        draft=draft,
        krs_data=krs_meta,
        krs_source=None,
        sources_by_id={"web-site-002": ir_src, "web-page-016": q1_src},
        texts={"web-site-002": ir_text, "web-page-016": q1_text},
        org_facts_seed=[],
        fin_items_seed=seed_fin,
        company_name="AUTO PARTNER SPÓŁKA AKCYJNA",
        nip="6340011017",
        krs="0000291327",
        reference_date=date(2026, 12, 19),
    )
    q1_fact = fin.facts[1]
    assert q1_fact.state != "supported"
    assert "okres częściowy" in q1_fact.period
    assert "2025" in q1_fact.period
    assert any("nowszy pełny rok obrotowy (2025)" in g for g in fin.gaps)
    assert any("Aktualność danych finansowych" in g.area for g in gaps)

    # 4. Positive control: multi-year comparative table having SUPPORTED FY2025 keeps FY2024 clean
    multi = [
        *seed_fin,
        FinancialItem(
            metric="Przychody",
            period="2025",
            value="4,42 mld PLN",
            currency="PLN",
            state="supported",
            evidence=[EvidenceRef(source_id="web-site-002", excerpt="2025: 4,42 mld PLN")],
        ),
        FinancialItem(
            metric="Przychody",
            period="2024",
            value="4,10 mld PLN",
            currency="PLN",
            state="supported",
            evidence=[EvidenceRef(source_id="web-site-002", excerpt="2024: 4,10 mld PLN")],
        ),
    ]
    newer_fy, web_fy = detect_newer_full_year_in_sources(
        krs_meta.latest_financial_filing,
        {"web-site-002": ir_src},
        {"web-site-002": ir_text},
        reference_date=date(2026, 12, 19),
    )
    assert newer_fy == 2025 and web_fy == 2025
    assert (
        annotate_stale_financial_items(
            multi, seed_count=1, newer_full_year=newer_fy, web_backed_year=web_fy
        )
        is None
    )
    assert multi[2].period == "2024" and multi[2].state == "supported"


def test_p1_6_corpus_noise_compact_retry_and_registry_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P1-6: Walls dropped, UnexpectedModelBehavior recovers on retry, fallback keeps registry."""
    # 1. scribd.com skipped and "Client Challenge" HTML stub raises ANTI_BOT_WALL
    assert not bi_sources.is_useful_search_result(
        bi_sources.SearchResult(
            title="Consolidated",
            url="https://www.scribd.com/document/1075866193/Annual",
            snippet="PDF",
        )
    )
    challenge_resp = httpx.Response(
        200,
        headers={"content-type": "text/html; charset=utf-8"},
        text=(
            "<html><head><title>Client Challenge</title></head>"
            "<body>Enable JavaScript</body></html>"
        ),
    )
    with pytest.raises(FetchError, match="anti-bot"):
        bi_sources._extract_page(challenge_resp, "https://example.org/doc")

    # 2. _build_corpus_prompt filters Client Challenge & HR noise when genuine pages exist
    mf_kghm = RegistryCompany(
        nip="6920000013",
        name="KGHM POLSKA MIEDŹ SPÓŁKA AKCYJNA",
        regon="390021764",
        krs="0000023302",
        status_vat="Czynny",
    )
    krs_kghm = KrsCompany(
        krs="0000023302",
        register_type="P",
        legal_name="KGHM POLSKA MIEDŹ SPÓŁKA AKCYJNA",
        legal_form="SPÓŁKA AKCYJNA",
        primary_pkd="07.29.Z Górnictwo pozostałych rud metali nieżelaznych",
        share_capital="2000000000,00 PLN",
        latest_financial_filing="OD 01.01.2025 DO 31.12.2025 (filed 20.04.2026)",
        management_body="Zarząd 5-osobowy",
    )
    wall_src = bi_sources.BISource(
        source_id="web-page-012",
        title="Client Challenge",
        url=HttpUrl("https://www.scribd.com/document/1075866193/Annual"),
        retrieved_at=datetime.now(UTC),
        kind="web_page",
        full_text=True,
    )
    hr_src = bi_sources.BISource(
        source_id="web-snip-009",
        title="Szczegóły oferty - Rekrutacja",
        url=HttpUrl("https://rekrutacja.kghm.example/Recruitment/Details/9134"),
        retrieved_at=datetime.now(UTC),
        kind="web_search",
        full_text=False,
    )
    clean_quote = "KGHM Polska Miedź S.A. jest światowym producentem miedzi i srebra."
    clean_src = bi_sources.BISource(
        source_id="web-site-001",
        title="KGHM Polska Miedź S.A. — Produkty",
        url=HttpUrl("https://kghm.example/pl/biznes/produkty"),
        retrieved_at=datetime.now(UTC),
        kind="official_website",
        full_text=True,
    )
    collected = bi_sources.CollectedSources(
        sources=[wall_src, hr_src, clean_src],
        texts={
            "web-page-012": "Enable JavaScript and cookies to continue",
            "web-snip-009": "Praca dla górnika — rekrutacja w Lubinie",
            "web-site-001": clean_quote + (" " + "miedź srebro" * 300),
        },
        search_provider="tavily",
    )
    compact_prompt = _build_corpus_prompt(
        mf=mf_kghm,
        krs=krs_kghm,
        collected=collected,
        max_chars=2_500,
        max_full=1_200,
        max_sources=4,
    )
    assert "web-site-001" in compact_prompt
    assert "web-page-012" not in compact_prompt
    assert "web-snip-009" not in compact_prompt

    mf_src = Source(
        source_id="mf-vat-6920000013-20261219T000000000000Z",
        title="MF VAT",
        url=HttpUrl(
            "https://wykazpodatnikowvat.mf.gov.pl/api/search/nip/6920000013?date=2026-12-19"
        ),
        retrieved_at=datetime.now(UTC),
    )
    monkeypatch.setattr(
        "company_bi.bi_pipeline.lookup_registry_company", lambda n, d: (mf_kghm, mf_src)
    )
    monkeypatch.setattr(
        "company_bi.bi_pipeline.lookup_krs_company",
        lambda k: KrsLookupOutcome(
            company=krs_kghm,
            source=Source(
                source_id="krs-p-0000023302-20261219T000000000000Z",
                title="KRS Open API",
                url=HttpUrl("https://api-krs.ms.gov.pl/api/krs/OdpisAktualny/0000023302?rejestr=P"),
                retrieved_at=datetime.now(UTC),
            ),
        ),
    )
    monkeypatch.setattr(
        "company_bi.bi_pipeline.collect_web_intelligence", lambda **_kw: _async_list(collected)
    )

    # 3. Primary UnexpectedModelBehavior recovers on compact retry
    prompts_seen: list[str] = []
    extract_draft_json = ExtractionDraft(
        business_claims=[
            ExtractedClaim(
                field="what_company_does",
                statement="KGHM Polska Miedź S.A. produkuje miedź i srebro.",
                source_ids=["web-site-001"],
                quote=clean_quote,
            )
        ]
    ).model_dump_json()

    def retry_model_builder(_spec: object, **_kw: Any) -> tuple[Any, None, dict[str, float]]:
        async def _fn(msgs: Any, _info: Any) -> Any:
            from pydantic_ai.messages import ModelResponse, TextPart

            user_txt = "\n".join(
                p.content
                for m in msgs
                for p in m.parts
                if hasattr(p, "content") and isinstance(p.content, str)
            )
            prompts_seen.append(user_txt)
            # First agent (2 calls with retries=1) fails output validation -> compact retry recovers
            if len(prompts_seen) <= 2:
                return ModelResponse(parts=[TextPart(content="NOT VALID JSON {{truncated")])
            try:
                parsed = json.loads(user_txt)
            except ValueError:
                parsed = {}
            if isinstance(parsed, dict) and "claims" in parsed:
                verdicts = [
                    {"claim_id": c["claim_id"], "verdict": "ENTAILED", "reason": "ok"}
                    for c in parsed["claims"]
                ]
                return ModelResponse(parts=[TextPart(content=json.dumps({"verdicts": verdicts}))])
            if isinstance(parsed, dict) and "items" in parsed:
                item_verdicts = [
                    {"item_id": it["item_id"], "verdict": "ACCEPTED", "reason": "ok"}
                    for it in parsed["items"]
                ]
                return ModelResponse(
                    parts=[TextPart(content=json.dumps({"item_verdicts": item_verdicts}))]
                )
            if isinstance(parsed, dict) and "verified_facts" in parsed:
                synth_ok = json.dumps(
                    {
                        "executive_summary": "KGHM Polska Miedź S.A. produkuje miedź i srebro.",
                        "executive_summary_fact_ids": ["profile:what_does"],
                    }
                )
                return ModelResponse(parts=[TextPart(content=synth_ok)])
            return ModelResponse(parts=[TextPart(content=extract_draft_json)])

        return FunctionModel(_fn), None, {"timeout": 10.0}

    monkeypatch.setattr("company_bi.bi_pipeline._build_model", retry_model_builder)
    recovered = generate_bi_report(
        "6920000013", output_dir=tmp_path / "kghm_retry", model="openai:gpt-test", use_ai=True
    )
    assert recovered.ok and recovered.report is not None
    assert recovered.report.execution.ai_status == "ok"
    assert recovered.report.execution.stage_telemetry["extraction"]["compact_retry"] is True
    assert recovered.report.business_profile.what_company_does.state == "supported"

    # 4. Double UnexpectedModelBehavior falls back cleanly with full verified registry data
    def always_bad_model(_spec: object, **_kw: Any) -> tuple[Any, None, dict[str, float]]:
        async def _fn(_msgs: Any, _info: Any) -> Any:
            from pydantic_ai.messages import ModelResponse, TextPart

            return ModelResponse(parts=[TextPart(content="TRUNCATED JSON OUTPUT")])

        return FunctionModel(_fn), None, {"timeout": 10.0}

    monkeypatch.setattr("company_bi.bi_pipeline._build_model", always_bad_model)
    failed = generate_bi_report(
        "6920000013", output_dir=tmp_path / "kghm_fail", model="openai:gpt-test", use_ai=True
    )
    assert failed.ok and failed.report is not None
    assert failed.report.execution.execution_stage == "DEEP_FAILED"
    assert failed.report.execution.ai_status == "failed"
    assert failed.report.execution.synthesis_stage == "SYNTHESIS_FALLBACK"
    assert "6920000013" in failed.report.executive_summary
    assert "0000023302" in failed.report.executive_summary
    assert "07.29.Z" in failed.report.executive_summary
    assert any("2000000000,00 PLN" in f.value for f in failed.report.financial_intelligence.facts)
    md = render_bi_markdown(failed.report)
    assert "KGHM POLSKA MIEDŹ" in md and "0000023302" in md and "07.29.Z" in md
