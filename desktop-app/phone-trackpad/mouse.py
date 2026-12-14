#!/usr/bin/env python3
"""Phone trackpad for the PC pointer: serves a full-screen touchpad and drives ydotool.

A phone is the pointer: open http://<PC-IP>:8791/mouse. The LG TV app (lg-tv/pc-remote) drives the
same API with relative moves, so the Magic Remote works over HDMI without extra hardware.

- Only stdlib. LAN and Tailscale listen on 0.0.0.0:8791.
- Every /api call needs the token: `Authorization: Bearer <token>` or `X-Mouse-Token: <token>`.
  Created at ~/.config/homeauto/mouse_token (32 hex, mode 600) on first run. MOUSE_TOKEN overrides it.
- ydotoold does the work (`ydotool mousemove|click|key`), so no root here.
- CORS is open for the TV app; the token is still required on every call.
- --dry-run (or MOUSE_DRY_RUN=1) prints the argv instead of touching the desktop.
"""
import argparse
import hmac
import json
import os
import secrets
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HOST, PORT = "0.0.0.0", 8791
TOKEN_FILE = Path(os.path.expanduser("~/.config/homeauto/mouse_token"))
UI_FILE = Path(__file__).with_name("mouse.html")
MAX_BODY = 4096
MAX_MOVE = 360  # pixels per event; the TV app sends 1:1 pointer steps, the phone small ones
MAX_SCROLL = 20  # wheel notches per event

BUTTONS = {"left": "0xC0", "right": "0xC1", "middle": "0xC2"}  # 0x40 down | 0x80 up
# The LG TV app runs from its own origin (file:// or app://) and calls this API cross-origin.
CORS_HEADERS = (
    ("Access-Control-Allow-Origin", "*"),
    ("Access-Control-Allow-Methods", "GET, POST, OPTIONS"),
    ("Access-Control-Allow-Headers", "Authorization, Content-Type, X-Mouse-Token"),
    ("Access-Control-Max-Age", "600"),
)
# Linux input key codes (KEY_*), not X keysyms.
KEYS = {
    "enter": 28,
    "escape": 1,
    "esc": 1,
    "backspace": 14,
    "tab": 15,
    "space": 57,
    "arrowup": 103,
    "up": 103,
    "arrowdown": 108,
    "down": 108,
    "arrowleft": 105,
    "left": 105,
    "arrowright": 106,
    "right": 106,
    "home": 102,
    "end": 107,
    "pageup": 104,
    "pagedown": 109,
    "delete": 111,
    "meta": 125,
    "super": 125,
    "ctrl": 29,
    "control": 29,
    "alt": 56,
    "shift": 42,
}


def load_token():
    """MOUSE_TOKEN, else ~/.config/homeauto/mouse_token, created 32 hex at mode 600 on first run."""
    token = os.environ.get("MOUSE_TOKEN", "").strip()
    if token:
        return token
    try:
        token = TOKEN_FILE.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        token = ""
    if not token:
        token = secrets.token_hex(16)
        TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(TOKEN_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(token + "\n")
        os.chmod(TOKEN_FILE, 0o600)
    return token


def presented_token(headers):
    auth = headers.get("Authorization") or ""
    if auth[:7].lower() == "bearer ":
        return auth[7:].strip()
    return (headers.get("X-Mouse-Token") or "").strip()


def authorized(headers, token):
    given = presented_token(headers)
    return bool(given) and hmac.compare_digest(given.encode(), token.encode())


class Limiter:
    """Token bucket per client key: a drag at 60 Hz must fit, a runaway loop must not."""

    def __init__(self, rate=240.0, burst=480.0):
        self.rate, self.burst = float(rate), float(burst)
        self.lock = threading.Lock()
        self.state = {}

    def take(self, key, now=None):
        now = time.monotonic() if now is None else now
        with self.lock:
            level, last = self.state.get(key, (self.burst, now))
            level = min(self.burst, level + (now - last) * self.rate)
            self.state[key] = (level - 1.0, now)
            return level >= 1.0


def clamp(value, limit):
    return max(-limit, min(limit, value))


def as_int(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("number expected")
    if value != value or value in (float("inf"), float("-inf")):
        raise ValueError("number expected")
    return int(round(value))


def build_move(dx, dy):
    dx, dy = clamp(as_int(dx), MAX_MOVE), clamp(as_int(dy), MAX_MOVE)
    return ["ydotool", "mousemove", "-x", str(dx), "-y", str(dy)]


def build_click(button):
    code = BUTTONS.get(str(button).lower())
    if code is None:
        raise ValueError("unknown button")
    return ["ydotool", "click", code]


def build_scroll(dy):
    dy = clamp(as_int(dy), MAX_SCROLL)
    return ["ydotool", "mousemove", "-w", "-y", str(dy)]


def build_key(name):
    code = KEYS.get(str(name).lower())
    if code is None:
        raise ValueError("unknown key")
    return ["ydotool", "key", f"{code}:1", f"{code}:0"]


def run(argv, dry_run=False):
    """Run ydotool with an argv list (never a shell). True if it worked."""
    if dry_run:
        print("dry-run:", " ".join(argv), flush=True)
        return True
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired) as exc:
        print(f"ydotool failed: {exc}", file=sys.stderr, flush=True)
        return False
    if proc.returncode != 0:
        detail = (proc.stderr or "").strip().splitlines()
        print(f"ydotool rc={proc.returncode}: {detail[-1] if detail else ''}", file=sys.stderr, flush=True)
        return False
    return True


class Handler(BaseHTTPRequestHandler):
    server_version = "homeauto-mouse"
    protocol_version = "HTTP/1.1"

    # -- responses -------------------------------------------------------------------------------

    def send_json(self, code, payload):
        body = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for name, value in CORS_HEADERS:
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def send_page(self):
        try:
            body = UI_FILE.read_bytes()
        except OSError:
            self.send_json(500, {"error": "mouse.html is missing"})
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
            "connect-src 'self'; img-src data:; base-uri 'none'; form-action 'none'",
        )
        self.end_headers()
        self.wfile.write(body)

    def read_json(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            raise ValueError("bad content-length")
        if length <= 0:
            raise ValueError("empty body")
        if length > MAX_BODY:
            raise ValueError("body too large")
        raw = self.rfile.read(length)
        try:
            body = json.loads(raw)
        except (json.JSONDecodeError, UnicodeDecodeError):
            raise ValueError("malformed JSON")
        if not isinstance(body, dict):
            raise ValueError("object expected")
        return body

    # -- routing ---------------------------------------------------------------------------------

    def do_OPTIONS(self):
        # The TV app sends application/json with an Authorization header, so the browser preflights.
        self.send_response(204)
        self.send_header("Content-Length", "0")
        for name, value in CORS_HEADERS:
            self.send_header(name, value)
        self.end_headers()

    def do_GET(self):
        path = self.path.split("?")[0]
        if path in ("/mouse", "/mouse/"):
            self.send_page()
        elif path == "/favicon.ico":
            self.send_response(204)
            self.send_header("Content-Length", "0")
            self.end_headers()
        elif path == "/api/ping":
            if not self.authed():
                return
            self.send_json(200, {"ok": True})
        elif path.startswith("/api/"):
            self.send_json(405, {"error": "POST expected"})
        else:
            self.send_json(404, {"error": "not found"})

    def do_POST(self):
        path = self.path.split("?")[0]
        if not path.startswith("/api/"):
            self.close_connection = True  # the body is not read, so this connection is spent
            self.send_json(404, {"error": "not found"})
            return
        if not self.authed():
            return
        if not self.server.limiter.take(presented_token(self.headers) or "anon"):
            self.close_connection = True
            self.send_json(429, {"error": "too fast"})
            return
        try:
            body = self.read_json()
            argv = self.dispatch(path, body)
        except ValueError as exc:
            self.close_connection = True
            self.send_json(400, {"error": str(exc)})
            return
        if argv is None:
            self.close_connection = True
            self.send_json(404, {"error": "not found"})
            return
        self.server.sent.append(argv)
        if not run(argv, self.server.dry_run):
            self.send_json(503, {"error": "ydotool failed"})
            return
        self.send_json(200, {"ok": True})

    def dispatch(self, path, body):
        if path == "/api/move":
            return build_move(body.get("dx", 0), body.get("dy", 0))
        if path == "/api/click":
            return build_click(body.get("button", "left"))
        if path == "/api/scroll":
            return build_scroll(body.get("dy", 0))
        if path == "/api/key":
            return build_key(body.get("key", ""))
        return None

    def authed(self):
        if authorized(self.headers, self.server.token):
            return True
        # No body is read on a rejected request, so the connection cannot be reused.
        self.close_connection = True
        self.send_json(401, {"error": "bad or missing token"})
        return False

    # -- logging ---------------------------------------------------------------------------------

    def log_message(self, fmt, *args):
        # Path and status only: never headers, so the token cannot reach the journal.
        text = fmt % args
        print(f"{time.strftime('%H:%M:%S')} {text}", file=sys.stderr, flush=True)


def make_server(port=PORT, token=None, dry_run=False, rate=240.0, burst=480.0, host=HOST):
    server = ThreadingHTTPServer((host, port), Handler)
    server.daemon_threads = True
    server.token = token or load_token()
    server.dry_run = dry_run or bool(os.environ.get("MOUSE_DRY_RUN"))
    server.limiter = Limiter(rate=rate, burst=burst)
    server.sent = []
    return server


def main():
    parser = argparse.ArgumentParser(description="Phone trackpad for the PC pointer (ydotool).")
    parser.add_argument("--port", type=int, default=int(os.environ.get("MOUSE_PORT", PORT)))
    parser.add_argument("--dry-run", action="store_true", help="log the ydotool argv instead of running it")
    args = parser.parse_args()
    server = make_server(port=args.port, dry_run=args.dry_run)
    print(
        f"mouse on http://0.0.0.0:{args.port}/mouse (token {TOKEN_FILE}"
        f"{', dry run' if server.dry_run else ''})",
        file=sys.stderr,
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
