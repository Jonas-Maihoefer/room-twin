from __future__ import annotations

import argparse
import json
import logging
import mimetypes
import shutil
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .artifacts import Inspector, MAX_TEXT_BYTES
from .runs import RunCatalog

LOGGER = logging.getLogger("pipeline_inspector")
HERE = Path(__file__).parent
STATIC = HERE / "static"


def handler_for(catalog: RunCatalog):
    class Handler(BaseHTTPRequestHandler):
        server_version = "RoomTwinInspector/0.2"

        def log_request(self, code="-", size="-"):
            # BaseHTTPRequestHandler passes an actual response status here.
            # Do not log request targets, which may contain local run details.
            LOGGER.info("HTTP response %s", code)

        def log_message(self, fmt, *args):
            # Suppress the default request-target and error text logging. The
            # status-only log_request above is the privacy-safe access log.
            return

        def send_bytes(self, status: int, body: bytes, content_type: str):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self' https://cdn.jsdelivr.net 'sha256-PJuPofc3VlYWTUNXN9BXKt1IhI2wg5qUvxVGhJE5x5k='; connect-src 'self' blob:; object-src 'none'; base-uri 'none'")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            parsed = urlparse(self.path)
            path = parsed.path
            query = parse_qs(parsed.query)
            if path == "/api/runs":
                try:
                    runs = catalog.refresh()
                    body = json.dumps({"runs": runs, "default": runs[0]["id"] if runs else None}, separators=(",", ":")).encode()
                    self.send_bytes(200, body, "application/json; charset=utf-8")
                except (OSError, ValueError, RuntimeError) as exc:
                    LOGGER.error("GET /api/runs failed (%s)", type(exc).__name__)
                    self.send_bytes(503, b'{"error":"Run discovery failed; see inspector console for details."}', "application/json")
                return
            if path == "/api/state":
                try:
                    selected = query.get("run", [None])[0]
                    found = catalog.inspector(selected)
                    if found is None:
                        self.send_bytes(200, b'{"run":null,"objects":[],"counts":{"objects":0,"references":0,"assets3d":0,"confirmed":0},"stages":{},"room":null}', "application/json; charset=utf-8")
                        return
                    inspector, entry = found
                    data = inspector.snapshot()
                    data["run"] = entry
                    body = json.dumps(data, separators=(",", ":")).encode()
                    self.send_bytes(200, body, "application/json; charset=utf-8")
                except (OSError, ValueError, RuntimeError) as exc:
                    LOGGER.error("GET /api/state failed (%s)", type(exc).__name__)
                    self.send_bytes(503, b'{"error":"Run state could not be read; see inspector console for details."}', "application/json")
                return
            if path.startswith("/artifact/"):
                selected = query.get("run", [None])[0]
                found = catalog.inspector(selected)
                if found is None:
                    LOGGER.warning("Artifact request rejected: selected run is unavailable")
                    self.send_error(404); return
                inspector, _entry = found
                file = inspector.artifact(path.removeprefix("/artifact/"))
                if file is None:
                    LOGGER.info("Artifact request rejected: artifact is unknown, changed, or missing")
                    self.send_error(404); return
                artifact_path, item = file
                etag = '"' + item["revision"] + '"'
                if self.headers.get("If-None-Match") == etag:
                    self.send_response(304); self.send_header("ETag", etag); self.end_headers(); return
                ext = artifact_path.suffix.lower()
                if ext in {".json", ".txt", ".md", ".py"}:
                    try:
                        data = artifact_path.read_bytes()
                        if len(data) > MAX_TEXT_BYTES: self.send_error(413); return
                        data.decode("utf-8")
                        if ext == ".json": json.loads(data)
                    except (OSError, UnicodeError, ValueError) as exc:
                        LOGGER.error("Artifact response failed (%s)", type(exc).__name__)
                        self.send_error(409); return
                    mime = "application/json; charset=utf-8" if ext == ".json" else "text/plain; charset=utf-8"
                    self.send_bytes(200, data, mime)
                    return
                # Stream binary files in chunks so a large GLB is never duplicated in server memory.
                try:
                    if inspector.artifact(item["id"]) is None: self.send_error(409); return
                    handle = artifact_path.open("rb")
                    current = handle.fstat() if hasattr(handle, "fstat") else None
                except (OSError, ValueError) as exc:
                    LOGGER.error("Artifact stream could not be opened (%s)", type(exc).__name__)
                    try: handle.close()
                    except Exception: pass
                    self.send_error(409); return
                try:
                    info = artifact_path.stat()
                    if info.st_size != item["size"] or info.st_mtime_ns != item["mtime"]:
                        self.send_error(409); return
                    self.send_response(200)
                    self.send_header("Content-Type", mimetypes.types_map.get(ext, "application/octet-stream"))
                    self.send_header("X-Content-Type-Options", "nosniff")
                    self.send_header("Cache-Control", "no-cache")
                    self.send_header("ETag", etag)
                    self.send_header("Content-Length", str(item["size"]))
                    self.end_headers()
                    shutil.copyfileobj(handle, self.wfile, length=1024 * 1024)
                except (OSError, ConnectionError):
                    LOGGER.error("Artifact stream was interrupted")
                finally:
                    handle.close()
                return
            if path == "/" or path == "/index.html":
                file = STATIC / "index.html"
            elif path in {"/app.js", "/styles.css"}:
                file = STATIC / path[1:]
            else:
                self.send_error(404); return
            try: body = file.read_bytes()
            except OSError: self.send_error(404); return
            self.send_bytes(200, body, mimetypes.types_map.get(file.suffix, "text/plain"))

        def do_POST(self):
            self.send_error(405)

        do_PUT = do_POST
        do_DELETE = do_POST

    return Handler


def main(argv=None):
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    parser = argparse.ArgumentParser(description="Read-only LiteReality-Agent run inspector")
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--run-dir", help="Inspect one existing scan/run output directory")
    target.add_argument("--runs-root", help="Discover and select run directories below this folder")
    parser.add_argument("--host", default="127.0.0.1", help="Bind address (default: localhost only)")
    parser.add_argument("--port", type=int, default=8080)
    args = parser.parse_args(argv)
    root = args.runs_root or args.run_dir
    try: catalog = RunCatalog(root)
    except (OSError, ValueError) as exc: parser.error(str(exc))
    if args.host not in {"127.0.0.1", "localhost", "::1"}: parser.error("only loopback bind addresses are permitted")
    server = ThreadingHTTPServer((args.host, args.port), handler_for(catalog))
    print("Room Twin Pipeline Inspector\n")
    print(f"Watching: {catalog.root}\nRead-only mode\nRun selection: enabled\nViewer: http://{args.host}:{server.server_port}", flush=True)
    try: server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt: pass
    finally: server.server_close()
    return 0
