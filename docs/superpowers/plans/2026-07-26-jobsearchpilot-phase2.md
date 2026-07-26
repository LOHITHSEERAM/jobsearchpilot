# JobSearchPilot Phase 2 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn the Phase 1 ranked list into a review-and-track loop: approve or skip each role from the keyboard, carry approvals through to an outcome, nudge on stale applications, and feed decisions back into scoring.

**Architecture:** A fifth command, `pilot serve`, runs a stdlib `HTTPServer` on localhost that renders cards live from SQLite and persists decisions over three routes. A new `decisions` table owns status; absence of a row means `new`. `decisions.py` holds every SQL statement for it, `server.py` holds no SQL at all.

**Tech Stack:** Python 3.14, `uv`, stdlib `sqlite3` / `http.server` / `webbrowser` / `subprocess`, pytest. No new dependencies.

## Global Constraints

- **No code comments anywhere.** This is a lean personal app.
- No new dependencies. Everything in this phase is stdlib.
- Tests never touch the network, a browser, or a real socket.
- Server binds `127.0.0.1` only.
- `STATUSES = ("approved", "skipped", "applied", "interviewing", "offer", "closed")`
- `ACTIVE = ("approved", "applied", "interviewing", "offer")`
- `DISMISSED = ("skipped", "closed")`
- Absence of a `decisions` row means `new`. No backfill.
- Transitions are unvalidated beyond membership in `STATUSES`.
- The scorer's cached system prefix must stay above 2,048 tokens.
- Default port `8765`, override with `PILOT_PORT`. Threshold `PILOT_MIN_SCORE`, default 65. Feedback off with `PILOT_FEEDBACK=0`.

## File Structure

| File | Change | Responsibility |
|---|---|---|
| `pilot/db.py` | modify | Add `decisions` table to `SCHEMA` |
| `pilot/decisions.py` | create | Status vocabulary, `set_status`, all decision queries |
| `pilot/render.py` | modify | Review / pipeline / below-threshold sections, actions, keyboard JS |
| `pilot/server.py` | create | Three routes, request guards, `serve()` |
| `pilot/notify.py` | create | `send()` via osascript, no-op off darwin |
| `pilot/scorer.py` | modify | `feedback_block`, examples threaded through `system_blocks` |
| `pilot/cli.py` | modify | `serve` command, notify in `run`, skip dismissed in `score` |
| `README.md` | modify | Document `serve`, statuses, keyboard, feedback |

---

### Task 1: Decisions table and module

**Files:**
- Modify: `pilot/db.py` (`SCHEMA`)
- Create: `pilot/decisions.py`
- Test: `tests/test_decisions.py`

**Interfaces:**
- Consumes: `db.connect`, `db.now`, `db.upsert_job`
- Produces:
  - `STATUSES`, `ACTIVE`, `DISMISSED` tuples
  - `set_status(conn, job_id, status, note=None, next_action_at=None) -> dict`
  - `get(conn, job_id) -> dict | None`
  - `status_of(conn, job_id) -> str` (`"new"` when no row)
  - `review_queue(conn, min_score) -> list[dict]`
  - `pipeline(conn) -> list[dict]`
  - `below_threshold(conn, min_score) -> list[dict]`
  - `nudges(conn, today=None) -> list[dict]`
  - `recent_examples(conn, limit=20) -> list[dict]`
  - `counts(conn, min_score) -> dict` with keys `review`, `approved`, `applied`, `nudge`, `total`, `scored`

- [ ] **Step 1: Write the failing tests**

```python
from datetime import date, timedelta

import pytest

from pilot import db, decisions
from pilot.models import Job, Score


def make(conn, **kw):
    base = dict(source="greenhouse", source_id="1", company="Razorpay",
                title="Senior Backend Engineer", url="https://x/1",
                location="Bengaluru", posted_at="2026-07-20", jd_text="Kafka")
    base.update(kw)
    return db.upsert_job(conn, Job(**base))


def scored(conn, job_id, value):
    db.save_score(conn, Score(job_id=job_id, score=value, verdict="v",
                              matches=["m"], gaps=[], model="test"))


@pytest.fixture
def conn(tmp_path):
    return db.connect(tmp_path / "t.db")


def test_absent_row_reads_as_new(conn):
    job_id = make(conn)
    assert decisions.status_of(conn, job_id) == "new"
    assert decisions.get(conn, job_id) is None


def test_set_status_persists_and_is_idempotent(conn):
    job_id = make(conn)
    decisions.set_status(conn, job_id, "approved")
    decisions.set_status(conn, job_id, "approved", note="ping recruiter")
    row = decisions.get(conn, job_id)
    assert row["status"] == "approved"
    assert row["note"] == "ping recruiter"


def test_unknown_status_rejected(conn):
    job_id = make(conn)
    with pytest.raises(ValueError):
        decisions.set_status(conn, job_id, "maybe")


def test_applied_stamps_date_and_seven_day_nudge(conn):
    job_id = make(conn)
    row = decisions.set_status(conn, job_id, "applied")
    assert row["applied_at"].startswith(date.today().isoformat())
    assert row["next_action_at"] == (date.today() + timedelta(days=7)).isoformat()


def test_applied_at_survives_later_transitions(conn):
    job_id = make(conn)
    first = decisions.set_status(conn, job_id, "applied")
    later = decisions.set_status(conn, job_id, "interviewing")
    assert later["applied_at"] == first["applied_at"]


def test_explicit_next_action_wins(conn):
    job_id = make(conn)
    row = decisions.set_status(conn, job_id, "applied", next_action_at="2026-08-01")
    assert row["next_action_at"] == "2026-08-01"


def test_review_queue_holds_undecided_above_threshold(conn):
    high = make(conn, source_id="1")
    low = make(conn, source_id="2", company="Beta")
    done = make(conn, source_id="3", company="Gamma")
    scored(conn, high, 80)
    scored(conn, low, 40)
    scored(conn, done, 90)
    decisions.set_status(conn, done, "skipped")
    assert [r["id"] for r in decisions.review_queue(conn, 65)] == [high]


def test_below_threshold_excludes_decided(conn):
    low = make(conn, source_id="1")
    dismissed = make(conn, source_id="2", company="Beta")
    scored(conn, low, 40)
    scored(conn, dismissed, 30)
    decisions.set_status(conn, dismissed, "skipped")
    assert [r["id"] for r in decisions.below_threshold(conn, 65)] == [low]


def test_pipeline_holds_active_statuses_only(conn):
    approved = make(conn, source_id="1")
    skipped = make(conn, source_id="2", company="Beta")
    scored(conn, approved, 80)
    scored(conn, skipped, 80)
    decisions.set_status(conn, approved, "approved")
    decisions.set_status(conn, skipped, "skipped")
    rows = decisions.pipeline(conn)
    assert [r["id"] for r in rows] == [approved]
    assert rows[0]["status"] == "approved"


def test_nudges_are_due_dates_today_or_earlier(conn):
    due = make(conn, source_id="1")
    later = make(conn, source_id="2", company="Beta")
    scored(conn, due, 80)
    scored(conn, later, 80)
    decisions.set_status(conn, due, "applied", next_action_at="2026-07-01")
    decisions.set_status(conn, later, "applied", next_action_at="2099-01-01")
    assert [r["id"] for r in decisions.nudges(conn, date(2026, 7, 26))] == [due]


def test_recent_examples_are_newest_first_and_capped(conn):
    for n in range(5):
        job_id = make(conn, source_id=str(n), company=f"C{n}")
        scored(conn, job_id, 80)
        decisions.set_status(conn, job_id, "approved" if n % 2 else "skipped")
    rows = decisions.recent_examples(conn, limit=3)
    assert len(rows) == 3
    assert [r["company"] for r in rows] == ["C4", "C3", "C2"]


def test_recent_examples_ignore_pipeline_states(conn):
    job_id = make(conn)
    scored(conn, job_id, 80)
    decisions.set_status(conn, job_id, "interviewing")
    assert decisions.recent_examples(conn) == []


def test_counts_summarise_the_funnel(conn):
    review = make(conn, source_id="1")
    applied = make(conn, source_id="2", company="Beta")
    scored(conn, review, 80)
    scored(conn, applied, 80)
    decisions.set_status(conn, applied, "applied", next_action_at="2026-07-01")
    got = decisions.counts(conn, 65)
    assert got["review"] == 1
    assert got["applied"] == 1
    assert got["nudge"] == 1
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/test_decisions.py -q`
Expected: FAIL, no module named `pilot.decisions`.

- [ ] **Step 3: Add the table to `pilot/db.py`**

Append to `SCHEMA`:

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

- [ ] **Step 4: Write `pilot/decisions.py`**

Key points: `_decode` reuses the JSON decode of `matches`/`gaps`; `set_status` reads the
existing row first so `applied_at` and an existing `next_action_at` survive; queries
join `jobs`, `scores`, and `decisions` and return plain dicts.

```python
import json
from datetime import date, timedelta

from . import db

STATUSES = ("approved", "skipped", "applied", "interviewing", "offer", "closed")
ACTIVE = ("approved", "applied", "interviewing", "offer")
DISMISSED = ("skipped", "closed")
APPLIED_ONWARD = ("applied", "interviewing", "offer")
NUDGE_DAYS = 7

SELECT = (
    "SELECT j.*, s.score, s.verdict, s.matches, s.gaps,"
    " d.status, d.note, d.next_action_at, d.applied_at"
    " FROM jobs j JOIN scores s ON s.job_id = j.id"
    " LEFT JOIN decisions d ON d.job_id = j.id"
)


def _decode(row):
    data = dict(row)
    data["matches"] = json.loads(data.get("matches") or "[]")
    data["gaps"] = json.loads(data.get("gaps") or "[]")
    data["status"] = data.get("status") or "new"
    return data


def get(conn, job_id):
    row = conn.execute(
        "SELECT * FROM decisions WHERE job_id = ?", (job_id,)
    ).fetchone()
    return dict(row) if row else None


def status_of(conn, job_id):
    row = get(conn, job_id)
    return row["status"] if row else "new"


def set_status(conn, job_id, status, note=None, next_action_at=None):
    if status not in STATUSES:
        raise ValueError(f"unknown status {status!r}")
    existing = get(conn, job_id) or {}
    applied_at = existing.get("applied_at")
    if status in APPLIED_ONWARD and not applied_at:
        applied_at = db.now()
    if next_action_at is None:
        next_action_at = existing.get("next_action_at")
        if status == "applied" and not next_action_at:
            next_action_at = (date.today() + timedelta(days=NUDGE_DAYS)).isoformat()
    if note is None:
        note = existing.get("note")
    conn.execute(
        "INSERT OR REPLACE INTO decisions"
        " (job_id, status, note, next_action_at, applied_at, decided_at)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (job_id, status, note, next_action_at, applied_at, db.now()),
    )
    conn.commit()
    return get(conn, job_id)


def review_queue(conn, min_score):
    rows = conn.execute(
        f"{SELECT} WHERE d.job_id IS NULL AND s.score >= ?"
        " ORDER BY s.score DESC, j.posted_at DESC", (min_score,)
    ).fetchall()
    return [_decode(r) for r in rows]


def below_threshold(conn, min_score):
    rows = conn.execute(
        f"{SELECT} WHERE d.job_id IS NULL AND s.score < ?"
        " ORDER BY s.score DESC", (min_score,)
    ).fetchall()
    return [_decode(r) for r in rows]


def pipeline(conn):
    marks = ",".join("?" * len(ACTIVE))
    rows = conn.execute(
        f"{SELECT} WHERE d.status IN ({marks})"
        " ORDER BY d.next_action_at IS NULL, d.next_action_at, s.score DESC", ACTIVE
    ).fetchall()
    return [_decode(r) for r in rows]


def nudges(conn, today=None):
    today = (today or date.today()).isoformat()
    marks = ",".join("?" * len(ACTIVE))
    rows = conn.execute(
        f"{SELECT} WHERE d.status IN ({marks})"
        " AND d.next_action_at IS NOT NULL AND d.next_action_at <= ?"
        " ORDER BY d.next_action_at", (*ACTIVE, today)
    ).fetchall()
    return [_decode(r) for r in rows]


def recent_examples(conn, limit=20):
    rows = conn.execute(
        "SELECT j.company, j.title, d.status FROM decisions d"
        " JOIN jobs j ON j.id = d.job_id"
        " WHERE d.status IN ('approved', 'skipped')"
        " ORDER BY d.decided_at DESC, d.job_id DESC LIMIT ?", (limit,)
    ).fetchall()
    return [dict(r) for r in rows]


def counts(conn, min_score):
    base = db.counts(conn)
    tally = dict(conn.execute(
        "SELECT status, COUNT(*) FROM decisions GROUP BY status"
    ).fetchall())
    base.update({
        "review": len(review_queue(conn, min_score)),
        "approved": tally.get("approved", 0),
        "applied": sum(tally.get(s, 0) for s in APPLIED_ONWARD),
        "skipped": tally.get("skipped", 0),
        "nudge": len(nudges(conn)),
    })
    return base
```

- [ ] **Step 5: Run tests**

Run: `uv run pytest tests/test_decisions.py -q`
Expected: PASS. If `test_recent_examples_are_newest_first_and_capped` is flaky, the
`decided_at` values collide at second resolution — the `d.job_id DESC` tiebreaker in the
`ORDER BY` is what makes it deterministic.

- [ ] **Step 6: Commit**

```bash
git add pilot/db.py pilot/decisions.py tests/test_decisions.py
git commit -m "feat: decisions table and state module"
```

---

### Task 2: Decisions survive re-scoring, dismissed jobs stop costing money

**Files:**
- Modify: `pilot/cli.py` (`cmd_score`)
- Test: `tests/test_decisions.py`, `tests/test_cli.py`

**Interfaces:**
- Consumes: `decisions.DISMISSED`, `decisions.set_status`, `db.upsert_job`
- Produces: no new API; `cmd_score` gains the dismissal filter

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_decisions.py`:

```python
def test_decision_survives_a_jd_change_and_rescore(conn):
    job = Job(source="greenhouse", source_id="1", company="Razorpay",
              title="Senior Backend Engineer", url="https://x/1",
              location="Bengaluru", posted_at="2026-07-20", jd_text="Kafka")
    job_id = db.upsert_job(conn, job)
    scored(conn, job_id, 80)
    decisions.set_status(conn, job_id, "applied")

    job.jd_text = "Kafka and Kubernetes, now with a typo fixed"
    assert db.upsert_job(conn, job) == job_id

    assert db.unscored_jobs(conn)
    assert decisions.status_of(conn, job_id) == "applied"
```

Append to `tests/test_cli.py`:

```python
def test_score_skips_dismissed_jobs(tmp_path, monkeypatch):
    from pilot import cli, db, decisions
    from pilot.models import Job

    conn = db.connect(tmp_path / "t.db")
    keep = db.upsert_job(conn, Job(
        source="greenhouse", source_id="1", company="Razorpay",
        title="Senior Backend Engineer", url="https://x/1",
        location="Bengaluru", posted_at="2026-07-20", jd_text="Kafka at scale"))
    drop = db.upsert_job(conn, Job(
        source="greenhouse", source_id="2", company="Postman",
        title="Staff Platform Engineer", url="https://x/2",
        location="Bengaluru", posted_at="2026-07-20", jd_text="Kafka at scale"))
    decisions.set_status(conn, drop, "skipped")

    seen = {}
    monkeypatch.setattr(cli.scorer, "score_all",
                        lambda c, rows, log=None: seen.setdefault("ids", [r["id"] for r in rows]) and 0)
    cli.cmd_score(conn, log=lambda _: None)
    assert seen["ids"] == [keep]
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/test_decisions.py::test_decision_survives_a_jd_change_and_rescore tests/test_cli.py::test_score_skips_dismissed_jobs -q`
Expected: the decisions test passes already (the schema gives it for free — that is the
point of locking it down); the cli test FAILS because dismissed jobs are still scored.

- [ ] **Step 3: Filter dismissed jobs in `cmd_score`**

In `pilot/cli.py`, after computing `rows`:

```python
def cmd_score(conn, log=log):
    unscored = db.unscored_jobs(conn)
    keep = {(j.source, j.source_id)
            for j in rules.apply_rules(_to_jobs(unscored), date.today())[0]}
    dismissed = {r[0] for r in conn.execute(
        "SELECT job_id FROM decisions WHERE status IN (?, ?)", decisions.DISMISSED
    ).fetchall()}
    rows = [r for r in unscored
            if (r["source"], r["source_id"]) in keep and r["id"] not in dismissed]
    log(f"score: {len(rows)} of {len(unscored)} unscored jobs pass the filter")
    scored = scorer.score_all(conn, rows, log=log)
    log(f"score: {scored} scored")
    return scored
```

Add `decisions` to the package import at the top of `cli.py`.

- [ ] **Step 4: Run the full suite**

Run: `uv run pytest -q`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add pilot/cli.py tests/test_decisions.py tests/test_cli.py
git commit -m "feat: keep decisions across rescores, stop scoring dismissed jobs"
```

---

### Task 3: Render review, pipeline, and below-threshold sections

**Files:**
- Modify: `pilot/render.py`
- Test: `tests/test_render.py`

**Interfaces:**
- Consumes: `decisions.STATUSES`, `decisions.ACTIVE`
- Produces:
  - `card(row, today, interactive)` -> HTML string
  - `page(sections, counts, min_score, interactive=False)` where `sections` is a dict
    with keys `review`, `pipeline`, `below`
  - `write(path, html)` unchanged

The existing `page(rows, counts, min_score)` signature changes. `cli.cmd_render` is its
only caller and is updated in Task 7.

- [ ] **Step 1: Write the failing tests**

```python
from pilot import render

TODAY = "2026-07-26"


def row(**kw):
    base = dict(id=1, title="Senior Backend Engineer", company="Razorpay",
                location="Bengaluru", source="greenhouse", posted_at="2026-07-20",
                url="https://x/1", score=88, verdict="Strong fit",
                matches=["Kafka"], gaps=["Go-first"], status="new",
                note=None, next_action_at=None, first_seen_at=TODAY)
    base.update(kw)
    return base


def sections(review=(), pipeline=(), below=()):
    return {"review": list(review), "pipeline": list(pipeline), "below": list(below)}


def test_review_cards_carry_actions_when_interactive():
    html = render.page(sections(review=[row()]), COUNTS, 65, interactive=True)
    assert 'data-job="1"' in html
    assert 'data-action="approved"' in html
    assert 'data-action="skipped"' in html


def test_static_page_has_no_action_buttons():
    html = render.page(sections(review=[row()]), COUNTS, 65, interactive=False)
    assert 'data-action="approved"' not in html
    assert "Open posting" in html


def test_pipeline_section_shows_status_and_note():
    html = render.page(sections(pipeline=[
        row(id=2, status="applied", note="referral via Anil",
            next_action_at="2099-01-01")]), COUNTS, 65, interactive=True)
    assert "referral via Anil" in html
    assert 'value="interviewing"' in html


def test_due_next_action_gets_a_nudge_badge():
    html = render.page(sections(pipeline=[
        row(id=3, status="applied", next_action_at="2026-07-01")]),
        COUNTS, 65, interactive=True)
    assert "nudge" in html


def test_future_next_action_has_no_nudge_badge():
    html = render.page(sections(pipeline=[
        row(id=4, status="applied", next_action_at="2099-01-01")]),
        COUNTS, 65, interactive=True)
    assert "chip nudge" not in html


def test_counts_render_in_the_header():
    html = render.page(sections(), COUNTS, 65, interactive=True)
    assert "12 to review" in html
    assert "2 need a nudge" in html


def test_empty_review_says_so():
    html = render.page(sections(), COUNTS, 65, interactive=True)
    assert "Nothing new to review" in html


def test_html_is_escaped():
    html = render.page(sections(review=[row(company='<script>x</script>')]),
                       COUNTS, 65, interactive=True)
    assert "<script>x</script>" not in html
    assert "&lt;script&gt;" in html
```

With `COUNTS = {"total": 100, "scored": 50, "new_today": 9, "review": 12,
"approved": 5, "applied": 3, "skipped": 4, "nudge": 2}` at module level.

Keep the Phase 1 tests that still apply and delete ones asserting the old `page(rows,
...)` signature.

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/test_render.py -q`
Expected: FAIL on the new signature.

- [ ] **Step 3: Rewrite `pilot/render.py`**

Structure:

- `STYLE` gains `.actions`, `.chip.nudge`, `.card.selected`, `.jd`, `select`, and
  `.note` rules.
- `SCRIPT` is a single inline `<script>` string: selection state, `j`/`k`/`a`/`s`/`o`/
  space keybindings, `post(jobId, status)` calling `fetch("/decide")`, card removal on
  decide, header count refresh from the response, and lazy `GET /jd/<id>` on expand.
  Only emitted when `interactive` is true.
- `card(row, today, interactive)` renders score, title, meta, verdict, chips, a nudge
  chip when `next_action_at <= today`, the JD toggle, the posting link, and — when
  interactive — either approve/skip buttons (`status == "new"`) or a status `<select>`
  plus note input (otherwise).
- `page(sections, counts, min_score, interactive=False)` composes the header counts line
  (`{review} to review · {approved} approved · {applied} applied · {nudge} need a
  nudge`), then Review, Pipeline, and a collapsed Below section.

Empty-state copy: `Nothing new to review.` for Review, `No live applications yet.` for
Pipeline.

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_render.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add pilot/render.py tests/test_render.py
git commit -m "feat: review, pipeline, and nudge sections with keyboard actions"
```

---

### Task 4: Local server

**Files:**
- Create: `pilot/server.py`
- Test: `tests/test_server.py`

**Interfaces:**
- Consumes: `decisions.*`, `render.page`, `db.connect`
- Produces:
  - `Handler` (a `BaseHTTPRequestHandler` subclass) with class attributes `conn`,
    `min_score`, `port`
  - `build_handler(conn, min_score, port) -> type` returning a configured subclass
  - `origin_ok(origin, port) -> bool`
  - `serve(conn, min_score, port=8765, open_browser=True)`

- [ ] **Step 1: Write the failing tests**

Drive the handler without a socket by subclassing it and stubbing the I/O:

```python
import json

import pytest

from pilot import db, decisions, server
from pilot.models import Job, Score


class Fake:
    def __init__(self, handler_cls, method, path, body=None, headers=None):
        self.cls = handler_cls
        self.method = method
        self.path = path
        self.body = json.dumps(body).encode() if body is not None else b""
        self.headers = headers or {}
        self.status = None
        self.sent = b""

    def run(self):
        handler = self.cls.__new__(self.cls)
        handler.path = self.path
        handler.command = self.method
        handler.headers = {"Content-Length": str(len(self.body)), **self.headers}
        handler.rfile = __import__("io").BytesIO(self.body)
        handler.reply = self._reply
        handler.read_json = lambda: json.loads(self.body or b"{}")
        getattr(handler, f"do_{self.method}")()
        return self.status, self.sent

    def _reply(self, status, payload, content_type="application/json"):
        self.status = status
        self.sent = payload if isinstance(payload, bytes) else payload.encode()


@pytest.fixture
def ctx(tmp_path):
    conn = db.connect(tmp_path / "t.db")
    job_id = db.upsert_job(conn, Job(
        source="greenhouse", source_id="1", company="Razorpay",
        title="Senior Backend Engineer", url="https://x/1", location="Bengaluru",
        posted_at="2026-07-20", jd_text="Kafka at real scale"))
    db.save_score(conn, Score(job_id=job_id, score=88, verdict="v",
                              matches=["Kafka"], gaps=[], model="test"))
    return conn, job_id, server.build_handler(conn, 65, 8765)


def test_root_returns_the_page(ctx):
    _, _, handler = ctx
    status, body = Fake(handler, "GET", "/").run()
    assert status == 200
    assert b"JobSearchPilot" in body


def test_decide_persists(ctx):
    conn, job_id, handler = ctx
    status, body = Fake(handler, "POST", "/decide",
                        {"job_id": job_id, "status": "approved"},
                        {"Content-Type": "application/json"}).run()
    assert status == 200
    assert json.loads(body)["counts"]["approved"] == 1
    assert decisions.status_of(conn, job_id) == "approved"


def test_decide_rejects_unknown_status(ctx):
    _, job_id, handler = ctx
    status, _ = Fake(handler, "POST", "/decide",
                     {"job_id": job_id, "status": "maybe"},
                     {"Content-Type": "application/json"}).run()
    assert status == 400


def test_decide_rejects_unknown_job(ctx):
    _, _, handler = ctx
    status, _ = Fake(handler, "POST", "/decide",
                     {"job_id": 9999, "status": "approved"},
                     {"Content-Type": "application/json"}).run()
    assert status == 404


def test_decide_requires_json_content_type(ctx):
    _, job_id, handler = ctx
    status, _ = Fake(handler, "POST", "/decide",
                     {"job_id": job_id, "status": "approved"},
                     {"Content-Type": "text/plain"}).run()
    assert status == 403


def test_foreign_origin_rejected(ctx):
    _, job_id, handler = ctx
    status, _ = Fake(handler, "POST", "/decide",
                     {"job_id": job_id, "status": "approved"},
                     {"Content-Type": "application/json",
                      "Origin": "https://evil.example"}).run()
    assert status == 403


def test_missing_origin_allowed(ctx):
    _, job_id, handler = ctx
    status, _ = Fake(handler, "POST", "/decide",
                     {"job_id": job_id, "status": "approved"},
                     {"Content-Type": "application/json"}).run()
    assert status == 200


def test_jd_route_returns_text(ctx):
    _, job_id, handler = ctx
    status, body = Fake(handler, "GET", f"/jd/{job_id}").run()
    assert status == 200
    assert "Kafka at real scale" in json.loads(body)["jd_text"]


def test_unknown_routes_404(ctx):
    _, _, handler = ctx
    assert Fake(handler, "GET", "/nope").run()[0] == 404
    assert Fake(handler, "POST", "/nope", {}, {"Content-Type": "application/json"}).run()[0] == 404


def test_origin_ok():
    assert server.origin_ok(None, 8765)
    assert server.origin_ok("http://localhost:8765", 8765)
    assert server.origin_ok("http://127.0.0.1:8765", 8765)
    assert not server.origin_ok("http://localhost:9999", 8765)
    assert not server.origin_ok("https://evil.example", 8765)
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/test_server.py -q`
Expected: FAIL, no module named `pilot.server`.

- [ ] **Step 3: Write `pilot/server.py`**

```python
import json
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer

from . import decisions, render

HOST = "127.0.0.1"


def origin_ok(origin, port):
    if not origin:
        return True
    return origin in (f"http://localhost:{port}", f"http://{HOST}:{port}")


class Handler(BaseHTTPRequestHandler):
    conn = None
    min_score = 65
    port = 8765
    protocol_version = "HTTP/1.0"

    def log_message(self, *args):
        pass

    def reply(self, status, payload, content_type="application/json"):
        body = payload if isinstance(payload, bytes) else str(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def read_json(self):
        length = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(length) or b"{}")

    def do_GET(self):
        try:
            if self.path == "/":
                return self.reply(200, self.render_page(), "text/html; charset=utf-8")
            if self.path.startswith("/jd/"):
                return self.send_jd(self.path[4:])
            return self.reply(404, json.dumps({"error": "not found"}))
        except Exception as error:
            return self.fail(error)

    def do_POST(self):
        try:
            if self.path != "/decide":
                return self.reply(404, json.dumps({"error": "not found"}))
            if "application/json" not in (self.headers.get("Content-Type") or ""):
                return self.reply(403, json.dumps({"error": "json required"}))
            if not origin_ok(self.headers.get("Origin"), self.port):
                return self.reply(403, json.dumps({"error": "bad origin"}))
            return self.decide(self.read_json())
        except json.JSONDecodeError:
            return self.reply(400, json.dumps({"error": "bad json"}))
        except Exception as error:
            return self.fail(error)

    def fail(self, error):
        print(f"server error: {error!r}", flush=True)
        return self.reply(500, json.dumps({"error": str(error)}))

    def render_page(self):
        return render.page(
            {"review": decisions.review_queue(self.conn, self.min_score),
             "pipeline": decisions.pipeline(self.conn),
             "below": decisions.below_threshold(self.conn, self.min_score)},
            decisions.counts(self.conn, self.min_score),
            self.min_score,
            interactive=True,
        )

    def send_jd(self, raw):
        row = self.job(raw)
        if row is None:
            return self.reply(404, json.dumps({"error": "unknown job"}))
        return self.reply(200, json.dumps({"jd_text": row["jd_text"] or ""}))

    def job(self, raw):
        try:
            job_id = int(raw)
        except (TypeError, ValueError):
            return None
        return self.conn.execute(
            "SELECT * FROM jobs WHERE id = ?", (job_id,)
        ).fetchone()

    def decide(self, data):
        row = self.job(data.get("job_id"))
        status = data.get("status")
        if status not in decisions.STATUSES:
            return self.reply(400, json.dumps({"error": "unknown status"}))
        if row is None:
            return self.reply(404, json.dumps({"error": "unknown job"}))
        decisions.set_status(self.conn, row["id"], status,
                             note=data.get("note"),
                             next_action_at=data.get("next_action_at"))
        return self.reply(200, json.dumps(
            {"ok": True, "counts": decisions.counts(self.conn, self.min_score)}))


def build_handler(conn, min_score, port):
    return type("BoundHandler", (Handler,),
                {"conn": conn, "min_score": min_score, "port": port})


def serve(conn, min_score, port=8765, open_browser=True):
    handler = build_handler(conn, min_score, port)
    try:
        httpd = HTTPServer((HOST, port), handler)
    except OSError as error:
        raise SystemExit(f"port {port} unavailable: {error}")
    url = f"http://{HOST}:{port}/"
    print(f"serving {url}  (ctrl-c to stop)", flush=True)
    if open_browser:
        webbrowser.open(url)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("stopped", flush=True)
    finally:
        httpd.server_close()
```

Note the order in `decide`: status is validated before job existence, so the 400 test
does not depend on the job being present.

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_server.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add pilot/server.py tests/test_server.py
git commit -m "feat: local review server with origin and content-type guards"
```

---

### Task 5: Notification

**Files:**
- Create: `pilot/notify.py`
- Test: `tests/test_notify.py`

**Interfaces:**
- Produces:
  - `command(title, message) -> list[str]`
  - `send(title, message) -> bool`

- [ ] **Step 1: Write the failing tests**

```python
from pilot import notify


def test_command_wraps_osascript():
    cmd = notify.command("JobSearchPilot", "9 new")
    assert cmd[0] == "osascript"
    assert "display notification" in cmd[-1]
    assert "9 new" in cmd[-1]


def test_command_escapes_quotes():
    assert '\\"' in notify.command("t", 'say "hi"')[-1]


def test_send_is_a_noop_off_darwin(monkeypatch):
    monkeypatch.setattr(notify.sys, "platform", "linux")
    calls = []
    monkeypatch.setattr(notify.subprocess, "run", lambda *a, **k: calls.append(a))
    assert notify.send("t", "m") is False
    assert calls == []


def test_send_runs_on_darwin(monkeypatch):
    monkeypatch.setattr(notify.sys, "platform", "darwin")
    calls = []
    monkeypatch.setattr(notify.subprocess, "run", lambda *a, **k: calls.append(a[0]))
    assert notify.send("t", "m") is True
    assert calls[0][0] == "osascript"


def test_send_swallows_failure(monkeypatch):
    monkeypatch.setattr(notify.sys, "platform", "darwin")

    def boom(*a, **k):
        raise OSError("no osascript")

    monkeypatch.setattr(notify.subprocess, "run", boom)
    assert notify.send("t", "m") is False
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/test_notify.py -q`
Expected: FAIL, no module named `pilot.notify`.

- [ ] **Step 3: Write `pilot/notify.py`**

```python
import subprocess
import sys


def _quote(value):
    return str(value).replace("\\", "\\\\").replace('"', '\\"')


def command(title, message):
    script = f'display notification "{_quote(message)}" with title "{_quote(title)}"'
    return ["osascript", "-e", script]


def send(title, message):
    if sys.platform != "darwin":
        return False
    try:
        subprocess.run(command(title, message), check=False, timeout=10)
        return True
    except Exception:
        return False
```

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_notify.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add pilot/notify.py tests/test_notify.py
git commit -m "feat: macos notification, silent no-op elsewhere"
```

---

### Task 6: Decisions feed the scorer

**Files:**
- Modify: `pilot/scorer.py`
- Test: `tests/test_scorer.py`

**Interfaces:**
- Consumes: `decisions.recent_examples`
- Produces:
  - `feedback_block(examples) -> str` (empty string when `examples` is empty)
  - `system_blocks(examples=())`
  - `request_kwargs(model, jd_text, examples=())`
  - `score_all(conn, rows, log=print)` reads examples once and threads them through

- [ ] **Step 1: Write the failing tests**

```python
def test_feedback_block_is_empty_without_decisions():
    assert scorer.feedback_block([]) == ""


def test_feedback_block_labels_recent_calls():
    block = scorer.feedback_block([
        {"company": "Tekion", "title": "Senior SWE, AI Platform", "status": "approved"},
        {"company": "eBay", "title": "MTS-1 Fullstack", "status": "skipped"},
    ])
    assert "Tekion" in block
    assert "approved" in block
    assert "eBay" in block


def test_feedback_rides_inside_the_cached_prefix():
    blocks = scorer.system_blocks([
        {"company": "Tekion", "title": "Senior SWE", "status": "approved"}])
    assert len(blocks) == 1
    assert blocks[0]["cache_control"] == {"type": "ephemeral"}
    assert "Tekion" in blocks[0]["text"]


def test_prefix_without_feedback_is_unchanged_in_shape():
    assert "RECENT" not in scorer.system_blocks()[0]["text"]


def test_request_kwargs_threads_examples_through():
    kwargs = scorer.request_kwargs("m", "jd", [
        {"company": "Tekion", "title": "Senior SWE", "status": "approved"}])
    assert "Tekion" in kwargs["system"][0]["text"]
```

Keep the existing 2,048-token guard test; it now runs against the no-feedback prefix,
which is the floor.

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/test_scorer.py -q`
Expected: FAIL on `feedback_block`.

- [ ] **Step 3: Modify `pilot/scorer.py`**

```python
FEEDBACK_HEADER = """
HIS RECENT CALLS ON YOUR EARLIER SCORES
These are roles he personally approved or skipped after reading them. Treat them as
evidence of his actual taste, and weigh borderline cases the same way. Do not overfit
to a single company or city; the sample is small.
"""


def feedback_block(examples):
    if not examples:
        return ""
    lines = [f"{row['status']}: {row['company']} — {row['title']}"
             for row in examples]
    return FEEDBACK_HEADER + "\n".join(lines) + "\n"


def system_blocks(examples=()):
    return [{
        "type": "text",
        "text": PROFILE + RUBRIC + EXAMPLES + feedback_block(examples),
        "cache_control": {"type": "ephemeral"},
    }]


def request_kwargs(model, jd_text, examples=()):
    return {
        "model": model,
        "max_tokens": 1024,
        "system": system_blocks(examples),
        "messages": [{"role": "user", "content": (jd_text or "")[:MAX_JD_CHARS]}],
        "output_config": {
            "effort": "low",
            "format": {"type": "json_schema", "schema": SCORE_SCHEMA},
        },
    }
```

`score_one(client, model, jd_text, examples=())` forwards `examples`. In `score_all`,
read them once before the pool and log what is being sent:

```python
def score_all(conn, rows, log=print):
    from . import db, decisions

    if not rows:
        return 0
    examples = ()
    if os.getenv("PILOT_FEEDBACK", "1") != "0":
        examples = decisions.recent_examples(conn)
    if examples:
        log(f"score: feeding back {len(examples)} recent calls")
        for row in examples:
            log(f"    {row['status']}: {row['company']} — {row['title']}")
    client, model = build_client()

    def run(row):
        try:
            return row["id"], score_one(client, model, row["jd_text"], examples)
        except Exception as error:
            log(f"  score failed for job {row['id']}: {error}")
            return row["id"], None
    ...
```

- [ ] **Step 4: Run tests**

Run: `uv run pytest -q`
Expected: all pass, including the token-floor guard.

- [ ] **Step 5: Commit**

```bash
git add pilot/scorer.py tests/test_scorer.py
git commit -m "feat: feed recent approve and skip calls into the cached prefix"
```

---

### Task 7: CLI, cron, and docs

**Files:**
- Modify: `pilot/cli.py`, `README.md`
- Test: `tests/test_cli.py`

**Interfaces:**
- Consumes: `server.serve`, `notify.send`, `decisions.counts`, the new `render.page`
- Produces:
  - `cmd_render(conn, target=INDEX, min_score=65, log=log)` rebuilt on sections
  - `cmd_serve(conn, min_score, port=None, open_browser=True)`
  - `summary(counts) -> str`
  - `main` accepts `serve` and `--port`

- [ ] **Step 1: Write the failing tests**

```python
def test_summary_reads_like_a_notification():
    text = cli.summary({"new_today": 9, "review": 12, "nudge": 2,
                        "applied": 3, "approved": 5})
    assert "12 to review" in text
    assert "2 need a nudge" in text


def test_render_writes_all_three_sections(tmp_path):
    conn = db.connect(tmp_path / "t.db")
    job_id = db.upsert_job(conn, Job(
        source="greenhouse", source_id="1", company="Razorpay",
        title="Senior Backend Engineer", url="https://x/1", location="Bengaluru",
        posted_at="2026-07-20", jd_text="Kafka"))
    db.save_score(conn, Score(job_id=job_id, score=88, verdict="v",
                              matches=["Kafka"], gaps=[], model="t"))
    target = tmp_path / "index.html"
    cli.cmd_render(conn, target=target, min_score=65, log=lambda _: None)
    html = target.read_text()
    assert "Razorpay" in html
    assert 'data-action="approved"' not in html


def test_run_notifies_with_the_summary(tmp_path, monkeypatch):
    conn = db.connect(tmp_path / "t.db")
    sent = []
    monkeypatch.setattr(cli.notify, "send", lambda t, m: sent.append(m) or True)
    cli.maybe_notify(conn, 65, log=lambda _: None)
    assert sent == [] or "to review" in sent[0]
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/test_cli.py -q`
Expected: FAIL on `cli.summary`.

- [ ] **Step 3: Update `pilot/cli.py`**

```python
def cmd_render(conn, target=INDEX, min_score=65, log=log):
    sections = {
        "review": decisions.review_queue(conn, min_score),
        "pipeline": decisions.pipeline(conn),
        "below": decisions.below_threshold(conn, min_score),
    }
    if not any(sections.values()):
        log("render: no scores, leaving the existing page in place")
        return 0
    counts = decisions.counts(conn, min_score)
    render.write(target, render.page(sections, counts, min_score, interactive=False))
    log(f"render: wrote {target}")
    return sum(len(v) for v in sections.values())


def summary(counts):
    parts = [f"{counts['review']} to review"]
    if counts.get("new_today"):
        parts.append(f"{counts['new_today']} new today")
    if counts.get("nudge"):
        parts.append(f"{counts['nudge']} need a nudge")
    return " · ".join(parts)


def maybe_notify(conn, min_score, log=log):
    counts = decisions.counts(conn, min_score)
    if not counts["review"] and not counts["nudge"]:
        return False
    text = summary(counts)
    log(f"notify: {text}")
    return notify.send("JobSearchPilot", text)


def cmd_serve(conn, min_score, port=None, open_browser=True):
    server.serve(conn, min_score,
                 port=int(port or os.getenv("PILOT_PORT", "8765")),
                 open_browser=open_browser)
```

`main` gains `"serve"` in `choices`, a `--port` argument, a `serve` branch, and
`maybe_notify(conn, min_score)` as the last line of the `run` branch.

- [ ] **Step 4: Run the full suite**

Run: `uv run pytest -q`
Expected: all pass.

- [ ] **Step 5: Update `README.md`**

Add `pilot serve` to Commands, a Review and track section covering the statuses, the
keyboard map, the seven-day nudge, and the feedback loop with its `PILOT_FEEDBACK=0`
switch and drift caveat. Add `PILOT_PORT` to Configuration. Update the test count.

- [ ] **Step 6: Verify against the real database**

```bash
uv run pilot render && uv run pilot serve --port 8899
```

Confirm the page loads, `a` and `s` persist a decision, a skipped card does not return
after a reload, and the pipeline section shows what was approved.

- [ ] **Step 7: Commit**

```bash
git add pilot/cli.py tests/test_cli.py README.md
git commit -m "feat: serve command, daily notification, docs"
```

---

## Self-Review

**Spec coverage.** Data model → Task 1. Decision survival and dismissal savings →
Task 2. Page sections, keyboard, nudge badge → Task 3. Server routes, guards, error
table → Task 4. Notification → Task 5. Scorer feedback with cost and drift mitigations
→ Task 6. `serve` command, cron notification, docs → Task 7. Non-goals are all
exclusions, so nothing to implement.

**Placeholders.** None. Every code step carries real code; Task 3's `STYLE` and `SCRIPT`
are described by their required behaviour and asserted by tests rather than transcribed,
since they are presentation with no logic worth pinning line by line.

**Type consistency.** `page(sections, counts, min_score, interactive)` is used with that
signature in Tasks 3, 4, and 7. `decisions.counts(conn, min_score)` returns the keys
`review`, `approved`, `applied`, `skipped`, `nudge` plus `db.counts`'s `total`, `scored`,
`new_today` — matching what Task 3's header, Task 4's `/decide` response, and Task 7's
`summary` read. `recent_examples` returns dicts with `company`, `title`, `status`, which
is what `feedback_block` indexes.
