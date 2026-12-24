"""Small LAN-only HTTP API for iPhone Shortcuts. Bearer token from the API_TOKEN env var."""

import collections
import hashlib
import hmac
import ipaddress
import json
import logging
import os
import re
import time

from aiohttp import web

from .engine import UnknownName
from .frame import Frame
from .lgtv import LgTv

log = logging.getLogger(__name__)
FAIL_LIMIT, FAIL_WINDOW = 10, 300  # failed auths per IP (or per token on loopback) before a lockout
LOOPBACK_LIMIT = 30  # all loopback clients together (Tailscale Serve, SSH tunnels)
# Only these iPhone Shortcut uploads say "the phone is here" and may teach the Pi a new phone Wi-Fi address.
# Browser viewers (the dashboard polls /frame.json and photos) and other Shortcuts devices must not.
PHONE_PATHS = ("/steps", "/reminders", "/phone/focus", "/phone/link")
# The page shell holds no data: it is served without auth so a browser can load it, then it asks for the
# token and sends it as a Bearer header to /dashboard.json (the only route that returns status).
DASH_HEADERS = {
    # Framing: only the Phone app on the PC (tether-web at 127.0.0.1:5135 through the Phone tray's SSH tunnel) may
    # embed these pages, as its TV and Home tabs. frame-ancestors replaces X-Frame-Options: DENY.
    "Content-Security-Policy": "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
    "connect-src 'self'; base-uri 'none'; form-action 'none'; "
    "frame-ancestors http://127.0.0.1:5135",
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}
# Wall frame (old Android WebView): same rules, plus blob: images (local photos are fetched with the Bearer header).
FRAME_PAGE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "frame.html")
FRAME_HEADERS = dict(
    DASH_HEADERS,
    **{
        "Content-Security-Policy": DASH_HEADERS["Content-Security-Policy"]
        + "; img-src blob:; font-src 'self'"
    },
)
REMOTE_PAGE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "remote.html")
FONTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts")
# Newest frame-kiosk build (deploy.sh copies frame-kiosk/build/framekiosk.apk + kiosk.json here); the frame app
# checks it every 6 h and updates itself over Wi-Fi.
KIOSK_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "kiosk")


FRAME_ALLOWED = re.compile(
    r"^(GET /(dashboard\.json|frame\.json|frame/screen|frame/photo/[^/]+|frame/kiosk\.(json|apk)|spotify\.json)"
    r"|POST /(frame/screen/off|device/[^/]+/(on|off|set|lock)|group/[^/]+/(on|off)|spotify/(toggle|play|pause|next|previous)))$"
)
# The LG TV launcher: read the dashboard and today's photo, switch lights/groups, set the thermostat, lock the
# door. Like the frame, it can never unlock or change presence.
TV_ALLOWED = re.compile(
    r"^(GET /(dashboard\.json|frame/photo/[^/]+)|POST /device/[^/]+/(on|off|set|lock)|POST /group/[^/]+/(on|off))$"
)
# Unlocking only over an encrypted path: Tailscale (100.64.0.0/10, or via `tailscale serve` from 127.0.0.1) or the Pi
# itself. Plain http on home Wi-Fi carries the token readable to anyone with the Wi-Fi password and a packet capture.
UNLOCK_PATH = re.compile(r"^/device/[^/]+/(unlock|toggle)$")


def encrypted_path(ip):
    try:
        a = ipaddress.ip_address(ip or "")
    except ValueError:
        return False
    return (
        a.is_loopback
        or a in ipaddress.ip_network("100.64.0.0/10")
        or a in ipaddress.ip_network("fd7a:115c:a1e0::/48")
    )


def on_home_lan(ip):
    """A plain private LAN address (not Tailscale, not loopback): used to learn the phone's Wi-Fi address."""
    try:
        a = ipaddress.ip_address(ip or "")
    except ValueError:
        return False
    return a.is_private and not a.is_loopback and not encrypted_path(ip)


# The TV app is loaded from file:// (origin "null"), so its Bearer requests need CORS. Auth stays on the token.
CORS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Methods": "GET, POST",
    "Access-Control-Allow-Headers": "Authorization, Content-Type",
    "Access-Control-Max-Age": "86400",
}


def make_app(engine):
    token = os.environ.get("API_TOKEN", "")
    # The wall frame gets its own token that can read the dashboard and switch lights/thermostat/lock, but never
    # unlock the door or change presence: a lost or tampered frame cannot open the apartment.
    frame_token = os.environ.get("FRAME_TOKEN", "")
    tv_token = os.environ.get("TV_TOKEN", "")
    fails = collections.defaultdict(collections.deque)

    @web.middleware
    async def auth(request, handler):
        if (
            request.method == "OPTIONS"
        ):  # CORS preflight carries no token; answering it must not count as a failed login
            return web.Response(status=204, headers=CORS)
        if request.path in (
            "/",
            "/health",
            "/dashboard",
            "/frame",
            "/remote",
            "/home",
        ) or request.path.startswith("/fonts/"):
            return await handler(request)
        given = request.headers.get("Authorization", "").removeprefix("Bearer ")
        # Behind Tailscale Serve / an SSH tunnel every request arrives from 127.0.0.1, so keying the limiter on the
        # peer address puts every client in one bucket and a single stale token locks out the dashboard, frame and
        # TV at once. When the peer is loopback, key on the presented credential instead.
        peer = ip = request.remote or ""
        bucket, loop = peer, False
        try:
            loop = ipaddress.ip_address(peer).is_loopback
        except ValueError:
            pass
        if loop:
            bucket = "tok:" + hashlib.sha256(given.encode()).hexdigest()[:16]
        now = time.time()

        def recent(k):
            q = fails.get(k)
            while q and now - q[0] > FAIL_WINDOW:
                q.popleft()
            if q is not None and not q:
                del fails[k]
            return len(q) if q else 0

        # Per-token buckets alone would let loopback clients guess forever with a new token each time, so all
        # loopback failures also share one larger bucket.
        if recent(bucket) >= FAIL_LIMIT or (loop and recent("loopback") >= LOOPBACK_LIMIT):
            return web.json_response({"error": "too many failed attempts"}, status=429)
        if len(fails) > 1024:  # drop expired entries so distinct guesses cannot grow the dict forever
            for k in list(fails):
                recent(k)
        is_frame = bool(frame_token) and hmac.compare_digest(given, frame_token)
        if tv_token and hmac.compare_digest(given, tv_token):
            if not TV_ALLOWED.match("%s %s" % (request.method, request.path)):
                return web.json_response(
                    {"error": "not allowed for the TV token"}, status=403, headers=CORS
                )
            resp = await handler(request)
            resp.headers.update(CORS)
            return resp
        if not is_frame and (not token or not hmac.compare_digest(given, token)):
            fails[bucket].append(now)
            if loop:
                fails["loopback"].append(now)
            if len(fails[bucket]) == FAIL_LIMIT or (loop and len(fails["loopback"]) == LOOPBACK_LIMIT):
                await engine.alerts.info(
                    "Repeated failed API logins from %s" % ("loopback (Tailscale/SSH)" if loop else peer), "high"
                )
            return web.json_response({"error": "unauthorized"}, status=401)
        if is_frame:
            if not FRAME_ALLOWED.match("%s %s" % (request.method, request.path)):
                return web.json_response(
                    {"error": "not allowed for the frame token"}, status=403
                )
            return await handler(request)
        if (
            request.method == "POST"
            and UNLOCK_PATH.match(request.path)
            and not encrypted_path(ip)
        ):
            return web.json_response(
                {
                    "error": "unlock only over Tailscale (use the 100.x or ts.net address)"
                },
                status=403,
            )
        ua = request.headers.get("User-Agent", "")
        if ip and on_home_lan(ip) and "Shortcut" in ua and request.path in PHONE_PATHS:
            try:
                await engine.learn_phone(ip)
            except Exception as e:
                log.warning("learn_phone failed: %s", e)
        return await handler(request)

    @web.middleware
    async def errors(request, handler):
        try:
            return await handler(request)
        except web.HTTPException:
            raise
        except UnknownName as e:
            return web.json_response({"error": "unknown name %s" % e}, status=404)
        except (ValueError, TypeError) as e:
            return web.json_response({"error": str(e)}, status=400)
        except Exception as e:
            log.exception("request failed")
            return web.json_response(
                {"error": "internal error (%s)" % type(e).__name__}, status=500
            )

    async def health(_):
        return web.json_response({"ok": True})

    async def status(_):
        return web.json_response(
            {"presence": engine.presence, "devices": await engine.status(timeout=8)}
        )

    def page_text(path):
        # Fill in the few per-home values the pages need (from config.yaml), so the HTML has nothing personal in it.
        with open(path, encoding="utf-8") as f:
            text = f.read()
        api_cfg = engine.cfg.get("api") or {}
        return (text.replace("{{TAILSCALE_URL}}", str(api_cfg.get("tailscale_url") or "").rstrip("/"))
                    .replace("{{TV_HOST}}", str((engine.cfg.get("tv") or {}).get("host") or "")))

    def html_page(path, headers):
        async def handler(_):
            return web.Response(text=page_text(path), content_type="text/html", charset="utf-8", headers=headers)
        return handler

    # /, /dashboard and /home are the same page as the wall frame (frame.html), so the phone/PC view matches the device.
    frame_page = html_page(FRAME_PAGE, FRAME_HEADERS)
    remote_page = html_page(REMOTE_PAGE, DASH_HEADERS)

    async def dashboard_json(_):
        return web.json_response(
            await engine.dashboard(), headers={"Cache-Control": "no-store"}
        )

    async def spotify_json(_):
        return web.json_response(
            engine.spotify.snapshot(), headers={"Cache-Control": "no-store"}
        )

    async def spotify_action(r):
        return web.json_response(
            await engine.spotify.action(r.match_info["action"]),
            headers={"Cache-Control": "no-store"},
        )

    frame = engine.frame = Frame(engine)  # engine runs frame.watch_loop

    async def frame_json(_):
        frame.page_seen = time.time()
        return web.json_response(
            await frame.snapshot(), headers={"Cache-Control": "no-store"}
        )

    async def frame_screen(_):
        frame.kiosk_seen = time.time()
        return web.json_response(frame.screen(), headers={"Cache-Control": "no-store"})

    async def frame_screen_off(_):
        frame.screen_off = True
        return web.json_response(frame.screen())

    async def frame_photo(r):
        path, ctype = frame.photo_path(r.match_info["name"])
        if not path:
            raise web.HTTPNotFound()
        return web.FileResponse(
            path,
            headers={"Content-Type": ctype, "Cache-Control": "private, max-age=86400"},
        )

    async def kiosk_file(r):
        name = "kiosk.json" if r.path.endswith(".json") else "framekiosk.apk"
        path = os.path.join(KIOSK_DIR, name)
        if not os.path.exists(path):
            raise web.HTTPNotFound()
        ctype = "application/json" if name.endswith(".json") else "application/vnd.android.package-archive"
        return web.FileResponse(path, headers={"Content-Type": ctype, "Cache-Control": "no-store"})

    async def steps(r):
        try:
            body = await r.json()
        except ValueError:
            log.info("steps: body is not JSON (Content-Type %s)", r.content_type)
            raise ValueError("body must be JSON")
        try:
            if not isinstance(body, dict) or "today" not in body:
                raise ValueError(
                    'body must be {"today": N, "yesterday": N, "today_mi": X, "yesterday_mi": X}'
                )
            days = frame.set_steps(
                body["today"], body.get("yesterday"), body.get("today_mi"), body.get("yesterday_mi")
            )
        except (ValueError, TypeError) as e:  # log the reason and the body's shape, never the values
            shape = {k: type(v).__name__ for k, v in body.items()} if isinstance(body, dict) else type(body).__name__
            log.info("steps rejected: %s (body %s)", e, shape)
            raise
        return web.json_response({"ok": True, "days": days})

    async def reminders(r):
        body = await r.json()
        if not isinstance(body, dict) or not isinstance(body.get("text", ""), str):
            raise ValueError(
                'body must be {"text": "one reminder per line, optionally Title | due"}'
            )
        items = frame.set_reminders(body.get("text", ""))
        if not items:  # usually a shortcut sending the wrong field: log the shape, never the content
            log.info(
                "reminders: empty list (body keys %s)",
                {k: type(v).__name__ for k, v in body.items()},
            )
        return web.json_response({"ok": True, "count": len(items)})

    async def phone_focus(r):
        # iPhone Shortcuts automation on Focus (Do Not Disturb, Sleep, ...) on/off. The Phone tray on the PC reads
        # this through phonelink/phoneinfo.py and holds its pop-ups while Focus is on (iOS does not expose Focus
        # over Bluetooth).
        body = await r.json()
        if (
            not isinstance(body, dict)
            or not isinstance(body.get("on"), bool)
            or not isinstance(body.get("name", ""), str)
        ):
            raise ValueError('body must be {"on": true|false, "name": "Sleep"}')
        state = {
            "on": body["on"],
            "name": body.get("name", "")[:40],
            "since": int(time.time()),
        }
        path = os.environ.get("PHONE_FOCUS_FILE") or os.path.expanduser(
            "~/.cache/phonelink/focus.json"
        )
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path + ".tmp", "w") as f:
            json.dump(state, f)
        os.replace(path + ".tmp", path)
        return web.json_response({"ok": True, **state})

    async def phone_link(_):
        # iPhone Shortcuts (over Tailscale) ask this when Messages opens, on home Wi-Fi, on the charger: if the
        # notification link is down while the phone is in range, the Shortcut restarts the iPhone's Bluetooth.
        # le-watchdog logs each link change; the last line is the current state (at most 2 min old).
        path = os.path.expanduser("~/.cache/phonelink/le-history.log")
        try:
            with open(path) as f:
                last = f.readlines()[-1]
        except (OSError, IndexError):
            last = ""
        le, map_ = "LE=yes" in last, "MAP=yes" in last
        stamp = os.path.expanduser("~/.cache/phonelink/last-reset")
        try:
            recent = time.time() - os.path.getmtime(stamp) < 600
        except OSError:
            recent = False
        reset = (
            map_ and not le and not recent
        )  # at most one Bluetooth restart per 10 min
        if reset:
            open(stamp, "w").close()
        # "action" is a plain string so the Shortcut can test it with a simple "is restart".
        return web.json_response(
            {
                "le": le,
                "map": map_,
                "reset": reset,
                "action": "restart" if reset else "none",
            }
        )

    async def device(r):
        body = await r.json() if r.can_read_body else {}
        if not isinstance(body, dict):
            raise ValueError("body must be a JSON object")
        done = await engine.device_action(
            r.match_info["name"], r.match_info["action"], **body
        )
        return web.json_response({"ok": True, "done": done} if done else {"ok": True})

    async def group(r):
        if r.match_info["action"] not in ("on", "off"):
            raise ValueError("action must be on or off")
        errs = await engine.set_group(r.match_info["name"], r.match_info["action"])
        return web.json_response(
            {"ok": not errs, "errors": [e.split(":")[0] for e in errs]}
        )

    tv = engine.tv = (
        LgTv(engine.cfg["tv"]) if engine.cfg.get("tv") else None
    )  # engine turns it off on leaving

    async def tv_state(_):
        if not tv:
            raise web.HTTPNotFound()
        return web.json_response(
            await tv.state(), headers={"Cache-Control": "no-store"}
        )

    async def tv_action(r):
        if not tv:
            raise web.HTTPNotFound()
        body = await r.json() if r.can_read_body else {}
        if not isinstance(body, dict):
            raise ValueError("body must be a JSON object")
        await tv.action(r.match_info["action"], body)
        return web.json_response({"ok": True})

    async def presence(r):
        return web.json_response(
            {"result": await engine.presence_set(r.match_info["state"])}
        )

    async def arriving(_):
        return web.json_response({"result": await engine.arriving()})

    app = web.Application(middlewares=[errors, auth], client_max_size=4096)
    app.add_routes(
        [
            web.get("/health", health),
            web.get("/status", status),
            web.get("/", frame_page),
            web.get("/dashboard", frame_page),
            web.get("/home", frame_page),
            web.get("/dashboard.json", dashboard_json),
            web.get("/spotify.json", spotify_json),
            web.post("/spotify/{action}", spotify_action),
            web.get("/frame", frame_page),
            web.get("/frame.json", frame_json),
            web.get("/frame/photo/{name}", frame_photo),
            web.get("/frame/screen", frame_screen),
            web.get("/frame/kiosk.json", kiosk_file),
            web.get("/frame/kiosk.apk", kiosk_file),
            web.post("/frame/screen/off", frame_screen_off),
            web.static("/fonts", FONTS),
            web.post("/steps", steps),
            web.post("/reminders", reminders),
            web.post("/phone/focus", phone_focus),
            web.get("/phone/link", phone_link),
            web.post("/device/{name}/{action}", device),
            web.post("/group/{name}/{action}", group),
            web.get("/remote", remote_page),
            web.get("/tv", tv_state),
            web.post("/tv/{action}", tv_action),
            web.post("/presence/{state}", presence),
            web.post("/presence-arriving", arriving),
        ]
    )
    return app
