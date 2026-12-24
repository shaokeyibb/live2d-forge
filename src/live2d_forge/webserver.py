"""Serves the built viewer page and local model files to a browser on this machine, from inside this process."""

from __future__ import annotations

import json
import mimetypes
import secrets
import shutil
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

from .errors import ForgeError
from .model import catalogue

TYPES = {".js": "text/javascript", ".json": "application/json", ".html": "text/html; charset=utf-8", ".frag": "text/plain", ".vert": "text/plain"}


class ViewerServer:
    """/fs/<token>/<absolute path> gives a file, /files/<token>/<model3.json> lists that model's expressions and
    motions. That reaches any file this user can read, so the token (new for every server) keeps
    other pages and programs from using it. Bound to 127.0.0.1 only."""

    def __init__(self, page: Path, core: Path, port: int = 0) -> None:
        token = self.token = secrets.token_urlsafe(16)

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_GET(self) -> None:
                path = unquote(urlsplit(self.path).path)
                if path.startswith((f"/fs/{token}/", f"/files/{token}/")):
                    kind, rest = path[1:].split(f"/{token}/", 1)
                    # Windows paths start with a drive letter, others with the slash the URL carries.
                    target = Path(rest if rest[1:2] == ":" else "/" + rest.lstrip("/"))
                    if kind == "files" and target.name.endswith(".model3.json") and target.is_file():
                        self.send_listing(target)
                        return
                else:
                    root, relative = (core, path[len("/Core/"):]) if path.startswith("/Core/") else (page, path.lstrip("/") or "index.html")
                    target = (root / relative).resolve()
                    if not target.is_relative_to(root.resolve()):
                        target = Path()
                if not target.is_file():
                    self.send_error(404)
                    return
                with target.open("rb") as file:
                    self.send_response(200)
                    self.send_header("Content-Type", TYPES.get(target.suffix.lower()) or mimetypes.guess_type(target.name)[0] or "application/octet-stream")
                    self.send_header("Content-Length", str(target.stat().st_size))
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    try:
                        shutil.copyfileobj(file, self.wfile)
                    except ConnectionError:
                        self.close_connection = True

            def send_listing(self, model3: Path) -> None:
                try:
                    body = json.dumps(catalogue(model3)).encode()
                except ForgeError as error:
                    self.send_error(500, error.code)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_args) -> None:
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self._server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self._server.server_address[1]}"
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def page_url(self, **query: str) -> str:
        return f"{self.url}/?token={self.token}" + "".join(f"&{k}={quote(v)}" for k, v in query.items())

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()
