# Release Notes — NIPtoCompanyBI `v0.5.1` *(Draft — Pending PR Merge)*

**Target Release:** `v0.5.1` (`fix/v0.5.1-pretest-audit` → `main`)  
**Supersedes:** `v0.5.0` (`eded529`)

## Post-Audit Reliability & Evidence Gate Fixes (`v0.5.1`)

1. **Legal & Distress Status Visibility (`registry.py`, `report.py`, `bi_pipeline.py`, `bi_gate.py`):**
   - Parsed KRS `dzial6` proceedings (`postepowanieUpadlosciowe` including syndyk name, `likwidacja`, `postepowanieRestrukturyzacyjne...`, `zawieszenieWznowienie`) separating active proceedings from closed/historical filings and VAT removals (`removalDate`), surfacing active alerts first in Snapshot, deterministic fallback summaries, and AI synthesis.
2. **Related-Entity Official Website Guard (`bi_sources.py`, `bi_pipeline.py`):**
   - Excluded legal/privacy/career subpaths from root-domain promotion and verified domain pages/homepages for conflicting parent/group NIP/KRS numbers, capping mismatched domains at `UNCERTAIN` (`"Witryna podmiotu powiązanego"`).
3. **Legal/RODO Template & Aggregator Filtering (`bi_sources.py`, `bi_gate.py`):**
   - Blocked GDPR/RODO/privacy/cookie/terms/recruitment templates from supporting `what_company_does`, `products_services`, or `business_model`.
   - Downgraded third-party aggregator financials lacking explicit scope & period and undated aggregator headcount/undated marketing scale counters to `UNCERTAIN`.
4. **Full-Year Financial Currency & Quote Precision (`bi_sources.py`, `bi_gate.py`, `bi_pipeline.py`):**
   - Ranked investor/annual-report URLs ahead of old archives, contacts, and interim quarterly news; annotated older/interim financial periods when KRS or non-aggregator sources confirm a newer fiscal year without extracted full-year numbers; enforced quote verification for secondary numbers and percentages inside financial values.
5. **Extraction Noise Filtering & Compact Retry (`bi_sources.py`, `bi_pipeline.py`):**
   - Filtered `scribd.com` / `"Client Challenge"` anti-bot stubs and HR recruitment domains from extraction corpora (`24k` primary cap) and added a single compact-corpus retry (`10k`, max 6 sources) on `UnexpectedModelBehavior` while preserving full deterministic registry fallback on double failure.
6. **Documentation Alignment:**
   - Updated `README.md`, `DEMO_DEPLOYMENT_OPTIONS.md`, and `STATUS.md` to document the temporary hosted demo wrapper, clarify model qualification boundaries (`openai-codex:gpt-6-luna` vs hosted `openrouter:mistralai/mistral-5-nano`), and correct Quick Start batch/script examples.

---

# Release Notes — NIPtoCompanyBI `v0.5.0`

**Target Release:** `v0.5.0` (`main`)  
**Approved Source Baseline:** `955469d7849f26994f0ad32b109ef05e81c354c7` (code `29cfec339a2ca8a9e56557a244a91ea3b015449c`, `RELEASE_APPROVED`)  
**Supersedes Public Tag:** `v0.2.0` (`0140d5d`)

## Highlights

1. **Progressive Company BI Engine (`MF VAT` + `KRS P/S` → Deep AI BI):**
   - Instant zero-LLM **Company Snapshot** resolving `NIP`, `REGON`, `KRS` (`Rejestr P` with `Rejestr S` fallback), VAT status, PKD, governance/representation, share capital, filing status, and M&A vs distress signals (`dzial6`).
   - Asynchronous 5-step **Deep Company Intelligence** (`/api/bi/jobs`) preserving Snapshot visibility and exports across execution and error recovery.
2. **Evidence Gate, Archive Provenance & Grounded Synthesis (`PydanticAI`):**
   - Deterministic + batch semantic Evidence Gate (`Stage 2`) verifying archive quote fidelity, table/column unit scaling (`tys. PLN`), foreign entity attribution conflicts, capital-group scope, and dated headcount.
   - Canonical `VerifiedFact` registry, deterministic financial ratios (`EBIT`/`EBITDA` margins), Stage 4 semantic synthesis verification (`BatchSynthesisVerificationDraft`), recall recovery (`U: 7/7`, unseen `W: 8/8`, `0` false positives across double runs), and fail-closed `SYNTHESIS_FALLBACK` with corrected `NIP`/`KRS`/`REGON`/`PKD` labels.
3. **Web UI, CLI & CSV Batch (`lista NIP`):**
   - Loopback-hardened local UI (`127.0.0.1` `Host`/`Origin`/CSRF + model allowlist), real UI walkthrough screenshots ([docs/assets/](docs/assets/)), formula-safe CSV batch uploads (`<= 25` rows), and curated redacted examples ([examples/onboarding/](examples/onboarding/)).
4. **Repository Sanitization:**
   - Released from clean `origin/main` lineage excluding legacy `v0.3` raw third-party HTML probe captures (`examples/v03/**`), pre-remediation `cd55989` drafts (`examples/sample_bi/**`), and machine paths (`0` Gitleaks findings; `src/` unmodified vs `RELEASE_APPROVED` baseline).
