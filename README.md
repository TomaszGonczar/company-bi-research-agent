# NIPtoCompanyBI

**AI-assisted company intelligence for Polish businesses (`NIP` → verified multi-source report with `SUPPORTED` / `UNCERTAIN` / `UNKNOWN` evidence classification).**

---

## Overview

`NIPtoCompanyBI` helps B2B sales representatives, business development managers, analysts, implementation consultants, and business owners turn a single Polish tax ID (`NIP`) into a structured, verifiable Company Intelligence report without manually searching multiple registers and corporate websites.

Checking a `NIP` in public registers alone confirms legal registration—it does not explain what a company manufactures or sells, its financial trajectory, management/representation rules, recent business events, or concrete discovery questions. At the same time, raw LLM summaries risk inventing metrics, confusing holding-group figures with legal-entity financials, or repeating unverified snippets.

`NIPtoCompanyBI` pairs **deterministic Polish registry resolution** (`MF VAT` + `KRS Open API`) with **bounded multi-source web research**, **PydanticAI structured extraction**, **deterministic & semantic evidence verification**, and **fail-closed grounded synthesis**, publishing structured **10-section Polish-language reports** in JSON, Markdown, and standalone HTML.

---

## Product capabilities

- **Company Snapshot without LLM:** validates `NIP` modulo-11 checksum and resolves legal identity, VAT status, PKD, board/representation, share capital, and filing metadata deterministically with zero API keys.
- **MF VAT register (`wykazpodatnikowvat.mf.gov.pl`):** live lookup for company name, REGON, KRS, VAT status, and registered address.
- **KRS Open API (`api-krs.ms.gov.pl`):** automatic `rejestr=P` lookup with `rejestr=S` fallback on HTTP `404` for associations, foundations, and SPZOZs, including M&A/distress triage (`dzial6`).
- **Multi-source research:** entity-verified official website crawl plus **Tavily** search (or zero-key anonymous **Bing** fallback) with per-hop SSRF redirect guards.
- **Progressive Intelligence:** renders **Company Snapshot** first (`SNAPSHOT_READY`), then runs asynchronous 5-step **Deep Company Intelligence** (`/api/bi/jobs`) while keeping Snapshot visible and exportable across completion, failure, or retries.
- **AI-assisted extraction (`PydanticAI`):** extracts candidate business profile, financial, organizational, and market-event claims tied strictly to retrieved `source_id`s and verbatim `quote`s after non-KRS PII minimization.
- **Evidence-backed verification:** checks source existence, archive quote fidelity, table/column unit scaling (`tys. PLN`), foreign NIP/KRS conflicts, capital-group vs standalone entity scope, metric/currency/period consistency, and dated headcount, followed by bounded batch semantic verification (`BatchVerificationDraft`).
- **Grounded business synthesis:** binds typed items (`FACTUAL_SUMMARY`, `INTERPRETATION`, `HYPOTHESIS`, `DISCOVERY_QUESTION`) to a canonical `VerifiedFact` registry and deterministically computed ratios (`compute_verified_financial_ratios`).
- **Semantic publication gate:** enforces deterministic contract validation plus Stage 4 batch semantic verification (`BatchSynthesisVerificationDraft`) before publication (`SYNTHESIS_COMPLETE` / `SYNTHESIS_PARTIAL`).
- **Deterministic fallback:** degrades fail-closed to `SYNTHESIS_FALLBACK` on Stage 4 outage, zero accepted items, or ungrounded synthesis, preserving verified `NIP`, `KRS`, `REGON`, `forma prawna`, and `PKD` facts with a visible status banner.
- **Source archive:** writes per-run provenance (`sources/manifest.json` + `sources/<source_id>.txt` with final URL, status, truncation flag, and SHA-256) enabling deterministic offline quote replay (`replay_quote_decision_from_archive`).
- **Local Web UI (`127.0.0.1`):** loopback HTTP server hardened with `Host`, `Origin`/`Referer`/`Sec-Fetch-Site`, CSRF token, model allowlist, and saved report history.
- **CLI (`company-bi`):** supports `report` (Snapshot), `bi` (`--no-ai` or Deep AI), `bi-batch` (Snapshot by default; explicit `--ai` opt-in), `serve`, and offline `dossier`.
- **CSV Batch (`lista NIP`):** processes up to `25` NIPs via Web UI or CLI with formula-injection neutralization (`csv_safe_cell`), safe path handling, and atomic `batch_summary.csv` export.
- **HTML, Markdown, and JSON exports:** downloadable from browser UI and persisted per run on disk (`0o700` directories / `0o600` files).

---

## Architecture

```text
NIP Input ──▶ Deterministic Validation (modulo-11)
                 │
                 ▼
          Level 1: Company Snapshot (MF VAT + KRS P/S Open API, zero LLM)
                 │   └─ saves server-side verified snapshot_identity.json
                 ▼
          Level 2: Source Retrieval (KRS site crawl + Tavily/Bing + Source Archive SHA-256)
                 │
                 ▼
          Stage 1: Fact Extraction ── PydanticAI (ExtractionDraft + source_id & quote)
                 │
                 ▼
          Stage 2: Evidence Verification (Deterministic structural/unit/entity checks
                 │                      + PydanticAI BatchVerificationDraft, fail-closed)
                 ▼
          Accepted Facts (Canonical VerifiedFact Registry + deterministic ratios)
                 │
                 ▼
          Stage 3: Grounded Synthesis ── PydanticAI (SynthesisDraft: summary,
                 │                                   interpretation, hypothesis, questions)
                 ▼
          Stage 4: Final Semantic Verification (Pre-gate + PydanticAI BatchSynthesisVerificationDraft)
                 │
                 ▼
          Fail-Closed Publication Gate ──▶ SYN_COMPLETE / SYN_PARTIAL / SYN_FALLBACK
                 │
                 ▼
          Report Assembly (10-section Polish Report: JSON / Markdown / HTML + JSONL Execution Log)
```

**Role of PydanticAI:** `PydanticAI` runs bounded single-agent calls with strict `UsageLimits` and typed Pydantic v2 output schemas (`ExtractionDraft`, `BatchVerificationDraft`, `SynthesisDraft`, `BatchSynthesisVerificationDraft`) across four separated stages. Correctness, identity resolution, ratio calculations, archival integrity, and publication decisions (`SUPPORTED` / `UNCERTAIN` / `UNKNOWN`) are enforced deterministically by application code rather than trusted to free-form model prose.

---

## Screenshots

1. **Company Snapshot (zero LLM, MF VAT + KRS resolved & exportable):**
   ![Company Snapshot Ready in local UI](docs/assets/01-snapshot-ready.png)
2. **Deep Company Intelligence (Executive Summary grounded to `VerifiedFact` basis IDs):**
   ![Deep Company Intelligence report view](docs/assets/02-deep-intelligence.png)
3. **Report with Evidence Gaps & Sources (`Section 9` uncertainties + `Section 10` timestamped sources):**
   ![Report Section 9 uncertainties and Section 10 Sources and Evidence](docs/assets/04-report-sources.png)
4. **CSV Batch Upload (`lista NIP` via Web UI with row status and `batch_summary.csv` download):**
   ![CSV Batch upload table in local UI](docs/assets/03-csv-batch.png)

---

## Example reports

Two curated, redacted outputs generated directly from the qualified `29cfec3` / `v0.5.0` engine plus the baseline `v1.0` deterministic snapshot sample:

1. **MFO S.A. (`8371605871`) — Deep AI BI (`SYNTHESIS_PARTIAL`)**
   - **Files:** [Markdown](examples/onboarding/sample_reports/8371605871-mfo-deep-ai/report.md) · [HTML](examples/onboarding/sample_reports/8371605871-mfo-deep-ai/report.html) · [JSON](examples/onboarding/sample_reports/8371605871-mfo-deep-ai/report.json)
   - **Date generated:** `2026-12-18T15:39:39Z`
   - **Application baseline:** `v0.5.0` release engine (`29cfec3` / `openai-codex:gpt-6-luna`, Bing search)
   - **Data scope:** `14/15` tracked sections supported across `13` retrieved sources (`MF VAT`, `KRS P`, official investor/product pages); `20` grounded synthesis items retained (`1` ungrounded financial interpretation filtered by Stage 4 gate); verified 2025 revenue `685.5 mln PLN`, EBIT `19.34 mln PLN`, and deterministic EBIT/EBITDA margins (`2.8%` / `4.3%`).
   - **Report limitations:** Address marked missing in web/registry alignment; anonymous Bing search returned unrelated short-query hits (`wikipedia`, `o2`) cleanly ignored by Stage 2 entity checks; unverified marketing headcount & third-party `ASCON` mentions downgraded to `UNCERTAIN`; cost unavailable (`null`).
2. **Asseco Poland S.A. (`5220003782`) — Deterministic Non-AI BI (`--no-ai`, `SYNTHESIS_SKIPPED`)**
   - **Files:** [Markdown](examples/onboarding/sample_reports/5220003782-asseco-deterministic/report.md) · [HTML](examples/onboarding/sample_reports/5220003782-asseco-deterministic/report.html) · [JSON](examples/onboarding/sample_reports/5220003782-asseco-deterministic/report.json)
   - **Date generated:** `2026-12-18T15:39:52Z`
   - **Application baseline:** `v0.5.0` release engine (`29cfec3` / deterministic-only, `0` LLM calls, Bing search)
   - **Data scope:** `11/15` tracked sections resolved deterministically from `MF VAT`, `KRS P`, and crawled pages (`9` sources, `3.67 s`), demonstrating clean distinction of `NIP`, `KRS`, `REGON`, legal form, and `PKD` in deterministic summary prose.
   - **Report limitations:** `--no-ai` disables LLM extraction and AI synthesis, so financial narrative, opportunity hypotheses, and tailored discovery questions are intentionally omitted.
3. **Sample CSV & Snapshot baseline:**
   - **Sample batch CSV (valid NIPs + controlled invalid checksum `1234563218`):** [examples/onboarding/sample_batch.csv](examples/onboarding/sample_batch.csv)
   - **Snapshot v1.0 example (`5272523080`, `12/12` supported, zero LLM):** [Markdown](examples/sample_report/report.md) · [HTML](examples/sample_report/report.html) · [JSON](examples/sample_report/report.json)

Additional architecture, hosting analysis, and release notes are in [REMEDIATION_REPORT.md](REMEDIATION_REPORT.md), [DEMO_DEPLOYMENT_OPTIONS.md](DEMO_DEPLOYMENT_OPTIONS.md), and [RELEASE_NOTES.md](RELEASE_NOTES.md).

---

## Quick Start

Commands below were verified on a clean clone with **Python 3.12** and [`uv`](https://docs.astral.sh/uv/).

### 1. Installation

```sh
git clone https://github.com/TomaszGonczar/company-bi-research-agent.git
cd company-bi-research-agent
uv sync --frozen --python 3.12
```

### 2. Snapshot without credentials (`0` API keys required)

Company Snapshot, deterministic CLI/Web batching, `--no-ai` web research, and all offline verification checks require no `.env` or API keys:

```sh
# Deterministic Snapshot v1.0 (MF VAT + KRS P/S)
uv run --frozen company-bi report "PL 522-000-37-82" --output-dir outputs

# Deterministic web acquisition without LLM calls
uv run --frozen company-bi bi 5220003782 --no-ai --output-dir outputs

# Deterministic CSV batch (defaults to Snapshot; max 25 rows)
uv run --frozen company-bi bi-batch examples/onboarding/sample_batch.csv --output-dir outputs
```

### 3. Deep Intelligence configuration

Copy `.env.example` or pass environment variables (via `.env` / `--env-file /path/to/.env`):

- **OpenAI API:** `OPENAI_API_KEY=...` and `COMPANY_BI_MODEL=openai:gpt-4o-mini` (or `openai:gpt-4o`).
- **OpenRouter API (used by the hosted demo wrapper):** `OPENROUTER_API_KEY=...` and `COMPANY_BI_MODEL=openrouter:mistralai/mistral-5-nano`.
- **PiRouter (OpenAI-compatible router):** `PIROUTER_API_KEY=...` and `COMPANY_BI_MODEL=pirouter:openai/gpt-4o-mini` (optional `PIROUTER_BASE_URL`).
- **Local Codex CLI session:** uses `openai-codex:gpt-6-luna` via `codex login` without `OPENAI_API_KEY`.
- **Search provider:** set `TAVILY_API_KEY=...` for cleaner enterprise/financial recall; falls back to anonymous Bing SERP retrieval when unset.

### 4. Starting Web UI

```sh
uv run --frozen company-bi serve --port 8000 --output-dir outputs
# Open http://127.0.0.1:8000
```

Supports Snapshot first (`Generate Snapshot`), async polling (`Generate Deep Intelligence Report`), HTML/MD/JSON downloads, saved history, and CSV batch uploads up to `25` rows.

### 5. CLI overview

```sh
uv run --frozen company-bi bi 8371605871 --output-dir outputs
uv run --frozen company-bi bi-batch examples/onboarding/sample_batch.csv --ai --output-dir outputs
```

### 6. Offline tests

Run the full credential-free verification suite:

```sh
TAVILY_API_KEY="" OPENAI_API_KEY="" LOGFIRE_TOKEN="" uv run --frozen pytest -q
uv run --frozen ruff check .
uv run --frozen ruff format --check src tests scripts
uv run --frozen mypy src
uv run --frozen python scripts/review_offline.py --output-dir "$(mktemp -d)/review"
uv run --frozen python scripts/review_dossier.py --output-dir "$(mktemp -d)/dossier"
```

*(Note: `company-bi eval` exercises the legacy `research` module baseline, exiting `1` offline with `identity_correctness 10/10`, `supported_precision 12/12`, `unsupported_as_supported 0`, and `researched_recall 0/19`; it is kept strictly for historical comparison alongside the current `bi_pipeline`.)*

---

## Hosted demo (invited testers only)

A temporary hosted demo runs for invited testers. Access requires personal per-tester HTTP Basic Auth credentials delivered via one-time encrypted links; the service is not open for public self-signup.

- **Path:** `HTTPS (Tailscale Funnel) → Caddy reverse proxy with per-user Basic Auth → one isolated single-tenant container per tester` (read-only root filesystem, dropped Linux capabilities, memory/CPU limits, and per-container loopback HTTP isolation).
- **AI model note:** In the hosted demo, **Deep Intelligence** runs on `openrouter:mistralai/mistral-5-nano` via OpenRouter with per-tester daily run caps and USD budget caps. **All qualification numbers in the `Qualification` section below apply to `openai-codex:gpt-6-luna`; `mistral-5-nano` is a different, smaller model and was not full-suite qualified.** Treat AI-generated prose and extracted web fields as drafts and inspect cited sources before relying on them.
- **Data retention:** NIP queries and generated report folders are persisted in each tester's isolated container volume only for the duration of the test window, then deleted; no unrelated tester profile data is collected.
- **Reliable vs. verify at source:** Deterministic **Company Snapshot** data (`MF VAT`, `KRS Open API`) matches official registries directly. AI activity descriptions, third-party websites, employment figures, and financial figures require source verification (and large companies may fall back cleanly to verified registry facts when model output validation fails).
- **Reporting issues:** Share the tested `NIP`, approximate timestamp, expected vs. observed result, and a screenshot with the repository maintainer.

---

## Qualification

The approved engine baseline (`955469d` / code `29cfec3`) received **`RELEASE_APPROVED`** in a separated AI reviewer qualification **using `openai-codex:gpt-6-luna`** and **scoped explicitly as a single-user local application (not enterprise production-ready)**. The temporary hosted demo runs `openrouter:mistralai/mistral-5-nano`, which has **not** passed that qualification suite.

| Check / Benchmark | Approved Baseline (`955469d`) | Sanitized `v0.5.0` Release |
| --- | --- | --- |
| **Automated regression (`pytest -q`)** | **`867 passed`** (`0` failed) | **`835 passed`** *(32 `tests/test_v03_human_review.py` tests removed alongside excluded `examples/v03/` raw web archives; zero engine/gate/UI tests removed)* |
| **Original Evidence Gate (Gate A)** | **`14/14 PASS`** (`TP 3/3`, `FP 0/11`, `FN 0/3`) | Same unmodified engine (`src/` byte-identical) |
| **Held-out evidence regression (`48644ba`)** | **`9/10` positive, `0/10` FP** (`Q10` known limitation) | Same unmodified engine |
| **Synthesis `U` (2 real verifier runs)** | **`7/7` positive kept, `0/13` negative published** (both runs) | Same unmodified engine |
| **New unseen synthesis `W` (2 real runs)** | **`8/8` positive kept, `0/9` negative published** (both runs) | Same unmodified engine |
| **Synthesis `T1` (2 real runs)** | **`3/3` positive kept, `0/14` negative published** (both runs) | Same unmodified engine |
| **Semantic verifier failure behavior** | **Fail-closed `SYNTHESIS_FALLBACK`** (`0/9` unverified items) | Same unmodified engine |
| **Live claim & archive audit** | `107/107 CORRECT`, `36/36` archive files, `31/31` offline replay | Reproducible runtime preserved |

Passing fixture and regression suites measure conformance to defined checks on tested cases rather than a 100% guarantee across arbitrary public websites. Subsequent post-audit fixes in PR `fix/v0.5.1-pretest-audit` (`v0.5.1` candidate) passed **developer verification** on `openai-codex:gpt-6-luna` (`843` `pytest` tests, `14/14` Gate A, `5dde560`: `12/12` positive & `0/17` FP, `48644ba`: `9/10` positive & `0/10` FP, `T1`: `3/3` & `0/14`, `U` with real Stage 2+4 verifier: `7/7` & `0/13`, `W`: `8/8` & `0/9`) and await maintainer merge/independent re-review.

**Engineering improvement history (transparent log):**
- Early `v0.5` candidates failed independent qualification (`cd55989` `NO_RELEASE_APPROVED` on evidence attribution; `5dde560` `RELEASE_BLOCKED` on strict recall/sanitizer edge cases; `48644ba` `RELEASE_BLOCKED` on synthesis grounding & HTTP/CSV hardening; `ea6c566` conditional `RELEASE_APPROVED` with disclosed `U: 4/7` positive recall bottleneck). Each defect class was reproduced RED, fixed canonically (`VerifiedFact` registry + Stage 4 synthesis gate + recall patch `d319e3e` + PKD/KRS fix `29cfec3`), and re-qualified cleanly to `RELEASE_APPROVED`.

---

## Authorship

- **Tomasz Gonczar:** product ownership, business requirements, architectural decisions, agent orchestration, acceptance criteria, and quality supervision.
- **AI coding agents:** implementation, test authoring, live verification support, and documentation drafting.
- **Independent AI review session:** separated qualification and held-out evaluation runs (`955469d` `RELEASE_APPROVED`). This review was performed by an isolated AI reviewer session—**not** by an external audit firm or human compliance auditor.

---

## Known limitations

- **Dependency on public source availability:** depends live on MF VAT, KRS Open API, company websites, and Bing/Tavily availability; corporate sites blocking automated requests (`HTTP 429`/`403`) or anonymous search rate limits degrade coverage to `UNCERTAIN`/`UNKNOWN`.
- **Search engine variance:** without `TAVILY_API_KEY`, anonymous Bing fallback can return noisy results on short or ambiguous company names.
- **No PDF/XLSX financial parser:** binary attachments (including eKRS XML/PDF filings) are intentionally skipped rather than parsed and are reported in Section 9 (`Information Gaps & Uncertainties`).
- **JDG (sole proprietorship) limitations:** CEIDG API v2 is not integrated (MF VAT resolves tax status and registered address only); non-KRS PII minimization masks emails/phones/addresses before LLM calls, reducing identity detail for individuals.
- **Single-LLM semantic verifier layer:** non-numeric narrative synthesis safety depends on one semantic verification stage; while verifier outages fail closed to deterministic fallback, no second independent LLM verifier double-checks prose without numbers.
- **Single-user local deployment scope:** `web.py` enforces loopback `127.0.0.1` `Host`/`Origin` rules, shares one `--output-dir` history and in-memory job cache, and has no user authentication or multi-tenant isolation. Do **not** expose `web.py` directly on public interfaces without an authenticating reverse proxy (see [DEMO_DEPLOYMENT_OPTIONS.md](DEMO_DEPLOYMENT_OPTIONS.md)).
- **No enterprise, regulatory, GDPR certification, or medical-data compliance claims:** this is a demonstrator / portfolio engineering release, not certified for regulated or enterprise multi-tenant production use.
- **Legacy `company-bi eval`:** tests the historical `research` module (`exit 1`, `0/19` recall), separate from the current `bi_pipeline`.

Licensed under the [MIT License](LICENSE), copyright © 2026 Tomasz Gonczar.
