"""Written answers to required free-text application questions.

Only for questions that genuinely need prose ("Why do you want to join X?") or
a number derived from the resume ("years of experience with Kafka"), and only
when policy.write_free_text is on. The model sees the resume and the job and
must answer from the resume alone; the answer then passes the same
anti-fabrication checks as resume tailoring - no technology, proper noun or
number that the resume does not contain - and loses any em dash. A failed check
or a refusal means no answer, which parks the application: blank-and-parked is
always cheaper than an invented claim under the candidate's name.
"""
import re

from . import resume, scorer, tailor

SYSTEM = """You answer job application questions on behalf of one candidate, in their voice
(first person), using ONLY facts stated in their resume below. The answer is submitted to a
real employer under their real name.

Rules:
- Never invent an employer, title, date, number, metric, technology, certification or
  responsibility. If the resume does not support an answer, reply exactly CANNOT_ANSWER.
- Plain sentences. No em dashes, no bullet points, no headings, no greetings or sign-offs.
- Two to four sentences unless a shorter limit is given. Specific beats enthusiastic:
  connect one or two concrete things from their resume to what the role describes.
- For a "how many years of experience with X" question, reply with ONLY a whole number:
  the years spanned by the dated roles in the resume whose text explicitly mentions X.
  If no role mentions X, reply CANNOT_ANSWER.

THE RESUME
"""

YEARS_Q = re.compile(r"\b(years?|yrs)\b", re.I)
MONTHS = {"Jan": "January", "Feb": "February", "Mar": "March", "Apr": "April", "Jun": "June",
          "Jul": "July", "Aug": "August", "Sep": "September", "Oct": "October", "Nov": "November",
          "Dec": "December"}


def _resume_text(doc):
    lines = [doc["summary"]]
    for group in doc["skills"]:
        lines.append(f'{group["label"]}: {", ".join(group["items"])}')
    for job in doc["jobs"]:
        lines.append(job["header"])
        lines += [f'- {b["text"]}' for b in resume.bullets({"jobs": [job]})]
    lines.append(doc.get("tail", ""))
    return tailor.plain("\n".join(lines))


def check(answer, question, doc, job):
    """None when the answer is safe to send, else the reason it is not. Pure."""
    if not answer or answer.strip() == "CANNOT_ANSWER":
        return "model could not answer from the resume"
    corpus = tailor.corpus_of(doc)
    # The question's own words ("What excites you about Fam?") and the month a
    # resume abbreviates ("Jul 2019" -> "July") are not inventions.
    months = [full for abbr, full in MONTHS.items() if re.search(rf"\b{abbr}\b", corpus)]
    corpus += f' {job.get("company", "")} {job.get("title", "")} {question} {" ".join(months)}'
    if YEARS_Q.search(question) and re.fullmatch(r"\s*\d{1,2}\s*", answer):
        # Never more years with one skill than the whole dated career spans.
        years = [int(y) for y in re.findall(r"\b((?:19|20)\d{2})\b",
                                            " ".join(j["header"] for j in doc["jobs"]))]
        career = (max(years) - min(years) + 1) if years else 0
        return None if 0 < int(answer) <= career else f"{answer} years exceeds the dated career"
    invented = tailor.unknown_terms(answer, corpus)
    if invented:
        return f"names things the resume does not: {', '.join(invented[:5])}"
    known = set(tailor.numbers(tailor.corpus_of(doc)))
    unknown = [n for n in tailor.numbers(answer) if n not in known]
    if unknown:
        return f"numbers the resume does not contain: {', '.join(unknown[:5])}"
    return None


def write_one(client, model, question, job, doc, maxlength=None):
    limit = maxlength or 900
    prompt = (f'ROLE: {job.get("title")} at {job.get("company")}\n'
              f'JOB DESCRIPTION:\n{(job.get("jd_text") or "")[:6000]}\n\n'
              f"QUESTION: {question}\nLIMIT: {limit} characters")
    response = scorer.create_message(
        client, model=model, max_tokens=500,
        system=[{"type": "text", "text": SYSTEM + _resume_text(doc),
                 "cache_control": {"type": "ephemeral"}}],
        messages=[{"role": "user", "content": prompt}],
        output_config={"effort": "low"})
    answer = tailor.scrub(scorer.response_text(response) or "").strip()
    if len(answer) > limit:
        cut = answer[:limit]
        answer = cut[:cut.rfind(".") + 1] or cut
    return answer


def writer(doc_path=None, log=print):
    """A write(entries, job) -> {key: text} hook for apply.fill_form, or None
    when no model is configured."""
    from .cli import resume_source
    try:
        client, model = scorer.build_client()
    except Exception as error:
        log(f"    answers: no model available ({error}); written questions will park")
        return None
    doc = resume.load(doc_path or resume_source())

    def write(entries, job):
        out = {}
        for entry in entries:
            try:
                answer = write_one(client, model, entry["label"], job, doc, entry.get("maxlength"))
            except Exception as error:
                log(f"    answers: {type(error).__name__}: {str(error)[:140]}")
                return out
            problem = check(answer, entry["label"], doc, job)
            if problem:
                log(f'    answers: discarded for "{entry["label"][:50]}": {problem}')
                continue
            out[entry["key"]] = answer
        return out

    return write
