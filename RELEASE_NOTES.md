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
