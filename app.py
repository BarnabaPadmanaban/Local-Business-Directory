import json
import mimetypes
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

from server.api import APIError, UPLOADS_DIR, handle_api_request
from server.db import BASE_DIR, init_db

STATIC_DIR = BASE_DIR / "static"
STATIC_DIR.mkdir(parents=True, exist_ok=True)

mimetypes.add_type("image/svg+xml", ".svg")
mimetypes.add_type("application/javascript", ".js")
mimetypes.add_type("text/css", ".css")
mimetypes.add_type("image/webp", ".webp")


class DirectoryRequestHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args) -> None:
        # Clean concise logging
        sys.stderr.write(f"[HTTP] {self.address_string()} - {format % args}\n")

    def _send_json(self, status: int, payload: dict, extra_headers: list[tuple[str, str]] | None = None) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra_headers or []):
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _serve_file(self, base_dir: Path, rel_path: str) -> None:
        safe_rel = unquote(rel_path).lstrip("/")
        target = (base_dir / safe_rel).resolve()
        try:
            target.relative_to(base_dir.resolve())
        except ValueError:
            self.send_error(403, "Forbidden")
            return

        if not target.is_file():
            self.send_error(404, "File not found")
            return

        mime, _ = mimetypes.guess_type(str(target))
        content_type = mime or "application/octet-stream"
        if content_type.startswith("text/") or content_type in ("application/javascript", "image/svg+xml"):
            content_type = f"{content_type}; charset=utf-8"

        data = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(data)

    def _handle_api(self, method: str) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        if length > 10 * 1024 * 1024:
            self._send_json(413, {"error": "Payload too large"})
            return
        body = self.rfile.read(length) if length > 0 else b""
        try:
            status, payload, extra_headers = handle_api_request(method, self.path, self.headers, body)
            self._send_json(status, payload, extra_headers)
        except APIError as err:
            self._send_json(err.status, {"error": err.message})
        except Exception as exc:
            sys.stderr.write(f"[ERROR] {method} {self.path}: {exc}\n")
            self._send_json(500, {"error": "Internal server error"})

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        if path.startswith("/api/"):
            self._handle_api("GET")
            return
        if path.startswith("/static/"):
            self._serve_file(STATIC_DIR, path[len("/static/"):])
            return
        if path.startswith("/uploads/"):
            self._serve_file(UPLOADS_DIR, path[len("/uploads/"):])
            return
        # Serve SPA entry point for root or client-side routes
        self._serve_file(STATIC_DIR, "index.html")

    def do_POST(self) -> None:
        if self.path.startswith("/api/"):
            self._handle_api("POST")
        else:
            self._send_json(405, {"error": "Method not allowed"})

    def do_PUT(self) -> None:
        if self.path.startswith("/api/"):
            self._handle_api("PUT")
        else:
            self._send_json(405, {"error": "Method not allowed"})

    def do_PATCH(self) -> None:
        if self.path.startswith("/api/"):
            self._handle_api("PATCH")
        else:
            self._send_json(405, {"error": "Method not allowed"})

    def do_DELETE(self) -> None:
        if self.path.startswith("/api/"):
            self._handle_api("DELETE")
        else:
            self._send_json(405, {"error": "Method not allowed"})


def main() -> None:
    init_db()
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8000"))
    server = ThreadingHTTPServer((host, port), DirectoryRequestHandler)
    print(f"Block & Quad Local Business Directory running at http://{host}:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down server...")
        server.server_close()


if __name__ == "__main__":
    main()
