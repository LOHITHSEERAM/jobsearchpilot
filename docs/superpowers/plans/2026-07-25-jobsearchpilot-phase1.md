# JobSearchPilot Phase 1 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A daily command that pulls senior backend roles at Indian product companies from ATS boards and three job sites, ranks them against Sai Lohith Seeram's profile with Claude, and writes a ranked HTML page.

**Architecture:** Four commands over one SQLite file. `fetch` pulls from source modules that all return `list[Job]`. `filter` is a read-only inspection command over pure rule functions that `score` also calls. `score` sends survivors to Claude with a cached system prefix. `render` writes a self-contained HTML page. Sources split into cheap unauthenticated ATS APIs (the floor) and Playwright browser sources (additive, allowed to fail).

**Tech Stack:** Python 3.14, uv, sqlite3 (stdlib), httpx, PyYAML, anthropic SDK (AnthropicFoundry on Azure), Playwright, pytest.

**Spec:** `docs/superpowers/specs/2026-07-25-jobsearchpilot-phase1-design.md`

## Global Constraints

- Python `>=3.14`, managed with `uv`. Run everything via `uv run`.
- **No code comments.** Names and structure carry the meaning. This applies to every file in every task.
- No secrets in source. All credentials via `.env`, which is gitignored.
- Every source module returns `list[Job]`; nothing downstream knows which source produced a row.
- Browser sources are non-fatal — any exception disables that source for the run and is logged.
- Model on Azure is deployment `claude-opus-4-7`. **Never send `temperature`, `top_p`, `top_k`, or `budget_tokens`** — all four return HTTP 400 on Opus 4.7.
- Tests never touch the network and never launch a browser. Fixtures only.
- Target locations: Hyderabad and Bengaluru. Target seniority: ~6 years, senior/staff.

## File Structure

| File | Responsibility |
|---|---|
| `pilot/models.py` | `Job` and `Score` dataclasses. No logic. |
| `pilot/db.py` | Schema, connection, upserts, queries. Only file that touches SQL. |
| `pilot/filter.py` | Pure rule functions. No I/O, no imports from `db`. |
| `pilot/sources/__init__.py` | Registry mapping source name → fetch callable. |
| `pilot/sources/greenhouse.py` | Greenhouse board API + HTML stripping. |
| `pilot/sources/lever.py` | Lever postings API. |
| `pilot/sources/ashby.py` | Ashby job-board API. |
| `pilot/sources/browser.py` | Shared Playwright context, delays, page budget. |
| `pilot/sources/naukri.py` | Naukri, logged out. |
| `pilot/sources/linkedin.py` | LinkedIn, logged out. |
| `pilot/sources/instahyre.py` | Instahyre, logged in. |
| `pilot/scorer.py` | Provider selection, prompt, structured-output call. |
| `pilot/render.py` | HTML generation. |
| `pilot/cli.py` | Command dispatch. |
| `companies.yaml` | ATS board list. |
| `scripts/probe_boards.py` | One-off bootstrap for `companies.yaml`. |
| `scripts/capture.py` | One-off HTML fixture capture for browser sources. |

---

### Task 1: Project scaffold, models, and database

**Files:**
- Modify: `pyproject.toml`
- Create: `pilot/__init__.py`, `pilot/models.py`, `pilot/db.py`, `.gitignore`, `.env.example`
- Test: `tests/test_db.py`

**Interfaces:**
- Consumes: nothing.
- Produces: `Job(source, source_id, company, title, url, location=None, posted_at=None, jd_text=None)`; `Score(job_id, score, verdict, matches, gaps, model)`; `db.connect(path=None) -> sqlite3.Connection`; `db.content_hash(job) -> str`; `db.upsert_job(conn, job) -> int`; `db.unscored_jobs(conn) -> list[sqlite3.Row]`; `db.save_score(conn, score) -> None`; `db.ranked(conn) -> list[sqlite3.Row]`; `db.counts(conn) -> dict`.

- [ ] **Step 1: Set up dependencies**

Replace `pyproject.toml`:

```toml
[project]
name = "jobsearchpilot"
version = "0.1.0"
description = "Daily ranked shortlist of senior backend roles at Indian product companies"
requires-python = ">=3.14"
dependencies = [
    "httpx>=0.28",
    "pyyaml>=6.0",
    "anthropic>=0.69",
    "playwright>=1.49",
]

[project.scripts]
pilot = "pilot.cli:main"

[dependency-groups]
dev = ["pytest>=8.0"]

[tool.pytest.ini_options]
testpaths = ["tests"]
```

Run: `uv sync`

- [ ] **Step 2: Create .gitignore and .env.example**

`.gitignore`:

```
.venv/
__pycache__/
*.pyc
.env
pilot.db
index.html
pilot.log
.pytest_cache/
chrome-profiles/
```

`.env.example`:

```
PILOT_PROVIDER=azure
AZURE_ANTHROPIC_API_KEY=
AZURE_ANTHROPIC_ENDPOINT=https://zeta-merlin-openai-eastus2.services.ai.azure.com/anthropic
AZURE_ANTHROPIC_DEPLOYMENT=claude-opus-4-7
ANTHROPIC_API_KEY=
PILOT_MIN_SCORE=65
```

- [ ] **Step 3: Write models**

`pilot/__init__.py` — empty file.

`pilot/models.py`:

```python
from dataclasses import dataclass, field


@dataclass
class Job:
    source: str
    source_id: str
    company: str
    title: str
    url: str
    location: str | None = None
    posted_at: str | None = None
    jd_text: str | None = None


@dataclass
class Score:
    job_id: int
    score: int
    verdict: str
    matches: list[str] = field(default_factory=list)
    gaps: list[str] = field(default_factory=list)
    model: str = ""
```

- [ ] **Step 4: Write the failing test**

`tests/test_db.py`:

```python
import pytest

from pilot import db
from pilot.models import Job, Score


@pytest.fixture
def conn():
    c = db.connect(":memory:")
    yield c
    c.close()


def job(**kw):
    base = dict(
        source="greenhouse",
        source_id="1",
        company="Razorpay",
        title="Senior Backend Engineer",
        url="https://example.com/1",
        location="Bengaluru",
        posted_at="2026-07-20",
        jd_text="Kafka and Kubernetes at scale",
    )
    base.update(kw)
    return Job(**base)


def test_insert_then_read_back(conn):
    job_id = db.upsert_job(conn, job())
    rows = db.unscored_jobs(conn)
    assert len(rows) == 1
    assert rows[0]["id"] == job_id
    assert rows[0]["company"] == "Razorpay"


def test_reinsert_same_content_is_idempotent(conn):
    first = db.upsert_job(conn, job())
    second = db.upsert_job(conn, job())
    assert first == second
    assert len(db.unscored_jobs(conn)) == 1


def test_first_seen_at_survives_update(conn):
    db.upsert_job(conn, job())
    original = conn.execute("SELECT first_seen_at FROM jobs").fetchone()[0]
    db.upsert_job(conn, job(title="Staff Backend Engineer"))
    assert conn.execute("SELECT first_seen_at FROM jobs").fetchone()[0] == original


def test_changed_content_clears_existing_score(conn):
    job_id = db.upsert_job(conn, job())
    db.save_score(conn, Score(job_id, 90, "great", ["Kafka"], [], "m"))
    assert db.unscored_jobs(conn) == []
    db.upsert_job(conn, job(jd_text="Completely different role"))
    assert len(db.unscored_jobs(conn)) == 1


def test_unchanged_content_keeps_score(conn):
    job_id = db.upsert_job(conn, job())
    db.save_score(conn, Score(job_id, 90, "great", ["Kafka"], [], "m"))
    db.upsert_job(conn, job())
    assert db.unscored_jobs(conn) == []


def test_ranked_orders_by_score_desc(conn):
    low = db.upsert_job(conn, job(source_id="1", url="https://example.com/1"))
    high = db.upsert_job(conn, job(source_id="2", url="https://example.com/2"))
    db.save_score(conn, Score(low, 40, "meh", [], [], "m"))
    db.save_score(conn, Score(high, 95, "yes", [], [], "m"))
    scores = [r["score"] for r in db.ranked(conn)]
    assert scores == [95, 40]


def test_ranked_decodes_json_lists(conn):
    job_id = db.upsert_job(conn, job())
    db.save_score(conn, Score(job_id, 80, "ok", ["Java", "Kafka"], ["Go"], "m"))
    row = db.ranked(conn)[0]
    assert row["matches"] == ["Java", "Kafka"]
    assert row["gaps"] == ["Go"]
```

- [ ] **Step 5: Run test to verify it fails**

Run: `uv run pytest tests/test_db.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'pilot.db'`

- [ ] **Step 6: Implement db.py**

```python
import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent.parent / "pilot.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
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

CREATE TABLE IF NOT EXISTS scores (
  job_id     INTEGER PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE,
  score      INTEGER NOT NULL,
  verdict    TEXT NOT NULL,
  matches    TEXT NOT NULL,
  gaps       TEXT NOT NULL,
  model      TEXT NOT NULL,
  scored_at  TEXT NOT NULL
);
"""


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(path=None):
    conn = sqlite3.connect(str(path or DB_PATH))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    return conn


def content_hash(job):
    payload = f"{job.title}\n{job.jd_text or ''}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def upsert_job(conn, job):
    digest = content_hash(job)
    stamp = now()
    row = conn.execute(
        "SELECT id, content_hash FROM jobs WHERE source = ? AND source_id = ?",
        (job.source, job.source_id),
    ).fetchone()

    if row is None:
        cursor = conn.execute(
            "INSERT INTO jobs (source, source_id, company, title, location, url,"
            " posted_at, jd_text, content_hash, fetched_at, first_seen_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (job.source, job.source_id, job.company, job.title, job.location,
             job.url, job.posted_at, job.jd_text, digest, stamp, stamp),
        )
        conn.commit()
        return cursor.lastrowid

    job_id = row["id"]
    if row["content_hash"] != digest:
        conn.execute("DELETE FROM scores WHERE job_id = ?", (job_id,))
    conn.execute(
        "UPDATE jobs SET company = ?, title = ?, location = ?, url = ?,"
        " posted_at = ?, jd_text = ?, content_hash = ?, fetched_at = ?"
        " WHERE id = ?",
        (job.company, job.title, job.location, job.url, job.posted_at,
         job.jd_text, digest, stamp, job_id),
    )
    conn.commit()
    return job_id


def unscored_jobs(conn):
    return conn.execute(
        "SELECT j.* FROM jobs j LEFT JOIN scores s ON s.job_id = j.id"
        " WHERE s.job_id IS NULL"
    ).fetchall()


def all_jobs(conn):
    return conn.execute("SELECT * FROM jobs").fetchall()


def save_score(conn, score):
    conn.execute(
        "INSERT OR REPLACE INTO scores"
        " (job_id, score, verdict, matches, gaps, model, scored_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (score.job_id, score.score, score.verdict, json.dumps(score.matches),
         json.dumps(score.gaps), score.model, now()),
    )
    conn.commit()


def ranked(conn):
    rows = conn.execute(
        "SELECT j.*, s.score, s.verdict, s.matches, s.gaps"
        " FROM scores s JOIN jobs j ON j.id = s.job_id"
        " ORDER BY s.score DESC, j.posted_at DESC"
    ).fetchall()
    return [_decode(r) for r in rows]


def counts(conn):
    total = conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
    scored = conn.execute("SELECT COUNT(*) FROM scores").fetchone()[0]
    today = datetime.now(timezone.utc).date().isoformat()
    fresh = conn.execute(
        "SELECT COUNT(*) FROM jobs WHERE first_seen_at LIKE ?", (f"{today}%",)
    ).fetchone()[0]
    return {"total": total, "scored": scored, "new_today": fresh}


def _decode(row):
    data = dict(row)
    data["matches"] = json.loads(data["matches"])
    data["gaps"] = json.loads(data["gaps"])
    return data
```

- [ ] **Step 7: Run tests to verify they pass**

Run: `uv run pytest tests/test_db.py -v`
Expected: 7 passed

- [ ] **Step 8: Commit**

```bash
git add pyproject.toml .gitignore .env.example pilot/ tests/test_db.py
git commit -m "feat: project scaffold, models, and sqlite layer"
```

---

### Task 2: Filter rules

This is where real logic bugs will live. Test it hardest.

**Files:**
- Create: `pilot/filter.py`
- Test: `tests/test_filter.py`

**Interfaces:**
- Consumes: `Job` from Task 1.
- Produces: `normalize_title(str) -> str`; `normalize_company(str) -> str`; `location_ok(str|None) -> bool`; `seniority_ok(str) -> bool`; `function_ok(str) -> bool`; `company_ok(str) -> bool`; `is_fresh(str|None, today: date, max_age_days=21) -> bool`; `apply_rules(list[Job], today: date) -> tuple[list[Job], list[tuple[Job, str]]]` returning `(survivors, rejections)`.

- [ ] **Step 1: Write the failing test**

`tests/test_filter.py`:

```python
from datetime import date

from pilot import filter as f
from pilot.models import Job

TODAY = date(2026, 7, 25)


def job(**kw):
    base = dict(
        source="greenhouse",
        source_id="1",
        company="Razorpay",
        title="Senior Backend Engineer",
        url="https://example.com/1",
        location="Bengaluru",
        posted_at="2026-07-20",
        jd_text="Kafka",
    )
    base.update(kw)
    return Job(**base)


def test_normalize_title_strips_req_ids_and_punctuation():
    assert f.normalize_title("Senior Backend Engineer (REQ-1234)") == "senior backend engineer"
    assert f.normalize_title("Senior  Backend   Engineer!") == "senior backend engineer"
    assert f.normalize_title("SDE - 2, Payments") == "sde 2 payments"


def test_normalize_company_ignores_suffixes():
    assert f.normalize_company("Razorpay Software Private Limited") == "razorpay software"
    assert f.normalize_company("Postman, Inc.") == "postman"


def test_location_accepts_target_cities_and_spellings():
    for value in ["Bengaluru", "Bangalore", "BLR", "Hyderabad", "Secunderabad",
                  "Bengaluru, India", "Hyderabad / Bangalore"]:
        assert f.location_ok(value), value


def test_location_accepts_india_remote_only():
    assert f.location_ok("Remote - India")
    assert not f.location_ok("Remote")
    assert not f.location_ok("Remote - US")


def test_location_rejects_other_cities_and_missing():
    for value in ["Pune", "Gurugram", "Mumbai", "Chennai", "Singapore", "Malaysia", None, ""]:
        assert not f.location_ok(value), value


def test_seniority_accepts_target_levels():
    for title in ["Senior Software Engineer", "Sr. Backend Engineer", "Staff Engineer",
                  "Principal Engineer", "Lead Backend Engineer", "SDE-2", "SDE 3",
                  "Software Engineer II", "SWE III", "Member of Technical Staff"]:
        assert f.seniority_ok(title), title


def test_seniority_rejects_wrong_levels():
    for title in ["Software Engineer Intern", "Junior Developer", "Associate Engineer",
                  "Fresher Trainee", "Engineering Manager", "Director of Engineering",
                  "SDE-1", "Software Engineer I", "Solutions Architect", "VP Engineering"]:
        assert not f.seniority_ok(title), title


def test_seniority_does_not_confuse_swe_i_with_swe_ii():
    assert f.seniority_ok("SWE II")
    assert not f.seniority_ok("SWE I")


def test_function_rejects_non_backend_roles():
    for title in ["Senior Frontend Engineer", "Senior React Developer", "Senior Android Engineer",
                  "Senior iOS Engineer", "Senior QA Engineer", "Senior SDET",
                  "Senior Data Analyst", "Senior Support Engineer",
                  "Senior Solutions Engineer", "Senior Technical Writer"]:
        assert not f.function_ok(title), title


def test_function_accepts_backend_and_platform_roles():
    for title in ["Senior Backend Engineer", "Staff Platform Engineer",
                  "Senior Infrastructure Engineer", "Senior Software Engineer",
                  "Senior Full Stack Engineer", "Staff Engineer, Distributed Systems"]:
        assert f.function_ok(title), title


def test_company_blocklist_catches_service_firms():
    for name in ["TCS", "Tata Consultancy Services", "Infosys", "Wipro Limited",
                 "Cognizant", "Accenture", "Capgemini", "HCLTech", "Tech Mahindra",
                 "LTIMindtree", "YASH Technologies", "CGI", "Virtusa", "Persistent Systems"]:
        assert not f.company_ok(name), name


def test_company_allows_product_companies():
    for name in ["Razorpay", "PhonePe", "Postman", "Zerodha", "Freshworks", "Meesho"]:
        assert f.company_ok(name), name


def test_freshness_window():
    assert f.is_fresh("2026-07-25", TODAY)
    assert f.is_fresh("2026-07-05", TODAY)
    assert not f.is_fresh("2026-07-03", TODAY)
    assert not f.is_fresh("2025-09-24", TODAY)


def test_missing_posted_date_is_kept():
    assert f.is_fresh(None, TODAY)


def test_apply_rules_dedupes_same_company_and_title():
    jobs = [
        job(source_id="1", posted_at="2026-07-10"),
        job(source_id="2", title="Senior Backend Engineer (REQ-99)", posted_at="2026-07-20"),
    ]
    survivors, _ = f.apply_rules(jobs, TODAY)
    assert len(survivors) == 1
    assert survivors[0].posted_at == "2026-07-20"


def test_apply_rules_reports_rejection_reasons():
    jobs = [
        job(source_id="1", location="Pune"),
        job(source_id="2", title="Junior Developer"),
        job(source_id="3", company="Infosys"),
        job(source_id="4", posted_at="2026-01-01"),
        job(source_id="5", title="Senior Frontend Engineer"),
        job(source_id="6"),
    ]
    survivors, rejections = f.apply_rules(jobs, TODAY)
    assert len(survivors) == 1
    reasons = {j.source_id: reason for j, reason in rejections}
    assert reasons["1"] == "location"
    assert reasons["2"] == "seniority"
    assert reasons["3"] == "company"
    assert reasons["4"] == "stale"
    assert reasons["5"] == "function"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_filter.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'pilot.filter'`

- [ ] **Step 3: Implement filter.py**

```python
import re
from datetime import date, timedelta

CITY_RE = re.compile(r"\b(hyderabad|secunderabad|hyd|bengaluru|bangalore|blr)\b", re.I)
REMOTE_RE = re.compile(r"\bremote\b", re.I)
INDIA_RE = re.compile(r"\bindia\b", re.I)

SENIOR_RE = re.compile(
    r"(\bsenior\b|\bsr\.?\b|\bstaff\b|\bprincipal\b|\blead\b"
    r"|\bsde[\s\-]?[23]\b|\bswe[\s\-]?(?:ii|iii)\b"
    r"|\bsoftware engineer[\s\-]?(?:ii|iii)\b"
    r"|\bmember of technical staff\b|\bmts\b)",
    re.I,
)
EXCLUDE_LEVEL_RE = re.compile(
    r"(\bintern\b|\binternship\b|\bjunior\b|\bjr\.?\b|\bassociate\b|\bfresher\b"
    r"|\btrainee\b|\bgraduate\b|\bentry[\s\-]level\b|\bsde[\s\-]?1\b"
    r"|\bswe[\s\-]?i\b|\bsoftware engineer[\s\-]?i\b"
    r"|\bmanager\b|\bdirector\b|\bvp\b|\bvice president\b|\bhead of\b"
    r"|\bchief\b|\barchitect\b)",
    re.I,
)
EXCLUDE_FUNCTION_RE = re.compile(
    r"(\bfront[\s\-]?end\b|\bui engineer\b|\breact\b|\bangular\b|\bvue\b"
    r"|\bandroid\b|\bios\b|\bmobile\b|\bflutter\b"
    r"|\bqa\b|\bsdet\b|\btest engineer\b|\bautomation engineer\b"
    r"|\bdata analyst\b|\bbusiness analyst\b|\bsupport engineer\b"
    r"|\bsolutions? engineer\b|\bsales engineer\b|\bpresales\b"
    r"|\bdeveloper advocate\b|\bdevrel\b|\btechnical writer\b|\bdesigner\b)",
    re.I,
)

SERVICE_COMPANIES = {
    "tcs", "tata consultancy", "infosys", "wipro", "cognizant", "accenture",
    "capgemini", "hcl", "hcltech", "tech mahindra", "lti", "ltimindtree",
    "mindtree", "mphasis", "yash", "cgi", "virtusa", "ust", "ust global",
    "persistent", "hexaware", "zensar", "birlasoft", "coforge", "nagarro",
    "happiest minds", "sonata", "cybage", "quest global", "igate", "syntel",
    "randstad", "adecco", "collabera", "insight global", "robert half",
    "michael page", "abc consultants", "teamlease", "quess",
}

COMPANY_SUFFIXES = re.compile(
    r"\b(private|pvt|limited|ltd|inc|incorporated|llc|llp|corporation|corp|"
    r"technologies|technology|solutions|labs|india)\b",
    re.I,
)


def normalize_title(title):
    text = re.sub(r"\(.*?\)|\[.*?\]", " ", title or "")
    text = re.sub(r"\b(req|job|id)[\s\-#]*\d+\b", " ", text, flags=re.I)
    text = re.sub(r"[^a-z0-9\s]", " ", text.lower())
    return re.sub(r"\s+", " ", text).strip()


def normalize_company(name):
    text = re.sub(r"[^a-z0-9\s]", " ", (name or "").lower())
    text = COMPANY_SUFFIXES.sub(" ", text)
    return re.sub(r"\s+", " ", text).strip()


def location_ok(location):
    if not location:
        return False
    if CITY_RE.search(location):
        return True
    return bool(REMOTE_RE.search(location) and INDIA_RE.search(location))


def seniority_ok(title):
    if EXCLUDE_LEVEL_RE.search(title or ""):
        return False
    return bool(SENIOR_RE.search(title or ""))


def function_ok(title):
    return not EXCLUDE_FUNCTION_RE.search(title or "")


def company_ok(company):
    normalized = normalize_company(company)
    if not normalized:
        return False
    return not any(
        normalized == blocked or normalized.startswith(blocked + " ")
        or blocked in normalized.split()
        for blocked in SERVICE_COMPANIES
    )


def is_fresh(posted_at, today, max_age_days=21):
    if not posted_at:
        return True
    try:
        posted = date.fromisoformat(posted_at[:10])
    except ValueError:
        return True
    return posted >= today - timedelta(days=max_age_days)


RULES = [
    ("location", lambda j, today: location_ok(j.location)),
    ("seniority", lambda j, today: seniority_ok(j.title)),
    ("function", lambda j, today: function_ok(j.title)),
    ("company", lambda j, today: company_ok(j.company)),
    ("stale", lambda j, today: is_fresh(j.posted_at, today)),
]


def apply_rules(jobs, today):
    survivors = []
    rejections = []
    for job in _dedupe(jobs):
        reason = next((name for name, rule in RULES if not rule(job, today)), None)
        if reason:
            rejections.append((job, reason))
        else:
            survivors.append(job)
    return survivors, rejections


def _dedupe(jobs):
    best = {}
    for job in jobs:
        key = (normalize_company(job.company), normalize_title(job.title))
        current = best.get(key)
        if current is None or (job.posted_at or "") > (current.posted_at or ""):
            best[key] = job
    return list(best.values())
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_filter.py -v`
Expected: 16 passed. If `test_company_blocklist_catches_service_firms` fails on a
specific name, add that name to `SERVICE_COMPANIES` rather than loosening the matcher.

- [ ] **Step 5: Commit**

```bash
git add pilot/filter.py tests/test_filter.py
git commit -m "feat: filter rules for location, seniority, function, company, freshness"
```

---

### Task 3: Greenhouse source and registry

**Files:**
- Create: `pilot/sources/__init__.py`, `pilot/sources/greenhouse.py`
- Test: `tests/test_greenhouse.py`, `tests/fixtures/greenhouse.json`

**Interfaces:**
- Consumes: `Job` from Task 1.
- Produces: `greenhouse.strip_html(str|None) -> str`; `greenhouse.parse(payload: dict, company: str) -> list[Job]`; `greenhouse.fetch(token: str, company: str) -> list[Job]`; `sources.ATS` registry dict.

- [ ] **Step 1: Capture a real fixture**

```bash
mkdir -p tests/fixtures
curl -s "https://boards-api.greenhouse.io/v1/boards/razorpaysoftwareprivatelimited/jobs?content=true" \
  | uv run python -c "import json,sys; d=json.load(sys.stdin); d['jobs']=d['jobs'][:3]; print(json.dumps(d, indent=1))" \
  > tests/fixtures/greenhouse.json
```

- [ ] **Step 2: Write the failing test**

`tests/test_greenhouse.py`:

```python
import json
from pathlib import Path

from pilot.sources import greenhouse

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "greenhouse.json").read_text())


def test_strip_html_unescapes_then_removes_tags():
    raw = "&lt;p&gt;Build &amp;amp; scale&lt;/p&gt;&lt;p&gt;Kafka&lt;/p&gt;"
    assert greenhouse.strip_html(raw) == "Build & scale\n\nKafka"


def test_strip_html_turns_breaks_into_newlines():
    assert greenhouse.strip_html("&lt;p&gt;a&lt;br/&gt;b&lt;/p&gt;") == "a\nb"


def test_strip_html_handles_none_and_empty():
    assert greenhouse.strip_html(None) == ""
    assert greenhouse.strip_html("") == ""


def test_parse_maps_every_required_field():
    jobs = greenhouse.parse(FIXTURE, "Razorpay")
    assert jobs
    for job in jobs:
        assert job.source == "greenhouse"
        assert job.company == "Razorpay"
        assert job.source_id
        assert job.title
        assert job.url.startswith("http")


def test_parse_extracts_location_and_date():
    job = greenhouse.parse(FIXTURE, "Razorpay")[0]
    assert job.location
    assert job.posted_at is None or len(job.posted_at) == 10


def test_parse_produces_readable_jd_text():
    job = greenhouse.parse(FIXTURE, "Razorpay")[0]
    assert len(job.jd_text) > 200
    assert "<p>" not in job.jd_text
    assert "&lt;" not in job.jd_text


def test_parse_of_empty_board_returns_nothing():
    assert greenhouse.parse({"jobs": []}, "Nobody") == []
```

- [ ] **Step 3: Run test to verify it fails**

Run: `uv run pytest tests/test_greenhouse.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'pilot.sources'`

- [ ] **Step 4: Implement greenhouse.py**

```python
import html
import re

import httpx

from ..models import Job

BOARD_URL = "https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true"
BREAK_RE = re.compile(r"<br\s*/?>", re.I)
BLOCK_END_RE = re.compile(r"</(p|div|li|h[1-6]|tr)>", re.I)
TAG_RE = re.compile(r"<[^>]+>")


def strip_html(raw):
    if not raw:
        return ""
    text = html.unescape(raw)
    text = BREAK_RE.sub("\n", text)
    text = BLOCK_END_RE.sub("\n\n", text)
    text = TAG_RE.sub("", text)
    text = html.unescape(text)
    text = re.sub(r"[ \t]+", " ", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def parse(payload, company):
    jobs = []
    for entry in payload.get("jobs", []):
        published = entry.get("first_published") or entry.get("updated_at") or ""
        jobs.append(
            Job(
                source="greenhouse",
                source_id=str(entry["id"]),
                company=company,
                title=entry["title"],
                location=(entry.get("location") or {}).get("name"),
                url=entry["absolute_url"],
                posted_at=published[:10] or None,
                jd_text=strip_html(entry.get("content")),
            )
        )
    return jobs


def fetch(token, company):
    response = httpx.get(BOARD_URL.format(token=token), timeout=20.0,
                         follow_redirects=True)
    response.raise_for_status()
    return parse(response.json(), company)
```

`pilot/sources/__init__.py`:

```python
from . import greenhouse

ATS = {"greenhouse": greenhouse.fetch}
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `uv run pytest tests/test_greenhouse.py -v`
Expected: 7 passed

- [ ] **Step 6: Commit**

```bash
git add pilot/sources/ tests/test_greenhouse.py tests/fixtures/greenhouse.json
git commit -m "feat: greenhouse source with html stripping"
```

---

### Task 4: Lever and Ashby sources

**Files:**
- Create: `pilot/sources/lever.py`, `pilot/sources/ashby.py`
- Modify: `pilot/sources/__init__.py`
- Test: `tests/test_lever.py`, `tests/test_ashby.py`, `tests/fixtures/lever.json`, `tests/fixtures/ashby.json`

**Interfaces:**
- Consumes: `greenhouse.strip_html` from Task 3, `Job` from Task 1.
- Produces: `lever.parse(payload: list, company: str) -> list[Job]`; `lever.fetch(token, company)`; `ashby.parse(payload: dict, company: str) -> list[Job]`; `ashby.fetch(token, company)`; `ATS` gains `"lever"` and `"ashby"` keys.

- [ ] **Step 1: Capture fixtures**

Find one working token per ATS, then save trimmed payloads:

```bash
for t in netflix palantir; do
  code=$(curl -s -o /tmp/lv.json -w "%{http_code}" "https://api.lever.co/v0/postings/$t?mode=json")
  echo "$code $t"
done
uv run python -c "
import json
d=json.load(open('/tmp/lv.json'))[:3]
open('tests/fixtures/lever.json','w').write(json.dumps(d, indent=1))
"

curl -s "https://api.ashbyhq.com/posting-api/job-board/ramp" \
  | uv run python -c "import json,sys; d=json.load(sys.stdin); d['jobs']=d['jobs'][:3]; print(json.dumps(d, indent=1))" \
  > tests/fixtures/ashby.json
```

- [ ] **Step 2: Write the failing tests**

`tests/test_lever.py`:

```python
import json
from pathlib import Path

from pilot.sources import lever

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "lever.json").read_text())


def test_parse_maps_required_fields():
    jobs = lever.parse(FIXTURE, "Acme")
    assert jobs
    for job in jobs:
        assert job.source == "lever"
        assert job.company == "Acme"
        assert job.source_id
        assert job.title
        assert job.url.startswith("http")


def test_parse_converts_epoch_millis_to_iso_date():
    assert lever.epoch_to_date(1753401600000) == "2026-07-25"
    assert lever.epoch_to_date(None) is None
    assert lever.epoch_to_date(0) is None


def test_parse_prefers_plain_description():
    payload = [{
        "id": "abc",
        "text": "Senior Backend Engineer",
        "categories": {"location": "Bengaluru"},
        "hostedUrl": "https://jobs.lever.co/acme/abc",
        "createdAt": 1753401600000,
        "descriptionPlain": "Plain text body",
        "description": "<p>HTML body</p>",
    }]
    assert lever.parse(payload, "Acme")[0].jd_text == "Plain text body"


def test_parse_falls_back_to_stripped_html():
    payload = [{
        "id": "abc",
        "text": "Senior Backend Engineer",
        "categories": {"location": "Bengaluru"},
        "hostedUrl": "https://jobs.lever.co/acme/abc",
        "createdAt": 1753401600000,
        "description": "<p>HTML body</p>",
    }]
    assert lever.parse(payload, "Acme")[0].jd_text == "HTML body"


def test_parse_handles_missing_categories():
    payload = [{"id": "a", "text": "Senior Backend Engineer",
                "hostedUrl": "https://x/y", "createdAt": None}]
    assert lever.parse(payload, "Acme")[0].location is None


def test_parse_of_empty_board_returns_nothing():
    assert lever.parse([], "Nobody") == []
```

`tests/test_ashby.py`:

```python
import json
from pathlib import Path

from pilot.sources import ashby

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "ashby.json").read_text())


def test_parse_maps_required_fields():
    jobs = ashby.parse(FIXTURE, "Acme")
    assert jobs
    for job in jobs:
        assert job.source == "ashby"
        assert job.company == "Acme"
        assert job.source_id
        assert job.title
        assert job.url.startswith("http")


def test_parse_truncates_published_timestamp_to_date():
    payload = {"jobs": [{
        "id": "1", "title": "Senior Backend Engineer", "location": "Bengaluru",
        "jobUrl": "https://jobs.ashbyhq.com/acme/1",
        "publishedAt": "2026-07-20T10:00:00.000Z",
        "descriptionPlain": "body",
    }]}
    assert ashby.parse(payload, "Acme")[0].posted_at == "2026-07-20"


def test_parse_falls_back_to_stripped_html_description():
    payload = {"jobs": [{
        "id": "1", "title": "Senior Backend Engineer", "location": "Bengaluru",
        "jobUrl": "https://jobs.ashbyhq.com/acme/1",
        "publishedAt": "2026-07-20T10:00:00.000Z",
        "descriptionHtml": "<p>HTML body</p>",
    }]}
    assert ashby.parse(payload, "Acme")[0].jd_text == "HTML body"


def test_parse_of_empty_board_returns_nothing():
    assert ashby.parse({"jobs": []}, "Nobody") == []
```

- [ ] **Step 3: Run tests to verify they fail**

Run: `uv run pytest tests/test_lever.py tests/test_ashby.py -v`
Expected: FAIL with `ImportError: cannot import name 'lever'`

- [ ] **Step 4: Implement lever.py**

```python
from datetime import datetime, timezone

import httpx

from ..models import Job
from .greenhouse import strip_html

POSTINGS_URL = "https://api.lever.co/v0/postings/{token}?mode=json"


def epoch_to_date(value):
    if not value:
        return None
    return datetime.fromtimestamp(value / 1000, tz=timezone.utc).date().isoformat()


def parse(payload, company):
    jobs = []
    for entry in payload:
        body = entry.get("descriptionPlain") or strip_html(entry.get("description"))
        jobs.append(
            Job(
                source="lever",
                source_id=str(entry["id"]),
                company=company,
                title=entry["text"],
                location=(entry.get("categories") or {}).get("location"),
                url=entry.get("hostedUrl") or entry.get("applyUrl") or "",
                posted_at=epoch_to_date(entry.get("createdAt")),
                jd_text=body,
            )
        )
    return jobs


def fetch(token, company):
    response = httpx.get(POSTINGS_URL.format(token=token), timeout=20.0,
                         follow_redirects=True)
    response.raise_for_status()
    return parse(response.json(), company)
```

- [ ] **Step 5: Implement ashby.py**

```python
import httpx

from ..models import Job
from .greenhouse import strip_html

BOARD_URL = "https://api.ashbyhq.com/posting-api/job-board/{token}"


def parse(payload, company):
    jobs = []
    for entry in payload.get("jobs", []):
        body = entry.get("descriptionPlain") or strip_html(entry.get("descriptionHtml"))
        published = entry.get("publishedAt") or entry.get("updatedAt") or ""
        jobs.append(
            Job(
                source="ashby",
                source_id=str(entry["id"]),
                company=company,
                title=entry["title"],
                location=entry.get("location"),
                url=entry.get("jobUrl") or entry.get("applyUrl") or "",
                posted_at=published[:10] or None,
                jd_text=body,
            )
        )
    return jobs


def fetch(token, company):
    response = httpx.get(BOARD_URL.format(token=token), timeout=20.0,
                         follow_redirects=True)
    response.raise_for_status()
    return parse(response.json(), company)
```

- [ ] **Step 6: Update the registry**

`pilot/sources/__init__.py`:

```python
from . import ashby, greenhouse, lever

ATS = {
    "greenhouse": greenhouse.fetch,
    "lever": lever.fetch,
    "ashby": ashby.fetch,
}
```

- [ ] **Step 7: Run tests to verify they pass**

Run: `uv run pytest tests/test_lever.py tests/test_ashby.py -v`
Expected: 10 passed

- [ ] **Step 8: Commit**

```bash
git add pilot/sources/ tests/test_lever.py tests/test_ashby.py tests/fixtures/
git commit -m "feat: lever and ashby sources"
```

---

### Task 5: Bootstrap companies.yaml

**Files:**
- Create: `scripts/probe_boards.py`, `companies.yaml`

**Interfaces:**
- Consumes: `ATS` registry from Task 4.
- Produces: `companies.yaml` — a list of `{name, ats, token}` mappings loaded by Task 8.

- [ ] **Step 1: Write the probe script**

`scripts/probe_boards.py`:

```python
import sys

import httpx
import yaml

CANDIDATES = [
    "razorpay", "razorpaysoftwareprivatelimited", "phonepe", "swiggy", "zomato",
    "meesho", "cred", "groww", "zerodha", "postman", "freshworks", "browserstack",
    "hasura", "chargebee", "clevertap", "mindtickle", "innovaccer", "darwinbox",
    "whatfix", "zeta", "zetasuite", "juspay", "setu", "m2p", "decentro", "cashfree",
    "pinelabs", "paytm", "policybazaar", "acko", "digit", "navi", "slice", "jupiter",
    "khatabook", "dukaan", "zepto", "blinkit", "licious", "urbancompany", "rapido",
    "porter", "delhivery", "shiprocket", "unacademy", "byjus", "vedantu", "physicswallah",
    "scaler", "interviewbit", "sprinklr", "gupshup", "exotel", "knowlarity", "haptik",
    "yellowai", "uniphore", "observeai", "atlan", "sarvam", "krutrim", "fractal",
    "dream11", "mpl", "gamesbeyond", "nykaa", "lenskart", "boat", "bluestone",
    "healthifyme", "practo", "pharmeasy", "tatadigital", "flipkart", "myntra",
    "wakefit", "arzooo", "moglix", "udaan", "zetwerk", "infra-market", "apnamart",
]

ENDPOINTS = {
    "greenhouse": "https://boards-api.greenhouse.io/v1/boards/{t}/jobs",
    "lever": "https://api.lever.co/v0/postings/{t}?mode=json",
    "ashby": "https://api.ashbyhq.com/posting-api/job-board/{t}",
}


def count(payload):
    if isinstance(payload, list):
        return len(payload)
    return len(payload.get("jobs", []))


def probe(token):
    for ats, template in ENDPOINTS.items():
        try:
            response = httpx.get(template.format(t=token), timeout=12.0,
                                 follow_redirects=True)
        except httpx.HTTPError:
            continue
        if response.status_code != 200:
            continue
        try:
            total = count(response.json())
        except ValueError:
            continue
        if total > 0:
            return ats, total
    return None, 0


def main():
    found = []
    for token in CANDIDATES:
        ats, total = probe(token)
        if ats:
            found.append({"name": token, "ats": ats, "token": token})
            print(f"  HIT  {token:32} {ats:11} {total} jobs", file=sys.stderr)
        else:
            print(f"  --   {token}", file=sys.stderr)
    print(yaml.safe_dump(found, sort_keys=False))


if __name__ == "__main__":
    main()
```

- [ ] **Step 2: Run the probe and save results**

```bash
mkdir -p scripts
uv run python scripts/probe_boards.py > companies.yaml
```

- [ ] **Step 3: Clean up the generated file by hand**

Fix the `name` fields to proper display names (`razorpaysoftwareprivatelimited` → `Razorpay`). The `token` must stay exactly as probed. Delete any hit that is obviously not an Indian product company.

- [ ] **Step 4: Verify the file loads and every entry has a known ATS**

Run:

```bash
uv run python -c "
import yaml
from pilot.sources import ATS
rows = yaml.safe_load(open('companies.yaml'))
assert rows, 'companies.yaml is empty'
bad = [r for r in rows if r['ats'] not in ATS]
assert not bad, bad
missing = [r for r in rows if not r.get('name') or not r.get('token')]
assert not missing, missing
print(f'{len(rows)} companies, all valid')
"
```

Expected: a count printed with no assertion error.

- [ ] **Step 5: Commit**

```bash
git add scripts/probe_boards.py companies.yaml
git commit -m "feat: bootstrap companies.yaml from ats board probe"
```

---

### Task 6: Scorer

**Files:**
- Create: `pilot/scorer.py`
- Test: `tests/test_scorer.py`

**Interfaces:**
- Consumes: `Score` from Task 1.
- Produces: `scorer.system_blocks() -> list[dict]`; `scorer.build_client() -> tuple[client, model_name]`; `scorer.parse_response(text: str) -> dict`; `scorer.score_one(client, model, jd_text) -> dict`; `scorer.score_all(conn, jobs) -> int` returning the number scored.

- [ ] **Step 1: Write the failing test**

`tests/test_scorer.py`:

```python
import pytest

from pilot import scorer


def test_system_prefix_is_one_cached_block():
    blocks = scorer.system_blocks()
    assert len(blocks) == 1
    assert blocks[0]["cache_control"] == {"type": "ephemeral"}


def test_system_prefix_clears_the_2048_token_cache_minimum():
    text = scorer.system_blocks()[0]["text"]
    assert len(text) > 8200, (
        f"prefix is {len(text)} chars; Opus 4.7 needs >2048 tokens (~8200 chars) "
        "or prompt caching silently will not engage"
    )


def test_system_prefix_contains_profile_rubric_and_examples():
    text = scorer.system_blocks()[0]["text"]
    for marker in ["Kubernetes", "Kafka", "Hyderabad", "Bengaluru", "0-100", "EXAMPLE"]:
        assert marker in text, marker


def test_parse_response_reads_clean_json():
    payload = '{"score": 88, "verdict": "strong", "matches": ["Kafka"], "gaps": []}'
    assert scorer.parse_response(payload)["score"] == 88


def test_parse_response_recovers_json_from_surrounding_prose():
    payload = 'Here you go:\n```json\n{"score": 70, "verdict": "ok", "matches": [], "gaps": []}\n```'
    assert scorer.parse_response(payload)["score"] == 70


def test_parse_response_clamps_out_of_range_scores():
    assert scorer.parse_response('{"score": 140, "verdict": "x"}')["score"] == 100
    assert scorer.parse_response('{"score": -5, "verdict": "x"}')["score"] == 0


def test_parse_response_defaults_missing_lists():
    result = scorer.parse_response('{"score": 50, "verdict": "x"}')
    assert result["matches"] == []
    assert result["gaps"] == []


def test_parse_response_raises_on_unparseable_text():
    with pytest.raises(ValueError):
        scorer.parse_response("no json here at all")


def test_request_kwargs_omit_parameters_that_400_on_opus_4_7():
    kwargs = scorer.request_kwargs("model-x", "a job description")
    for banned in ("temperature", "top_p", "top_k", "thinking"):
        assert banned not in kwargs, banned
    assert kwargs["output_config"]["effort"] == "low"
    assert kwargs["output_config"]["format"]["type"] == "json_schema"


def test_request_kwargs_truncates_very_long_descriptions():
    kwargs = scorer.request_kwargs("model-x", "x" * 100_000)
    assert len(kwargs["messages"][0]["content"]) <= 20_000
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_scorer.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'pilot.scorer'`

- [ ] **Step 3: Implement scorer.py**

The `PROFILE + RUBRIC + EXAMPLES` string must exceed ~8200 characters or prompt caching
silently will not engage on Opus 4.7. Expand the worked examples until the test in Step 1
passes — that test is the guardrail.

```python
import json
import os
import re
from concurrent.futures import ThreadPoolExecutor

from .models import Score

PROFILE = """
You are ranking job descriptions for one specific engineer. Here is his profile.

Sai Lohith Seeram, Senior Software Engineer, based in Hyderabad, India.
Roughly six years of experience, currently serving notice, actively interviewing.

EXPERIENCE
- Zeta, Senior Software Engineer, Aug 2024 to present. Built an AI-powered flow
  diagnosis platform: automated root-cause analysis over metrics, traces and logs;
  intelligent trace sampling that cut volume by 80 percent; parallel data fetching
  that improved diagnosis response times 5x. Built NEO, a multi-modal AI agent
  orchestration platform: core orchestration engine managing agent lifecycle,
  reasoning and tool execution; WebSocket streaming for real-time reasoning at
  sub-100ms latency; 45+ tools integrated over MCP with A2A protocol support;
  hybrid RAG over OpenSearch k-NN and pgvector that cut hallucinations 40 percent;
  35 percent cost savings through prompt routing to lighter models. Building
  FlowSense, a service mesh observability platform: adaptive anomaly detection with
  a multi-strategy ensemble (z-score, seasonal STL, rate-of-change), automatic
  service topology discovery from Jaeger traces, blast-radius calculation via
  reverse BFS over the topology graph, multi-window SLO burn-rate engine with error
  budget policies, and capacity forecasting with Prophet.
- Altimetrik working with PayPal, Software Development Engineer, Jul 2022 to Aug 2024.
  Built Jeeves, a Kubernetes-native operational automation platform turning manual
  runbooks into executable Jupyter notebooks for zero-touch alert auto-resolution.
  CRD-based cookbook lifecycle management with Helm charts and virtual environment
  provisioning via Kubernetes operators. Execution engine integrating JFrog
  Artifactory with isolated Python virtualenvs, cell-by-cell notebook execution with
  HTML snapshots, and OpenSearch observability for audit trails. Fault-tolerant queue
  using PostgreSQL pessimistic row-level locking for concurrent processing, with
  PCI/non-PCI zone segregation and configurable retry strategies. Also built a
  multi-region health aggregation system: parallel processing across 10+ regions
  cutting aggregation cycle time 70 percent, 80 percent memory reduction through
  per-space processing, direct Prometheus pushgateway publishing, and a resilient
  network layer with retry interceptors.
- Tata Consultancy Services, Backend Engineer, Jul 2019 to Jul 2022. Migrated a
  monolithic Java application to microservices, cutting deployment downtime 22
  percent. Introduced Kafka for event-driven architecture. Optimized Elasticsearch
  queries with custom tokenizers and relevance tuning. Built a fraud investigation
  platform with Spring Batch pipelines and an enterprise PDF generation system
  handling 2000+ page regulatory documents, moving LaTeX to Typst for 18x faster
  compilation, and redesigning S3 key schemas with partitioned prefixes for 10x
  throughput. Built job monitoring and SLA tracking for 20K+ scheduled jobs with
  Redis and Prometheus.

SKILLS
Languages and frameworks: Java, Python, C++, Spring Boot, Spring Batch, FastAPI,
Playwright.
Databases and storage: PostgreSQL, Elasticsearch, Redis, TimescaleDB, AWS Neptune.
Cloud and infrastructure: AWS, Kubernetes, Docker, Helm, Kafka, Prometheus, Jaeger,
Grafana.
AI and ML: RAG, MCP, UTCP, A2A, agentic harnesses.
Concepts: distributed systems, event-driven architecture, stream processing, LSM
storage, observability, SLOs.

EDUCATION
BE Computer Science, Gandhi Institute of Engineering and Technology, 2019, 8.3 CGPA.

WHAT HE IS LOOKING FOR
Senior or staff backend, platform, or infrastructure roles at product companies in
Hyderabad or Bengaluru, or India-remote. Strong preference for engineering-led
product companies over IT services and staffing firms. Domains that fit especially
well: fintech and payments, developer tooling, observability and infrastructure, and
AI or agent infrastructure.
"""

RUBRIC = """
TASK
You will be given one job description. Score how well it fits the engineer above on a
0-100 scale, then justify it in one sentence.

WEIGHTS
30 points, backend and platform depth. Does the role involve distributed systems,
real scale, data pipelines, infrastructure, or platform ownership? Or is it CRUD
work behind a framework? Reward evidence of scale, concurrency, reliability
engineering, and system design ownership.
25 points, stack overlap. Java or Spring, Python or FastAPI, Kubernetes, Kafka,
PostgreSQL, Elasticsearch, Redis, AWS, Prometheus, Grafana, Jaeger. Partial credit
for adjacent stacks he could pick up quickly, such as Go or gRPC. Do not reward a
JD that merely lists technologies in a keyword dump.
20 points, seniority fit. The scope should match about six years of experience:
senior or staff individual contributor with real ownership. Penalize roles that are
too junior, and penalize people-management roles, since he wants to stay hands-on.
15 points, domain adjacency. Fintech and payments, observability and monitoring,
developer tooling and internal platforms, AI or agent infrastructure. These match
his direct experience.
10 points, company quality. Product companies with real engineering culture score
well. IT services firms, staffing agencies, and body-shopping consultancies score
zero here.

CRITICAL SCORING INSTRUCTION
Many job descriptions name-drop technologies without describing any real scale or
ownership. When a JD lists Kafka or Kubernetes but never describes throughput,
system design responsibility, or ownership of a service, treat it as a keyword dump.
Score it low on backend depth and say so explicitly in the gaps list. Be skeptical
and be strict. A score above 85 should be rare and should mean this role is worth
dropping other plans to apply for today.

OUTPUT
Return an object with exactly these fields.
score: integer 0-100.
verdict: one sentence, at most 25 words, explaining the score in plain language.
matches: 2 to 5 short phrases naming what genuinely lines up. Keep each under 5
words, for example "Kafka at scale" or "fintech domain".
gaps: 0 to 4 short phrases naming what does not line up. Keep each under 5 words,
for example "Go-first team" or "no scale signal".
"""

EXAMPLES = """
EXAMPLE 1
Job description: Senior Backend Engineer, Payments Infrastructure, Bengaluru. Own
the ledger service processing 40,000 transactions per second. Design idempotent
settlement flows across regions. Java, Spring Boot, Kafka, PostgreSQL, Kubernetes.
You will own reliability targets and participate in on-call for the payments core.
Expected output:
{"score": 94, "verdict": "Direct hit: payments infrastructure at real scale on his exact stack, with senior ownership.", "matches": ["Kafka at scale", "Java and Spring", "fintech payments", "service ownership"], "gaps": []}

EXAMPLE 2
Job description: Software Engineer II, Bengaluru. Join our fast-paced team building
web applications. Experience with Java, Kafka, Kubernetes, React, MongoDB, Angular,
Jenkins, and Docker required. Work on exciting projects for global clients across
banking and retail domains. Immediate joiners preferred.
Expected output:
{"score": 28, "verdict": "Keyword-dump JD with client-project framing and no scale or ownership signal.", "matches": ["Java listed", "Kubernetes listed"], "gaps": ["no scale signal", "services-style role", "frontend mixed in", "no ownership described"]}

EXAMPLE 3
Job description: Staff Software Engineer, Observability Platform, Hyderabad. Build
the metrics and tracing pipeline ingesting 2 million spans per second. Design
sampling strategies, own the query layer, and drive SLO tooling across engineering.
Go and Python. Prometheus, Jaeger, ClickHouse.
Expected output:
{"score": 90, "verdict": "Observability at scale in Hyderabad, matching his platform depth despite a Go-first stack.", "matches": ["observability platform", "tracing at scale", "SLO tooling", "staff-level scope"], "gaps": ["Go-first team"]}

EXAMPLE 4
Job description: Engineering Manager, Backend, Bengaluru. Lead a team of eight
engineers. Own hiring, performance reviews, and delivery for the core platform.
Expected output:
{"score": 22, "verdict": "People-management role; he wants to stay a hands-on senior individual contributor.", "matches": ["backend platform", "Bengaluru location"], "gaps": ["management not IC", "no hands-on coding"]}

EXAMPLE 5
Job description: Senior Software Engineer, Bengaluru. Build internal developer
tooling and CI systems used by 400 engineers. Python and Go. Kubernetes operators,
Helm, ArgoCD. You will own the build platform end to end.
Expected output:
{"score": 84, "verdict": "Developer tooling and Kubernetes operators map closely to his Jeeves platform work.", "matches": ["developer tooling", "Kubernetes operators", "platform ownership", "Python"], "gaps": ["Go-first team"]}
"""

SCORE_SCHEMA = {
    "type": "object",
    "properties": {
        "score": {"type": "integer"},
        "verdict": {"type": "string"},
        "matches": {"type": "array", "items": {"type": "string"}},
        "gaps": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["score", "verdict", "matches", "gaps"],
    "additionalProperties": False,
}

MAX_JD_CHARS = 20_000
JSON_RE = re.compile(r"\{.*\}", re.S)


def system_blocks():
    return [{
        "type": "text",
        "text": PROFILE + RUBRIC + EXAMPLES,
        "cache_control": {"type": "ephemeral"},
    }]


def request_kwargs(model, jd_text):
    return {
        "model": model,
        "max_tokens": 1024,
        "system": system_blocks(),
        "messages": [{"role": "user", "content": (jd_text or "")[:MAX_JD_CHARS]}],
        "output_config": {
            "effort": "low",
            "format": {"type": "json_schema", "schema": SCORE_SCHEMA},
        },
    }


def build_client():
    provider = os.getenv("PILOT_PROVIDER", "azure").lower()
    if provider == "anthropic":
        from anthropic import Anthropic

        return Anthropic(), os.getenv("PILOT_MODEL", "claude-opus-5")

    from anthropic import AnthropicFoundry

    key = os.environ["AZURE_ANTHROPIC_API_KEY"]
    endpoint = os.environ["AZURE_ANTHROPIC_ENDPOINT"]
    try:
        client = AnthropicFoundry(api_key=key, base_url=endpoint)
    except TypeError:
        client = AnthropicFoundry(api_key=key, resource=endpoint)
    return client, os.environ["AZURE_ANTHROPIC_DEPLOYMENT"]


def parse_response(text):
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        match = JSON_RE.search(text or "")
        if not match:
            raise ValueError(f"no json in response: {text[:200]!r}")
        data = json.loads(match.group(0))
    return {
        "score": max(0, min(100, int(data.get("score", 0)))),
        "verdict": str(data.get("verdict", "")),
        "matches": [str(x) for x in data.get("matches") or []],
        "gaps": [str(x) for x in data.get("gaps") or []],
    }


def score_one(client, model, jd_text):
    kwargs = request_kwargs(model, jd_text)
    try:
        response = client.messages.create(**kwargs)
    except Exception as error:
        if "output_config" not in str(error) and "format" not in str(error):
            raise
        kwargs["output_config"] = {"effort": "low"}
        kwargs["messages"][0]["content"] += (
            "\n\nRespond with only a JSON object matching the required fields."
        )
        response = client.messages.create(**kwargs)
    text = next(b.text for b in response.content if b.type == "text")
    return parse_response(text)


def score_all(conn, rows, log=print):
    from . import db

    if not rows:
        return 0
    client, model = build_client()

    def run(row):
        try:
            return row["id"], score_one(client, model, row["jd_text"])
        except Exception as error:
            log(f"  score failed for job {row['id']}: {error}")
            return row["id"], None

    scored = 0
    with ThreadPoolExecutor(max_workers=8) as pool:
        for job_id, result in pool.map(run, rows):
            if result is None:
                continue
            db.save_score(conn, Score(
                job_id=job_id,
                score=result["score"],
                verdict=result["verdict"],
                matches=result["matches"],
                gaps=result["gaps"],
                model=model,
            ))
            scored += 1
    return scored
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_scorer.py -v`
Expected: 10 passed. If `test_system_prefix_clears_the_2048_token_cache_minimum`
fails, add more worked examples to `EXAMPLES` until it passes.

- [ ] **Step 5: Commit**

```bash
git add pilot/scorer.py tests/test_scorer.py
git commit -m "feat: claude scorer with cached prefix and structured output"
```

---

### Task 7: HTML render

**Files:**
- Create: `pilot/render.py`
- Test: `tests/test_render.py`

**Interfaces:**
- Consumes: `db.ranked` row dicts from Task 1.
- Produces: `render.page(rows: list[dict], counts: dict, min_score: int) -> str`; `render.write(path, html) -> None`.

- [ ] **Step 1: Write the failing test**

`tests/test_render.py`:

```python
from pilot import render

ROWS = [
    {"id": 1, "score": 92, "title": "Senior Backend Engineer", "company": "Razorpay",
     "location": "Bengaluru", "source": "greenhouse", "posted_at": "2026-07-23",
     "url": "https://example.com/1", "verdict": "Strong fit",
     "matches": ["Kafka at scale"], "gaps": [], "first_seen_at": "2026-07-25T08:00:00+00:00"},
    {"id": 2, "score": 40, "title": "Backend Engineer", "company": "Acme",
     "location": "Hyderabad", "source": "lever", "posted_at": "2026-07-10",
     "url": "https://example.com/2", "verdict": "CRUD heavy",
     "matches": [], "gaps": ["no scale signal"], "first_seen_at": "2026-07-20T08:00:00+00:00"},
]
COUNTS = {"total": 200, "scored": 2, "new_today": 1}


def test_page_is_self_contained():
    html = render.page(ROWS, COUNTS, 65)
    assert "<style>" in html
    assert "http://" not in html.split("<style>")[1].split("</style>")[0]
    assert "<script src=" not in html


def test_page_shows_high_scorers_above_the_fold():
    html = render.page(ROWS, COUNTS, 65)
    top, below = html.split("below-threshold")
    assert "Razorpay" in top
    assert "Acme" not in top


def test_page_includes_apply_links():
    html = render.page(ROWS, COUNTS, 65)
    assert 'href="https://example.com/1"' in html


def test_page_escapes_html_in_untrusted_fields():
    rows = [dict(ROWS[0], company="<script>alert(1)</script>")]
    html = render.page(rows, COUNTS, 65)
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;" in html


def test_page_renders_matches_and_gaps_as_chips():
    html = render.page(ROWS, COUNTS, 65)
    assert "Kafka at scale" in html
    assert "no scale signal" in html


def test_page_handles_no_results():
    html = render.page([], {"total": 0, "scored": 0, "new_today": 0}, 65)
    assert "No roles" in html


def test_write_is_atomic(tmp_path):
    target = tmp_path / "index.html"
    render.write(target, "<p>hello</p>")
    assert target.read_text() == "<p>hello</p>"
    assert list(tmp_path.glob("*.tmp")) == []
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_render.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'pilot.render'`

- [ ] **Step 3: Implement render.py**

```python
import os
from datetime import datetime, timezone
from html import escape
from pathlib import Path

STYLE = """
:root { color-scheme: light dark; --bg:#fbfaf7; --fg:#1a1a1a; --muted:#6b6b6b;
        --card:#fff; --line:#e6e3dc; --accent:#b4541f; }
@media (prefers-color-scheme: dark) {
  :root { --bg:#16150f; --fg:#ece9e2; --muted:#9a968c; --card:#1f1e17;
          --line:#332f26; --accent:#e08a4a; } }
* { box-sizing: border-box; }
body { margin:0; padding:2rem 1rem 4rem; background:var(--bg); color:var(--fg);
       font:16px/1.5 ui-sans-serif, system-ui, -apple-system, sans-serif; }
main { max-width: 60rem; margin: 0 auto; }
h1 { font-size:1.5rem; margin:0 0 .25rem; }
.counts { color:var(--muted); font-size:.9rem; margin-bottom:2rem; }
.card { background:var(--card); border:1px solid var(--line); border-radius:10px;
        padding:1rem 1.25rem; margin-bottom:.75rem; display:flex; gap:1.25rem; }
.score { font-size:1.6rem; font-weight:700; color:var(--accent); min-width:3rem;
         text-align:right; font-variant-numeric: tabular-nums; }
.body { flex:1; min-width:0; }
.title { font-weight:600; font-size:1.05rem; }
.meta { color:var(--muted); font-size:.85rem; margin:.15rem 0 .5rem; }
.verdict { margin:0 0 .6rem; }
.chips { display:flex; flex-wrap:wrap; gap:.35rem; margin-bottom:.6rem; }
.chip { font-size:.78rem; padding:.15rem .5rem; border-radius:99px;
        border:1px solid var(--line); }
.chip.gap { color:var(--muted); }
.new { background:var(--accent); color:#fff; border-color:var(--accent); }
a.apply { display:inline-block; font-size:.85rem; font-weight:600;
          color:var(--accent); text-decoration:none; }
a.apply:hover { text-decoration:underline; }
h2 { font-size:1rem; color:var(--muted); margin:2.5rem 0 .75rem;
     border-top:1px solid var(--line); padding-top:1.5rem; }
.empty { color:var(--muted); padding:3rem 0; text-align:center; }
"""


def _chips(row, today):
    parts = []
    if (row.get("first_seen_at") or "").startswith(today):
        parts.append('<span class="chip new">new</span>')
    parts += [f'<span class="chip">{escape(m)}</span>' for m in row.get("matches") or []]
    parts += [f'<span class="chip gap">{escape(g)}</span>' for g in row.get("gaps") or []]
    return f'<div class="chips">{"".join(parts)}</div>' if parts else ""


def _card(row, today):
    meta = " · ".join(
        escape(str(v)) for v in
        [row.get("location"), row.get("source"), row.get("posted_at")] if v
    )
    return f"""<article class="card">
<div class="score">{int(row['score'])}</div>
<div class="body">
<div class="title">{escape(row['title'])} — {escape(row['company'])}</div>
<div class="meta">{meta}</div>
<p class="verdict">{escape(row.get('verdict') or '')}</p>
{_chips(row, today)}
<a class="apply" href="{escape(row['url'])}" target="_blank" rel="noopener">Open posting →</a>
</div>
</article>"""


def page(rows, counts, min_score):
    today = datetime.now(timezone.utc).date().isoformat()
    top = [r for r in rows if r["score"] >= min_score]
    rest = [r for r in rows if r["score"] < min_score]

    if not rows:
        body = '<p class="empty">No roles scored yet. Run <code>pilot run</code>.</p>'
    else:
        body = "".join(_card(r, today) for r in top) or (
            '<p class="empty">No roles cleared the threshold today.</p>'
        )
        if rest:
            body += f'<h2 class="below-threshold">Below {min_score} ({len(rest)})</h2>'
            body += "".join(_card(r, today) for r in rest)

    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>JobSearchPilot — {today}</title>
<style>{STYLE}</style></head>
<body><main>
<h1>JobSearchPilot</h1>
<p class="counts">{today} · {counts['total']} tracked · {counts['scored']} scored ·
{len(top)} above {min_score} · {counts['new_today']} new today</p>
{body}
</main></body></html>"""


def write(path, html):
    path = Path(path)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(html, encoding="utf-8")
    os.replace(temp, path)
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_render.py -v`
Expected: 7 passed

- [ ] **Step 5: Commit**

```bash
git add pilot/render.py tests/test_render.py
git commit -m "feat: self-contained html render with light and dark themes"
```

---

### Task 8: CLI wiring

**Files:**
- Create: `pilot/cli.py`
- Test: `tests/test_cli.py`

**Interfaces:**
- Consumes: everything from Tasks 1-7.
- Produces: `cli.load_companies(path) -> list[dict]`; `cli.cmd_fetch/cmd_filter/cmd_score/cmd_render/cmd_run`; `cli.main(argv=None) -> int`.

- [ ] **Step 1: Write the failing test**

`tests/test_cli.py`:

```python
import pytest

from pilot import cli, db
from pilot.models import Job, Score


def test_load_companies_rejects_unknown_ats(tmp_path):
    path = tmp_path / "companies.yaml"
    path.write_text("- {name: X, ats: workday, token: x}\n")
    with pytest.raises(ValueError, match="workday"):
        cli.load_companies(path)


def test_load_companies_returns_valid_rows(tmp_path):
    path = tmp_path / "companies.yaml"
    path.write_text("- {name: Razorpay, ats: greenhouse, token: rzp}\n")
    assert cli.load_companies(path) == [
        {"name": "Razorpay", "ats": "greenhouse", "token": "rzp"}
    ]


def test_render_keeps_previous_page_when_database_is_empty(tmp_path):
    conn = db.connect(":memory:")
    target = tmp_path / "index.html"
    target.write_text("<p>yesterday</p>")
    cli.cmd_render(conn, target, min_score=65)
    assert target.read_text() == "<p>yesterday</p>"


def test_render_writes_page_when_scores_exist(tmp_path):
    conn = db.connect(":memory:")
    job_id = db.upsert_job(conn, Job(
        source="greenhouse", source_id="1", company="Razorpay",
        title="Senior Backend Engineer", url="https://example.com/1",
        location="Bengaluru", posted_at="2026-07-20", jd_text="Kafka",
    ))
    db.save_score(conn, Score(job_id, 90, "great", ["Kafka"], [], "m"))
    target = tmp_path / "index.html"
    cli.cmd_render(conn, target, min_score=65)
    assert "Razorpay" in target.read_text()


def test_fetch_survives_a_failing_source(tmp_path, monkeypatch):
    conn = db.connect(":memory:")
    good = Job(source="greenhouse", source_id="1", company="Razorpay",
               title="Senior Backend Engineer", url="https://example.com/1",
               location="Bengaluru", posted_at="2026-07-20", jd_text="Kafka")

    def flaky(token, company):
        if token == "boom":
            raise RuntimeError("board is down")
        return [good]

    monkeypatch.setitem(cli.sources.ATS, "greenhouse", flaky)
    companies = [
        {"name": "Broken", "ats": "greenhouse", "token": "boom"},
        {"name": "Razorpay", "ats": "greenhouse", "token": "rzp"},
    ]
    added = cli.cmd_fetch(conn, companies, use_browser=False, log=lambda *a: None)
    assert added == 1
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_cli.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'pilot.cli'`

- [ ] **Step 3: Implement cli.py**

```python
import argparse
import os
import sys
from datetime import date
from pathlib import Path

import yaml

from . import db, filter as rules, render, scorer, sources

ROOT = Path(__file__).resolve().parent.parent
COMPANIES = ROOT / "companies.yaml"
INDEX = ROOT / "index.html"


def log(message):
    print(message, flush=True)


def load_companies(path=COMPANIES):
    rows = yaml.safe_load(Path(path).read_text()) or []
    for row in rows:
        if row.get("ats") not in sources.ATS:
            raise ValueError(f"unknown ats {row.get('ats')!r} for {row.get('name')!r}")
        if not row.get("name") or not row.get("token"):
            raise ValueError(f"incomplete entry: {row!r}")
    return rows


def cmd_fetch(conn, companies, use_browser=True, log=log):
    collected = []
    for row in companies:
        try:
            found = sources.ATS[row["ats"]](row["token"], row["name"])
            collected.extend(found)
        except Exception as error:
            log(f"  {row['name']}: {error}")

    if use_browser:
        for name, fetch in sources.BROWSER.items():
            try:
                found = fetch()
                collected.extend(found)
                log(f"  {name}: {len(found)} jobs")
            except Exception as error:
                log(f"  {name} disabled this run: {error}")

    for job in collected:
        db.upsert_job(conn, job)
    log(f"fetch: {len(collected)} postings from {len(companies)} boards")
    return len(collected)


def _to_jobs(rows):
    from .models import Job

    return [Job(
        source=r["source"], source_id=r["source_id"], company=r["company"],
        title=r["title"], url=r["url"], location=r["location"],
        posted_at=r["posted_at"], jd_text=r["jd_text"],
    ) for r in rows]


def cmd_filter(conn, log=log):
    rows = db.all_jobs(conn)
    survivors, rejections = rules.apply_rules(_to_jobs(rows), date.today())
    tally = {}
    for _, reason in rejections:
        tally[reason] = tally.get(reason, 0) + 1
    log(f"{len(rows)} jobs -> {len(survivors)} survivors")
    for reason, count in sorted(tally.items(), key=lambda kv: -kv[1]):
        log(f"  rejected {count:4}  {reason}")
    for job, reason in rejections:
        log(f"    [{reason}] {job.company} — {job.title} ({job.location})")
    return survivors


def cmd_score(conn, log=log):
    unscored = db.unscored_jobs(conn)
    keep = {(j.source, j.source_id)
            for j in rules.apply_rules(_to_jobs(unscored), date.today())[0]}
    rows = [r for r in unscored if (r["source"], r["source_id"]) in keep]
    log(f"score: {len(rows)} of {len(unscored)} unscored jobs pass the filter")
    scored = scorer.score_all(conn, rows, log=log)
    log(f"score: {scored} scored")
    return scored


def cmd_render(conn, target=INDEX, min_score=65, log=log):
    rows = db.ranked(conn)
    if not rows:
        log("render: no scores, leaving the existing page in place")
        return 0
    render.write(target, render.page(rows, db.counts(conn), min_score))
    log(f"render: wrote {target}")
    return len(rows)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="pilot")
    parser.add_argument("command",
                        choices=["fetch", "filter", "score", "render", "run"])
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args(argv)

    min_score = int(os.getenv("PILOT_MIN_SCORE", "65"))
    conn = db.connect()

    if args.command == "fetch":
        cmd_fetch(conn, load_companies(), use_browser=not args.no_browser)
    elif args.command == "filter":
        cmd_filter(conn)
    elif args.command == "score":
        cmd_score(conn)
    elif args.command == "render":
        cmd_render(conn, min_score=min_score)
    else:
        cmd_fetch(conn, load_companies(), use_browser=not args.no_browser)
        cmd_score(conn)
        cmd_render(conn, min_score=min_score)
    return 0


if __name__ == "__main__":
    sys.exit(main())
```

- [ ] **Step 4: Add the BROWSER registry placeholder**

Append to `pilot/sources/__init__.py`:

```python
BROWSER = {}
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `uv run pytest -v`
Expected: all tests pass, including the 5 new CLI tests.

- [ ] **Step 6: End-to-end smoke test against real boards**

```bash
cp .env.example .env
# fill AZURE_ANTHROPIC_API_KEY in .env, then:
uv run pilot fetch --no-browser
uv run pilot filter
uv run pilot score
uv run pilot render
open index.html
```

Expected: a page with ranked roles. If `score` fails on the first call, that is the
Foundry client signature — see Step 7.

- [ ] **Step 7: Verify prompt caching is engaging**

Run:

```bash
uv run python -c "
from pilot import scorer
client, model = scorer.build_client()
jd = 'Senior Backend Engineer, Bengaluru. Own the ledger service at 40k TPS. Java, Kafka, Kubernetes.'
for i in range(2):
    r = client.messages.create(**scorer.request_kwargs(model, jd))
    u = r.usage
    print(i, 'write', u.cache_creation_input_tokens, 'read', u.cache_read_input_tokens)
"
```

Expected: call 0 shows a non-zero `write`; call 1 shows a non-zero `read`. If call 1
reads zero, the system prefix is under 2048 tokens — expand `EXAMPLES` in `scorer.py`.

- [ ] **Step 8: Commit**

```bash
git add pilot/cli.py pilot/sources/__init__.py tests/test_cli.py
git commit -m "feat: cli commands and end-to-end ats pipeline"
```

---

### Task 9: Playwright browser harness

**Files:**
- Create: `pilot/sources/browser.py`, `scripts/capture.py`
- Test: `tests/test_browser.py`

**Interfaces:**
- Consumes: nothing.
- Produces: `browser.PageBudget(limit)` with `.spend()` and `.remaining`; `browser.BudgetExceeded`; `browser.human_delay(lo=2.0, hi=5.0)`; `browser.context(profile: str|None)` context manager yielding a Playwright page; `browser.PROFILE_ROOT`.

- [ ] **Step 1: Install the browser binary**

Run: `uv run playwright install chromium`

- [ ] **Step 2: Write the failing test**

`tests/test_browser.py`:

```python
import pytest

from pilot.sources import browser


def test_budget_allows_up_to_the_limit():
    budget = browser.PageBudget(3)
    for _ in range(3):
        budget.spend()
    assert budget.remaining == 0


def test_budget_raises_past_the_limit():
    budget = browser.PageBudget(2)
    budget.spend()
    budget.spend()
    with pytest.raises(browser.BudgetExceeded):
        budget.spend()


def test_budget_reports_remaining():
    budget = browser.PageBudget(5)
    budget.spend()
    assert budget.remaining == 4


def test_human_delay_sleeps_within_the_configured_range(monkeypatch):
    slept = []
    monkeypatch.setattr(browser.time, "sleep", slept.append)
    for _ in range(50):
        browser.human_delay(2.0, 5.0)
    assert all(2.0 <= s <= 5.0 for s in slept)
    assert len(set(slept)) > 1
```

- [ ] **Step 3: Run test to verify it fails**

Run: `uv run pytest tests/test_browser.py -v`
Expected: FAIL with `ImportError: cannot import name 'browser'`

- [ ] **Step 4: Implement browser.py**

```python
import random
import shutil
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

PROFILE_ROOT = Path(__file__).resolve().parent.parent.parent / "chrome-profiles"
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


class BudgetExceeded(RuntimeError):
    pass


class PageBudget:
    def __init__(self, limit):
        self.limit = limit
        self.used = 0

    @property
    def remaining(self):
        return self.limit - self.used

    def spend(self):
        if self.used >= self.limit:
            raise BudgetExceeded(f"page budget of {self.limit} exhausted")
        self.used += 1


def human_delay(lo=2.0, hi=5.0):
    time.sleep(random.uniform(lo, hi))


@contextmanager
def context(profile=None):
    from playwright.sync_api import sync_playwright

    if profile:
        directory = PROFILE_ROOT / profile
        directory.mkdir(parents=True, exist_ok=True)
        temporary = None
    else:
        temporary = tempfile.mkdtemp(prefix="pilot-clean-")
        directory = Path(temporary)

    with sync_playwright() as play:
        browser_context = play.chromium.launch_persistent_context(
            user_data_dir=str(directory),
            headless=False,
            viewport={"width": 1440, "height": 900},
            user_agent=USER_AGENT,
            locale="en-IN",
            timezone_id="Asia/Kolkata",
            args=["--disable-blink-features=AutomationControlled"],
        )
        page = browser_context.new_page()
        page.add_init_script(
            "Object.defineProperty(navigator, 'webdriver', {get: () => undefined})"
        )
        try:
            yield page
        finally:
            browser_context.close()

    if temporary:
        shutil.rmtree(temporary, ignore_errors=True)
```

- [ ] **Step 5: Write the fixture capture script**

`scripts/capture.py`:

```python
import sys
from pathlib import Path

from pilot.sources import browser

OUT = Path(__file__).resolve().parent.parent / "tests" / "fixtures"


def main():
    if len(sys.argv) < 3:
        print("usage: capture.py <name> <url> [profile]")
        return 1
    name, url = sys.argv[1], sys.argv[2]
    profile = sys.argv[3] if len(sys.argv) > 3 else None

    OUT.mkdir(parents=True, exist_ok=True)
    with browser.context(profile=profile) as page:
        page.goto(url, wait_until="domcontentloaded", timeout=45_000)
        input("Scroll or log in if needed, then press Enter to capture... ")
        (OUT / f"{name}.html").write_text(page.content(), encoding="utf-8")
        print(f"saved {OUT / f'{name}.html'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
```

- [ ] **Step 6: Run tests to verify they pass**

Run: `uv run pytest tests/test_browser.py -v`
Expected: 4 passed

- [ ] **Step 7: Commit**

```bash
git add pilot/sources/browser.py scripts/capture.py tests/test_browser.py
git commit -m "feat: playwright harness with page budget and clean-profile contexts"
```

---

### Task 10: Naukri source, logged out

**Files:**
- Create: `pilot/sources/naukri.py`
- Modify: `pilot/sources/__init__.py`
- Test: `tests/test_naukri.py`, `tests/fixtures/naukri_cards.html`

**Interfaces:**
- Consumes: `browser.PageBudget`, `browser.context`, `browser.human_delay` from Task 9; `Job` from Task 1.
- Produces: `naukri.parse_cards(html: str) -> list[Job]`; `naukri.parse_jd(html: str) -> str`; `naukri.fetch(max_pages=4, budget_limit=30) -> list[Job]`.

- [ ] **Step 1: Capture a real fixture**

```bash
uv run python scripts/capture.py naukri_cards \
  "https://www.naukri.com/senior-software-engineer-jobs-in-bangalore?k=senior%20software%20engineer&l=bangalore%2C%20hyderabad&experience=6"
```

Wait for cards to render, scroll once, then press Enter.

- [ ] **Step 2: Read the fixture and derive selectors**

```bash
uv run python -c "
import re
html = open('tests/fixtures/naukri_cards.html').read()
print(len(html), 'chars')
for m in sorted(set(re.findall(r'class=\"([^\"]*(?:job|title|comp|loc)[^\"]*)\"', html)))[:40]:
    print(m)
"
```

Write down the class names for the card container, title anchor, company, location,
and posted-age. Use them in Step 4. **Do not guess these — read them from the fixture.**

- [ ] **Step 3: Write the failing test**

`tests/test_naukri.py`:

```python
from datetime import date
from pathlib import Path

from pilot.sources import naukri

FIXTURE = (Path(__file__).parent / "fixtures" / "naukri_cards.html").read_text()


def test_parse_cards_finds_multiple_jobs():
    jobs = naukri.parse_cards(FIXTURE)
    assert len(jobs) >= 5


def test_parse_cards_sets_source_and_absolute_urls():
    for job in naukri.parse_cards(FIXTURE):
        assert job.source == "naukri"
        assert job.url.startswith("http")
        assert job.title
        assert job.company


def test_parse_cards_leaves_jd_text_empty_for_the_first_pass():
    assert all(not job.jd_text for job in naukri.parse_cards(FIXTURE))


def test_relative_age_converts_to_iso_date():
    today = date(2026, 7, 25)
    assert naukri.age_to_date("3 days ago", today) == "2026-07-22"
    assert naukri.age_to_date("Just now", today) == "2026-07-25"
    assert naukri.age_to_date("1 day ago", today) == "2026-07-24"
    assert naukri.age_to_date("30+ days ago", today) == "2026-06-25"
    assert naukri.age_to_date("", today) is None


def test_parse_cards_on_empty_html_returns_nothing():
    assert naukri.parse_cards("<html><body></body></html>") == []
```

- [ ] **Step 4: Run test to verify it fails**

Run: `uv run pytest tests/test_naukri.py -v`
Expected: FAIL with `ImportError: cannot import name 'naukri'`

- [ ] **Step 5: Implement naukri.py**

Replace `CARD_SEL`, `TITLE_SEL`, `COMPANY_SEL`, `LOCATION_SEL`, and `AGE_SEL` with the
class names read in Step 2. The structure below stays the same.

```python
import re
from datetime import date, timedelta

from lxml import html as lxml_html

from ..models import Job
from . import browser

SEARCH_URL = (
    "https://www.naukri.com/senior-software-engineer-jobs-in-bangalore"
    "?k=senior%20software%20engineer&l=bangalore%2C%20hyderabad"
    "&experience=6&pageNo={page}"
)

CARD_SEL = "//div[contains(@class,'cust-job-tuple')]"
TITLE_SEL = ".//a[contains(@class,'title')]"
COMPANY_SEL = ".//a[contains(@class,'comp-name')]"
LOCATION_SEL = ".//span[contains(@class,'locWdth')]"
AGE_SEL = ".//span[contains(@class,'job-post-day')]"
JD_SEL = "//div[contains(@class,'styles_JDC__dang-inner-html')]"

AGE_RE = re.compile(r"(\d+)\s*\+?\s*(day|hour|week|month)", re.I)
UNIT_DAYS = {"hour": 0, "day": 1, "week": 7, "month": 30}


def age_to_date(text, today):
    if not text:
        return None
    if re.search(r"just now|today|few (hours|minutes)", text, re.I):
        return today.isoformat()
    match = AGE_RE.search(text)
    if not match:
        return None
    amount, unit = int(match.group(1)), match.group(2).lower()
    return (today - timedelta(days=amount * UNIT_DAYS[unit])).isoformat()


def _text(node, xpath):
    found = node.xpath(xpath)
    return found[0].text_content().strip() if found else ""


def parse_cards(page_html, today=None):
    today = today or date.today()
    tree = lxml_html.fromstring(page_html)
    jobs = []
    for card in tree.xpath(CARD_SEL):
        anchors = card.xpath(TITLE_SEL)
        if not anchors:
            continue
        url = anchors[0].get("href") or ""
        if not url.startswith("http"):
            url = "https://www.naukri.com" + url
        jobs.append(Job(
            source="naukri",
            source_id=url.rstrip("/").split("/")[-1].split("?")[0],
            company=_text(card, COMPANY_SEL) or "Unknown",
            title=anchors[0].text_content().strip(),
            location=_text(card, LOCATION_SEL) or None,
            url=url,
            posted_at=age_to_date(_text(card, AGE_SEL), today),
            jd_text=None,
        ))
    return jobs


def parse_jd(page_html):
    tree = lxml_html.fromstring(page_html)
    found = tree.xpath(JD_SEL)
    if not found:
        return ""
    return re.sub(r"\n{3,}", "\n\n", found[0].text_content()).strip()


def fetch(max_pages=4, budget_limit=30):
    from datetime import date as _date

    from ..filter import apply_rules

    budget = browser.PageBudget(budget_limit)
    cards = []
    with browser.context(profile=None) as page:
        for number in range(1, max_pages + 1):
            budget.spend()
            page.goto(SEARCH_URL.format(page=number),
                      wait_until="domcontentloaded", timeout=45_000)
            browser.human_delay()
            cards.extend(parse_cards(page.content()))

        survivors, _ = apply_rules(cards, _date.today())
        for job in survivors:
            if budget.remaining <= 0:
                break
            budget.spend()
            page.goto(job.url, wait_until="domcontentloaded", timeout=45_000)
            browser.human_delay()
            job.jd_text = parse_jd(page.content())
    return [j for j in survivors if j.jd_text]
```

- [ ] **Step 6: Add lxml to dependencies**

Add `"lxml>=5.3"` to `dependencies` in `pyproject.toml`, then run `uv sync`.

- [ ] **Step 7: Register the source**

`pilot/sources/__init__.py`:

```python
from . import ashby, greenhouse, lever, naukri

ATS = {
    "greenhouse": greenhouse.fetch,
    "lever": lever.fetch,
    "ashby": ashby.fetch,
}

BROWSER = {"naukri": naukri.fetch}
```

- [ ] **Step 8: Run tests to verify they pass**

Run: `uv run pytest tests/test_naukri.py -v`
Expected: 5 passed. If `parse_cards` returns nothing, the selectors from Step 2 are
wrong — re-read the fixture, do not loosen the test.

- [ ] **Step 9: Live smoke test**

Run: `uv run python -c "from pilot.sources import naukri; j = naukri.fetch(max_pages=1, budget_limit=6); print(len(j)); print(j[0].title if j else 'none')"`

Expected: a visible Chromium window, a small number of jobs, and no more than 6 page loads.

- [ ] **Step 10: Commit**

```bash
git add pilot/sources/naukri.py pilot/sources/__init__.py tests/test_naukri.py \
        tests/fixtures/naukri_cards.html pyproject.toml
git commit -m "feat: naukri source, logged out, two-pass fetch"
```

---

### Task 11: LinkedIn source, logged out

**Files:**
- Create: `pilot/sources/linkedin.py`
- Modify: `pilot/sources/__init__.py`
- Test: `tests/test_linkedin.py`, `tests/fixtures/linkedin_cards.html`

**Interfaces:**
- Consumes: `browser` from Task 9, `Job` from Task 1, `filter.apply_rules` from Task 2.
- Produces: `linkedin.parse_cards(html) -> list[Job]`; `linkedin.parse_jd(html) -> str`; `linkedin.fetch(max_pages=3, budget_limit=25) -> list[Job]`.

- [ ] **Step 1: Capture a fixture from the logged-out guest endpoint**

```bash
uv run python scripts/capture.py linkedin_cards \
  "https://www.linkedin.com/jobs/search?keywords=Senior%20Backend%20Engineer&location=Bengaluru%2C%20Karnataka%2C%20India&f_TPR=r604800&position=1&pageNum=0"
```

If a login wall appears, capture the guest API instead, which returns bare card HTML:

```bash
curl -s "https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search?keywords=Senior%20Backend%20Engineer&location=Bengaluru&start=0" \
  > tests/fixtures/linkedin_cards.html
head -c 400 tests/fixtures/linkedin_cards.html
```

Record which of the two worked — it determines `SEARCH_URL` in Step 4.

- [ ] **Step 2: Derive selectors from the fixture**

```bash
uv run python -c "
import re
html = open('tests/fixtures/linkedin_cards.html').read()
print(len(html), 'chars')
for m in sorted(set(re.findall(r'class=\"([^\"]*(?:job|title|subtitle|location)[^\"]*)\"', html)))[:40]:
    print(m)
"
```

- [ ] **Step 3: Write the failing test**

`tests/test_linkedin.py`:

```python
from pathlib import Path

from pilot.sources import linkedin

FIXTURE = (Path(__file__).parent / "fixtures" / "linkedin_cards.html").read_text()


def test_parse_cards_finds_jobs():
    assert len(linkedin.parse_cards(FIXTURE)) >= 3


def test_parse_cards_sets_source_and_fields():
    for job in linkedin.parse_cards(FIXTURE):
        assert job.source == "linkedin"
        assert job.url.startswith("http")
        assert job.title
        assert job.company


def test_source_id_is_the_numeric_posting_id():
    for job in linkedin.parse_cards(FIXTURE):
        assert job.source_id.isdigit(), job.source_id


def test_source_id_extraction_handles_tracking_parameters():
    url = "https://in.linkedin.com/jobs/view/senior-backend-engineer-at-acme-4123456789?refId=xyz&trk=abc"
    assert linkedin.job_id(url) == "4123456789"


def test_parse_cards_on_empty_html_returns_nothing():
    assert linkedin.parse_cards("<html><body></body></html>") == []
```

- [ ] **Step 4: Run test to verify it fails**

Run: `uv run pytest tests/test_linkedin.py -v`
Expected: FAIL with `ImportError: cannot import name 'linkedin'`

- [ ] **Step 5: Implement linkedin.py**

Replace the selector constants with the class names read in Step 2, and set `SEARCH_URL`
to whichever endpoint worked in Step 1.

```python
import re
from datetime import date

from lxml import html as lxml_html

from ..models import Job
from . import browser

SEARCH_URL = (
    "https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search"
    "?keywords=Senior%20Backend%20Engineer&location={city}&f_TPR=r604800&start={start}"
)
CITIES = ["Bengaluru%2C%20Karnataka%2C%20India", "Hyderabad%2C%20Telangana%2C%20India"]

CARD_SEL = "//li"
TITLE_SEL = ".//h3[contains(@class,'base-search-card__title')]"
COMPANY_SEL = ".//h4[contains(@class,'base-search-card__subtitle')]"
LOCATION_SEL = ".//span[contains(@class,'job-search-card__location')]"
LINK_SEL = ".//a[contains(@class,'base-card__full-link')]"
DATE_SEL = ".//time"
JD_SEL = "//div[contains(@class,'show-more-less-html__markup')]"

ID_RE = re.compile(r"(\d{6,})(?:\?|$)")


def job_id(url):
    match = ID_RE.search((url or "").split("?")[0] + "?")
    return match.group(1) if match else ""


def _text(node, xpath):
    found = node.xpath(xpath)
    return found[0].text_content().strip() if found else ""


def parse_cards(page_html, today=None):
    tree = lxml_html.fromstring(page_html)
    jobs = []
    for card in tree.xpath(CARD_SEL):
        links = card.xpath(LINK_SEL)
        if not links:
            continue
        url = (links[0].get("href") or "").split("?")[0]
        identifier = job_id(url)
        if not identifier:
            continue
        stamps = card.xpath(DATE_SEL)
        jobs.append(Job(
            source="linkedin",
            source_id=identifier,
            company=_text(card, COMPANY_SEL) or "Unknown",
            title=_text(card, TITLE_SEL),
            location=_text(card, LOCATION_SEL) or None,
            url=url,
            posted_at=(stamps[0].get("datetime") if stamps else None),
            jd_text=None,
        ))
    return jobs


def parse_jd(page_html):
    tree = lxml_html.fromstring(page_html)
    found = tree.xpath(JD_SEL)
    if not found:
        return ""
    return re.sub(r"\n{3,}", "\n\n", found[0].text_content()).strip()


def fetch(max_pages=3, budget_limit=25):
    from ..filter import apply_rules

    budget = browser.PageBudget(budget_limit)
    cards = []
    with browser.context(profile=None) as page:
        for city in CITIES:
            for index in range(max_pages):
                if budget.remaining <= 0:
                    break
                budget.spend()
                page.goto(SEARCH_URL.format(city=city, start=index * 25),
                          wait_until="domcontentloaded", timeout=45_000)
                browser.human_delay()
                cards.extend(parse_cards(page.content()))

        survivors, _ = apply_rules(cards, date.today())
        for job in survivors:
            if budget.remaining <= 0:
                break
            budget.spend()
            page.goto(job.url, wait_until="domcontentloaded", timeout=45_000)
            browser.human_delay()
            job.jd_text = parse_jd(page.content())
    return [j for j in survivors if j.jd_text]
```

- [ ] **Step 6: Register the source**

In `pilot/sources/__init__.py`, add `linkedin` to the imports and
`BROWSER = {"naukri": naukri.fetch, "linkedin": linkedin.fetch}`.

- [ ] **Step 7: Run tests to verify they pass**

Run: `uv run pytest tests/test_linkedin.py -v`
Expected: 5 passed

- [ ] **Step 8: Live smoke test and yield decision**

Run: `uv run python -c "from pilot.sources import linkedin; j = linkedin.fetch(max_pages=1, budget_limit=8); print(len(j))"`

Expected: some jobs, or a throttle. **If this yields fewer than 3 usable jobs across two
runs, remove `linkedin` from `BROWSER` and note it in the spec.** Do not escalate to a
logged-in session — the spec's open item 4 settles this.

- [ ] **Step 9: Commit**

```bash
git add pilot/sources/linkedin.py pilot/sources/__init__.py \
        tests/test_linkedin.py tests/fixtures/linkedin_cards.html
git commit -m "feat: linkedin source, logged out guest endpoint"
```

---

### Task 12: Instahyre source, logged in

**Files:**
- Create: `pilot/sources/instahyre.py`
- Modify: `pilot/sources/__init__.py`
- Test: `tests/test_instahyre.py`, `tests/fixtures/instahyre_cards.html`

**Interfaces:**
- Consumes: `browser` from Task 9, `Job` from Task 1, `filter.apply_rules` from Task 2.
- Produces: `instahyre.parse_cards(html) -> list[Job]`; `instahyre.parse_jd(html) -> str`; `instahyre.needs_login(html) -> bool`; `instahyre.fetch(budget_limit=25) -> list[Job]`.

- [ ] **Step 1: Log in once by hand, into the dedicated profile**

```bash
uv run python scripts/capture.py instahyre_cards \
  "https://www.instahyre.com/search-jobs/" instahyre
```

Log in in the visible window, navigate to search results, then press Enter. The session
cookie persists in `chrome-profiles/instahyre/` and is reused by every later run. **No
password goes into any file.**

- [ ] **Step 2: Derive selectors from the fixture**

```bash
uv run python -c "
import re
html = open('tests/fixtures/instahyre_cards.html').read()
print(len(html), 'chars')
for m in sorted(set(re.findall(r'class=\"([^\"]*(?:job|title|company|location)[^\"]*)\"', html)))[:40]:
    print(m)
"
```

- [ ] **Step 3: Write the failing test**

`tests/test_instahyre.py`:

```python
from pathlib import Path

from pilot.sources import instahyre

FIXTURE = (Path(__file__).parent / "fixtures" / "instahyre_cards.html").read_text()


def test_parse_cards_finds_jobs():
    assert len(instahyre.parse_cards(FIXTURE)) >= 3


def test_parse_cards_sets_source_and_fields():
    for job in instahyre.parse_cards(FIXTURE):
        assert job.source == "instahyre"
        assert job.url.startswith("http")
        assert job.title
        assert job.company


def test_needs_login_detects_the_login_wall():
    assert instahyre.needs_login('<html><body><form id="login-form"></form></body></html>')
    assert instahyre.needs_login("<html><body>Please sign in to continue</body></html>")


def test_needs_login_is_false_for_a_real_results_page():
    assert not instahyre.needs_login(FIXTURE)


def test_parse_cards_on_empty_html_returns_nothing():
    assert instahyre.parse_cards("<html><body></body></html>") == []
```

- [ ] **Step 4: Run test to verify it fails**

Run: `uv run pytest tests/test_instahyre.py -v`
Expected: FAIL with `ImportError: cannot import name 'instahyre'`

- [ ] **Step 5: Implement instahyre.py**

Replace the selector constants with the class names read in Step 2.

```python
import re
from datetime import date

from lxml import html as lxml_html

from ..models import Job
from . import browser

SEARCH_URL = "https://www.instahyre.com/search-jobs/?job_type=1&experience=6"
PROFILE = "instahyre"

CARD_SEL = "//div[contains(@class,'job-listing')]"
TITLE_SEL = ".//a[contains(@class,'job-title')]"
COMPANY_SEL = ".//div[contains(@class,'company-name')]"
LOCATION_SEL = ".//div[contains(@class,'job-location')]"
JD_SEL = "//div[contains(@class,'job-description')]"

LOGIN_RE = re.compile(r"login-form|please sign in|log in to continue", re.I)


def needs_login(page_html):
    return bool(LOGIN_RE.search(page_html or ""))


def _text(node, xpath):
    found = node.xpath(xpath)
    return found[0].text_content().strip() if found else ""


def parse_cards(page_html, today=None):
    tree = lxml_html.fromstring(page_html)
    jobs = []
    for card in tree.xpath(CARD_SEL):
        anchors = card.xpath(TITLE_SEL)
        if not anchors:
            continue
        url = anchors[0].get("href") or ""
        if not url.startswith("http"):
            url = "https://www.instahyre.com" + url
        jobs.append(Job(
            source="instahyre",
            source_id=url.rstrip("/").split("/")[-1].split("?")[0],
            company=_text(card, COMPANY_SEL) or "Unknown",
            title=anchors[0].text_content().strip(),
            location=_text(card, LOCATION_SEL) or None,
            url=url,
            posted_at=None,
            jd_text=None,
        ))
    return jobs


def parse_jd(page_html):
    tree = lxml_html.fromstring(page_html)
    found = tree.xpath(JD_SEL)
    if not found:
        return ""
    return re.sub(r"\n{3,}", "\n\n", found[0].text_content()).strip()


def fetch(budget_limit=25):
    from ..filter import apply_rules

    budget = browser.PageBudget(budget_limit)
    with browser.context(profile=PROFILE) as page:
        budget.spend()
        page.goto(SEARCH_URL, wait_until="domcontentloaded", timeout=45_000)
        browser.human_delay()
        first = page.content()
        if needs_login(first):
            raise RuntimeError(
                "instahyre session expired; run: "
                "uv run python scripts/capture.py instahyre_cards "
                "https://www.instahyre.com/search-jobs/ instahyre"
            )

        cards = parse_cards(first)
        survivors, _ = apply_rules(cards, date.today())
        for job in survivors:
            if budget.remaining <= 0:
                break
            budget.spend()
            page.goto(job.url, wait_until="domcontentloaded", timeout=45_000)
            browser.human_delay()
            job.jd_text = parse_jd(page.content())
    return [j for j in survivors if j.jd_text]
```

- [ ] **Step 6: Register the source**

`pilot/sources/__init__.py`:

```python
from . import ashby, greenhouse, instahyre, lever, linkedin, naukri

ATS = {
    "greenhouse": greenhouse.fetch,
    "lever": lever.fetch,
    "ashby": ashby.fetch,
}

BROWSER = {
    "naukri": naukri.fetch,
    "linkedin": linkedin.fetch,
    "instahyre": instahyre.fetch,
}
```

- [ ] **Step 7: Run the whole suite**

Run: `uv run pytest -v`
Expected: every test passes.

- [ ] **Step 8: Full pipeline run**

Run: `uv run pilot run && open index.html`

Expected: a ranked page combining ATS and browser sources. An expired Instahyre session
logs a warning and the run continues.

- [ ] **Step 9: Commit**

```bash
git add pilot/sources/instahyre.py pilot/sources/__init__.py \
        tests/test_instahyre.py tests/fixtures/instahyre_cards.html
git commit -m "feat: instahyre source with persistent session and login detection"
```

---

### Task 13: Daily schedule

**Files:**
- Create: `scripts/com.seeram.jobsearchpilot.plist`, `README.md`

**Interfaces:**
- Consumes: the `pilot run` command from Task 8.
- Produces: a loaded launchd job firing daily at 08:00.

- [ ] **Step 1: Write the launchd plist**

`scripts/com.seeram.jobsearchpilot.plist`:

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN"
  "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>com.seeram.jobsearchpilot</string>
  <key>ProgramArguments</key>
  <array>
    <string>/bin/zsh</string>
    <string>-lc</string>
    <string>cd /Users/seeramsail/PycharmProjects/jobsearchpilot &amp;&amp; uv run pilot run</string>
  </array>
  <key>StartCalendarInterval</key>
  <dict><key>Hour</key><integer>8</integer><key>Minute</key><integer>0</integer></dict>
  <key>StandardOutPath</key>
  <string>/Users/seeramsail/PycharmProjects/jobsearchpilot/pilot.log</string>
  <key>StandardErrorPath</key>
  <string>/Users/seeramsail/PycharmProjects/jobsearchpilot/pilot.log</string>
  <key>RunAtLoad</key><false/>
</dict>
</plist>
```

- [ ] **Step 2: Load and verify it**

```bash
cp scripts/com.seeram.jobsearchpilot.plist ~/Library/LaunchAgents/
launchctl unload ~/Library/LaunchAgents/com.seeram.jobsearchpilot.plist 2>/dev/null
launchctl load ~/Library/LaunchAgents/com.seeram.jobsearchpilot.plist
launchctl list | grep jobsearchpilot
```

Expected: one line showing the label.

- [ ] **Step 3: Trigger a run to prove the schedule path works**

```bash
launchctl start com.seeram.jobsearchpilot
sleep 90
tail -30 pilot.log
```

Expected: fetch, score, and render lines in the log. Browser sources open visible
windows — this is intended, and is why the job runs at 08:00 rather than overnight.

- [ ] **Step 4: Write the README**

`README.md`:

```markdown
# JobSearchPilot

Daily ranked shortlist of senior backend roles at Indian product companies.

## Setup

    uv sync
    uv run playwright install chromium
    cp .env.example .env        # fill in the API key
    uv run python scripts/capture.py instahyre_cards https://www.instahyre.com/search-jobs/ instahyre

## Use

    uv run pilot run            # fetch, score, render
    open index.html

    uv run pilot filter         # inspect the funnel, writes nothing
    uv run pilot fetch --no-browser

## Configuration

- `companies.yaml` — ATS boards to poll. The breadth of the whole funnel.
- `PILOT_MIN_SCORE` — threshold for the top section. Default 65.
- `PILOT_PROVIDER` — `azure` or `anthropic`.

## Before 3 September 2026

The Azure credential is employer infrastructure and stops working on the last
working day. Set `PILOT_PROVIDER=anthropic` and supply `ANTHROPIC_API_KEY`.
```

- [ ] **Step 5: Commit**

```bash
git add scripts/com.seeram.jobsearchpilot.plist README.md
git commit -m "feat: daily launchd schedule and readme"
```

---

## Self-Review

**Spec coverage:**

| Spec section | Task |
|---|---|
| Four commands | 8 |
| SQLite data model, content_hash re-score, first_seen_at | 1 |
| Greenhouse / Lever / Ashby | 3, 4 |
| companies.yaml bootstrap | 5 |
| Six filter rules + dedupe | 2 |
| Two-pass filter for browser sources | 10, 11, 12 |
| Cached prefix, 2048-token minimum, structured outputs, no banned params, effort low | 6 |
| Concurrency via thread pool (no Batches on Foundry) | 6 |
| Self-contained HTML, threshold, atomic write | 7 |
| Per-item failure, stale-page-beats-empty-page | 7, 8 |
| Credentials in .env, no site passwords, login-expiry warning | 1, 12 |
| launchd at 08:00 | 13 |
| Filter unit tests, source fixtures, cache verification | 2, 3, 4, 10, 11, 12, 8 |

**Naming consistency verified:** `Job`/`Score` field names identical across Tasks 1–12;
`parse_cards`/`parse_jd`/`fetch` uniform across all three browser sources;
`apply_rules` returns `(survivors, rejections)` everywhere; `db.ranked` returns decoded
dicts, matching what `render.page` consumes; `sources.ATS` and `sources.BROWSER`
referenced consistently by `cli.cmd_fetch`.

**Deliberate deferrals, each with a stated trigger — not placeholders:**

- Browser selector constants are derived from a captured fixture in a numbered step
  before use. Inventing selectors for third-party markup without reading it produces
  code that is wrong on arrival; the capture step is the honest alternative.
- `AnthropicFoundry` constructor is attempted `base_url` first, `resource` on `TypeError`.
- Structured outputs falls back to a JSON instruction plus regex recovery if Foundry
  rejects `output_config.format`.
- LinkedIn has an explicit removal trigger in Task 11 Step 8.
