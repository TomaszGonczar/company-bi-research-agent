"""Tests for deterministic MF VAT + KRS Open API reports, execution log, and local web UI."""

from __future__ import annotations

import json
from collections.abc import Callable
from io import BytesIO
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request

import pytest

from company_bi.cli import main
from company_bi.report import (
    CompanyReport,
    generate_report,
    load_saved_report,
    render_html,
    render_markdown,
)
from company_bi.web import api_response, history_detail_response, history_list_response

HttpResponseStub = dict[str, dict[str, Any] | bytes | Exception]


def _install_http_mock(
    monkeypatch: pytest.MonkeyPatch,
    handler: Callable[[str, str, str], dict[str, Any] | bytes | Exception],
) -> None:
    def controlled(request: Request, timeout: float) -> BytesIO:
        parts = urlsplit(request.full_url)
        host = parts.netloc
        path = parts.path
        query = parts.query
        outcome = handler(host, path, query)
        if isinstance(outcome, Exception):
            raise outcome
        body = outcome if isinstance(outcome, bytes) else json.dumps(outcome).encode("utf-8")
        return BytesIO(body)

    monkeypatch.setattr("company_bi.registry.urlopen", controlled)


def _mf_asseco() -> dict[str, Any]:
    return {
        "result": {
            "subject": {
                "name": '"ASSECO POLAND" SPÓŁKA AKCYJNA',
                "nip": "5220003782",
                "statusVat": "Czynny",
                "regon": "010334578",
                "krs": "0000033391",
                "residenceAddress": "OLCHOWA 14, 35-322 RZESZÓW",
                "registrationLegalDate": "2003-12-31",
                "representatives": [{"firstName": "Ignored"}],
            },
            "requestId": "test-mf-req",
        }
    }


def _krs_asseco() -> dict[str, Any]:
    return {
        "odpis": {
            "rodzaj": "Aktualny",
            "naglowekA": {
                "rejestr": "RejP",
                "numerKRS": "0000033391",
                "stanZDnia": "30.11.2026",
                "dataRejestracjiWKRS": "20.08.2001",
                "numerOstatniegoWpisu": 178,
                "dataOstatniegoWpisu": "30.06.2026",
                "oznaczenieSaduDokonujacegoOstatniegoWpisu": "SĄD REJONOWY",
            },
            "dane": {
                "dzial1": {
                    "danePodmiotu": {
                        "formaPrawna": "SPÓŁKA AKCYJNA",
                        "identyfikatory": {"regon": "01033457800000", "nip": "5220003782"},
                        "nazwa": "ASSECO POLAND SPÓŁKA AKCYJNA",
                    },
                    "siedzibaIAdres": {
                        "siedziba": {
                            "kraj": "POLSKA",
                            "wojewodztwo": "PODKARPACKIE",
                            "miejscowosc": "RZESZÓW",
                        },
                        "adres": {
                            "ulica": "OLCHOWA",
                            "nrDomu": "14",
                            "miejscowosc": "RZESZÓW",
                            "kodPocztowy": "35-322",
                        },
                        "adresStronyInternetowej": "WWW.ASSECO.PL",
                    },
                    "kapital": {
                        "wysokoscKapitaluZakladowego": {"wartosc": "83000303,00", "waluta": "PLN"}
                    },
                },
                "dzial3": {
                    "przedmiotDzialalnosci": {
                        "przedmiotPrzewazajacejDzialalnosci": [
                            {
                                "opis": "POZOSTAŁA DZIAŁALNOŚĆ W ZAKRESIE PROGRAMOWANIA",
                                "kodDzial": "62",
                                "kodKlasa": "10",
                                "kodPodklasa": "B",
                            }
                        ],
                        "przedmiotPozostalejDzialalnosci": [
                            {
                                "opis": "SPRZEDAŻ HURTOWA SPRZĘTU IT",
                                "kodDzial": "46",
                                "kodKlasa": "50",
                                "kodPodklasa": "Z",
                            }
                        ],
                    },
                    "wzmiankiOZlozonychDokumentach": {
                        "wzmiankaOZlozeniuRocznegoSprawozdaniaFinansowego": [
                            {
                                "dataZlozenia": "30.06.2026",
                                "zaOkresOdDo": "01.01.2025 - 31.12.2025",
                            }
                        ]
                    },
                },
                "dzial6": {
                    "polaczeniePodzialPrzeksztalcenie": [{"okreslenieOkolicznosci": "PRZEJĘCIE"}]
                },
            },
        }
    }


def _log_records(output_dir: Path) -> list[dict[str, Any]]:
    path = output_dir / "execution_log.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


@pytest.mark.parametrize("nip_input", ["5220003782", "pl 522-000-37-82", 5220003782])
def test_valid_company_mf_plus_krs_complete_report_and_log(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    nip_input: object,
) -> None:
    def route(host: str, path: str, query: str) -> dict[str, Any]:
        if "wykazpodatnikowvat" in host:
            return _mf_asseco()
        if "api-krs.ms.gov.pl" in host:
            assert parse_qs(query)["rejestr"] == ["P"]
            return _krs_asseco()
        raise AssertionError(f"unexpected host {host}")

    _install_http_mock(monkeypatch, route)
    outcome = generate_report(nip_input, output_dir=tmp_path, trigger="cli")

    assert outcome.ok and outcome.report is not None
    report = outcome.report
    assert report.completeness.status == "complete"
    assert report.completeness.supported_fields == 12
    assert report.completeness.total_fields == 12
    assert report.completeness.missing_fields == []
    facts = {fact.key: fact for fact in report.facts}
    assert facts["legal_form"].value == "SPÓŁKA AKCYJNA"
    assert facts["location"].value == "RZESZÓW (woj. PODKARPACKIE)"
    assert facts["pkd"].value is not None and facts["pkd"].value.startswith("62.10.B")
    assert facts["website"].value == "https://www.asseco.pl"
    assert "83000303,00 PLN" in (facts["capital_and_filings"].value or "")
    assert len(report.sources) == 2
    assert {src.kind for src in report.sources} == {"registry_mf", "registry_krs"}

    assert outcome.report_dir is not None
    for name in ("report.json", "report.md", "report.html"):
        assert (outcome.report_dir / name).is_file()
    assert CompanyReport.model_validate_json((outcome.report_dir / "report.json").read_text())

    records = _log_records(tmp_path)
    assert len(records) == 1
    assert records[0]["status"] == "success"
    assert records[0]["completeness_status"] == "complete"
    assert records[0]["model"] is None
    assert records[0]["tokens"] is None
    assert records[0]["cost_usd"] is None


def test_krs_falls_back_to_register_s_on_404_and_extracts_purpose(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def route(host: str, path: str, query: str) -> dict[str, Any] | Exception:
        if "wykazpodatnikowvat" in host:
            return {
                "result": {
                    "subject": {
                        "name": "SPZOZ SZPITAL KLINICZNY",
                        "nip": "9542270611",
                        "regon": "000289070",
                        "krs": "0000043369",
                        "statusVat": "Czynny",
                        "residenceAddress": "FRANCUSKA 20/24, 40-027 KATOWICE",
                    }
                }
            }
        if parse_qs(query)["rejestr"] == ["P"]:
            return HTTPError("https://api-krs.ms.gov.pl/", 404, "not found", None, None)
        return {
            "odpis": {
                "naglowekA": {
                    "rejestr": "RejS",
                    "numerKRS": "0000043369",
                    "dataRejestracjiWKRS": "17.09.2001",
                    "dataOstatniegoWpisu": "08.07.2026",
                    "numerOstatniegoWpisu": 29,
                },
                "dane": {
                    "dzial1": {
                        "danePodmiotu": {
                            "formaPrawna": "SAMODZIELNY PUBLICZNY ZAKŁAD OPIEKI ZDROWOTNEJ",
                            "identyfikatory": {"regon": "00028907000000", "nip": "9542270611"},
                            "nazwa": "SPZOZ SZPITAL KLINICZNY",
                        },
                        "siedzibaIAdres": {
                            "siedziba": {"wojewodztwo": "ŚLĄSKIE", "miejscowosc": "KATOWICE"},
                            "adres": {
                                "ulica": "FRANCUSKA",
                                "nrDomu": "20 - 24",
                                "kodPocztowy": "40-027",
                                "miejscowosc": "KATOWICE",
                            },
                        },
                    },
                    "dzial3": {
                        "celDzialaniaOrganizacji": {
                            "celDzialania": "UDZIELANIE ŚWIADCZEŃ ZDROWOTNYCH"
                        }
                    },
                    "dzial6": {
                        "polaczeniePodzialPrzeksztalcenie": [
                            {"okreslenieOkolicznosci": "PRZEJĘCIE"}
                        ]
                    },
                },
            }
        }

    _install_http_mock(monkeypatch, route)
    outcome = generate_report("9542270611", output_dir=tmp_path)
    assert outcome.ok and outcome.report is not None
    facts = {f.key: f for f in outcome.report.facts}
    assert facts["krs"].value == "0000043369 (Rejestr S)"
    assert facts["legal_form"].value == "SAMODZIELNY PUBLICZNY ZAKŁAD OPIEKI ZDROWOTNEJ"
    assert facts["address"].state == "supported"
    assert facts["pkd"].state == "supported"
    assert "UDZIELANIE ŚWIADCZEŃ ZDROWOTNYCH" in (facts["pkd"].value or "")
    assert facts["website"].state == "unknown"
    assert facts["capital_and_filings"].state == "unknown"
    assert outcome.report.completeness.status == "partial"


def test_non_krs_entity_leaves_krs_fields_unknown_without_hallucination(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def route(host: str, path: str, query: str) -> dict[str, Any]:
        return {
            "result": {
                "subject": {
                    "name": "JAN KOWALSKI KONSULTING",
                    "nip": "5220003782",
                    "statusVat": "Czynny",
                    "residenceAddress": "PROSTA 1, 00-001 WARSZAWA",
                }
            }
        }

    _install_http_mock(monkeypatch, route)
    outcome = generate_report("5220003782", output_dir=tmp_path)
    assert outcome.ok and outcome.report is not None
    facts = {f.key: f for f in outcome.report.facts}
    for key in ("regon", "krs", "legal_form", "location", "pkd", "website", "capital_and_filings"):
        assert facts[key].state == "unknown"
        assert facts[key].value is None
        assert facts[key].evidence == []
    assert outcome.report.completeness.status == "partial"
    assert any("personal data" in item for item in outcome.report.limitations)


def test_cross_source_conflicts_and_krs_failure_degrade_truthfully(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 1. Cross-source name/address conflict + dzial6 flag -> UNCERTAIN
    def conflict_route(host: str, path: str, query: str) -> dict[str, Any]:
        if "wykazpodatnikowvat" in host:
            return _mf_asseco()
        krs = _krs_asseco()
        podmiot = krs["odpis"]["dane"]["dzial1"]["danePodmiotu"]
        podmiot["nazwa"] = "INNA SPÓŁKA S.A."
        krs["odpis"]["dane"]["dzial1"]["siedzibaIAdres"]["adres"] = {
            "ulica": "MARSZAŁKOWSKA",
            "nrDomu": "1",
            "kodPocztowy": "00-001",
            "miejscowosc": "WARSZAWA",
        }
        krs["odpis"]["dane"]["dzial6"] = {"likwidacja": [{"dane": "w likwidacji"}]}
        return krs

    _install_http_mock(monkeypatch, conflict_route)
    outcome = generate_report("5220003782", output_dir=tmp_path / "conflict")
    assert outcome.ok and outcome.report is not None
    facts = {f.key: f for f in outcome.report.facts}
    assert facts["legal_name"].state == "uncertain"
    assert facts["address"].state == "uncertain"
    assert facts["activity_status"].state == "uncertain"
    assert outcome.report.completeness.uncertain_fields == 3

    # 2. KRS NIP mismatch -> KRS rejected, krs marked uncertain
    def mismatch_route(host: str, path: str, query: str) -> dict[str, Any]:
        if "wykazpodatnikowvat" in host:
            return _mf_asseco()
        krs = _krs_asseco()
        krs["odpis"]["dane"]["dzial1"]["danePodmiotu"]["identyfikatory"]["nip"] = "5831014898"
        return krs

    _install_http_mock(monkeypatch, mismatch_route)
    outcome2 = generate_report("5220003782", output_dir=tmp_path / "mismatch")
    assert outcome2.ok and outcome2.report is not None
    facts2 = {f.key: f for f in outcome2.report.facts}
    assert facts2["krs"].state == "uncertain"
    assert facts2["legal_form"].state == "unknown"

    # 3. KRS network outage -> partial report still succeeds, secondary failure logged
    def krs_down_route(host: str, path: str, query: str) -> dict[str, Any] | Exception:
        if "wykazpodatnikowvat" in host:
            return _mf_asseco()
        return TimeoutError("krs timed out")

    _install_http_mock(monkeypatch, krs_down_route)
    outcome3 = generate_report("5220003782", output_dir=tmp_path / "krs_down")
    assert outcome3.ok and outcome3.report is not None
    assert outcome3.report.completeness.status == "partial"
    assert outcome3.record.status == "success"
    assert outcome3.record.error_code == "KRS_NETWORK_ERROR"


def test_invalid_nip_rejected_before_any_lookup_and_logged(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["report", "1234567890", "--output-dir", str(tmp_path)]) == 2
    stderr = capsys.readouterr().err
    assert stderr.startswith("INVALID_NIP: Invalid Polish NIP:")
    assert not list(tmp_path.rglob("report.*"))
    records = _log_records(tmp_path)
    assert len(records) == 1
    assert records[0]["status"] == "invalid_nip"
    assert records[0]["nip"] is None
    assert records[0]["sources"] == []
    assert records[0]["error_code"] == "INVALID_NIP"


def test_company_not_found_produces_no_report_and_logs_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _install_http_mock(monkeypatch, lambda h, p, q: {"result": {"subject": None}})
    assert main(["report", "1234563218", "--output-dir", str(tmp_path)]) == 2
    assert capsys.readouterr().err.startswith("COMPANY_NOT_FOUND:")
    assert not list(tmp_path.rglob("report.*"))
    records = _log_records(tmp_path)
    assert records[0]["status"] == "company_not_found"
    assert records[0]["nip"] == "1234563218"
    assert records[0]["sources"][0]["kind"] == "registry_mf"


@pytest.mark.parametrize(
    ("failure", "code"),
    [
        (URLError("authorization=top-secret-provider-body"), "REGISTRY_NETWORK_ERROR"),
        (TimeoutError("timed out"), "REGISTRY_NETWORK_ERROR"),
        (
            HTTPError("https://wykazpodatnikowvat.mf.gov.pl/", 503, "unavailable", None, None),
            "REGISTRY_HTTP_ERROR",
        ),
        (b"<html>maintenance</html>", "REGISTRY_INVALID_RESPONSE"),
        ({"result": {}}, "REGISTRY_INVALID_RESPONSE"),
        (
            {"result": {"subject": {"name": "X", "nip": "5220003782", "krs": "33391"}}},
            "REGISTRY_INVALID_RESPONSE",
        ),
    ],
)
def test_primary_source_failures_never_fabricate_report_or_leak_secrets(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    failure: dict[str, Any] | bytes | Exception,
    code: str,
) -> None:
    _install_http_mock(monkeypatch, lambda h, p, q: failure)
    outcome = generate_report("5220003782", output_dir=tmp_path)
    assert not outcome.ok
    assert outcome.report is None
    assert outcome.error_code == code
    assert outcome.error_message is not None and "top-secret" not in outcome.error_message
    assert not list(tmp_path.rglob("report.*"))
    log_text = (tmp_path / "execution_log.jsonl").read_text(encoding="utf-8")
    assert "top-secret" not in log_text
    assert json.loads(log_text.splitlines()[0])["status"] == "source_error"


def test_untrusted_registry_text_is_escaped_in_markdown_and_html(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_http_mock(
        monkeypatch,
        lambda h, p, q: {
            "result": {
                "subject": {
                    "name": "ACME <script>alert(1)</script> | sp. z o.o.",
                    "nip": "5220003782",
                }
            }
        },
    )
    outcome = generate_report("5220003782", output_dir=tmp_path)
    assert outcome.ok and outcome.report is not None
    html_text = render_html(outcome.report)
    markdown = render_markdown(outcome.report)
    assert "<script>alert(1)</script>" not in html_text
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html_text
    assert "\n<script>" not in markdown
    assert "\\<script\\>" in markdown


def test_web_api_and_history_endpoints_and_path_traversal_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def ok_route(host: str, path: str, query: str) -> dict[str, Any]:
        return _mf_asseco() if "wykazpodatnikowvat" in host else _krs_asseco()

    _install_http_mock(monkeypatch, ok_route)
    status, body = api_response({"nip": "5220003782"}, tmp_path)
    assert status == 200
    assert body["ok"] is True
    assert body["report"]["completeness"]["status"] == "complete"
    assert Path(body["saved_to"]).is_dir()

    h_status, h_body = history_list_response(tmp_path)
    assert h_status == 200 and len(h_body["reports"]) == 1

    d_status, d_body = history_detail_response(tmp_path, "5220003782", body["run_id"])
    assert d_status == 200 and d_body["report"]["nip"] == "5220003782"

    assert load_saved_report(tmp_path, "../etc", body["run_id"]) is None
    assert history_detail_response(tmp_path, "5220003782", "../bad")[0] == 404

    assert api_response({"nip": "1234567890"}, tmp_path)[0] == 400
    _install_http_mock(monkeypatch, lambda h, p, q: {"result": {"subject": None}})
    assert api_response({"nip": "1234563218"}, tmp_path)[0] == 404
    _install_http_mock(monkeypatch, lambda h, p, q: URLError("down"))
    assert api_response({"nip": "5220003782"}, tmp_path)[0] == 502
    assert api_response([], tmp_path)[0] == 400
