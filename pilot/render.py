import os
from datetime import datetime, timezone
from html import escape
from pathlib import Path

STYLE = """
:root { color-scheme: light dark; --bg:#fbfaf7; --fg:#1a1a1a; --muted:#6b6b6b;
        --card:#fff; --line:#e6e3dc; --accent:#b4541f; }
@media (prefers-color-scheme: dark) {
  :root { --bg:#16150f; --fg:#ece9e2; --muted:#9a968c; --card:#1f1e17;
          --line:#332f26; --accent:#e08a4a; } }
* { box-sizing: border-box; }
body { margin:0; padding:2rem 1rem 4rem; background:var(--bg); color:var(--fg);
       font:16px/1.5 ui-sans-serif, system-ui, -apple-system, sans-serif; }
main { max-width: 60rem; margin: 0 auto; }
h1 { font-size:1.5rem; margin:0 0 .25rem; }
.counts { color:var(--muted); font-size:.9rem; margin-bottom:2rem; }
.card { background:var(--card); border:1px solid var(--line); border-radius:10px;
        padding:1rem 1.25rem; margin-bottom:.75rem; display:flex; gap:1.25rem; }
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
.new { background:var(--accent); color:#fff; border-color:var(--accent); }
a.apply { display:inline-block; font-size:.85rem; font-weight:600;
          color:var(--accent); text-decoration:none; }
a.apply:hover { text-decoration:underline; }
h2 { font-size:1rem; color:var(--muted); margin:2.5rem 0 .75rem;
     border-top:1px solid var(--line); padding-top:1.5rem; }
.empty { color:var(--muted); padding:3rem 0; text-align:center; }
"""


def _chips(row, today):
    parts = []
    if (row.get("first_seen_at") or "").startswith(today):
        parts.append('<span class="chip new">new</span>')
    parts += [f'<span class="chip">{escape(m)}</span>' for m in row.get("matches") or []]
    parts += [f'<span class="chip gap">{escape(g)}</span>' for g in row.get("gaps") or []]
    return f'<div class="chips">{"".join(parts)}</div>' if parts else ""


def _card(row, today):
    meta = " · ".join(
        escape(str(v)) for v in
        [row.get("location"), row.get("source"), row.get("posted_at")] if v
    )
    return f"""<article class="card">
<div class="score">{int(row['score'])}</div>
<div class="body">
<div class="title">{escape(row['title'])} — {escape(row['company'])}</div>
<div class="meta">{meta}</div>
<p class="verdict">{escape(row.get('verdict') or '')}</p>
{_chips(row, today)}
<a class="apply" href="{escape(row['url'])}" target="_blank" rel="noopener">Open posting →</a>
</div>
</article>"""


def page(rows, counts, min_score):
    today = datetime.now(timezone.utc).date().isoformat()
    top = [r for r in rows if r["score"] >= min_score]
    rest = [r for r in rows if r["score"] < min_score]

    if not rows:
        body = '<p class="empty">No roles scored yet. Run <code>pilot run</code>.</p>'
    else:
        body = "".join(_card(r, today) for r in top) or (
            '<p class="empty">No roles cleared the threshold today.</p>'
        )
        if rest:
            body += f'<h2 class="below-threshold">Below {min_score} ({len(rest)})</h2>'
            body += "".join(_card(r, today) for r in rest)

    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>JobSearchPilot — {today}</title>
<style>{STYLE}</style></head>
<body><main>
<h1>JobSearchPilot</h1>
<p class="counts">{today} · {counts['total']} tracked · {counts['scored']} scored ·
{len(top)} above {min_score} · {counts['new_today']} new today</p>
{body}
</main></body></html>"""


def write(path, html):
    path = Path(path)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(html, encoding="utf-8")
    os.replace(temp, path)
