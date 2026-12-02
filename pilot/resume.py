import re
from pathlib import Path

SUMMARY_HEAD = '#section("Professional Summary")'
SKILLS_HEAD = '#section("Technical Skills")'
EXPERIENCE_HEAD = '#section("Work Experience")'
SECTION_RE = re.compile(r'^#section\("(.+?)"\)', re.M)
SKILL_RE = re.compile(r"^\*(.+?):\*\s*(.*?)\s*\\?$")
JOB_RE = re.compile(r'^#job\("(.+?)"')
# A project groups bullets under one job: `#project("Name", "what it is")`; the
# older `#proj("Name")` still parses. Neither line is ever written into a tailored
# resume. render() puts the name inline on the project's first bullet instead,
# because a standalone undated project line is read as an EMPLOYER by resume
# parsers (16 phantom employers on 2026-11-22; see pilot/contract.py).
PROJECT_RE = re.compile(r'^#proj(?:ect)?\("((?:[^"\\]|\\.)*)"'
                        r'(?:\s*,\s*"((?:[^"\\]|\\.)*)")?\)\s*$')
BULLET_RE = re.compile(r"^-\s+(.*)$")
# What a bullet is evidence of: `- text #kind("ai", "platform")`. pilot/fit.py
# uses it to keep a role's focus work leading without crowding out the rest.
# The tag is cut from the text here, so no model and no resume ever sees it.
KIND_RE = re.compile(r'\s*#kind\(((?:\s*"[A-Za-z]+"\s*,?)*)\)\s*$')
NOTE_START = "#note("

# For keep_whole(): spans the renderer may never break a line inside.
TOKEN_RE = re.compile(r"(?:\*[^*\n]+\*|[^\s*])+")
HEADERISH_RE = re.compile(r"[A-Z(]")
UNSAFE = set("#[]\\$<>@`=")


def _depth(line, depth):
    """Parenthesis depth after `line`, ignoring parens inside "strings"."""
    quoted = escaped = False
    for char in line:
        if quoted:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                quoted = False
        elif char == '"':
            quoted = True
        elif char == "(":
            depth += 1
        elif char == ")":
            depth = max(0, depth - 1)
    return depth


def strip_notes(text):
    """Remove every `#note(...)` call, single- or multi-line.

    Notes are master-only reading: how to explain a bullet in an interview,
    which number is still missing. They must never reach a tailored resume, the
    tailor's anti-fabrication corpus, the scoring profile or a written
    application answer, so they are cut here, before anything else parses the
    file. A note line starts with `#note(` and ends where its parentheses close.
    """
    out, depth = [], 0
    for line in text.splitlines(keepends=True):
        if depth == 0 and not line.lstrip().startswith(NOTE_START):
            out.append(line)
            continue
        depth = _depth(line, depth)
    return "".join(out)


def _unquote(value):
    return re.sub(r'\\(.)', r"\1", value or "")


def _split(text, head):
    index = text.index(head)
    return text[:index], text[index + len(head):]


def parse(text):
    if SUMMARY_HEAD not in text or EXPERIENCE_HEAD not in text:
        raise ValueError("resume is missing the Professional Summary or Work Experience section")

    text = strip_notes(text)
    preamble, rest = _split(text, SUMMARY_HEAD)
    summary_block, rest = _split(rest, SKILLS_HEAD)
    skills_block, rest = _split(rest, EXPERIENCE_HEAD)

    match = SECTION_RE.search(rest)
    cut = match.start() if match else len(rest)
    experience_block, tail = rest[:cut], rest[cut:]

    doc = {
        "preamble": preamble,
        "summary": summary_block.strip(),
        "skills": [],
        "skills_pre": [],
        "skills_post": [],
        "jobs": _parse_experience(experience_block),
        "tail": tail,
    }
    _parse_skills(skills_block, doc)
    _number(doc)
    return doc


def split_items(text):
    items, depth, current = [], 0, []
    for char in text:
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
        if char == "," and depth == 0:
            items.append("".join(current).strip())
            current = []
        else:
            current.append(char)
    items.append("".join(current).strip())
    return [i for i in items if i]


def _parse_skills(block, doc):
    seen = False
    for line in block.splitlines():
        match = SKILL_RE.match(line.strip())
        if match:
            seen = True
            doc["skills"].append({"label": match.group(1),
                                  "items": split_items(match.group(2))})
        elif line.strip():
            (doc["skills_post"] if seen else doc["skills_pre"]).append(line)


def _parse_experience(block):
    jobs = []
    for line in block.splitlines():
        stripped = line.strip()
        if JOB_RE.match(stripped):
            jobs.append({"header": stripped, "company": JOB_RE.match(stripped).group(1),
                         "bullets": [], "projects": []})
        elif PROJECT_RE.match(stripped):
            match = PROJECT_RE.match(stripped)
            jobs[-1]["projects"].append({"header": stripped,
                                         "name": _unquote(match.group(1)),
                                         "desc": _unquote(match.group(2)),
                                         "bullets": []})
        elif BULLET_RE.match(stripped):
            # A job's own bullets come before its first #project line: once a
            # project has started, every bullet belongs to the latest project.
            target = jobs[-1]["projects"][-1] if jobs[-1]["projects"] else jobs[-1]
            target["bullets"].append(_kinds(BULLET_RE.match(stripped).group(1)))
    return jobs


def _kinds(text):
    """(bullet text without its #kind tag, the kinds it named, lowercased)."""
    match = KIND_RE.search(text)
    if not match:
        return text, ()
    found = tuple(k.lower() for k in re.findall(r'"([A-Za-z]+)"', match.group(1)))
    return text[:match.start()].rstrip(), found


def _number(doc):
    bullet_id = 0
    project_id = 0

    def numbered(items):
        nonlocal bullet_id
        out = []
        for text, kinds in items:
            bullet_id += 1
            out.append({"id": bullet_id, "text": text, "kinds": kinds})
        return out

    for job in doc["jobs"]:
        job["bullets"] = numbered(job["bullets"])
        for project in job["projects"]:
            project["id"] = (project_id := project_id + 1)
            project["bullets"] = numbered(project["bullets"])


def bullets(doc):
    out = []
    for job in doc["jobs"]:
        out.extend(job["bullets"])
        for project in job["projects"]:
            out.extend(project["bullets"])
    return out


def projects(doc):
    return [p for job in doc["jobs"] for p in job["projects"]]


def skill_items(doc):
    return {item for group in doc["skills"] for item in group["items"]}


def _ordered(items, order, key):
    rank = {value: index for index, value in enumerate(order or [])}
    return sorted(items, key=lambda i: (rank.get(key(i), len(rank)),))


def apply_plan(doc, plan):
    plan = plan or {}
    drop = set(plan.get("drop") or [])
    rewrites = {r["id"]: r["text"] for r in plan.get("rephrase") or []}
    bullet_order = plan.get("bullet_order") or []
    project_order = plan.get("project_order") or []

    def render_bullets(items, lead=None):
        kept = [b for b in items if b["id"] not in drop]
        # A project's first bullet is its lead: it carries the project name in
        # the rendered resume, so it stays first and survives while any
        # sibling does. Without it the siblings would sit under no name.
        if lead is not None and kept and all(b["id"] != lead for b in kept):
            kept.append(items[0])
        kept = _ordered(kept, bullet_order, lambda b: b["id"])
        if lead is not None:
            kept.sort(key=lambda b: b["id"] != lead)
        return [{**b, "text": rewrites.get(b["id"], b["text"])} for b in kept]

    out = {**doc, "jobs": []}
    for job in doc["jobs"]:
        ordered = _ordered(job["projects"], project_order, lambda p: p["id"])
        kept = [{**p, "bullets": render_bullets(p["bullets"], lead_id(p))} for p in ordered]
        out["jobs"].append({
            **job,
            "bullets": render_bullets(job["bullets"]),
            "projects": [p for p in kept if p["bullets"]],
        })

    if plan.get("summary"):
        out["summary"] = plan["summary"]
    if plan.get("skills_order"):
        out["skills"] = _ordered(doc["skills"], plan["skills_order"],
                                 lambda g: g["label"])
    return out


SENTENCE_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z*])")


def short_summary(text, words):
    """`text` cut at a sentence end to at most `words` words (always at least
    its first sentence). Used wherever the master's own summary would be sent:
    it is written long, as the source every tailored summary is drawn from."""
    out = []
    for sentence in SENTENCE_RE.split(text.strip()):
        if out and len(" ".join(out + [sentence]).split()) > words:
            break
        out.append(sentence)
    return " ".join(out)


def lead_id(project):
    return project["bullets"][0]["id"] if project["bullets"] else None


def lead_in(project):
    """The inline name a project's first bullet carries: `*Name* (what it is): `."""
    name, desc = project.get("name") or "", project.get("desc") or ""
    if not name:
        return ""
    return f"*{name}* ({desc}): " if desc else f"*{name}*: "


def keep_whole(text):
    """Typst markup for `text` in which no line can break inside a hyphenated or
    slashed word, or just before a word that starts with a capital or "(".

    Both breaks damage what a parser reads. A break after a hyphen extracts as
    "per- region", a split token a keyword search misses. A wrapped line that
    starts with a capitalised word is weakly header-shaped, so a parser may
    take it for an undated job entry. pilot/contract.py rejects the first and
    caps the second, and either one makes a tailored resume unsendable.
    Rewording bullets until every wrap lands well (how the old master was
    tuned) breaks again the moment a bullet is cut, reordered or rephrased.
    So each such word is glued to the word before it inside a box(), which
    moves the break to the space before. Words and spaces are unchanged:
    boxed text extracts exactly as before; only where a line may end differs.
    """
    tokens = TOKEN_RE.findall(text)
    if " ".join(tokens) != " ".join(text.split()):
        return text                      # unusual markup: leave it as it is
    groups = []                          # [words, safe]
    for token in tokens:
        safe = not set(token) & UNSAFE
        glue = HEADERISH_RE.match(token.lstrip("*"))
        if groups and glue and safe and groups[-1][1]:
            groups[-1][0].append(token)
        else:
            groups.append([[token], safe])
    out = []
    for words, safe in groups:
        chunk = " ".join(words)
        boxed = len(words) > 1 or "-" in chunk or "/" in chunk
        out.append(f"#box[{chunk}]" if safe and boxed else chunk)
    return " ".join(out)


def render(doc, whole=False):
    """A sendable resume: no #project or #note lines, project names inline.

    Each job's projects come first, then the bullets that belong to no project
    (scope, mentoring, operations), so the work that carries the role leads.
    `whole=True` sets the summary and bullets with keep_whole(); everything
    that is compiled to be sent uses it (pilot/fit.py).
    """
    shape = keep_whole if whole else (lambda text: text)
    parts = [doc["preamble"].rstrip("\n"), "", SUMMARY_HEAD, shape(doc["summary"]), "",
             SKILLS_HEAD]
    parts += [line for line in doc["skills_pre"]]
    lines = [f'*{g["label"]}:* {", ".join(g["items"])}' for g in doc["skills"]]
    parts += [line + " \\" for line in lines[:-1]] + lines[-1:]
    parts += [line for line in doc["skills_post"]]
    parts += ["", EXPERIENCE_HEAD, ""]

    for job in doc["jobs"]:
        parts.append(job["header"])
        parts.append("")
        for project in job["projects"]:
            if not project["bullets"]:
                continue
            first, *rest = project["bullets"]
            parts.append(f'- {shape(lead_in(project) + first["text"])}')
            parts += [f'- {shape(b["text"])}' for b in rest]
            parts.append("")
        if job["bullets"]:
            parts += [f'- {shape(b["text"])}' for b in job["bullets"]]
            parts.append("")

    return "\n".join(parts).rstrip("\n") + "\n" + doc["tail"].rstrip("\n") + "\n"


def load(path):
    return parse(Path(path).read_text(encoding="utf-8"))


def write(path, text):
    Path(path).write_text(text, encoding="utf-8")
