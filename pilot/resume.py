import re
from pathlib import Path

SUMMARY_HEAD = '#section("Professional Summary")'
SKILLS_HEAD = '#section("Technical Skills")'
EXPERIENCE_HEAD = '#section("Work Experience")'
SECTION_RE = re.compile(r'^#section\("(.+?)"\)', re.M)
SKILL_RE = re.compile(r"^\*(.+?):\*\s*(.*?)\s*\\?$")
JOB_RE = re.compile(r'^#job\("(.+?)"')
PROJ_RE = re.compile(r'^#proj\("(.+?)"\)')
BULLET_RE = re.compile(r"^-\s+(.*)$")


def _split(text, head):
    index = text.index(head)
    return text[:index], text[index + len(head):]


def parse(text):
    if SUMMARY_HEAD not in text or EXPERIENCE_HEAD not in text:
        raise ValueError("resume is missing the Professional Summary or Work Experience section")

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
        elif PROJ_RE.match(stripped):
            jobs[-1]["projects"].append({"header": stripped,
                                         "name": PROJ_RE.match(stripped).group(1),
                                         "bullets": []})
        elif BULLET_RE.match(stripped):
            text = BULLET_RE.match(stripped).group(1)
            target = jobs[-1]["projects"][-1] if jobs[-1]["projects"] else jobs[-1]
            target["bullets"].append(text)
    return jobs


def _number(doc):
    bullet_id = 0
    project_id = 0
    for job in doc["jobs"]:
        job["bullets"] = [{"id": (bullet_id := bullet_id + 1), "text": t}
                          for t in job["bullets"]]
        for project in job["projects"]:
            project["id"] = (project_id := project_id + 1)
            project["bullets"] = [{"id": (bullet_id := bullet_id + 1), "text": t}
                                  for t in project["bullets"]]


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

    def render_bullets(items):
        kept = [b for b in items if b["id"] not in drop]
        kept = _ordered(kept, bullet_order, lambda b: b["id"])
        return [{"id": b["id"], "text": rewrites.get(b["id"], b["text"])} for b in kept]

    out = {**doc, "jobs": []}
    for job in doc["jobs"]:
        ordered = _ordered(job["projects"], project_order, lambda p: p["id"])
        kept = [{**p, "bullets": render_bullets(p["bullets"])} for p in ordered]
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


def render(doc):
    parts = [doc["preamble"].rstrip("\n"), "", SUMMARY_HEAD, doc["summary"], "",
             SKILLS_HEAD]
    parts += [line for line in doc["skills_pre"]]
    lines = [f'*{g["label"]}:* {", ".join(g["items"])}' for g in doc["skills"]]
    parts += [line + " \\" for line in lines[:-1]] + lines[-1:]
    parts += [line for line in doc["skills_post"]]
    parts += ["", EXPERIENCE_HEAD, ""]

    for job in doc["jobs"]:
        parts.append(job["header"])
        parts.append("")
        parts += [f'- {b["text"]}' for b in job["bullets"]]
        if job["bullets"]:
            parts.append("")
        for project in job["projects"]:
            parts.append(project["header"])
            parts += [f'- {b["text"]}' for b in project["bullets"]]
            parts.append("")

    return "\n".join(parts).rstrip("\n") + "\n" + doc["tail"].rstrip("\n") + "\n"


def load(path):
    return parse(Path(path).read_text(encoding="utf-8"))


def write(path, text):
    Path(path).write_text(text, encoding="utf-8")
