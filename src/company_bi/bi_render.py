"""Deterministic HTML and Markdown rendering for the 10-section BI report."""

# ruff: noqa: E501 - embedded CSS/HTML and report copy use long lines

from __future__ import annotations

import html
from collections.abc import Iterable, Mapping
from urllib.parse import quote

from company_bi.bi_models import (
    AnalysisItem,
    BISource,
    CompanyIntelligenceReport,
    GapItem,
)
from company_bi.models import EvidenceRef
from company_bi.report import REPORT_CSS, ReportFact

BI_CSS = (
    REPORT_CSS
    + """
.ai-box { border: 1px solid #c7d2fe; background: #eef2ff; border-radius: 12px; padding: 18px 20px; margin: 12px 0 20px; }
.ai-box h2 { margin-top: 0; }
.ai-label { display: inline-block; font-size: 11px; font-weight: 700; letter-spacing: .04em; text-transform: uppercase;
  color: #3730a3; background: #e0e7ff; padding: 2px 8px; border-radius: 999px; margin-bottom: 8px; }
.hypothesis { border-left: 3px solid #f59e0b; background: #fffbeb; padding: 10px 12px; border-radius: 6px; margin: 8px 0; }
.signal { border-left: 3px solid #0f766e; background: #f0fdfa; padding: 10px 12px; border-radius: 6px; margin: 8px 0; }
.event { border: 1px solid #e2e8f0; border-radius: 10px; padding: 12px 14px; margin: 10px 0; background: #fff; }
.event h3 { margin: 0 0 4px; font-size: 15px; }
.event .date { color: #64748b; font-size: 12px; font-weight: 600; margin-bottom: 6px; }
.claims { margin: 6px 0 14px; padding-left: 18px; }
.claims li { margin-bottom: 8px; }
.evidence-inline { display: block; font-size: 12px; color: #475569; margin-top: 3px; overflow-wrap: anywhere; }
.muted-box { background: #f8fafc; border: 1px dashed #cbd5e1; border-radius: 8px; padding: 12px 14px; color: #475569; font-size: 14px; }
.questions { margin: 6px 0; padding-left: 22px; }
.questions li { margin-bottom: 8px; }
.exec-meta { display: flex; flex-wrap: wrap; gap: 6px 16px; font-size: 12px; color: #475569; margin-top: 16px;
  padding: 10px 12px; background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 8px; }
.synthesis-notice { border: 1px solid #f59e0b; background: #fffbeb; color: #92400e; border-radius: 8px; padding: 10px 12px; margin: 10px 0 14px; font-size: 13px; }
"""
)


def _synthesis_notice(report: CompanyIntelligenceReport) -> str | None:
    stage = report.execution.synthesis_stage
    if stage == "SYNTHESIS_FALLBACK":
        return (
            "Notice (SYNTHESIS_FALLBACK): AI narrative synthesis was limited or verification "
            "failed; showing deterministic summary and neutral discovery templates based only on "
            "verified registry and source facts."
        )
    if stage == "SYNTHESIS_PARTIAL":
        return (
            "Notice (SYNTHESIS_PARTIAL): Some unverified or rejected synthesis statements were "
            "filtered out by the grounding gate; only verified elements remain."
        )
    return None


def _md(value: object) -> str:
    text = str(value).replace("\r\n", " ").replace("\r", " ").replace("\n", " ")
    return "".join("\\" + char if char in r"\`*_{}[]<>()#+!|" else char for char in text)


def _md_link(label: object, url: str) -> str:
    safe = quote(url, safe=":/?#@&=+$,;%~.*!-_")
    return f"[{_md(label)}]({safe})"


def _state_label(state: str) -> str:
    return state.upper()


def _evidence_md(refs: Iterable[EvidenceRef], source_urls: dict[str, str]) -> str:
    parts: list[str] = []
    for ref in refs:
        url = source_urls.get(ref.source_id, "")
        source = _md_link(ref.source_id, url) if url else _md(ref.source_id)
        parts.append(f"{source}: `{_md(ref.excerpt)}`")
    return "; ".join(parts) if parts else "-"


def _sources_md(ids: Iterable[str], source_urls: dict[str, str]) -> str:
    parts = [
        _md_link(source_id, source_urls[source_id]) for source_id in ids if source_id in source_urls
    ]
    return ", ".join(parts) if parts else "-"


def _fact_md(fact: ReportFact, source_urls: dict[str, str]) -> str:
    if fact.state == "supported" and fact.value is not None:
        value = fact.value
    elif fact.state == "uncertain":
        value = f"{fact.value or ''} — {fact.reason or 'requires verification'}".strip(" —")
    else:
        value = fact.reason or "Unknown"
    return f"- **{_md(fact.label)}** — **{_state_label(fact.state)}**: {_md(value)}" + (
        f" (Evidence: {_evidence_md(fact.evidence, source_urls)})" if fact.evidence else ""
    )


def _claims_md(facts: list[ReportFact], source_urls: dict[str, str]) -> str:
    if not facts:
        return "UNKNOWN — no verified information found in retrieved sources."
    return "\n".join(_fact_md(fact, source_urls) for fact in facts)


def _analysis_md(item: AnalysisItem, source_urls: dict[str, str]) -> str:
    basis = _sources_md(item.basis_source_ids, source_urls)
    suffix = f" _(basis: {basis})_" if item.basis_source_ids else ""
    return f"- {_md(item.text)}{suffix}"


def render_bi_markdown(report: CompanyIntelligenceReport) -> str:
    """Render the complete 10-section BI report in Markdown."""
    source_urls = {source.source_id: str(source.url) for source in report.sources}
    cost_label = "no data" if report.execution.cost_usd is None else f"${report.execution.cost_usd}"
    lines: list[str] = [
        f"# {_md(report.company_name)} — Company Intelligence Report",
        "",
        f"- **NIP:** {_md(report.nip)}",
        f"- **Run ID:** {_md(report.run_id)}",
        f"- **Generated at:** {_md(report.generated_at.isoformat())}",
        f"- **Completeness:** {_md(report.completeness.status)} "
        f"({report.completeness.supported_fields}/{report.completeness.total_fields} tracked sections supported)",
        f"- **Execution:** model `{_md(report.execution.model)}` (`{_md(report.execution.ai_status)}`, "
        f"synthesis `{_md(report.execution.synthesis_stage or 'SYNTHESIS_COMPLETE')}`), "
        f"{report.execution.duration_ms} ms, search `{_md(report.execution.search_provider)}` "
        f"({report.execution.pages_fetched} pages), cost: {cost_label}",
        "",
        "## 1. Executive Summary",
        "",
        "_AI synthesis and interpretation; clearly separated from verified facts below._",
        "",
        *(
            [f"> **{_md(notice)}**", ""]
            if (notice := _synthesis_notice(report)) is not None
            else []
        ),
        _md(report.executive_summary),
        "",
        "**Key observations**",
        "",
    ]
    if report.key_observations:
        lines.extend(_analysis_md(item, source_urls) for item in report.key_observations)
    else:
        lines.append("- No additional key observations generated.")

    lines.extend(["", "## 2. Company Identity", ""])
    lines.extend(_fact_md(fact, source_urls) for fact in report.identity)

    lines.extend(["", "## 3. Business Profile", ""])
    lines.append(_fact_md(report.business_profile.what_company_does, source_urls))
    for label, facts in (
        ("Products and services", report.business_profile.products_services),
        ("Industries", report.business_profile.industries),
        ("Customer segments", report.business_profile.customer_segments),
        ("Markets", report.business_profile.markets),
        ("Business model", report.business_profile.business_model),
    ):
        lines.extend(["", f"### {label}", "", _claims_md(facts, source_urls)])

    lines.extend(["", "## 4. Financial Intelligence", ""])
    if report.financial_intelligence.facts:
        lines.extend(
            [
                "| Metric | Period | Value | Currency | State | Evidence |",
                "| --- | --- | --- | --- | --- | --- |",
            ]
        )
        for item in report.financial_intelligence.facts:
            lines.append(
                f"| {_md(item.metric)} | {_md(item.period)} | {_md(item.value)} | "
                f"{_md(item.currency or 'not stated')} | **{_state_label(item.state)}** | "
                f"{_evidence_md(item.evidence, source_urls)} |"
            )
    else:
        lines.append(
            "UNKNOWN — no verifiable financial figures with period and source were extracted."
        )
    if report.financial_intelligence.gaps:
        lines.extend(
            [
                "",
                "**Financial gaps**",
                "",
                *(f"- {_md(gap)}" for gap in report.financial_intelligence.gaps),
            ]
        )
    if report.financial_intelligence.interpretation:
        lines.extend(
            [
                "",
                "_AI financial interpretation (not a verified fact):_",
                "",
                *(
                    _analysis_md(item, source_urls)
                    for item in report.financial_intelligence.interpretation
                ),
            ]
        )

    lines.extend(["", "## 5. Organizational Intelligence", ""])
    if report.organizational_intelligence.facts:
        lines.extend(
            _fact_md(fact, source_urls) for fact in report.organizational_intelligence.facts
        )
    else:
        lines.append("UNKNOWN — no verified organizational details retrieved.")
    if report.organizational_intelligence.notes:
        lines.extend(
            [
                "",
                "_AI organizational notes (not a verified fact):_",
                "",
                *(
                    _analysis_md(item, source_urls)
                    for item in report.organizational_intelligence.notes
                ),
            ]
        )

    lines.extend(["", "## 6. Market Activity", ""])
    if report.market_activity.events:
        for event in report.market_activity.events:
            lines.extend(
                [
                    f"### {_md(event.title)}",
                    f"- **Date:** {_md(event.event_date or 'not stated')}",
                    f"- **State:** **{_state_label(event.state)}**",
                    f"- **Summary:** {_md(event.summary)}",
                    f"- **Evidence:** {_evidence_md(event.evidence, source_urls)}",
                    "",
                ]
            )
    else:
        lines.append("UNKNOWN — no verifiable recent business events found in retrieved sources.")
    if report.market_activity.gaps:
        lines.extend(["", *(f"- {_md(gap)}" for gap in report.market_activity.gaps)])

    lines.extend(
        [
            "",
            "## 7. Business Signals & Opportunities",
            "",
            "### Signals (evidence-linked)",
            "",
        ]
    )
    if report.signals_and_opportunities.signals:
        lines.extend(
            _analysis_md(item, source_urls) for item in report.signals_and_opportunities.signals
        )
    else:
        lines.append("- No evidence-backed business signals identified.")
    lines.extend(["", "### Opportunities / hypotheses (AI-generated, not verified facts)", ""])
    if report.signals_and_opportunities.opportunities:
        lines.extend(
            _analysis_md(item, source_urls)
            for item in report.signals_and_opportunities.opportunities
        )
    else:
        lines.append("- No opportunity hypotheses generated.")

    lines.extend(
        [
            "",
            "## 8. Discovery Questions",
            "",
            "_AI-generated questions for a sales/discovery conversation._",
            "",
        ]
    )
    if report.discovery_questions:
        lines.extend(
            f"{index}. {_md(question)}"
            for index, question in enumerate(report.discovery_questions, 1)
        )
    else:
        lines.append("- No discovery questions generated.")

    lines.extend(["", "## 9. Information Gaps & Uncertainties", ""])
    if report.information_gaps:
        lines.extend(
            [
                "| Area | Kind | Description |",
                "| --- | --- | --- |",
                *(
                    f"| {_md(gap.area)} | {_md(gap.kind)} | {_md(gap.description)} |"
                    for gap in report.information_gaps
                ),
            ]
        )
    else:
        lines.append("No information gaps recorded.")
    if report.limitations:
        lines.extend(
            ["", "**Limitations**", "", *(f"- {_md(item)}" for item in report.limitations)]
        )

    lines.extend(["", "## 10. Sources & Evidence", ""])
    for source in report.sources:
        lines.extend(
            [
                f"- **{_md(source.source_id)}** ({_md(source.kind)}"
                f"{', full text' if source.full_text else ', snippet'}) — "
                f"{_md_link(source.title, str(source.url))}",
                f"  - Retrieved: {_md(source.retrieved_at.isoformat())}",
            ]
        )
    lines.extend(
        [
            "",
            "---",
            f"Generated by NIPtoCompanyBI with {_md(report.execution.model)}. "
            f"Model requests: {report.execution.model_requests}; tokens: "
            f"{report.execution.input_tokens} in / {report.execution.output_tokens} out; "
            f"cost: {cost_label}. Verified facts and AI hypotheses are separated.",
            "",
        ]
    )
    return "\n".join(lines)


def _badge(state: str) -> str:
    return (
        f'<span class="badge state-{html.escape(state)}">{html.escape(_state_label(state))}</span>'
    )


def _evidence_html(refs: Iterable[EvidenceRef], source_by_id: Mapping[str, BISource]) -> str:
    parts: list[str] = []
    for ref in refs:
        source = source_by_id.get(ref.source_id)
        if source is not None:
            url = html.escape(str(source.url), quote=True)
            sid = html.escape(ref.source_id)
            link = f'<a href="{url}" target="_blank" rel="noreferrer">{sid}</a>'
        else:
            link = html.escape(ref.source_id)
        parts.append(f"{link}: <code>{html.escape(ref.excerpt)}</code>")
    return "<br>".join(parts) if parts else "—"


def _fact_row_html(fact: ReportFact, source_by_id: Mapping[str, BISource]) -> str:
    escape = html.escape
    if fact.state == "supported" and fact.value is not None:
        if fact.key == "website" and fact.value.startswith(("http://", "https://")):
            value = (
                f'<a href="{escape(fact.value, quote=True)}" target="_blank" '
                f'rel="noreferrer"><strong>{escape(fact.value)}</strong></a>'
            )
        else:
            value = f"<strong>{escape(fact.value)}</strong>"
    elif fact.state == "uncertain":
        value = (
            f"<strong>{escape(fact.value or '')}</strong><br>"
            f'<span class="muted">{escape(fact.reason or "")}</span>'
        )
    else:
        value = f'<span class="muted">{escape(fact.reason or "Unknown")}</span>'
    return (
        "<tr>"
        f"<td>{escape(fact.label)}</td>"
        f"<td>{_badge(fact.state)}</td>"
        f"<td>{value}</td>"
        f'<td class="evidence">{_evidence_html(fact.evidence, source_by_id)}</td>'
        "</tr>"
    )


def _fact_table_html(facts: list[ReportFact], source_by_id: Mapping[str, BISource]) -> str:
    if not facts:
        return (
            '<p class="muted-box">UNKNOWN — no verified information found in retrieved sources.</p>'
        )
    rows = "".join(_fact_row_html(fact, source_by_id) for fact in facts)
    return (
        "<table><thead><tr><th>Field</th><th>State</th><th>Value / reason</th><th>Evidence</th></tr></thead>"
        f"<tbody>{rows}</tbody></table>"
    )


def _claims_html(facts: list[ReportFact], source_by_id: Mapping[str, BISource]) -> str:
    if not facts:
        return (
            '<p class="muted-box">UNKNOWN — no verified information found in retrieved sources.</p>'
        )
    escape = html.escape
    items: list[str] = []
    for fact in facts:
        reason_html = (
            f'<br><span class="muted">{escape(fact.reason)}</span>'
            if fact.state != "supported" and fact.reason
            else ""
        )
        items.append(
            "<li>"
            f"<strong>{escape(fact.value or fact.reason or 'Unknown')}</strong> {_badge(fact.state)}"
            f"{reason_html}"
            f'<span class="evidence-inline">{_evidence_html(fact.evidence, source_by_id)}</span>'
            "</li>"
        )
    return f'<ul class="claims">{"".join(items)}</ul>'


def _analysis_html(
    items: list[AnalysisItem], source_by_id: Mapping[str, BISource], css: str
) -> str:
    if not items:
        return '<p class="muted-box">None generated.</p>'
    escape = html.escape
    blocks: list[str] = []
    for item in items:
        links = []
        for sid in item.basis_source_ids:
            source = source_by_id.get(sid)
            if source is not None:
                links.append(
                    f'<a href="{escape(str(source.url), quote=True)}" target="_blank" '
                    f'rel="noreferrer">{escape(sid)}</a>'
                )
        basis = f'<span class="evidence-inline">Basis: {", ".join(links)}</span>' if links else ""
        blocks.append(f'<div class="{css}"><div>{escape(item.text)}</div>{basis}</div>')
    return "".join(blocks)


def _gaps_html(gaps: list[GapItem]) -> str:
    if not gaps:
        return '<p class="muted-box">No gaps recorded.</p>'
    escape = html.escape
    rows = "".join(
        f'<tr><td>{escape(gap.area)}</td><td><span class="badge state-unknown">{escape(gap.kind)}</span></td><td>{escape(gap.description)}</td></tr>'
        for gap in gaps
    )
    return (
        "<table><thead><tr><th>Area</th><th>Kind</th><th>Description</th></tr></thead>"
        f"<tbody>{rows}</tbody></table>"
    )


def render_bi_html_fragment(report: CompanyIntelligenceReport) -> str:
    """Render the escaped 10-section BI report HTML body."""
    escape = html.escape
    source_by_id = {source.source_id: source for source in report.sources}
    missing = ", ".join(key for key in report.completeness.missing_fields)
    missing_html = (
        f'<p class="missing">Missing / unsupported tracked areas: {escape(missing)}</p>'
        if missing
        else ""
    )

    key_obs_html = (
        _analysis_html(report.key_observations, source_by_id, "signal")
        if report.key_observations
        else ""
    )

    profile = report.business_profile
    profile_html = _fact_table_html([profile.what_company_does], source_by_id)
    for title, facts in (
        ("Products and services", profile.products_services),
        ("Industries", profile.industries),
        ("Customer segments", profile.customer_segments),
        ("Markets", profile.markets),
        ("Business model", profile.business_model),
    ):
        profile_html += f"<h3>{escape(title)}</h3>{_claims_html(facts, source_by_id)}"

    financial = report.financial_intelligence
    if financial.facts:
        fin_rows = "".join(
            "<tr>"
            f"<td>{escape(item.metric)}</td><td>{escape(item.period)}</td>"
            f"<td><strong>{escape(item.value)}</strong></td><td>{escape(item.currency or 'not stated')}</td>"
            f'<td>{_badge(item.state)}</td><td class="evidence">{_evidence_html(item.evidence, source_by_id)}</td>'
            "</tr>"
            for item in financial.facts
        )
        financial_html = (
            "<table><thead><tr><th>Metric</th><th>Period</th><th>Value</th><th>Currency</th><th>State</th><th>Evidence</th></tr></thead>"
            f"<tbody>{fin_rows}</tbody></table>"
        )
    else:
        financial_html = '<p class="muted-box">UNKNOWN — no verifiable financial figures with period and source were extracted.</p>'
    if financial.gaps:
        financial_html += (
            '<ul class="limitations">'
            + "".join(f"<li>{escape(g)}</li>" for g in financial.gaps)
            + "</ul>"
        )
    if financial.interpretation:
        financial_html += '<h3>AI financial interpretation <span class="ai-label">AI · not a verified fact</span></h3>'
        financial_html += _analysis_html(financial.interpretation, source_by_id, "ai-box")

    market = report.market_activity
    if market.events:
        event_html = "".join(
            '<div class="event">'
            f'<div class="date">{escape(event.event_date or "Date not stated")} · {_badge(event.state)}</div>'
            f"<h3>{escape(event.title)}</h3>"
            f"<div>{escape(event.summary)}</div>"
            f'<span class="evidence-inline">{_evidence_html(event.evidence, source_by_id)}</span>'
            "</div>"
            for event in market.events
        )
    else:
        event_html = '<p class="muted-box">UNKNOWN — no verifiable recent business events found in retrieved sources.</p>'
    if market.gaps:
        event_html += (
            '<ul class="limitations">'
            + "".join(f"<li>{escape(g)}</li>" for g in market.gaps)
            + "</ul>"
        )

    signals = report.signals_and_opportunities
    signals_html = _analysis_html(signals.signals, source_by_id, "signal")
    opportunities_html = _analysis_html(signals.opportunities, source_by_id, "hypothesis")

    questions_html = (
        '<ol class="questions">'
        + "".join(f"<li>{escape(q)}</li>" for q in report.discovery_questions)
        + "</ol>"
        if report.discovery_questions
        else '<p class="muted-box">No discovery questions generated.</p>'
    )
    limitations_html = (
        '<ul class="limitations">'
        + "".join(f"<li>{escape(item)}</li>" for item in report.limitations)
        + "</ul>"
        if report.limitations
        else ""
    )
    source_items = "".join(
        "<li>"
        f"<strong>{escape(source.source_id)}</strong> ({escape(source.kind)}"
        f"{', full text' if source.full_text else ', snippet'}) — "
        f'<a href="{escape(str(source.url), quote=True)}" target="_blank" rel="noreferrer">{escape(source.title)}</a>'
        f'<br><span class="muted">Retrieved: {escape(source.retrieved_at.isoformat())}</span>'
        "</li>"
        for source in report.sources
    )
    identity_html = _fact_table_html(report.identity, source_by_id)
    org_html = _fact_table_html(report.organizational_intelligence.facts, source_by_id)
    if report.organizational_intelligence.notes:
        org_html += _analysis_html(report.organizational_intelligence.notes, source_by_id, "signal")

    exec_info = report.execution
    cost = "no data" if exec_info.cost_usd is None else f"${exec_info.cost_usd}"
    notice_text = _synthesis_notice(report)
    notice_html = (
        f'<div class="synthesis-notice">{escape(notice_text)}</div>' if notice_text else ""
    )
    synth_label = exec_info.synthesis_stage or "SYNTHESIS_COMPLETE"
    exec_html = (
        '<div class="exec-meta">'
        f"<span><strong>Model:</strong> {escape(exec_info.model)} ({escape(exec_info.ai_status)})</span>"
        f"<span><strong>Synthesis:</strong> {escape(synth_label)}</span>"
        f"<span><strong>Requests:</strong> {exec_info.model_requests}</span>"
        f"<span><strong>Tokens:</strong> {exec_info.input_tokens} in / {exec_info.output_tokens} out</span>"
        f"<span><strong>Cost:</strong> {escape(cost)}</span>"
        f"<span><strong>Duration:</strong> {exec_info.duration_ms} ms</span>"
        f"<span><strong>Search:</strong> {escape(exec_info.search_provider)} ({exec_info.search_results} results)</span>"
        f"<span><strong>Pages fetched:</strong> {exec_info.pages_fetched}</span>"
        "</div>"
    )
    return (
        '<div class="report"><div class="report-card">'
        '<p class="eyebrow">NIPtoCompanyBI · AI-powered Company Intelligence (v2.0)</p>'
        f"<h1>{escape(report.company_name)}</h1>"
        '<div class="meta">'
        f"<span><strong>NIP:</strong> {escape(report.nip)}</span>"
        f"<span><strong>Generated:</strong> {escape(report.generated_at.isoformat())}</span>"
        f"<span><strong>Run ID:</strong> {escape(report.run_id)}</span>"
        "</div>"
        '<div class="completeness">'
        f"<p><strong>Completeness: {escape(report.completeness.status)}</strong> — "
        f"{report.completeness.supported_fields}/{report.completeness.total_fields} tracked areas supported · "
        f"{len(report.sources)} sources</p>"
        f"{missing_html}</div>"
        '<div class="ai-box"><span class="ai-label">AI synthesis · not a verified fact</span>'
        "<h2>1. Executive Summary</h2>"
        f"{notice_html}<p>{escape(report.executive_summary)}</p>{key_obs_html}</div>"
        "<h2>2. Company Identity</h2>"
        f"{identity_html}"
        "<h2>3. Business Profile</h2>"
        f"{profile_html}"
        "<h2>4. Financial Intelligence</h2>"
        f"{financial_html}"
        "<h2>5. Organizational Intelligence</h2>"
        f"{org_html}"
        "<h2>6. Market Activity</h2>"
        f"{event_html}"
        "<h2>7. Business Signals &amp; Opportunities</h2>"
        "<h3>Signals (evidence-linked)</h3>"
        f"{signals_html}"
        '<h3>Opportunities / hypotheses <span class="ai-label">AI · unverified hypothesis</span></h3>'
        f"{opportunities_html}"
        "<h2>8. Discovery Questions</h2>"
        '<p class="muted">AI-generated questions for a sales/discovery conversation.</p>'
        f"{questions_html}"
        "<h2>9. Information Gaps &amp; Uncertainties</h2>"
        f"{_gaps_html(report.information_gaps)}{limitations_html}"
        "<h2>10. Sources &amp; Evidence</h2>"
        f'<ul class="sources">{source_items}</ul>'
        f"{exec_html}"
        '<p class="footer">Facts marked SUPPORTED are backed by cited retrieved sources and deterministic quote checks; '
        "AI synthesis, signals, opportunity hypotheses, and discovery questions are clearly separated.</p>"
        "</div></div>"
    )


def render_bi_html(report: CompanyIntelligenceReport) -> str:
    """Render a standalone printable HTML 10-section BI report."""
    return (
        "<!doctype html>\n"
        '<html lang="en">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{html.escape(report.company_name)} — NIP {html.escape(report.nip)} — Company BI Report</title>\n"
        f"<style>{BI_CSS}</style>\n"
        "</head>\n<body>\n"
        f"{render_bi_html_fragment(report)}"
        "\n</body>\n</html>\n"
    )
