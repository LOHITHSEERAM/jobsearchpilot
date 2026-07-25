# JobSearchPilot — Phase 1: Discover + Rank

**Date:** 2026-07-25
**Status:** Implemented. See "Implementation deviations" at the end for where reality differed.
**Owner:** Sai Lohith Seeram

## Context

Personal tool. Not production. Serving notice, last working day **2026-09-03** — roughly six weeks from today. Currently searching and applying manually across LinkedIn, Instahyre, and Naukri every day. Goal is to replace the daily manual search with a ranked shortlist that appears on its own each morning.

Target roles: senior backend / platform engineering at product companies in Hyderabad and Bengaluru.

Profile the ranking works against (extracted from resume, 2026-07-22):

- Senior Software Engineer at Zeta (Aug 2024–present); Altimetrik/PayPal (Jul 2022–Aug 2024); TCS (Jul 2019–Jul 2022). ~6 years.
- Java, Python, C++, Spring Boot, Spring Batch, FastAPI, Playwright
- PostgreSQL, Elasticsearch, Redis, TimescaleDB, AWS Neptune
- AWS, Kubernetes, Docker, Helm, Kafka, Prometheus, Jaeger, Grafana
- RAG, MCP, UTCP, A2A, agentic systems
- Distributed systems, event-driven architecture, stream processing, observability platforms
- Domain: fintech / payments (Zeta, PayPal, Kotak), developer tooling, observability
- BE CS 2019. Based in Hyderabad.

## Scope

This spec covers **Phase 1 only**: discover roles, rank them, show them.

Explicitly out of scope, each to get its own spec:

- **Phase 2 — Review + Track.** Approve/reject queue, application status, follow-up dates.
- **Phase 3 — Auto-Apply.** Tailored resume/cover letter per role, ATS form submission.

## Non-goals and constraints

**LinkedIn, Naukri, and Instahyre are read through a local browser, not scraped server-side.** All three prohibit automated access in their terms. The design separates *account risk* from *access risk*: Naukri and LinkedIn are read from a **logged-out** browser context — no cookies, no session, no account attached, so the worst outcome is an IP rate-limit rather than a restricted account. Only Instahyre uses a logged-in session, because it shows nothing without one; it also has the lightest enforcement of the three and the highest signal for this profile.

This is a deliberate, informed tradeoff, not an oversight. The account that matters most during a six-week search — LinkedIn, for recruiter inbound and profile searchability — is never attached to an automation harness.

**MCP job connectors are not available to this application.** Connectors like JobDataLake and Indeed exist inside a Claude session, not in a standalone Python process. They were used to validate the market during design; the app cannot call them.

**The Batches API is not available on Microsoft Foundry.** The usual 50%-off path for many small LLM calls does not exist on the Azure endpoint. Scoring uses concurrent individual requests.

**The Azure credential expires on 2026-09-03.** See Credentials below.

## Architecture

Four commands over one SQLite database. Each is independently runnable and idempotent.

```
uv run pilot fetch     sources ──▶ jobs
uv run pilot filter    jobs ──▶ funnel report     (rules only, no LLM, no writes)
uv run pilot score     jobs ──▶ scores            (filter applied, then Claude)
uv run pilot render    scores ──▶ index.html
uv run pilot run       fetch, score, render       ← cron target
```

The stages are separate because they fail differently and cost differently. A source outage must not force a re-score. A prompt change must not force a re-fetch. `score` only processes rows that have no score.

`filter` is a **read-only inspection command**, not a pipeline stage. The filter rules are pure functions that `score` calls to decide what to send to the model; running `filter` standalone applies the same functions and prints the funnel — counts at each rule and every rejection with its reason — writing nothing. There is no `survivors` table. This is how the funnel gets debugged when the shortlist looks wrong, and it is free to run. `run` therefore invokes three stages, not four.

### Layout

```
pilot/
  __init__.py
  cli.py            command dispatch
  db.py             schema, connection, upserts
  models.py         Job, Score dataclasses
  sources/
    __init__.py     registry: source name -> fetch function
    greenhouse.py
    lever.py
    ashby.py
    browser.py      shared Playwright context, delays, page-load caps
    naukri.py       logged out
    linkedin.py     logged out
    instahyre.py    logged in
  filter.py         pure functions, no I/O
  scorer.py         LLM provider interface + scoring
  render.py         HTML output
companies.yaml
.env                gitignored
pilot.db            gitignored
index.html          gitignored
```

Code carries no comments, per project preference. Names and structure carry the meaning.

## Data model

SQLite, two tables.

```sql
CREATE TABLE jobs (
  id            INTEGER PRIMARY KEY,
  source        TEXT NOT NULL,
  source_id     TEXT NOT NULL,
  company       TEXT NOT NULL,
  title         TEXT NOT NULL,
  location      TEXT,
  url           TEXT NOT NULL,
  posted_at     TEXT,
  jd_text       TEXT,
  content_hash  TEXT NOT NULL,
  fetched_at    TEXT NOT NULL,
  first_seen_at TEXT NOT NULL,
  UNIQUE (source, source_id)
);

CREATE TABLE scores (
  job_id     INTEGER PRIMARY KEY REFERENCES jobs(id),
  score      INTEGER NOT NULL,
  verdict    TEXT NOT NULL,
  matches    TEXT NOT NULL,
  gaps       TEXT NOT NULL,
  model      TEXT NOT NULL,
  scored_at  TEXT NOT NULL
);
```

`matches` and `gaps` are JSON arrays stored as text. `content_hash` is a SHA-256 of `title + jd_text`; when a posting is re-fetched with a changed hash, the row updates and its score row is deleted so it re-scores. `first_seen_at` is preserved across updates and drives the "new today" marker on the page.

## Sources

Two families, one interface. Every source module returns `list[Job]` and owns its own parsing; adding a source touches one new file plus one registry line. ATS sources are the floor — cheap, stable, unauthenticated. Browser sources sit on top and are allowed to fail.

### ATS boards

Each exposes `fetch(token: str, company: str) -> list[Job]`.

| ATS | Endpoint | Verified |
|---|---|---|
| Greenhouse | `https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true` | Yes — Razorpay 32 jobs (23 Bengaluru), Postman 115 |
| Lever | `https://api.lever.co/v0/postings/{token}?mode=json` | Endpoint shape confirmed; 404 on an invalid token, as expected |
| Ashby | `https://api.ashbyhq.com/posting-api/job-board/{token}` | Yes — 118 jobs on a test board |

All three are public, unauthenticated, and return full JD text, location, a freshness timestamp, and a direct apply URL. Greenhouse `content` is HTML-escaped and needs unescaping plus tag-stripping before it reaches the scorer.

#### companies.yaml

The company list is the ATS funnel's entire breadth.

```yaml
- {name: Razorpay, ats: greenhouse, token: razorpaysoftwareprivatelimited}
- {name: Postman,  ats: greenhouse, token: postman}
```

Bootstrapped by probing candidate board tokens across Indian product companies — fintech, SaaS, consumer, devtools, infra — and keeping only those that return live postings. Target ~200 entries. A token that 404s is logged as a warning and skipped for that run; the file is never edited automatically. Companies rename boards occasionally, so removal stays a manual decision made by reading the log.

### Browser sources

Three modules driven by Playwright against a real Chromium, emitting the same `Job` dataclass, so nothing downstream changes. These cover what the ATS pipeline structurally cannot: companies with no public job board.

| Site | Session | Detection | Why it earns its place |
|---|---|---|---|
| Naukri | **Logged out** | Moderate | Real product-company postings under heavy service-company noise; the blocklist already handles the noise |
| LinkedIn | **Logged out** | Aggressive — CDP fingerprinting, behavioural timing, TLS | Broad coverage, though product-company posts often deep-link to an ATS board already pulled above |
| Instahyre | **Logged in** | Light | Curated Indian product/startup roles — the closest match to this profile, and covers startups with no public ATS board |

Implementation constraints, all load-bearing:

- **Dedicated Chrome profile** via `launch_persistent_context`, not the daily-driver profile. Playwright cannot attach to an already-running Chrome, and a separate profile keeps the Instahyre session isolated from everything else.
- **Logged-out contexts get a fresh, empty profile directory each run** — any cookie that survives defeats the entire point of the separation.
- **`headless=False`.** Lower detection surface than headless, and it stays visually auditable.
- **Randomized 2–5s delays** between navigations.
- **Hard cap on page loads per run per site**, enforced in code rather than by convention. Exceeding the cap aborts that source and logs it.
- **Failure is non-fatal.** A selector that breaks after a site redesign disables that source for the run; ATS sources still produce a shortlist. Browser sources are additive, never load-bearing.

Selectors against third-party markup are the most brittle part of this system, and they will break. That is contained by design: the ATS pipeline is the floor, and the browser sources sit on top of it.

## Filter

Pure functions in `filter.py`, no I/O, applied in order. Rejections are recorded with a reason so the funnel can be inspected when output looks wrong.

**Browser sources apply the filter twice — before fetching JD text, then again after.** Search-result cards already carry title, company, location, and posting age, which is everything rules 1–6 need. So the card-level pass runs first, and only survivors get their full JD page opened:

```
4 search-result pages  ──▶  ~150 cards (title, company, location, age)
                                  │
                                  ▼  rules filter on card data
                             ~20 survivors
                                  │
                                  ▼  open only these JD pages
                             20 page loads
```

This is a 90% reduction in page loads for identical output, and it is the main reason the browser sources stay at human-plausible volume. ATS sources skip the first pass — their APIs return full JD text in the same response, so there is nothing to save.

1. **Dedupe** — group by `(company, normalized_title)`; normalization lowercases, strips punctuation, and removes req-ID suffixes. Keep the most recent.
2. **Location** — keep Hyderabad, Bengaluru (and spelling variants: Bangalore, Bengaluru/Bangalore, Hyderabad/Secunderabad), plus India-remote and hybrid postings in those cities. Drop everything else.
3. **Seniority** — keep titles matching senior / staff / principal / lead / SDE-?[23] / SWE ?(II|III) / member of technical staff. Drop intern, junior, associate, fresher, manager, director, and architect-only titles.
4. **Function** — drop frontend-only, mobile-only, QA/SDET, data-analyst, support, and solutions-engineering roles. Backend, platform, infrastructure, distributed systems, and full-stack pass.
5. **Freshness** — drop postings older than 21 days.
6. **Company blocklist** — drop staffing and services firms (TCS, Infosys, Wipro, Cognizant, Accenture, Capgemini, HCL, Tech Mahindra, LTI/LTIMindtree, Mphasis, YASH, CGI, Virtusa, UST, Persistent, Hexaware, Zensar, plus a maintained tail).

Expected shape: ~300 raw → ~40 survivors per day, settling lower once the backlog clears.

## Scorer

The only LLM component, behind a small interface.

```python
class Provider(Protocol):
    def score(self, jd_text: str) -> ScoreResult: ...
```

Two implementations, selected by `PILOT_PROVIDER`:

- `azure` — `AnthropicFoundry`, the Zeta endpoint, deployment `claude-opus-4-7`.
- `anthropic` — the first-party `Anthropic` client.

This split exists because the Azure credential dies on 2026-09-03 and the job search will not be over by then. Switching providers must be an env change, not a rewrite.

### Request shape

```python
system = [{
    "type": "text",
    "text": PROFILE + RUBRIC + WORKED_EXAMPLES,
    "cache_control": {"type": "ephemeral"},
}]
messages = [{"role": "user", "content": jd_text}]
output_config = {"format": {"type": "json_schema", "schema": SCORE_SCHEMA}}
effort = "low"
```

Rationale for each choice:

- **Cache breakpoint after the profile block, JD after it.** The prefix is identical for every job in a run, so 40 scorings pay for the profile once at write cost and 39 times at read cost.
- **Rubric and worked examples live inside the cached prefix.** Opus 4.7's minimum cacheable prefix is **2048 tokens**; the resume alone is ~1.1k and would silently fail to cache with no error — `cache_creation_input_tokens` would simply read zero. Bundling profile + rubric + 2–3 worked examples clears the threshold and makes caching engage.
- **Structured outputs** rather than a "return JSON" instruction, so parsing cannot fail.
- **No `temperature`, `top_p`, or `top_k`.** Opus 4.7 removed the sampling parameters; sending any of them returns a 400. Output consistency comes from the rubric.
- **No `budget_tokens`.** Removed on Opus 4.7 — a 400. Depth is controlled by `effort`.
- **`effort: "low"`** — scoring one JD against a fixed rubric is not reasoning-heavy. Low effort keeps latency and spend down.

### Schema

```json
{
  "type": "object",
  "properties": {
    "score":   {"type": "integer"},
    "verdict": {"type": "string"},
    "matches": {"type": "array", "items": {"type": "string"}},
    "gaps":    {"type": "array", "items": {"type": "string"}}
  },
  "required": ["score", "verdict", "matches", "gaps"],
  "additionalProperties": false
}
```

`verdict` is one sentence explaining the score. `matches` and `gaps` are short phrases rendered as chips on the page.

### Rubric

Scores 0–100, weighted:

| Weight | Dimension |
|---|---|
| 30 | Backend/platform depth — distributed systems, scale, data pipelines vs. CRUD |
| 25 | Stack overlap — Java/Spring, Python/FastAPI, Kubernetes, Kafka, Postgres, Elasticsearch, AWS |
| 20 | Seniority fit — scope matching ~6 years, senior/staff-level ownership |
| 15 | Domain adjacency — fintech/payments, observability, developer tooling, AI infrastructure |
| 10 | Company quality — product company, engineering-led, not a services shop |

The prompt instructs the model to penalize JDs that name-drop technologies without describing scale or ownership, and to state that explicitly in `gaps`.

### Concurrency

`asyncio` with a semaphore of 8. Batches API is unavailable on Foundry, so this is straight concurrent request dispatch. At ~40 jobs/day this completes in well under a minute.

## Render

`render.py` writes a single self-contained `index.html` — inline CSS, no external assets, no JS framework.

Cards sorted by score descending, above a configurable threshold (default 65), with a collapsed section for everything below it. Each card shows score, title, company, location, source, posted date, the one-line verdict, match/gap chips, and a direct apply link. Header shows counts: total fetched, survivors, scored, new since yesterday.

Rendering writes to a temp file and moves it into place, so an interrupted run never leaves a half-written page.

## Error handling

Fail per-item, never per-run.

- A source that errors or times out is logged and skipped; other sources still run.
- A scoring call that fails after SDK retries leaves the job unscored; the next run picks it up.
- All writes are upserts keyed on `(source, source_id)`, so a crashed run is repaired by re-running.
- **If a fetch produces zero jobs across all sources, the existing `index.html` is left untouched.** A stale page is recoverable; an empty page at 8am reads as "no jobs today" and is not.
- A `pilot.log` file records per-stage counts and every rejection reason.

## Credentials

`.env`, gitignored, never in source:

```
PILOT_PROVIDER=azure
AZURE_ANTHROPIC_API_KEY=...
AZURE_ANTHROPIC_ENDPOINT=https://zeta-merlin-openai-eastus2.services.ai.azure.com/anthropic
AZURE_ANTHROPIC_DEPLOYMENT=claude-opus-4-7
```

**No site passwords are stored anywhere.** Instahyre is logged into once, by hand, in the dedicated Chrome profile; the session cookie lives in that profile directory and is reused. There is no credential in `.env`, no login automation, and nothing to leak. When the session expires, the source logs a "needs login" warning and skips — it never attempts to re-authenticate on its own.

Two dated action items:

- **Now — rotate the Azure key.** It was pasted in plaintext into a chat transcript during design and should be considered exposed.
- **Before 2026-09-03 — switch `PILOT_PROVIDER` to `anthropic`** and supply a personal API key. The Zeta credential stops working on the last working day, and the search will still be running.

Separately worth naming: `zeta-merlin-openai-eastus2` is employer infrastructure, and usage is logged and attributable. Using it for a job-search tool is a judgment call already made; the design simply ensures nothing breaks when access ends.

## Scheduling

`launchd` plist, daily at 08:00 local, invoking `uv run pilot run` with the project directory as its working directory. Output appended to `pilot.log`. The manual command is the primitive; cron only calls it.

## Testing

Proportionate to a personal tool:

- **`filter.py`** — unit tests per rule, plus title/location normalization edge cases (Bangalore vs Bengaluru, "SDE-2" vs "SDE 2", Secunderabad). This is where real logic bugs will live.
- **Source parsers** — one recorded JSON fixture per ATS, asserting correct field extraction. No live network in tests.
- **Browser parsers** — one saved HTML fixture per site, asserting card and JD extraction. These are the tests that will actually fail over time, and a failure means the site changed its markup, which is exactly what needs surfacing. No browser launched in tests.
- **Scorer** — one golden-JD smoke test asserting a well-formed, in-range result. Not a quality assertion.
- **Cache verification** — a one-off manual check that `cache_read_input_tokens` is non-zero on the second scoring call of a run. If it reads zero, the prefix is under 2048 tokens and the rubric block needs to grow.

No CI, no integration suite, no mocking framework.

## Open verification items

These are resolved during implementation, not now. Each has a known fallback.

1. **`AnthropicFoundry` constructor signature.** The SDK reference shows `AnthropicFoundry(api_key=..., resource=...)`; the Azure portal snippet shows `base_url=<endpoint>`. Try `base_url` first since it matches the deployed endpoint, fall back to `resource`.
2. **Prompt caching and structured outputs are marked beta on Microsoft Foundry.** They may require the `client.beta.messages` path rather than `client.messages`. If structured outputs are unavailable on this endpoint, fall back to a strict JSON instruction in the rubric plus defensive parsing.
3. **Lever and Ashby board tokens for Indian companies** are less common than Greenhouse. If the yield is low, Greenhouse alone is sufficient for a first useful shortlist.
4. **Logged-out result depth on Naukri and LinkedIn.** Both show fewer results without a session, and LinkedIn may throttle by IP. Measure actual yield on the first run. If logged-out LinkedIn returns too little to matter, drop the source rather than escalating to a logged-in session — its marginal value over the ATS pipeline is the lowest of the three regardless.
5. **Selector stability.** All three sites change markup without notice. Fixtures make breakage loud, and the non-fatal failure path keeps it from taking down a morning run.

## Success criteria

Phase 1 is done when a single `uv run pilot run` produces an `index.html` containing at least 10 roles scoring above 65 that are genuinely worth opening — and the morning cron makes that happen without being asked.

**Met.** First full run: 1,158 postings fetched, 130 scored, **45 above 65**.

## Implementation deviations

Four things changed once the design met real endpoints. Each made the system simpler or more honest, not less.

**1. Naukri is dropped entirely.** Its search API returns `{"message": "recaptcha required", "statusCode": 406}` and its HTML is client-side rendered. A real browser would likely acquire a reCAPTCHA token, but that is defeating an access control rather than reading a public page — a different category from what was agreed, and simultaneously the most detectable path. Excluded deliberately. The coverage loss is small: logged-out LinkedIn already yields ~16 usable postings per run over the same market.

**2. LinkedIn needs no browser.** The logged-out guest endpoint (`/jobs-guest/jobs/api/seeMoreJobPostings/search`) and the individual `/jobs/view/{id}` pages both return full HTML over a plain HTTP GET. So LinkedIn is an `httpx` client, not a Playwright source. Strictly better: no window opens during the 8am run, it works headless in cron, it is faster, and the account-risk profile is unchanged because it was always logged out.

**3. Instahyre needs no login.** Its HTML is behind a Cloudflare challenge, but `/api/v1/job_search` serves clean JSON unauthenticated. This removes the only planned logged-in session, so **no source now touches any account of mine and no site password exists anywhere.** Two caveats: the API exposes no full job description (only title, employer blurb, and a skills keyword list, which the scorer is told to treat as a summary and flag in gaps), and no posting date, so Instahyre rows bypass the 21-day freshness rule.

**4. No source uses a browser, so `PageBudget` and the two-pass card filter carry less weight than designed.** The harness in `sources/browser.py` is kept — `scripts/capture.py` uses it for fixture capture, and Phase 3 auto-apply will need it. LinkedIn still applies the filter to cards before fetching JD pages, which is where the page-load saving actually mattered.

Two filter bugs the first real run exposed, both now covered by tests:

- The seniority regex knew `SDE-2/3` and `SWE II/III` but not `SDE II`, `Engineer 3`, or `Software Development Engineer III`, silently rejecting genuinely senior roles. The rule was inverted: it now requires an *engineering* title and rejects explicit junior/management markers, letting the LLM judge level from the JD body, where years are actually stated. A year-range check (`(2-4 years)` → reject, `(7 to 11 years)` → keep) handles titles that advertise their band.
- The services blocklist missed Wissen, NeoSOFT, Mobile Programming, Kickdrum, Resultant, and several others that appeared in live Instahyre data.

Verified against the live Azure endpoint: `AnthropicFoundry(api_key=..., base_url=...)` works (both `base_url` and `resource` are accepted); structured outputs are accepted with no fallback needed; and prompt caching engages — 4,123 tokens written once, then read on every subsequent call with only ~82 fresh tokens per job.
