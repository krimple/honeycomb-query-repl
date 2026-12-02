"""A tiny stand-in for the Honeycomb API, for tests and local demos."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

DATASETS = [{"slug": "web", "name": "Web"}, {"slug": "worker-jobs", "name": "worker-jobs"}]
COLUMNS = {
    "web": [
        {"key_name": "duration_ms", "type": "float"},
        {"key_name": "http.status_code", "type": "integer"},
        {"key_name": "service.name", "type": "string"},
        {"key_name": "name", "type": "string"},
        {"key_name": "secret", "type": "string", "hidden": True},
    ],
    "worker-jobs": [{"key_name": "job.kind", "type": "string"}],
}
RESULTS = [
    {"service.name": "api", "COUNT": 12873, "P99(duration_ms)": 857.0309715273646},
    {"service.name": "web", "COUNT": 4021, "P99(duration_ms)": 120.5},
    {"service.name": None, "COUNT": 3, "P99(duration_ms)": 1.0},
]


class FakeHoneycomb:
    def __init__(self):
        self.requests: list[tuple[str, str, dict | None]] = []
        self.polls_before_complete = 1
        self.fail_with: tuple[int, dict] | None = None
        outer = self
        polls: dict[str, int] = {}

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, status, payload):
                body = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _handle(self, method):
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n)) if n else None
                outer.requests.append((method, self.path, body))
                if self.headers.get("X-Honeycomb-Team") != "key":
                    return self._send(401, {"error": "unknown API key"})
                if outer.fail_with and self.path.startswith("/1/queries"):
                    return self._send(*outer.fail_with)
                p = self.path.split("/")
                if self.path == "/1/auth":
                    return self._send(200, {"team": {"slug": "acme"}, "environment": {"slug": "prod"}})
                if self.path == "/1/datasets":
                    return self._send(200, DATASETS)
                if p[2] == "columns":
                    if p[3] == "__all__":
                        return self._send(404, {"error": "columns need a dataset"})
                    return self._send(200, COLUMNS.get(p[3], []))
                if p[2] == "derived_columns":
                    return self._send(200, [{"alias": "is_error"}] if p[3] in ("web", "__all__") else [])
                if p[2] == "queries" and method == "POST":
                    return self._send(200, {"id": "q1", **body})
                if p[2] == "query_results" and method == "POST":
                    return self._send(201, {"id": "r1"})
                if p[2] == "query_results":
                    polls["r1"] = polls.get("r1", 0) + 1
                    if polls["r1"] <= outer.polls_before_complete:
                        return self._send(200, {"id": "r1", "complete": False})
                    return self._send(
                        200,
                        {
                            "id": "r1",
                            "complete": True,
                            "data": {"results": [{"data": r} for r in RESULTS]},
                            "links": {"query_url": "https://ui.honeycomb.io/acme/r1"},
                        },
                    )
                self._send(404, {"error": "not found"})

            def do_GET(self):
                self._handle("GET")

            def do_POST(self):
                self._handle("POST")

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()


if __name__ == "__main__":  # python tests/fake_honeycomb.py -> prints URL and serves forever
    import time

    s = FakeHoneycomb()
    print(s.url, flush=True)
    while True:
        time.sleep(3600)
