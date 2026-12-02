import hmac
import html
import json
import os
import re
import webbrowser
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from pathlib import Path

from . import decisions, render

HOST = "127.0.0.1"


def view_sections(conn, min_score, view):
    statuses = render.VIEWS.get(view, (None, None))[1]
    if statuses:
        return {"review": [], "pipeline": decisions.by_status(conn, statuses),
                "below": []}
    if view == "review":
        return {"review": decisions.review_queue(conn, min_score),
                "pipeline": [], "below": []}
    if view == "below":
        return {"review": [], "pipeline": [],
                "below": decisions.below_threshold(conn, min_score)}
    return {"review": decisions.review_queue(conn, min_score),
            "pipeline": decisions.pipeline(conn),
            "below": decisions.below_threshold(conn, min_score)}


# --- extension API -------------------------------------------------------
# The Pilot Autofill extension asks this server what to type into a form. The
# answers are personal data, so every /api/ call needs the shared token from
# .env (PILOT_EXTENSION_TOKEN) and must come from an extension origin or no
# origin at all - a web page cannot present the token, and is refused anyway.

def match_job(conn, url):
    """The stored job a form URL belongs to, or None."""
    url = url or ""
    match = re.search(r"greenhouse\.io/embed/job_app\?.*?\btoken=(\d+)", url) \
        or re.search(r"greenhouse\.io/[^/?#]+/jobs/(\d+)", url) or re.search(r"[?&]gh_jid=(\d+)", url)
    if match:
        source, key = "greenhouse", match.group(1)
    else:
        match = re.search(r"(lever\.co|ashbyhq\.com)/[^/?#]+/([0-9a-f-]{36})", url)
        if not match:
            row = conn.execute("SELECT * FROM jobs WHERE source = 'workday' AND ? LIKE url || '%'",
                               (url.split("?")[0],)).fetchone()
            return dict(row) if row else None
        source = "lever" if "lever" in match.group(1) else "ashby"
        key = match.group(2)
    row = conn.execute("SELECT * FROM jobs WHERE source = ? AND source_id = ?", (source, key)).fetchone()
    return dict(row) if row else None


def api_problem(headers):
    token = os.getenv("PILOT_EXTENSION_TOKEN")
    if not token:
        return 503, "PILOT_EXTENSION_TOKEN is not set: run `uv run pilot extension`"
    origin = headers.get("Origin") or ""
    if origin and not origin.startswith("chrome-extension://"):
        return 403, "only the Pilot extension may call this"
    if not hmac.compare_digest(headers.get("X-Pilot-Token") or "", token):
        return 401, "bad or missing token"
    return None


def origin_ok(origin, port):
    if not origin:
        return True
    return origin in (f"http://localhost:{port}", f"http://{HOST}:{port}")


class Handler(BaseHTTPRequestHandler):
    """One thread per connection, so a browser's idle pre-connect socket (which
    sends nothing) can no longer stall every other request; the lock keeps the
    single sqlite connection to one request at a time. It is taken only after a
    request line has arrived, so an idle socket never holds it."""
    conn = None
    lock = threading.Lock()
    min_score = 65
    port = 8765
    protocol_version = "HTTP/1.0"

    def log_message(self, *args):
        pass

    def reply(self, status, payload, content_type="application/json"):
        body = payload if isinstance(payload, bytes) else str(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def error(self, status, message):
        return self.reply(status, json.dumps({"error": message}))

    def read_json(self):
        length = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(length) or b"{}")

    def do_GET(self):
        with self.lock:
            return self._get()

    def _get(self):
        try:
            parsed = urlparse(self.path)
            if parsed.path == "/":
                view = (parse_qs(parsed.query).get("view") or ["all"])[0]
                return self.reply(200, self.render_page(view),
                                  "text/html; charset=utf-8")
            if parsed.path == "/resumes":
                return self.reply(200, self.resumes_page(),
                                  "text/html; charset=utf-8")
            if parsed.path.startswith("/resumes/"):
                return self.send_resume(parsed.path[9:])
            if parsed.path.startswith("/jd/"):
                return self.send_jd(parsed.path[4:])
            if parsed.path.startswith("/api/"):
                problem = api_problem(self.headers)
                if problem:
                    return self.api_reply(problem[0], {"error": problem[1]})
                if parsed.path == "/api/health":
                    return self.api_reply(200, {"ok": True})
                if parsed.path == "/api/resume":
                    job = (parse_qs(parsed.query).get("job") or ["0"])[0]
                    return self.api_resume(job)
            return self.error(404, "not found")
        except Exception as failure:
            return self.crash(failure)

    def do_OPTIONS(self):
        origin = self.headers.get("Origin") or ""
        self.send_response(204)
        if origin.startswith("chrome-extension://"):
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Pilot-Token")
            self.send_header("Access-Control-Allow-Methods", "GET, POST")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def api_reply(self, status, payload, content_type="application/json"):
        body = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        origin = self.headers.get("Origin") or ""
        if origin.startswith("chrome-extension://"):
            self.send_header("Access-Control-Allow-Origin", origin)
        self.end_headers()
        self.wfile.write(body)

    def api_resume_path(self, job_id):
        from . import applicant, apply as applying
        facts = applicant.load()
        job = self.job(job_id) if str(job_id) not in ("", "0") else None
        job = dict(job) if job else {"id": "_extension", "company": "", "title": ""}
        path, _ = applying.resume_for(job, facts, applying.OUT / str(job["id"]))
        return job, path

    def api_resume(self, job_id):
        _, path = self.api_resume_path(job_id)
        return self.api_reply(200, path.read_bytes(), "application/pdf")

    def api_plan(self, data):
        from . import applicant, forms
        facts = applicant.load()
        job = match_job(self.conn, data.get("url"))
        fields = [f for f in (data.get("fields") or []) if isinstance(f, dict) and f.get("key")][:400]
        _, path = self.api_resume_path(job["id"] if job else 0)
        result = forms.plan(fields, facts, job or {}, resume_path=str(path))
        for entry in result["fills"]:
            if entry["concept"] == "resume":
                entry["value"] = {"download": f'/api/resume?job={job["id"] if job else 0}',
                                  "name": path.name}
        about = {k: job[k] for k in ("id", "company", "title")} if job else None
        return self.api_reply(200, {"job": about, "plan": result})

    def do_POST(self):
        with self.lock:
            return self._post()

    def _post(self):
        try:
            if self.path == "/api/plan":
                problem = api_problem(self.headers)
                if problem:
                    return self.api_reply(problem[0], {"error": problem[1]})
                return self.api_plan(self.read_json())
            if self.path not in ("/decide", "/generate"):
                return self.error(404, "not found")
            if "application/json" not in (self.headers.get("Content-Type") or ""):
                return self.error(403, "json content-type required")
            if not origin_ok(self.headers.get("Origin"), self.port):
                return self.error(403, "bad origin")
            if self.path == "/generate":
                return self.generate(self.read_json())
            return self.decide(self.read_json())
        except json.JSONDecodeError:
            return self.error(400, "bad json")
        except Exception as failure:
            return self.crash(failure)

    def crash(self, failure):
        print(f"server error: {failure!r}", flush=True)
        return self.error(500, str(failure))

    def render_page(self, view="all"):
        return render.page(
            view_sections(self.conn, self.min_score, view),
            decisions.counts(self.conn, self.min_score),
            self.min_score,
            interactive=True,
            view=view,
        )

    def job(self, raw):
        try:
            job_id = int(raw)
        except (TypeError, ValueError):
            return None
        return self.conn.execute(
            "SELECT * FROM jobs WHERE id = ?", (job_id,)
        ).fetchone()

    def send_jd(self, raw):
        row = self.job(raw)
        if row is None:
            return self.error(404, "unknown job")
        return self.reply(200, json.dumps({"jd_text": row["jd_text"] or ""}))

    def resumes_dir(self):
        from .cli import ROOT
        return Path(ROOT / "resumes")

    def resumes_page(self):
        from .cli import slug
        rows = decisions.by_status(self.conn, ("approved",))
        out = self.resumes_dir()
        items = []
        for r in rows:
            name = slug(r)
            have = (out / f"{name}.pdf").exists()
            link = (f'<a href="/resumes/{name}.pdf" target="_blank">open PDF</a>'
                    if have else "")
            label = "Regenerate" if have else "Generate"
            items.append(
                f'<li><b>{html.escape(r["company"])}</b> - {html.escape(r["title"])} '
                f'<button onclick="gen(this,{r["id"]})">{label}</button> '
                f'<span class="st">{link}</span></li>')
        body = "\n".join(items) or "<p>Nothing approved yet. Approve jobs on the main page first.</p>"
        return ("<!doctype html><meta charset=utf-8><title>Resumes</title>"
                "<style>body{font:15px system-ui;max-width:860px;margin:2em auto}"
                "li{margin:.8em 0}button{margin:0 .6em}</style>"
                '<h2>Tailored resumes for approved jobs</h2><p><a href="/">back to queue</a></p>'
                f"<ul>{body}</ul>"
                "<script>async function gen(b,id){const s=b.nextElementSibling;"
                "b.disabled=true;s.textContent='generating (about 30s)...';"
                "const r=await fetch('/generate',{method:'POST',headers:{'Content-Type':'application/json'},"
                "body:JSON.stringify({job_id:id})});const d=await r.json();b.disabled=false;"
                "if(d.error){s.textContent='failed: '+d.error;return}"
                "s.innerHTML=(d.contract&&d.contract.length?'CONTRACT WARNING: '+d.contract.join('; ')+' ':'')"
                "+'<a target=_blank href=\"/resumes/'+d.file+'\">open PDF</a>';b.textContent='Regenerate'}"
                "</script>")

    def send_resume(self, name):
        path = self.resumes_dir() / Path(name).name
        if path.suffix not in (".pdf", ".typ") or not path.is_file():
            return self.error(404, "no such resume")
        kind = "application/pdf" if path.suffix == ".pdf" else "text/plain; charset=utf-8"
        return self.reply(200, path.read_bytes(), kind)

    def generate(self, data):
        from . import contract, resume, scorer
        from .cli import compile_pdf, resume_source, slug, tailor_one
        row = self.job(data.get("job_id"))
        if row is None:
            return self.error(404, "unknown job")
        source = resume_source()
        if not source.exists():
            return self.error(500, f"resume not found: {source}")
        out = self.resumes_dir()
        out.mkdir(exist_ok=True)
        client, model = scorer.build_client()
        job = dict(row)
        _, report = tailor_one(client, model, resume.load(source), job, out,
                               log=lambda *a, **k: None)
        pdf = out / f"{slug(job)}.pdf"
        if not pdf.exists():
            return self.error(500, "typst did not produce a pdf")
        return self.reply(200, json.dumps({
            "ok": True, "file": pdf.name,
            "contract": report.get("contract", []),
            "reverted": len(report["reverted"]),
            "summary": report["summary"]}))

    def decide(self, data):
        status = data.get("status")
        if status not in decisions.STATUSES:
            return self.error(400, "unknown status")
        row = self.job(data.get("job_id"))
        if row is None:
            return self.error(404, "unknown job")
        decisions.set_status(self.conn, row["id"], status,
                             note=data.get("note"),
                             next_action_at=data.get("next_action_at"))
        counts = decisions.counts(self.conn, self.min_score)
        return self.reply(200, json.dumps({
            "ok": True,
            "counts": counts,
            "line": render.counts_line(counts, self.min_score),
        }))


def build_handler(conn, min_score, port):
    return type("BoundHandler", (Handler,),
                {"conn": conn, "min_score": min_score, "port": port})


def serve(conn, min_score, port=8765, open_browser=True):
    handler = build_handler(conn, min_score, port)
    try:
        httpd = ThreadingHTTPServer((HOST, port), handler)
    except OSError as failure:
        raise SystemExit(f"port {port} unavailable: {failure}")
    url = f"http://{HOST}:{port}/"
    print(f"serving {url}  (ctrl-c to stop)", flush=True)
    if open_browser:
        webbrowser.open(url)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("stopped", flush=True)
    finally:
        httpd.server_close()
