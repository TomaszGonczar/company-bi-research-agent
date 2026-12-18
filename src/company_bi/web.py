"""Local browser UI and HTTP API for NIPtoCompanyBI (loopback 127.0.0.1 only)."""

# ruff: noqa: E501 - embedded HTML/CSS/JS template uses long lines

from __future__ import annotations

import csv
import io
import json
import os
import re
import secrets
import threading
import uuid
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from company_bi.bi_models import CompanyIntelligenceReport
from company_bi.bi_pipeline import generate_bi_report
from company_bi.bi_render import BI_CSS, render_bi_html, render_bi_html_fragment, render_bi_markdown
from company_bi.report import (
    CompanyReport,
    csv_safe_cell,
    generate_report,
    render_html,
    render_html_fragment,
    render_markdown,
)

MAX_BODY_BYTES = 4096
MAX_BATCH_BODY_BYTES = 131_072
MAX_BATCH_ROWS = 25
_SAFE_NIP_RE = re.compile(r"^[0-9]{10}$")
_SAFE_RUN_ID_RE = re.compile(r"^[0-9]{8}T[0-9]{6}[0-9]+Z-[0-9a-f]{8}$")
_SAFE_JOB_ID_RE = re.compile(r"^[0-9a-f]{16}$")
_ALLOWED_HOSTS = {"127.0.0.1", "localhost", "::1"}
_ALLOWED_WEB_MODELS = {
    "openai-codex:gpt-6-luna",
    "openai:gpt-4o-mini",
    "openai:gpt-4o",
    "pirouter:openai/gpt-4o-mini",
}
_UI_CSRF_TOKEN = secrets.token_urlsafe(24)

APP_CSS = """
.nip-form { display: flex; flex-wrap: wrap; gap: 12px; align-items: end; margin: 16px 0 8px; }
.nip-form label { display: flex; flex-direction: column; gap: 5px; font-size: 13px; font-weight: 600; color: #334155; }
.nip-form input { padding: 10px 12px; border: 1px solid #cbd5e1; border-radius: 8px; font-size: 15px; background: #fff; width: 280px; }
.nip-form button, .downloads button, .preset-btn, .deep-btn, .retry-btn { padding: 10px 16px; border: 0; border-radius: 8px; background: #1d4ed8; color: #fff;
  font-size: 14px; font-weight: 600; cursor: pointer; }
.nip-form button:disabled, .deep-btn:disabled, .retry-btn:disabled { opacity: .6; cursor: wait; }
.downloads button { background: #0f766e; }
.deep-actions { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; margin: 16px 0 8px; padding: 14px 16px;
  border: 1px solid #bfdbfe; border-radius: 10px; background: #eff6ff; }
.deep-btn.secondary { background: #475569; font-weight: 500; }
.retry-btn { background: #b45309; }
.stage-panel { margin-top: 18px; padding-top: 14px; border-top: 1px solid #e2e8f0; }
.presets { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin: 8px 0 12px; }
.presets span { font-size: 12px; color: #64748b; }
.preset-btn { padding: 5px 10px; font-size: 12px; background: #e2e8f0; color: #1e293b; font-weight: 500; }
.preset-btn:hover { background: #cbd5e1; }
.hint { color: #64748b; font-size: 13px; margin: 0 0 14px; }
.status { min-height: 24px; font-size: 14px; color: #1d4ed8; margin: 8px 0; font-weight: 600; }
.status.error { color: #b91c1c; }
.status.warn { color: #b45309; }
.downloads { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin: 8px 0 14px; }
.saved { color: #64748b; font-size: 12px; overflow-wrap: anywhere; }
.history { margin-top: 22px; padding-top: 16px; border-top: 1px solid #e2e8f0; }
.history h3 { margin: 0 0 8px; font-size: 14px; color: #334155; }
.history-list { display: flex; flex-wrap: wrap; gap: 8px; }
.history-item { padding: 6px 10px; border: 1px solid #cbd5e1; border-radius: 8px; background: #f8fafc;
  color: #0f172a; font-size: 12px; cursor: pointer; text-align: left; }
.history-item:hover { background: #eff6ff; border-color: #93c5fd; }
.csv-batch { margin-top: 18px; padding: 12px 14px; border: 1px solid #cbd5e1; border-radius: 10px; background: #f8fafc; }
.csv-batch summary { cursor: pointer; font-size: 13px; font-weight: 600; color: #334155; }
.csv-controls { display: flex; flex-wrap: wrap; gap: 10px; align-items: end; margin: 12px 0 8px; }
.csv-controls label { display: flex; flex-direction: column; gap: 4px; font-size: 12px; font-weight: 600; color: #334155; }
.csv-controls input, .csv-controls select { padding: 7px 10px; border: 1px solid #cbd5e1; border-radius: 6px; background: #fff; font-size: 13px; }
.csv-table { width: 100%; border-collapse: collapse; margin-top: 10px; font-size: 12px; }
.csv-table th, .csv-table td { border: 1px solid #e2e8f0; padding: 6px 8px; text-align: left; }
.csv-table th { background: #eff6ff; color: #1e293b; }
""".strip()

INDEX_HTML = (
    "<!doctype html>\n"
    '<html lang="en">\n<head>\n<meta charset="utf-8">\n'
    '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
    "<title>NIPtoCompanyBI — Progressive Company Intelligence</title>\n"
    f"<style>{BI_CSS}\n{APP_CSS}</style>\n"
    "</head>\n<body>\n"
    '<div class="report"><div class="report-card">'
    '<p class="eyebrow">NIPtoCompanyBI · Progressive Company Intelligence</p>'
    "<h1>Company BI Report from Polish NIP</h1>"
    '<p class="hint">Step 1 runs a deterministic MF VAT + KRS Snapshot automatically (zero LLM/API keys). '
    "Step 2 runs on-demand Deep Company Intelligence reusing the verified server-side snapshot.</p>"
    '<form id="nip-form" class="nip-form">'
    '<label for="nip">Polish NIP (10 digits)<input id="nip" name="nip" '
    'inputmode="numeric" autocomplete="off" placeholder="e.g. 5272523080 or PL 522-000-37-82" maxlength="32" required></label>'
    '<button id="submit" type="submit">Generate Snapshot</button>'
    "</form>"
    '<div class="presets"><span>Examples:</span>'
    '<button type="button" class="preset-btn" data-nip="5272523080">LUX MED Sp. z o.o. (5272523080)</button>'
    '<button type="button" class="preset-btn" data-nip="5220003782">Asseco Poland S.A. (5220003782)</button>'
    '<button type="button" class="preset-btn" data-nip="9542270611">SPZOZ Katowice (9542270611)</button>'
    '<button type="button" class="preset-btn" data-nip="1234563218">Not Found (1234563218)</button>'
    '<button type="button" class="preset-btn" data-nip="1234567890">Invalid NIP (1234567890)</button>'
    "</div>"
    '<p id="status" class="status" role="status" aria-live="polite"></p>'
    '<div id="snapshot-panel" class="stage-panel" hidden>'
    '<div id="deep-actions" class="deep-actions">'
    '<button type="button" id="run-deep" class="deep-btn">Generate Deep Intelligence Report</button>'
    '<button type="button" id="run-deep-no-ai" class="deep-btn secondary">Run Verified Web Facts Only (no AI)</button>'
    "</div>"
    '<div id="snapshot-downloads" class="downloads">'
    '<button type="button" id="snap-download-html">Download Snapshot HTML</button>'
    '<button type="button" id="snap-download-md">Download Snapshot Markdown</button>'
    '<button type="button" id="snap-download-json">Download Snapshot JSON</button>'
    '<span id="snap-saved" class="saved"></span>'
    "</div>"
    '<div id="snapshot-report"></div>'
    "</div>"
    '<div id="deep-panel" class="stage-panel" hidden>'
    '<p id="deep-status" class="status" role="status" aria-live="polite"></p>'
    '<button type="button" id="retry-deep" class="retry-btn" hidden>Retry Deep Intelligence</button>'
    '<div id="deep-downloads" class="downloads" hidden>'
    '<button type="button" id="download-html">Download BI HTML</button>'
    '<button type="button" id="download-md">Download BI Markdown</button>'
    '<button type="button" id="download-json">Download BI JSON</button>'
    '<span id="saved" class="saved"></span>'
    "</div>"
    '<div id="report"></div>'
    "</div>"
    '<div id="history" class="history" hidden>'
    "<h3>Recent saved reports</h3>"
    '<div id="history-list" class="history-list"></div>'
    "</div>"
    '<details id="batch-csv-panel" class="csv-batch">'
    "<summary>Batch CSV Upload (lista NIP) — run Snapshot or BI across a CSV list</summary>"
    '<div class="csv-controls">'
    '<label for="csv-file">CSV file (with "nip" header or 1 NIP per row)<input id="csv-file" type="file" accept=".csv,text/csv"></label>'
    '<label for="csv-mode">Pipeline mode<select id="csv-mode">'
    '<option value="snapshot">Snapshot only (MF + KRS, fast)</option>'
    '<option value="bi_no_ai">Verified Web Facts (no AI)</option>'
    '<option value="bi_ai">Deep AI BI (10-section)</option>'
    "</select></label>"
    '<button type="button" id="run-csv-batch" class="deep-btn">Process CSV List</button>'
    '<button type="button" id="download-batch-csv" class="downloads" hidden>Download batch_summary.csv</button>'
    "</div>"
    '<p id="csv-status" class="status" role="status" aria-live="polite"></p>'
    '<div id="csv-results"></div>'
    "</details>"
    "</div></div>\n"
    "<script>\n"
    "const form = document.getElementById('nip-form');\n"
    "const input = document.getElementById('nip');\n"
    "const submit = document.getElementById('submit');\n"
    "const statusEl = document.getElementById('status');\n"
    "const snapshotPanel = document.getElementById('snapshot-panel');\n"
    "const snapshotReportEl = document.getElementById('snapshot-report');\n"
    "const snapSavedEl = document.getElementById('snap-saved');\n"
    "const runDeepBtn = document.getElementById('run-deep');\n"
    "const runDeepNoAiBtn = document.getElementById('run-deep-no-ai');\n"
    "const deepPanel = document.getElementById('deep-panel');\n"
    "const deepStatusEl = document.getElementById('deep-status');\n"
    "const retryDeepBtn = document.getElementById('retry-deep');\n"
    "const reportEl = document.getElementById('report');\n"
    "const deepDownloads = document.getElementById('deep-downloads');\n"
    "const savedEl = document.getElementById('saved');\n"
    "const historyBox = document.getElementById('history');\n"
    "const historyList = document.getElementById('history-list');\n"
    "const csvFileInput = document.getElementById('csv-file');\n"
    "const csvModeSelect = document.getElementById('csv-mode');\n"
    "const runCsvBatchBtn = document.getElementById('run-csv-batch');\n"
    "const downloadBatchCsvBtn = document.getElementById('download-batch-csv');\n"
    "const csvStatusEl = document.getElementById('csv-status');\n"
    "const csvResultsEl = document.getElementById('csv-results');\n"
    "let lastBatchCsvText = null;\n"
    "let lastBatchId = null;\n"
    "let lastSnapshot = null;\n"
    "let lastDeep = null;\n"
    "let lastDeepUseAi = true;\n"
    "const BI_TOKEN = " + json.dumps(_UI_CSRF_TOKEN) + ";\n"
    "function download(name, mime, text) {\n"
    "  const blob = new Blob([text], { type: mime });\n"
    "  const url = URL.createObjectURL(blob);\n"
    "  const a = document.createElement('a');\n"
    "  a.href = url; a.download = name; document.body.appendChild(a); a.click(); a.remove();\n"
    "  setTimeout(() => URL.revokeObjectURL(url), 1000);\n"
    "}\n"
    "function showSnapshot(data) {\n"
    "  lastSnapshot = data;\n"
    "  snapshotReportEl.innerHTML = data.fragment;\n"
    "  snapSavedEl.textContent = data.saved_to ? 'Snapshot saved: ' + data.saved_to : '';\n"
    "  snapshotPanel.hidden = false;\n"
    "}\n"
    "function showDeepReport(data) {\n"
    "  lastDeep = data;\n"
    "  reportEl.innerHTML = data.fragment;\n"
    "  deepDownloads.hidden = false;\n"
    "  savedEl.textContent = data.saved_to ? 'BI report saved: ' + data.saved_to : '';\n"
    "  deepPanel.hidden = false;\n"
    "}\n"
    "async function refreshHistory() {\n"
    "  try {\n"
    "    const resp = await fetch('/api/reports');\n"
    "    const data = await resp.json();\n"
    "    if (!resp.ok || !data.ok || !Array.isArray(data.reports) || !data.reports.length) {\n"
    "      historyBox.hidden = true; return;\n"
    "    }\n"
    "    historyList.replaceChildren();\n"
    "    for (const item of data.reports) {\n"
    "      const btn = document.createElement('button');\n"
    "      btn.type = 'button';\n"
    "      btn.className = 'history-item';\n"
    "      const kind = item.schema_version === '2.0' ? 'BI v2' : 'Snapshot v1';\n"
    "      btn.textContent = '[' + kind + '] ' + item.nip + ' — ' + item.company_name + ' (' + item.supported_fields + '/' + item.total_fields + ')';\n"
    "      btn.addEventListener('click', () => loadSaved(item.nip, item.run_id));\n"
    "      historyList.appendChild(btn);\n"
    "    }\n"
    "    historyBox.hidden = false;\n"
    "  } catch (_) {}\n"
    "}\n"
    "async function loadSaved(nip, runId) {\n"
    "  statusEl.className = 'status';\n"
    "  statusEl.textContent = 'Loading saved report…';\n"
    "  try {\n"
    "    const resp = await fetch('/api/reports/' + encodeURIComponent(nip) + '/' + encodeURIComponent(runId));\n"
    "    const data = await resp.json();\n"
    "    if (!resp.ok || !data.ok) { statusEl.classList.add('error'); statusEl.textContent = 'Could not load saved report.'; return; }\n"
    "    input.value = nip;\n"
    "    if (data.report && data.report.schema_version === '2.0') {\n"
    "      statusEl.textContent = 'Loaded saved BI report (' + runId + ').';\n"
    "      showDeepReport(data);\n"
    "      const snapId = data.report.execution && data.report.execution.snapshot_run_id;\n"
    "      if (snapId) {\n"
    "        try {\n"
    "          const sr = await fetch('/api/reports/' + encodeURIComponent(nip) + '/' + encodeURIComponent(snapId));\n"
    "          const sd = await sr.json();\n"
    "          if (sr.ok && sd.ok) showSnapshot(sd);\n"
    "        } catch (_) {}\n"
    "      }\n"
    "    } else {\n"
    "      statusEl.textContent = 'SNAPSHOT_READY — Loaded saved snapshot (' + runId + ').';\n"
    "      deepPanel.hidden = true; reportEl.innerHTML = ''; deepDownloads.hidden = true;\n"
    "      showSnapshot(data);\n"
    "    }\n"
    "  } catch (_) {\n"
    "    statusEl.classList.add('error'); statusEl.textContent = 'NETWORK_ERROR: could not reach local server.';\n"
    "  }\n"
    "}\n"
    "document.querySelectorAll('.preset-btn').forEach((btn) => {\n"
    "  btn.addEventListener('click', () => { input.value = btn.dataset.nip || ''; input.focus(); });\n"
    "});\n"
    "document.getElementById('snap-download-html').addEventListener('click', () => {\n"
    "  if (lastSnapshot) download(lastSnapshot.report.nip + '-snapshot-' + lastSnapshot.run_id + '.html', 'text/html;charset=utf-8', lastSnapshot.html);\n"
    "});\n"
    "document.getElementById('snap-download-md').addEventListener('click', () => {\n"
    "  if (lastSnapshot) download(lastSnapshot.report.nip + '-snapshot-' + lastSnapshot.run_id + '.md', 'text/markdown;charset=utf-8', lastSnapshot.markdown);\n"
    "});\n"
    "document.getElementById('snap-download-json').addEventListener('click', () => {\n"
    "  if (lastSnapshot) download(lastSnapshot.report.nip + '-snapshot-' + lastSnapshot.run_id + '.json', 'application/json;charset=utf-8', JSON.stringify(lastSnapshot.report, null, 2));\n"
    "});\n"
    "document.getElementById('download-html').addEventListener('click', () => {\n"
    "  if (lastDeep) download(lastDeep.report.nip + '-' + lastDeep.run_id + '.html', 'text/html;charset=utf-8', lastDeep.html);\n"
    "});\n"
    "document.getElementById('download-md').addEventListener('click', () => {\n"
    "  if (lastDeep) download(lastDeep.report.nip + '-' + lastDeep.run_id + '.md', 'text/markdown;charset=utf-8', lastDeep.markdown);\n"
    "});\n"
    "document.getElementById('download-json').addEventListener('click', () => {\n"
    "  if (lastDeep) download(lastDeep.report.nip + '-' + lastDeep.run_id + '.json', 'application/json;charset=utf-8', JSON.stringify(lastDeep.report, null, 2));\n"
    "});\n"
    "async function runSnapshot(nip) {\n"
    "  statusEl.className = 'status';\n"
    "  statusEl.textContent = 'Validating NIP and querying MF VAT + KRS Open API…';\n"
    "  snapshotPanel.hidden = true; deepPanel.hidden = true;\n"
    "  lastSnapshot = null; lastDeep = null; reportEl.innerHTML = ''; deepDownloads.hidden = true;\n"
    "  const response = await fetch('/api/report', {\n"
    "    method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CompanyBI-Token': BI_TOKEN },\n"
    "    body: JSON.stringify({ nip })\n"
    "  });\n"
    "  const data = await response.json();\n"
    "  if (!response.ok || !data.ok) {\n"
    "    const err = data.error || { code: 'ERROR', message: 'Snapshot failed.' };\n"
    "    statusEl.classList.add('error');\n"
    "    statusEl.textContent = err.code + ': ' + err.message;\n"
    "    return;\n"
    "  }\n"
    "  statusEl.textContent = 'SNAPSHOT_READY (' + data.report.completeness.supported_fields + '/' + data.report.completeness.total_fields + ' deterministic registry fields). Snapshot export is ready; run Deep Intelligence below.';\n"
    "  showSnapshot(data);\n"
    "  refreshHistory();\n"
    "}\n"
    "async function runDeepIntelligence(useAi) {\n"
    "  if (!lastSnapshot) return;\n"
    "  lastDeepUseAi = useAi;\n"
    "  deepPanel.hidden = false;\n"
    "  retryDeepBtn.hidden = true;\n"
    "  deepStatusEl.className = 'status';\n"
    "  deepStatusEl.textContent = 'DEEP_RUNNING — [1/5] Starting Deep Intelligence from verified Snapshot…';\n"
    "  runDeepBtn.disabled = true; runDeepNoAiBtn.disabled = true; submit.disabled = true;\n"
    "  try {\n"
    "    const startResp = await fetch('/api/bi/jobs', {\n"
    "      method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CompanyBI-Token': BI_TOKEN },\n"
    "      body: JSON.stringify({ nip: lastSnapshot.report.nip, snapshot_run_id: lastSnapshot.run_id, use_ai: useAi })\n"
    "    });\n"
    "    const startData = await startResp.json();\n"
    "    if (!startResp.ok || !startData.ok) {\n"
    "      const err = startData.error || { code: 'ERROR', message: 'Could not start Deep Intelligence.' };\n"
    "      deepStatusEl.className = 'status error';\n"
    "      deepStatusEl.textContent = 'DEEP_FAILED (' + err.code + '): ' + err.message + ' Snapshot above remains available.';\n"
    "      retryDeepBtn.hidden = false;\n"
    "      return;\n"
    "    }\n"
    "    const jobId = startData.job_id;\n"
    "    while (true) {\n"
    "      await new Promise((r) => setTimeout(r, 450));\n"
    "      const pollResp = await fetch('/api/bi/jobs/' + encodeURIComponent(jobId));\n"
    "      const job = await pollResp.json();\n"
    "      if (job.status === 'running') {\n"
    "        deepStatusEl.textContent = 'DEEP_RUNNING — [' + job.step + '/' + job.total_steps + '] ' + job.message;\n"
    "        continue;\n"
    "      }\n"
    "      if (job.status === 'done' && job.result && job.result.ok) {\n"
    "        const r = job.result;\n"
    "        const stage = (r.report.execution && r.report.execution.execution_stage) || r.execution_stage || 'DEEP_COMPLETE';\n"
    "        showDeepReport(r);\n"
    "        refreshHistory();\n"
    "        if (stage === 'DEEP_FAILED') {\n"
    "          deepStatusEl.className = 'status error';\n"
    "          deepStatusEl.textContent = 'DEEP_FAILED — AI analysis unavailable (' + (r.report.execution.ai_status || 'failed') + '). Snapshot above remains available for export; partial evidence report shown below.';\n"
    "          retryDeepBtn.hidden = false;\n"
    "        } else if (stage === 'DEEP_PARTIAL') {\n"
    "          deepStatusEl.className = 'status warn';\n"
    "          deepStatusEl.textContent = 'DEEP_PARTIAL — Completed in ' + r.report.execution.duration_ms + ' ms (' + r.report.sources.length + ' sources, AI: ' + r.report.execution.ai_status + '). Check gaps before use.';\n"
    "          retryDeepBtn.hidden = !useAi;\n"
    "        } else {\n"
    "          deepStatusEl.className = 'status';\n"
    "          deepStatusEl.textContent = 'DEEP_COMPLETE — Generated in ' + r.report.execution.duration_ms + ' ms (' + r.report.sources.length + ' sources, AI: ' + r.report.execution.ai_status + ').';\n"
    "        }\n"
    "        return;\n"
    "      }\n"
    "      const err = (job.result && job.result.error) || job.error || { code: 'ERROR', message: 'Deep Intelligence failed.' };\n"
    "      deepStatusEl.className = 'status error';\n"
    "      deepStatusEl.textContent = 'DEEP_FAILED (' + err.code + '): ' + err.message + ' Snapshot above remains available.';\n"
    "      retryDeepBtn.hidden = false;\n"
    "      return;\n"
    "    }\n"
    "  } catch (_) {\n"
    "    deepStatusEl.className = 'status error';\n"
    "    deepStatusEl.textContent = 'DEEP_FAILED (NETWORK_ERROR): server unreachable. Snapshot above remains available.';\n"
    "    retryDeepBtn.hidden = false;\n"
    "  } finally {\n"
    "    runDeepBtn.disabled = false; runDeepNoAiBtn.disabled = false; submit.disabled = false;\n"
    "  }\n"
    "}\n"
    "runDeepBtn.addEventListener('click', () => runDeepIntelligence(true));\n"
    "runDeepNoAiBtn.addEventListener('click', () => runDeepIntelligence(false));\n"
    "retryDeepBtn.addEventListener('click', () => runDeepIntelligence(lastDeepUseAi));\n"
    "downloadBatchCsvBtn.addEventListener('click', () => {\n"
    "  if (lastBatchCsvText) download('batch_summary-' + (lastBatchId || 'latest') + '.csv', 'text/csv;charset=utf-8', lastBatchCsvText);\n"
    "});\n"
    "runCsvBatchBtn.addEventListener('click', async () => {\n"
    "  const file = csvFileInput.files && csvFileInput.files[0];\n"
    "  if (!file) { csvStatusEl.className = 'status error'; csvStatusEl.textContent = 'Select a .csv file with NIPs first.'; return; }\n"
    "  csvStatusEl.className = 'status';\n"
    "  csvStatusEl.textContent = 'Processing CSV list…';\n"
    "  downloadBatchCsvBtn.hidden = true;\n"
    "  csvResultsEl.replaceChildren();\n"
    "  runCsvBatchBtn.disabled = true; submit.disabled = true;\n"
    "  try {\n"
    "    const csvText = await file.text();\n"
    "    const resp = await fetch('/api/batch/csv', {\n"
    "      method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CompanyBI-Token': BI_TOKEN },\n"
    "      body: JSON.stringify({ csv_text: csvText, mode: csvModeSelect.value })\n"
    "    });\n"
    "    const data = await resp.json();\n"
    "    if (!resp.ok || !data.ok) {\n"
    "      const err = data.error || { code: 'INVALID_CSV', message: 'CSV batch failed.' };\n"
    "      csvStatusEl.className = 'status error';\n"
    "      csvStatusEl.textContent = err.code + ': ' + err.message;\n"
    "      return;\n"
    "    }\n"
    "    lastBatchCsvText = data.summary_csv || '';\n"
    "    lastBatchId = data.batch_id || 'latest';\n"
    "    downloadBatchCsvBtn.hidden = !lastBatchCsvText;\n"
    "    csvStatusEl.textContent = 'Batch done (' + data.total_rows + ' rows).';\n"
    "    const table = document.createElement('table');\n"
    "    table.className = 'csv-table';\n"
    "    const thead = document.createElement('thead');\n"
    "    const hrow = document.createElement('tr');\n"
    "    for (const h of ['Row', 'Input', 'NIP', 'Status', 'Company', 'Action']) {\n"
    "      const th = document.createElement('th'); th.textContent = h; hrow.appendChild(th);\n"
    "    }\n"
    "    thead.appendChild(hrow); table.appendChild(thead);\n"
    "    const tbody = document.createElement('tbody');\n"
    "    for (const row of data.rows || []) {\n"
    "      const tr = document.createElement('tr');\n"
    "      for (const val of [row.row_number, row.input_nip, row.nip || '—', row.execution_stage || row.status, row.company_name || row.error_message || '—']) {\n"
    "        const td = document.createElement('td'); td.textContent = String(val); tr.appendChild(td);\n"
    "      }\n"
    "      const actionTd = document.createElement('td');\n"
    "      if (row.nip && row.run_id) {\n"
    "        const openBtn = document.createElement('button');\n"
    "        openBtn.type = 'button'; openBtn.className = 'preset-btn'; openBtn.textContent = 'Open';\n"
    "        openBtn.addEventListener('click', () => loadSaved(row.nip, row.run_id));\n"
    "        actionTd.appendChild(openBtn);\n"
    "      } else { actionTd.textContent = row.error_code || '—'; }\n"
    "      tr.appendChild(actionTd);\n"
    "      tbody.appendChild(tr);\n"
    "    }\n"
    "    table.appendChild(tbody); csvResultsEl.appendChild(table);\n"
    "    refreshHistory();\n"
    "  } catch (_) {\n"
    "    csvStatusEl.className = 'status error'; csvStatusEl.textContent = 'NETWORK_ERROR: CSV batch failed.';\n"
    "  } finally {\n"
    "    runCsvBatchBtn.disabled = false; submit.disabled = false;\n"
    "  }\n"
    "});\n"
    "form.addEventListener('submit', async (event) => {\n"
    "  event.preventDefault();\n"
    "  const nip = input.value.trim();\n"
    "  submit.disabled = true;\n"
    "  try {\n"
    "    await runSnapshot(nip);\n"
    "  } catch (_) {\n"
    "    statusEl.classList.add('error');\n"
    "    statusEl.textContent = 'NETWORK_ERROR: could not reach the local server.';\n"
    "  } finally {\n"
    "    submit.disabled = false;\n"
    "  }\n"
    "});\n"
    "refreshHistory();\n"
    "</script>\n"
    "</body>\n</html>\n"
)


@dataclass
class _BIJobState:
    job_id: str
    status: str = "running"  # running | done | error
    step: int = 1
    total_steps: int = 5
    message: str = "Starting…"
    http_status: int = 202
    result: dict[str, Any] | None = None
    error: dict[str, str] | None = None


_JOBS_LOCK = threading.Lock()
_JOBS: dict[str, _BIJobState] = {}


def _validate_payload(payload: object) -> tuple[str | int | None, dict[str, Any] | None]:
    if not isinstance(payload, dict) or "nip" not in payload:
        return None, {
            "ok": False,
            "error": {"code": "BAD_REQUEST", "message": "Send JSON with a nip field."},
        }
    raw_nip = payload.get("nip")
    if not isinstance(raw_nip, str | int) or isinstance(raw_nip, bool):
        return None, {
            "ok": False,
            "error": {"code": "INVALID_NIP", "message": "NIP must be text or integer."},
        }
    return raw_nip, None


def api_response(payload: object, output_dir: Path) -> tuple[int, dict[str, Any]]:
    """Handle one deterministic MF+KRS POST /api/report payload without HTTP."""
    raw_nip, invalid_err = _validate_payload(payload)
    if invalid_err is not None or raw_nip is None:
        return 400, invalid_err or {}
    try:
        outcome = generate_report(raw_nip, output_dir=output_dir, trigger="web")
    except OSError:
        return 500, {
            "ok": False,
            "error": {
                "code": "FILE_ERROR",
                "message": "Could not save the report or execution log.",
            },
        }
    if not outcome.ok:
        status = (
            400
            if outcome.error_code == "INVALID_NIP"
            else (404 if outcome.error_code == "COMPANY_NOT_FOUND" else 502)
        )
        return status, {
            "ok": False,
            "run_id": outcome.record.run_id,
            "error": {"code": outcome.error_code, "message": outcome.error_message},
        }
    assert outcome.report is not None
    return 200, {
        "ok": True,
        "execution_stage": "SNAPSHOT_READY",
        "run_id": outcome.report.run_id,
        "report": outcome.report.model_dump(mode="json"),
        "fragment": render_html_fragment(outcome.report),
        "html": outcome.html,
        "markdown": outcome.markdown,
        "saved_to": str(outcome.report_dir) if outcome.report_dir else None,
    }


def _validate_web_model(model: object) -> tuple[str | None, dict[str, Any] | None]:
    if model is None:
        return None, None
    if not isinstance(model, str):
        return None, {
            "ok": False,
            "error": {"code": "INVALID_MODEL", "message": "model must be a string."},
        }
    allowed = set(_ALLOWED_WEB_MODELS)
    env_model = os.environ.get("COMPANY_BI_MODEL")
    if env_model:
        allowed.add(env_model)
    if model not in allowed:
        return None, {
            "ok": False,
            "error": {
                "code": "INVALID_MODEL",
                "message": "Requested model is not in the local allowlist.",
            },
        }
    return model, None


def bi_api_response(
    payload: object,
    output_dir: Path,
    *,
    progress_cb: Any = None,
) -> tuple[int, dict[str, Any]]:
    """Handle one full AI BI POST /api/bi payload."""
    raw_nip, invalid_err = _validate_payload(payload)
    if invalid_err is not None or raw_nip is None:
        return 400, invalid_err or {}
    assert isinstance(payload, dict)
    use_ai = bool(payload.get("use_ai", True))
    model, model_err = _validate_web_model(payload.get("model"))
    if model_err is not None:
        return 400, model_err
    snapshot_run_id = payload.get("snapshot_run_id")
    if snapshot_run_id is not None and not isinstance(snapshot_run_id, str):
        return 400, {
            "ok": False,
            "error": {"code": "INVALID_SNAPSHOT", "message": "snapshot_run_id must be a string."},
        }
    try:
        outcome = generate_bi_report(
            raw_nip,
            output_dir=output_dir,
            trigger="web",
            model=model,
            use_ai=use_ai,
            snapshot_run_id=snapshot_run_id,
            progress_cb=progress_cb,
        )
    except OSError:
        return 500, {
            "ok": False,
            "error": {
                "code": "FILE_ERROR",
                "message": "Could not save the BI report or execution log.",
            },
        }
    if not outcome.ok:
        status = (
            400
            if outcome.error_code in {"INVALID_NIP", "INVALID_SNAPSHOT"}
            else (404 if outcome.error_code == "COMPANY_NOT_FOUND" else 502)
        )
        return status, {
            "ok": False,
            "execution_stage": outcome.record.execution_stage,
            "run_id": outcome.record.run_id,
            "error": {"code": outcome.error_code, "message": outcome.error_message},
        }
    assert outcome.report is not None
    return 200, {
        "ok": True,
        "execution_stage": outcome.report.execution.execution_stage or "DEEP_COMPLETE",
        "run_id": outcome.report.run_id,
        "report": outcome.report.model_dump(mode="json"),
        "fragment": render_bi_html_fragment(outcome.report),
        "html": outcome.html,
        "markdown": outcome.markdown,
        "saved_to": str(outcome.report_dir) if outcome.report_dir else None,
    }


def _csv_safe_cell(value: object) -> str:
    """Neutralize spreadsheet formula-injection prefixes on serialized CSV cells."""
    return csv_safe_cell(value)


def _parse_csv_nips(csv_text: str) -> list[tuple[int, str]]:
    """Parse UTF-8 CSV containing either a 'nip' column header or single-column raw NIP rows."""
    cleaned = csv_text.lstrip("\ufeff")
    if not cleaned.strip():
        raise ValueError("Uploaded CSV file is empty.")
    try:
        rows = list(csv.reader(io.StringIO(cleaned), strict=True))
    except csv.Error as err:
        raise ValueError(f"Malformed CSV input: {err}") from err
    non_empty = [(idx, r) for idx, r in enumerate(rows, start=1) if any(cell.strip() for cell in r)]
    if not non_empty:
        raise ValueError("Uploaded CSV contains no data rows.")

    header_row = non_empty[0][1]
    nip_cols = [i for i, cell in enumerate(header_row) if cell.strip().casefold() == "nip"]
    extracted: list[tuple[int, str]] = []
    if nip_cols:
        if len(nip_cols) != 1:
            raise ValueError("CSV must contain at most one 'nip' header column.")
        col_idx = nip_cols[0]
        for row_num, row in non_empty[1:]:
            val = row[col_idx].strip() if col_idx < len(row) else ""
            if val:
                extracted.append((row_num, val))
    elif len(header_row) == 1:
        for row_num, row in non_empty:
            val = row[0].strip() if row else ""
            if val:
                extracted.append((row_num, val))
    else:
        raise ValueError("Multi-column CSV must include a 'nip' header column.")

    if not extracted:
        raise ValueError("No NIP entries found in CSV.")
    if len(extracted) > MAX_BATCH_ROWS:
        raise ValueError(
            f"CSV exceeds max {MAX_BATCH_ROWS} rows per web batch (got {len(extracted)})."
        )
    return extracted


def csv_batch_api_response(payload: object, output_dir: Path) -> tuple[int, dict[str, Any]]:
    """Process a CSV list of Polish NIPs sequentially using existing Snapshot or BI pipelines."""
    if not isinstance(payload, dict) or not isinstance(payload.get("csv_text"), str):
        return 400, {
            "ok": False,
            "error": {"code": "BAD_REQUEST", "message": "Send JSON with csv_text string."},
        }
    mode = payload.get("mode", "snapshot")
    if mode not in {"snapshot", "bi_no_ai", "bi_ai"}:
        return 400, {
            "ok": False,
            "error": {
                "code": "BAD_REQUEST",
                "message": "mode must be one of: snapshot, bi_no_ai, bi_ai.",
            },
        }
    model, model_err = _validate_web_model(payload.get("model"))
    if model_err is not None:
        return 400, model_err
    try:
        entries = _parse_csv_nips(payload["csv_text"])
    except ValueError as err:
        return 400, {"ok": False, "error": {"code": "INVALID_CSV", "message": str(err)}}

    batch_id = f"{datetime.now(UTC).strftime('%Y%m%dT%H%M%S%fZ')}-{uuid.uuid4().hex[:6]}"
    results: list[dict[str, Any]] = []
    for row_num, raw_nip in entries:
        if mode == "snapshot":
            out_snap = generate_report(raw_nip, output_dir=output_dir, trigger="web")
            if out_snap.ok and out_snap.report is not None:
                results.append(
                    {
                        "row_number": row_num,
                        "input_nip": raw_nip,
                        "nip": out_snap.report.nip,
                        "status": "success",
                        "execution_stage": "SNAPSHOT_READY",
                        "company_name": out_snap.report.company_name,
                        "completeness": out_snap.report.completeness.status,
                        "supported_fields": out_snap.report.completeness.supported_fields,
                        "total_fields": out_snap.report.completeness.total_fields,
                        "run_id": out_snap.report.run_id,
                        "error_code": None,
                        "error_message": None,
                    }
                )
            else:
                results.append(
                    {
                        "row_number": row_num,
                        "input_nip": raw_nip,
                        "nip": out_snap.record.nip,
                        "status": out_snap.record.status,
                        "execution_stage": "FAILED",
                        "company_name": None,
                        "completeness": None,
                        "supported_fields": None,
                        "total_fields": None,
                        "run_id": None,
                        "error_code": out_snap.error_code,
                        "error_message": out_snap.error_message,
                    }
                )
        else:
            out_bi = generate_bi_report(
                raw_nip,
                output_dir=output_dir,
                trigger="web",
                model=model,
                use_ai=(mode == "bi_ai"),
            )
            if out_bi.ok and out_bi.report is not None:
                results.append(
                    {
                        "row_number": row_num,
                        "input_nip": raw_nip,
                        "nip": out_bi.report.nip,
                        "status": out_bi.record.status,
                        "execution_stage": out_bi.report.execution.execution_stage,
                        "company_name": out_bi.report.company_name,
                        "completeness": out_bi.report.completeness.status,
                        "supported_fields": out_bi.report.completeness.supported_fields,
                        "total_fields": out_bi.report.completeness.total_fields,
                        "run_id": out_bi.report.run_id,
                        "error_code": out_bi.record.error_code,
                        "error_message": out_bi.record.error_message,
                    }
                )
            else:
                results.append(
                    {
                        "row_number": row_num,
                        "input_nip": raw_nip,
                        "nip": out_bi.record.nip,
                        "status": out_bi.record.status,
                        "execution_stage": out_bi.record.execution_stage or "FAILED",
                        "company_name": None,
                        "completeness": None,
                        "supported_fields": None,
                        "total_fields": None,
                        "run_id": None,
                        "error_code": out_bi.error_code,
                        "error_message": out_bi.error_message,
                    }
                )

    csv_buf = io.StringIO()
    cols = [
        "row_number",
        "input_nip",
        "nip",
        "status",
        "execution_stage",
        "company_name",
        "completeness",
        "supported_fields",
        "total_fields",
        "run_id",
        "error_code",
        "error_message",
    ]
    writer = csv.writer(csv_buf)
    writer.writerow(cols)
    for row in results:
        writer.writerow([_csv_safe_cell(row.get(c)) for c in cols])
    summary_csv = csv_buf.getvalue()

    batch_root = output_dir / "batches"
    batch_dir = batch_root / batch_id
    batch_dir.mkdir(parents=True, exist_ok=True)
    for dpath in (batch_root, batch_dir):
        try:
            os.chmod(dpath, 0o700)
        except OSError:
            pass
    summary_path = batch_dir / "batch_summary.csv"
    summary_path.write_text(summary_csv, encoding="utf-8")
    try:
        os.chmod(summary_path, 0o600)
    except OSError:
        pass

    return 200, {
        "ok": True,
        "batch_id": batch_id,
        "mode": mode,
        "total_rows": len(results),
        "counts": dict(Counter(str(r["status"]) for r in results)),
        "summary_csv": summary_csv,
        "saved_to": str(summary_path),
        "rows": results,
    }


def start_bi_job(payload: object, output_dir: Path) -> tuple[int, dict[str, Any]]:
    """Start an asynchronous BI job for live UI step polling."""
    raw_nip, invalid_err = _validate_payload(payload)
    if invalid_err is not None or raw_nip is None:
        return 400, invalid_err or {}
    assert isinstance(payload, dict)
    _, model_err = _validate_web_model(payload.get("model"))
    if model_err is not None:
        return 400, model_err
    snapshot_run_id = payload.get("snapshot_run_id")
    if snapshot_run_id is not None and not isinstance(snapshot_run_id, str):
        return 400, {
            "ok": False,
            "error": {"code": "INVALID_SNAPSHOT", "message": "snapshot_run_id must be a string."},
        }
    job_id = uuid.uuid4().hex[:16]
    state = _BIJobState(job_id=job_id)
    with _JOBS_LOCK:
        if len(_JOBS) >= 100:
            finished_id = next((jid for jid, job in _JOBS.items() if job.status != "running"), None)
            evict_id = finished_id or next(iter(_JOBS))
            _JOBS.pop(evict_id, None)
        _JOBS[job_id] = state

    def on_progress(step: int, total: int, message: str) -> None:
        with _JOBS_LOCK:
            state.step = step
            state.total_steps = total
            state.message = message

    def worker() -> None:
        try:
            http_status, body = bi_api_response(payload, output_dir, progress_cb=on_progress)
            with _JOBS_LOCK:
                state.http_status = http_status
                state.result = body
                state.status = "done" if body.get("ok") else "error"
                if not body.get("ok") and isinstance(body.get("error"), dict):
                    err = body["error"]
                    state.error = {
                        "code": str(err.get("code", "ERROR")),
                        "message": str(err.get("message", "BI generation failed.")),
                    }
        except Exception:
            with _JOBS_LOCK:
                state.status = "error"
                state.http_status = 500
                state.error = {"code": "INTERNAL_ERROR", "message": "Unexpected BI pipeline error."}

    thread = threading.Thread(target=worker, daemon=True)
    thread.start()
    return 202, {"ok": True, "job_id": job_id}


def get_bi_job(job_id: str) -> tuple[int, dict[str, Any]]:
    if _SAFE_JOB_ID_RE.fullmatch(job_id) is None:
        return 404, {"ok": False, "error": {"code": "JOB_NOT_FOUND", "message": "Job not found."}}
    with _JOBS_LOCK:
        state = _JOBS.get(job_id)
        if state is None:
            return 404, {
                "ok": False,
                "error": {"code": "JOB_NOT_FOUND", "message": "Job not found."},
            }
        return 200, {
            "ok": True,
            "job_id": state.job_id,
            "status": state.status,
            "step": state.step,
            "total_steps": state.total_steps,
            "message": state.message,
            "http_status": state.http_status,
            "result": state.result,
            "error": state.error,
        }


def history_list_response(output_dir: Path, *, limit: int = 25) -> tuple[int, dict[str, Any]]:
    reports_root = output_dir / "reports"
    if not reports_root.is_dir():
        return 200, {"ok": True, "reports": []}
    items: list[dict[str, Any]] = []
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
                raw = json.loads(json_path.read_text(encoding="utf-8"))
                schema_ver = raw.get("schema_version")
                if schema_ver == "2.0":
                    r2 = CompanyIntelligenceReport.model_validate(raw)
                    items.append(
                        {
                            "schema_version": "2.0",
                            "run_id": r2.run_id,
                            "nip": r2.nip,
                            "company_name": r2.company_name,
                            "generated_at": r2.generated_at.isoformat(),
                            "completeness_status": r2.completeness.status,
                            "supported_fields": r2.completeness.supported_fields,
                            "total_fields": r2.completeness.total_fields,
                        }
                    )
                else:
                    r1 = CompanyReport.model_validate(raw)
                    items.append(
                        {
                            "schema_version": "1.0",
                            "run_id": r1.run_id,
                            "nip": r1.nip,
                            "company_name": r1.company_name,
                            "generated_at": r1.generated_at.isoformat(),
                            "completeness_status": r1.completeness.status,
                            "supported_fields": r1.completeness.supported_fields,
                            "total_fields": r1.completeness.total_fields,
                        }
                    )
            except (OSError, UnicodeDecodeError, ValueError):
                continue
    items.sort(key=lambda item: str(item["generated_at"]), reverse=True)
    return 200, {"ok": True, "reports": items[:limit]}


def history_detail_response(output_dir: Path, nip: str, run_id: str) -> tuple[int, dict[str, Any]]:
    if _SAFE_NIP_RE.fullmatch(nip) is None or _SAFE_RUN_ID_RE.fullmatch(run_id) is None:
        return 404, {
            "ok": False,
            "error": {"code": "REPORT_NOT_FOUND", "message": "Saved report not found."},
        }
    nip_root = (output_dir / "reports" / nip).resolve()
    report_dir = (nip_root / run_id).resolve()
    if report_dir.parent != nip_root:
        return 404, {
            "ok": False,
            "error": {"code": "REPORT_NOT_FOUND", "message": "Saved report not found."},
        }
    json_path = report_dir / "report.json"
    if not json_path.is_file():
        return 404, {
            "ok": False,
            "error": {"code": "REPORT_NOT_FOUND", "message": "Saved report not found."},
        }
    try:
        raw = json.loads(json_path.read_text(encoding="utf-8"))
        if raw.get("schema_version") == "2.0":
            r2 = CompanyIntelligenceReport.model_validate(raw)
            return 200, {
                "ok": True,
                "execution_stage": r2.execution.execution_stage or "DEEP_COMPLETE",
                "run_id": r2.run_id,
                "report": r2.model_dump(mode="json"),
                "fragment": render_bi_html_fragment(r2),
                "html": render_bi_html(r2),
                "markdown": render_bi_markdown(r2),
                "saved_to": str(report_dir),
            }
        r1 = CompanyReport.model_validate(raw)
        return 200, {
            "ok": True,
            "execution_stage": "SNAPSHOT_READY",
            "run_id": r1.run_id,
            "report": r1.model_dump(mode="json"),
            "fragment": render_html_fragment(r1),
            "html": render_html(r1),
            "markdown": render_markdown(r1),
            "saved_to": str(report_dir),
        }
    except (OSError, UnicodeDecodeError, ValueError):
        return 404, {
            "ok": False,
            "error": {"code": "REPORT_NOT_FOUND", "message": "Saved report unreadable."},
        }


class ReportRequestHandler(BaseHTTPRequestHandler):
    output_dir: Path = Path("outputs")

    server_version = "NIPtoCompanyBI/0.2.0"

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send(status, encoded, "application/json; charset=utf-8")

    def _check_loopback_host(self) -> bool:
        raw_host = self.headers.get("Host", "").strip()
        if not raw_host:
            return False
        parsed = urlsplit(f"//{raw_host}")
        if not parsed.hostname or parsed.hostname.casefold() not in _ALLOWED_HOSTS:
            return False
        return True

    def _url_matches_server(self, raw_url: str) -> bool:
        try:
            parsed = urlsplit(raw_url.strip())
        except ValueError:
            return False
        if parsed.scheme.casefold() not in {"http", "https"} or not parsed.hostname:
            return False
        if parsed.hostname.casefold() not in _ALLOWED_HOSTS:
            return False
        try:
            server_port = int(getattr(self.server, "server_port", 0) or 0)
        except (TypeError, ValueError):
            server_port = 0
        if server_port > 0:
            req_port = parsed.port or (443 if parsed.scheme.casefold() == "https" else 80)
            if req_port != server_port:
                return False
        return True

    def _authorize_post(self) -> bool:
        if not self._check_loopback_host():
            self._send_json(
                403,
                {"ok": False, "error": {"code": "FORBIDDEN", "message": "Invalid Host header."}},
            )
            return False
        sec_fetch = self.headers.get("Sec-Fetch-Site")
        if sec_fetch is not None and sec_fetch.strip().casefold() not in {"same-origin", "none"}:
            self._send_json(
                403,
                {
                    "ok": False,
                    "error": {"code": "FORBIDDEN", "message": "Cross-site POST request blocked."},
                },
            )
            return False
        origin = self.headers.get("Origin")
        if origin is not None and not self._url_matches_server(origin):
            self._send_json(
                403,
                {
                    "ok": False,
                    "error": {"code": "FORBIDDEN", "message": "Cross-origin POST request blocked."},
                },
            )
            return False
        referer = self.headers.get("Referer")
        if origin is None and referer is not None and not self._url_matches_server(referer):
            self._send_json(
                403,
                {
                    "ok": False,
                    "error": {"code": "FORBIDDEN", "message": "Cross-site Referer header blocked."},
                },
            )
            return False
        if any(h is not None for h in (origin, referer, sec_fetch)):
            token = self.headers.get("X-CompanyBI-Token", "")
            if not secrets.compare_digest(token, _UI_CSRF_TOKEN):
                self._send_json(
                    403,
                    {
                        "ok": False,
                        "error": {"code": "FORBIDDEN", "message": "Missing or invalid CSRF token."},
                    },
                )
                return False
        ctype = self.headers.get("Content-Type", "").split(";", 1)[0].strip().casefold()
        if ctype != "application/json":
            self._send_json(
                415,
                {
                    "ok": False,
                    "error": {
                        "code": "UNSUPPORTED_MEDIA_TYPE",
                        "message": "Content-Type must be application/json.",
                    },
                },
            )
            return False
        return True

    def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        if not self._check_loopback_host():
            self._send_json(
                403,
                {"ok": False, "error": {"code": "FORBIDDEN", "message": "Invalid Host header."}},
            )
            return
        path = urlsplit(self.path).path
        if path == "/":
            self._send(200, INDEX_HTML.encode("utf-8"), "text/html; charset=utf-8")
            return
        if path == "/healthz":
            self._send_json(200, {"ok": True})
            return
        if path == "/api/reports":
            status, body = history_list_response(self.output_dir)
            self._send_json(status, body)
            return
        if path.startswith("/api/reports/"):
            parts = path.removeprefix("/api/reports/").split("/")
            if len(parts) == 2:
                status, body = history_detail_response(self.output_dir, parts[0], parts[1])
                self._send_json(status, body)
                return
        if path.startswith("/api/bi/jobs/"):
            job_id = path.removeprefix("/api/bi/jobs/")
            status, body = get_bi_job(job_id)
            self._send_json(status, body)
            return
        self._send(404, b"Not found", "text/plain; charset=utf-8")

    def do_POST(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        if not self._authorize_post():
            return
        path = urlsplit(self.path).path
        if path not in {"/api/report", "/api/bi", "/api/bi/jobs", "/api/batch/csv"}:
            self._send(404, b"Not found", "text/plain; charset=utf-8")
            return
        max_len = MAX_BATCH_BODY_BYTES if path == "/api/batch/csv" else MAX_BODY_BYTES
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = -1
        if length < 0 or length > max_len:
            self._send_json(
                413,
                {
                    "ok": False,
                    "error": {"code": "BAD_REQUEST", "message": "Request body too large."},
                },
            )
            return
        raw = self.rfile.read(length)
        try:
            payload: object = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._send_json(
                400,
                {"ok": False, "error": {"code": "BAD_REQUEST", "message": "Invalid JSON body."}},
            )
            return
        if path == "/api/report":
            status, body = api_response(payload, self.output_dir)
        elif path == "/api/bi":
            status, body = bi_api_response(payload, self.output_dir)
        elif path == "/api/batch/csv":
            status, body = csv_batch_api_response(payload, self.output_dir)
        else:
            status, body = start_bi_job(payload, self.output_dir)
        self._send_json(status, body)

    def log_message(self, format: str, *args: Any) -> None:
        return


def serve(*, port: int, output_dir: Path) -> None:
    """Run the local UI on 127.0.0.1 until interrupted."""
    resolved_output = output_dir.resolve()

    class BoundHandler(ReportRequestHandler):
        output_dir = resolved_output

    with ThreadingHTTPServer(("127.0.0.1", port), BoundHandler) as server:
        print(f"NIPtoCompanyBI UI: http://127.0.0.1:{port}", flush=True)
        print(f"Outputs & logs: {resolved_output}", flush=True)
        print("Press Ctrl+C to stop.", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print("\nStopped.", flush=True)
