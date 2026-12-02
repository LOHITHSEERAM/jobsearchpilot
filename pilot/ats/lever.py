"""Lever hosted application form (jobs.lever.co/{site}/{id}/apply).

Seen on live boards on 2026-11-27: server-rendered HTML; inputs identified by
`name` (name, email, phone, org, location, urls[LinkedIn], resume,
cards[<uuid>][fieldN], surveysResponses[...], consent[...]); question text in
the enclosing `.application-question .application-label`; required marked ✱.
Location is a typeahead. hCaptcha and Cloudflare bot checks run on submit: a
visible challenge is reported, never solved.
"""
import re
import time

from . import common

URL_RE = re.compile(r"jobs\.(eu\.)?lever\.co/([^/?#]+)/([0-9a-f-]{36})")
TEXT_KINDS = {"text", "textarea", "number", "email", "tel", "url", "date"}

CHOOSE_JS = r"""
([name, wanted]) => {
  const norm = t => (t || '').replace(/\s+/g, ' ').trim().toLowerCase();
  for (const el of document.querySelectorAll(`input[name="${CSS.escape(name)}"]`)) {
    const label = el.closest('label') || document.querySelector(`label[for="${CSS.escape(el.id || '-')}"]`);
    const text = norm(label ? label.innerText : el.value);
    if (text === norm(wanted)) { if (!el.checked) el.click(); return true; }
  }
  return false;
}
"""
CHECKED_JS = r"""
(name) => [...document.querySelectorAll(`input[name="${CSS.escape(name)}"], input[id="${CSS.escape(name)}"]`)]
  .filter(e => e.checked)
  .map(e => ((e.closest('label') || (e.id && document.querySelector(`label[for="${CSS.escape(e.id)}"]`)) || {}).innerText
             || e.value || '').replace(/\s+/g, ' ').trim())
"""


class FillError(RuntimeError):
    pass


class Lever:
    name = "lever"
    blocks_uploads_in_dry_run = True

    def __init__(self, site, posting_id, eu=False):
        self.site, self.posting_id, self.eu = site, posting_id, eu

    @classmethod
    def for_job(cls, job, companies):
        match = URL_RE.search(job.get("url") or "")
        return cls(match.group(2), match.group(3), bool(match.group(1))) if match else None

    def apply_url(self):
        host = "jobs.eu.lever.co" if self.eu else "jobs.lever.co"
        return f"https://{host}/{self.site}/{self.posting_id}/apply"

    def fields(self, page, schema=None):
        page.wait_for_selector('input[name="email"]', timeout=20000)
        fields = []
        for raw in common.extract(page, "form"):
            key = raw.get("name") or raw.get("key")
            if not key or key in ("selectedLocation",) or raw["label"].lower() == "custom":
                continue
            field = {"key": key, "label": raw["label"], "kind": raw["kind"],
                     "required": raw["required"], "options": raw.get("options") or [],
                     "maxlength": raw.get("maxlength")}
            if key == "resume":
                field.update(kind="file", hint="resume")
            elif key == "location":
                field.update(kind="location", hint="location", options=[])
            elif key == "name":
                field["hint"] = "full_name"
            elif key == "org":
                field["hint"] = "current_company"
            elif key.startswith("surveysResponses"):
                field["section"] = "demographic"
            elif key == "pronouns":
                field["hint"] = "pronouns"
            fields.append(field)
        return fields

    def fill(self, page, entry, field):
        kind, key, value = field["kind"], field["key"], entry["value"]
        target = page.locator(f'[name="{key}"]').first
        if kind == "file":
            page.set_input_files('input[name="resume"]', value)
            page.wait_for_timeout(2500)  # Lever parses the resume and may prefill
            return
        if kind == "location":
            target.fill("")
            target.press_sequentially(entry.get("query") or str(value), delay=40)
            page.wait_for_timeout(2000)
            results = page.locator(".dropdown-results div, .dropdown-location, [role=option]")
            for i in range(results.count()):
                text = results.nth(i).inner_text().strip()
                if any(re.search(p, text.lower()) for p in entry.get("pick") or []):
                    results.nth(i).click()
                    entry["value"] = text
                    return
            raise FillError("no location suggestion matched")
        if kind in TEXT_KINDS:
            target.fill(str(value))
            return
        if kind == "select":
            target.select_option(label=str(value))
            return
        if kind in ("radio", "checkbox"):
            for option in value if isinstance(value, list) else [value]:
                if not page.evaluate(CHOOSE_JS, [key, option]):
                    raise FillError(f"no option {option!r}")
            return
        raise FillError(f"cannot fill kind {kind}")

    def read_back(self, page, entry, field):
        kind, key = field["kind"], field["key"]
        if kind == "file":
            return None
        if kind in ("radio", "checkbox"):
            return page.evaluate(CHECKED_JS, key)
        if kind == "select":
            return page.locator(f'select[name="{key}"]').evaluate(
                "s => s.options[s.selectedIndex] ? s.options[s.selectedIndex].text.trim() : ''")
        return page.locator(f'[name="{key}"]').first.input_value()

    def matches(self, entry, field, got):
        value = entry["value"]
        if field["kind"] == "location":
            return bool(got) and any(re.search(p, str(got).lower()) for p in entry.get("pick") or [])
        if isinstance(value, list) or isinstance(got, list):
            values = value if isinstance(value, list) else [value]
            got = got if isinstance(got, list) else [got]
            return all(any(common.same(v, g) for g in got) for v in values)
        return common.same(value, got)

    def attachment_shown(self, page, filename):
        text = common.body_text(page).lower()
        return filename.lower() in text or "success" in text and "resume" in text

    def submit(self, page):
        page.locator("#btn-submit, button[type=submit]").first.click()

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
        raise FillError("Lever has no emailed-code step")
