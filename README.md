# JobSearchPilot

Daily ranked shortlist of senior backend roles at Indian product companies,
scored against my profile by Claude.

## Setup

    uv sync
    cp .env.example .env          # fill in AZURE_ANTHROPIC_API_KEY
    uv run pilot run
    open index.html

## Commands

    uv run pilot run              # fetch, score, render — what cron calls
    uv run pilot fetch            # pull from all sources into pilot.db
    uv run pilot fetch --no-sites # ats boards only, skip linkedin/instahyre
    uv run pilot filter           # inspect the funnel, writes nothing
    uv run pilot score            # score everything unscored that passes the filter
    uv run pilot render           # rewrite index.html from existing scores

## Sources

| Source | Access | Notes |
|---|---|---|
| Greenhouse, Lever, Ashby | Public JSON APIs | 29 boards from `companies.yaml`, full JD text |
| LinkedIn | Logged-out guest endpoint over HTTP | No account attached, no browser |
| Instahyre | Public JSON API | No login; listing summary only, no full JD |

Naukri is **not** a source. Its search API returns `recaptcha required`, an explicit
technical access control. Getting past it would mean defeating a CAPTCHA rather than
reading a public page, so it is deliberately excluded.

## Configuration

- `companies.yaml` — the ATS boards to poll. This file is the breadth of the funnel;
  edit it freely. Regenerate candidates with `uv run python scripts/probe_boards.py`.
- `PILOT_MIN_SCORE` — threshold for the top section of the page. Default 65.
- `PILOT_PROVIDER` — `azure` or `anthropic`.
- Filter rules live in `pilot/filter.py`. The service-company blocklist and the
  location, seniority, and function regexes are all there.

## How ranking works

`pilot/scorer.py` holds the profile, a weighted rubric, and seven worked examples in a
single cached system prefix. Every job that day reuses that prefix at cache-read rates
(~4,100 tokens cached, ~80 fresh tokens per job). The model returns a 0-100 score, a
one-line verdict, and match/gap phrases via structured outputs.

The prefix must stay above 2048 tokens or Claude Opus 4.7 silently stops caching it.
`tests/test_scorer.py` guards that; if it fails, add another worked example.

## Before 3 September 2026

`AZURE_ANTHROPIC_*` points at Zeta infrastructure and stops working on my last day.
Set `PILOT_PROVIDER=anthropic`, supply `ANTHROPIC_API_KEY`, and everything else keeps
working — the provider is chosen at runtime in `scorer.build_client()`.

The Azure key was pasted into a chat transcript during design. Rotate it.

## Schedule

    cp scripts/com.seeram.jobsearchpilot.plist ~/Library/LaunchAgents/
    launchctl load ~/Library/LaunchAgents/com.seeram.jobsearchpilot.plist

Runs `pilot run` daily at 08:00, logging to `pilot.log`. Nothing opens a window —
every source is an HTTP client.

## Tests

    uv run pytest

91 tests. No network, no browser. Source parsers run against recorded fixtures in
`tests/fixtures/`; when a site changes its response shape, those tests fail loudly.

`pilot/sources/browser.py` and `scripts/capture.py` are a Playwright harness kept for
capturing fixtures and for Phase 3 (auto-apply to ATS forms). No source uses a browser
today.
