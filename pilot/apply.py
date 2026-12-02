"""Fill job applications and - only when explicitly switched on - submit them.

Two modes:

  dry (default)  Opens the real form in a real Chrome and fills it with the real
                 answers, with every non-read request blocked at the network
                 layer. Nothing can be submitted, uploaded or autosaved, whatever
                 the page or this code does. Leaves a screenshot and the exact
                 plan for every job: the dry run IS the review.

  live           Needs BOTH `policy.submit: true` in applicant.yaml AND the
                 `--submit` flag. Submits only a form that is complete (every
                 required question answered from applicant.yaml), whose every
                 filled value read back exactly, and that shows no challenge.

The attempt is recorded BEFORE Submit is clicked, so a crash mid-submit can never
lead to a second application: any attempt that reached the click is final and
is never retried automatically. Outcomes are taken from the page itself -
confirmation, Greenhouse's emailed security code, a visible captcha, a spam
rejection - and anything that is not a confirmation is parked for a human.
"""
import json
import os
import re
import shutil
import time
from pathlib import Path

from . import applicant, chrome, contract, db, decisions, filter as rules, forms, notify, portals
from .ats import APPLYABLE, common, for_job
from .models import Job

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "applications"
PROFILE = chrome.PROFILE

# Once Submit has been clicked the application may exist at the employer:
# none of these are ever retried by the pilot.
CLICKED = ("submitting", "confirmed", "code_required", "captcha", "rejected_as_spam",
           "invalid", "unknown")
DONE_DECISIONS = ("skipped", "applied", "interviewing", "offer", "closed")
# Outcomes after Submit that the dry run should have prevented: they stop a live batch.
BREAKERS = ("unknown", "invalid", "failed")
# After Submit but provably NOT sent: Greenhouse holds the application until its
# emailed code is entered, and a captcha blocks the submission outright. These
# may be tried again and do not count against the daily cap. Anything else
# after a click (including "unknown") is final.
# A portal questionnaire that opened instead of applying (pilot.portals) is not sent either.
NOT_SENT = ("code_required", "captcha", "code_invalid", "invalid", "questions")
SITE_REASONS = {"linkedin": "LinkedIn: apply yourself (automating it risks the account)",
                "workday": "Workday needs an account per employer",
                "smartrecruiters": "SmartRecruiters: apply on the posting yourself",
                "amazon": "Amazon: apply on amazon.jobs yourself (needs an Amazon login)",
                "eightfold": "apply on the company's careers site yourself (needs a login)",
                "atlassian": "Atlassian: apply on its careers site yourself",
                "oraclecloud": "apply on the company's careers site yourself (needs an account)",
                "instahyre": "Instahyre: apply yourself (automation is off)"}


def by_hand(reason):
    """A skip that only means "the pilot cannot submit on this site": the job
    passed every other rule, so it belongs on his apply-yourself list."""
    return reason in SITE_REASONS.values() or reason.startswith("no fillable form for ")

SCHEMA = """
CREATE TABLE IF NOT EXISTS applications (
  id            INTEGER PRIMARY KEY,
  job_id        INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
  mode          TEXT NOT NULL,
  status        TEXT NOT NULL,
  reason        TEXT,
  apply_url     TEXT,
  resume_path   TEXT,
  plan          TEXT NOT NULL,
  problems      TEXT NOT NULL,
  screenshot    TEXT,
  clicked_submit INTEGER NOT NULL DEFAULT 0,
  created_at    TEXT NOT NULL,
  updated_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS applications_job ON applications(job_id);
"""


def ensure_schema(conn):
    conn.executescript(SCHEMA)


def company_key(name):
    name = re.sub(r"\(.*?\)", " ", (name or "").lower())
    name = re.sub(r"\b(inc|llc|ltd|limited|pvt|private|corp|corporation|technologies|technology|"
                  r"software|labs|india|global|solutions|co)\b\.?", " ", name)
    return re.sub(r"[^a-z0-9]+", "", name)


# Posting age is not a reason to skip an application: a posting still listed on
# the employer's board is open, however old. Liveness = seen on the board in the
# last LIVE_DAYS, and confirmed again when its form loads (a closed Greenhouse
# posting 404s). Every other pipeline rule still applies.
APPLY_RULES = [(name, rule) for name, rule in rules.RULES if name != "stale"]
LIVE_DAYS = 10
GENERIC_PLACE = re.compile(r"^(india|ind|in|multiple locations|various locations|anywhere in india)$")


def location_ok(facts, job):
    """In one of the accepted cities, or remote. A posting that only says
    "India" counts when its description names an accepted city or remote work."""
    if forms.job_in_accepted_city(facts, job) or forms.job_is_remote(job):
        return True
    if GENERIC_PLACE.match(forms.norm(job.get("location"))):
        description = forms.norm(job.get("jd_text"))[:30000]
        cities = [forms.norm(c) for c in (facts.get("location") or {}).get("accepted_cities") or []]
        return any(c and re.search(rf"\b{re.escape(c)}\b", description) for c in cities) \
            or bool(re.search(r"\bremote\b", description))
    return False


def seen_recently(job):
    stamp = (job.get("fetched_at") or "")[:10]
    try:
        return db.today().toordinal() - db.today().fromisoformat(stamp).toordinal() <= LIVE_DAYS
    except ValueError:
        return False


def live_attempts(conn, job_id):
    marks = ",".join("?" * len(NOT_SENT))
    return conn.execute(
        "SELECT * FROM applications WHERE job_id = ? AND mode = 'live' AND clicked_submit = 1"
        f" AND status NOT IN ({marks})", (job_id, *NOT_SENT)).fetchall()


def submitted_today(conn):
    today = db.today().isoformat()
    marks = ",".join("?" * len(NOT_SENT))
    return conn.execute(
        "SELECT COUNT(*) FROM applications WHERE mode = 'live' AND clicked_submit = 1"
        f" AND status NOT IN ({marks}) AND substr(created_at, 1, 10) = ?",
        (*NOT_SENT, today)).fetchone()[0]


def company_recent(conn, company, days):
    marks = ",".join("?" * len(NOT_SENT))
    rows = conn.execute(
        "SELECT j.company, a.created_at FROM applications a JOIN jobs j ON j.id = a.job_id"
        f" WHERE a.mode = 'live' AND a.clicked_submit = 1 AND a.status NOT IN ({marks})",
        NOT_SENT).fetchall()
    rows += conn.execute(
        "SELECT j.company, d.applied_at AS created_at FROM decisions d JOIN jobs j ON j.id = d.job_id"
        " WHERE d.applied_at IS NOT NULL").fetchall()
    cutoff = (db.today().toordinal() - days)
    key = company_key(company)
    for row in rows:
        stamp = (row["created_at"] or "")[:10]
        try:
            when = db.today().fromisoformat(stamp).toordinal()
        except ValueError:
            continue
        if company_key(row["company"]) == key and when >= cutoff:
            return True
    return False


def _row_job(row):
    return Job(source=row["source"], source_id=row["source_id"], company=row["company"],
               title=row["title"], url=row["url"], location=row["location"],
               posted_at=row["posted_at"], jd_text=row["jd_text"])


def priority(row):
    return row["score"] + rules.level_nudge(row["title"], row["jd_text"])


def eligible(conn, facts, job_ids=None, companies=None, resolver=None):
    """(jobs to attempt, [(job, reason) skipped]) under the policy in applicant.yaml."""
    ensure_schema(conn)
    policy = facts["policy"]
    if job_ids:
        marks = ",".join("?" * len(job_ids))
        rows = conn.execute(
            "SELECT j.*, s.score, d.status AS decision, k.verdict AS gate FROM jobs j"
            " LEFT JOIN scores s ON s.job_id = j.id LEFT JOIN decisions d ON d.job_id = j.id"
            f" LEFT JOIN knockouts k ON k.job_id = j.id WHERE j.id IN ({marks})", job_ids).fetchall()
    else:
        rows = conn.execute(
            "SELECT j.*, s.score, d.status AS decision, k.verdict AS gate FROM jobs j"
            " JOIN scores s ON s.job_id = j.id LEFT JOIN decisions d ON d.job_id = j.id"
            " LEFT JOIN knockouts k ON k.job_id = j.id"
            " WHERE s.score >= ? ORDER BY s.score DESC, j.posted_at DESC",
            (int(policy["min_score"]) - rules.LEVEL_NUDGE,)).fetchall()
        # Rank by fit nudged toward 5-7 year senior roles, away from staff and 8+.
        rows = sorted((r for r in rows if priority(r) >= int(policy["min_score"])),
                      key=lambda r: -priority(r))
    current = company_key((facts.get("work") or {}).get("current_company"))
    take, skipped, seen, companies_taken = [], [], set(), set()
    for row in rows:
        job = dict(row)
        reason = None
        if job.get("gate") == "hard_no":
            reason = "ineligible: the posting's own requirements rule you out"
        elif job.get("decision") in DONE_DECISIONS:
            reason = f"already {job['decision']}"
        elif policy["mode"] == "approved" and job.get("decision") != "approved" and not job_ids:
            reason = "not approved (policy mode: approved)"
        by_hand = None   # a site the pilot never applies on: decided LAST, so his own
        #                  list (pilot.cli.to_apply_yourself) gets the same city,
        #                  one-per-company and filter checks as everything else
        if reason is None and job["source"] not in APPLYABLE + portals.PORTALS:
            target = resolver(conn, job) if (resolver and job["source"] == "linkedin") else None
            if target is None:
                by_hand = SITE_REASONS.get(job["source"], f"no fillable form for {job['source']}")
            else:
                target = {**dict(target), "score": job.get("score"), "discovered_via": job["source"],
                          "listing_id": job["id"], "decision": job.get("decision")}
                job = target
        if reason is None:
            if job["id"] in seen:
                reason = "duplicate of a job already queued"
            elif company_key(job["company"]) == current:
                reason = "your current employer"
            elif not location_ok(facts, job):
                reason = f"outside your cities: {job.get('location')}"
            elif live_attempts(conn, job["id"]):
                reason = "already submitted once"
            elif conn.execute("SELECT 1 FROM applications WHERE job_id = ? AND status = 'closed'",
                              (job["id"],)).fetchone():
                reason = "the employer has closed this posting"
            elif company_key(job["company"]) in companies_taken:
                reason = "another role at this company ranks higher in this batch (one per company)"
            elif company_recent(conn, job["company"], int(policy["per_company_days"])):
                reason = f"applied to {job['company']} in the last {policy['per_company_days']} days"
            elif not seen_recently(job):
                reason = f"not seen on the board since {(job.get('fetched_at') or '?')[:10]}"
            else:
                failed = next((name for name, rule in APPLY_RULES
                               if not rule(_row_job(job), db.today())), None)
                if failed:
                    reason = f"filtered: {failed}"
                elif by_hand:
                    reason = by_hand
        if reason:
            skipped.append((job, reason))
            continue
        seen.add(job["id"])
        companies_taken.add(company_key(job["company"]))
        take.append(job)
    return take, skipped


# --- the resume that is attached ---------------------------------------------

def _slug(job):
    text = f'{job["company"]}-{job["title"]}'.lower()
    return re.sub(r"-+", "-", re.sub(r"[^a-z0-9]+", "-", text)).strip("-")[:70]


def master_pdf(log=print):
    """The untailored resume: the master CUT to two pages by fit.default_rank.

    Never the master file itself. It is a long multi-page document carrying
    master-only interview notes, and it fails the two-page contract.
    """
    from . import fit, resume, tailor
    from .cli import compile_pdf, resume_source
    source = resume_source()
    folder = OUT / "_master"
    folder.mkdir(parents=True, exist_ok=True)
    copy = folder / source.name
    pdf = copy.with_suffix(".pdf")
    if not pdf.exists() or pdf.stat().st_mtime < source.stat().st_mtime:
        doc = resume.load(source)
        doc["summary"] = resume.short_summary(doc["summary"], tailor.SUMMARY_MAX_WORDS)
        text, _ = fit.cut(doc)
        resume.write(copy, text)
        if not compile_pdf(copy, log=log):
            raise RuntimeError("could not compile the master resume (is typst installed?)")
    return pdf


class NeedsTailoring(RuntimeError):
    pass


def usable(path, source):
    """A tailored PDF counts only if it passes the extraction contract AND was
    made from the CURRENT master. One tailored before an edit to the master (a
    new employer, a changed title) would send outdated history: on 2026-11-27
    the SoundHound PDF still predated the Kotak role."""
    return path.exists() and source.exists() and path.stat().st_mtime >= source.stat().st_mtime \
        and not contract.check(path)


def resume_for(job, facts, workdir, log=print, tailor=None):
    """The resume to attach: this job's tailored PDF (made now if missing and a
    model is available), else - per policy.resume - the role-type resume that
    fits its title, the master cut to two pages, or nothing."""
    from . import roletypes
    from .cli import resume_source
    source = resume_source()
    tailored = ROOT / "resumes" / f"{_slug(job)}.pdf"
    typed = roletypes.pdf_path(ROOT, roletypes.for_job(job), source)
    if usable(tailored, source):
        path, kind = tailored, "tailored"
    elif tailor is not None and job.get("title") and tailor(job) and usable(tailored, source):
        path, kind = tailored, "tailored now"
    elif (facts.get("policy") or {}).get("resume") == "tailored_only":
        raise NeedsTailoring("waiting for a tailored resume (policy resume: tailored_only)")
    elif usable(typed, source):
        path, kind = typed, f"role type {roletypes.for_job(job)}"
    else:
        path, kind = master_pdf(log=log), "master"
        problems = contract.check(path)
        if problems:
            raise RuntimeError(f"master resume fails the PDF contract: {problems[0]}")
    ident = facts["identity"]
    name = re.sub(r"\s+", "_", f'{ident["first_name"]} {ident["last_name"]}') + "_Resume.pdf"
    workdir.mkdir(parents=True, exist_ok=True)
    target = workdir / name
    shutil.copyfile(path, target)
    return target, kind


ACCOUNT_ERROR = re.compile(r"credit balance|billing|api key|authentication|permission|401|403", re.I)


def make_tailorer(log=print):
    """tailor(job) -> bool: writes resumes/<slug>.pdf with the same tailoring and
    anti-fabrication checks as `pilot resume`. After the first failure that is
    about the model account (no credit, bad key) it stops trying for the run."""
    state = {"client": None, "model": None, "doc": None, "off": None}

    def tailor(job):
        if state["off"]:
            return False
        from . import resume, scorer
        from .cli import resume_source, tailor_one
        try:
            if state["client"] is None:
                state["client"], state["model"] = scorer.build_client()
                state["doc"] = resume.load(resume_source())
            outdir = ROOT / "resumes"
            outdir.mkdir(exist_ok=True)
            _, report = tailor_one(state["client"], state["model"], state["doc"], job, outdir,
                                   log=lambda *a, **k: None)
            return not report.get("contract")
        except Exception as error:
            message = str(error).splitlines()[0][:160]
            if ACCOUNT_ERROR.search(message):
                state["off"] = message
                log(f"    tailoring unavailable for this run ({message[:90]}); using the master resume")
            else:
                log(f"    tailoring failed: {type(error).__name__}: {message}")
            return False

    tailor.unavailable = lambda: state["off"]
    return tailor


# --- one attempt ------------------------------------------------------------

def _save(conn, record):
    now = db.now()
    if record.get("row_id"):
        conn.execute(
            "UPDATE applications SET status=?, reason=?, plan=?, problems=?, screenshot=?,"
            " clicked_submit=?, updated_at=? WHERE id=?",
            (record["status"], record.get("reason"), json.dumps(record.get("plan") or {}),
             json.dumps(record.get("problems") or []), record.get("screenshot"),
             int(record.get("clicked_submit", 0)), now, record["row_id"]))
    else:
        cursor = conn.execute(
            "INSERT INTO applications (job_id, mode, status, reason, apply_url, resume_path, plan,"
            " problems, screenshot, clicked_submit, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (record["job_id"], record["mode"], record["status"], record.get("reason"),
             record.get("apply_url"), record.get("resume_path"), json.dumps(record.get("plan") or {}),
             json.dumps(record.get("problems") or []), record.get("screenshot"),
             int(record.get("clicked_submit", 0)), now, now))
        record["row_id"] = cursor.lastrowid
    conn.commit()


def _plan_and_fill(page, adapter, fields, job, facts, resume_path, write):
    result = forms.plan(fields, facts, job, resume_path=str(resume_path))
    if result["write"] and write:
        written = write(result["write"], job)
        if written:
            result = forms.plan(fields, facts, job, resume_path=str(resume_path), written=written)
    by_key = {f["key"]: f for f in fields}
    problems = []
    ordered = sorted(result["fills"], key=lambda e: 0 if e["concept"] == "resume" else 1)
    for entry in ordered:
        try:
            adapter.fill(page, entry, by_key[entry["key"]])
        except Exception as error:
            problems.append({"key": entry["key"], "label": entry["label"][:80],
                             "problem": f"fill failed: {str(error).splitlines()[0][:160]}"})
    failed = {p["key"] for p in problems}
    for entry in result["fills"]:
        field = by_key[entry["key"]]
        if field["kind"] == "file" or entry["key"] in failed:
            continue
        try:
            got = adapter.read_back(page, entry, field)
        except Exception as error:
            got = f"<unreadable: {str(error)[:60]}>"
        ok = common.phone_same(entry["value"], got) if entry["concept"] == "phone" \
            else adapter.matches(entry, field, got)
        if not ok:
            problems.append({"key": entry["key"], "label": entry["label"][:80],
                             "problem": f"read back {got!r}, planned {entry['value']!r}"})
    return result, problems


def fill_form(page, adapter, job, facts, resume_path, write=None, log=print):
    """Read the form, plan it, fill it, read every value back - then read the
    form AGAIN. Controls can appear only once others are answered (Greenhouse
    shows a required demographic-data consent after a demographic answer is
    picked); a late required control left unplanned would only surface as a
    rejected submission, and a clicked Submit is never retried."""
    fields = adapter.fields(page)
    result, problems = _plan_and_fill(page, adapter, fields, job, facts, resume_path, write)
    for _ in range(2):
        page.wait_for_timeout(900)
        seen = {f["key"] for f in fields}
        late = [f for f in adapter.fields(page) if f["key"] not in seen]
        if not late:
            break
        fields += late
        more, more_problems = _plan_and_fill(page, adapter, late, job, facts, resume_path, write)
        for bucket in ("fills", "skipped", "blocked", "write"):
            result[bucket] += more[bucket]
        problems += more_problems
    result["complete"] = not result["blocked"] and not result["write"]
    return result, problems


def attempt(context, conn, job, adapter, facts, mode, write=None, log=print, headless=False,
            can_finish_codes=True, attended=False, tailor=None):
    workdir = OUT / str(job["id"])
    stamp = time.strftime("%Y%m%d-%H%M%S")
    record = {"job_id": job["id"], "mode": mode, "status": "opening", "apply_url": adapter.apply_url()}
    page = context.new_page()
    try:
        try:
            resume_path, resume_kind = resume_for(job, facts, workdir, log=log, tailor=tailor)
        except NeedsTailoring as waiting:
            record.update(status="parked", reason=str(waiting))
            _save(conn, record)
            return record
        record["resume_path"] = f"{resume_path} ({resume_kind})"
        log(f"    resume: {resume_kind}")
        page.goto(record["apply_url"], wait_until="domcontentloaded", timeout=45000)
        if "error=true" in page.url:      # Greenhouse sends a closed posting back to the board
            record.update(status="closed", reason="the employer has closed this posting")
            _save(conn, record)
            log("    closed: the employer has taken this posting down")
            return record
        result, problems = fill_form(page, adapter, job, facts, resume_path, write=write, log=log)
        record["plan"] = result
        dry_upload_blind = mode == "dry" and adapter.blocks_uploads_in_dry_run
        if not dry_upload_blind and any(e["concept"] == "resume" for e in result["fills"]):
            page.wait_for_timeout(2500)
            if not adapter.attachment_shown(page, resume_path.name):
                problems.append({"key": "resume", "label": "Resume", "problem": "attachment not shown"})
        if common.captcha_visible(page):
            problems.append({"key": "-", "label": "page", "problem": "a captcha challenge is showing"})
        record["problems"] = problems
        shot = workdir / f"{stamp}-{mode}-filled.png"
        workdir.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(shot), full_page=True)
        record["screenshot"] = str(shot)
        ready = result["complete"] and not problems
        record["status"] = "ready" if ready else "parked"
        record["reason"] = None if ready else _why_parked(result, problems)
        if mode == "live" and ready and adapter.name == "greenhouse" and not can_finish_codes:
            # Greenhouse emails a code to automated submissions. Clicking Submit
            # with nothing able to read it only fills the inbox with dead codes.
            record.update(status="parked", reason="Greenhouse will email a security code and nothing "
                          "can read it: run `uv run pilot gmail` once, or `pilot apply --submit --attended`")
        if mode != "live" or record["status"] != "ready":
            _save(conn, record)
            return record

        # ---- live submission: recorded first, never retried ----------------
        record.update(status="submitting", clicked_submit=1)
        _save(conn, record)
        before = common.body_text(page)
        adapter.submit(page)
        outcome = adapter.wait_outcome(page, before)
        if outcome == "code_required":
            outcome = _finish_with_code(page, adapter, before, job, log, attended)
        record["status"] = outcome
        after = workdir / f"{stamp}-live-{outcome}.png"
        page.screenshot(path=str(after), full_page=True)
        record["screenshot"] = str(after)
        if outcome == "confirmed":
            note = f"auto-applied {db.today().isoformat()} via {adapter.name}"
            decisions.set_status(conn, job["id"], "applied", note=note)
            if job.get("listing_id"):
                decisions.set_status(conn, job["listing_id"], "applied", note=note)
        else:
            record["reason"] = {
                "captcha": "a captcha challenge appeared after Submit",
                "rejected_as_spam": "the employer's spam check refused it",
                "invalid": "the form reported a validation error after Submit",
                "code_required": "the emailed security code was not entered (not sent; will retry)",
                "code_invalid": "Greenhouse rejected the security code",
            }.get(outcome, "no confirmation seen after Submit")
            notify.send("JobSearchPilot: needs you",
                        f'{job["company"]}: {record["reason"]}. Not retried automatically.')
        _save(conn, record)
        return record
    except Exception as error:
        record["status"] = "failed" if not record.get("clicked_submit") else "unknown"
        record["reason"] = f"{type(error).__name__}: {str(error).splitlines()[0][:200]}"
        _save(conn, record)
        return record
    finally:
        try:
            page.close()
        except Exception:
            pass


def _why_parked(result, problems):
    reasons = [f'{b["label"][:60]} ({b["reason"]})' for b in result["blocked"]]
    reasons += [f'{w["label"][:60]} (needs a written answer)' for w in result["write"]]
    reasons += [f'{p["label"][:60]} ({p["problem"]})' for p in problems]
    return "; ".join(reasons)[:900]


def wait_until_confirmed(page, before, timeout_s):
    """Poll the page until it confirms, or says something final. Returning on
    "code_required" here was the 2026-11-27 bug: the code prompt is exactly
    what is on screen while we wait, so the wait ended at once."""
    deadline, state = time.time() + timeout_s, "unknown"
    while time.time() < deadline:
        page.wait_for_timeout(2000)
        text = common.body_text(page)
        fresh = text if not before else text.replace(before, "")
        state = common.classify_outcome(page.url, fresh, common.captcha_visible(page))
        if state in ("confirmed", "rejected_as_spam", "code_invalid"):
            return state
    return state


def _finish_with_code(page, adapter, before, job, log, attended):
    from . import inbox
    started = time.time()
    # The code is mailed after this Submit: look only from the click (minus a
    # little clock skew), never far enough back to catch the previous job's code.
    code = inbox.wait_for_code(since=started - 15, company=job.get("company"), log=log)
    if code:
        try:
            adapter.enter_code(page, code)
        except Exception as error:
            # The code never reached the form, so the application is still held.
            log(f"    could not type the code: {str(error).splitlines()[0][:120]}")
            return "code_required"
        return wait_until_confirmed(page, before, 60)
    if not attended:
        return "code_required"
    notify.send("JobSearchPilot: security code",
                f'{job["company"]} emailed you a code. Type it into the open Chrome window.')
    log("    waiting up to 10 minutes for you to type the emailed code into the window")
    return wait_until_confirmed(page, before, 600)


# --- the run ----------------------------------------------------------------

def open_browser(headless, mode):
    from playwright.sync_api import sync_playwright
    play = sync_playwright().start()
    context = chrome.launch(play, headless=headless)
    blocked = common.install_guard(context) if mode == "dry" else None
    return play, context, blocked


def _within_portal_limits(conn, policy, attemptable, skipped):
    """At most policy.portal_daily_limit live applications per portal per day."""
    used, kept = {}, []
    for job, adapter in attemptable:
        if isinstance(adapter, portals.Portal):
            limit = portals.daily_limit(policy, adapter.name)
            count = used.setdefault(adapter.name, portals.applied_today(conn, adapter.name))
            if count >= limit:
                skipped.append((job, f"{adapter.label} limit of {limit} a day reached"))
                continue
            used[adapter.name] = count + 1
        kept.append((job, adapter))
    return kept


def run(conn, mode="dry", job_ids=None, limit=None, headless=False, companies=None,
        write=None, resolver=None, log=print, only=None, attended=False):
    facts = applicant.load()
    policy = facts["policy"]
    if mode == "live" and not policy.get("submit"):
        raise SystemExit("live mode refused: set policy.submit: true in applicant.yaml first")
    jobs, skipped = eligible(conn, facts, job_ids=job_ids, companies=companies, resolver=resolver)
    attemptable = []
    for job in jobs:
        adapter = portals.for_job(job) or for_job(job, companies)
        if adapter is None:
            skipped.append((job, "could not locate its application form"))
        else:
            attemptable.append((job, adapter))
    if only is not None:
        attemptable = [(job, adapter) for job, adapter in attemptable if job["id"] in only]
    if mode == "live":
        room = max(0, int(policy["daily_cap"]) - submitted_today(conn))
        if len(attemptable) > room:
            for job, _ in attemptable[room:]:
                skipped.append((job, f"daily cap of {policy['daily_cap']} reached"))
            attemptable = attemptable[:room]
        attemptable = _within_portal_limits(conn, policy, attemptable, skipped)
    if limit:
        attemptable = attemptable[:limit]
    log(f"apply ({mode}): {len(attemptable)} to attempt, {len(skipped)} skipped")
    for job, reason in skipped[:40]:
        log(f'  - {job["company"][:24]:24} {job["title"][:44]:44} {reason}')
    if not attemptable:
        return []
    from . import inbox
    can_finish_codes = attended or inbox.available()
    tailor = make_tailorer(log) if os.getenv("PILOT_TAILOR", "1") != "0" else None
    if mode == "live" and not can_finish_codes:
        log("  note: no code reader configured - Greenhouse forms are filled but not submitted")
    # Naukri serves headless Chrome a 403: a portal job always gets a window.
    on_portal = any(isinstance(adapter, portals.Portal) for _, adapter in attemptable)
    play, context, blocked = open_browser(headless and not attended and not on_portal, mode)
    records, memo, paced = [], {"logged_out": set()}, False
    try:
        for job, adapter in attemptable:
            log(f'  > {job["company"]} — {job["title"][:60]} (score {job.get("score")})')
            if isinstance(adapter, portals.Portal):
                if adapter.name in memo["logged_out"]:
                    log(f"    skipped: {adapter.label} stopped earlier in this run "
                        "(logged out or challenged)")
                    continue
                if mode == "live" and paced:
                    portals.pace(log)
                record = portals.attempt(context, conn, job, adapter, mode, memo,
                                         facts=facts, write=write, log=log)
                paced = mode == "live" and bool(record.get("clicked_submit"))
                if record["status"] == "login_required":
                    memo["logged_out"].add(adapter.name)
                    notify.send("JobSearchPilot: log in again",
                                f"{adapter.label} logged the pilot out. Run: uv run pilot login")
                elif record["status"] == "captcha":
                    memo["logged_out"].add(adapter.name)
                    notify.send("JobSearchPilot: portal stopped", record["reason"])
            else:
                record = attempt(context, conn, job, adapter, facts, mode, write=write, log=log,
                                 headless=headless, can_finish_codes=can_finish_codes,
                                 attended=attended, tailor=tailor)
            records.append((job, record))
            plan = record.get("plan") or {}
            log(f'    {record["status"]}: {forms.summary(plan) if plan else ""}')
            if record.get("reason"):
                log(f'    why: {record["reason"][:300]}')
            if record.get("screenshot"):
                log(f'    screenshot: {record["screenshot"]}')
            if mode == "live" and record.get("clicked_submit") and record["status"] in BREAKERS:
                # Something the dry run did not predict happened after Submit:
                # stop rather than repeat it on the next employer.
                log(f"  stopping the batch: '{record['status']}' after Submit needs a look first")
                notify.send("JobSearchPilot stopped", f'{job["company"]}: {record["status"]} after Submit')
                break
            time.sleep(4)
    finally:
        if mode == "dry" and blocked is not None:
            log(f"  dry run: {len(blocked)} non-read requests blocked, nothing left the browser")
        context.close()
        play.stop()
    return records
