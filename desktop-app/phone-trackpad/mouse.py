#!/usr/bin/env python3
"""Phone or TV pointer for the PC: serves a full-screen touchpad and drives ydotool.

Open http://<PC-IP>:8791/mouse on a phone, or use the LG TV app (lg-tv/pc-remote) so the Magic Remote
moves the pointer by absolute position on the TV display.

- Only stdlib. LAN and Tailscale listen on 0.0.0.0:8791.
- Every /api call needs the token: `Authorization: Bearer <token>` or `X-Mouse-Token: <token>`.
  Created at ~/.config/homeauto/mouse_token (32 hex, mode 600) on first run. MOUSE_TOKEN overrides it.
- ydotoold does the work (`ydotool mousemove|click|key`) for relative moves, clicks and keys.
- /api/abs positions the TV pointer inside one display (MOUSE_SCREEN, default HDMI-A-1) through a
  uinput absolute pointer (/dev/uinput must be writable by this user, as it is for ydotool).
- --dry-run (or MOUSE_DRY_RUN=1) prints the argv instead of touching the desktop.
"""
import argparse
import atexit
import fcntl
import hmac
import json
import os
import secrets
import struct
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
DEFAULT_SCREEN = "HDMI-A-1"  # TV display for /api/abs; MOUSE_SCREEN overrides it
GEOMETRY_TTL = 5.0            # seconds; the display layout rarely changes
ABS_MAX = 65535               # uinput absolute axis range; compositors map it over the desktop
FALLBACK_GEOMETRY = {"x": 0, "y": 0, "width": 1920, "height": 1080, "total_w": 1920, "total_h": 1080}
BIG_CURSOR = 64        # px while the TV remote is moving the pointer; MOUSE_BIG_CURSOR=0 disables
CURSOR_IDLE = 45.0     # seconds without a TV move before the cursor size is restored
CURSOR_STATE = Path(os.path.expanduser("~/.config/homeauto/cursor_size"))  # normal size saved while enlarged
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


class AbsPointer:
    """uinput pointer with absolute axes.

    KWin maps ABS_X/ABS_Y 0..65535 linearly over the whole logical desktop bounding box, so callers
    pass desktop-normalized values (map_abs), not output-local pixels.
    """

    EV_SYN, EV_KEY, EV_ABS = 0, 1, 3
    SYN_REPORT, BTN_LEFT = 0, 0x110
    ABS_X, ABS_Y = 0, 1
    UI_SET_EVBIT = 0x40045564
    UI_SET_KEYBIT = 0x40045565
    UI_SET_ABSBIT = 0x40045567
    UI_DEV_SETUP = 0x405C5503
    UI_ABS_SETUP = 0x401C5504
    UI_DEV_CREATE = 0x5501
    UI_DEV_DESTROY = 0x5502

    def __init__(self, path="/dev/uinput"):
        self.path = path
        self.fd = None
        self.lock = threading.Lock()

    def _open(self):
        fd = os.open(self.path, os.O_WRONLY | os.O_NONBLOCK)
        try:
            fcntl.ioctl(fd, self.UI_SET_EVBIT, self.EV_ABS)
            fcntl.ioctl(fd, self.UI_SET_EVBIT, self.EV_KEY)
            fcntl.ioctl(fd, self.UI_SET_KEYBIT, self.BTN_LEFT)  # makes it a pointer, not a joystick
            fcntl.ioctl(fd, self.UI_SET_ABSBIT, self.ABS_X)
            fcntl.ioctl(fd, self.UI_SET_ABSBIT, self.ABS_Y)
            for code in (self.ABS_X, self.ABS_Y):
                setup = struct.pack("<H2xiiiiii", code, 0, 0, ABS_MAX, 0, 0, 0)
                fcntl.ioctl(fd, self.UI_ABS_SETUP, setup)
            # struct uinput_setup: input_id (4 u16), name[80], u32 ff_effects_max
            setup = struct.pack("HHHH80sI", 0x06, 0x4B4A, 0x4D4F, 1, b"homeauto-mouse-abs", 0)
            fcntl.ioctl(fd, self.UI_DEV_SETUP, setup)
            fcntl.ioctl(fd, self.UI_DEV_CREATE)
        except Exception:
            os.close(fd)
            raise
        return fd

    def move(self, ax, ay):
        ax = max(0, min(ABS_MAX, int(ax)))
        ay = max(0, min(ABS_MAX, int(ay)))
        with self.lock:
            if self.fd is None:
                self.fd = self._open()
            os.write(self.fd, struct.pack("<qqHHi", 0, 0, self.EV_ABS, self.ABS_X, ax))
            os.write(self.fd, struct.pack("<qqHHi", 0, 0, self.EV_ABS, self.ABS_Y, ay))
            os.write(self.fd, struct.pack("<qqHHi", 0, 0, self.EV_SYN, self.SYN_REPORT, 0))

    def close(self):
        with self.lock:
            if self.fd is not None:
                try:
                    fcntl.ioctl(self.fd, self.UI_DEV_DESTROY)
                except OSError:
                    pass
                try:
                    os.close(self.fd)
                except OSError:
                    pass
                self.fd = None


def as_unit(value):
    """A finite number clamped to 0..1 for normalized pointer coordinates."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("number expected")
    if value != value or value in (float("inf"), float("-inf")):
        raise ValueError("number expected")
    return min(1.0, max(0.0, float(value)))


def map_abs(x, y, geom):
    """Normalized 0..1 inside the output rectangle -> uinput absolute 0..ABS_MAX over the desktop.

    kscreen-doctor reports output sizes in device pixels and positions in logical pixels, so the
    caller divides size by scale. Compositors map ABS 0..ABS_MAX over screen.currentSize.
    """
    ux, uy = as_unit(x), as_unit(y)
    total_w, total_h = int(geom["total_w"]), int(geom["total_h"])
    width, height = int(geom["width"]), int(geom["height"])
    if total_w <= 0 or total_h <= 0 or width <= 0 or height <= 0:
        raise ValueError("bad display geometry")
    px = int(geom["x"]) + ux * (width - 1)
    py = int(geom["y"]) + uy * (height - 1)
    ax = int(round(px * ABS_MAX / total_w))
    ay = int(round(py * ABS_MAX / total_h))
    return max(0, min(ABS_MAX, ax)), max(0, min(ABS_MAX, ay))


def output_geometry(data, name):
    """Logical rectangle of one output plus the whole desktop size, or None."""
    if not isinstance(data, dict):
        return None
    size = (data.get("screen") or {}).get("currentSize") or {}
    try:
        total_w, total_h = int(size["width"]), int(size["height"])
    except (KeyError, TypeError, ValueError):
        return None
    if total_w <= 0 or total_h <= 0:
        return None
    for out in data.get("outputs") or []:
        if not isinstance(out, dict) or str(out.get("name")) != name:
            continue
        try:
            scale = float(out.get("scale") or 1.0)
            if scale <= 0:
                scale = 1.0
            geom = {
                "x": int(out["pos"]["x"]),
                "y": int(out["pos"]["y"]),
                "width": int(round(int(out["size"]["width"]) / scale)),
                "height": int(round(int(out["size"]["height"]) / scale)),
            }
        except (KeyError, TypeError, ValueError):
            return None
        if geom["width"] <= 0 or geom["height"] <= 0:
            return None
        geom.update(total_w=total_w, total_h=total_h)
        return geom
    return {"x": 0, "y": 0, "width": total_w, "height": total_h, "total_w": total_w, "total_h": total_h}


def read_kscreen():
    """Parse `kscreen-doctor -j`; None if the tool is missing or its output is unusable."""
    try:
        proc = subprocess.run(["kscreen-doctor", "-j"], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    try:
        return json.loads(proc.stdout)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None


class GeometryCache:
    """Target display rectangle, refreshed at most every GEOMETRY_TTL seconds."""

    def __init__(self, name=None, ttl=GEOMETRY_TTL, source=read_kscreen):
        self.name = name or os.environ.get("MOUSE_SCREEN") or DEFAULT_SCREEN
        self.ttl = float(ttl)
        self.source = source
        self.lock = threading.Lock()
        self.at = 0.0
        self.geom = None
        self.warned = False

    def warn_once(self, message):
        if not self.warned:
            self.warned = True
            print("warning:", message, file=sys.stderr, flush=True)

    def get(self, now=None):
        now = time.monotonic() if now is None else now
        with self.lock:
            if self.geom is not None and now - self.at < self.ttl:
                return self.geom
            geom = None
            data = self.source()
            if data:
                geom = output_geometry(data, self.name)
                if geom is None:
                    self.warn_once("kscreen-doctor output unreadable; using the whole desktop")
            if geom is None:
                self.warn_once("kscreen-doctor unavailable; assuming a 1920x1080 display at 0,0")
                geom = self.geom or dict(FALLBACK_GEOMETRY)
            self.geom = geom
            self.at = now
            return geom


def run_quiet(argv):
    """Run a helper for BigCursor; returns (returncode, stdout)."""
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=5)
        return proc.returncode, proc.stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return 1, ""


class BigCursor:
    """Temporarily enlarge the KDE cursor while the Magic Remote is in use.

    Uses plasma-apply-cursortheme so KWin applies the size live, and saves the normal size
    to a state file while enlarged so a crash or reboot cannot leave the big cursor stuck on
    the next login. Restores the original size after CURSOR_IDLE seconds.
    """

    def __init__(self, size=None, idle=None, runner=run_quiet, clock=time.monotonic, enabled=True,
                 state_path=None):
        if size is None:
            size = os.environ.get("MOUSE_BIG_CURSOR", BIG_CURSOR)
        if idle is None:
            idle = os.environ.get("MOUSE_CURSOR_IDLE", CURSOR_IDLE)
        self.size = int(size)
        self.idle = float(idle)
        self.runner = runner
        self.clock = clock
        self.lock = threading.Lock()
        self.enabled = enabled and self.size > 0
        self.checked = False
        self.original = 0
        self.big = False
        self.last = 0.0
        self.state_path = Path(state_path) if state_path else CURSOR_STATE

    def _apply(self, size):
        rc, theme = self.runner(["kreadconfig6", "--file", "kcminputrc", "--group", "Mouse", "--key", "cursorTheme"])
        if rc != 0 or not theme:
            theme = "breeze_cursors"
        self.runner(["plasma-apply-cursortheme", "--size", str(size), theme])

    def _read_state(self):
        try:
            value = int(self.state_path.read_text().strip())
            return value if value > 0 else None
        except (OSError, ValueError):
            return None

    def _write_state(self, size):
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            self.state_path.write_text(str(size))
        except OSError:
            pass

    def _clear_state(self):
        try:
            self.state_path.unlink()
        except OSError:
            pass

    def repair(self):
        """Undo an enlargement left behind if the process died before restoring it."""
        saved = self._read_state()
        if saved is None or saved >= self.size:
            self._clear_state()
            return
        rc, out = self.runner(["kreadconfig6", "--file", "kcminputrc", "--group", "Mouse", "--key", "cursorSize"])
        if rc == 0 and out.isdigit() and int(out) == self.size:
            self._apply(saved)
            self.original = saved
        self._clear_state()

    def touch(self):
        if not self.enabled:
            return
        with self.lock:
            self.last = self.clock()
            if self.checked:
                if not self.big:
                    self._apply(self.size)
                    self.big = True
                return
            self.checked = True
            rc, out = self.runner(["kreadconfig6", "--file", "kcminputrc", "--group", "Mouse", "--key", "cursorSize"])
            if rc != 0 or not out.isdigit():
                return
            self.original = int(out)
            if self.original >= self.size:
                self._clear_state()
                return
            self._write_state(self.original)
            self._apply(self.size)
            self.big = True

    def maybe_restore(self, now=None):
        if not self.enabled:
            return
        now = self.clock() if now is None else now
        with self.lock:
            if self.big and now - self.last >= self.idle:
                self._apply(self.original)
                self._clear_state()
                self.big = False

    def start(self):
        if not self.enabled:
            return
        self.repair()
        def loop():
            while True:
                time.sleep(0.5)
                self.maybe_restore()
        threading.Thread(target=loop, name="big-cursor", daemon=True).start()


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
            if path == "/api/abs":
                ax, ay = map_abs(body.get("x"), body.get("y"), self.server.geometry.get())
                self.server.sent.append(["abs", ax, ay])
                if self.server.dry_run:
                    print(f"dry-run: abs {ax} {ay}", file=sys.stderr, flush=True)
                else:
                    try:
                        self.server.cursor.touch()
                        self.server.abs_pointer.move(ax, ay)
                    except OSError as exc:
                        print(f"abs pointer failed: {exc}", file=sys.stderr, flush=True)
                        self.send_json(503, {"error": "absolute pointer unavailable"})
                        return
                self.send_json(200, {"ok": True})
                return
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


def make_server(port=PORT, token=None, dry_run=False, rate=240.0, burst=480.0, host=HOST, geom_source=read_kscreen):
    server = ThreadingHTTPServer((host, port), Handler)
    server.daemon_threads = True
    server.token = token or load_token()
    server.dry_run = dry_run or bool(os.environ.get("MOUSE_DRY_RUN"))
    server.limiter = Limiter(rate=rate, burst=burst)
    server.sent = []
    server.geometry = GeometryCache(source=geom_source)
    server.abs_pointer = AbsPointer()
    server.cursor = BigCursor(enabled=not server.dry_run)
    server.cursor.start()
    atexit.register(server.abs_pointer.close)
    atexit.register(server.cursor.maybe_restore, float("inf"))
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
