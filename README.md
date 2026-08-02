# JobSearchPilot

Daily ranked shortlist of senior backend roles at Indian product companies,
scored against my profile by Claude.

## Setup

    uv sync
    cp .env.example .env          # fill in AZURE_ANTHROPIC_API_KEY
    uv run pilot run
    uv run pilot serve

## Commands

    uv run pilot serve            # review and track at localhost:8765 — the daily driver
    uv run pilot run              # fetch, score, render, notify — what cron calls
    uv run pilot fetch            # pull from all sources into pilot.db
    uv run pilot fetch --no-sites # ats boards only, skip linkedin/instahyre
    uv run pilot filter           # inspect the funnel, writes nothing
    uv run pilot score            # score everything unscored that passes the filter
    uv run pilot render           # rewrite the static index.html from existing scores

## Tailored resumes

    uv run pilot resume            # one .typ + .pdf per approved role
    uv run pilot resume --job 412  # just that job

Reads `PILOT_RESUME` (default `~/Sai_Lohith_Seeram_Resume.typ`), parses it, and writes
`resumes/<company>-<title>.typ` alongside a compiled PDF. Your master file is the single
source of truth and is never modified — keep editing it normally.

Per role the model may reorder projects within a job, reorder bullets within a project,
drop up to six irrelevant bullets, put the most relevant skill group first, rewrite the
summary, and subtly rephrase individual bullets. **Jobs are never reordered** and a
bullet never moves between employers.

### What stops it from lying

"Subtle" is not left to the prompt. Every proposed rephrase must pass four checks or the
original wording is restored:

- every `*emphasised*` span survives character for character, so a metric cannot be edited
- the set of numbers in the bullet is unchanged
- at least 60% token overlap, and length within 0.7x to 1.35x
- no technology name appears that was not already in that same bullet

The summary is checked for invented figures and invented proper nouns against the whole
resume. Plurals and hyphenated compounds of known terms are allowed, so `SLO` passes when
you wrote `SLOs`, and `Kubernetes-based` passes because `Kubernetes` is yours.

Each run prints every accepted edit as a `-`/`+` pair and every rejection with its reason.
**Read them.** The guards protect numbers, emphasis, and named technologies; they cannot
catch an ordinary word added to a list, such as turning "reasoning loops, and tool
execution" into "reasoning loops, tool execution, and grounding". That is a real claim
about what you built, and only you can confirm it.

## Review and track

`pilot serve` is the interactive surface. It binds `127.0.0.1` only, renders live from
SQLite, and persists every click immediately.

    j  k     move between cards
    a        approve
    s        skip
    o        open the posting in a new tab
    space    expand the stored job description

### Views

The nav bar at the top filters the page. With 188 tracked cards, scrolling is not a
navigation strategy.

| URL | Shows |
|---|---|
| `/` | Pipeline first, then the review queue, then below-threshold |
| `/?view=approved` | Approved but not yet applied |
| `/?view=applied` | Applied, interviewing, offer |
| `/?view=review` | Just the undecided queue |
| `/?view=skipped` | Skipped and closed |
| `/?view=below` | Below the score threshold |

An unrecognised `view` falls back to everything. The static `index.html` uses anchor
links instead, since query filtering needs the server.

Statuses are `approved`, `applied`, `interviewing`, `offer`, `skipped`, and `closed`.
A job with no decision row is new, which is why nothing needed backfilling. Approve and
skip clear the review queue; everything else is set from the dropdown on the card, and
the note field next to it saves on blur.

Marking a job `applied` stamps the date and sets the next action seven days out. When
that date arrives the card carries a nudge badge and the 8am notification counts it.

Skipped and closed jobs never reappear, and they stop being re-scored when the employer
edits the posting. Decisions survive re-scoring: a company fixing a typo cannot erase
that an application went in.

`index.html` is still written by cron so there is something to read without a server
running. It shows the same three sections with the controls omitted.

### The feedback loop

Your twenty most recent approve and skip calls are appended to the scorer's cached
system prefix as evidence of taste, so ranking adapts over the search. Two caveats worth
knowing:

- The prefix changes on any day your decisions changed, so that day pays one cache write
  before the rest of the day's jobs read from cache.
- Twenty skips is enough for the model to turn a mood into a rule. `pilot score` prints
  exactly what it is sending, and `PILOT_FEEDBACK=0` turns the block off entirely.

There is no authentication. The server rejects non-JSON posts and foreign `Origin`
headers, which stops a stray browser tab from scrambling the tracker, but it is not a
boundary against anything with shell access to this machine.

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
- `PILOT_MIN_SCORE` — threshold for the review queue. Default 65.
- `PILOT_PORT` — port for `pilot serve`. Default 8765, or `--port`.
- `PILOT_FEEDBACK` — `0` to stop feeding decisions back into scoring.
- `PILOT_RESUME` — path to the master `.typ`. Default `~/Sai_Lohith_Seeram_Resume.typ`.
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

### The years ceiling

The profile states seven years, and the rubric applies a hard ceiling based on the
minimum a job description asks for. It overrides every other dimension, so a perfect
stack match cannot climb past it:

| JD asks | Effect |
|---|---|
| 8 years or fewer | No penalty, not even mentioned as a gap. Normal Indian-market inflation. |
| 9 to 10 years | Score capped at 75 |
| 11 or more years | Score capped at 55, which is below the default threshold |
| Nothing stated | No ceiling; seniority judged from the described scope |

Changing this means editing the `YEARS OF EXPERIENCE` block in `pilot/scorer.py` and
re-scoring: `DELETE FROM scores` then `uv run pilot score`. Decisions survive that,
so nothing you have already triaged comes back.

## Before 3 September 2026

`AZURE_ANTHROPIC_*` points at Zeta infrastructure and stops working on my last day.
Set `PILOT_PROVIDER=anthropic`, supply `ANTHROPIC_API_KEY`, and everything else keeps
working — the provider is chosen at runtime in `scorer.build_client()`.

The Azure key was pasted into a chat transcript during design. Rotate it.

## Schedule

    cp scripts/com.seeram.jobsearchpilot.plist ~/Library/LaunchAgents/
    launchctl load ~/Library/LaunchAgents/com.seeram.jobsearchpilot.plist

Runs `pilot run` daily at 08:00, logging to `pilot.log`. Nothing opens a window —
every source is an HTTP client. It finishes with a macOS notification summarising what
is waiting, and stays silent when there is nothing to review and nothing due.

## Tests

    uv run pytest

204 tests. No network, no browser, no sockets. Source parsers run against recorded
fixtures in `tests/fixtures/`; when a site changes its response shape, those tests fail
loudly. The server is tested by driving its handler directly.

`pilot/sources/browser.py` and `scripts/capture.py` are a Playwright harness kept for
capturing fixtures and for Phase 3 (auto-apply to ATS forms). No source uses a browser
today.
