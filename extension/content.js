// Pilot Autofill: reads the form's questions, asks the local pilot what to put
// in each (same planner and facts as `pilot apply`), fills them, and stops.
// It never clicks Submit: in this assisted mode you review and submit.
(() => {
  if (window.__pilotAutofill) return;
  window.__pilotAutofill = true;

  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const norm = t => (t || '').replace(/\s+/g, ' ').trim();
  const send = msg => new Promise(resolve => chrome.runtime.sendMessage(msg, resolve));
  const shown = el => {
    const r = el.getBoundingClientRect(); const s = getComputedStyle(el);
    return (r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none') || el.type === 'file';
  };
  const clean = t => norm(t).replace(/[✱*]\s*$/, '').trim();

  function labelFor(el) {
    if (el.id) { const l = document.querySelector(`label[for="${CSS.escape(el.id)}"]`); if (l) return l.innerText; }
    const by = el.getAttribute('aria-labelledby');
    if (by) { const t = by.split(/\s+/).map(i => (document.getElementById(i) || {}).innerText || '').join(' '); if (t.trim()) return t; }
    const q = el.closest('.application-question') || el.closest('[class*="fieldEntry"]') || el.closest('fieldset')
      || el.closest('[data-automation-id^="formField"]');
    if (q) { const l = q.querySelector('.application-label, legend, label, [class*="question-title"]');
             if (l && !l.contains(el)) return l.innerText; }
    if (el.getAttribute('aria-label')) return el.getAttribute('aria-label');
    const w = el.closest('label'); return w ? w.innerText : '';
  }

  function requiredOf(el, raw) {
    if (el.required || el.getAttribute('aria-required') === 'true') return true;
    if (/[✱*]\s*$/.test(norm(raw))) return true;
    const q = el.closest('.application-question') || el.closest('[class*="fieldEntry"]');
    return !!(q && q.querySelector('.required, [class*="required"], [class*="Required"]'));
  }

  function extract() {
    const out = []; const groups = new Map();
    for (const el of document.querySelectorAll('input, textarea, select')) {
      const type = (el.type || '').toLowerCase();
      if (['hidden', 'submit', 'button', 'image', 'reset', 'search'].includes(type)) continue;
      if (/captcha/i.test(el.name || el.id || '') || !shown(el)) continue;
      const raw = labelFor(el);
      if (type === 'radio' || type === 'checkbox') {
        const name = el.name || el.id;
        const own = el.closest('label') || (el.id && document.querySelector(`label[for="${CSS.escape(el.id)}"]`));
        const option = clean(own ? own.innerText : el.value);
        const q = el.closest('.application-question') || el.closest('[class*="fieldEntry"]') || el.closest('fieldset');
        const qLabel = q ? clean((q.querySelector('.application-label, legend, [class*="question-title"]') || {}).innerText) : '';
        if (!groups.has(name)) { const g = {key: name, by: 'name', kind: type, label: qLabel || option, options: [], required: false}; groups.set(name, g); out.push(g); }
        const g = groups.get(name); g.options.push(option); g.required = g.required || el.required;
        continue;
      }
      const kind = el.tagName === 'SELECT' ? 'select' : el.tagName === 'TEXTAREA' ? 'textarea'
        : el.getAttribute('role') === 'combobox' ? 'combobox' : (type || 'text');
      const options = el.tagName === 'SELECT' ? [...el.options].map(o => norm(o.text)).filter(t => t && !/^(select|choose|--)/i.test(t)) : [];
      out.push({key: el.id || el.name, by: el.id ? 'id' : 'name', kind, label: clean(raw), required: requiredOf(el, raw),
                options, maxlength: el.maxLength > 0 ? el.maxLength : null});
    }
    // Ashby renders yes/no questions as a pair of buttons, not inputs.
    for (const entry of document.querySelectorAll('[class*="fieldEntry"]')) {
      if (entry.querySelector('input:not([type=hidden]):not([type=file]), textarea, select')) continue;
      const buttons = [...entry.querySelectorAll('button')].map(b => norm(b.innerText));
      if (!(buttons.includes('Yes') && buttons.includes('No'))) continue;
      const l = entry.querySelector('label, [class*="question"], [class*="title"]');
      const text = norm(l ? l.innerText : entry.innerText.split('\n')[0]);
      out.push({key: 'yesno:' + clean(text).slice(0, 60), kind: 'button_group', label: clean(text),
                options: ['Yes', 'No'], required: /[*✱]\s*$/.test(text)});
    }
    return out.filter(f => f.key);
  }

  function element(field) {
    if (!field) return null;
    if (field.by === 'id') return document.getElementById(field.key);
    return document.querySelector(`[name="${CSS.escape(field.key)}"]`) || document.getElementById(field.key);
  }

  function setValue(el, value) {
    const proto = el.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype
      : el.tagName === 'SELECT' ? HTMLSelectElement.prototype : HTMLInputElement.prototype;
    Object.getOwnPropertyDescriptor(proto, 'value').set.call(el, value);   // React tracks this setter
    el.dispatchEvent(new Event('input', {bubbles: true}));
    el.dispatchEvent(new Event('change', {bubbles: true}));
    el.dispatchEvent(new Event('blur', {bubbles: true}));
  }

  function optionsFor(el) {
    const lb = el.getAttribute('aria-controls');
    const scope = (lb && document.getElementById(lb)) || document;
    return [...scope.querySelectorAll('[role="option"]')].filter(shown);
  }

  function pickOption(options, wanted, pick) {
    const lower = norm(wanted).toLowerCase();
    let hit = options.find(o => norm(o.innerText).toLowerCase() === lower);
    for (const p of (hit ? [] : pick || [])) { const re = new RegExp(p, 'i'); hit = options.find(o => re.test(norm(o.innerText).toLowerCase())); if (hit) break; }
    return hit;
  }

  const key = (el, k, code) => el.dispatchEvent(new KeyboardEvent('keydown', {key: k, code: k, keyCode: code, which: code, bubbles: true}));

  // Greenhouse's react-select opens on a full press (down, up, click) on its
  // control - verified on a live form; a lone mousedown or ArrowDown does not.
  function press(target) {
    const r = target.getBoundingClientRect();
    const at = {bubbles: true, cancelable: true, composed: true, button: 0, buttons: 1, view: window,
                clientX: r.left + Math.min(12, r.width / 2), clientY: r.top + r.height / 2};
    for (const type of ['pointerdown', 'mousedown', 'pointerup', 'mouseup', 'click']) {
      const E = type.startsWith('pointer') && window.PointerEvent ? PointerEvent : MouseEvent;
      target.dispatchEvent(new E(type, {...at, pointerType: 'mouse', isPrimary: true}));
    }
  }

  async function choose(el, entry) {
    const values = Array.isArray(entry.value) ? entry.value : [entry.value];
    for (const v of values) {
      const control = el.closest('[class*="control"]') || el.parentElement;
      press(control); el.focus(); await sleep(600);
      let hit = pickOption(optionsFor(el), v, entry.pick);
      if (!hit) { setValue(el, entry.query || String(v)); await sleep(1500); hit = pickOption(optionsFor(el), v, entry.pick); }
      if (!hit) { setValue(el, ''); key(el, 'Escape', 27); return false; }
      press(hit); await sleep(350);
    }
    return true;
  }

  function tick(field, entry) {
    const values = Array.isArray(entry.value) ? entry.value : [entry.value];
    let all = true;
    for (const v of values) {
      const inputs = [...document.querySelectorAll(`input[name="${CSS.escape(field.key)}"]`)];
      const hit = inputs.find(i => {
        const own = i.closest('label') || (i.id && document.querySelector(`label[for="${CSS.escape(i.id)}"]`));
        return norm(own ? own.innerText : i.value).toLowerCase() === norm(v).toLowerCase();
      }) || (inputs.length === 1 ? inputs[0] : null);
      if (!hit) { all = false; continue; }
      if (!hit.checked) hit.click();
    }
    return all;
  }

  function pressButton(field, value) {
    for (const entry of document.querySelectorAll('[class*="fieldEntry"]')) {
      if (!norm(entry.innerText).includes(field.label.slice(0, 40))) continue;
      const b = [...entry.querySelectorAll('button')].find(x => norm(x.innerText) === value);
      if (b) { b.click(); return true; }
    }
    return false;
  }

  async function attach(el, entry) {
    const res = await send({type: 'resume', path: entry.value.download});
    if (!res || !res.ok) return false;
    const bytes = Uint8Array.from(atob(res.base64), c => c.charCodeAt(0));
    const dt = new DataTransfer();
    dt.items.add(new File([bytes], entry.value.name, {type: 'application/pdf'}));
    el.files = dt.files;
    el.dispatchEvent(new Event('input', {bubbles: true}));
    el.dispatchEvent(new Event('change', {bubbles: true}));
    return true;
  }

  async function fillAll() {
    const fields = extract();
    if (!fields.length) return toast('Pilot: no form fields found on this page.');
    toast('Pilot: filling…');
    const res = await send({type: 'plan', url: location.href, fields});
    if (!res || !res.ok) return toast('Pilot: ' + ((res && res.error) || 'cannot reach the local pilot server'));
    const plan = res.plan; const byKey = new Map(fields.map(f => [f.key, f]));
    const fills = [...plan.fills].sort((a, b) => (b.concept === 'resume') - (a.concept === 'resume'));
    let done = 0; const failed = [];
    for (const entry of fills) {
      const field = byKey.get(entry.key); const el = element(field);
      let ok = false;
      try {
        if (entry.concept === 'resume' && el) ok = await attach(el, entry);
        else if (field && field.kind === 'button_group') ok = pressButton(field, entry.value);
        else if (field && (field.kind === 'radio' || field.kind === 'checkbox')) ok = tick(field, entry);
        else if (el && el.tagName === 'SELECT') { const o = [...el.options].find(x => norm(x.text) === norm(entry.value)); if (o) { setValue(el, o.value); ok = true; } }
        else if (el && (el.getAttribute('role') === 'combobox' || entry.pick)) ok = await choose(el, entry);
        else if (el) { setValue(el, String(entry.value)); ok = true; }
      } catch (e) { ok = false; }
      ok ? done++ : failed.push(entry.label);
    }
    const needs = [...plan.blocked.map(b => `${b.label} (${b.reason})`), ...plan.write.map(w => `${w.label} (write it)`), ...failed.map(f => `${f} (could not fill)`)];
    toast(`Pilot: filled ${done}.` + (needs.length ? ` Needs you (${needs.length}):\n• ` + needs.slice(0, 8).join('\n• ') : ' Review, then submit.'), 20000);
  }

  let toastEl;
  function toast(text, ms = 6000) {
    if (!toastEl) { toastEl = document.createElement('div');
      Object.assign(toastEl.style, {position: 'fixed', right: '16px', bottom: '64px', zIndex: 2147483647, maxWidth: '420px',
        background: '#14181d', color: '#fff', font: '13px/1.45 system-ui, sans-serif', padding: '10px 14px',
        borderRadius: '8px', whiteSpace: 'pre-wrap', boxShadow: '0 4px 16px rgba(0,0,0,.25)'});
      document.documentElement.appendChild(toastEl); }
    toastEl.textContent = text; toastEl.style.display = 'block';
    clearTimeout(toastEl._t); toastEl._t = setTimeout(() => { toastEl.style.display = 'none'; }, ms);
  }

  function button() {
    if (!document.querySelector('form, input[type=email], #_systemfield_email, [data-automation-id]')) return;
    const b = document.createElement('button');
    b.type = 'button'; b.textContent = 'Fill with Pilot';
    Object.assign(b.style, {position: 'fixed', right: '16px', bottom: '16px', zIndex: 2147483647, background: '#1f3a5f',
      color: '#fff', border: '0', borderRadius: '20px', padding: '9px 16px', font: '600 13px system-ui, sans-serif',
      cursor: 'pointer', boxShadow: '0 2px 10px rgba(0,0,0,.25)'});
    b.addEventListener('click', e => { e.preventDefault(); e.stopPropagation(); fillAll(); });
    document.documentElement.appendChild(b);
  }

  chrome.runtime.onMessage.addListener((msg, sender, reply) => {
    if (msg && msg.type === 'fill') { fillAll(); reply({ok: true}); }
  });
  setTimeout(button, 1200);
})();
