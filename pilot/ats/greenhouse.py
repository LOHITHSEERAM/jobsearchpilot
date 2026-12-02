"""Greenhouse hosted application form.

Verified on live boards on 2026-11-27 (Zscaler, Databricks):
- `job-boards.greenhouse.io/embed/job_app?for={token}&token={id}` renders the
  form for every board, including companies whose careers page lives on their
  own domain (databricks.com/...?gh_jid=), so it is the one URL we use.
- DOM ids equal the public API's field names (first_name, question_123,
  question_456[] for multi-selects; checkboxes are question_456[]_<valueid>),
  so the API schema - labels, options, required flags - drives the fill.
- Selects are react-select comboboxes: click, optionally type, click the
  option. The chosen value shows in a single-value / multi-value element.
- Phone country (#country), location (#candidate-location) and education
  (school--0, degree--0, discipline--0) exist only in the DOM.
- Invisible reCAPTCHA Enterprise runs on submit. Per Greenhouse's own docs a
  submission it doubts gets an emailed 8-character security code (or a
  challenge) instead of being accepted, which wait_outcome() reports.
- Attaching the resume uploads it to S3 immediately (a POST - blocked in dry
  runs, so dry runs cannot read the attachment back).
"""
import re
import time

import httpx

from . import common

API = "https://boards-api.greenhouse.io/v1/boards/{token}/jobs/{job_id}?questions=true"
FORM = "https://job-boards.greenhouse.io/embed/job_app?for={token}&token={job_id}"
URL_RE = re.compile(r"(?:job-boards|boards)(?:\.eu)?\.greenhouse\.io/(?!embed)([^/?#]+)/jobs/(\d+)")
GH_JID_RE = re.compile(r"[?&](?:gh_jid|token)=(\d+)")

SKIP_FIELDS = {"resume_text", "cover_letter_text"}
KINDS = {"input_text": "text", "textarea": "textarea", "input_file": "file",
         "multi_value_single_select": "combobox", "multi_value_multi_select": "multiselect",
         "boolean": "combobox"}
EEOC = {"gender": ("Gender", "gender"), "race": ("Race", "race"),
        "veteran_status": ("Veteran Status", "veteran"),
        "hispanic_ethnicity": ("Are you Hispanic/Latino?", "hispanic"),
        "disability_status": ("Disability Status", "disability")}
EDUCATION = {"school--0": "school", "degree--0": "degree", "discipline--0": "discipline",
             "start-year--0": "education_start_year", "end-year--0": "graduation_year"}
TEXT_KINDS = {"text", "textarea", "number", "email", "tel", "url", "date"}


class FillError(RuntimeError):
    pass


def board_token(job, companies):
    match = URL_RE.search(job.get("url") or "")
    if match:
        return match.group(1)
    for row in companies or []:
        if row.get("ats") == "greenhouse" and row.get("name") == job.get("company"):
            return row["token"]
    return None


def fields_from_schema(schema):
    """Normalised fields from the public questions=true payload. Pure."""
    fields = []
    for question in schema.get("questions") or []:
        for spec in question.get("fields") or []:
            name, kind = spec.get("name"), KINDS.get(spec.get("type"))
            if not name or name in SKIP_FIELDS or kind is None:
                continue
            values = [v for v in spec.get("values") or [] if v.get("label")]
            field = {"key": name, "label": question.get("label") or "", "kind": kind,
                     "required": bool(question.get("required")),
                     "options": [v["label"] for v in values],
                     "value_ids": {v["label"]: v.get("value") for v in values}}
            if name in ("resume", "cover_letter"):
                field["hint"] = name
            fields.append(field)
    for block in schema.get("compliance") or []:
        for question in block.get("questions") or []:
            for spec in question.get("fields") or []:
                label, hint = EEOC.get(spec.get("name"), (question.get("label"), None))
                fields.append({"key": spec["name"], "label": label or spec["name"], "kind": "combobox",
                               "required": bool(question.get("required")), "section": "demographic",
                               "options": [v.get("label") for v in spec.get("values") or []],
                               "hint": hint})
    for question in (schema.get("demographic_questions") or {}).get("questions") or []:
        answers = question.get("answer_options") or []
        fields.append({"key": str(question["id"]), "label": question.get("label") or "",
                       "kind": "multiselect" if question.get("type") == "multi_value_multi_select"
                       else "combobox",
                       "required": bool(question.get("required")), "section": "demographic",
                       "options": [a.get("label") for a in answers],
                       "value_ids": {a.get("label"): a.get("id") for a in answers}})
    if schema.get("location_questions"):
        fields.append({"key": "candidate-location", "label": "Location (City)", "kind": "location",
                       "required": any(q.get("required") for q in schema["location_questions"]),
                       "options": [], "hint": "location"})
    return fields


class Greenhouse:
    name = "greenhouse"
    blocks_uploads_in_dry_run = True

    def __init__(self, token, job_id):
        self.token, self.job_id = token, str(job_id)

    @classmethod
    def for_job(cls, job, companies):
        token = board_token(job, companies)
        job_id = job.get("source_id")
        if not job_id:
            match = GH_JID_RE.search(job.get("url") or "")
            job_id = match.group(1) if match else None
        return cls(token, job_id) if token and job_id else None

    def apply_url(self):
        return FORM.format(token=self.token, job_id=self.job_id)

    def schema(self, client=None):
        own = client is None
        client = client or httpx.Client(timeout=20.0)
        try:
            response = client.get(API.format(token=self.token, job_id=self.job_id))
            response.raise_for_status()
            return response.json()
        finally:
            if own:
                client.close()

    # -- reading the live form ------------------------------------------------

    def fields(self, page, schema=None):
        page.wait_for_selector("#first_name", timeout=20000)
        if schema is None:
            schema = getattr(self, "_schema", None) or self.schema()
            self._schema = schema
        fields = []
        for field in fields_from_schema(schema):
            if self._present(page, field):
                fields.append(self._refine(page, field))
        known = {f["key"] for f in fields}
        dom = {f["key"]: f for f in common.extract(page) if f.get("key")}
        if "country" in dom and "country" not in known:
            fields.append({"key": "country", "label": "Phone country", "kind": "combobox",
                           "required": True, "options": [], "hint": "phone_country"})
        for key, hint in EDUCATION.items():
            if key in dom and key not in known:
                entry = {"key": key, "label": dom[key]["label"], "required": dom[key]["required"],
                         "hint": hint,
                         "kind": "number" if hint.endswith("year") else "combobox",
                         "options": []}
                if hint == "degree":
                    entry["options"] = self._menu(page, key)
                fields.append(entry)
        for key, raw in dom.items():
            if key in known or key in EDUCATION or key == "country" or key.startswith("iti-"):
                continue
            if raw["kind"] == "checkbox" and key.startswith("gdpr"):
                fields.append({"key": key, "label": raw["label"], "kind": "checkbox",
                               "required": raw["required"], "options": raw.get("options") or [],
                               "section": "consent", "single_checkbox": True})
            elif raw.get("required"):
                # On the page but not in the API (Nexla's education start year, 2026-11-27):
                # plan it like any other field so an unanswerable one parks the form
                # instead of being left empty and failing after Submit.
                fields.append({"key": key, "label": raw["label"], "kind": raw["kind"],
                               "required": True, "options": raw.get("options") or []})
        return fields

    def _present(self, page, field):
        if field["kind"] == "multiselect":
            return page.locator(f'input[type=checkbox][name="{field["key"]}"]').count() > 0 or \
                page.locator(common.css_id(field["key"])).count() > 0
        return page.locator(common.css_id(field["key"])).count() > 0

    def _refine(self, page, field):
        """A multi-select renders as checkboxes when it has few options
        (consents), as a react-select otherwise. Only the DOM can say which."""
        if field["kind"] == "multiselect" and \
                page.locator(f'input[type=checkbox][name="{field["key"]}"]').count() > 0:
            field = {**field, "kind": "checkbox"}
        if field["kind"] == "combobox" and not field.get("options") and field.get("hint") is None:
            field = {**field, "options": self._menu(page, field["key"])}
        return field

    def _menu(self, page, key):
        try:
            _, texts = common.rs_options(page, key)
            page.keyboard.press("Escape")
            return texts
        except Exception:
            return []

    # -- writing --------------------------------------------------------------

    def _checkbox(self, page, field, option):
        value_id = (field.get("value_ids") or {}).get(option)
        if value_id is not None:
            box = page.locator(common.css_id(f'{field["key"]}_{value_id}'))
            if box.count():
                return box
        boxes = page.locator(f'input[type=checkbox][name="{field["key"]}"]')
        for i in range(boxes.count()):
            box = boxes.nth(i)
            box_id = box.get_attribute("id") or ""
            label = page.locator(f'label[for="{box_id}"]')
            if label.count() and common.same(label.first.inner_text(), option):
                return box
        if field.get("single_checkbox"):
            return page.locator(f'input[type=checkbox][name="{field["key"]}"], '
                                f'input[type=checkbox][id="{field["key"]}"]').first
        raise FillError(f"no checkbox for {option!r}")

    def fill(self, page, entry, field):
        kind, key, value = field["kind"], field["key"], entry["value"]
        if kind == "file":
            page.set_input_files(common.css_id(key), value)
            return
        if kind in TEXT_KINDS:
            page.fill(common.css_id(key), str(value))
            return
        if kind == "checkbox":
            for option in value if isinstance(value, list) else [value]:
                self._checkbox(page, field, option).check()
            return
        values = value if isinstance(value, list) else [value]
        for item in values:
            if field.get("options"):
                chosen = common.rs_choose(page, key, wanted=item)
            else:
                chosen = common.rs_choose(page, key, patterns=entry.get("pick"))
                if chosen is None and entry.get("query"):
                    chosen = common.rs_choose(page, key, patterns=entry.get("pick"),
                                              query=entry["query"])
            if chosen is None and field.get("hint") == "school":
                chosen = common.rs_choose(page, key, patterns=[r"^other\b"], query="Other")
            if chosen is None:
                raise FillError(f"no option for {item!r}")
            if not field.get("options"):
                entry["value"] = chosen

    def read_back(self, page, entry, field):
        kind, key = field["kind"], field["key"]
        if kind == "file":
            return None
        if kind in TEXT_KINDS:
            return page.input_value(common.css_id(key))
        if kind == "checkbox":
            options = field.get("options") or [entry["value"]]
            return [o for o in options if self._safe_checked(page, field, o)]
        return common.rs_value(page, key)

    def _safe_checked(self, page, field, option):
        try:
            return self._checkbox(page, field, option).is_checked()
        except FillError:
            return False

    def matches(self, entry, field, got):
        if field.get("hint") == "phone_country":
            return bool(got) and (str(got).startswith("+") or common.same(got, entry["value"]))
        value = entry["value"]
        if isinstance(value, list):
            got = got if isinstance(got, list) else [got]
            return all(any(common.same(v, g) for g in got) for v in value)
        if isinstance(got, list):
            return any(common.same(value, g) for g in got)
        return common.same(value, got)

    def attachment_shown(self, page, filename):
        return filename.lower() in common.body_text(page).lower()

    # -- submitting -----------------------------------------------------------

    def submit(self, page):
        page.locator("button[type=submit]", has_text=re.compile(r"submit", re.I)).first.click()

    def wait_outcome(self, page, before_text="", timeout_s=40):
        deadline = time.time() + timeout_s
        state = "unknown"
        while time.time() < deadline:
            page.wait_for_timeout(1500)
            text = common.body_text(page)
            fresh = text if not before_text else text.replace(before_text, "")
            state = common.classify_outcome(page.url, fresh, common.captcha_visible(page))
            if state in ("confirmed", "code_required", "captcha", "rejected_as_spam"):
                return state
        return state

    def enter_code(self, page, code):
        singles = page.locator('input[maxlength="1"]:visible')
        if singles.count() >= len(code):
            for i, char in enumerate(code):
                singles.nth(i).fill(char)
        else:
            page.locator('input[id*="code" i], input[name*="code" i], input[aria-label*="code" i]').first.fill(code)
        self.submit(page)
