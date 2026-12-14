"""Local HTTP server (in a thread) that simulates the report receiver: GET /challenge delivers an ALTCHA v2 challenge
from
the altcha-lib vectors and POST /reports validates it (that the payload solves that challenge) and responds with the
requested status."""
from __future__ import annotations

import base64
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

VECTORS_PATH = Path(__file__).parent / "fixtures" / "altcha_v2_vectors.json"


def load_vectors() -> dict[str, Any]:
    return json.loads(VECTORS_PATH.read_text())


class ReportServer:
    """Saves each received report in `reports`; `status` is what POST /reports answers (201 by default)."""

    def __init__(self, challenge_name: str = "sha256_cost_100", status: int = 201) -> None:
        self.challenge = load_vectors()["cases"][challenge_name]["challenge"]
        self.status = status
        self.reports: list[dict[str, Any]] = []
        self.challenge_requests = 0
        server = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_arguments) -> None:
                pass

            def reply(self, status: int, body: dict[str, Any]) -> None:
                encoded = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)

            def do_GET(self) -> None:
                if self.path != "/api/challenge":
                    self.reply(404, {"error": "not_found"})
                    return
                server.challenge_requests += 1
                self.reply(200, server.challenge)

            def do_POST(self) -> None:
                if self.path != "/api/reports":
                    self.reply(404, {"error": "not_found"})
                    return
                report = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if server.status != 201:
                    self.reply(server.status,
                               {"error": {403: "captcha", 429: "rate_limited"}.get(server.status, "error")})
                    return
                payload = json.loads(base64.b64decode(report["altcha"]))
                if payload["challenge"] != server.challenge:
                    self.reply(403, {"error": "captcha"})
                    return
                server.reports.append(report)
                self.reply(201, {"id": f"R-{len(server.reports)}"})

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.httpd.server_address[1]}/api"

    def start(self) -> ReportServer:
        self.thread.start()
        return self

    def stop(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join()
