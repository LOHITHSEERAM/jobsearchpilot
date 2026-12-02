import argparse
import os
import sys
import time
from datetime import date
from pathlib import Path

import yaml

import re
import shutil
import subprocess

from . import (contract, db, decisions, filter as rules, fit, knockout, notify,
               render, resume, roletypes, scorer, server, sources, tailor)
from .models import Job
from .sources import greenhouse

ROOT = Path(__file__).resolve().parent.parent
COMPANIES = ROOT / "companies.yaml"
INDEX = ROOT / "index.html"


def log(message):
    print(message, flush=True)


def load_env(path=None):
    path = Path(path or ROOT / ".env")
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip("'\""))


def load_companies(path=COMPANIES):
    rows = yaml.safe_load(Path(path).read_text()) or []
    for row in rows:
        if row.get("ats") not in sources.ATS:
            raise ValueError(f"unknown ats {row.get('ats')!r} for {row.get('name')!r}")
        if not row.get("name") or not row.get("token"):
            raise ValueError(f"incomplete entry: {row!r}")
        # Fail here, not three minutes into a fetch run.
        if row["ats"] == "workday":
            sources.workday.parse_token(row["token"])
        if row["ats"] == "eightfold":
            sources.eightfold.parse_token(row["token"])
        if row["ats"] == "oraclecloud":
            sources.oraclecloud.parse_token(row["token"])
    return rows


def interleave(companies):
    """Round-robin the boards by ATS so same-host families are never consecutive.

    companies.yaml is stored sorted by ats, which put all 48 Workday boards
    back to back. Workday throttles per host and takes minutes to clear, so a
    consecutive walk tripped it and 29 of 48 boards returned 429 in one run.

    Interleaving puts several fast Greenhouse/Ashby/Lever fetches between any
    two Workday calls, which spaces them out for free rather than by sleeping.
    """
    buckets = {}
    for row in companies:
        buckets.setdefault(row["ats"], []).append(row)
    # Rarest ATS first, so the scarce slow ones get the widest spacing.
    order = sorted(buckets, key=lambda k: len(buckets[k]))
    out = []
    while any(buckets.values()):
        for ats in order:
            if buckets[ats]:
                out.append(buckets[ats].pop(0))
    return out


def _fetch_board(row):
    fetcher = sources.ATS[row["ats"]]
    search = row.get("search") if row["ats"] in sources.SEARCHABLE else None
    return fetcher(row["token"], row["name"], **({"search": search} if search else {}))


def _board_failed(row, error, log):
    log(f"  {row['name']} ({row['ats']}): {type(error).__name__}: "
        f"{str(error).splitlines()[0][:90]}")


def _throttled(error):
    return getattr(getattr(error, "response", None), "status_code", None) == 429


# A board that answered 429 is busy, not broken. It gets one more try at the end
# of the run: on 2026-11-30, 13 of 48 Workday boards were lost to 429s that a
# later request would likely have passed.
RETRY_COOLDOWN = 60
RETRY_GAP = 5


def cmd_fetch(conn, companies, use_sites=True, log=log, sleep=time.sleep):
    companies = interleave(companies)
    collected, throttled = [], []
    last_ats = None
    for row in companies:
        # Workday throttles per source IP across ALL tenants, so consecutive
        # boards need a gap between them, not just between requests within one.
        if row["ats"] == "workday" and last_ats == "workday":
            sleep(sources.workday.PAUSE)
        last_ats = row["ats"]
        try:
            collected.extend(_fetch_board(row))
        except Exception as error:
            # One unreachable board must never end the run: with 250+ boards a
            # single 429 or a renamed careers site is expected, not exceptional.
            if _throttled(error):
                throttled.append(row)
            else:
                _board_failed(row, error, log)

    if use_sites:
        for name, fetch in sources.SITES.items():
            try:
                # Pass the logger where the source can report what it had to
                # drop: a silent budget cut reads as "that is all there was".
                try:
                    found = fetch(log=log)
                except TypeError:
                    found = fetch()
                collected.extend(found)
                log(f"  {name}: {len(found)} jobs")
            except Exception as error:
                log(f"  {name} disabled this run: {error}")

    if throttled:
        # The job sites above take long enough for the limit to clear; without
        # them, wait it out first.
        log(f"  {len(throttled)} boards answered 429 (too many requests); trying them once more")
        if not use_sites:
            sleep(RETRY_COOLDOWN)
        for index, row in enumerate(throttled):
            if index:
                sleep(RETRY_GAP)
            try:
                collected.extend(_fetch_board(row))
            except Exception as error:
                _board_failed(row, error, log)

    for job in collected:
        db.upsert_job(conn, job)
    log(f"fetch: {len(collected)} postings from {len(companies)} boards")
    return len(collected)


def _to_jobs(rows):
    return [Job(
        source=r["source"], source_id=r["source_id"], company=r["company"],
        title=r["title"], url=r["url"], location=r["location"],
        posted_at=r["posted_at"], jd_text=r["jd_text"],
    ) for r in rows]


def cmd_filter(conn, log=log, verbose=True):
    rows = db.all_jobs(conn)
    survivors, rejections = rules.apply_rules(_to_jobs(rows), db.today())
    tally = {}
    for _, reason in rejections:
        tally[reason] = tally.get(reason, 0) + 1
    log(f"{len(rows)} jobs -> {len(survivors)} survivors")
    for reason, count in sorted(tally.items(), key=lambda kv: -kv[1]):
        log(f"  rejected {count:4}  {reason}")
    if verbose:
        for job, reason in rejections:
            log(f"    [{reason}] {job.company} — {job.title} ({job.location})")
    return survivors


def coverage_gap(conn, companies):
    """Companies seen on the aggregators that we hold no ATS token for.

    The two source families do different jobs. An ATS board is DEEP: every role
    at a company we already know, with the full description, fast and reliable.
    LinkedIn and Instahyre are BROAD: any company at all, but rate-limited,
    shallow, and capped by a page budget.

    So the aggregators are best read as a discovery feed - they tell you which
    companies deserve a token in companies.yaml, after which the ATS board
    covers them properly and for free. Without this report that signal is
    invisible, which is why 28 of 31 LinkedIn companies had no token on
    2026-11-23.
    """
    known = {rules.normalize_company(row["name"]) for row in companies}
    rows = conn.execute(
        "SELECT company, source, COUNT(*) n, MAX(posted_at) latest FROM jobs"
        " WHERE source IN ('linkedin', 'instahyre')"
        " GROUP BY company, source ORDER BY n DESC"
    ).fetchall()
    gaps = []
    for row in rows:
        if rules.normalize_company(row["company"]) in known:
            continue
        if not rules.company_ok(row["company"]):
            continue          # services and staffing firms are excluded on purpose
        gaps.append(dict(row))
    return gaps


def cmd_coverage(conn, companies=None, log=log, limit=30):
    gaps = coverage_gap(conn, companies or load_companies())
    if not gaps:
        log("coverage: every aggregator company already has an ATS token")
        return gaps
    log(f"coverage: {len(gaps)} companies seen on LinkedIn/Instahyre with no ATS "
        f"token — each is a board we are not reading")
    for row in gaps[:limit]:
        log(f"  {row['n']:3} jobs  {row['source']:10} {row['company'][:44]:44}"
            f"  latest {row['latest'] or 'unknown'}")
    if len(gaps) > limit:
        log(f"  ... and {len(gaps) - limit} more")
    return gaps


def cmd_reset(conn, min_score=65, log=log):
    """Clear every approved / skipped / applied mark and put the queue back.

    Scores and the fetched postings are untouched; only your decisions go. The
    dashboard is re-rendered so the static page agrees with the database.
    """
    cleared = decisions.reset_all(conn)
    if not cleared:
        log("reset: no decisions were recorded")
    for status, count in sorted(cleared.items(), key=lambda kv: -kv[1]):
        log(f"  cleared {count:4}  {status}")
    cmd_render(conn, min_score=min_score, log=log)
    return cleared


def cmd_gate(conn, companies=None, log=log, limit=None):
    """Decide eligibility before any model call or tailored resume is spent.

    Only Greenhouse exposes the real application form, so only Greenhouse
    postings get a true form read; everything else is judged on the JD text and
    the structured location fields, and says `unknown` rather than guessing.
    """
    tokens = {row["name"]: row["token"] for row in (companies or [])
              if row.get("ats") == "greenhouse"}
    rows = db.ungated_jobs(conn)

    # Reading a Greenhouse application form is one HTTP request per posting, so
    # the cheap local rules run FIRST. With 110 Greenhouse boards in the config
    # that is the difference between a few hundred requests and tens of
    # thousands, and a posting the title or location rules already rejected does
    # not need an eligibility verdict.
    keep = {(j.source, j.source_id)
            for j in rules.apply_rules(_to_jobs(rows), db.today())[0]}
    skipped = len(rows) - len(keep)
    rows = [r for r in rows if (r["source"], r["source_id"]) in keep]
    if limit:
        rows = rows[:limit]
    if skipped:
        log(f"gate: {skipped} postings skipped by the local rules before any form fetch")

    tally, forms_read = {}, 0
    for row in rows:
        questions = []
        if row["source"] == "greenhouse" and row["company"] in tokens:
            questions = greenhouse.fetch_questions(tokens[row["company"]],
                                                   row["source_id"])
        verdict = knockout.classify(
            title=row["title"], location=row["location"] or "",
            jd_text=row["jd_text"] or "", questions=questions,
        )
        forms_read += int(verdict["form_was_read"])
        db.save_knockout(conn, row["id"], verdict)
        tally[verdict["verdict"]] = tally.get(verdict["verdict"], 0) + 1
        if verdict["blockers"]:
            log(f"  [hard-no] {row['company']} — {row['title'][:48]}")
            log(f"            {verdict['blockers'][0][:88]}")

    log(f"gate: {len(rows)} checked, {forms_read} real application forms read")
    for verdict, count in sorted(tally.items(), key=lambda kv: -kv[1]):
        log(f"  {verdict:11} {count}")
    return tally


def cmd_score(conn, log=log):
    unscored = db.unscored_jobs(conn)
    keep = {(j.source, j.source_id)
            for j in rules.apply_rules(_to_jobs(unscored), db.today())[0]}
    dismissed = {r[0] for r in conn.execute(
        "SELECT job_id FROM decisions WHERE status IN (?, ?)", decisions.DISMISSED
    ).fetchall()}
    rows = [r for r in unscored
            if (r["source"], r["source_id"]) in keep and r["id"] not in dismissed]
    log(f"score: {len(rows)} of {len(unscored)} unscored jobs pass the filter")
    scored = scorer.score_all(conn, rows, log=log)
    log(f"score: {scored} scored")
    return scored


def sections(conn, min_score):
    return {
        "review": decisions.review_queue(conn, min_score),
        "pipeline": decisions.pipeline(conn),
        "below": decisions.below_threshold(conn, min_score),
        "linkedin": to_apply_yourself(conn),
        "linkedin_answers": _answers_or_none(),
    }


def _answers_or_none():
    from . import applicant
    try:
        return ready_answers(applicant.load())
    except Exception:
        return []


def to_apply_yourself(conn, facts=None):
    """Jobs that pass every apply rule on sites the pilot does not submit on:
    LinkedIn (automating it risks the account, Sai's call on 2026-11-27), and
    Workday, Amazon, Microsoft, Oracle, JPMorgan, SmartRecruiters and Atlassian
    (no form it can fill). These are his to apply to by hand, so the page lists them with his
    answers."""
    from . import applicant, apply, resolve
    try:
        facts = facts or applicant.load()
        _, skipped = apply.eligible(conn, facts, resolver=resolve.linkedin_to_ats)
    except Exception:
        return []
    return decisions.rows(conn, [job["id"] for job, why in skipped if apply.by_hand(why)])


def ready_answers(facts):
    """His usual screening answers, for pasting into LinkedIn's Easy Apply."""
    work, pay = facts.get("work") or {}, facts.get("compensation") or {}
    place, auth = facts.get("location") or {}, facts.get("authorization") or {}
    pairs = [("Total experience", f'{work.get("total_years")} years' if work.get("total_years") else None),
             ("Current CTC", f'{pay.get("current_lpa")} LPA' if pay.get("current_lpa") else None),
             ("Expected CTC", f'{pay.get("expected_lpa_min")}-{pay.get("expected_lpa_max")} LPA'
              if pay.get("expected_lpa_min") else None),
             ("Notice period", f'{work.get("notice_period_days")} days'
              if work.get("notice_period_days") is not None else None),
             ("Location", place.get("base_city")),
             ("Willing to relocate", "Yes" if place.get("willing_to_relocate") else "No"),
             ("Needs visa sponsorship", "Yes" if auth.get("needs_sponsorship_in_india") else "No")]
    return [(label, value) for label, value in pairs if value]


def cmd_render(conn, target=INDEX, min_score=65, log=log):
    parts = sections(conn, min_score)
    if not any(parts[name] for name in ("review", "pipeline", "below", "linkedin")):
        log("render: no scores, leaving the existing page in place")
        return 0
    counts = decisions.counts(conn, min_score)
    render.write(target, render.page(parts, counts, min_score, interactive=False))
    log(f"render: wrote {target}")
    return sum(len(v) for v in parts.values())


def summary(counts):
    parts = [f"{counts['review']} to review"]
    if counts.get("new_today"):
        parts.append(f"{counts['new_today']} new")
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


def slug(job):
    text = f'{job["company"]}-{job["title"]}'.lower()
    return re.sub(r"-+", "-", re.sub(r"[^a-z0-9]+", "-", text)).strip("-")[:70]


def resume_source():
    """The master resume: PILOT_RESUME in .env. Recruiters see its file name on
    the PDFs made from it, so it is named like First_Last_Resume.typ."""
    value = os.getenv("PILOT_RESUME", "").strip()
    if not value:
        raise RuntimeError("PILOT_RESUME is not set: in .env, point it at your master "
                           "resume (.typ)")
    return Path(value).expanduser()


# What each command needs on this machine before it starts. Without the
# candidate's own files the search ranks jobs for nobody in particular: no
# applicant.yaml leaves the city filter with no cities, and no resume leaves
# the scorer with no profile.
NEEDS = {
    "fetch": ("applicant",), "filter": ("applicant",), "gate": ("applicant",),
    "score": ("applicant", "resume"), "run": ("applicant", "resume"),
    "apply": ("applicant", "resume"), "resume": ("resume",),
}


def setup_problems(command):
    """Why this machine cannot run `command` yet: [] when it can."""
    from . import applicant
    needs, problems = NEEDS.get(command, ()), []
    if "applicant" in needs:
        try:
            facts = applicant.load()
            problems += [f"applicant.yaml has no {gap}" for gap in applicant.search_gaps(facts)]
        except applicant.ApplicantError as error:
            problems.append(str(error))
    if "resume" in needs:
        try:
            source = resume_source()
            if not source.exists():
                problems.append(f"PILOT_RESUME points at {source}, which does not exist")
        except RuntimeError as error:
            problems.append(str(error))
    return problems


def compile_pdf(path, log=log):
    if not shutil.which("typst"):
        log("  typst not installed, skipping pdf")
        return None
    result = subprocess.run(["typst", "compile", str(path)],
                            capture_output=True, text=True)
    if result.returncode:
        log(f"  typst failed: {result.stderr.strip().splitlines()[:1]}")
        return None
    return path.with_suffix(".pdf")


def tailor_one(client, model, doc, job, outdir, log=log, name=None, role=None):
    # The role type (ai, platform, backend) sets the mix: its focus work leads
    # and gets about `share` of the page, the strongest other work fills the rest.
    role = role or roletypes.for_job(job)
    focus, share = roletypes.focus(role)
    plan, report = tailor.plan_for(client, model, doc, job, role=role)
    if not plan.get("project_order"):
        plan["project_order"] = fit.project_order(doc, focus)
    target = outdir / f"{name or slug(job)}.typ"
    # The master is long on purpose; the model ranks, and fit.cut keeps the
    # best-ranked bullets that still fit on two pages, measured by typst.
    shaped = resume.apply_plan(doc, plan)
    text, kept = fit.cut(shaped, plan.get("bullet_order"), focus=focus, share=share)
    on_focus = [b for b in resume.bullets(shaped)
                if b["id"] in kept and focus in (b.get("kinds") or ())]
    report.update(role=role, kept=len(kept), focus_kept=len(on_focus))
    resume.write(target, text)
    pdf = compile_pdf(target, log=log)
    log(f'  {job["company"]} — {job["title"]}')
    log(f'    {role} resume: kept {len(kept)} of {len(resume.bullets(doc))} bullets,'
        f' {len(on_focus)} of them {focus} work'
        f' · rephrased {len(report["rephrased"])}'
        f' · reverted {len(report["reverted"])}'
        f' · dropped {len(report["dropped"])}'
        f' · summary {report["summary"]}')

    # Verify what a parser will actually read, not what the page looks like.
    # A tailored resume is a NEW document: reordering and dropping bullets
    # changes where lines wrap, so the contract is re-checked every time.
    if pdf:
        violations = contract.check(pdf, contract.record(doc))
        report["contract"] = violations
        if violations:
            log(f"    CONTRACT FAILED ({len(violations)}) — do not send this file:")
            for problem in violations:
                log(f"      ! {problem}")
        else:
            log("    contract ok: employer record, bullets and tokens all survive extraction")
    for bullet_id, reason in report["reverted"]:
        log(f"      reverted [{bullet_id}] {reason}")
    for change in report["rephrased"]:
        log(f'      - {change["before"]}')
        log(f'      + {change["after"]}')
    log(f"    {pdf or target}")
    return target, report


def cmd_types(keys=None, log=log):
    """One two-page resume per role type, for portal uploads and as the
    attachment when per-job tailoring is unavailable. See pilot/roletypes.py."""
    source = resume_source()
    if not source.exists():
        raise SystemExit(f"resume not found: {source}. Set PILOT_RESUME.")
    doc = resume.load(source)
    outdir = roletypes.folder(ROOT)
    outdir.mkdir(parents=True, exist_ok=True)
    client, model = scorer.build_client()
    log(f"resume types: cutting {source.name} ({len(resume.bullets(doc))} bullets) "
        f"to two pages per role type")
    made = []
    for key in keys or roletypes.ROLE_TYPES:
        target, report = tailor_one(client, model, doc, roletypes.as_job(key), outdir,
                                    log=log, name=roletypes.stem(key, source), role=key)
        if not report.get("contract"):
            made.append(target.with_suffix(".pdf"))
    return made


def cmd_resume(conn, job_id=None, outdir=None, log=log, types=False):
    if types:
        return cmd_types(log=log)
    source = resume_source()
    if not source.exists():
        raise SystemExit(f"resume not found: {source}. Set PILOT_RESUME.")
    doc = resume.load(source)

    rows = decisions.by_status(conn, ("approved",))
    if job_id:
        rows = [r for r in rows if r["id"] == job_id] or [
            dict(conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone())]
    if not rows:
        log("resume: nothing approved yet")
        return 0

    outdir = Path(outdir or ROOT / "resumes")
    outdir.mkdir(exist_ok=True)
    client, model = scorer.build_client()
    log(f"resume: tailoring {len(rows)} from {source}")
    done, blocked = 0, 0
    for row in rows:
        # Never spend a tailored resume on a posting that cannot be submitted.
        gate = db.knockout_for(conn, row["id"])
        if gate and not knockout.should_tailor(gate):
            blocked += 1
            log(f'  [skipped] {row["company"]} — {row["title"][:46]}')
            log(f'            {(gate["blockers"] or ["ineligible"])[0][:86]}')
            continue
        try:
            tailor_one(client, model, doc, row, outdir, log=log)
            done += 1
        except Exception as error:
            log(f'  {row["company"]} failed: {error}')
    if blocked:
        log(f"resume: {blocked} skipped as ineligible before tailoring")
    return done


def cmd_applicant(log=log):
    from . import applicant
    try:
        facts = applicant.load()
    except applicant.ApplicantError as error:
        log(f"applicant: {error}")
        return 1
    log(applicant.redacted(facts))
    gaps = applicant.search_gaps(facts)
    for gap in gaps:
        log(f"applicant: {gap} is missing - the job search will not run without it")
    if not applicant.preferences(facts):
        log("applicant: no preferences - the scorer will rank on the resume alone")
    if not (facts.get("search") or {}).get("keywords"):
        log(f"applicant: no search.keywords - LinkedIn and Naukri search "
            f"{', '.join(applicant.DEFAULT_KEYWORDS)}")
    if gaps:
        return 1
    log("applicant: ok - personal values are on file but not printed")
    return 0


def cmd_apply(conn, job_id=None, submit=False, limit=None, headless=False, attended=False, log=log):
    """Fill applications (dry run by default) or submit them (--submit, and only
    with policy.submit: true in applicant.yaml)."""
    from . import answers, applicant, apply as applying, resolve
    try:
        facts = applicant.load()
    except applicant.ApplicantError as error:
        raise SystemExit(f"apply: {error}")
    write = answers.writer(log=log) if facts["policy"].get("write_free_text") else None
    records = applying.run(conn, mode="live" if submit else "dry",
                           job_ids=[job_id] if job_id else None, limit=limit, headless=headless,
                           companies=load_companies(), write=write,
                           resolver=resolve.linkedin_to_ats, log=log, attended=attended)
    tally = {}
    for _, record in records:
        tally[record["status"]] = tally.get(record["status"], 0) + 1
    if records:
        log("apply: " + " · ".join(f"{n} {status}" for status, n in sorted(tally.items())))
    return records


def cmd_extension(env_path=None, log=log):
    """Create the extension's token in .env (once) and print how to install it."""
    import secrets
    env_path = Path(env_path or ROOT / ".env")
    text = env_path.read_text() if env_path.exists() else ""
    token = os.getenv("PILOT_EXTENSION_TOKEN")
    if not token:
        token = secrets.token_urlsafe(24)
        env_path.write_text(text.rstrip("\n") + f"\nPILOT_EXTENSION_TOKEN={token}\n")
        os.environ["PILOT_EXTENSION_TOKEN"] = token
        log("extension: created PILOT_EXTENSION_TOKEN in .env - restart `pilot serve` to use it")
    log(f"extension: token {token}")
    log(f"extension: install - chrome://extensions, turn on Developer mode, Load unpacked,"
        f" choose {ROOT / 'extension'}, then paste the token in the extension's Settings")
    return token


def cmd_gmail(log=log):
    """Sign in to the Gmail MCP connector once (read-only), then prove it works."""
    from . import gmail
    try:
        if not gmail.TOKEN_PATH.exists():
            gmail.login(log=log)
        found = gmail.check()
    except gmail.GmailError as error:
        raise SystemExit(f"gmail: {error}")
    log(f"gmail: connected (read-only); {found} security-code email(s) in the last day")
    return 0


def cmd_login(log=log):
    """Open the pilot's own Chrome at the Naukri and Instahyre logins."""
    from . import chrome
    if chrome.in_use():
        log("The pilot's Chrome is already open: log in there, or quit it and run this again.")
        return 1
    log("Opening the pilot's own Chrome window (not your everyday profile).")
    log("Log in to Naukri and Instahyre there; Sign in with Google works in this window.")
    log("Then quit that window: Cmd+Q while it is in front. Your other Chrome stays open.")
    chrome.open_for_login()
    log("Done. The next run applies with these logins.")
    return 0


def cmd_serve(conn, min_score, port=None, open_browser=True):
    server.serve(conn, min_score,
                 port=int(port or os.getenv("PILOT_PORT", "8765")),
                 open_browser=open_browser)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="pilot")
    parser.add_argument("command",
                        choices=["fetch", "filter", "gate", "score", "render",
                                 "run", "serve", "resume", "reset", "coverage",
                                 "apply", "applicant", "extension", "gmail", "login"])
    parser.add_argument("--no-sites", action="store_true",
                        help="skip linkedin, instahyre; ats boards only")
    parser.add_argument("--port", type=int, help="port for serve, default 8765")
    parser.add_argument("--job", type=int, help="one job id (resume, apply)")
    parser.add_argument("--types", action="store_true",
                        help="resume: one two-page resume per role type (backend, platform, ai)")
    parser.add_argument("--submit", action="store_true",
                        help="apply: really submit (also needs policy.submit: true)")
    parser.add_argument("--limit", type=int, help="apply: at most this many forms")
    parser.add_argument("--headless", action="store_true",
                        help="apply: no visible browser window")
    parser.add_argument("--attended", action="store_true",
                        help="apply: you are at the screen; wait for you to type emailed codes")
    args = parser.parse_args(argv)

    load_env()
    problems = setup_problems(args.command)
    if problems:
        raise SystemExit("pilot: not set up yet (see Setup in README.md):\n  "
                         + "\n  ".join(problems))
    min_score = int(os.getenv("PILOT_MIN_SCORE", "65"))
    conn = db.connect(threads=args.command == "serve")
    use_sites = not args.no_sites

    if args.command == "fetch":
        cmd_fetch(conn, load_companies(), use_sites=use_sites)
    elif args.command == "filter":
        cmd_filter(conn)
    elif args.command == "coverage":
        cmd_coverage(conn, load_companies())
    elif args.command == "reset":
        cmd_reset(conn, min_score=min_score)
    elif args.command == "gate":
        cmd_gate(conn, load_companies())
    elif args.command == "score":
        cmd_score(conn)
    elif args.command == "render":
        cmd_render(conn, min_score=min_score)
    elif args.command == "serve":
        cmd_serve(conn, min_score, port=args.port)
    elif args.command == "resume":
        cmd_resume(conn, job_id=args.job, types=args.types)
    elif args.command == "applicant":
        return cmd_applicant()
    elif args.command == "extension":
        cmd_extension()
    elif args.command == "gmail":
        return cmd_gmail()
    elif args.command == "login":
        return cmd_login()
    elif args.command == "apply":
        cmd_apply(conn, job_id=args.job, submit=args.submit, limit=args.limit,
                  headless=args.headless, attended=args.attended)
    else:
        companies = load_companies()
        cmd_fetch(conn, companies, use_sites=use_sites)
        # Eligibility first: a hard_no costs nothing to detect and saves both a
        # model call and a tailored resume.
        cmd_gate(conn, companies)
        cmd_score(conn)
        cmd_render(conn, min_score=min_score)
        maybe_notify(conn, min_score)
    return 0


if __name__ == "__main__":
    sys.exit(main())
