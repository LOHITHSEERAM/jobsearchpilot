"""Cut a resume down to the page budget.

The master resume is long on purpose: every real piece of work, so that each
tailored resume can choose from all of it. What gets SENT is two pages. This
module turns a ranking of bullets into the largest selection that fits.

The budget is measured, not estimated: each candidate selection is compiled
with typst and its pages counted. Line wrapping depends on the font, the
column width and every word in the bullet, so a character budget would be
wrong in both directions. A binary search over "keep the k best-ranked
bullets" needs about log2(n) compiles, roughly a second for this resume.

These rules hold whatever the ranking says:
  * every employer keeps at least FLOOR bullets (or all it has), so no job in
    the work history renders as a bare header;
  * a project's first bullet (its lead, which carries the project name) is
    kept whenever any bullet of that project is;
  * a job held only a few months prints at most job_cap() bullets, and no
    project more than MAX_PER_PROJECT;
  * the whole page carries at most MAX_BULLETS, even when more would fit.

A role's FOCUS (ai, platform or backend, from each bullet's #kind tag) leads
but does not take over. mix() interleaves the ranking so about `share` of any
prefix is focus work and the rest is the best of everything else. An AI role
must still show system design, distributed systems and production depth: an
AI page with no backend reads as a prompt engineer, which is not the
candidate.
"""

import re
import shutil
import subprocess
import tempfile
from datetime import date
from pathlib import Path

from . import resume

MAX_PAGES = 2
FLOOR = 2
# Fewer, stronger bullets get a resume shortlisted: a screener skims, and two
# full pages of 26-28 bullets buried the best work (user, 2026-12-01: "slightly
# reduce the content size ... shortlisting will be difficult"). A cut stops at
# MAX_BULLETS even when more would fit, so page two may end early.
MAX_BULLETS = 22
# No project takes more than this many of those bullets. With 22 in all, the
# AI resume of 2026-12-01 spent every AI slot on NEO's ten bullets and dropped
# FlowSense (LLM root-cause analysis, RAG) entirely; a project's seventh
# bullet says less than another project's best.
MAX_PER_PROJECT = 6
# "Dont add too many points to Kotak. i have just three months. max two or
# three only for every resume" (2026-12-01). A job's bullets are capped by how
# long it has been held, so the cap relaxes on its own as the job ages:
# (under this many months, at most this many bullets).
NEW_JOB_CAPS = ((6, 3), (12, 4))
DATES_RE = re.compile(r'"([A-Z][a-z]{2}) (\d{4}) - (?:([A-Z][a-z]{2}) (\d{4})|Present)"')
MONTHS = {name: n for n, name in enumerate(
    ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"], 1)}
# A bullet tagged #kind(..., "summary") sums up its job's other bullets (the
# Kotak "five production defects and one bottleneck" line). It earns its place
# on a short page; next to SUMMED_UP of the bullets it sums up it only repeats
# them, so choose() leaves it out and the space goes to another bullet.
SUMMARY = "summary"
SUMMED_UP = 3


def groups(doc):
    """Bullet groups in render order: a job's projects, then its own bullets."""
    out = []
    for job in doc["jobs"]:
        out += [p["bullets"] for p in job["projects"] if p["bullets"]]
        if job["bullets"]:
            out.append(job["bullets"])
    return out


def default_rank(doc):
    """The ranking used when no model has ranked anything.

    Every group's first bullet, then each group's later bullets in proportion
    to its size: a cut at 45% keeps about 45% of every project. So within a
    group, the master's own order is the priority: put the strongest bullet
    of each project first in the master.
    """
    keyed = []
    for position, bullets in enumerate(groups(doc)):
        for depth, bullet in enumerate(bullets):
            keyed.append((depth / len(bullets), position, depth, bullet["id"]))
    return [entry[-1] for entry in sorted(keyed)]


def mix(rank, kinds, focus, share):
    """`rank` reordered so about `share` of every prefix is `focus` work.

    Within the focus bullets and within the rest, `rank`'s own order holds;
    only how the two are interleaved changes. Focus work comes first. When
    one side runs out, the other fills the remaining places.
    """
    if not focus or share is None:
        return list(rank)
    lead = [i for i in rank if focus in kinds.get(i, ())]
    rest = [i for i in rank if focus not in kinds.get(i, ())]
    out, taken = [], 0
    while lead or rest:
        if lead and (not rest or taken < share * (len(out) + 1)):
            out.append(lead.pop(0))
            taken += 1
        else:
            out.append(rest.pop(0))
    return out


def demote(doc, rank, today=None):
    """`rank` with every bullet past its project's or job's cap moved to the end.

    choose() enforces the caps; this keeps capped-out bullets from taking
    places in the mix first. Without it NEO's seventh to tenth bullets filled
    AI places and were then cut, leaving an AI page with 8 AI bullets of 22.
    """
    position = {bullet_id: n for n, bullet_id in enumerate(rank)}
    where = lambda i: position.get(i, len(position))
    over = set()
    for project in resume.projects(doc):
        lead = resume.lead_id(project)
        others = sorted((b["id"] for b in project["bullets"] if b["id"] != lead), key=where)
        over |= set(others[MAX_PER_PROJECT - 1:])
    for job in doc["jobs"]:
        cap = job_cap(job, today)
        if cap is not None:
            over |= set(sorted(_job_ids(job), key=where)[cap:])
    return [i for i in rank if i not in over] + [i for i in rank if i in over]


def ranking(doc, order=None, focus=None, share=None, today=None):
    """A model's order first (unknown ids ignored), the default rank after it,
    capped-out bullets last, then mixed for the role's focus."""
    present = {b["id"]: b for b in resume.bullets(doc)}
    head = [i for i in dict.fromkeys(order or []) if i in present]
    seen = set(head)
    rank = demote(doc, head + [i for i in default_rank(doc) if i not in seen], today)
    kinds = {i: b.get("kinds") or () for i, b in present.items()}
    return mix(rank, kinds, focus, share)


def project_order(doc, focus):
    """Project ids, those richest in `focus` work first (master order breaks
    ties). The fallback when a model gave no project order."""
    def density(project):
        hits = [focus in (b.get("kinds") or ()) for b in project["bullets"]]
        return sum(hits) / len(hits) if hits else 0
    ordered = sorted(enumerate(resume.projects(doc)),
                     key=lambda item: (-density(item[1]), item[0]))
    return [project["id"] for _, project in ordered]


def _job_ids(job):
    return [b["id"] for b in job["bullets"]] + \
           [b["id"] for p in job["projects"] for b in p["bullets"]]


def tenure_months(job, today=None):
    """Whole months between a job header's start and end ("Present" = today)."""
    match = DATES_RE.search(job.get("header") or "")
    if not match or match.group(1) not in MONTHS:
        return None
    start = int(match.group(2)) * 12 + MONTHS[match.group(1)]
    if match.group(3):
        if match.group(3) not in MONTHS:
            return None
        end = int(match.group(4)) * 12 + MONTHS[match.group(3)]
    else:
        today = today or date.today()
        end = today.year * 12 + today.month
    return max(0, end - start)


def job_cap(job, today=None):
    """Most bullets a job may print, or None when it is old enough to be uncapped."""
    months = tenure_months(job, today)
    if months is None:
        return None
    return next((cap for under, cap in NEW_JOB_CAPS if months < under), None)


def _capped(job, keep, cap, position):
    """`keep` with at most `cap` of this job's bullets, the best-ranked ones,
    never a project sibling without its lead."""
    mine = sorted((i for i in _job_ids(job) if i in keep),
                  key=lambda i: position.get(i, len(position)))
    if len(mine) <= cap:
        return keep
    lead_of = {b["id"]: resume.lead_id(p) for p in job["projects"] for b in p["bullets"]}
    chosen = []
    for bullet_id in mine:
        if bullet_id in chosen:          # a lead already taken for its sibling
            continue
        lead = lead_of.get(bullet_id, bullet_id)
        need = [] if lead == bullet_id or lead in chosen else [lead]
        if len(chosen) + len(need) < cap:
            chosen += need + [bullet_id]
    return (keep - set(mine)) | set(chosen)


def choose(doc, rank, k, floor=FLOOR, today=None):
    keep = set(rank[:k])
    position = {bullet_id: n for n, bullet_id in enumerate(rank)}
    for job in doc["jobs"]:
        ids = sorted(_job_ids(job), key=lambda i: position.get(i, len(position)))
        keep.update(ids[:floor])
    for project in resume.projects(doc):
        if any(b["id"] in keep for b in project["bullets"]):
            keep.add(resume.lead_id(project))
        ids = [b["id"] for b in project["bullets"] if b["id"] in keep]
        if len(ids) > MAX_PER_PROJECT:   # the lead plus its best-ranked siblings
            lead = resume.lead_id(project)
            rest = sorted((i for i in ids if i != lead),
                          key=lambda i: position.get(i, len(position)))
            keep = (keep - set(ids)) | {lead} | set(rest[:MAX_PER_PROJECT - 1])
    for job in doc["jobs"]:              # before the summary rule: a capped job
        cap = job_cap(job, today)        # may well keep its summary bullet
        if cap is not None:
            keep = _capped(job, keep, cap, position)
    for job in doc["jobs"]:
        bullets = job["bullets"] + [b for p in job["projects"] for b in p["bullets"]]
        sums = {b["id"] for b in bullets if SUMMARY in (b.get("kinds") or ())}
        if len([b for b in bullets if b["id"] in keep and b["id"] not in sums]) >= SUMMED_UP:
            keep -= sums
    return keep


def only(doc, keep):
    jobs = []
    for job in doc["jobs"]:
        projects = [{**p, "bullets": [b for b in p["bullets"] if b["id"] in keep]}
                    for p in job["projects"]]
        jobs.append({**job,
                     "bullets": [b for b in job["bullets"] if b["id"] in keep],
                     "projects": [p for p in projects if p["bullets"]]})
    return {**doc, "jobs": jobs}


def page_count(text):
    """Pages typst lays `text` out on, or None when typst is not installed."""
    typst = shutil.which("typst")
    if not typst:
        return None
    with tempfile.TemporaryDirectory() as folder:
        source = Path(folder) / "resume.typ"
        source.write_text(text, encoding="utf-8")
        pdf = source.with_suffix(".pdf")
        result = subprocess.run([typst, "compile", str(source), str(pdf)],
                                capture_output=True, text=True)
        if result.returncode:
            raise RuntimeError(f"typst failed: {result.stderr.strip()[:400]}")
        from pypdf import PdfReader

        return len(PdfReader(str(pdf)).pages)


def cut(doc, order=None, max_pages=MAX_PAGES, count=page_count, focus=None, share=None,
        max_bullets=MAX_BULLETS, today=None):
    """(typst text, kept bullet ids): the most best-ranked bullets that fit in
    `max_pages` AND number at most `max_bullets`.

    `doc` is a parsed resume, usually after resume.apply_plan. `order` is a
    ranking of bullet ids, best first; anything it omits ranks after it in the
    default order. `focus` and `share` mix the ranking for a role (see mix()).
    When typst is missing only the bullet budget applies, and nothing can be
    compiled into a PDF either, so nothing oversized is ever sent.
    """
    rank = ranking(doc, order, focus, share, today)

    def selection(k):
        keep = choose(doc, rank, k, today=today)
        return resume.render(only(doc, keep), whole=True), keep

    def fits(k):
        text, keep = selection(k)
        if max_bullets and len(keep) > max_bullets:
            return False                  # decided without compiling anything
        pages = count(text)
        return pages is None or pages <= max_pages

    if fits(len(rank)):
        return selection(len(rank))
    low, high = 0, len(rank)
    while high - low > 1:
        middle = (low + high) // 2
        if fits(middle):
            low = middle
        else:
            high = middle
    return selection(low)
