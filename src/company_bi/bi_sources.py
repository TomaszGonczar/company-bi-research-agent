"""Multi-source public web search and SSRF-guarded page acquisition for Company BI."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import html
import os
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal, cast
from urllib.parse import parse_qs, urljoin, urlsplit

import httpx
from lxml import html as lxml_html
from pydantic import HttpUrl, ValidationError

from company_bi.bi_models import BISource, SourceKind
from company_bi.fetch import _validate_public_url

_BING_URL = "https://www.bing.com/search"
_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
_MAX_PAGE_BYTES = 2_500_000
_MAX_PAGE_TEXT = 24_000
_SOCIAL_DOMAINS = (
    "facebook.com",
    "instagram.com",
    "twitter.com",
    "x.com",
    "youtube.com",
    "linkedin.com",
    "tiktok.com",
)
_SKIP_DOMAINS = (
    "bing.com",
    "google.com",
    "duckduckgo.com",
    "scribd.com",
    *_SOCIAL_DOMAINS,
)
_SKIP_EXTENSIONS = (
    ".pdf",
    ".zip",
    ".rar",
    ".7z",
    ".doc",
    ".docx",
    ".xls",
    ".xlsx",
    ".ppt",
    ".pptx",
)
_WEBSITE_LINK_RE = re.compile(
    r"o[-_ ]?nas|o[-_ ]?firmie|about|company|oferta|offer|produkt|product|usług|uslug|"
    r"services|rozwiązan|rozwiazan|solutions|inwestor|investor|relacj|raport|report|"
    r"aktualno|news|press|media|kariera|career|kontakt|contact|kim[-_ ]?jeste",
    re.IGNORECASE,
)
_DIRECTORY_DEMOTE = (
    "krs-online.com.pl",
    "krs-pobierz.pl",
    "rejestr.io",
    "aleo.com",
    "bizraport.pl",
    "analizafirm.pl",
    "bizscope.pl",
    "firmy.ai",
    "monitorb.pl",
    "monitorfirm.pb.pl",
    "imsig.pl",
    "raport360.pl",
    "valuealpha.ai",
    "tropia.pl",
    "owg.pl",
    "infoveriti.pl",
    "atlasprzetargow.pl",
    "mimira.eu",
    "platformazakupowa.pl",
    "znanylekarz.pl",
    "lekarzebezkolejki.pl",
    "opracodawcy.pl",
    "hirestory.pl",
    "gowork.pl",
    "panoramafirm.pl",
    "pkt.pl",
    "oferteo.pl",
    "fixly.pl",
    "olx.pl",
    "cylex-polska.pl",
    "biznesfinder.pl",
    "targeo.pl",
    "okredo.com",
    "nipregon.pl",
)
_NON_OFFICIAL_EXACT_DOMAINS = (
    *_SKIP_DOMAINS,
    *_DIRECTORY_DEMOTE,
    "wikipedia.org",
    "money.pl",
    "bankier.pl",
    "pb.pl",
    "forbes.pl",
    "forbes.com",
    "pulsbiznesu.pl",
    "biznesradar.pl",
    "stockwatch.pl",
    "inwestycje.pl",
    "investing.com",
    "tvn24.pl",
    "parkiet.com",
    "pap.pl",
    "rocketreach.co",
    "tracxn.com",
    "emis.com",
    "nfz.gov.pl",
    "biznes.gov.pl",
    "stat.gov.pl",
    "ms.gov.pl",
    "uzp.gov.pl",
    "podatki.gov.pl",
    "egospodarka.pl",
    "nafundusz.pl",
    "tavily.com",
    "yelp.com",
)
_NON_OFFICIAL_HOST_LABEL_RE = re.compile(
    r"(?:^|\.)(?:cylex(?:-polska)?|kompass|dnb|emis|zoominfo|owler|crunchbase|"
    r"krs-online|krs-pobierz|bizraport|analizafirm|panoramafirm|biznesfinder|oferteo|"
    r"gowork|znanylekarz|wikipedia|rejestr|ekrs|bip)\.",
    re.IGNORECASE,
)
_DIRECTORY_TITLE_RE = re.compile(
    r"\b(?:opinie,?\s*kontakt|baza\s+firm|dane\s+z\s+krs|wizytówka\s+firmy|"
    r"krs,?\s*nip|nip,?\s*regon|company\s+profile\s*[-–|]|sprawozdanie\s+finansowe\s+\d{4}\s*$)",
    re.IGNORECASE,
)
_PROFILE_PATH_RE = re.compile(
    r"^/(?:krs|firma|firmy|podmiot|podmioty|przetargi|placowki|pn|instrument|swd|"
    r"company|companies|biz|wizytowk[ai]|baza-firm|profile|profiles)/",
    re.IGNORECASE,
)
_HEADER_CHARSET_RE = re.compile(r"charset\s*=\s*['\"]?([a-zA-Z0-9._-]+)", re.IGNORECASE)
_META_CHARSET_RE = re.compile(
    rb"""<meta[^>]+charset\s*=\s*['"]?([a-zA-Z0-9._-]+)""",
    re.IGNORECASE,
)
_LEGAL_SUFFIX_RE = re.compile(
    r"\b(?:SPÓŁKA\s+Z\s+OGRANICZONĄ\s+ODPOWIEDZIALNOŚCIĄ|SPÓŁKA\s+AKCYJNA|"
    r"SPÓŁKA\s+KOMANDYTOWA|SPÓŁKA\s+JAWNA|SP\.?\s*Z\s*O\.?\s*O\.?|S\.?\s*A\.?)\b",
    re.IGNORECASE,
)
_LEGAL_OR_HR_SUBPATH_RE = re.compile(
    r"/(?:polityka[-_ ]?prywatnosci|privacy[-_ ]?policy|rodo|gdpr|regulamin|terms|"
    r"cookies?|kariera|career|careers|rekrutacj[ae]|recruitment|praca|"
    r"informacj[ae][-_ ]o[-_ ]przetwarzaniu)(?:/|$|-)",
    re.IGNORECASE,
)
_LEGAL_OR_HR_TITLE_RE = re.compile(
    r"\b(?:polityka\s+prywatno[sś]ci|privacy\s+policy|klauzula\s+informacyjna|"
    r"polityka\s+cookies|regulamin\s+(?:serwisu|sklepu)|przetwarzani[ea]\s+danych\s+osobowych|"
    r"rodo\b|gdpr\b|rekrutacj\w*|recruitment\b)",
    re.IGNORECASE,
)
_HR_SUBDOMAIN_RE = re.compile(
    r"(?:^|\.)(?:rekrutacja|kariera|careers?|jobs?|recruitment)\.",
    re.IGNORECASE,
)
_CONTACT_OR_HOME_PATH_RE = re.compile(
    r"^/?(?:kontakt|contact|o-firmie|o-nas|about(?:-us)?|impressum|dane-firmy)?/?$",
    re.IGNORECASE,
)


def is_aggregator_url(url: str) -> bool:
    """Return True when URL points to a third-party company catalog or registry aggregator."""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower().strip(".")
    if not host:
        return False
    if any(host == dom or host.endswith(f".{dom}") for dom in _DIRECTORY_DEMOTE):
        return True
    if _NON_OFFICIAL_HOST_LABEL_RE.search(host):
        return True
    return bool(_PROFILE_PATH_RE.match(parts.path or ""))


def is_legal_or_hr_page(url: str, title: str = "") -> bool:
    """Return True for privacy/RODO/cookie/terms/career pages unsuitable for core ops claims."""
    parsed = urlsplit(url)
    host = parsed.hostname or ""
    if _HR_SUBDOMAIN_RE.search(host):
        return True
    path = parsed.path or ""
    if _LEGAL_OR_HR_SUBPATH_RE.search(path):
        return True
    return bool(title and _LEGAL_OR_HR_TITLE_RE.search(title))


class FetchError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class SearchResult:
    title: str
    url: str
    snippet: str


@dataclass(frozen=True, slots=True)
class FetchedPage:
    url: str
    title: str
    text: str
    links: tuple[tuple[str, str], ...] = ()
    requested_url: str = ""
    fetch_status: str = "http_200"
    truncated: bool = False


@dataclass(slots=True)
class CollectedSources:
    sources: list[BISource] = field(default_factory=list)
    texts: dict[str, str] = field(default_factory=dict)
    search_provider: Literal["tavily", "bing", "none"] = "none"
    search_results: int = 0
    pages_fetched: int = 0
    warnings: list[str] = field(default_factory=list)
    skipped_documents: list[str] = field(default_factory=list)
    discovered_website: str | None = None
    discovered_website_evidence: str | None = None
    website_candidate: str | None = None
    website_candidate_reason: str | None = None
    website_candidate_conflict: bool = False


SearchFn = Callable[[str, httpx.AsyncClient, int], Awaitable[tuple[list[SearchResult], str | None]]]


_SECOND_LEVEL_SUFFIXES = {"com.pl", "net.pl", "org.pl", "edu.pl", "gov.pl", "info.pl", "biz.pl"}


def _is_non_official_host(host: str) -> bool:
    """Check domain suffix boundaries and DNS labels (avoids pb.pl vs mpb.pl substring bugs)."""
    clean = host.lower().strip(".")
    if not clean:
        return True
    if any(clean == dom or clean.endswith(f".{dom}") for dom in _NON_OFFICIAL_EXACT_DOMAINS):
        return True
    return bool(_NON_OFFICIAL_HOST_LABEL_RE.search(clean))


_ANNUAL_FIN_SOURCE_RE = re.compile(
    r"(?:\bir\.|/raport[-_ ]?roczn|/sprawozdani|/relacj|/inwestor|/wyniki[-_ ]?roczn|"
    r"\braport\s+roczny\b|\bsprawozdanie\s+finansowe\b|\bannual\s+report\b|\bwyniki\s+za\s+20\d{2}\b)",
    re.IGNORECASE,
)
_LOW_SIGNAL_SOURCE_RE = re.compile(
    r"(?:/(?:kontakt|contact|kariera|career|praca)\b|branch_cat=|/meetings/20(?:0\d|1\d|2[0-3])\b|"
    r"\b(?:kwarta[łl]\w*|q[1-3]\b|[1-3]q\b|półrocz\w*|h1\b)\b)",
    re.IGNORECASE,
)
_SOURCE_YEAR_RE = re.compile(r"\b(20(?:1[5-9]|2[0-9]))\b")


def _search_priority(url: str, official_domain: str | None) -> int:
    host = (urlsplit(url).hostname or "").lower()
    dom = registrable_domain(host)
    if official_domain and dom == official_domain and not is_legal_or_hr_page(url):
        return 0
    if (
        is_legal_or_hr_page(url)
        or any(host == d or host.endswith(f".{d}") for d in _DIRECTORY_DEMOTE)
        or _NON_OFFICIAL_HOST_LABEL_RE.search(host)
    ):
        return 2
    return 1


def _search_sort_key(result: SearchResult, official_domain: str | None) -> tuple[int, int, int]:
    """Rank official/IR and newer annual financial pages ahead of contact/old/interim pages."""
    tier = _search_priority(result.url, official_domain)
    combined = f"{result.url} {result.title} {result.snippet}"
    is_annual = bool(_ANNUAL_FIN_SOURCE_RE.search(combined))
    is_low_sig = bool(_LOW_SIGNAL_SOURCE_RE.search(f"{result.url} {result.title}"))
    fin_rank = 0 if (is_annual and not is_low_sig) else (2 if is_low_sig else 1)
    years = [int(y) for y in _SOURCE_YEAR_RE.findall(f"{result.url} {result.title}")]
    year_rank = -max(years) if years else 0
    return (tier, fin_rank, year_rank)


def _string(value: object) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _node_text(node: object) -> str:
    return str(cast(Any, node).text_content())


def _drop_tree(node: object) -> None:
    cast(Any, node).drop_tree()


def short_company_name(legal_name: str) -> str:
    """Derive a clean search-friendly company name without legal-form boilerplate."""
    cleaned = re.sub(r"[\"'„”«»]", " ", legal_name)
    cleaned = re.sub(r"\.(?=[A-ZĄĆĘŁŃÓŚŹŻ])", ". ", cleaned)
    cleaned = _LEGAL_SUFFIX_RE.sub(" ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ,.-")
    return cleaned or legal_name.strip()


def normalize_website(raw: str | None) -> str | None:
    if not raw:
        return None
    value = raw.strip()
    if not value or value.upper() in {"BRAK", "NIE DOTYCZY", "N/D", "NONE", "-"}:
        return None
    if not value.lower().startswith(("http://", "https://")):
        value = f"https://{value.lstrip('/')}"
    try:
        parsed = urlsplit(str(HttpUrl(value)))
    except ValidationError:
        return None
    path = parsed.path or ""
    query = f"?{parsed.query}" if parsed.query else ""
    host = (parsed.hostname or "").lower()
    port = f":{parsed.port}" if parsed.port else ""
    return f"{parsed.scheme.lower()}://{host}{port}{path}{query}"


def registrable_domain(hostname: str) -> str:
    labels = hostname.lower().strip(".").split(".")
    if len(labels) >= 3 and ".".join(labels[-2:]) in _SECOND_LEVEL_SUFFIXES:
        return ".".join(labels[-3:])
    return ".".join(labels[-2:]) if len(labels) >= 2 else hostname.lower()


def is_useful_search_result(result: SearchResult) -> bool:
    parts = urlsplit(result.url)
    host = (parts.hostname or "").lower()
    if not host or any(host == domain or host.endswith(f".{domain}") for domain in _SKIP_DOMAINS):
        return False
    if parts.path.lower().endswith(_SKIP_EXTENSIONS):
        return False
    return True


def _decode_bing_url(href: str) -> str:
    decoded = html.unescape(href)
    parts = urlsplit(decoded)
    if parts.hostname and parts.hostname.endswith("bing.com"):
        target = parse_qs(parts.query).get("u", [""])[0]
        if target.startswith("a1"):
            raw = target[2:]
            raw += "=" * (-len(raw) % 4)
            try:
                return base64.urlsafe_b64decode(raw).decode("utf-8", "ignore")
            except (ValueError, UnicodeDecodeError):
                return decoded
    return decoded


async def _bing_search(
    query: str, client: httpx.AsyncClient, max_results: int
) -> tuple[list[SearchResult], str | None]:
    try:
        response = await client.get(
            _BING_URL,
            params={"q": query, "setlang": "pl", "count": max_results},
            headers={"Accept-Language": "pl-PL,pl;q=0.9,en;q=0.8"},
        )
    except httpx.TimeoutException:
        return [], "Bing search timed out"
    except httpx.HTTPError:
        return [], "Bing search request failed"
    if response.status_code != 200:
        return [], f"Bing search returned HTTP {response.status_code}"
    if "captcha" in response.text.lower() and "b_algo" not in response.text:
        return [], "Bing returned an anti-bot challenge (skipped)"
    try:
        document = lxml_html.fromstring(response.text)
    except (ValueError, TypeError):
        return [], "Bing search response could not be parsed"
    results: list[SearchResult] = []
    for item in document.cssselect("li.b_algo"):
        anchors = item.cssselect("h2 a")
        if not anchors:
            continue
        anchor = anchors[0]
        href = anchor.get("href")
        if not href:
            continue
        url = _decode_bing_url(href)
        if not url.startswith(("http://", "https://")):
            continue
        title = " ".join(_node_text(anchor).split())
        paragraphs = item.cssselect("p")
        snippet = " ".join(_node_text(paragraphs[0]).split()) if paragraphs else ""
        results.append(SearchResult(title=title or url, url=url, snippet=snippet))
        if len(results) >= max_results:
            break
    return results, None if results else "Bing returned no results"


async def _tavily_search(query: str, max_results: int) -> tuple[list[SearchResult], str | None]:
    api_key = os.environ.get("TAVILY_API_KEY")
    if not api_key:
        return [], "TAVILY_API_KEY not configured"
    from tavily import AsyncTavilyClient  # type: ignore[import-untyped]

    client = AsyncTavilyClient(api_key=api_key)
    try:
        response = await client.search(
            query,
            search_depth="basic",
            max_results=max_results,
            include_answer=False,
            include_raw_content=False,
            timeout=15,
        )
        raw_results = response.get("results") if isinstance(response, dict) else []
        results: list[SearchResult] = []
        if isinstance(raw_results, list):
            for item in raw_results:
                if not isinstance(item, dict):
                    continue
                url = _string(item.get("url"))
                title = _string(item.get("title"))
                content = _string(item.get("content"))
                if not url or not url.startswith(("http://", "https://")):
                    continue
                results.append(SearchResult(title=title or url, url=url, snippet=content or ""))
        return results[:max_results], None if results else "Tavily returned no results"
    except Exception as error:
        return [], f"Tavily search failed ({type(error).__name__})"
    finally:
        await client.close()


async def search_web(
    query: str, client: httpx.AsyncClient, *, max_results: int = 5
) -> tuple[list[SearchResult], str | None]:
    """Use Tavily when TAVILY_API_KEY is configured, otherwise Bing HTML fallback."""
    if os.environ.get("TAVILY_API_KEY"):
        return await _tavily_search(query, max_results)
    return await _bing_search(query, client, max_results)


def active_search_provider() -> Literal["tavily", "bing"]:
    return "tavily" if os.environ.get("TAVILY_API_KEY") else "bing"


def _detect_html_encoding(response: httpx.Response) -> str:
    header_ct = response.headers.get("content-type", "")
    header_match = _HEADER_CHARSET_RE.search(header_ct)
    if header_match:
        return header_match.group(1).strip()
    meta_match = _META_CHARSET_RE.search(response.content[:4096])
    if meta_match:
        return meta_match.group(1).decode("ascii", "ignore").strip() or "utf-8"
    try:
        response.content.decode("utf-8")
        return "utf-8"
    except UnicodeDecodeError:
        return "windows-1250"


_ANTI_BOT_TITLE_RE = re.compile(
    r"^(?:client\s+challenge|just\s+a\s+moment\.{0,3}|attention\s+required!|"
    r"access\s+denied|are\s+you\s+a\s+robot\??|verify\s+you\s+are\s+human)$",
    re.IGNORECASE,
)
_ANTI_BOT_BODY_RE = re.compile(
    r"(?:enable\s+javascript\s+and\s+cookies\s+to\s+continue|"
    r"checking\s+your\s+browser\s+before\s+accessing|"
    r"cf-browser-verification|please\s+turn\s+javascript\s+on)",
    re.IGNORECASE,
)


def is_anti_bot_wall(title: str, text: str) -> bool:
    """Detect Cloudflare / bot-challenge stub pages so they do not pollute corpora or page slots."""
    if _ANTI_BOT_TITLE_RE.match(title.strip()):
        return True
    head = text[:600]
    return len(text) < 2000 and bool(_ANTI_BOT_BODY_RE.search(head))


def _extract_page(
    response: httpx.Response, final_url: str, *, requested_url: str = ""
) -> FetchedPage:
    content_type = response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    fetch_status = f"http_{response.status_code}"
    if content_type and not (
        content_type.startswith("text/html")
        or content_type.startswith("application/xhtml+xml")
        or content_type.startswith("text/plain")
    ):
        raise FetchError("UNSUPPORTED_CONTENT", f"Unsupported content type: {content_type}")
    if len(response.content) > _MAX_PAGE_BYTES:
        raise FetchError("PAGE_TOO_LARGE", "Page exceeded the byte limit")
    if content_type == "text/plain":
        raw_plain = " ".join(response.text.split())
        if not raw_plain:
            raise FetchError("EMPTY_PAGE", "Page contained no text")
        return FetchedPage(
            url=final_url,
            title=final_url,
            text=raw_plain[:_MAX_PAGE_TEXT],
            requested_url=requested_url or final_url,
            fetch_status=fetch_status,
            truncated=len(raw_plain) > _MAX_PAGE_TEXT,
        )
    encoding = _detect_html_encoding(response)
    try:
        parser = lxml_html.HTMLParser(encoding=encoding)
        document = lxml_html.fromstring(response.content, parser=parser)
    except (ValueError, TypeError, LookupError):
        try:
            document = lxml_html.fromstring(
                response.content, parser=lxml_html.HTMLParser(encoding="utf-8")
            )
        except (ValueError, TypeError) as fallback_error:
            raise FetchError("INVALID_HTML", "Page HTML could not be parsed") from fallback_error
    footer_notes: list[str] = []
    for footer_el in document.cssselect("footer"):
        for nav_in_footer in footer_el.cssselect("nav, script, style"):
            _drop_tree(nav_in_footer)
        ftxt = " ".join(_node_text(footer_el).split())
        if ftxt and re.search(r"\b(?:NIP|KRS|REGON|Sp\.|S\.A\.)\b", ftxt, re.IGNORECASE):
            footer_notes.append(ftxt[:500])

    for element in document.cssselect(
        "script, style, noscript, svg, iframe, canvas, form, header, footer, nav"
    ):
        _drop_tree(element)
    title = _string(document.findtext(".//title")) or final_url
    body = document.find("body")
    root = body if body is not None else document
    for block_el in root.iter(
        "td",
        "th",
        "tr",
        "caption",
        "p",
        "div",
        "li",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "dt",
        "dd",
        "blockquote",
        "section",
        "article",
        "br",
    ):
        if block_el.tail is None:
            block_el.tail = " "
        elif block_el.tail and not block_el.tail[0].isspace():
            block_el.tail = f" {block_el.tail}"
    raw_text = " ".join(_node_text(root).split())
    if footer_notes:
        footer_tail = " ".join(footer_notes)
        if footer_tail not in raw_text:
            raw_text = f"{raw_text} | {footer_tail}".strip(" |")
    truncated = len(raw_text) > _MAX_PAGE_TEXT
    text = raw_text[:_MAX_PAGE_TEXT]
    if is_anti_bot_wall(title, text):
        raise FetchError("ANTI_BOT_WALL", "Page returned an anti-bot challenge")
    if len(text) < 40:
        raise FetchError("EMPTY_PAGE", "Page contained no meaningful text")
    links: list[tuple[str, str]] = []
    seen: set[str] = set()
    for anchor in document.cssselect("a[href]"):
        raw_href = anchor.get("href")
        if not raw_href:
            continue
        absolute = urljoin(final_url, raw_href.strip())
        parts = urlsplit(absolute)
        if parts.scheme not in {"http", "https"} or not parts.hostname:
            continue
        normalized = parts._replace(fragment="").geturl()
        if normalized in seen:
            continue
        seen.add(normalized)
        label = " ".join(_node_text(anchor).split())
        links.append((normalized, label[:160]))
        if len(links) >= 300:
            break
    return FetchedPage(
        url=final_url,
        title=title,
        text=text,
        links=tuple(links),
        requested_url=requested_url or final_url,
        fetch_status=fetch_status,
        truncated=truncated,
    )


async def fetch_page(url: str, client: httpx.AsyncClient, *, max_redirects: int = 4) -> FetchedPage:
    """Fetch one public HTML/text page with per-hop SSRF validation and bounded redirects."""
    current = url
    for _ in range(max_redirects + 1):
        try:
            await asyncio.wait_for(_validate_public_url(current), timeout=5)
        except Exception as error:
            raise FetchError("UNSAFE_URL", "URL failed public-target validation") from error
        try:
            response = await client.get(current, follow_redirects=False)
        except httpx.TimeoutException as error:
            raise FetchError("TIMEOUT", "Page request timed out") from error
        except httpx.HTTPError as error:
            raise FetchError("NETWORK_ERROR", "Page request failed") from error
        if response.status_code in {301, 302, 303, 307, 308}:
            location = response.headers.get("location")
            if not location:
                raise FetchError("HTTP_ERROR", "Redirect response had no location")
            current = urljoin(current, location)
            continue
        if response.status_code < 200 or response.status_code >= 300:
            raise FetchError("HTTP_ERROR", f"Page returned HTTP {response.status_code}")
        return _extract_page(response, str(response.url), requested_url=url)
    raise FetchError("REDIRECT_LIMIT", "Page exceeded redirect limit")


async def fetch_website_pages(
    website: str, client: httpx.AsyncClient, *, max_pages: int = 4
) -> tuple[list[FetchedPage], list[str]]:
    """Fetch homepage plus up to three relevant internal about/offer/investor/news pages."""
    pages: list[FetchedPage] = []
    errors: list[str] = []
    try:
        homepage = await fetch_page(website, client)
    except FetchError as error:
        return [], [f"Official website fetch failed ({website}): {error}"]
    pages.append(homepage)
    homepage_host = urlsplit(homepage.url).hostname or urlsplit(website).hostname or ""
    base_domain = registrable_domain(homepage_host)
    candidates: list[str] = []
    for link_url, label in homepage.links:
        parts = urlsplit(link_url)
        host = (parts.hostname or "").lower()
        if registrable_domain(host) != base_domain:
            continue
        if parts.path.lower().endswith(_SKIP_EXTENSIONS):
            continue
        if not (_WEBSITE_LINK_RE.search(label) or _WEBSITE_LINK_RE.search(parts.path)):
            continue
        if link_url == homepage.url or link_url in candidates:
            continue
        candidates.append(link_url)
        if len(candidates) >= max_pages - 1:
            break
    if candidates:
        results = await asyncio.gather(
            *(fetch_page(url, client) for url in candidates),
            return_exceptions=True,
        )
        for url, result in zip(candidates, results, strict=True):
            if isinstance(result, FetchedPage):
                pages.append(result)
            elif isinstance(result, FetchError):
                errors.append(f"Subpage fetch failed ({urlsplit(url).path or '/'}): {result}")
            else:
                errors.append(f"Subpage fetch failed ({urlsplit(url).path or '/'})")
    return pages, errors


def _source_id(prefix: str, index: int) -> str:
    return f"{prefix}-{index:03d}"


_LABELED_NIP_RE = re.compile(r"\bNIP[:\s#-]*([0-9][0-9\-\s]{8,14}[0-9])\b", re.IGNORECASE)
_LABELED_KRS_RE = re.compile(r"\bKRS[:\s#-]*([0-9]{10})\b", re.IGNORECASE)


def _website_registry_check(
    page_text: str, target_nip: str, target_krs: str | None = None
) -> tuple[bool, str | None]:
    """Return (confirmed_for_target, conflict_reason)."""
    compact_text = re.sub(r"[\s-]", "", page_text)
    found_nips = [re.sub(r"[\s-]", "", m) for m in _LABELED_NIP_RE.findall(page_text)]
    valid_nips = [n for n in found_nips if len(n) == 10]
    foreign_nips = [n for n in valid_nips if n != target_nip]
    if foreign_nips:
        return False, f"Domain displays a different entity NIP ({foreign_nips[0]})."
    if target_krs:
        found_krs = _LABELED_KRS_RE.findall(page_text)
        foreign_krs = [k for k in found_krs if k != target_krs]
        if foreign_krs:
            return False, f"Domain displays a different entity KRS ({foreign_krs[0]})."
    if target_nip in compact_text:
        return True, None
    if target_krs and target_krs in compact_text:
        return True, None
    return False, None


def check_domain_pages_conflict(
    pages: list[tuple[str, str]],
    target_nip: str,
    target_krs: str | None = None,
) -> str | None:
    """Detect whether pages on a candidate domain identify another NIP/KRS entity."""
    homepage_confirmed = False
    other_conflicts: list[str] = []
    for url, text in pages:
        path = urlsplit(url).path or "/"
        is_key_page = bool(_CONTACT_OR_HOME_PATH_RE.match(path))
        confirmed, conflict = _website_registry_check(text, target_nip, target_krs)
        if is_key_page:
            if conflict:
                return conflict
            if confirmed and path in {"", "/"}:
                homepage_confirmed = True
        elif conflict:
            other_conflicts.append(conflict)
    if other_conflicts and not homepage_confirmed:
        return other_conflicts[0]
    return None


def _looks_like_company_homepage(
    url: str,
    page_text: str,
    short_name: str,
    nip: str,
    *,
    krs: str | None = None,
    page_title: str = "",
) -> bool:
    """Confirm target-entity proof while excluding social, legal, and directory pages."""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if _is_non_official_host(host):
        return False
    if _PROFILE_PATH_RE.match(parts.path or ""):
        return False
    if is_legal_or_hr_page(url, page_title):
        return False
    if page_title and _DIRECTORY_TITLE_RE.search(page_title):
        return False
    # Multiple distinct labeled NIPs indicate a multi-company catalog or comparison page
    all_nips = {re.sub(r"[\s-]", "", m) for m in _LABELED_NIP_RE.findall(page_text)}
    valid_nips = {n for n in all_nips if len(n) == 10}
    if len(valid_nips) > 1:
        return False
    confirmed, conflict = _website_registry_check(page_text, nip, krs)
    if conflict or not confirmed:
        return False
    _ = short_name
    return True


def _domain_looks_related(url: str, short_name: str) -> bool:
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if _is_non_official_host(host):
        return False
    if _PROFILE_PATH_RE.match(parts.path or ""):
        return False
    tokens = [
        tok.casefold() for tok in re.findall(r"[a-zA-ZąćęłńóśźżĄĆĘŁŃÓŚŹŻ0-9]{3,}", short_name)
    ]
    return any(tok in host for tok in tokens[:2])


_AMBIGUOUS_NAME_TOKENS = {
    "grupa",
    "group",
    "holding",
    "polska",
    "poland",
    "retail",
    "medical",
    "services",
    "solutions",
    "tech",
    "it",
    "studio",
    "consulting",
    "capital",
}


def build_search_queries(
    *,
    nip: str,
    legal_name: str,
    official_domain: str | None = None,
    krs_number: str | None = None,
    city: str | None = None,
) -> list[str]:
    """Build entity-anchored public search queries for identity, profile, finance, and news."""
    short = short_company_name(legal_name)
    words = [w for w in short.split() if len(w) >= 2]
    non_generic = [w for w in words if w.casefold() not in _AMBIGUOUS_NAME_TOKENS]
    is_ambiguous = (
        len(short) <= 5
        or len(words) <= 1
        or (len(non_generic) <= 1 and any(w.casefold() in _AMBIGUOUS_NAME_TOKENS for w in words))
    )
    quoted_short = f'"{short}"' if len(words) <= 4 else short
    city_hint = f" {city}" if city and city.casefold() not in short.casefold() else ""
    anchor = (
        f"{quoted_short}{city_hint} NIP {nip}" if is_ambiguous else f"{quoted_short}{city_hint}"
    )

    q_identity = f"{quoted_short}{city_hint} NIP {nip} kontakt"
    if official_domain:
        q_profile = f"site:{official_domain} o firmie oferta"
        q_finance = f"{quoted_short}{city_hint} raport finansowy przychody 2025"
    else:
        q_profile = f"{anchor} działalność oferta"
        id_anchor = f"KRS {krs_number}" if (krs_number and not is_ambiguous) else f"NIP {nip}"
        q_finance = f"{quoted_short}{city_hint} {id_anchor} przychody wynik 2025"
    q_news = f"{anchor} aktualności inwestycje 2025 2026"
    return [q_identity, q_profile, q_finance, q_news]


async def collect_web_intelligence(
    *,
    nip: str,
    legal_name: str,
    krs_website: str | None,
    krs_number: str | None = None,
    city: str | None = None,
    client: httpx.AsyncClient | None = None,
    search_fn: SearchFn | None = None,
    max_search_pages: int = 7,
) -> CollectedSources:
    """Gather official website pages + multi-angle web search results + external full pages."""
    collected = CollectedSources()
    short = short_company_name(legal_name)
    collected.search_provider = active_search_provider() if search_fn is None else "tavily"

    owns_client = client is None
    active_client = client or httpx.AsyncClient(
        timeout=httpx.Timeout(10.0, connect=5.0),
        headers={"User-Agent": _USER_AGENT},
    )
    run_search = search_fn or (lambda q, c, n: search_web(q, c, max_results=n))
    try:
        official_site = normalize_website(krs_website)
        official_dom_hint = (
            registrable_domain(urlsplit(official_site).hostname or "") if official_site else None
        )
        queries = build_search_queries(
            nip=nip,
            legal_name=legal_name,
            official_domain=official_dom_hint,
            krs_number=krs_number,
            city=city,
        )

        async def do_official() -> tuple[list[FetchedPage], list[str]]:
            if not official_site:
                return [], []
            return await fetch_website_pages(official_site, active_client, max_pages=4)

        search_tasks = [run_search(q, active_client, 5) for q in queries]
        official_res, search_outcomes = await asyncio.gather(
            do_official(), asyncio.gather(*search_tasks)
        )

        official_pages, official_errs = official_res
        collected.warnings.extend(official_errs)

        seen_urls: set[str] = set()
        src_counter = 1

        def add_source(
            *,
            prefix: str,
            title: str,
            url: str,
            kind: SourceKind,
            text: str,
            full_text: bool,
            final_url: str | None = None,
            fetch_status: str = "http_200",
            truncated: bool = False,
        ) -> str | None:
            nonlocal src_counter
            try:
                validated_url = HttpUrl(url)
                validated_final = HttpUrl(final_url) if final_url else validated_url
            except ValidationError:
                return None
            sid = _source_id(prefix, src_counter)
            src_counter += 1
            digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
            collected.sources.append(
                BISource(
                    source_id=sid,
                    title=title[:240] or url,
                    url=validated_url,
                    retrieved_at=datetime.now(UTC),
                    kind=kind,
                    full_text=full_text,
                    final_url=validated_final,
                    fetch_status=fetch_status,
                    truncated=truncated,
                    content_sha256=digest,
                )
            )
            collected.texts[sid] = text
            if full_text:
                collected.pages_fetched += 1
            return sid

        for page in official_pages:
            seen_urls.add(page.url)
            add_source(
                prefix="web-site",
                title=page.title,
                url=page.requested_url or page.url,
                kind="official_website",
                text=page.text,
                full_text=True,
                final_url=page.url,
                fetch_status=page.fetch_status,
                truncated=page.truncated,
            )

        useful_results: list[SearchResult] = []
        for idx, (results, warn) in enumerate(search_outcomes):
            if warn and not results:
                collected.warnings.append(f"Search query {idx + 1}: {warn}")
            collected.search_results += len(results)
            for item in results:
                if item.url in seen_urls:
                    continue
                if urlsplit(item.url).path.lower().endswith(_SKIP_EXTENSIONS):
                    if len(collected.skipped_documents) < 5:
                        collected.skipped_documents.append(item.url)
                    continue
                if not is_useful_search_result(item):
                    continue
                seen_urls.add(item.url)
                useful_results.append(item)

        # Fetch top external search pages concurrently (prioritizing official/news over directories)
        official_dom = (
            registrable_domain(urlsplit(official_site).hostname or "") if official_site else None
        )
        prioritized = sorted(useful_results, key=lambda item: _search_sort_key(item, official_dom))
        fetch_candidates: list[SearchResult] = []
        domain_counts: dict[str, int] = {}
        for item in prioritized:
            dom = registrable_domain(urlsplit(item.url).hostname or "")
            if domain_counts.get(dom, 0) >= 2:
                continue
            domain_counts[dom] = domain_counts.get(dom, 0) + 1
            fetch_candidates.append(item)
            if len(fetch_candidates) >= max_search_pages:
                break

        fetched_pages: dict[str, FetchedPage] = {}
        if fetch_candidates:
            page_results = await asyncio.gather(
                *(fetch_page(item.url, active_client) for item in fetch_candidates),
                return_exceptions=True,
            )
            for item, outcome in zip(fetch_candidates, page_results, strict=True):
                if isinstance(outcome, FetchedPage):
                    fetched_pages[item.url] = outcome
                elif isinstance(outcome, FetchError):
                    collected.warnings.append(
                        f"External read failed ({urlsplit(item.url).netloc}): {outcome}"
                    )

        # Verify website candidates strictly via entity NIP/KRS across all pages of the domain
        if official_site is None:
            for item in fetch_candidates:
                cand_page = fetched_pages.get(item.url)
                if cand_page is None:
                    continue
                if _looks_like_company_homepage(
                    cand_page.url,
                    cand_page.text,
                    short,
                    nip,
                    krs=krs_number,
                    page_title=cand_page.title,
                ):
                    parts = urlsplit(cand_page.url)
                    cand_root = f"{parts.scheme}://{parts.netloc}"
                    cand_dom = registrable_domain(parts.hostname or "")
                    extra_pages, extra_errs = await fetch_website_pages(
                        cand_root, active_client, max_pages=3
                    )
                    collected.warnings.extend(extra_errs)
                    dom_pages: list[tuple[str, str]] = [
                        (p.url, p.text)
                        for p in (cand_page, *extra_pages, *fetched_pages.values())
                        if registrable_domain(urlsplit(p.url).hostname or "") == cand_dom
                    ]
                    dom_conflict = check_domain_pages_conflict(dom_pages, nip, krs_number)
                    if dom_conflict:
                        collected.website_candidate = cand_root
                        collected.website_candidate_conflict = True
                        collected.website_candidate_reason = (
                            f"Witryna podmiotu powiązanego ({cand_root}): {dom_conflict}"
                        )
                        for ep in extra_pages:
                            if ep.url not in {p.url for p in fetched_pages.values()}:
                                fetched_pages[ep.url] = ep
                                useful_results.append(
                                    SearchResult(title=ep.title, url=ep.url, snippet="")
                                )
                        continue
                    collected.discovered_website = cand_root
                    collected.discovered_website_evidence = cand_page.url
                    for ep in extra_pages:
                        if ep.url not in {p.url for p in fetched_pages.values()}:
                            add_source(
                                prefix="web-site",
                                title=ep.title,
                                url=ep.requested_url or ep.url,
                                kind="official_website",
                                text=ep.text,
                                full_text=True,
                                final_url=ep.url,
                                fetch_status=ep.fetch_status,
                                truncated=ep.truncated,
                            )
                    break
                # Check if related domain had a conflicting parent/group NIP or lacked confirmation
                if collected.website_candidate is None and _domain_looks_related(
                    cand_page.url, short
                ):
                    parts = urlsplit(cand_page.url)
                    cand_root = f"{parts.scheme}://{parts.netloc}"
                    cand_dom = registrable_domain(parts.hostname or "")
                    _, conflict_reason = _website_registry_check(cand_page.text, nip, krs_number)
                    if not conflict_reason:
                        # Probe homepage of related domain so parent NIP/KRS in footer is caught
                        root_pages, _ = await fetch_website_pages(
                            cand_root, active_client, max_pages=2
                        )
                        for rp in root_pages:
                            if rp.url not in {p.url for p in fetched_pages.values()}:
                                fetched_pages[rp.url] = rp
                                useful_results.append(
                                    SearchResult(title=rp.title, url=rp.url, snippet="")
                                )
                        dom_pages = [
                            (p.url, p.text)
                            for p in (*root_pages, cand_page, *fetched_pages.values())
                            if registrable_domain(urlsplit(p.url).hostname or "") == cand_dom
                        ]
                        conflict_reason = check_domain_pages_conflict(dom_pages, nip, krs_number)
                    collected.website_candidate = cand_root
                    if conflict_reason:
                        collected.website_candidate_conflict = True
                        collected.website_candidate_reason = (
                            f"Witryna podmiotu powiązanego ({cand_root}): {conflict_reason}"
                        )
                    else:
                        collected.website_candidate_reason = (
                            f"Candidate domain ({cand_root}) matches brand name without "
                            "confirmed entity NIP/KRS on retrieved pages."
                        )

        for item in useful_results:
            ext_page = fetched_pages.get(item.url)
            if ext_page is not None:
                is_official = (
                    official_site is not None
                    and registrable_domain(urlsplit(ext_page.url).hostname or "")
                    == registrable_domain(urlsplit(official_site).hostname or "")
                ) or (
                    collected.discovered_website is not None
                    and registrable_domain(urlsplit(ext_page.url).hostname or "")
                    == registrable_domain(urlsplit(collected.discovered_website).hostname or "")
                )
                add_source(
                    prefix="web-page",
                    title=ext_page.title,
                    url=ext_page.requested_url or ext_page.url,
                    kind="official_website" if is_official else "web_page",
                    text=ext_page.text,
                    full_text=True,
                    final_url=ext_page.url,
                    fetch_status=ext_page.fetch_status,
                    truncated=ext_page.truncated,
                )
            elif item.snippet.strip():
                add_source(
                    prefix="web-snip",
                    title=item.title,
                    url=item.url,
                    kind="web_search",
                    text=item.snippet.strip(),
                    full_text=False,
                    final_url=item.url,
                    fetch_status="snippet_only",
                    truncated=False,
                )
    finally:
        if owns_client:
            await active_client.aclose()
    return collected
