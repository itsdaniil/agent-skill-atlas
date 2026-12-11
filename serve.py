"""Serve Skill Atlas on the local machine."""

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from threading import Lock

from collect import snapshot

HOST = "127.0.0.1"
ASSETS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/vendor/ui-sdk.js": ("vendor/ui-sdk.js", "text/javascript; charset=utf-8"),
    "/vendor/ui-sdk.css": ("vendor/ui-sdk.css", "text/css; charset=utf-8"),
    "/vendor/fonts.css": ("vendor/fonts.css", "text/css; charset=utf-8"),
}
for font in (
    "ibm-plex-mono-400", "ibm-plex-mono-500", "ibm-plex-sans",
    "instrument-serif-400", "instrument-serif-400-italic",
):
    for subset in ("latin", "latin-ext"):
        name = f"vendor/fonts/{font}-{subset}.woff2"
        ASSETS[f"/{name}"] = (name, "font/woff2")

CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
    "style-src-attr 'unsafe-inline'; font-src 'self'; img-src data:; "
    "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)


def make_server(port, home, include_usage):
    root = Path(__file__).resolve().parent
    assets = {url: (mime, (root / name).read_bytes()) for url, (name, mime) in ASSETS.items()}
    scan_lock = Lock()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def end_headers(self):
            self.send_header("Content-Security-Policy", CSP)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "no-store")
            super().end_headers()

        def send_body(self, mime, body):
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            port = self.server.server_port
            host = HOST if port == 80 else f"{HOST}:{port}"
            if self.headers.get_all("Host") != [host]:
                self.send_error(403)
                return
            if self.path in assets:
                self.send_body(*assets[self.path])
            elif self.path != "/api/data":
                self.send_error(404)
            elif self.headers.get_all("X-Skill-Atlas") != ["1"]:
                self.send_error(403)
            else:
                with scan_lock:
                    data = snapshot(home, include_usage)
                self.send_body("application/json", json.dumps(data).encode("utf-8"))

    return ThreadingHTTPServer((HOST, port), Handler)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=4737, help="local port (default: 4737)")
    parser.add_argument("--usage", action="store_true", help="include skill use from local session logs")
    args = parser.parse_args()
    if not 0 <= args.port <= 65535:
        parser.error("--port must be between 0 and 65535")
    try:
        server = make_server(args.port, Path.home(), args.usage)
    except OSError as error:
        parser.exit(1, f"Could not start Skill Atlas: {error}\n")
    with server:
        print(f"Open http://{HOST}:{server.server_port}/ (Ctrl+C to stop)", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
