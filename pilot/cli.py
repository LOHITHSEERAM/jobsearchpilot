import argparse
import os
import sys
from datetime import date
from pathlib import Path

import yaml

from . import db, decisions, filter as rules, notify, render, scorer, server, sources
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


def cmd_serve(conn, min_score, port=None, open_browser=True):
    server.serve(conn, min_score,
                 port=int(port or os.getenv("PILOT_PORT", "8765")),
                 open_browser=open_browser)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="pilot")
    parser.add_argument("command",
                        choices=["fetch", "filter", "score", "render", "run", "serve"])
    parser.add_argument("--no-sites", action="store_true",
                        help="skip linkedin, instahyre; ats boards only")
    parser.add_argument("--port", type=int, help="port for serve, default 8765")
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
    else:
        cmd_fetch(conn, load_companies(), use_sites=use_sites)
        cmd_score(conn)
        cmd_render(conn, min_score=min_score)
        maybe_notify(conn, min_score)
    return 0


if __name__ == "__main__":
    sys.exit(main())
