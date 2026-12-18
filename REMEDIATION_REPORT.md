# NIPtoCompanyBI — Qualification, Sanitization & Release Report

**Public Release Target:** `v0.5.0` (`release/v0.5.0` → `main`)  
**Approved Source SHA:** `955469d7849f26994f0ad32b109ef05e81c354c7`  
**Qualified Engine Code Commit:** `29cfec339a2ca8a9e56557a244a91ea3b015449c`  
**Independent Qualification Verdict on Source:** `RELEASE_APPROVED` *(single-user local tool; not enterprise production-ready)*  
**Authorship:** Product ownership, architecture, and supervision by Tomasz Gonczar; implementation and documentation assisted by AI coding agents; separated independent qualification performed by an isolated AI reviewer session (not an external audit firm or human auditor).

---

## 1. Qualification Lineage & Engineering Process

Previous release candidates underwent iterative independent evaluation and remediation:

1. `cd55989` — `NO_RELEASE_APPROVED` (evidence attribution false positives on web/financial claims).
2. `5dde560` — `RELEASE_BLOCKED` (strict recall drops and synthesis leakage paths).
3. `48644ba` — `RELEASE_BLOCKED` (canonical `VerifiedFact` registry and synthesis gate hardening required).
4. `ea6c566` — Conditional `RELEASE_APPROVED` with disclosed `MEDIUM` recall exception (`U: 4/7` positive retention) and `LOW` `PKD`/`KRS` fallback label defect.
5. `955469d` (code `29cfec3`) — **`RELEASE_APPROVED` with exception cleared** (`U: 7/7` positive / `0/13` negative ×2, unseen `W: 8/8` positive / `0/9` negative ×2, `T1: 3/3` / `0/14` ×2, fail-closed `SYNTHESIS_FALLBACK` `0/9`, `867` automated tests PASS, `107/107` live claims accurate, `36/36` archived files / `31/31` offline replay).

Note: Passing fixture and regression checks measures conformance to evaluated scenarios rather than a 100% guarantee on unseen public websites.

---

## 2. Sanitization Strategy for Public GitHub Release (`origin/main` Baseline)

To publish one clean canonical release (`v0.5.0`) without pushing historical exploratory web-capture blobs or non-product artifacts onto public `main`:

- **Base commit preserved:** `origin/main` (`0140d5d`, tag `v0.2.0`). Public history was not rewritten and `feat/v0.3-real-coverage` remains isolated and unpublished.
- **Engine & runtime preservation:** All application source files (`src/company_bi/**`), `pyproject.toml`, `uv.lock`, and `.github/workflows/ci.yml` match the `RELEASE_APPROVED` baseline (`29cfec3` / `955469d`).
- **Removed artifact categories on `release/v0.5.0`:**
  1. **Aborted `v0.3` raw web captures & dumps (`examples/v03/**`):** third-party scraped HTML/TXT files (which triggered 29 Gitleaks secret-scanner hits on embedded third-party client keys/signed URLs inside captured pages), `baseline-runs/`, `human-review/` packets, and local workstation paths.
  2. **Legacy `v0.3` harness, docs & tests (`docs/V0_3_*.md`, `scripts/*v03*`, `tests/test_v03_human_review.py`):** 32 unit/contract tests strictly bound to `examples/v03/` raw web dumps and `scripts/review_v03_development.py`; zero product/engine/gate/security/UI tests were removed (`867 → 835` tests).
  3. **Pre-remediation sample outputs (`examples/sample_bi/**`):** superseded by redacted reports generated cleanly on `29cfec3` under [examples/onboarding/sample_reports/](examples/onboarding/sample_reports/).
- **Secret scanning (`gitleaks`):** `0` findings on the sanitized release tree and `0` findings on the clean release commit (`4.23 MB` scanned cleanly prior to final doc polish; re-verified after commit).

---

## 3. Known Limitations

- Depends live on MF VAT, KRS Open API, company sites, and Tavily or Bing search; anonymous Bing can be noisy on short names and rate-limited under shared egress.
- Binary PDF/XLSX attachments (including eKRS filings) are skipped intentionally and reported as uncertainties.
- Single-LLM semantic verifier layer protects narrative synthesis without numbers (fail-closed on outage, no second verifier LLM layer).
- Rejestr S statutory goals appear under the deterministic fallback `PKD:` field when no PKD code is present; fallback financial lines can surface older balance-sheet years if multi-year rows exist.
- Single-user local HTTP server (`127.0.0.1` loopback guard, shared `--output-dir` history, no multi-tenant auth); see [DEMO_DEPLOYMENT_OPTIONS.md](DEMO_DEPLOYMENT_OPTIONS.md).
- Legacy `company-bi eval` remains specific to the historical `research` module (`exit 1` with `0/19` offline recall).
