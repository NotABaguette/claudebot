"""Health stub for the forge-office-desk image until the Desk API (A1a) and workers exist.

    desk_stub.py api --port 8790        GET /health -> 200 {"ok": true, "stub": true, ...}; /api/* -> 503
    desk_stub.py worker --role worker   idles; writes a heartbeat file
    desk_stub.py health api|worker|recalc

The stub proves the image starts as its non-root user with the locked environment: it imports the ``desk``
package, and for recalc checks LibreOffice and the bundled Persian/Arabic fonts. It does no Desk work. Compose
replaces these commands with the real entry points when A1a and the workers land (office/deploy/README.md).
Standard library only.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import subprocess
import sys
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HEARTBEAT = "/tmp/desk-stub-heartbeat"
REQUIRED_FONTS = ("Vazirmatn", "Noto Naskh Arabic", "Noto Sans Arabic")


def _desk_imports() -> bool:
    try:
        import desk  # noqa: F401
    except Exception as e:  # pragma: no cover - reported, not raised
        print(f"cannot import desk: {e}", file=sys.stderr)
        return False
    return True


def _fonts_present() -> list[str]:
    fc = shutil.which("fc-list")
    if not fc:
        return list(REQUIRED_FONTS)
    out = subprocess.run([fc, ":", "family"], capture_output=True, text=True, timeout=20).stdout
    return [f for f in REQUIRED_FONTS if f.lower() not in out.lower()]


class _Handler(BaseHTTPRequestHandler):
    server_version = "desk-stub"

    def _send(self, code: int, body: dict) -> None:
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        if self.path == "/health":
            self._send(200, {"ok": True, "stub": True, "component": "desk-api", "note": "Desk API not built yet (A1a)"})
        else:
            self._send(503, {"error": "desk_api_stub", "message": "The Desk API is not built yet (A1a)."})

    do_POST = do_PUT = do_PATCH = do_DELETE = do_GET

    def log_message(self, fmt: str, *args: object) -> None:  # quiet; health probes every 15 s
        return


def run_api(port: int) -> int:
    if not _desk_imports():
        return 1
    httpd = ThreadingHTTPServer(("0.0.0.0", port), _Handler)
    signal.signal(signal.SIGTERM, lambda *_: (httpd.shutdown(), sys.exit(0)))
    print(f"desk-api stub on :{port} (A1a not built)", flush=True)
    httpd.serve_forever()
    return 0


def run_worker(role: str) -> int:
    if not _desk_imports():
        return 1
    stop = False

    def _stop(*_: object) -> None:
        nonlocal stop
        stop = True

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    print(f"desk-{role} stub idling (workers not built yet)", flush=True)
    while not stop:
        with open(HEARTBEAT, "w") as f:
            f.write(str(time.time()))
        time.sleep(10)
    return 0


def health(component: str) -> int:
    if component == "api":
        try:
            with urllib.request.urlopen("http://127.0.0.1:8790/health", timeout=4) as r:
                return 0 if json.load(r).get("ok") is True else 1
        except Exception as e:
            print(f"desk-api /health: {e}", file=sys.stderr)
            return 1
    try:
        age = time.time() - os.stat(HEARTBEAT).st_mtime
    except OSError:
        print("no heartbeat yet", file=sys.stderr)
        return 1
    if age > 60:
        print(f"heartbeat is {int(age)} s old", file=sys.stderr)
        return 1
    if component == "recalc":
        if not os.access(os.environ.get("SOFFICE", "/usr/bin/soffice"), os.X_OK):
            print("LibreOffice (soffice) missing", file=sys.stderr)
            return 1
        missing = _fonts_present()
        if missing:
            print(f"fonts missing: {', '.join(missing)}", file=sys.stderr)
            return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="desk_stub")
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("api")
    a.add_argument("--port", type=int, default=8790)
    w = sub.add_parser("worker")
    w.add_argument("--role", choices=["worker", "recalc"], required=True)
    h = sub.add_parser("health")
    h.add_argument("component", choices=["api", "worker", "recalc"])
    args = p.parse_args(argv)
    if args.cmd == "api":
        return run_api(args.port)
    if args.cmd == "worker":
        return run_worker(args.role)
    return health(args.component)


if __name__ == "__main__":
    sys.exit(main())
