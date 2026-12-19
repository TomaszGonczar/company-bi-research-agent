# NIPtoCompanyBI — Demo Deployment Options Assessment & Active Demo Architecture

**Date:** 2026-12-19  
**Scope:** Architecture and operational evaluation of sharing the portfolio release (`v0.5.0` / `v0.5.1`) for demonstration or invited testing.  
**Decision Status:** Read-only assessment completed; an isolated **Hosted Demo** variant (Tailscale Funnel HTTPS → Caddy per-user Basic Auth → per-tester isolated containers) is active for invited testing without altering `src/company_bi/web.py`'s loopback `Host`/`Origin` security boundary.

---

## 1. Limitations of the Current Local HTTP Server (`src/company_bi/web.py`) for Remote Exposure

The existing HTTP server (`ThreadingHTTPServer` bound to `127.0.0.1`) is built strictly as a single-user local tool and must **not** be bound directly to `0.0.0.0` or exposed unguarded to the internet:

1. **Strict Loopback `Host`, `Origin`, and Port Enforcement:**
   - `_check_loopback_host()` only permits `127.0.0.1`, `localhost`, and `[::1]`. Direct browser requests using a public hostname or Tailscale domain return `403 FORBIDDEN (Invalid Host header)`.
   - `_url_matches_server()` requires `Origin`/`Referer` to match both a loopback host and `server.server_port` (preventing cross-port and cross-site browser requests). Accessing behind an HTTPS `:443` reverse proxy will reject browser `POST`s unless the proxy explicitly normalizes headers cleanly to loopback or the server adds trusted-proxy support later.
2. **Single-Tenant Shared Filesystem & Shared In-Memory State:**
   - There is no user authentication, per-user session ID, or multi-tenant workspace separation. Every user shares one `--output-dir` (`reports/`, `batches/`, `execution_log.jsonl`) and sees all prior reports via `GET /api/reports`.
   - `_JOBS` is an unauthenticated process-global dictionary capped at 100 entries (`GET /api/bi/jobs/<job_id>`).
   - Process-wide `_UI_CSRF_TOKEN` is embedded in `INDEX_HTML`; restarting the server invalidates open browser tabs until page reload.
3. **No Global Concurrency Queue or Per-Visitor Rate Limiting:**
   - While per-call AI limits exist (`UsageLimits` per PydanticAI agent, max `25` rows on `/api/batch/csv`, `MAX_BODY_BYTES = 4096` / `131_072`), there is no cross-request semaphore or global daily AI spend cap protecting an API key/Codex token if multiple testers click **Deep Intelligence** or submit 25-row AI batches concurrently.
4. **External Registry & Search Rate Limits:**
   - MF VAT limits daily queries per shared egress IP; anonymous Bing SERP fallback degrades under shared datacenter egress IPs unless `TAVILY_API_KEY` is configured.
5. **Local OAuth Credentials (`openai-codex`):**
   - `OpenAICodexProvider()` reads user-scoped Codex CLI session credentials from the host filesystem; hosted demos should use a dedicated API key (`OPENAI_API_KEY` or `PIROUTER_API_KEY`) rather than a developer's personal OAuth session.

---

## 2. Comparison of Three Delivery Options

### Option 1 — Local Installation from GitHub (`git clone` + `uv`)

User or reviewer runs NIPtoCompanyBI directly on their own macOS/Linux workstation (`http://127.0.0.1:8000`).

| Dimension | Assessment |
| --- | --- |
| **Runtime requirements** | Python 3.12, [`uv`](https://docs.astral.sh/uv/), ~300 MB disk for `.venv`, outbound HTTPS to `wykazpodatnikowvat.mf.gov.pl`, `api-krs.ms.gov.pl`, target websites/search, and LLM provider. |
| **Model authentication** | User supplies their own `.env` (`OPENAI_API_KEY` / `PIROUTER_API_KEY` + optional `TAVILY_API_KEY`) or local `codex login`; Snapshot & `--no-ai` require **zero** AI credentials. |
| **Secret management** | Strictly user-owned local `.env` (outside repo, never sent to the developer); secret redaction guards `execution_log.jsonl`. |
| **Data & report isolation** | Complete hardware/OS isolation on the reviewer's machine (`0o700`/`0o600` directories/files under user-chosen `--output-dir`). |
| **AI call limits** | Bounded per run (`UsageLimits` per stage: extraction `4` reqs / `80k` tok, evidence verifier `3` / `40k`, synthesis `4` / `60k`, synthesis verifier `3` / `40k`) and max `25` batch rows. Developer bears zero API cost. |
| **Abuse risk** | Very low — loopback only (`127.0.0.1`), local single user, SSRF redirect protection on outbound fetches. |
| **Setup / deployment effort** | **Zero infrastructure setup** (already complete once repository documentation/assets are ready). |
| **User UX** | Native browser UI on `127.0.0.1:8000` plus full CLI (`report`, `bi`, `bi-batch`, `serve`); requires installing `uv` + Python 3.12 locally (`~1–2 min` first run). |
| **Indicative cost** | **$0** developer infrastructure; ~$0.01–$0.05 per Deep report in reviewer's own OpenAI/Tavily billing (or $0 in Snapshot/`--no-ai`). |

---

### Option 2 — Private Demo on Existing Debian Server via Tailscale

Run NIPtoCompanyBI bound strictly to `127.0.0.1:8000` on an existing private Debian server and expose access exclusively to authorized devices inside a private Tailscale tailnet (e.g., via `tailscale serve --bg 8000` or SSH local port forwarding `ssh -L 8000:127.0.0.1:8000` so the browser sees `http://127.0.0.1:8000`).

| Dimension | Assessment |
| --- | --- |
| **Runtime requirements** | Existing Debian x86_64/arm64 host with Python 3.12, `uv`, systemd unit (`NIPtoCompanyBI`), and Tailscale daemon. Note: `tailscale serve` HTTPS rewrites `Host` to `.ts.net`, which currently fails `_check_loopback_host()` unless Nginx/Caddy/Tailscale proxy explicitly rewrites `Host` and `Origin` to `127.0.0.1:8000` **or** testers connect via SSH `-L 8000:127.0.0.1:8000` over Tailscale (`Host: 127.0.0.1:8000` unchanged!). |
| **Model authentication** | Server-side systemd `EnvironmentFile=/etc/company-bi/env` (`0600`, root/service user) holding a dedicated scoped `OPENAI_API_KEY` + `TAVILY_API_KEY` (never personal Codex CLI credentials if multiple people test). |
| **Secret management** | Stored in protected root/service env file outside repo (`EnvironmentFile`); never exposed to browser clients. |
| **Data & report isolation** | **Shared workspace across tailnet visitors** (any authenticated tailnet visitor opening the UI can see recent runs in `/api/reports` and `batch_summary.csv`). Clean demo cron or isolated output directory required between interviewer/client demos. |
| **AI call limits** | Relies only on per-run `UsageLimits` and 25-row batch limit; should set low monthly billing hard cap on the OpenAI/Tavily dashboard key. |
| **Abuse risk** | **Low** when restricted to owner's own devices or a strict Tailscale ACL tag during a live interview; moderate spend/shared-history risk if shared widely across tailnet peers. |
| **Setup / deployment effort** | **Low (`1–3 hours`)**: install `uv`/Python 3.12, systemd unit, SSH tunnel instruction (or local Caddy/Nginx rewriting `Host`/`Origin` to `127.0.0.1:8000` if using Tailscale Funnel/Serve). |
| **User UX** | Instant zero-install browser link during a live screen-share or invited Tailscale peer session; if SSH tunnel is used by guests, friction increases vs plain HTTPS link. |
| **Indicative cost** | **$0 incremental VM cost** (existing Debian host + Tailscale free personal plan) + minimal API usage (~$1–$5/mo capped demo key). |

---

### Option 3 — Temporary Hosted Demo Restricted to Invited Testers

Deploy NIPtoCompanyBI inside a single-instance container/VM (e.g., Debian VPS / Fly.io / Railway / Hetzner CX22) fronted by an authenticating reverse proxy (Cloudflare Zero Trust OTP for invited emails, or Nginx TLS + Basic Auth + IP allowlist + per-minute rate limit).

| Dimension | Assessment |
| --- | --- |
| **Runtime requirements** | Linux VM/container with Python 3.12, `uv`, TLS reverse proxy (Caddy/Nginx), and an identity/auth gate in front of `:8000`. Same proxy caveat: reverse proxy must map external HTTPS origin cleanly to loopback `Host`/`Origin` (or trusted-proxy support must be added explicitly before exposing HTTP routes — **do not** drop `Host`/`Origin` protection directly in `web.py`). |
| **Model authentication** | Dedicated API key (`OPENAI_API_KEY` / `PIROUTER_API_KEY`) + `TAVILY_API_KEY` injected as container/VPS secret with hard provider monthly spend cap (e.g., $10). |
| **Secret management** | Hosting secret store or encrypted host `.env` (`0600`); zero secrets in Docker image or repo. |
| **Data & report isolation** | **Single-tenant warning:** Without adding multi-user authentication and per-session output directories in `web.py`, invited testers A and B still share one `outputs/reports/` history list (`GET /api/reports`)! Suitable only for staggered 1-on-1 evaluation windows with ephemeral wiped container storage or snapshot cleanup. |
| **AI call limits** | Must add reverse-proxy rate limiting (e.g., `2 req/min` on `POST /api/bi/jobs`, block or disable `bi_ai` in `/api/batch/csv` at proxy/config level, or keep dedicated budget-capped API key), plus container worker/memory caps. |
| **Abuse risk** | **Medium–High without hardening:** Credential leaks, AI budget exhaustion via `/api/batch/csv` (`bi_ai` x 25 rows), shared report history visibility across testers, and MF VAT / Bing IP throttling on datacenter IP ranges (`TAVILY_API_KEY` strongly recommended). |
| **Setup / deployment effort** | **Medium (`0.5–1.5 days`):** VPS provisioning, Dockerfile/systemd, TLS, Cloudflare Access / Basic Auth, rate limits, clean-up timer, and verification without changing local security guarantees. |
| **User UX** | Best zero-install UX for external reviewers (just open HTTPS URL + invite OTP/password), though testers must understand shared history resets when container restarts. |
| **Indicative cost** | **~$5–$15 / month** (entry VPS such as Hetzner/DigitalOcean $5–6/mo or PaaS micro instance) + ~$0–$10 capped API spend; Cloudflare Access Free tier covers up to 50 users. |

---

## 3. Summary Recommendation

| Scenario | Recommended Option |
| --- | --- |
| **Portfolio showcase & engineering evaluation (now)** | **Option 1 (GitHub local clone + `uv`)** — requires zero changes to `web.py` security policy, gives zero-cost offline tests + Snapshot + Deep BI cleanly. |
| **Live interview demonstration (on host's own server/screen)** | **Option 2 (Debian + Tailscale + SSH/private loopback or owner screen share)** — keeps `127.0.0.1` trust boundary intact cleanly with $0 infrastructure overhead. |
| **Asynchronous external testers without local Python setup** | **Option 3 (Temporary auth-gated hosted demo)** — deployed for invited testing using `Tailscale Funnel → Caddy (per-user bcrypt Basic Auth + strict Host allowlist) → one isolated read-only container per tester` on top of unmodified `web.py` loopback checks, with `openrouter:mistralai/mistral-5-nano` guarded by per-tester daily quotas & USD spend caps and public CSV batch disabled. Known trade-off vs. reverse-proxy hardening checklists: Funnel exposes Basic Auth directly on the public internet without external IP allowlisting or proxy-level rate limiting (`caddy-ratelimit`), relying instead on high-entropy per-tester passwords and OpenRouter key credit caps. |
