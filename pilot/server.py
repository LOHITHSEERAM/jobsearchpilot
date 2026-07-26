import json
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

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


def origin_ok(origin, port):
    if not origin:
        return True
    return origin in (f"http://localhost:{port}", f"http://{HOST}:{port}")


class Handler(BaseHTTPRequestHandler):
    conn = None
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
        try:
            parsed = urlparse(self.path)
            if parsed.path == "/":
                view = (parse_qs(parsed.query).get("view") or ["all"])[0]
                return self.reply(200, self.render_page(view),
                                  "text/html; charset=utf-8")
            if parsed.path.startswith("/jd/"):
                return self.send_jd(parsed.path[4:])
            return self.error(404, "not found")
        except Exception as failure:
            return self.crash(failure)

    def do_POST(self):
        try:
            if self.path != "/decide":
                return self.error(404, "not found")
            if "application/json" not in (self.headers.get("Content-Type") or ""):
                return self.error(403, "json content-type required")
            if not origin_ok(self.headers.get("Origin"), self.port):
                return self.error(403, "bad origin")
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
        httpd = HTTPServer((HOST, port), handler)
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
