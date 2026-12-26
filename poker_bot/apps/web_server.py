"""A small web server for pages that only this computer can use. Standard library only."""

import json
import os
import sys
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PAGE_FILES = {  # address: (file in the app's page folder, content type)
    "/": ("index.html", "text/html; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
}
MAX_REQUEST = 100_000  # bytes
BAD_REQUEST = (ValueError, KeyError, TypeError, IndexError, AttributeError, OSError)


class PageHandler(BaseHTTPRequestHandler):
    """Serves an app's page. Subclasses add get_data() and post_data() for its API."""

    page_folder = None  # set by the subclass

    def get_data(self, path):
        """The reply to GET /api/..., or None if there is no such address."""

    def post_data(self, path, message):
        """The reply to POST /api/... Raise one of BAD_REQUEST to refuse it."""
        raise NotImplementedError

    def do_GET(self):
        if not self._from_this_computer():
            return
        if self.path in PAGE_FILES:
            name, kind = PAGE_FILES[self.path]
            return self._send((self.page_folder / name).read_bytes(), kind)
        data = self.get_data(self.path)
        if data is None:
            return self._send_json(dict(error="not found"), 404)
        self._send_json(data)

    def do_POST(self):
        if not self._from_this_computer():
            return
        if self.headers.get("Content-Type") != "application/json":
            return self._send_json(dict(error="JSON only"), 415)
        try:
            size = int(self.headers.get("Content-Length") or 0)
            if size > MAX_REQUEST:
                raise ValueError("too large")
            self._send_json(self.post_data(self.path, json.loads(self.rfile.read(size))))
        except BAD_REQUEST as error:
            self._send_json(dict(error=str(error)), 400)

    def _from_this_computer(self):
        """Other websites must not be able to reach the app through the browser."""
        port = self.server.server_port
        if self.headers.get("Host") in (f"127.0.0.1:{port}", f"localhost:{port}"):
            return True
        self._send_json(dict(error="forbidden"), 403)
        return False

    def _send_json(self, data, code=200):
        self._send(json.dumps(data).encode(), "application/json", code)

    def _send(self, body, kind, code=200):
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass  # keep the terminal quiet


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = os.name != "nt"  # on Windows this would let two copies share a port

    def handle_error(self, *args):
        # Reloading the page drops its request, which is not worth a traceback.
        if not isinstance(sys.exc_info()[1], ConnectionError):
            super().handle_error(*args)


def add_server_arguments(parser, port):
    parser.add_argument("--port", type=int, default=port)
    parser.add_argument(
        "--no-browser", action="store_true", help="do not open the page automatically"
    )


def serve(app_name, handler, args, note=""):
    """Run until Ctrl+C."""
    try:
        server = _Server(("127.0.0.1", args.port), handler)
    except OSError:
        sys.exit(
            f"Port {args.port} is busy. Is {app_name} already open? "
            f"Otherwise try --port {args.port + 1}"
        )
    url = f"http://127.0.0.1:{args.port}"
    print(f"{app_name} is running at {url}{note}\nPress Ctrl+C to stop.", flush=True)
    if not args.no_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
