# NIPtoCompanyBI — Delivery Status (`STATUS.md`)

**Active Release Branch:** `release/v0.5.0` → `main` (tag `v0.5.0`)  
**Approved Source Baseline:** `955469d7849f26994f0ad32b109ef05e81c354c7` (`RELEASE_APPROVED`, local development history preserved on `TomaszGonczar/delivery-v010`)  
**Parallel Experimental Branch:** `feat/v0.3-real-coverage` *(isolated and excluded from publication)*

---

## Milestone Summary

| Milestone | Status | Notes |
| --- | --- | --- |
| **Core BI Engine, Evidence Gate & Grounded Synthesis (`29cfec3`)** | **RELEASE_APPROVED** | `867` automated tests on baseline; `U: 7/7` pos & `0/13` neg (`x2`); unseen `W: 8/8` pos & `0/9` neg (`x2`); `T1: 3/3` pos & `0/14` neg (`x2`); `14/14` Gate A; fail-closed fallback verified |
| **Repository Sanitization (`release/v0.5.0`)** | **VERIFIED** | Branched cleanly from `origin/main` (`0140d5d`); removed legacy `examples/v03/**`, `docs/V0_3_*`, `scripts/*v03*`, `tests/test_v03_human_review.py` (`32` tests), and pre-remediation `examples/sample_bi/**`; `gitleaks` `0` hits; `835/835` automated tests PASS |
| **GitHub Release (`v0.5.0`) & Public Demo** | **IN_PROGRESS** | Publishing clean `release/v0.5.0`, verifying GitHub Actions, tagging `v0.5.0`, then evaluating/deploying isolated demo |
