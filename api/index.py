"""Vercel WSGI entrypoint for Rushabh Treding and Technology."""
import io
import mimetypes
import sys
import threading
from email.message import Message
from http import HTTPStatus
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import app as market_app  # noqa: E402

WEB_DIR = ROOT / "web"
_BOOT_LOCK = threading.Lock()
_BOOTED = False


def _ensure_booted():
    global _BOOTED
    if _BOOTED:
        return
    with _BOOT_LOCK:
        if not _BOOTED:
            market_app.boot()
            _BOOTED = True


def _create_wsgi_handler(method, path, headers, body_bytes):
    """Create a Handler adapter inside a function so Vercel does not mistake a module-level BaseHTTPRequestHandler subclass for the entrypoint."""
    class _WSGIHandler(market_app.Handler):
        def __init__(self):
            self.directory = str(WEB_DIR)
            self.command = method
            self.path = path
            self.request_version = "HTTP/1.1"
            self.headers = headers
            self.rfile = io.BytesIO(body_bytes)
            self.wfile = io.BytesIO()
            self._status = 200
            self._headers = []

        def send_response(self, code, message=None):
            self._status = int(code)

        def send_header(self, keyword, value):
            self._headers.append((keyword, str(value)))

        def end_headers(self):
            pass

    return _WSGIHandler()


def _parse_headers(environ):
    msg = Message()
    for key, val in environ.items():
        if key.startswith("HTTP_"):
            name = key[5:].replace("_", "-").title()
            msg[name] = val
    if environ.get("CONTENT_TYPE"):
        msg["Content-Type"] = environ["CONTENT_TYPE"]
    if environ.get("CONTENT_LENGTH"):
        msg["Content-Length"] = environ["CONTENT_LENGTH"]
    return msg


def _serve_static(path_only, start_response):
    rel = "index.html" if path_only in ("", "/") else path_only.lstrip("/")
    target = (WEB_DIR / rel).resolve()
    if not str(target).startswith(str(WEB_DIR.resolve())) or not target.is_file():
        body = b"Not Found"
        start_response("404 Not Found", [("Content-Type", "text/plain"), ("Content-Length", str(len(body)))])
        return [body]
    ctype, _ = mimetypes.guess_type(str(target))
    ctype = ctype or "application/octet-stream"
    if ctype.startswith("text/") or ctype == "application/javascript":
        ctype += "; charset=utf-8"
    data = target.read_bytes()
    start_response(
        "200 OK",
        [
            ("Content-Type", ctype),
            ("Cache-Control", "no-cache"),
            ("Content-Length", str(len(data))),
        ],
    )
    return [data]


def app(environ, start_response):
    """Standard WSGI application entrypoint for Vercel."""
    _ensure_booted()
    method = environ.get("REQUEST_METHOD", "GET").upper()
    path_only = environ.get("PATH_INFO", "/") or "/"
    query = environ.get("QUERY_STRING", "")
    from urllib.parse import parse_qsl, urlencode
    pairs = parse_qsl(query, keep_blank_values=True)
    has_rewritten_path = any(k == "__path" for k, _ in pairs)
    if has_rewritten_path or path_only in ("/api/index", "/api/index.py", "/api", "/api/") or path_only.startswith("/api/index/"):
        path_only = "/"
        kept = []
        for k, v in pairs:
            if k == "__path":
                path_only = v if v.startswith("/") else "/" + v
            else:
                kept.append((k, v))
        query = urlencode(kept)
    full_path = f"{path_only}?{query}" if query else path_only
    print(f"WSGI: {method} PATH_INFO={environ.get('PATH_INFO')!r} QS={environ.get('QUERY_STRING')!r} -> {full_path!r}", flush=True)

    # Serve static files from web/ directly
    if method in ("GET", "HEAD") and not path_only.startswith("/api/") and not (
        path_only.startswith("/broker/") and path_only.endswith("/callback")
    ):
        return _serve_static(path_only, start_response)

    # Avoid infinite SSE blocking in serverless functions
    if path_only == "/api/rt/stream":
        body = b": ping\n\n"
        start_response(
            "200 OK",
            [
                ("Content-Type", "text/event-stream"),
                ("Cache-Control", "no-cache"),
                ("Content-Length", str(len(body))),
            ],
        )
        return [body]

    try:
        length = int(environ.get("CONTENT_LENGTH") or 0)
    except ValueError:
        length = 0
    body_bytes = environ["wsgi.input"].read(length) if length > 0 and environ.get("wsgi.input") else b""

    handler = _create_wsgi_handler(method, full_path, _parse_headers(environ), body_bytes)
    if method == "POST":
        handler.do_POST()
    else:
        handler.do_GET()

    try:
        reason = HTTPStatus(handler._status).phrase
    except ValueError:
        reason = "OK"
    start_response(f"{handler._status} {reason}", handler._headers)
    return [handler.wfile.getvalue()]
