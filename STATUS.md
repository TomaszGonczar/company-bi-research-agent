# NIPtoCompanyBI — Delivery Status (`STATUS.md`)

**Published Release:** `v0.5.0` on `main` (`eded529`)  
**Pending Release PR:** `fix/v0.5.1-pretest-audit` → `main` (target `v0.5.1`, awaiting maintainer merge & tag)  
**Approved Source Baseline:** `955469d7849f26994f0ad32b109ef05e81c354c7` (`RELEASE_APPROVED`, `openai-codex:gpt-6-luna`)  
**Parallel Experimental Branch:** `feat/v0.3-real-coverage` *(isolated and excluded from publication)*

---

## Milestone Summary

| Milestone | Status | Notes |
| --- | --- | --- |
| **Core BI Engine, Evidence Gate & Grounded Synthesis (`29cfec3`)** | **RELEASE_APPROVED (`v0.5.0`)** | `867` automated tests on baseline; `U: 7/7` pos & `0/13` neg (`x2`); unseen `W: 8/8` pos & `0/9` neg (`x2`); `T1: 3/3` pos & `0/14` neg (`x2`); `14/14` Gate A; fail-closed fallback verified (`openai-codex:gpt-6-luna`) |
| **Repository Sanitization (`v0.5.0` / `eded529`)** | **PUBLISHED** | Branched cleanly from `origin/main` (`0140d5d`); removed legacy `examples/v03/**`, `docs/V0_3_*`, `scripts/*v03*`, `tests/test_v03_human_review.py`, and pre-remediation `examples/sample_bi/**`; `gitleaks` `0` hits; `835/835` automated tests PASS |
| **Post-Audit Engine Fixes (`fix/v0.5.1-pretest-audit`)** | **PR_READY (Developer Verified)** | Fixes P1-1..P1-6 (KRS `dzial6` legal distress/restructuring status in Snapshot & summaries, parent-domain NIP/KRS mismatch rejection for `official_website`, RODO/privacy/HR boilerplate blocking, aggregator revenue/headcount & undated marketing gating, stale/interim period annotation vs newer FY, compact retry on `UnexpectedModelBehavior`); `843` `pytest` PASS, `ruff`/`mypy` PASS, Gate A `14/14`, held-out `5dde560 12/12 & 0/17 FP`, `48644ba 9/10 & 0/10 FP`, `U 7/7 & 0/13`, `W 8/8 & 0/9` on `openai-codex:gpt-6-luna` |
| **Hosted Demo (Invited Testers)** | **ACTIVE** | Tailscale Funnel HTTPS → Caddy per-user Basic Auth → isolated read-only container per tester running `openrouter:mistralai/mistral-5-nano` (not full-suite qualified) with daily quotas & USD spend caps |
