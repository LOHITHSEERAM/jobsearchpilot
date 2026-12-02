# JobSearchPilot Phase 3 — Auto Form Filling

**Status:** Designed.
**Date:** 2026-07-27
**Phase 1:** Implemented and merged. See `2026-07-25-jobsearchpilot-phase1-design.md`.
**Phase 2:** Implemented and merged. See `2026-07-26-jobsearchpilot-phase2-design.md`.

## Context

Phase 1 discovers and ranks. Phase 2 records a decision on each role and tracks it to an
outcome. What remains is the part that actually costs time every evening: retyping the
same name, email, phone, notice period, and LinkedIn URL into one more employer's form.

Phase 3 fills those forms and stops at the Submit button.

The original Phase 1 brief included tailored resumes and cover letters per role. Those
are **explicitly descoped**. No language model participates in the apply path at all.
Every value typed into an employer's form is one written by hand in a config file.

## Scope

- Fill the mechanical fields of an ATS application form for an approved role.
- Upload the resume file.
- Report what was left blank so the answer bank can grow.
- Record the submission back into `decisions` so the nudge clock starts.

## Non-goals

- **Nothing is ever submitted by the tool.** No `click()` on a submit control exists in
  the codebase. See "The submit line".
- **No generated prose.** No tailored resume, no cover letter, no LLM call.
- **No login anywhere.** LinkedIn and Instahyre are out of reach and stay out of reach.
- **No new database table.** Submission is recorded through `decisions.set_status`.
- **No UI trigger.** `pilot serve` never launches a browser.

## Coverage, stated plainly

Application forms are reachable only for roles sourced from an ATS board. LinkedIn and
Instahyre put their apply buttons behind a sign-in wall — a logged-out fetch of a
LinkedIn posting returns 143 occurrences of `sign-in-modal`, zero apply URLs, and zero
offsite ATS links.

As of 2026-07-27:

| Queue | Total | Fillable | Blocked |
|---|---|---|---|
| Approved | 6 | 2 (Greenhouse) | 4 (LinkedIn) |
| Review, undecided ≥65 | 63 | 10 (9 Greenhouse, 1 Ashby) | 53 (29 LinkedIn, 24 Instahyre) |

Wise, eBay, Warner Bros. Discovery, and hackajob were each probed for a public
Greenhouse, Lever, or Ashby board under every obvious token. None exists; they run
Workday or in-house systems. **The gap is not fixable in code.**

The lever that moves this number is `companies.yaml`, currently 29 boards
(13 Greenhouse, 11 Lever, 5 Ashby). Every board added makes its roles both discoverable
and fillable. `scripts/probe_boards.py` already exists for finding them. This is the
recommended follow-up to Phase 3 and is not itself part of Phase 3.

Cards from LinkedIn and Instahyre show no apply affordance. The UI does not promise
something it cannot do.

## Architecture

Phase 3 adds a sixth command and three modules. Nothing in Phases 1 or 2 changes shape.

```
pilot apply ──▶ apply.py ──▶ profile.py ──▶ profile.yaml
                   │
                   ├──▶ forms.py  (pure: fields + profile -> plan)
                   │
                   ├──▶ browser.py (existing Playwright harness)
                   │
                   └──▶ decisions.set_status(job_id, "applied")
```

| File | Change | Responsibility |
|---|---|---|
| `pilot/profile.py` | new | Load and validate `profile.yaml`; resolve the resume path |
| `pilot/forms.py` | new | Pure. Extracted fields + profile → fill plan and unanswered list |
| `pilot/apply.py` | new | Playwright driver, DOM extraction, the run loop |
| `pilot/cli.py` | modify | `apply` command, `--dry-run` flag |
| `profile.example.yaml` | new | Committed template |
| `.gitignore` | modify | `profile.yaml` |

`forms.py` performs no I/O, touches no browser, and imports nothing from Playwright.
That boundary is the whole testing strategy: the decisions worth getting right are
decisions about *what to type*, and those become a pure function.

`apply.py` owns everything unpredictable — a live page, a real network, a human at a
terminal — and is kept as thin as that allows.

## Why a browser at all

Greenhouse publishes a complete application schema at
`boards-api.greenhouse.io/v1/boards/{token}/jobs/{id}?questions=true`, giving every field
name, type, required flag, and select option without a browser.

That is not enough, for two reasons. Submitting to Greenhouse's API requires the
employer's own key, which is not public. And Ashby renders its form entirely in
JavaScript — `jobs.ashbyhq.com/{token}/{id}/application` returns HTTP 200 with zero
`<form>` elements to any HTTP client.

So the browser is the only mechanism that covers all three boards, and DOM extraction is
the only field source that works uniformly. The Greenhouse schema is still used, once, as
a **recorded test fixture** — it is the most faithful description of a real form
available without a network call.

### Apply URLs

Verified against real stored jobs on 2026-07-27:

| Source | Apply URL | Form |
|---|---|---|
| `greenhouse` | `job.url` unchanged | Inline on the job page, server-rendered |
| `lever` | `job.url` + `/apply` | Server-rendered |
| `ashby` | `job.url` + `/application` | Rendered client-side by JavaScript |

`APPLYABLE = ("greenhouse", "lever", "ashby")`. Any other source is skipped with a
one-line reason.

## Configuration

`profile.yaml`, gitignored, holding real personal data. `profile.example.yaml` is the
committed template.

```yaml
resume: ~/Documents/Sai_Lohith_Seeram_Resume.pdf
fields:
  first_name: Sai Lohith
  last_name: Seeram
  email: seeramsail@gmail.com
  phone: "+91 9XXXXXXXXX"
answers:
  - match: linkedin
    value: https://www.linkedin.com/in/seeramsail
  - match: notice period|when can you (start|join)|availability
    value: Serving notice, available from 3 September 2026
  - match: (currently|presently|previously) .*(employee|worked at)
    value: "No"
  - match: (visa|work authorisation|authorized to work|sponsorship)
    value: Indian citizen, no sponsorship required
  - match: (willing to )?relocat
    value: "Yes"
```

`profile.load()` raises with a readable message when `resume` is missing from the file,
when the file it names does not exist on disk, or when any `answers` entry lacks `match`
or `value`. It expands `~`. **Validation happens before any browser opens** — discovering
a bad resume path three forms into a run is a waste of a session.

## Field matching

Employer question identifiers are board-specific noise: the Tekion form's compensation
question is named `question_31156112003`. Nothing portable can be built on names. The
**visible label** is what carries meaning, so matching is a case-insensitive regex
search against the label.

Each extracted field resolves in strict order, first hit wins:

1. **`NEVER`** — refused outright, always left blank. Not overridable from config.
2. **`IDENTITY`** — built-in anchored patterns mapping a label to a `fields:` key.
3. **`answers`** — the user's rules, in file order.
4. Otherwise **unanswered**.

`IDENTITY` runs before user rules because its patterns are precise and cover exactly the
keys in `fields:`. Overriding the phone number means editing `fields.phone`, not writing
a regex. This keeps the mental model to one rule: *user regexes answer employer
questions; `fields` answers who you are.*

| Pattern | Key |
|---|---|
| `first ?name`, `given name` | `first_name` |
| `last ?name`, `surname`, `family name` | `last_name` |
| `^(full )?name$` | `first_name` + `" "` + `last_name` |
| `e-?mail` | `email` |
| `phone`, `mobile`, `contact number` | `phone` |
| `resume`, `\bcv\b` (file input only) | `resume` |

A `select` or `radio` field is only filled when the resolved value matches one of the
control's actual options, compared case-insensitively and ignoring surrounding
whitespace. A value with no matching option is reported as unanswered with the reason
`no matching option`, never coerced. `"No"` against a `Yes`/`No` control fills; `"No"`
against `Yes`/`No`/`Prefer not to say` fills; `"Indian citizen…"` against a `Yes`/`No`
control does not.

Cover-letter file and textarea inputs are always skipped — descoped, and blank is the
honest state.

**Checkboxes are never ticked**, in any circumstance. On these forms a checkbox is
almost always a consent or certification, which `NEVER` already refuses; the remainder
are too few and too varied to guess at. They are extracted and reported as unanswered so
you can see them, and left alone.

## The refusal list

`NEVER` is a hardcoded pattern set that is never auto-filled, whatever the config says:

| Category | Why |
|---|---|
| `compensation`, `salary`, `ctc`, `expected pay`, `current pay` | Irreversible and directly costly. The approved Tekion role asks for target base and bonus as a **required free-text field**. |
| `agree`, `consent`, `privacy policy`, `terms`, `i certify`, `i acknowledge` | A legal affirmation made under your name. A robot ticking it is the wrong actor. |
| `gender`, `race`, `ethnicit`, `veteran`, `disability`, `sexual orientation`, `pronoun` | Voluntary demographic questions. Greenhouse returns these separately as `demographic_questions`; they are yours to answer or decline. |

These appear in the terminal report under **refused**, distinct from **unanswered**, so
the two reasons for a blank field never look alike.

## The submit line

The tool fills. You submit.

This is not a caution to be relaxed later once the code is trusted. It follows from the
shape of the problem: an application cannot be recalled, it lands in a real employer's
ATS under a real name, and the forms carry required free-text questions whose answers are
worth money. A selector bug that puts a phone number in the compensation field is a
permanent artifact.

Concretely: **no `click()` on any submit control exists in the codebase.** The browser is
left open on the filled form. Nothing distinguishes "the tool decided not to submit" from
"the tool cannot submit", because they are the same thing.

Submission is therefore not detected — it is **reported by you**, at the prompt, and that
is the only signal that moves a job to `applied`.

## The run loop

```
uv run pilot apply [--dry-run]

  load and validate profile.yaml, resolve the resume file      (no browser yet)
  select approved jobs whose source is in APPLYABLE, best score first
  open one visible Chrome, persistent profile "apply"

  for each job:
      navigate to the derived apply URL
      extract every form control with its label
      plan = forms.plan(fields, profile)
      fill the plan, upload the resume            (skipped under --dry-run)
      print:  Tekion — Senior Software Engineer, AI Platform
              filled 7 · refused 1 · unanswered 2
                refused    What is your target base and bonus compensation…
                unanswered Are you related to, or in a relationship with…
      prompt: [s]ubmitted  [k]skip  [q]uit

  's' -> decisions.set_status(job_id, "applied")     stamps applied_at, nudge in 7 days
  'k' -> leave approved, move on
  'q' -> close the browser and exit
```

One browser context is reused across all jobs, via the existing
`browser.context(profile="apply")`, so a session survives the run and Chrome starts once.

`--dry-run` extracts and reports without typing anything into the page, and **still
prompts**, so a run can be stepped through job by job — but `s` records nothing under
`--dry-run`, since nothing was filled and nothing could have been submitted. It exists because
the DOM-reading JavaScript is the one component with no automated test, and because the
first run of this against a real employer is not the moment to discover a mis-mapped
field.

Blocking on `input()` while a browser window is open is safe: Chromium is a separate
process and the page stays fully interactive while Python waits.

`decisions.by_status(conn, ("approved",))` already orders by `next_action_at IS NULL`
then `next_action_at` then score descending. Approved rows carry no `next_action_at`, so
this is score order. No new query is needed.

## DOM extraction

One JavaScript snippet, evaluated once per page, returning a list of:

```
{name, kind, label, options, required}
```

`kind` is one of `text`, `textarea`, `select`, `radio`, `checkbox`, `file`. `checkbox` is
extracted for reporting only and is never filled.

Label resolution, first hit wins: `<label for=id>`, then a wrapping `<label>`, then
`aria-label`, then `aria-labelledby`, then the nearest preceding `<legend>` or heading,
then the `name` attribute as a last resort. Hidden controls and controls with no label
are dropped.

Filling is by `kind`: `fill()` for text and textarea, `select_option()` for select,
`check()` on the option whose label matches for radio, `set_input_files()` for file.

This is the untested seam, and it is deliberately the only one.

## Errors

| Condition | Behaviour |
|---|---|
| `profile.yaml` missing | Exit with a message pointing at `profile.example.yaml` |
| Resume file missing on disk | Exit before opening a browser, naming the path |
| No approved ATS jobs | Print why, including the count blocked by source, exit 0 |
| Page fails to load, or no form found | Report, leave the job approved, continue to the next |
| A single field fails to fill | Report it as unanswered, keep filling the rest |
| Playwright not installed | Message naming `uv run playwright install chromium` |

No failure in one job aborts the run, and no failure changes a job's status. A job only
leaves `approved` when you say it did.

## Testing

No network, no browser, no sockets. The suite stays fully offline.

| File | Covers |
|---|---|
| `tests/test_profile.py` | Loads fields and answers; `~` expansion; missing `resume` key; resume path absent on disk; malformed `answers` entry |
| `tests/test_forms.py` | Identity mapping by label; full-name join; user rules in file order; identity beating a user rule; option validation for select and radio; unmatched option reported not coerced; every `NEVER` category refused even when a user rule matches it; cover letter skipped; unanswered list; file input mapped to the resume |
| `tests/test_apply.py` | Apply URL derivation for all three sources; non-ATS sources excluded; the loop against a fake page object recording calls; `s` sets `applied`; `k` and `q` leave status untouched; `--dry-run` performs no fill; a job that throws does not abort the run |
| `tests/test_cli.py` | Extended: `apply` is a valid command and reaches the driver |

`tests/fixtures/greenhouse_questions.json` is the real question schema for Tekion's
Senior Software Engineer, AI Platform role, fetched from the public Greenhouse API on
2026-07-27. It has 13 fields including a required file input, a required free-text
compensation question, and two `Yes`/`No` selects — the exact shapes the planner must get
right.

The fake page object in `test_apply.py` records `goto`, `fill`, `select_option`,
`set_input_files`, and `check` calls and asserts on them. Playwright is never imported.

## Success criteria

- `pilot apply` fills both approved Tekion forms and leaves each open at Submit.
- The compensation field is blank on arrival and listed as refused.
- The resume file is attached.
- Answering `s` marks the job applied, stamps the date, and sets a nudge seven days out.
- Answering `k` leaves the job approved and it reappears on the next run.
- A LinkedIn-sourced approval is reported as unreachable, not silently dropped.
- `--dry-run` types nothing into a real employer's form.
- The suite passes offline, with no browser and no network.

## Follow-ups, not in this phase

- **Grow `companies.yaml`.** The single highest-value change available; 29 boards is the
  binding constraint on both discovery and fill coverage.
- Tailored resume and cover letter per role, the original Phase 1 stretch goal.
- `Fi Money` appears twice in `companies.yaml`. Harmless, deduplicated downstream, worth
  a one-line fix whenever that file is next touched.

## Addendum, 2026-11-27: submission enabled

At Sai's explicit request ("develop such and apply without my intervention"),
the submit line above was reversed. The reasons it gave still hold, so they
became guards instead of a prohibition: submission needs both
`policy.submit: true` in applicant.yaml and `pilot apply --submit`; only a
complete form whose every value read back exactly is submitted; the attempt is
recorded before the click and never retried; captchas are never solved;
compensation, consent and demographic questions are answered only from values
Sai supplied (he supplied them on 2026-11-27). Dry runs block every non-read
request at the network layer. `pilot/profile.py` was already taken by the
scoring profile, so the applicant facts live in `pilot/applicant.py` /
`applicant.yaml`. See README "Applying".
