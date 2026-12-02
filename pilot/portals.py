"""Applying on job portals (Naukri, Instahyre) in the pilot's logged-in Chrome.

An application on a portal is one click on the portal's own button: the employer
gets the resume and profile already stored on the portal, so there is no form to
plan and no file to upload. What can go wrong is different from an ATS form:

  logged out      the session expired: stop that portal for this run and ask for
                  `uv run pilot login`
  applied before  he applied by hand: recorded, never clicked again
  not interested  he dismissed it on Instahyre: never applied to
  company site    the button leaves the portal: not ours to fill, parked
  questions       a recruiter questionnaire opened instead of a confirmation:
                  parked as not sent, never answered by guessing

The rules of apply.py hold here too: the attempt is recorded BEFORE the click,
a click is never repeated unless the outcome proves nothing was sent, and
anything other than a visible confirmation stops the batch.

Automating these portals is against their terms; Sai accepted that on 2026-11-27
for Naukri and Instahyre only (never LinkedIn). Keep it slow: one application
every PACE seconds, at most policy.portal_daily_limit per portal per day.
"""
import random
import re
import time

from . import db, decisions, forms, notify

# Instahyre is off (Sai, 2026-12-02: "leave instahyre. its not working"): its
# jobs go on his apply-yourself list. The adapter stays for when it is fixed.
PORTALS = ("naukri",)
PACE = (20, 60)                  # seconds between two live portal applications
DEFAULT_DAILY_LIMIT = 15

# The label each visible apply-ish control is showing. Naukri's button stacks
# three layers ("Quick apply", a spinner, "Applied") and slides one into view, so
# for a layered button only the layer sitting at the button's top counts.
LABELS_JS = """() => {
  const out = [];
  for (const el of document.querySelectorAll('button, a')) {
    if (!el.offsetParent) continue;
    const text = (el.innerText || '').trim();
    if (!/appl|interested|company site|log ?in|register|sign ?up/i.test(text)) continue;
    const layers = [...el.querySelectorAll('span.absolute')];
    let label = text;
    if (layers.length) {
      const top = el.getBoundingClientRect().top;
      const shown = layers.find(l => Math.abs(l.getBoundingClientRect().top - top) < 4
                                     && (l.innerText || '').trim());
      label = shown ? shown.innerText : '';
    }
    out.push(label.trim().split('\\n')[0].trim());
  }
  return out;
}"""
SIGNED_IN_JS = """() => [...document.querySelectorAll('a, button')]
  .some(e => /^sign ?out$|^log ?out$/i.test((e.innerText || '').trim()))"""
DIALOG_JS = """() => {
  const boxes = [...document.querySelectorAll('[role=dialog], .modal, [class*=chatbot], [class*=Drawer], [class*=drawer]')]
    .filter(e => e.offsetParent !== null && e.getBoundingClientRect().height > 40);
  return boxes.map(e => (e.innerText || '').trim().slice(0, 400));
}"""
CLOSED_RE = re.compile(r"no longer (available|accepting)|job (has )?(expired|been closed)|"
                       r"(position|job) (is )?(closed|filled)|not accepting applications", re.I)


def portal_state(labels, url="", signed_in=None, body=""):
    """Where the posting stands for him: applied | open | external | login | closed | unknown."""
    shown = [label.lower() for label in labels if label]
    if "nlogin" in url or re.search(r"/login/?(\?|$)", url):
        return "login"
    if any(re.match(r"^(applied|application sent|already applied)\W*$", s) for s in shown):
        return "applied"
    if CLOSED_RE.search(body or ""):
        return "closed"
    if any("company site" in s for s in shown):
        return "external"
    if any(re.search(r"log ?in to apply|register to apply|sign ?up to apply", s) for s in shown):
        return "login"
    if any(re.match(r"^(quick apply|apply now|apply|easy apply|i('| a)m interested)$", s) for s in shown):
        return "login" if signed_in is False else "open"
    return "unknown"


def dialog_kind(texts):
    """What a dialog that opened after the click is: questions | other | none."""
    texts = [t for t in texts if t]
    if not texts:
        return "none"
    joined = " ".join(texts).lower()
    if re.search(r"question|answer|years of experience|notice period|current ctc|expected ctc|"
                 r"type (your|a) (message|answer)|chatbot", joined):
        return "questions"
    return "other"


class Portal:
    name = ""
    label = ""
    signed_in_check = False      # Instahyre shows "Sign out" when logged in

    def __init__(self, job):
        self.job = job

    def apply_url(self):
        return self.job["url"]

    def read(self, page):
        labels = page.evaluate(LABELS_JS)
        signed_in = page.evaluate(SIGNED_IN_JS) if self.signed_in_check else None
        body = page.evaluate("() => (document.body && document.body.innerText || '').slice(0, 4000)")
        return portal_state(labels, page.url, signed_in, body), labels

    def wait_state(self, page, timeout_s=20):
        deadline, state, labels = time.time() + timeout_s, "unknown", []
        while time.time() < deadline:
            page.wait_for_timeout(1000)
            state, labels = self.read(page)
            if state != "unknown":
                break
        return state, labels

    def click_apply(self, page):
        pattern = re.compile(r"^\s*(quick apply|apply now|apply|i('| a)m interested)\s*$", re.I)
        for control in page.locator("button, a").all():
            try:
                if control.is_visible() and pattern.match(control.inner_text().split("\n")[0]):
                    control.click()
                    return True
            except Exception:
                continue
        return False

    def wait_outcome(self, page, before=(), timeout_s=25):
        """confirmed | questions | unknown. `before`: dialog texts already open
        before the click (a help widget is not a questionnaire)."""
        deadline = time.time() + timeout_s
        while time.time() < deadline:
            page.wait_for_timeout(1500)
            state, _ = self.read(page)
            if state == "applied":
                return "confirmed"
            fresh = [text for text in page.evaluate(DIALOG_JS) if text not in before]
            if dialog_kind(fresh) == "questions":
                return "questions"
        return "unknown"


# Naukri's recruiter chatbot (the classic one, also inside the TopTier UI): one
# bot message per question, answered in a contenteditable box or by radio /
# checkbox / chip options, sent with "Save". Naukri applies only after the last
# answer ("Kindly answer all the recruiter's questions to successfully apply").
CHAT_JS = """() => {
  const drawer = document.querySelector('.chatbot_DrawerContentWrapper');
  if (!drawer || !drawer.offsetParent) return null;
  const bots = [...drawer.querySelectorAll('li.botItem')].map(li => (li.innerText || '').trim())
                 .filter(Boolean);
  const labelOf = i => {
    const l = (i.labels && i.labels[0]) || (i.id && drawer.querySelector('label[for="' + CSS.escape(i.id) + '"]'));
    return ((l && l.innerText) || i.value || '').trim();
  };
  const shown = i => i.offsetParent !== null || !!(i.labels && i.labels[0] && i.labels[0].offsetParent);
  const radios = [...drawer.querySelectorAll('input[type=radio]')].filter(shown).map(labelOf);
  const checks = [...drawer.querySelectorAll('input[type=checkbox]')].filter(shown).map(labelOf);
  const chips = [...drawer.querySelectorAll('.chatbot_Chip, .chipItem')]
                  .filter(e => e.offsetParent && !e.querySelector('img') && !e.closest('li'))
                  .map(e => (e.innerText || '').trim()).filter(Boolean);
  const box = drawer.querySelector('[contenteditable=true]');
  return {bots, radios, checks, chips, text: !!(box && box.offsetParent)};
}"""
GREETING_RE = re.compile(r"thank you for showing interest|kindly answer all", re.I)
SUCCESS_RE = re.compile(r"successfully applied|applied successfully|application (has been )?"
                        r"(sent|submitted)", re.I)
MAX_QUESTIONS = 15


def chat_field(question, chat, number):
    """The planner's view of one chatbot question."""
    options = chat.get("radios") or chat.get("checks") or chat.get("chips") or []
    kind = "checkbox" if chat.get("checks") else ("radio" if options else "text")
    return {"key": f"chat{number}", "label": question, "kind": kind, "options": options,
            "required": True}


def current_question(bots, answered=-1):
    """(index, text) of the newest bot question past index `answered` (-1: none
    answered yet), or None. A resumed questionnaire starts with a question, not
    the greeting, so index 0 can be the first question."""
    for index in range(len(bots) - 1, answered, -1):
        if not GREETING_RE.search(bots[index]):
            return index, bots[index]
    return None


class Naukri(Portal):
    name = "naukri"
    label = "Naukri"

    def wait_outcome(self, page, before=(), timeout_s=25):
        deadline = time.time() + timeout_s
        while time.time() < deadline:
            page.wait_for_timeout(1500)
            try:
                state, _ = self.read(page)
                chat = page.evaluate(CHAT_JS)
            except Exception:
                continue            # the page is navigating
            if state == "applied":
                return "confirmed"
            if chat is not None:
                return "questions"
            if page.url.split("?")[0] != self.apply_url().split("?")[0]:
                break               # moved on to its "Similar opportunities" page
        return self._reopened(page)

    def _reopened(self, page):
        """Naukri can answer a successful click with a "Similar opportunities"
        page and no confirmation (Motorola Solutions, 2026-12-01). Opening the
        posting again is a plain read, and its button saying "Applied" is the
        confirmation. Anything else stays unknown: never a second click."""
        try:
            page.goto(self.apply_url(), wait_until="domcontentloaded", timeout=45000)
            state, _ = self.wait_state(page)
        except Exception:
            return "unknown"
        return "confirmed" if state == "applied" else "unknown"

    def _wait_for_turn(self, page, answered, timeout_s=20):
        """("question", chat, (index, text)) | ("applied", None, None) | ("gone"|"stuck", chat, None)."""
        deadline, chat = time.time() + timeout_s, None
        while time.time() < deadline:
            page.wait_for_timeout(1000)
            state, _ = self.read(page)
            if state == "applied":
                return "applied", None, None
            chat = page.evaluate(CHAT_JS)
            if chat is None:
                return "gone", None, None
            if chat["bots"] and SUCCESS_RE.search(chat["bots"][-1]):
                return "applied", chat, None
            asked = current_question(chat["bots"], answered)
            if asked and (chat["text"] or chat["radios"] or chat["checks"] or chat["chips"]):
                page.wait_for_timeout(800)          # let the options finish rendering
                return "question", page.evaluate(CHAT_JS) or chat, asked
        return "stuck", chat, None

    def _put(self, page, field, value):
        drawer = page.locator(".chatbot_DrawerContentWrapper")
        if field["options"]:
            for want in (value if isinstance(value, list) else [value]):
                exact = re.compile(rf"^\s*{re.escape(str(want))}\s*$")
                target = drawer.locator("label, .chatbot_Chip, .chipItem").filter(has_text=exact)
                if target.count() == 0:
                    return False
                target.first.click()
        else:
            box = drawer.locator("[contenteditable=true]").first
            box.click()
            page.keyboard.type(str(value), delay=40)
        for _ in range(15):
            if drawer.locator(".send:not(.disabled) .sendMsg").count():
                drawer.locator(".sendMsg").first.click()
                return True
            page.wait_for_timeout(300)
        # A chip can send itself; anything else that leaves Save disabled failed.
        return bool(field["options"])

    def answer_questions(self, page, facts, job, write=None, log=print):
        """Answer the recruiter's chatbot from applicant.yaml, one question at a
        time, with the same planner as ATS forms. The first question with no fact
        behind it ends the attempt unanswered - nothing is sent then, because
        Naukri applies only after the last answer.
        Returns (status, plan, reason): confirmed | questions | unknown."""
        plan = {"fills": [], "skipped": [], "blocked": [], "write": []}
        answered = -1
        for number in range(1, MAX_QUESTIONS + 1):
            turn, chat, asked = self._wait_for_turn(page, answered)
            if turn == "applied":
                return "confirmed", plan, None
            if turn != "question":
                why = ("the questions closed without a confirmation" if turn == "gone" else
                       "the chatbot stopped asking without confirming")
                return "unknown" if plan["fills"] else "questions", plan, why
            index, question = asked
            field = chat_field(question, chat, number)
            result = forms.plan([field], facts, job)
            if result["write"] and write:
                written = write(result["write"], job)
                if written:
                    result = forms.plan([field], facts, job, written=written)
            if not result["fills"]:
                why = (result["blocked"] or result["write"] or [{"reason": "no answer"}])[0]
                plan["blocked"].append({"label": question, "reason": why.get("reason", "")})
                return "questions", plan, f'Naukri asks "{question[:140]}" and there is no ' \
                                          f'answer on file ({why.get("reason", "")[:80]})'
            entry = result["fills"][0]
            log(f'    Q: {question[:90]}  ->  {str(entry["value"])[:60]}')
            if not self._put(page, field, entry["value"]):
                plan["blocked"].append({"label": question, "reason": "could not enter the answer"})
                return "questions", plan, f'could not enter the answer to "{question[:140]}"'
            plan["fills"].append({**entry, "options": field["options"]})
            answered = index
        return "questions", plan, f"more than {MAX_QUESTIONS} questions; stopped"


class Instahyre(Portal):
    name = "instahyre"
    label = "Instahyre"
    signed_in_check = True
    DECLINED_URL = ("/api/v1/candidate_opportunities/candidate_matching?interest_facet=2"
                    "&limit=200&offset=0")

    def declined(self, page, memo):
        """Job ids he marked "Not interested" on Instahyre (read once per run)."""
        if "instahyre_declined" not in memo:
            body = page.evaluate("""async (url) => {
                const r = await fetch(url, {credentials: 'include'});
                return r.ok ? await r.json() : null; }""", self.DECLINED_URL)
            ids = {str((o.get("job") or {}).get("id")) for o in (body or {}).get("objects") or []}
            memo["instahyre_declined"] = ids if body is not None else None
        ids = memo["instahyre_declined"]
        return None if ids is None else str(self.job.get("source_id")) in ids


ADAPTERS = {"naukri": Naukri, "instahyre": Instahyre}


def for_job(job):
    cls = ADAPTERS.get(job.get("source"))
    return cls(job) if cls else None


def applied_today(conn, portal):
    from .apply import NOT_SENT as unsent
    marks = ",".join("?" * len(unsent))
    return conn.execute(
        "SELECT COUNT(*) FROM applications a JOIN jobs j ON j.id = a.job_id"
        " WHERE j.source = ? AND a.mode = 'live' AND a.clicked_submit = 1"
        f" AND a.status NOT IN ({marks}) AND substr(a.created_at, 1, 10) = ?",
        (portal, *unsent, db.today().isoformat())).fetchone()[0]


def daily_limit(policy, portal):
    limits = policy.get("portal_daily_limit")
    if isinstance(limits, dict):
        return int(limits.get(portal, DEFAULT_DAILY_LIMIT))
    return int(limits) if limits is not None else DEFAULT_DAILY_LIMIT


def pace(log=print):
    wait = random.uniform(*PACE)
    log(f"    (pausing {wait:.0f}s between portal applications)")
    time.sleep(wait)


def _services_employer(job, responses):
    """Naukri's own page says the employer is a services or staffing firm (for jobs
    stored before the source recorded the industry). The reason, or None."""
    from . import filter as rules
    from .sources import naukri
    for response in responses:
        try:
            detail = naukri.parse_detail(response.json())
        except Exception:
            continue
        if detail is None:
            continue
        lines = "\n".join(naukri.company_lines({}, detail))
        if not rules.company_ok(job.get("company"), lines):
            return f"a services, consulting or staffing employer ({lines.replace(chr(10), '; ')})"
    return None


def attempt(context, conn, job, adapter, mode, memo, facts=None, write=None, log=print):
    from .apply import OUT, _save
    workdir = OUT / str(job["id"])
    workdir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    record = {"job_id": job["id"], "mode": mode, "status": "opening",
              "apply_url": adapter.apply_url(),
              "resume_path": f"(the resume on your {adapter.label} profile)"}
    page = context.new_page()

    def shot(tag):
        path = workdir / f"{stamp}-{mode}-{tag}.png"
        page.screenshot(path=str(path), full_page=False)
        record["screenshot"] = str(path)

    details = []
    if isinstance(adapter, Naukri):
        page.on("response", lambda r: details.append(r) if "/jobapi/v4/job/" in r.url else None)
    try:
        page.goto(record["apply_url"], wait_until="domcontentloaded", timeout=45000)
        state, labels = adapter.wait_state(page)
        shot("page")
        services = _services_employer(job, details)
        if services and state == "open":
            record.update(status="skipped", reason=services)
            decisions.set_status(conn, job["id"], "skipped", note=services)
            _save(conn, record)
            return record
        from .ats import common
        if common.captcha_visible(page) or "access denied" in page.title().lower():
            state = "challenged"
        if state == "open" and isinstance(adapter, Instahyre):
            declined = adapter.declined(page, memo)
            if declined:
                state = "declined"
            elif declined is None:
                state, labels = "unknown", ["could not read your 'Not interested' list"]
        if state != "open":
            status, reason = {
                "login": ("login_required", f"{adapter.label} has logged the pilot out: "
                          "run `uv run pilot login`"),
                "challenged": ("captcha", f"{adapter.label} showed a captcha or refused the "
                               "browser; stopped for this run (never solved)"),
                "applied": ("already_applied", f"you applied to this earlier on {adapter.label}"),
                "declined": ("skipped", f"you marked it 'Not interested' on {adapter.label}"),
                "closed": ("closed", "the employer has closed this posting"),
                "external": ("parked", f"{adapter.label} sends this one to the company's own site"),
            }.get(state, ("parked", f"could not find {adapter.label}'s Apply button "
                                    f"(saw: {', '.join(labels)[:120] or 'nothing'})"))
            record.update(status=status, reason=reason)
            if state == "applied":
                decisions.set_status(conn, job["id"], "applied",
                                     note=f"applied earlier on {adapter.label}")
            elif state == "declined":
                decisions.set_status(conn, job["id"], "skipped",
                                     note=f"Not interested on {adapter.label}")
            _save(conn, record)
            return record
        if mode != "live":
            record.update(status="ready")
            _save(conn, record)
            return record

        # ---- live: recorded first, never retried unless provably unsent -------
        before = set(page.evaluate(DIALOG_JS))
        record.update(status="submitting", clicked_submit=1)
        _save(conn, record)
        if not adapter.click_apply(page):
            record.update(status="parked", clicked_submit=0,
                          reason=f"{adapter.label}'s Apply button could not be clicked")
            _save(conn, record)
            return record
        outcome = adapter.wait_outcome(page, before)
        if outcome == "questions" and hasattr(adapter, "answer_questions") and facts:
            outcome, plan, why = adapter.answer_questions(page, facts, job, write=write, log=log)
            record["plan"] = plan
            if why:
                record["reason"] = why
        record["status"] = outcome
        shot(outcome)
        if outcome == "confirmed":
            decisions.set_status(conn, job["id"], "applied",
                                 note=f"auto-applied {db.today().isoformat()} via {adapter.name}")
        else:
            record["reason"] = record.get("reason") or {
                "questions": f"{adapter.label} opened the recruiter's questions instead of applying "
                             "(not sent)",
            }.get(outcome, f"no confirmation from {adapter.label} after the click")
            notify.send("JobSearchPilot: needs you", f'{job["company"]}: {record["reason"]}')
        _save(conn, record)
        return record
    except Exception as error:
        record["status"] = "unknown" if record.get("clicked_submit") else "failed"
        record["reason"] = f"{type(error).__name__}: {str(error).splitlines()[0][:200]}"
        _save(conn, record)
        return record
    finally:
        try:
            page.close()
        except Exception:
            pass
