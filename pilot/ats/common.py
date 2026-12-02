"""Browser helpers shared by the ATS adapters.

The network guard is what makes a dry run safe on a LIVE employer form: only
read requests leave the browser, so no application, upload or autosave can
reach the employer no matter what the page or a bug in this code tries to do.
GraphQL queries are let through because Ashby renders its form from them;
GraphQL mutations (which is what a submission is) are not.
"""
import re

READ_METHODS = ("GET", "HEAD", "OPTIONS")

CONFIRMED_RE = re.compile(
    r"thank(s| you) for (applying|your application|submitting)|application (has been |was )?"
    r"(successfully )?(submitted|received|accepted)|we('ve| have) received your application|"
    r"your application (is|has been) (in|on its way|sent)", re.I)
CODE_RE = re.compile(
    r"security code|verification code|enter the (\d+[- ]character )?code|code (was|has been) sent|"
    r"sent (a|an) (\d+[- ]character )?code", re.I)
INVALID_RE = re.compile(
    r"this field is required|is required\b|please (complete|fill|enter|select)|"
    r"there (was|were) (an )?errors?|invalid (email|phone|value)|can'?t be blank|must be", re.I)
CODE_INVALID_RE = re.compile(
    r"(invalid|incorrect|expired|wrong) (security |verification )?code|"
    r"code (is|was|has) (invalid|incorrect|expired)", re.I)
SPAM_RE = re.compile(r"flagged as spam|suspicious activity|unable to (submit|process) your application|"
                     r"too many applications|application limit", re.I)


def install_guard(context):
    """Block everything except reads. Returns the list blocked requests go to."""
    blocked = []

    def guard(route, request):
        if request.method in READ_METHODS:
            return route.continue_()
        body = request.post_data or ""
        if request.method == "POST" and '"query"' in body and "mutation" not in body.lower():
            return route.continue_()
        blocked.append(f"{request.method} {request.url[:120]}")
        return route.abort()

    context.route("**/*", guard)
    return blocked


def css_id(identifier):
    """Greenhouse ids contain [] and start with digits: attribute selectors only."""
    return f'[id="{identifier}"]'


def classify_outcome(url, text, captcha_visible=False):
    """What the page says after Submit. Pure, so it is unit-tested on real
    confirmation strings rather than discovered on a live application."""
    if CONFIRMED_RE.search(text or "") or re.search(r"/(confirmation|thanks|thank-you|success)\b",
                                                     url or ""):
        return "confirmed"
    if CODE_INVALID_RE.search(text or ""):
        return "code_invalid"
    if CODE_RE.search(text or ""):
        return "code_required"
    if captcha_visible:
        return "captcha"
    if SPAM_RE.search(text or ""):
        return "rejected_as_spam"
    if INVALID_RE.search(text or ""):
        return "invalid"
    return "unknown"


CAPTCHA_JS = r"""
() => {
  const shown = el => { const r = el.getBoundingClientRect(); const s = getComputedStyle(el);
    return r.width > 30 && r.height > 30 && s.visibility !== 'hidden' && s.display !== 'none' && s.opacity !== '0'; };
  const frames = [...document.querySelectorAll('iframe')].filter(f =>
    /recaptcha\/(api2|enterprise)\/bframe|hcaptcha\.com\/captcha|challenges\.cloudflare\.com/.test(f.src || '')
    || /challenge/i.test(f.title || ''));
  return frames.some(shown);
}
"""


def captcha_visible(page):
    try:
        return bool(page.evaluate(CAPTCHA_JS))
    except Exception:
        return False


def body_text(page):
    try:
        return page.inner_text("body")
    except Exception:
        return ""


# --- react-select (Greenhouse) ----------------------------------------------

def rs_listbox(page, identifier):
    """The OPEN menu's options. Scoped through aria-controls: a page-wide
    [role=option] also matches the phone widget's hidden country list."""
    listbox = page.get_attribute(css_id(identifier), "aria-controls")
    if listbox:
        return page.locator(f'[id="{listbox}"] [role="option"]')
    return page.locator('.select__menu [role="option"]')


def rs_options(page, identifier, query=None, wait_ms=700):
    box = page.locator(css_id(identifier))
    box.click()
    if query:
        box.press_sequentially(query, delay=35)
        wait_ms = max(wait_ms, 1500)
    page.wait_for_timeout(wait_ms)
    options = rs_listbox(page, identifier)
    return options, [options.nth(i).inner_text().strip() for i in range(options.count())]


def rs_choose(page, identifier, wanted=None, patterns=None, query=None):
    """Open, optionally type, then CLICK the option: exact text first, then the
    first option matching a pattern. Never presses Enter (that can submit).
    Returns the chosen text or None."""
    options, texts = rs_options(page, identifier, query=query)
    index = None
    if wanted is not None:
        lowered = [t.lower() for t in texts]
        if str(wanted).lower() in lowered:
            index = lowered.index(str(wanted).lower())
    if index is None and patterns:
        for pattern in patterns:
            for i, text in enumerate(texts):
                if re.search(pattern, text.lower().replace("’", "'")):
                    index = i
                    break
            if index is not None:
                break
    if index is None:
        page.keyboard.press("Escape")
        return None
    options.nth(index).click()
    page.wait_for_timeout(250)
    return texts[index]


RS_VALUE_JS = r"""
(id) => {
  const input = document.getElementById(id);
  if (!input) return null;
  const ctl = input.closest('.select__control') || input.closest('[class*="control"]');
  if (!ctl) return null;
  const single = ctl.querySelector('[class*="single-value"]');
  const multi = [...ctl.querySelectorAll('[class*="multi-value__label"]')].map(e => e.innerText.trim());
  return multi.length ? multi : (single ? single.innerText.trim() : '');
}
"""


def rs_value(page, identifier):
    return page.evaluate(RS_VALUE_JS, identifier)


# --- generic label extraction (Lever, Ashby, extras on Greenhouse) ----------

EXTRACT_JS = r"""
(scopeSelector) => {
  const scope = scopeSelector ? document.querySelector(scopeSelector) || document : document;
  const shown = el => { const r = el.getBoundingClientRect(); const s = getComputedStyle(el);
    return (r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none') || el.type === 'file'; };
  const clean = t => (t || '').replace(/\s+/g, ' ').replace(/[✱*]\s*$/, '').trim();
  const labelFor = el => {
    if (el.id) { const l = document.querySelector(`label[for="${CSS.escape(el.id)}"]`); if (l) return l.innerText; }
    const by = el.getAttribute('aria-labelledby');
    if (by) { const t = by.split(/\s+/).map(i => (document.getElementById(i) || {}).innerText || '').join(' '); if (t.trim()) return t; }
    const q = el.closest('.application-question, [class*="fieldEntry"], fieldset, [role="group"]');
    if (q) { const l = q.querySelector('.application-label, legend, label, [class*="question-title"], [class*="label"]');
             if (l && !l.contains(el)) return l.innerText; }
    if (el.getAttribute('aria-label')) return el.getAttribute('aria-label');
    const w = el.closest('label'); if (w) return w.innerText;
    return '';
  };
  const requiredOf = (el, label) => {
    if (el.required || el.getAttribute('aria-required') === 'true') return true;
    if (/[✱*]\s*$/.test((label || '').trim())) return true;
    // Only the field's own question block counts: a page-wide lookup would
    // mark every field required as soon as one is.
    const q = el.closest('.application-question, [class*="fieldEntry"]');
    return !!(q && q.querySelector('.required, [class*="required"], [class*="Required"]'));
  };
  const groups = new Map();
  const out = [];
  for (const el of scope.querySelectorAll('input, textarea, select')) {
    const type = (el.type || '').toLowerCase();
    if (['hidden', 'submit', 'button', 'image', 'reset', 'search'].includes(type)) continue;
    if (el.name === 'g-recaptcha-response' || /captcha/i.test(el.name || el.id || '')) continue;
    if (!shown(el)) continue;
    const rawLabel = labelFor(el);
    if (type === 'radio' || type === 'checkbox') {
      const name = el.name || el.id;
      const optionLabel = clean((el.closest('label') || {}).innerText || (el.id && (document.querySelector(`label[for="${CSS.escape(el.id)}"]`) || {}).innerText) || el.value);
      // closest() returns the NEAREST match, and Lever wraps each option in its
      // own <li>: look for the question block first, explicitly.
      const q = el.closest('.application-question') || el.closest('[class*="fieldEntry"]')
        || el.closest('fieldset') || el.closest('[role="group"]') || el.closest('[role="radiogroup"]');
      const qLabel = q ? clean((q.querySelector('.application-label, legend, [class*="question-title"], label:not(:has(input))') || {}).innerText || '') : '';
      if (!groups.has(name)) {
        const g = {key: name, kind: type, label: qLabel || optionLabel, options: [], required: false, ids: []};
        groups.set(name, g); out.push(g);
      }
      const g = groups.get(name);
      g.options.push(optionLabel); g.ids.push(el.id || '');
      g.required = g.required || el.required || /[✱*]/.test((q && q.innerText.split('\n')[0]) || '');
      continue;
    }
    const kind = el.tagName === 'SELECT' ? 'select' : el.tagName === 'TEXTAREA' ? 'textarea'
      : el.getAttribute('role') === 'combobox' ? 'combobox' : (type || 'text');
    const options = el.tagName === 'SELECT' ? [...el.options].map(o => o.text.trim()).filter(t => t && !/^(select|choose|--)/i.test(t)) : [];
    out.push({key: el.id || el.name, by: el.id ? 'id' : 'name', name: el.name || '', kind,
              label: clean(rawLabel), required: requiredOf(el, rawLabel), options,
              maxlength: el.maxLength > 0 ? el.maxLength : null});
  }
  return out;
}
"""


def extract(page, scope=None):
    return page.evaluate(EXTRACT_JS, scope)


def phone_same(planned, got):
    """Phone inputs reformat: national format adds a trunk 0 and spaces, some
    add the country code. Same number = same trailing ten digits."""
    a, b = re.sub(r"\D", "", str(planned or "")), re.sub(r"\D", "", str(got or ""))
    return len(a) >= 7 and len(b) >= 7 and a[-10:] == b[-10:]


def norm_text(value):
    return re.sub(r"\s+", " ", str(value or "")).strip().lower()


def same(a, b):
    return norm_text(a) == norm_text(b)
