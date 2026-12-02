# JobSearchPilot

Daily ranked shortlist of senior backend roles at Indian product companies,
scored by Claude against one candidate's resume and preferences. Everything about
the candidate lives in files git never sees, so anyone can run it for themselves.

## Setup

Needs [uv](https://docs.astral.sh/uv/), [Typst](https://typst.app) (it builds the
resume PDFs) and Google Chrome (the Naukri and Instahyre sources and form filling
drive it).

    uv sync
    cp .env.example .env                       # ANTHROPIC_API_KEY and PILOT_RESUME
    cp applicant.example.yaml applicant.yaml   # you: facts, cities, years, searches, preferences
    uv run pilot applicant                     # checks it; personal values are never printed
    uv run pilot run                           # fetch, gate, score, render
    uv run pilot serve                         # review and track at localhost:8765

Until those files are in place, `pilot` stops and lists what is missing.

### Your files

None of these is committed. Together they are the whole candidate:

| File | What it decides |
|---|---|
| `.env` | the API key, and `PILOT_RESUME`: where your master resume is |
| master resume (`.typ`) | the scorer's picture of you, every tailored resume, the PDF checks. Start from `resume.example.typ`, keep your copy **outside** the repo, and name it `First_Last_Resume.typ`: recruiters see that name on every PDF |
| `applicant.yaml` | the facts typed into forms, and the search: `location.accepted_cities` (the location filter and the LinkedIn, Naukri, Amazon and Microsoft searches), `work.total_years` (over-spec cap, seniority floor, the scorer's years ceiling), `search.keywords` (the titles searched on LinkedIn and Naukri), `preferences` (what the scorer ranks for), `compensation.current_lpa` (pay floor), `policy` (auto-apply) |
| `scoring-examples.md` | optional worked examples that calibrate the 0-100 scale. `scoring-examples.example.md` shows the format, but its scores fit a Java backend engineer with seven years: rewrite them for yourself, or go without |

What everyone shares: `companies.yaml`, the scoring rubric, and the title and
services-company filters in `pilot/filter.py`. Those filters pass senior backend
and platform engineering roles at product companies; frontend, mobile, QA,
DevOps/SRE, junior and manager titles are dropped.

Automating Naukri and Instahyre is against their terms, and `pilot login` signs
the pilot in with **your** accounts. Leave them out with `pilot fetch --no-sites`,
or by never running `pilot login`.

## Commands

    uv run pilot serve            # review and track at localhost:8765 — the daily driver
    uv run pilot run              # fetch, gate, score, render, notify — what cron calls
    uv run pilot fetch            # pull from all sources into pilot.db
    uv run pilot fetch --no-sites # ats boards only, skip linkedin/instahyre/naukri
    uv run pilot login            # log the pilot's own Chrome in to Naukri and Instahyre
    uv run pilot filter           # inspect the funnel, writes nothing
    uv run pilot gate             # eligibility: can this application even be submitted?
    uv run pilot score            # score everything unscored that passes the filter
    uv run pilot render           # rewrite the static index.html from existing scores

## Sources

`companies.yaml` holds 253 job boards, each token verified against its live API.

| ATS | boards | token format | notes |
|-----|--------|--------------|-------|
| greenhouse | 98 | `razorpaysoftwareprivatelimited` | the only board that exposes the real application form |
| ashby | 71 | `sarvam` | |
| workday | 48 | `nvidia.wd5/NVIDIAExternalCareerSite` | ~64.6% of Indian tech postings, across 242 tenants |
| lever | 36 | `meesho` | |

All four are public JSON APIs needing no auth, no browser and no MCP server. The
pod number in a Workday token (`wd1`, `wd5`, `wd504`…) cannot be derived from the
tenant — read it out of the real careers URL.

A full Workday pass is slow on purpose. Workday throttles per source IP across
**all** tenants, so `pilot` paces requests and backs off patiently on 429 rather
than hammering. Expect a full `fetch` to take tens of minutes; it is a cron job,
not an interactive command. Override the default search term per board with a
`search:` key in `companies.yaml` — without one, a 2,700-posting board shows you
its first 100 postings, which at a bank or a retailer are mostly not engineering.

## The eligibility gate

`pilot gate` decides whether an application can be submitted at all, **before**
any model is called or any resume is generated.

The knockout question is the only documented automatic rejection in the modern
stack: it fires on a form answer at submission and never reads the resume.
Meanwhile 90.7% of US engineering forms ask about sponsorship while 88.1% of the
posting *text* says nothing about it — you cannot tell from the job description.

Measured on 120 real postings: **27 were hard-no**, including every Turing and
HackerRank US role, and Razorpay listings that quietly require a Malaysian work
permit. Each verdict is one of:

- `answerable` — the form was read and carries no wall, or the role is in India
- `hard_no` — never scored, never tailored
- `unknown` — Lever and Ashby expose no form, so it says so instead of guessing

Cheap local rules run first, so a posting the title or location filter already
rejected never costs an HTTP request.

## Tailored resumes

    uv run pilot resume            # one .typ + .pdf per approved role
    uv run pilot resume --job 412  # just that job

Reads `PILOT_RESUME`, parses it, and writes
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
| Instahyre | Public JSON API | No login; full JD from the public posting API |
| Naukri | The pilot's logged-in Chrome window | Search, recommendations, full JD; Quick-apply jobs only |

Naukri's API refuses plain HTTP clients (`recaptcha required`, Akamai 403 for headless
Chrome), so the Naukri source drives Naukri's own pages in the pilot's Chrome profile,
logged in once with `pilot login`, and keeps the JSON those pages fetch. It never gets
past a challenge: a captcha or "Access Denied" stops it for the run. Automating
Naukri and Instahyre is against their terms; that risk was accepted on 2026-11-27
for those two and **not** for LinkedIn.

## Configuration

- `companies.yaml` — the ATS boards to poll. This file is the breadth of the funnel;
  edit it freely. Regenerate candidates with `uv run python scripts/probe_boards.py`.
- `PILOT_MIN_SCORE` — threshold for the review queue. Default 65.
- `PILOT_PORT` — port for `pilot serve`. Default 8765, or `--port`.
- `PILOT_FEEDBACK` — `0` to stop feeding decisions back into scoring.
- `PILOT_RESUME` — path to the master `.typ`. Required: there is no default.
- `PILOT_PROVIDER` — `anthropic` (the default) or `azure`.
- `PILOT_MAX_YEARS` — overrides the over-spec cap, otherwise `work.total_years` + 1.
- Filter rules live in `pilot/filter.py`: the service-company blocklist and the
  seniority and function regexes. The cities and the years thresholds come from
  `applicant.yaml`. So does the pay rule: a posting whose stated rupee pay tops out
  below `compensation.current_lpa` is dropped (one that hides its pay passes).

## How ranking works

The scorer sends the candidate profile (projected from the master resume, with
`preferences` from applicant.yaml), the weighted rubric in `pilot/scorer.py`, and
the worked examples in `scoring-examples.md` as a single cached system prefix. Every job that day reuses that prefix at cache-read rates
(~4,100 tokens cached, ~80 fresh tokens per job). The model returns a 0-100 score, a
one-line verdict, and match/gap phrases via structured outputs.

The prefix must stay above the model's cache minimum (2048 tokens on Claude Opus
4.7, 512 on Sonnet 5.5) or caching silently stops. The resume and rubric alone clear
Sonnet's; on Opus, worked examples are what carry it past 2048.

### The years ceiling

The rubric states the candidate's years (`work.total_years`) and applies a hard
ceiling based on the minimum a job description asks for. It overrides every other
dimension, so a perfect stack match cannot climb past it. With seven years on file:

| JD asks | Effect |
|---|---|
| 8 years or fewer | No penalty, not even mentioned as a gap. Normal Indian-market inflation. |
| 9 to 10 years | Score capped at 75 |
| 11 or more years | Score capped at 55, which is below the default threshold |
| Nothing stated | No ceiling; seniority judged from the described scope |

Changing this means editing the `YEARS OF EXPERIENCE` block in `pilot/scorer.py` and
re-scoring: `DELETE FROM scores` then `uv run pilot score`. Decisions survive that,
so nothing you have already triaged comes back.

## Schedule

    sed "s#__REPO__#$PWD#g" scripts/jobsearchpilot.plist > ~/Library/LaunchAgents/local.jobsearchpilot.plist
    launchctl load ~/Library/LaunchAgents/local.jobsearchpilot.plist

Runs `scripts/daily.sh` (`pilot run`, then `pilot apply --submit`) daily at 09:00,
logging to `pilot.log`. It finishes with a macOS notification summarising what
is waiting, and stays silent when there is nothing to review and nothing due.

## Tests

    uv run pytest

672 tests. No network, no browser, no sockets. Every test runs as the made-up candidate in `tests/fixtures/` (see `tests/conftest.py`), never your own files. Source parsers run against recorded
fixtures in `tests/fixtures/`; when a site changes its response shape, those tests fail
loudly. The server is tested by driving its handler directly.

`pilot/sources/browser.py` and `scripts/capture.py` are a Playwright harness kept for
capturing fixtures and for Phase 3 (auto-apply to ATS forms). No source uses a browser
today.

## Applying

`pilot apply` fills real application forms on **Greenhouse, Lever and Ashby** (and
LinkedIn listings whose employer also posts the same role on one of those boards),
and applies on **Naukri and Instahyre** with one click on the portal's own button,
in the pilot's logged-in Chrome (`pilot/portals.py`). Workday needs an account per
employer and is left to the browser extension below.

**LinkedIn is never automated**: it is where referrals and recruiters reach you, and
it bans automation. Strong LinkedIn-only matches are listed on the report page
under "Apply yourself on LinkedIn", with your usual answers ready to paste.

Portal applications send the resume and profile stored on the portal. They are
recorded before the click and never repeated; a job applied to by hand, a job
marked "Not interested" on Instahyre, or a button that leaves for the company's site
is recorded and skipped. A recruiter questionnaire that opens instead of a
confirmation is parked as not sent. At most `policy.portal_daily_limit` (default 15)
per portal per day, 20-60 seconds apart. If a portal logs the pilot out, the run
notifies you: run `uv run pilot login`.

```
uv run pilot applicant              # check applicant.yaml (values are never printed)
uv run pilot apply                  # DRY RUN: fill every eligible form, submit nothing
uv run pilot apply --job 7751       # one job
uv run pilot apply --submit         # LIVE: needs policy.submit: true in applicant.yaml too
```

- **Facts** come only from `applicant.yaml` (gitignored; template in
  `applicant.example.yaml`). A required question with no fact behind it parks the
  application instead of being guessed. Choice questions are only ever set to one
  of the form's own options.
- **Who gets an application** (`policy` in applicant.yaml): score ≥ `min_score`,
  passes the eligibility gate and the posting filters, in an accepted city or
  remote, still listed on the employer's board, one role per company per
  `per_company_days`, at most `daily_cap` submissions a day.
- **Dry runs are physically safe**: every non-read request is blocked at the
  network layer, so nothing can be submitted or uploaded. Each run leaves the
  exact plan and a screenshot in `applications/<job id>/` and the `applications`
  table.
- **Live runs** submit only a form that is complete and whose every filled value
  read back exactly. The attempt is recorded *before* Submit is clicked and is
  never retried, so a crash cannot produce a duplicate application. Outcomes are
  read from the page: confirmation, Greenhouse's emailed security code, a
  captcha (never solved, always parked) or a spam rejection.
- **Greenhouse security codes**: Greenhouse emails an 8-character code to
  automated submissions and holds the application until it is entered (6 of 6
  on the first live run). The pilot reads it through Google's **Gmail MCP
  connector** (`https://gmailmcp.googleapis.com/mcp/v1`, read-only scope, only
  search/read tools callable) - set it up once with the steps at the top of
  `pilot/gmail.py`, then `uv run pilot gmail`. IMAP with an app password
  (`PILOT_IMAP_USER` / `PILOT_IMAP_PASSWORD`) also works. With no reader, an
  unattended run fills Greenhouse forms but does not submit them, and
  `pilot apply --submit --attended` waits for you to type the code. A held
  application was never sent, so it is retried on the next run.
- **Daily**: `scripts/daily.sh` (fetch, gate, score, then `apply --submit`) runs
  at 9:00 via the launchd agent installed under Schedule; output in `pilot.log`.
  Stop it with `launchctl bootout gui/$(id -u)/local.jobsearchpilot`.
- **Written answers** ("Why do you want to join?") are written from the resume
  by the model and must pass the tailoring anti-fabrication checks; otherwise
  the application is parked.

### Browser extension (assisted, like Simplify)

`extension/` is a Chrome extension that fills the form you have open, using the
same planner and facts, and leaves Submit to you. It works on Greenhouse
(including forms embedded on company sites), Lever, Ashby and, best-effort,
Workday; the toolbar button fills any other page.

1. `uv run pilot extension` prints a token (stored in `.env`), then restart `pilot serve`.
2. Chrome → `chrome://extensions` → Developer mode → **Load unpacked** → `extension/`.
3. Paste the token in the extension's Settings. A **Fill with Pilot** button appears on application forms.

The server's `/api/*` endpoints answer only requests carrying that token and
refuse any web-page origin, so other sites cannot read your details from it.
