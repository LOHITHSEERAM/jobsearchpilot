# JobSearchPilot Phase 2 — Review + Track

**Status:** Implemented. See Implementation notes at the end.
**Date:** 2026-07-26
**Phase 1:** Implemented and merged. See `2026-07-25-jobsearchpilot-phase1-design.md`.

## Context

Phase 1 discovers and ranks. A daily cron pulls postings from three ATS APIs plus
LinkedIn and Instahyre, filters them by rules, scores the survivors with Claude, and
writes a static `index.html`. As of 2026-07-26 that is 1,194 postings tracked, 163
scored, 57 above the threshold of 65.

Ranking without a decision record has a short shelf life. Every morning the same 57
cards reappear in the same order with no memory of the ones already dismissed, and
nothing tracks what happened after clicking through to apply. Phase 2 closes that loop:
record a decision on each role, carry it through to an outcome, and feed the decisions
back into scoring.

The search window is short — last working day is 3 September 2026 — so the design
optimises for daily throughput over completeness.

## Scope

- Approve or skip every new role above the threshold, from the keyboard, without
  touching the terminal.
- Track approved roles through applied, interviewing, offer, and closed.
- Surface applications that have gone quiet.
- Feed recent decisions back into the scorer so ranking adapts to demonstrated taste.
- Notify once a day when there is something to review or chase.

## Non-goals

- **No auth, no multi-user, no remote hosting.** The server binds `127.0.0.1` only.
- **No tailored resume or cover letter, no ATS form submission.** That is Phase 3.
- **No per-round interview records.** Interview stage is one status, not a table.
- **No email or calendar integration.** The nudge is a badge and a notification.
- **No editing filter rules from the UI.** `pilot/filter.py` stays the source of truth.

## Architecture

Phase 1's four commands stay as they are. Phase 2 adds a fifth, `pilot serve`, which is
the only interactive surface, and three new modules.

```
pilot serve ──▶ server.py ──▶ decisions.py ──▶ SQLite
                    │                              ▲
                    └────────▶ render.py           │
                                                   │
pilot run ──▶ fetch ──▶ score ──▶ render ──▶ notify.py
                          │
                          └── scorer.py reads recent decisions ──┘
```

| File | Change | Responsibility |
|---|---|---|
| `pilot/decisions.py` | new | Status vocabulary, transitions, all decision queries |
| `pilot/server.py` | new | Stdlib HTTP server, three routes, request guards |
| `pilot/notify.py` | new | macOS notification, no-op elsewhere |
| `pilot/render.py` | modify | Review / pipeline / below-threshold sections, actions, keyboard JS |
| `pilot/scorer.py` | modify | Recent-decision examples inside the cached prefix |
| `pilot/db.py` | modify | `decisions` table |
| `pilot/cli.py` | modify | `serve` command, notify at end of `run`, skip re-scoring dismissed jobs |

`decisions.py` owns every SQL statement touching the new table. `server.py` does no SQL
of its own; it parses requests, calls `decisions`, and asks `render` for HTML. That
boundary is what keeps the server testable without a socket.

## Data model

```sql
CREATE TABLE IF NOT EXISTS decisions (
  job_id         INTEGER PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE,
  status         TEXT NOT NULL,
  note           TEXT,
  next_action_at TEXT,
  applied_at     TEXT,
  decided_at     TEXT NOT NULL
);
```

`STATUSES = ("approved", "skipped", "applied", "interviewing", "offer", "closed")`.

**Absence of a row means `new`.** No migration and no backfill for the 1,194 existing
jobs, and the review queue is a `LEFT JOIN ... WHERE decisions.job_id IS NULL`.

`ACTIVE = ("approved", "applied", "interviewing", "offer")` is the pipeline.
`DISMISSED = ("skipped", "closed")` drops out of every view and out of re-scoring.

Two automatic behaviours, because typing dates daily is how a tracker dies:

- Moving to `applied` or beyond stamps `applied_at` if it is not already set.
- Moving to `applied` sets `next_action_at` to seven days out unless one was supplied.

**Transitions are not validated** beyond membership in `STATUSES`. A state machine that
argues with its owner about their own job hunt is worse than a mis-click that a dropdown
fixes. `set_status` is idempotent and preserves `applied_at` across later changes.

### Decisions survive re-scoring

`db.upsert_job` deletes the `scores` row when a job's `content_hash` changes, so the job
gets re-scored. It must never delete the `decisions` row: a company fixing a typo in a
JD cannot be allowed to erase the fact that an application went in. This follows from
the schema — `upsert_job` only touches `scores` — and is locked in by a test, because it
is exactly the kind of invariant that a later refactor breaks silently.

`cmd_score` additionally skips any job whose status is in `DISMISSED`. Re-scoring a role
already rejected is wasted spend.

## Server

`pilot serve` starts `http.server.HTTPServer` on `127.0.0.1`, port `PILOT_PORT`
(default `8765`), and opens a browser. Single-threaded deliberately: one user, and it
sidesteps SQLite's thread affinity entirely.

| Route | Request | Response |
|---|---|---|
| `GET /` | — | Full page rendered live from SQLite |
| `POST /decide` | `{job_id, status, note?, next_action_at?}` | `{ok: true, counts: {...}}` |
| `GET /jd/<id>` | — | `{jd_text}` for lazy expansion |

Everything else is 404.

### Guards

There is no authentication; the surface is localhost and personal. Two cheap guards
close the one real hole, which is that any page open in the browser can POST to a known
localhost port:

- `POST` requires `Content-Type: application/json`.
- `POST` rejects any `Origin` header that is not `http://localhost:<port>` or
  `http://127.0.0.1:<port>`. A missing `Origin` is allowed, since `curl` and the test
  suite send none.

Failures return 403. This is not a security boundary against a local attacker with
shell access, and does not pretend to be; it stops drive-by cross-origin writes.

### Errors

| Condition | Response |
|---|---|
| Unknown status | 400 |
| Malformed JSON, missing `job_id` | 400 |
| Unknown `job_id` | 404 |
| Unhandled exception in a handler | 500, logged to stdout, server stays up |
| Port already in use | Message naming the port, exit 1 |

JDs are fetched lazily rather than inlined: 57 cards × ~20k characters is a megabyte of
HTML before the first paint.

## Page

One page, three sections, no navigation.

1. **Review** — no decision row, score at or above the threshold, highest first.
   Approve and skip buttons.
2. **Pipeline** — status in `ACTIVE`, ordered by `next_action_at` then score. Status
   dropdown, note field, and a nudge badge when `next_action_at` is due.
3. **Below threshold** — collapsed, unchanged from Phase 1.

Header counts: `N to review · N approved · N applied · N need a nudge`.

Keyboard, because the queue is the daily bottleneck: `j` and `k` move the selection,
`a` approves, `s` skips, `o` opens the posting, `space` expands the JD. Actions `fetch`
to `/decide` and update that card in place instead of reloading, so scroll position
survives — this matters forty cards into a queue.

`render.py` keeps one card renderer shared by `serve` and the static 8am `index.html`.
The static page shows the same sections with the buttons inert, so the cron output stays
useful without a server running.

## Scorer feedback

`decisions.recent_examples(conn, limit=20)` returns the most recent `approved` and
`skipped` calls as `(status, company, title)`. `scorer.system_blocks` renders them as a
labelled block appended after the seven hand-written examples, inside the cached system
block.

Two consequences, stated plainly:

- **Cost.** The prefix changes on any day the recent-decision set changed, so that day
  pays one cache write of roughly 4,100 tokens before every subsequent job that day
  reads from cache. Negligible.
- **Drift.** Twenty skips is enough for the model to generalise a mood into a rule — six
  tired dismissals of Bengaluru roles can read as "dislikes Bengaluru". Three
  mitigations: the cap at 20 keeps any one evening from dominating, `PILOT_FEEDBACK=0`
  disables the block, and `pilot score` prints what it is sending so the influence is
  never invisible.

`request_kwargs` takes the examples as an argument rather than reading the database, so
the prompt stays a pure function of its inputs and stays testable.

The prefix must remain above 2,048 tokens or Claude Opus 4.7 silently stops caching it.
The feedback block only grows the prefix, so the existing guard test still holds.

## Notification

`notify.send(title, message)` shells out to `osascript -e 'display notification ...'`,
wrapped so that no failure can break a cron run, and a silent no-op when
`sys.platform != "darwin"`. Quotes in arguments are escaped.

`pilot run` calls it last, with a summary like `9 new · 3 at 85+ · 2 need a nudge`, and
skips it entirely when there is nothing new and nothing due.

## Testing

No network, no browser, no sockets.

| File | Covers |
|---|---|
| `tests/test_decisions.py` | Absence means new; status validation; `applied_at` stamped once; `next_action_at` default of seven days; review / pipeline / nudge queries; `recent_examples` ordering and cap; decision survives a `content_hash` change |
| `tests/test_server.py` | Handler driven directly against a fake request, no socket: `GET /` returns HTML; `POST /decide` persists and returns counts; bad status 400; unknown job 404; foreign `Origin` 403; missing `Origin` allowed; `GET /jd/<id>`; unknown route 404 |
| `tests/test_render.py` | Extended: the three sections, nudge badge, action buttons, inert buttons on the static page |
| `tests/test_scorer.py` | Extended: feedback block present in the cached prefix; absent when there are no decisions; prefix stays above 2,048 tokens |
| `tests/test_notify.py` | Command construction and quote escaping; no-op off darwin; failure does not raise |
| `tests/test_cli.py` | Extended: `cmd_score` skips dismissed jobs; `run` notifies |

## Success criteria

- A full day's above-threshold queue can be triaged from the keyboard in one sitting.
- A skipped role never appears in Review again.
- An application marked applied seven days ago carries a nudge badge.
- A decision survives an upstream JD edit and the re-score that follows it.
- `pilot run` under cron still completes without a browser or a window.
- The whole suite passes offline.

## Implementation notes

Built as designed, 153 tests. Three things worth recording.

**One bug that tests alone would not have caught.** The card-decide script checked
`card.closest('#review')` to decide whether to remove a card or update its status label,
but no element carried that id, so every approve fell through to the pipeline branch,
hit a missing `.state` node, and threw. The decision still persisted — the `fetch` had
already returned — so a curl-level check of `POST /decide` passed cleanly while the card
sat there refusing to leave the queue. The fix wraps each section in
`<section id="...">` and keys the behaviour off whether the card actually has a `.state`
node, which is also correct for below-threshold cards, since those are undecided too and
would have crashed the same way. Both are now asserted.

The general lesson: verifying that a write landed is not the same as verifying the
interaction worked.

**`counts_line` is rendered server-side and returned by `/decide`.** The page updates its
header from the `line` field of the decide response rather than recomputing it in
JavaScript, so the formatting lives in exactly one place. This was not in the design; it
fell out of the header needing to refresh without a reload.

**The static page renders the same sections with controls omitted.** `interactive=False`
drops the buttons, the dropdowns, the keyboard hint, and the whole `<script>`, so the
8am `index.html` is inert HTML with no dead affordances.

Verified against the live database: all four routes, the foreign-`Origin` rejection, the
seven-day nudge, and the notification. The review queue and pipeline were then exercised
by hand in the browser — three roles approved, review count 57 to 54, cards left the
queue, and those approvals appeared in the scorer feedback block on the next read.
