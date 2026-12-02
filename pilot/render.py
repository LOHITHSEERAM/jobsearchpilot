import os
from html import escape
from pathlib import Path

from . import db
from .decisions import STATUSES

STYLE = """
:root { color-scheme: light dark; --bg:#fbfaf7; --fg:#1a1a1a; --muted:#6b6b6b;
        --card:#fff; --line:#e6e3dc; --accent:#b4541f; --ok:#2f6f43; --warn:#a8341f; }
@media (prefers-color-scheme: dark) {
  :root { --bg:#16150f; --fg:#ece9e2; --muted:#9a968c; --card:#1f1e17;
          --line:#332f26; --accent:#e08a4a; --ok:#6cbf85; --warn:#e2705a; } }
* { box-sizing: border-box; }
body { margin:0; padding:2rem 1rem 6rem; background:var(--bg); color:var(--fg);
       font:16px/1.5 ui-sans-serif, system-ui, -apple-system, sans-serif; }
main { max-width: 62rem; margin: 0 auto; }
h1 { font-size:1.5rem; margin:0 0 .25rem; }
.counts { color:var(--muted); font-size:.9rem; margin-bottom:.5rem; }
.nav { font-size:.9rem; margin:.75rem 0 .5rem; }
.nav a { color:var(--muted); text-decoration:none; }
.nav a:hover { color:var(--accent); }
.nav a.nav-on { color:var(--accent); font-weight:600; }
.hint { color:var(--muted); font-size:.8rem; margin-bottom:2rem; }
.answers { display:grid; grid-template-columns:max-content 1fr; gap:.2rem 1rem; font-size:.85rem; margin:-1.4rem 0 1.5rem; }
.answers dt { color:var(--muted); } .answers dd { margin:0; }
kbd { font:inherit; font-size:.78rem; border:1px solid var(--line); border-radius:4px;
      padding:0 .3rem; background:var(--card); }
.card { background:var(--card); border:1px solid var(--line); border-radius:10px;
        padding:1rem 1.25rem; margin-bottom:.75rem; display:flex; gap:1.25rem;
        scroll-margin-top:1rem; }
.card.selected { border-color:var(--accent); box-shadow:0 0 0 1px var(--accent); }
.card.leaving { opacity:.25; }
.score { font-size:1.6rem; font-weight:700; color:var(--accent); min-width:3rem;
         text-align:right; font-variant-numeric: tabular-nums; }
.body { flex:1; min-width:0; }
.title { font-weight:600; font-size:1.05rem; }
.meta { color:var(--muted); font-size:.85rem; margin:.15rem 0 .5rem; }
.verdict { margin:0 0 .6rem; }
.chips { display:flex; flex-wrap:wrap; gap:.35rem; margin-bottom:.6rem; }
.chip { font-size:.78rem; padding:.15rem .5rem; border-radius:99px;
        border:1px solid var(--line); }
.chip.gap { color:var(--muted); }
.chip.new { background:var(--accent); color:#fff; border-color:var(--accent); }
.chip.nudge { background:var(--warn); color:#fff; border-color:var(--warn); }
.chip.state { color:var(--ok); border-color:var(--ok); }
.actions { display:flex; flex-wrap:wrap; gap:.5rem; align-items:center;
           margin-top:.6rem; }
button, select, input { font:inherit; font-size:.85rem; color:var(--fg);
        background:var(--card); border:1px solid var(--line); border-radius:6px;
        padding:.3rem .6rem; }
button { cursor:pointer; }
button:hover { border-color:var(--accent); color:var(--accent); }
input.note { flex:1; min-width:10rem; }
a.apply { display:inline-block; font-size:.85rem; font-weight:600;
          color:var(--accent); text-decoration:none; }
a.apply:hover { text-decoration:underline; }
.jd { display:none; white-space:pre-wrap; font-size:.85rem; color:var(--muted);
      border-top:1px solid var(--line); margin-top:.7rem; padding-top:.7rem;
      max-height:22rem; overflow-y:auto; }
.jd.open { display:block; }
h2 { font-size:1rem; color:var(--muted); margin:2.5rem 0 .75rem;
     border-top:1px solid var(--line); padding-top:1.5rem; }
.empty { color:var(--muted); padding:2rem 0; text-align:center; }
.banner { background:var(--card); border:1px solid var(--accent); border-left:4px solid
          var(--accent); border-radius:6px; padding:.6rem .9rem; font-size:.85rem;
          margin:0 0 1.5rem; }
.banner code { font-size:.85em; }
.banner a { color:var(--accent); }
"""

SCRIPT = """
let cards = [];
let at = -1;

function collect() {
  cards = [...document.querySelectorAll('.card:not(.leaving)')];
  if (at >= cards.length) at = cards.length - 1;
}

function select(next) {
  collect();
  if (!cards.length) return;
  at = Math.max(0, Math.min(next, cards.length - 1));
  cards.forEach(c => c.classList.remove('selected'));
  cards[at].classList.add('selected');
  cards[at].scrollIntoView({block: 'nearest'});
}

function current() {
  if (at < 0) select(0);
  return cards[at];
}

async function decide(card, status, extra) {
  const body = Object.assign({job_id: +card.dataset.job, status}, extra || {});
  const res = await fetch('/decide', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(body),
  });
  if (!res.ok) { alert('failed: ' + res.status); return; }
  const data = await res.json();
  document.querySelector('.counts').textContent = data.line;
  const state = card.querySelector('.state');
  if (state) {
    state.textContent = status;
    return;
  }
  // Remember where this card sat so the next one takes its place; without
  // this a mouse click left `at` at -1 and select() jumped to the first card.
  collect();
  const index = cards.indexOf(card);
  card.classList.add('leaving');
  setTimeout(() => { card.remove(); select(index); }, 150);
}

async function toggleJd(card) {
  const box = card.querySelector('.jd');
  if (box.classList.contains('open')) { box.classList.remove('open'); return; }
  if (!box.dataset.loaded) {
    const res = await fetch('/jd/' + card.dataset.job);
    const data = await res.json();
    box.textContent = data.jd_text || 'No description stored for this listing.';
    box.dataset.loaded = '1';
  }
  box.classList.add('open');
}

document.addEventListener('click', e => {
  const card = e.target.closest('.card');
  if (!card) return;
  if (e.target.dataset.action) { decide(card, e.target.dataset.action); return; }
  if (e.target.classList.contains('jd-toggle')) { toggleJd(card); return; }
  collect();
  at = cards.indexOf(card);
  cards.forEach(c => c.classList.remove('selected'));
  card.classList.add('selected');
});

document.addEventListener('change', e => {
  const card = e.target.closest('.card');
  if (!card) return;
  if (e.target.tagName === 'SELECT') decide(card, e.target.value);
  if (e.target.classList.contains('note'))
    decide(card, card.querySelector('select').value, {note: e.target.value});
});

document.addEventListener('keydown', e => {
  if (['INPUT', 'SELECT', 'TEXTAREA'].includes(e.target.tagName)) return;
  const keys = {j: 1, k: -1};
  if (e.key in keys) { e.preventDefault(); select(at + keys[e.key]); return; }
  const card = current();
  if (!card) return;
  if (e.key === 'a') { e.preventDefault(); decide(card, 'approved'); }
  if (e.key === 's') { e.preventDefault(); decide(card, 'skipped'); }
  if (e.key === 'o') { e.preventDefault(); window.open(card.dataset.url, '_blank'); }
  if (e.key === ' ') { e.preventDefault(); toggleJd(card); }
});

select(0);
"""

HINT = ('<p class="hint"><kbd>j</kbd> <kbd>k</kbd> move · <kbd>a</kbd> approve · '
        '<kbd>s</kbd> skip · <kbd>o</kbd> open · <kbd>space</kbd> description</p>')

STATIC_BANNER = (
    '<p class="banner">Read-only snapshot. Nothing here can be clicked. '
    'To approve, skip, or change a status, run <code>uv run pilot serve</code> '
    'and open <a href="http://127.0.0.1:8765/">127.0.0.1:8765</a>.</p>')

VIEWS = {
    "all": ("everything", None),
    "review": ("review", None),
    "approved": ("Approved", ("approved",)),
    "applied": ("Applied and beyond", ("applied", "interviewing", "offer")),
    "skipped": ("Skipped", ("skipped", "closed")),
    "below": ("below threshold", None),
}

NAV = ("all", "review", "approved", "applied", "skipped", "below")


ANCHORS = {"all": "#", "review": "#review", "approved": "#pipeline",
           "applied": "#pipeline", "skipped": "#pipeline", "below": "#below"}


def nav(view, counts, interactive=True):
    labels = {
        "all": "all",
        "review": f"review ({counts.get('review', 0)})",
        "approved": f"approved ({counts.get('approved', 0)})",
        "applied": f"applied ({counts.get('applied', 0)})",
        "skipped": f"skipped ({counts.get('skipped', 0)})",
        "below": "below threshold",
    }
    names = NAV if interactive else ("review", "approved", "below")
    links = []
    for name in names:
        href = f"?view={name}" if interactive else ANCHORS[name]
        mark = ' class="nav-on"' if interactive and name == view else ""
        links.append(f'<a href="{href}"{mark}>{labels[name]}</a>')
    return f'<p class="nav">{" · ".join(links)}</p>'


def today():
    return db.today().isoformat()


def _chips(row, stamp):
    parts = []
    if (row.get("first_seen_at") or "").startswith(stamp):
        parts.append('<span class="chip new">new</span>')
    due = row.get("next_action_at")
    if due and due <= stamp:
        parts.append(f'<span class="chip nudge">nudge · {escape(due)}</span>')
    parts += [f'<span class="chip">{escape(m)}</span>' for m in row.get("matches") or []]
    parts += [f'<span class="chip gap">{escape(g)}</span>' for g in row.get("gaps") or []]
    return f'<div class="chips">{"".join(parts)}</div>' if parts else ""


def _actions(row):
    status = row.get("status") or "new"
    if status == "new":
        return ('<div class="actions">'
                '<button data-action="approved">approve</button>'
                '<button data-action="skipped">skip</button>'
                '</div>')
    options = "".join(
        f'<option value="{s}"{" selected" if s == status else ""}>{s}</option>'
        for s in STATUSES
    )
    note = escape(row.get("note") or "")
    return (f'<div class="actions"><span class="chip state">{escape(status)}</span>'
            f'<select>{options}</select>'
            f'<input class="note" value="{note}" placeholder="note">'
            '</div>')


def card(row, stamp, interactive):
    meta = " · ".join(
        escape(str(v)) for v in
        [row.get("location"), row.get("source"), row.get("posted_at")] if v
    )
    url = escape(row["url"])
    toggle = ('<a class="apply jd-toggle" href="#" onclick="return false">'
              'description</a> · ') if interactive else ""
    return f"""<article class="card" data-job="{row['id']}" data-url="{url}">
<div class="score">{int(row['score'])}</div>
<div class="body">
<div class="title">{escape(row['title'])} — {escape(row['company'])}</div>
<div class="meta">{meta}</div>
<p class="verdict">{escape(row.get('verdict') or '')}</p>
{_chips(row, stamp)}
<div>{toggle}<a class="apply" href="{url}" target="_blank" rel="noopener">Open posting →</a></div>
{_actions(row) if interactive else ""}
<div class="jd"></div>
</div>
</article>"""


def counts_line(counts, min_score):
    return (f"{today()} · {counts['review']} to review · "
            f"{counts.get('approved', 0)} approved · "
            f"{counts.get('applied', 0)} applied · "
            f"{counts.get('nudge', 0)} need a nudge · "
            f"{counts['scored']} scored of {counts['total']} tracked")


def _section(name, heading, rows, stamp, interactive, empty):
    cards = "".join(card(r, stamp, interactive) for r in rows)
    body = cards or f'<p class="empty">{empty}</p>'
    return f'{heading}<section id="{name}">{body}</section>'


def _linkedin_section(rows, answers, stamp, interactive):
    """Strong matches on sites the pilot never applies on: LinkedIn, Workday and
    the company career sites (Amazon, Microsoft, SmartRecruiters, Atlassian)."""
    facts = "".join(f"<dt>{escape(label)}</dt><dd>{escape(str(value))}</dd>"
                    for label, value in answers)
    note = ('<p class="hint">These pass every rule, but they are on sites the pilot does not '
            'apply on (LinkedIn, Workday, company career sites). The forms usually ask for these:</p>'
            f'<dl class="answers">{facts}</dl>' if facts else "")
    return _section("linkedin", f"<h2>Apply yourself ({len(rows)})</h2>{note}",
                    rows, stamp, interactive, "")


def page(sections, counts, min_score, interactive=False, view="all"):
    stamp = today()
    if view not in VIEWS:
        view = "all"
    review = sections.get("review") or []
    live = sections.get("pipeline") or []
    below = sections.get("below") or []
    linkedin = sections.get("linkedin") or []

    title, statuses = VIEWS[view]
    body = ""

    if statuses:
        body = _section("pipeline", f"<h2>{title} ({len(live)})</h2>", live, stamp,
                        interactive, f"Nothing {view} yet.")
    elif view == "review":
        body = _section("review", f"<h2>Review ({len(review)})</h2>", review, stamp,
                        interactive, "Nothing new to review.")
    elif view == "below":
        body = _section("below", f"<h2>Below {min_score} ({len(below)})</h2>", below,
                        stamp, interactive, "Nothing below the threshold.")
    else:
        body = _section("pipeline", f"<h2>Pipeline ({len(live)})</h2>", live, stamp,
                        interactive, "No live applications yet.")
        if linkedin:
            body += _linkedin_section(linkedin, sections.get("linkedin_answers") or [], stamp,
                                      interactive)
        body += _section("review", f"<h2>Review ({len(review)})</h2>", review, stamp,
                         interactive, "Nothing new to review. Run <code>pilot run</code>.")
        if below:
            body += _section(
                "below",
                f'<h2 class="below-threshold">Below {min_score} ({len(below)})</h2>',
                below, stamp, interactive, "",
            )

    script = f"<script>{SCRIPT}</script>" if interactive else ""
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>JobSearchPilot — {stamp}</title>
<style>{STYLE}</style></head>
<body><main>
<h1>JobSearchPilot</h1>
<p class="counts">{counts_line(counts, min_score)}</p>
{nav(view, counts, interactive)}
{HINT if interactive else STATIC_BANNER}
{body}
</main>{script}</body></html>"""


def write(path, html):
    path = Path(path)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(html, encoding="utf-8")
    os.replace(temp, path)
