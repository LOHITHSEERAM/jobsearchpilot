import json
import re

from . import resume, scorer

BOLD_RE = re.compile(r"\*(.+?)\*")
NUM_RE = re.compile(r"\d[\d,\.]*\s*(?:%|x\b|\+)?", re.I)
WORD_RE = re.compile(r"[a-z0-9][a-z0-9\.\-\+#]*")
TERM_RE = re.compile(r"\b(?:[A-Z]{2,}|[A-Za-z]+[A-Z][A-Za-z0-9]*)\b")
PROPER_RE = re.compile(r"(?<![.!?]\s)(?<!^)\b[A-Z][a-z][A-Za-z0-9\+\.#\-]*\b", re.M)

MAX_DROP = 6
SIMILARITY_FLOOR = 0.6
LENGTH_BAND = (0.7, 1.35)

RULES = """
You are tailoring one engineer's resume to one job description. The resume is real and
goes to a real employer under his real name.

WHAT YOU MAY DO
1. Reorder projects within a job so the most relevant project comes first.
2. Reorder bullets within a project so the most relevant bullet comes first.
3. Drop up to six bullets that have no bearing on this role.
4. Reorder the skill groups so the most relevant group is listed first.
5. Rewrite the professional summary.
6. Subtly rephrase individual bullets to use the job description's vocabulary.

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
Three or four sentences. Lead with what this role is actually about. Use only facts
already present in the resume below, and keep the emphasis markup style. Do not claim
years of experience with anything the resume does not evidence.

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
    return sorted(n.strip().lower().rstrip(".") for n in NUM_RE.findall(plain(text)))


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


def _seen(word, known):
    word = word.lower()
    return word in known or f"{word}s" in known or word.rstrip("s") in known


def _known(term, known):
    parts = [p for p in re.split(r"[-\.\s]+", term) if p and p[:1].isupper()]
    return bool(parts) and all(_seen(p, known) for p in parts)


def unknown_terms(candidate, corpus):
    known = vocabulary_of(corpus)
    text = plain(candidate)
    found = set(TERM_RE.findall(text)) | set(PROPER_RE.findall(text))
    return sorted({term for term in found if not _known(term, known)})


def corpus_of(doc):
    parts = [doc["summary"]]
    parts += [item for group in doc["skills"] for item in group["items"]]
    parts += [b["text"] for b in resume.bullets(doc)]
    parts += [p["name"] for p in resume.projects(doc)]
    parts += [j["header"] for j in doc["jobs"]]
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


def check_summary(original_doc, candidate, vocabulary=None):
    if not candidate or not candidate.strip():
        return "empty"
    known = set(numbers(original_doc["summary"]))
    for bullet in resume.bullets(original_doc):
        known.update(numbers(bullet["text"]))
    unknown = [n for n in numbers(candidate) if n not in known]
    if unknown:
        return f"invented figures {', '.join(unknown)}"
    invented = unknown_terms(candidate, corpus_of(original_doc))
    if invented:
        return f"invented {', '.join(invented)}"
    return None


def sanitize(doc, raw):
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

    drop = [i for i in (raw.get("drop") or []) if i in valid_bullets][:MAX_DROP]
    report["dropped"] = drop

    summary = raw.get("summary")
    reason = check_summary(doc, summary)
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
        lines.append(f'JOB {job["company"]}')
        for bullet in job["bullets"]:
            lines.append(f'  [{bullet["id"]}] {bullet["text"]}')
        for project in job["projects"]:
            lines.append(f'  PROJECT {project["id"]} {project["name"]}')
            for bullet in project["bullets"]:
                lines.append(f'    [{bullet["id"]}] {bullet["text"]}')
    return "\n".join(lines)


def system_blocks(doc):
    return [{
        "type": "text",
        "text": RULES + "\n\nTHE RESUME\n" + inventory(doc),
        "cache_control": {"type": "ephemeral"},
    }]


def request_kwargs(model, doc, job):
    prompt = (f'ROLE: {job["title"]} at {job["company"]}\n'
              f'LOCATION: {job.get("location") or "unspecified"}\n\n'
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


def plan_for(client, model, doc, job):
    response = client.messages.create(**request_kwargs(model, doc, job))
    text = next(b.text for b in response.content if b.type == "text")
    try:
        raw = json.loads(text)
    except json.JSONDecodeError:
        match = scorer.JSON_RE.search(text or "")
        if not match:
            raise ValueError(f"no json in tailor response: {str(text)[:200]!r}")
        raw = json.loads(match.group(0))
    return sanitize(doc, raw)
