"""Offline regression tests for v0.5.1 post-audit fixes using archived snippets."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from company_bi import bi_sources
from company_bi.bi_gate import apply_synthesis_verdicts, build_verified_fact_registry
from company_bi.bi_models import (
    BatchSynthesisVerificationDraft,
    SynthesisItem,
    SynthesisVerdict,
)
from company_bi.bi_pipeline import generate_bi_report
from company_bi.registry import _parse_krs_odpis
from company_bi.report import generate_report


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
