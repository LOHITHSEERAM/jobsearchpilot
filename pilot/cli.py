import argparse
import os
import sys
from datetime import date
from pathlib import Path

import yaml

import re
import shutil
import subprocess

from . import (db, decisions, filter as rules, notify, render, resume, scorer,
               server, sources, tailor)
from .models import Job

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
    return rows


def cmd_fetch(conn, companies, use_sites=True, log=log):
    collected = []
    for row in companies:
        try:
            collected.extend(sources.ATS[row["ats"]](row["token"], row["name"]))
        except Exception as error:
            log(f"  {row['name']}: {error}")

    if use_sites:
        for name, fetch in sources.SITES.items():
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
    return [Job(
        source=r["source"], source_id=r["source_id"], company=r["company"],
        title=r["title"], url=r["url"], location=r["location"],
        posted_at=r["posted_at"], jd_text=r["jd_text"],
    ) for r in rows]


def cmd_filter(conn, log=log, verbose=True):
    rows = db.all_jobs(conn)
    survivors, rejections = rules.apply_rules(_to_jobs(rows), date.today())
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


def sections(conn, min_score):
    return {
        "review": decisions.review_queue(conn, min_score),
        "pipeline": decisions.pipeline(conn),
        "below": decisions.below_threshold(conn, min_score),
    }


def cmd_render(conn, target=INDEX, min_score=65, log=log):
    parts = sections(conn, min_score)
    if not any(parts.values()):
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
    return Path(os.getenv("PILOT_RESUME",
                          Path.home() / "Sai_Lohith_Seeram_Resume.typ")).expanduser()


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


def tailor_one(client, model, doc, job, outdir, log=log):
    plan, report = tailor.plan_for(client, model, doc, job)
    target = outdir / f"{slug(job)}.typ"
    resume.write(target, resume.render(resume.apply_plan(doc, plan)))
    pdf = compile_pdf(target, log=log)
    log(f'  {job["company"]} — {job["title"]}')
    log(f'    rephrased {len(report["rephrased"])}'
        f' · reverted {len(report["reverted"])}'
        f' · dropped {len(report["dropped"])}'
        f' · summary {report["summary"]}')
    for bullet_id, reason in report["reverted"]:
        log(f"      reverted [{bullet_id}] {reason}")
    for change in report["rephrased"]:
        log(f'      - {change["before"]}')
        log(f'      + {change["after"]}')
    log(f"    {pdf or target}")
    return target, report


def cmd_resume(conn, job_id=None, outdir=None, log=log):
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
    done = 0
    for row in rows:
        try:
            tailor_one(client, model, doc, row, outdir, log=log)
            done += 1
        except Exception as error:
            log(f'  {row["company"]} failed: {error}')
    return done


def cmd_serve(conn, min_score, port=None, open_browser=True):
    server.serve(conn, min_score,
                 port=int(port or os.getenv("PILOT_PORT", "8765")),
                 open_browser=open_browser)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="pilot")
    parser.add_argument("command",
                        choices=["fetch", "filter", "score", "render", "run",
                                 "serve", "resume"])
    parser.add_argument("--no-sites", action="store_true",
                        help="skip linkedin, instahyre; ats boards only")
    parser.add_argument("--port", type=int, help="port for serve, default 8765")
    parser.add_argument("--job", type=int, help="tailor a resume for one job id")
    args = parser.parse_args(argv)

    load_env()
    min_score = int(os.getenv("PILOT_MIN_SCORE", "65"))
    conn = db.connect()
    use_sites = not args.no_sites

    if args.command == "fetch":
        cmd_fetch(conn, load_companies(), use_sites=use_sites)
    elif args.command == "filter":
        cmd_filter(conn)
    elif args.command == "score":
        cmd_score(conn)
    elif args.command == "render":
        cmd_render(conn, min_score=min_score)
    elif args.command == "serve":
        cmd_serve(conn, min_score, port=args.port)
    elif args.command == "resume":
        cmd_resume(conn, job_id=args.job)
    else:
        cmd_fetch(conn, load_companies(), use_sites=use_sites)
        cmd_score(conn)
        cmd_render(conn, min_score=min_score)
        maybe_notify(conn, min_score)
    return 0


if __name__ == "__main__":
    sys.exit(main())
