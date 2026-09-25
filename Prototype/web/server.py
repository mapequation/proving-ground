"""Infomap Validation Platform — web backend.

Serves the static form in index.html and exposes a single JSON endpoint
that runs the same trial logic as the desktop app (see ../core.py). Uses
only the standard library so it needs no extra installs.

Run with:  python server.py [port]
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core import run_trials  # noqa: E402

STATIC_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_PORT = 8000


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):  # quieter default logging
        sys.stderr.write(f"{self.address_string()} - {format % args}\n")

    def do_GET(self) -> None:
        path = "/index.html" if self.path == "/" else self.path
        local_path = os.path.join(STATIC_DIR, path.lstrip("/"))
        if not os.path.abspath(local_path).startswith(STATIC_DIR) or not os.path.isfile(
            local_path
        ):
            self.send_error(404, "Not found")
            return

        content_type = "text/html" if local_path.endswith(".html") else "application/octet-stream"
        with open(local_path, "rb") as f:
            body = f.read()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:
        if self.path != "/api/run":
            self.send_error(404, "Not found")
            return

        length = int(self.headers.get("Content-Length", 0))
        try:
            payload = json.loads(self.rfile.read(length))
            results = self._run_networks(payload["networks"], int(payload["num_trials"]))
            self._send_json(200, {"results": results})
        except Exception as exc:
            self._send_json(400, {"error": str(exc)})

    def _run_networks(self, networks: list[dict], num_trials: int) -> dict:
        results = {}
        for network in networks:
            name = network["name"]
            content = network["content"]
            fd, temp_path = tempfile.mkstemp(suffix=os.path.splitext(name)[1] or ".net")
            try:
                with os.fdopen(fd, "w") as f:
                    f.write(content)
                results[name] = run_trials(temp_path, num_trials).to_dict()
            finally:
                os.remove(temp_path)
        return results

    def _send_json(self, status: int, data: dict) -> None:
        body = json.dumps(data).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def main() -> None:
    port = int(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_PORT
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"Infomap Validation Platform running at http://127.0.0.1:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.shutdown()


if __name__ == "__main__":
    main()
