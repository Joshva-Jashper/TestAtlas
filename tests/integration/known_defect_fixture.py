"""Independent reference application and deliberate runtime faults for acceptance only."""

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

FIXTURE = Path(__file__).parents[1] / "fixtures" / "known-defects"
SENTINEL = "private-response-value-not-for-test-output"


def reference_sources():
    return {
        "public/form.html": (FIXTURE / "form.html").read_text(),
        "public/select.html": (FIXTURE / "select.html").read_text(),
        "openapi.json": (FIXTURE / "openapi.json").read_text(),
    }


def cases():
    return json.loads((FIXTURE / "cases.json").read_text())


def fixture_server():
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            variant = self.server.variant
            if self.path == "/api/profile":
                body = {"id": 7, "state": "ready", "total": 42, "private_note": SENTINEL}
                if variant == "api_missing_id":
                    del body["id"]
                elif variant == "api_wrong_type":
                    body["id"] = True
                elif variant == "api_wrong_state":
                    body["state"] = "broken"
                elif variant == "unasserted_total":
                    body["total"] = 41
                raw = b"not-json" if variant == "api_invalid_json" else json.dumps(body).encode()
                self.send_response(500 if variant == "api_status" else 200)
                self.send_header("Content-Type", "application/json")
            elif self.path in {"/form.html", "/select.html"}:
                html = (FIXTURE / self.path.removeprefix("/")).read_text()
                script = ""
                if self.path == "/form.html" and variant in {"form_reset", "checkbox_opt_in"}:
                    edit = (
                        "document.getElementById('name').value='';"
                        if variant == "form_reset"
                        else "document.getElementById('updates').checked=true;"
                    )
                    script = (
                        "document.getElementById('email').addEventListener('input',()=>{"
                        + edit
                        + "});"
                    )
                elif self.path == "/select.html" and variant == "select_reset":
                    script = (
                        "document.getElementById('country').onchange=function(){this.value='';};"
                    )
                # The source analyzer never sees runtime fault scripts.
                raw = html.replace("</body>", "<script>" + script + "</script></body>").encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
            else:
                self.send_response(404)
                raw = b"not-found"
            self.end_headers()
            self.wfile.write(raw)

        def do_POST(self):
            self.server.submissions.append(self.path)
            self.send_response(400)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.variant = "healthy"
    server.submissions = []
    return server
