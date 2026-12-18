"""Offline unit and integration tests for the 10-section AI Company Intelligence pipeline."""

# ruff: noqa: E501 - test HTML/quote fixtures intentionally use realistic prose lines

from __future__ import annotations

import json
import time
from collections.abc import Callable
from io import BytesIO
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request

import httpx
import pytest
from pydantic_ai.messages import ModelMessage, ModelResponse, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from company_bi.bi_models import CompanyIntelligenceReport
from company_bi.bi_pipeline import generate_bi_report
from company_bi.bi_render import render_bi_html, render_bi_markdown
from company_bi.bi_sources import (
    FetchError,
    SearchResult,
    _looks_like_company_homepage,
    fetch_page,
    short_company_name,
)
from company_bi.cli import main
from company_bi.web import (
    api_response,
    bi_api_response,
    get_bi_job,
    history_detail_response,
    history_list_response,
    start_bi_job,
)


def _install_registry_mock(
    monkeypatch: pytest.MonkeyPatch,
    handler: Callable[[str, str, str], dict[str, Any] | bytes | Exception],
) -> None:
    def controlled(request: Request, timeout: float) -> BytesIO:
        parts = urlsplit(request.full_url)
        outcome = handler(parts.netloc, parts.path, parts.query)
        if isinstance(outcome, Exception):
            raise outcome
        body = outcome if isinstance(outcome, bytes) else json.dumps(outcome).encode("utf-8")
        return BytesIO(body)

    monkeypatch.setattr("company_bi.registry.urlopen", controlled)


def _mf_luxmed() -> dict[str, Any]:
    return {
        "result": {
            "subject": {
                "name": "LUX MED SPÓŁKA Z OGRANICZONĄ ODPOWIEDZIALNOŚCIĄ",
                "nip": "5272523080",
                "statusVat": "Czynny",
                "regon": "140723603",
                "krs": "0000265353",
                "residenceAddress": "SZTURMOWA 2, 02-678 WARSZAWA",
                "registrationLegalDate": "2006-11-10",
            }
        }
    }


def _krs_luxmed() -> dict[str, Any]:
    return {
        "odpis": {
            "naglowekA": {
                "rejestr": "RejP",
                "numerKRS": "0000265353",
                "stanZDnia": "30.11.2026",
                "dataRejestracjiWKRS": "05.10.2006",
                "numerOstatniegoWpisu": 157,
                "dataOstatniegoWpisu": "30.09.2026",
            },
            "dane": {
                "dzial1": {
                    "danePodmiotu": {
                        "formaPrawna": "SPÓŁKA Z OGRANICZONĄ ODPOWIEDZIALNOŚCIĄ",
                        "identyfikatory": {"regon": "14072360300000", "nip": "5272523080"},
                        "nazwa": "LUX MED SPÓŁKA Z OGRANICZONĄ ODPOWIEDZIALNOŚCIĄ",
                    },
                    "siedzibaIAdres": {
                        "siedziba": {"wojewodztwo": "MAZOWIECKIE", "miejscowosc": "WARSZAWA"},
                        "adres": {
                            "ulica": "UL. SZTURMOWA",
                            "nrDomu": "2",
                            "kodPocztowy": "02-678",
                            "miejscowosc": "WARSZAWA",
                        },
                        "adresStronyInternetowej": "WWW.LUXMED.PL",
                    },
                    "kapital": {
                        "wysokoscKapitaluZakladowego": {"wartosc": "676123500,00", "waluta": "PLN"}
                    },
                },
                "dzial2": {
                    "reprezentacja": {
                        "nazwaOrganu": "ZARZĄD",
                        "sposobReprezentacji": "PREZES ZARZĄDU SAMODZIELNIE",
                        "sklad": [{"funkcjaWOrganie": "PREZES ZARZĄDU"}],
                    }
                },
                "dzial3": {
                    "przedmiotDzialalnosci": {
                        "przedmiotPrzewazajacejDzialalnosci": [
                            {
                                "opis": "PRAKTYKA LEKARSKA OGÓLNA",
                                "kodDzial": "86",
                                "kodKlasa": "21",
                                "kodPodklasa": "Z",
                            }
                        ]
                    },
                    "wzmiankiOZlozonychDokumentach": {
                        "wzmiankaOZlozeniuRocznegoSprawozdaniaFinansowego": [
                            {
                                "dataZlozenia": "16.06.2026",
                                "zaOkresOdDo": "OD 01.01.2025 DO 31.12.2025",
                            }
                        ]
                    },
                },
                "dzial6": {},
            },
        }
    }


def _mock_http_and_dns(monkeypatch: pytest.MonkeyPatch) -> httpx.AsyncClient:
    async def allow_public(url: str) -> None:
        return None

    monkeypatch.setattr("company_bi.bi_sources._validate_public_url", allow_public)

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == "https://www.luxmed.pl" or url == "https://www.luxmed.pl/":
            return httpx.Response(
                200,
                headers={"content-type": "text/html; charset=utf-8"},
                text=(
                    "<html><head><title>LUX MED — Prywatna opieka medyczna</title></head>"
                    "<body><p>Grupa LUX MED zapewnia kompleksową opiekę medyczną dla firm i "
                    "pacjentów indywidualnych w Polsce, prowadząc ponad 300 placówek i szpitale.</p>"
                    '<a href="/oferta-dla-firm">Oferta dla firm</a></body></html>'
                ),
            )
        if "oferta-dla-firm" in url:
            return httpx.Response(
                200,
                headers={"content-type": "text/html; charset=utf-8"},
                text=(
                    "<html><head><title>Oferta dla firm — LUX MED</title></head>"
                    "<body><p>Oferujemy abonamenty medyczne, medycynę pracy, diagnostykę obrazową "
                    "oraz opiekę szpitalną dla małych i dużych przedsiębiorstw.</p></body></html>"
                ),
            )
        if "news.example.pl" in url:
            return httpx.Response(
                200,
                headers={"content-type": "text/html; charset=utf-8"},
                text=(
                    "<html><head><title>LUX MED wyniki 2025</title></head>"
                    "<body><p>W 2025 roku przychody LUX MED Sp. z o.o. wyniosły 4,2 mld PLN. "
                    "Spółka otworzyła nowe centrum diagnostyczne w Krakowie w marcu 2026 roku.</p>"
                    "</body></html>"
                ),
            )
        return httpx.Response(404, text="not found")

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def _test_bi_model(*, fail: bool = False) -> FunctionModel:
    def respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        if fail:
            raise RuntimeError("simulated LLM outage")
        tool = info.output_tools[0]
        if tool.name == "final_result":
            # Detect whether this is ExtractionDraft or SynthesisDraft by schema properties
            props = tool.parameters_json_schema.get("properties", {})
            if "business_claims" in props:
                payload = {
                    "business_claims": [
                        {
                            "field": "what_company_does",
                            "statement": "Świadczy kompleksową prywatną opiekę medyczną i szpitalną w Polsce.",
                            "source_ids": ["web-site-001"],
                            "quote": "zapewnia kompleksową opiekę medyczną dla firm i pacjentów indywidualnych w Polsce",
                        },
                        {
                            "field": "products_services",
                            "statement": "Abonamenty medyczne, medycyna pracy, diagnostyka obrazowa i opieka szpitalna.",
                            "source_ids": ["web-site-002"],
                            "quote": "Oferujemy abonamenty medyczne, medycynę pracy, diagnostykę obrazową oraz opiekę szpitalną",
                        },
                        {
                            "field": "industries",
                            "statement": "Ochrona zdrowia i prywatne usługi medyczne (hallucinated quote test).",
                            "source_ids": ["web-site-001"],
                            "quote": "ta fraza nie istnieje w źródle i musi zostać oznaczona jako uncertain",
                        },
                        {
                            "field": "markets",
                            "statement": "Snippet-only claim.",
                            "source_ids": ["web-snip-004"],
                            "quote": "tylko snippet z wyszukiwarki bez pełnej strony",
                        },
                        {
                            "field": "business_model",
                            "statement": "Ghost source claim.",
                            "source_ids": ["non-existent-999"],
                            "quote": "powinien zostać odrzucony",
                        },
                    ],
                    "financial_facts": [
                        {
                            "metric": "Przychody",
                            "period": "2025",
                            "value": "4,2 mld",
                            "currency": "PLN",
                            "source_ids": ["web-page-003"],
                            "quote": "W 2025 roku przychody LUX MED Sp. z o.o. wyniosły 4,2 mld PLN.",
                        }
                    ],
                    "organizational_claims": [
                        {
                            "field": "locations",
                            "statement": "Ponad 300 placówek oraz szpitale w Polsce.",
                            "source_ids": ["web-site-001"],
                            "quote": "prowadząc ponad 300 placówek i szpitale.",
                        }
                    ],
                    "events": [
                        {
                            "title": "Nowe centrum diagnostyczne w Krakowie",
                            "summary": "Otwarcie nowego centrum diagnostycznego w Krakowie.",
                            "event_date": "2026-03",
                            "source_ids": ["web-page-003"],
                            "quote": "Spółka otworzyła nowe centrum diagnostyczne w Krakowie w marcu 2026 roku.",
                        }
                    ],
                }
                return ModelResponse(parts=[ToolCallPart(tool.name, payload)])
            if "item_verdicts" in props:
                last_user = ""
                for msg in reversed(messages):
                    for part in msg.parts:
                        if hasattr(part, "content") and isinstance(part.content, str):
                            last_user = part.content
                            break
                    if last_user:
                        break
                parsed = json.loads(last_user) if last_user else {}
                item_verdicts = [
                    {
                        "item_id": it["item_id"],
                        "verdict": "ACCEPTED",
                        "reason": "Grounded in canonical verified facts.",
                    }
                    for it in parsed.get("items", [])
                ]
                return ModelResponse(
                    parts=[ToolCallPart(tool.name, {"item_verdicts": item_verdicts})]
                )
            if "verdicts" in props:
                last_user = ""
                for msg in reversed(messages):
                    for part in msg.parts:
                        if hasattr(part, "content") and isinstance(part.content, str):
                            last_user = part.content
                            break
                    if last_user:
                        break
                parsed = json.loads(last_user) if last_user else {}
                verdicts = [
                    {
                        "claim_id": c["claim_id"],
                        "verdict": "ENTAILED",
                        "reason": "Verified against retrieved context.",
                    }
                    for c in parsed.get("claims", [])
                ]
                return ModelResponse(parts=[ToolCallPart(tool.name, {"verdicts": verdicts})])
            synth = {
                "executive_summary": "LUX MED Sp. z o.o. jest jednym z wiodących operatorów prywatnej opieki medycznej w Polsce.",
                "key_observations": [
                    {
                        "text": "Silna integracja abonamentów B2B z własną siecią ponad 300 placówek i diagnostyką.",
                        "basis_source_ids": ["web-site-001", "web-site-002"],
                    }
                ],
                "financial_interpretation": [
                    {
                        "text": "Przychody 4,2 mld PLN w 2025 r. potwierdzają skalę lidera rynku.",
                        "basis_source_ids": ["web-page-003"],
                    }
                ],
                "organizational_notes": [
                    {
                        "text": "Zarząd wieloosobowy zarejestrowany w KRS, rozbudowana sieć placówek.",
                        "basis_source_ids": ["web-site-001"],
                    }
                ],
                "signals": [
                    {
                        "text": "Ekspansja infrastruktury diagnostycznej w Krakowie w marcu 2026 r.",
                        "basis_source_ids": ["web-page-003"],
                    }
                ],
                "opportunities": [
                    {
                        "text": "Hipoteza: przy ponad 300 placówkach automatyzacja triage i obiegu dokumentacji medycznej może obniżać koszty operacyjne.",
                        "basis_source_ids": ["web-site-001"],
                    }
                ],
                "discovery_questions": [
                    "Jak obecnie wygląda przepływ danych pacjentów między nowymi centrami diagnostycznymi a placówkami podstawowymi?",
                    "Które procesy back-office przy obsłudze abonamentów B2B generują najwięcej pracy ręcznej?",
                ],
                "information_gaps": [],
            }
            return ModelResponse(parts=[ToolCallPart(tool.name, synth)])
        raise AssertionError(f"Unexpected tool {tool.name}")

    return FunctionModel(respond)


def test_full_10_section_bi_pipeline_quote_verification_and_logging(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def reg_route(host: str, path: str, query: str) -> dict[str, Any]:
        if "wykazpodatnikowvat" in host:
            return _mf_luxmed()
        assert parse_qs(query)["rejestr"] == ["P"]
        return _krs_luxmed()

    _install_registry_mock(monkeypatch, reg_route)
    client = _mock_http_and_dns(monkeypatch)

    async def fake_search(
        query: str, c: httpx.AsyncClient, limit: int
    ) -> tuple[list[SearchResult], str | None]:
        if "przychody" in query:
            return [
                SearchResult(
                    title="LUX MED wyniki",
                    url="https://news.example.pl/luxmed-2025",
                    snippet="Przychody w 2025 roku",
                ),
                SearchResult(
                    title="Snippet only page",
                    url="https://snippet-only.example.pl/404",
                    snippet="tylko snippet z wyszukiwarki bez pełnej strony",
                ),
            ], None
        return [], None

    outcome = generate_bi_report(
        "5272523080",
        output_dir=tmp_path,
        trigger="cli",
        model=_test_bi_model(),
        http_client=client,
        search_fn=fake_search,
    )

    assert outcome.ok and outcome.report is not None
    r = outcome.report
    assert r.schema_version == "2.0"
    assert r.execution.ai_status == "ok"
    assert r.execution.model_requests == 4
    assert r.execution.verification_status == "ok"
    assert r.execution.synthesis_stage == "SYNTHESIS_COMPLETE"
    assert r.execution.synthesis_verification_status == "ok"
    assert r.business_profile.what_company_does.state == "supported"
    assert r.business_profile.products_services[0].state == "supported"
    # Hallucinated quote and snippet-only quote must be downgraded to UNCERTAIN
    assert r.business_profile.industries[0].state == "uncertain"
    assert r.business_profile.markets[0].state == "uncertain"
    # Ghost source ID claim dropped into gaps
    assert r.business_profile.business_model == []
    assert any(g.area == "business_model" for g in r.information_gaps)
    # Verified financial & event items
    assert any(
        f.metric == "Przychody" and f.state == "supported" for f in r.financial_intelligence.facts
    )
    assert r.market_activity.events[0].state == "supported"
    assert len(r.discovery_questions) == 2

    # Persisted files & JSON validation
    assert outcome.report_dir is not None
    saved_json = (outcome.report_dir / "report.json").read_text(encoding="utf-8")
    assert CompanyIntelligenceReport.model_validate_json(saved_json)
    md = (outcome.report_dir / "report.md").read_text(encoding="utf-8")
    html_text = (outcome.report_dir / "report.html").read_text(encoding="utf-8")
    for heading in (
        "1. Executive Summary",
        "2. Company Identity",
        "8. Discovery Questions",
    ):
        assert heading in md
        assert heading in html_text
    assert "10. Sources & Evidence" in md
    assert "10. Sources &amp; Evidence" in html_text

    log_lines = (tmp_path / "execution_log.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(log_lines) == 1
    rec = json.loads(log_lines[0])
    assert rec["mode"] == "bi_ai"
    assert rec["ai_status"] == "ok"
    assert rec["cost_usd"] is None


def test_ai_failure_degrades_gracefully_without_losing_verified_facts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_registry_mock(
        monkeypatch,
        lambda h, p, q: _mf_luxmed() if "wykazpodatnikowvat" in h else _krs_luxmed(),
    )
    client = _mock_http_and_dns(monkeypatch)

    async def empty_search(
        q: str, c: httpx.AsyncClient, n: int
    ) -> tuple[list[SearchResult], str | None]:
        return [], None

    outcome = generate_bi_report(
        "5272523080",
        output_dir=tmp_path,
        model=_test_bi_model(fail=True),
        http_client=client,
        search_fn=empty_search,
    )
    assert outcome.ok and outcome.report is not None
    assert outcome.report.execution.ai_status == "failed"
    assert outcome.report.identity[0].state == "supported"
    assert outcome.report.business_profile.what_company_does.state == "supported"
    assert any(g.kind == "ai_limited" for g in outcome.report.information_gaps)


def test_bi_cli_invalid_and_missing_config_and_no_ai_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["bi", "1234567890", "--output-dir", str(tmp_path)]) == 2
    assert "INVALID_NIP" in capsys.readouterr().err

    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    assert (
        main(["bi", "5272523080", "--model", "openai:gpt-4o-mini", "--output-dir", str(tmp_path)])
        == 2
    )
    assert "CONFIG_ERROR" in capsys.readouterr().err


@pytest.mark.asyncio
async def test_ssrf_blocks_private_and_metadata_urls() -> None:
    async with httpx.AsyncClient() as client:
        for unsafe in ("http://127.0.0.1/admin", "http://169.254.169.254/latest/meta-data/"):
            with pytest.raises(FetchError) as exc:
                await fetch_page(unsafe, client)
            assert exc.value.code == "UNSAFE_URL"


def test_bi_renderer_escapes_untrusted_markup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mf = _mf_luxmed()
    mf["result"]["subject"]["name"] = "ACME <script>alert(1)</script> | Sp. z o.o."
    mf["result"]["subject"].pop("krs")
    _install_registry_mock(monkeypatch, lambda h, p, q: mf)
    client = _mock_http_and_dns(monkeypatch)

    async def empty_search(
        q: str, c: httpx.AsyncClient, n: int
    ) -> tuple[list[SearchResult], str | None]:
        return [], None

    outcome = generate_bi_report(
        "5272523080",
        output_dir=tmp_path,
        use_ai=False,
        http_client=client,
        search_fn=empty_search,
    )
    assert outcome.ok and outcome.report is not None
    html_out = render_bi_html(outcome.report)
    md_out = render_bi_markdown(outcome.report)
    assert "<script>alert(1)</script>" not in html_out
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html_out
    assert "\\<script\\>" in md_out


def test_web_bi_sync_async_jobs_and_mixed_history(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_registry_mock(
        monkeypatch,
        lambda h, p, q: _mf_luxmed() if "wykazpodatnikowvat" in h else _krs_luxmed(),
    )

    # Mock generate_bi_report inside web to avoid touching external network during job test
    client = _mock_http_and_dns(monkeypatch)

    async def empty_search(
        q: str, c: httpx.AsyncClient, n: int
    ) -> tuple[list[SearchResult], str | None]:
        return [], None

    real_gen = generate_bi_report

    def patched_gen(nip_input: object, **kwargs: Any) -> Any:
        kwargs["http_client"] = client
        kwargs["search_fn"] = empty_search
        kwargs["use_ai"] = False
        return real_gen(nip_input, **kwargs)

    monkeypatch.setattr("company_bi.web.generate_bi_report", patched_gen)

    # 1. Create v1.0 registry report + v2.0 BI sync + v2.0 BI async job
    s1, _ = api_response({"nip": "5272523080"}, tmp_path)
    assert s1 == 200
    s2, b2 = bi_api_response({"nip": "5272523080", "use_ai": False}, tmp_path)
    assert s2 == 200 and b2["report"]["schema_version"] == "2.0"

    js, jb = start_bi_job({"nip": "5272523080", "use_ai": False}, tmp_path)
    assert js == 202
    job_id = jb["job_id"]
    for _ in range(30):
        ps, pb = get_bi_job(job_id)
        if pb["status"] != "running":
            break
        time.sleep(0.05)
    assert ps == 200 and pb["status"] == "done" and pb["result"]["ok"] is True

    hs, hb = history_list_response(tmp_path)
    assert hs == 200 and len(hb["reports"]) == 3
    assert {item["schema_version"] for item in hb["reports"]} == {"1.0", "2.0"}

    ds, db = history_detail_response(tmp_path, "5272523080", b2["run_id"])
    assert ds == 200 and "1. Executive Summary" in db["markdown"]


def test_directory_and_profile_urls_are_not_misclassified_as_official_website() -> None:
    nip = "9542270611"
    page_text = "Samodzielny Publiczny Szpital Kliniczny NIP 9542270611 KRS 0000043369"
    assert (
        _looks_like_company_homepage(
            "https://www.monitorb.pl/szpital,firma,43369,pl.html",
            page_text,
            "SZPITAL KLINICZNY",
            nip,
        )
        is False
    )
    assert (
        _looks_like_company_homepage(
            "https://aplikacje.nfz.gov.pl/swd/Podmioty/Podmiot/5662?KOD=10144",
            page_text,
            "SZPITAL KLINICZNY",
            nip,
        )
        is False
    )
    assert (
        _looks_like_company_homepage(
            "https://unlisted-mirror.example.pl/krs/0000043369",
            page_text,
            "SZPITAL KLINICZNY",
            nip,
        )
        is False
    )
    assert (
        _looks_like_company_homepage(
            "https://spskm.katowice.pl/",
            "Kontakt: NIP 954-227-06-11, ul. Francuska 20/24",
            "SZPITAL KLINICZNY",
            nip,
        )
        is True
    )
    assert short_company_name("SZPITAL IM.ANDRZEJA S.A.") == "SZPITAL IM. ANDRZEJA"


def test_fetch_page_decodes_iso_8859_2_polish_html(monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio

    async def allow_url(url: str) -> list[str]:
        return ["93.184.216.34"]

    monkeypatch.setattr("company_bi.bi_sources._validate_public_url", allow_url)
    html_text = (
        "<html><head>"
        '<meta http-equiv="Content-Type" content="text/html; charset=iso-8859-2">'
        "<title>Zamówienia i źródła</title></head>"
        "<body><h1>Sprawozdanie Szpitala Śląskiego w Katowicach - pełna treść strony</h1></body>"
        "</html>"
    )
    raw_bytes = html_text.encode("iso-8859-2")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": "text/html"}, content=raw_bytes)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    page = asyncio.run(fetch_page("https://example.pl/iso", client))
    assert "Zamówienia i źródła" in page.title
    assert "Sprawozdanie Szpitala Śląskiego w Katowicach - pełna treść strony" in page.text
    assert "\ufffd" not in page.title and "\ufffd" not in page.text
