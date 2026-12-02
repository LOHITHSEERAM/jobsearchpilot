"""Ashby hosted application form (jobs.ashbyhq.com/{org}/{id}/application).

Seen on a live board on 2026-11-27: rendered client-side from GraphQL queries
(the dry-run guard lets queries through and blocks mutations); system fields
have ids `_systemfield_name|email|resume|location`, custom ones UUIDs; labels
are `label[for=id]`. Booleans render as a Yes/No BUTTON pair, not inputs. There
are two file inputs: an unlabelled "autofill from resume" one, which would
overwrite typed answers, and `_systemfield_resume`, the real attachment - only
the latter is used. Invisible reCAPTCHA Enterprise runs on submit, and boards
can set strict spam protection and per-candidate application limits.
"""
import re
import time

from . import common

URL_RE = re.compile(r"jobs\.ashbyhq\.com/([^/?#]+)/([0-9a-f-]{36})")
TEXT_KINDS = {"text", "textarea", "number", "email", "tel", "url", "date"}

BOOLEANS_JS = r"""
() => {
  const out = [];
  for (const entry of document.querySelectorAll('[class*="fieldEntry"]')) {
    if (entry.querySelector('input:not([type=hidden]):not([type=file]), textarea, select')) continue;
    const buttons = [...entry.querySelectorAll('button')].map(b => b.innerText.trim());
    if (!(buttons.includes('Yes') && buttons.includes('No'))) continue;
    const label = entry.querySelector('label, [class*="question"], [class*="title"]');
    const text = (label ? label.innerText : entry.innerText.split('\n')[0]).replace(/\s+/g, ' ').trim();
    const key = (label && label.getAttribute('for')) || 'yesno:' + text.slice(0, 60);
    out.push({key, label: text.replace(/[*✱]\s*$/, ''), kind: 'button_group', options: ['Yes', 'No'],
              required: /[*✱]\s*$/.test(text) || !!entry.querySelector('[class*="required"], [class*="Required"]')});
  }
  return out;
}
"""
CLICK_BOOLEAN_JS = r"""
([key, label, wanted]) => {
  for (const entry of document.querySelectorAll('[class*="fieldEntry"]')) {
    const l = entry.querySelector('label, [class*="question"], [class*="title"]');
    const text = (l ? l.innerText : entry.innerText.split('\n')[0]).replace(/\s+/g, ' ').trim().replace(/[*✱]\s*$/, '');
    const forKey = l && l.getAttribute('for');
    if (forKey !== key && text !== label) continue;
    const button = [...entry.querySelectorAll('button')].find(b => b.innerText.trim() === wanted);
    if (button) { button.click(); return true; }
  }
  return false;
}
"""
BOOLEAN_VALUE_JS = r"""
([key, label]) => {
  for (const entry of document.querySelectorAll('[class*="fieldEntry"]')) {
    const l = entry.querySelector('label, [class*="question"], [class*="title"]');
    const text = (l ? l.innerText : entry.innerText.split('\n')[0]).replace(/\s+/g, ' ').trim().replace(/[*✱]\s*$/, '');
    if ((l && l.getAttribute('for')) !== key && text !== label) continue;
    const on = [...entry.querySelectorAll('button')].find(b =>
      b.getAttribute('aria-pressed') === 'true' || /active|selected|checked/i.test(b.className));
    return on ? on.innerText.trim() : '';
  }
  return null;
}
"""


class FillError(RuntimeError):
    pass


class Ashby:
    name = "ashby"
    blocks_uploads_in_dry_run = True

    def __init__(self, org, posting_id):
        self.org, self.posting_id = org, posting_id

    @classmethod
    def for_job(cls, job, companies):
        match = URL_RE.search(job.get("url") or "")
        return cls(match.group(1), match.group(2)) if match else None

    def apply_url(self):
        return f"https://jobs.ashbyhq.com/{self.org}/{self.posting_id}/application"

    def fields(self, page, schema=None):
        page.wait_for_selector("#_systemfield_email", timeout=25000)
        page.wait_for_timeout(800)
        fields = []
        for raw in common.extract(page):
            key = raw.get("key")
            if not key:
                continue
            if raw["kind"] == "file" and key != "_systemfield_resume" and not raw["label"]:
                continue  # the "autofill from resume" input: it overwrites typed answers
            field = {"key": key, "label": raw["label"], "kind": raw["kind"], "required": raw["required"],
                     "options": raw.get("options") or [], "maxlength": raw.get("maxlength"),
                     "by": raw.get("by", "id")}
            if key == "_systemfield_resume":
                field.update(kind="file", hint="resume")
            elif key == "_systemfield_name":
                field["hint"] = "full_name"
            elif key == "_systemfield_email":
                field["hint"] = "email"
            elif key == "_systemfield_location":
                field.update(kind="location", hint="location", options=[])
            fields.append(field)
        fields += page.evaluate(BOOLEANS_JS)
        return fields

    def _locator(self, page, field):
        if field.get("by") == "name":
            return page.locator(f'[name="{field["key"]}"]').first
        return page.locator(common.css_id(field["key"])).first

    def fill(self, page, entry, field):
        kind, value = field["kind"], entry["value"]
        if kind == "button_group":
            if not page.evaluate(CLICK_BOOLEAN_JS, [field["key"], field["label"], str(value)]):
                raise FillError(f"no {value!r} button")
            return
        target = self._locator(page, field)
        if kind == "file":
            target.set_input_files(value)
            page.wait_for_timeout(1500)
            return
        if kind in ("location", "combobox"):
            target.click()
            target.fill("")
            target.press_sequentially(entry.get("query") or str(value), delay=40)
            page.wait_for_timeout(1800)
            options = page.locator('[role="option"]')
            patterns = entry.get("pick") or [rf"^{re.escape(str(value).lower())}$"]
            for i in range(options.count()):
                text = options.nth(i).inner_text().strip()
                if any(re.search(p, text.lower()) for p in patterns):
                    options.nth(i).click()
                    entry["value"] = text
                    return
            page.keyboard.press("Escape")
            raise FillError("no matching suggestion")
        if kind in TEXT_KINDS:
            target.fill(str(value))
            return
        if kind in ("radio", "checkbox"):
            from .lever import CHOOSE_JS
            for option in value if isinstance(value, list) else [value]:
                if not page.evaluate(CHOOSE_JS, [field["key"], option]):
                    raise FillError(f"no option {option!r}")
            return
        if kind == "select":
            target.select_option(label=str(value))
            return
        raise FillError(f"cannot fill kind {kind}")

    def read_back(self, page, entry, field):
        kind = field["kind"]
        if kind == "file":
            return None
        if kind == "button_group":
            return page.evaluate(BOOLEAN_VALUE_JS, [field["key"], field["label"]])
        if kind in ("radio", "checkbox"):
            from .lever import CHECKED_JS
            return page.evaluate(CHECKED_JS, field["key"])
        return self._locator(page, field).input_value()

    def matches(self, entry, field, got):
        value = entry["value"]
        if field["kind"] in ("location", "combobox") and entry.get("pick"):
            return bool(got) and any(re.search(p, str(got).lower()) for p in entry["pick"])
        if isinstance(value, list) or isinstance(got, list):
            values = value if isinstance(value, list) else [value]
            got = got if isinstance(got, list) else [got]
            return all(any(common.same(v, g) for g in got) for v in values)
        return common.same(value, got)

    def attachment_shown(self, page, filename):
        return filename.lower() in common.body_text(page).lower()

    def submit(self, page):
        page.locator("button", has_text=re.compile(r"^\s*submit application\s*$", re.I)).first.click()

    def wait_outcome(self, page, before_text="", timeout_s=40):
        deadline, state = time.time() + timeout_s, "unknown"
        while time.time() < deadline:
            page.wait_for_timeout(1500)
            text = common.body_text(page)
            fresh = text if not before_text else text.replace(before_text, "")
            state = common.classify_outcome(page.url, fresh, common.captcha_visible(page))
            if state in ("confirmed", "code_required", "captcha", "rejected_as_spam"):
                return state
        return state

    def enter_code(self, page, code):
        raise FillError("Ashby has no emailed-code step")
