import json
import re

from . import fit, resume, roletypes, scorer

BOLD_RE = re.compile(r"\*(.+?)\*")
NUM_RE = re.compile(r"\d[\d,\.]*\s*(?:%|x\b|\+)?", re.I)
WORD_RE = re.compile(r"[a-z0-9][a-z0-9\.\-\+#]*")
TERM_RE = re.compile(r"\b(?:[A-Z]{2,}|[A-Za-z]+[A-Z][A-Za-z0-9]*)\b")
PROPER_RE = re.compile(r"(?<![.!?]\s)(?<!^)\b[A-Z][a-z][A-Za-z0-9\+\.#\-]*\b", re.M)

MAX_DROP = 6
SIMILARITY_FLOOR = 0.6
LENGTH_BAND = (0.7, 1.35)

RULES = """
You are tailoring one engineer's resume to one job description, or to one kind of role.
The resume is real and goes to real employers under their real name.

The resume below is the candidate's long MASTER. It deliberately holds far more than fits on two
pages. After you answer, code keeps your best-ranked bullets and cuts the rest until
the resume fits on two pages, so your bullet_order IS the selection.

WHAT YOU MAY DO
1. Rank every bullet, best first for this role, in bullet_order.
2. Reorder projects within a job so the most relevant project comes first.
3. Drop up to six bullets that would hurt this application. Never drop for space; the
   page cut does that from your ranking.
4. Reorder the skill groups so the most relevant group is listed first.
5. Rewrite the professional summary.
6. Subtly rephrase individual bullets to use the job description's vocabulary.

ON RANKING
Put the strongest evidence for what this role will be judged on at the top. Recent
work should carry most of the page. Every employer keeps at least two bullets whatever
you rank, so do not spend top ranks keeping an older job alive. The bullet marked
(lead) under each PROJECT carries the project name: it always prints first and is kept
whenever any bullet of its project is kept, so rank a project by its best bullet.
Only about {max_bullets} bullets print in all, so the top of your ranking is what a
screener reads.

A JOB marked "only its N best-ranked bullets print" has been held for a few months, and
more than N bullets would overstate it whatever their quality. Rank its N strongest for
this role first. If one of its bullets sums up the others ("Found and fixed five
production defects ..."), rank that one first among them: with room for three, a summary
plus two stories says more than three stories.

ON BALANCE
The page keeps a mix whatever you rank. The role's focus (named under ROLE FOCUS) gets
about the share stated there and leads; the rest of the page is the candidate's strongest other
engineering. An AI role still shows system design, distributed systems and production
depth, because that is what makes the AI work credible. So the order among the bullets
OUTSIDE the focus matters as much: rank them by how well they show depth this employer
would value, not as an afterthought.

WHAT YOU MAY NOT DO
Never invent a technology, employer, metric, or responsibility. Never move a bullet
between jobs. Never reorder the jobs themselves; they are chronological.

ON REPHRASING, READ THIS TWICE
Rephrasing means changing a few words, not rewriting a sentence. Keep the original
clause structure and keep at least two thirds of the original words. Every emphasised
span, written *like this*, must survive character for character, including the asterisks
and the number inside. Never introduce a technology that is not already named in that
same bullet, even when the job description asks for it. If a bullet already reads well
for this role, leave it out of the rephrase list entirely. Most bullets should not be
rephrased.

A rephrase that changes a number, drops an emphasised span, or names a new technology
will be discarded and the original restored, so there is nothing to gain by reaching.

ON THE SUMMARY
Three sentences, at most 70 words: a screener reads it in seconds. Lead with what this
role is actually about. Use only facts
already present in the resume below, and keep the emphasis markup style. Do not claim
years of experience with anything the resume does not evidence. If you name the candidate's
title, copy it exactly from a job header in the resume, including any grade in brackets;
describe the work, never retitle the candidate (a title no job header shows is a title
they never held). Do not add how often or
how widely something is used (daily, company-wide, millions of users) unless a bullet
says it. Never borrow a capability from the job description that no bullet shows: if
the job asks for something this resume does not evidence, leave it out of the summary.

ON SKILL ORDER
You are reordering group labels only. You cannot add a skill, and you cannot move a
skill between groups. If the role is AI-heavy, put AI and LLM first.

OUTPUT
project_order and bullet_order are complete orderings by id, best first. drop lists ids
to omit. rephrase carries only the bullets you actually changed.
"""

PLAN_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "skills_order": {"type": "array", "items": {"type": "string"}},
        "project_order": {"type": "array", "items": {"type": "integer"}},
        "bullet_order": {"type": "array", "items": {"type": "integer"}},
        "drop": {"type": "array", "items": {"type": "integer"}},
        "rephrase": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"id": {"type": "integer"}, "text": {"type": "string"}},
                "required": ["id", "text"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["summary", "skills_order", "project_order", "bullet_order",
                 "drop", "rephrase"],
    "additionalProperties": False,
}


def plain(text):
    return BOLD_RE.sub(r"\1", text or "")


def tokens(text):
    return set(WORD_RE.findall(plain(text).lower()))


def numbers(text):
    # rstrip ".,": "p99, keyset" must read as 99, not as an invented "99,"
    return sorted(n.strip().lower().rstrip(".,") for n in NUM_RE.findall(plain(text)))


def bold_spans(text):
    return BOLD_RE.findall(text or "")


def similarity(left, right):
    a, b = tokens(left), tokens(right)
    return len(a & b) / len(a | b) if a | b else 1.0


def new_technologies(original, candidate, vocabulary):
    before, after = plain(original).lower(), plain(candidate).lower()
    return sorted(term for term in vocabulary
                  if term.lower() in after and term.lower() not in before)


def vocabulary_of(corpus):
    return set(re.findall(r"[a-z0-9\+#]+", corpus.lower()))


# Everyday short names for a technology the resume names in full. A posting
# says "Postgres"; the resume says "PostgreSQL" (Sarvam, 2026-12-01).
ALIASES = {"postgres": "postgresql", "k8s": "kubernetes"}


def _seen(word, known):
    word = word.lower()
    return (word in known or f"{word}s" in known or word.rstrip("s") in known
            or ALIASES.get(word) in known)


def _known(term, known):
    parts = [p for p in re.split(r"[-\.\s]+", term) if p and p[:1].isupper()]
    return bool(parts) and all(_seen(p, known) for p in parts)


def unknown_terms(candidate, corpus):
    known = vocabulary_of(corpus)
    text = plain(candidate)
    found = set(TERM_RE.findall(text)) | set(PROPER_RE.findall(text))
    return sorted({term for term in found if not _known(term, known)})


def corpus_of(doc):
    """Everything the candidate has actually claimed, as one blob.

    This is the known-vocabulary a tailored summary is checked against, so
    anything missing from it reads as fabricated and gets the whole summary
    reverted. `doc["tail"]` is included because it holds Education and the
    Projects section: without it a summary mentioning Arqly - plausible for
    exactly the AI-platform roles that score highest - was flagged as an
    invented proper noun and silently reverted to the original. That is a
    false-positive revert of the only per-role positioning on the document.
    """
    parts = [doc["summary"]]
    parts += [item for group in doc["skills"] for item in group["items"]]
    parts += [b["text"] for b in resume.bullets(doc)]
    parts += [f'{p["name"]} {p.get("desc") or ""}' for p in resume.projects(doc)]
    parts += [j["header"] for j in doc["jobs"]]
    parts.append(doc.get("tail", ""))
    return plain(" ".join(parts))


def check_rephrase(original, candidate, vocabulary, corpus=""):
    if not candidate or not candidate.strip():
        return "empty"
    for span in bold_spans(original):
        if f"*{span}*" not in candidate:
            return f"lost emphasis *{span}*"
    if numbers(original) != numbers(candidate):
        return "numbers changed"
    ratio = len(candidate) / max(len(original), 1)
    if not LENGTH_BAND[0] <= ratio <= LENGTH_BAND[1]:
        return f"length ratio {ratio:.2f}"
    score = similarity(original, candidate)
    if score < SIMILARITY_FLOOR:
        return f"too different ({score:.2f})"
    added = new_technologies(original, candidate, vocabulary)
    if added:
        return f"added {', '.join(added)}"
    invented = unknown_terms(candidate, corpus + " " + original) if corpus else []
    if invented:
        return f"invented {', '.join(invented)}"
    return None


# Usage and reach claims a model adds to sound impressive. Each is checked
# against the resume, so "fleet-wide" (a real claim in the master) passes.
EMBELLISHMENTS = {"daily", "hourly", "weekly", "widely", "millions", "billions",
                  "company-wide", "org-wide", "organization-wide", "industry-leading",
                  "world-class", "cutting-edge", "state-of-the-art", "best-in-class"}
COMPOUND_RE = re.compile(r"\b[a-z0-9]+(?:-[a-z0-9]+)+\b")
HEADER_RE = re.compile(r'^#job\("([^"]*)",\s*"([^"]*)"')
TITLE_AT_RE = re.compile(r"\b((?:[A-Za-z][\w/-]* ){1,3}(?:engineer|developer))"
                         r"(?: \([^)]*\))?,? at ([A-Z][\w&]*)", re.I)


def retitled(doc, candidate):
    """The title a summary gives him that he never held, or None.

    Background verification compares titles against relieving letters, and a
    title in the summary is read as one. On 2026-12-01 a backend tailoring
    wrote "Senior backend engineer (AVP grade) at Kotak Mahindra Bank"; the
    real title is "Senior Software Engineer (AVP grade)". Lowercase words pass
    every proper-noun check, so titles are compared directly.
    """
    text = plain(candidate)
    bases = {}
    for job in doc["jobs"]:
        match = HEADER_RE.match(job["header"])
        if not match:
            continue
        company, title = match.groups()
        base = re.sub(r"\s*\([^)]*\)\s*$", "", title).strip()
        bases[company.split()[0].lower()] = base
        grade = title[len(base):].strip()             # "(AVP grade)"
        for hit in re.finditer(re.escape(grade), text) if grade else ():
            before = text[:hit.start()].rstrip()
            if not before.endswith(base):
                return " ".join(before.split()[-3:] + [grade])
    for match in TITLE_AT_RE.finditer(text):
        base = bases.get(match.group(2).lower())
        if base and not match.group(1).lower().endswith(base.lower()):
            return match.group(0)
    return None


SUMMARY_MAX_WORDS = 85       # the prompt asks for 70; this is the hard stop


def check_summary(original_doc, candidate, vocabulary=None, jd=None):
    """Why a tailored summary must be reverted, or None.

    Beyond invented figures and names: a usage claim no bullet makes ("that
    on-call teams use daily", seen 2026-12-01), and a hyphenated capability
    lifted from the job description that the resume never evidences
    ("self-service tooling", seen the same day). Those read as plain English,
    so the proper-noun check above them cannot see them.
    """
    if not candidate or not candidate.strip():
        return "empty"
    words = len(plain(candidate).split())
    if words > SUMMARY_MAX_WORDS:
        return f"too long ({words} words, limit {SUMMARY_MAX_WORDS})"
    known = set(numbers(original_doc["summary"]))
    for bullet in resume.bullets(original_doc):
        known.update(numbers(bullet["text"]))
    unknown = [n for n in numbers(candidate) if n not in known]
    if unknown:
        return f"invented figures {', '.join(unknown)}"
    corpus = corpus_of(original_doc)
    invented = unknown_terms(candidate, corpus)
    if invented:
        return f"invented {', '.join(invented)}"
    title = retitled(original_doc, candidate)
    if title:
        return f"retitled: {title}"
    claimed = {w.rstrip(".") for w in tokens(candidate)}    # "daily." ends a sentence
    said = {w.rstrip(".") for w in tokens(corpus)}
    puffed = sorted(w for w in EMBELLISHMENTS if w in claimed and w not in said)
    if puffed:
        return f"unsupported claim {', '.join(puffed)}"
    if jd:
        lifted = set(COMPOUND_RE.findall(plain(candidate).lower()))
        lifted = {w for w in lifted if w in jd.lower() and w not in corpus.lower()}
        if lifted:
            return f"borrowed from the job description: {', '.join(sorted(lifted))}"
    return None


def scrub(text):
    """Strip the surface tells of machine-written prose from model output.

    This only ever touches text the MODEL produced, never the candidate's own
    wording. The em dash is the strongest single tell: it appears in about 92%
    of machine-generated resumes at roughly four per document, and the penalty
    is human-side and late - 90% of employers say they have turned away real
    candidates for looking AI-generated, and 57% added another interview round
    because of it. Commercial AI detectors are not the threat (they run at a
    24.6% false-positive rate, and flag 61% of non-native-English writing); the
    screener forming an impression in the first read is.
    """
    if not isinstance(text, str):
        return text
    text = text.replace("—", " - ").replace("–", "-")
    return re.sub(r"\s{2,}", " ", text).strip()


def floor_safe(doc, drop):
    """The drops that still leave every employer fit.FLOOR bullets (or all it
    has): a job emptied by drops would print as a bare header, which the page
    cut cannot repair because dropped bullets are gone before it runs."""
    kept = []
    for job in doc["jobs"]:
        ids = [b["id"] for b in job["bullets"]] + \
              [b["id"] for p in job["projects"] for b in p["bullets"]]
        need = min(fit.FLOOR, len(ids))
        for bullet_id in [i for i in drop if i in ids]:
            if len(ids) - len([i for i in kept if i in ids]) - 1 >= need:
                kept.append(bullet_id)
    return [i for i in drop if i in kept]


def sanitize(doc, raw, jd=None):
    raw = {**raw, "summary": scrub(raw.get("summary")),
           "rephrase": [{**e, "text": scrub(e.get("text"))}
                        for e in (raw.get("rephrase") or [])]}
    vocabulary = resume.skill_items(doc)
    corpus = corpus_of(doc)
    by_id = {b["id"]: b["text"] for b in resume.bullets(doc)}
    valid_bullets = set(by_id)
    valid_projects = {p["id"] for p in resume.projects(doc)}
    labels = {g["label"] for g in doc["skills"]}

    report = {"rephrased": [], "reverted": [], "dropped": [], "summary": "kept"}

    rephrase = []
    for entry in raw.get("rephrase") or []:
        bullet_id, text = entry.get("id"), entry.get("text")
        if bullet_id not in valid_bullets:
            report["reverted"].append((bullet_id, "unknown id"))
            continue
        reason = check_rephrase(by_id[bullet_id], text, vocabulary, corpus)
        if reason:
            report["reverted"].append((bullet_id, reason))
            continue
        rephrase.append({"id": bullet_id, "text": text})
        report["rephrased"].append({"id": bullet_id, "before": by_id[bullet_id],
                                    "after": text})

    drop = floor_safe(doc, [i for i in (raw.get("drop") or []) if i in valid_bullets])
    drop = drop[:MAX_DROP]
    report["dropped"] = drop

    summary = raw.get("summary")
    reason = check_summary(doc, summary, jd=jd)
    if reason:
        report["summary"] = f"reverted: {reason}"
        summary = None
    elif summary:
        report["summary"] = "tailored"

    order = [label for label in (raw.get("skills_order") or []) if label in labels]

    return {
        "summary": summary,
        "skills_order": order,
        "project_order": [i for i in (raw.get("project_order") or [])
                          if i in valid_projects],
        "bullet_order": [i for i in (raw.get("bullet_order") or [])
                         if i in valid_bullets],
        "drop": drop,
        "rephrase": rephrase,
    }, report


def inventory(doc):
    lines = ["CURRENT SUMMARY", doc["summary"], "", "SKILL GROUPS"]
    lines += [f'{g["label"]}: {", ".join(g["items"])}' for g in doc["skills"]]
    lines += ["", "EXPERIENCE"]
    for job in doc["jobs"]:
        cap = fit.job_cap(job)
        held = (f" (held {fit.tenure_months(job)} months: only its {cap} best-ranked "
                f"bullets print)") if cap else ""
        lines.append(f'JOB {job["company"]}{held}')
        for bullet in job["bullets"]:
            lines.append(f'  [{bullet["id"]}] {bullet["text"]}')
        for project in job["projects"]:
            about = f' ({project["desc"]})' if project.get("desc") else ""
            lines.append(f'  PROJECT {project["id"]} {project["name"]}{about}')
            for n, bullet in enumerate(project["bullets"]):
                mark = " (lead)" if n == 0 else ""
                lines.append(f'    [{bullet["id"]}]{mark} {bullet["text"]}')
    return "\n".join(lines)


def system_blocks(doc):
    return [{
        "type": "text",
        "text": (RULES.replace("{max_bullets}", str(fit.MAX_BULLETS))
                 + "\n\nTHE RESUME\n" + inventory(doc)),
        "cache_control": {"type": "ephemeral"},
    }]


FOCUS_TEXT = {
    "ai": "AI and LLM engineering (agents, tool calling, retrieval, evals, LLM operations)",
    "platform": "platform engineering (Kubernetes-native services, observability, "
                "reliability, automation)",
    "backend": "backend engineering (services, data, messaging, correctness under load)",
}


def request_kwargs(model, doc, job, role=None):
    focus = ""
    if role:
        kind, share = roletypes.focus(role)
        focus = (f'ROLE FOCUS: {FOCUS_TEXT.get(kind, kind)}, about {round(share * 100)}% '
                 f"of the bullets; the rest is the candidate's strongest other engineering\n")
    prompt = (f'ROLE: {job["title"]} at {job["company"]}\n'
              f'LOCATION: {job.get("location") or "unspecified"}\n'
              f'{focus}\n'
              f'JOB DESCRIPTION\n{(job.get("jd_text") or "")[:scorer.MAX_JD_CHARS]}')
    return {
        "model": model,
        "max_tokens": 8192,
        "system": system_blocks(doc),
        "messages": [{"role": "user", "content": prompt}],
        "output_config": {
            "effort": "medium",
            "format": {"type": "json_schema", "schema": PLAN_SCHEMA},
        },
    }


SUMMARY_SCHEMA = {
    "type": "object",
    "properties": {"summary": {"type": "string"}},
    "required": ["summary"],
    "additionalProperties": False,
}


def _reply(client, kwargs):
    text = scorer.response_text(scorer.create_message(client, **kwargs))
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        match = scorer.JSON_RE.search(text or "")
        if not match:
            raise ValueError(f"no json in tailor response: {str(text)[:200]!r}")
        return json.loads(match.group(0))


def retry_summary(client, kwargs, draft, reason):
    """One more summary after a rejected one, told exactly why it failed.

    A rejected summary falls back to the master's generic one, which is the
    only per-role positioning on the page; on 2026-12-01 the backend type lost
    its summary over the single word "JVM". The system prompt is the cached
    one, so this costs one short call, made only after a rejection."""
    message = (kwargs["messages"][0]["content"]
               + "\n\nWrite ONLY the professional summary for this role. Your previous "
               f"draft was rejected ({reason}):\n{draft}\n\nFix exactly that. Use only "
               "facts and terms that appear in the resume above.")
    retry = {**kwargs, "max_tokens": 2000, "messages": [{"role": "user", "content": message}],
             "output_config": {**kwargs["output_config"],
                               "format": {"type": "json_schema", "schema": SUMMARY_SCHEMA}}}
    return scrub(_reply(client, retry).get("summary"))


def plan_for(client, model, doc, job, role=None):
    kwargs = request_kwargs(model, doc, job, role)
    raw = _reply(client, kwargs)
    jd = job.get("jd_text")
    plan, report = sanitize(doc, raw, jd=jd)
    if report["summary"].startswith("reverted") and raw.get("summary"):
        reason = report["summary"].removeprefix("reverted: ")
        try:
            summary = retry_summary(client, kwargs, scrub(raw["summary"]), reason)
        except Exception as error:                # the first plan still stands
            report["summary"] += f"; retry failed: {error}"
            return plan, report
        second = check_summary(doc, summary, jd=jd)
        if second:
            report["summary"] += f"; retry reverted: {second}"
        else:
            plan["summary"] = summary
            report["summary"] = f"tailored on retry (first draft: {reason})"
    if not plan.get("summary"):
        # The master's own summary is written long; a sent resume never is.
        plan["summary"] = resume.short_summary(doc["summary"], SUMMARY_MAX_WORDS)
        report["summary"] += (f"; sent the master's own summary cut to "
                              f"{len(plain(plan['summary']).split())} words")
    return plan, report
