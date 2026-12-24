"""Smoke test: start the real app with every device unreachable and check the main endpoints answer.
Run before deploying: python test_smoke.py (no Pi, SmartRent or Tuya needed)."""
import asyncio
import os
import tempfile

import yaml
from aiohttp.test_utils import TestClient, TestServer

os.environ.update(API_TOKEN="t", FRAME_TOKEN="f", TV_TOKEN="v", NTFY_TOPIC="", NTFY_HEARTBEAT_TOPIC="", SPOTIFY_COOKIE="")
from homeauto import engine as engine_mod  # noqa: E402
from homeauto.api import make_app  # noqa: E402


async def unreachable(*a, **k):
    raise OSError("fake device offline")


async def main():
    engine_mod.STATE = os.path.join(tempfile.mkdtemp(), "state.json")  # never touch the real state file
    cfg = yaml.safe_load(open(next(p for p in (os.path.join(os.path.dirname(os.path.abspath(__file__)), n) for n in ("config.yaml", "config.example.yaml")) if os.path.exists(p))))
    eng = engine_mod.Engine(cfg)
    for d in eng.devices.values():
        d.status = unreachable
    async with TestClient(TestServer(make_app(eng))) as c:
        for path in ("/health", "/", "/frame", "/home"):
            r = await c.get(path)
            assert r.status == 200, (path, r.status)
        assert (await c.get("/status")).status == 401, "no token must be refused"
        main_tok, frame_tok = {"Authorization": "Bearer t"}, {"Authorization": "Bearer f"}
        for path in ("/status", "/dashboard.json", "/frame.json", "/spotify.json"):
            r = await c.get(path, headers=main_tok)
            assert r.status == 200, (path, r.status, await r.text())
            await r.json()
        assert (await c.get("/dashboard.json", headers=frame_tok)).status == 200
        r = await c.get("/spotify.json", headers=frame_tok)
        assert r.status == 200 and (await r.json())["configured"] is False
        assert (await c.post("/spotify/toggle", headers=frame_tok)).status == 400, "unconfigured Spotify action is a 400"
        assert (await c.post("/spotify/nope", headers=main_tok)).status == 400, "unknown Spotify action is a 400"
        from homeauto.spotify import Spotify
        sp = Spotify()
        sp._player = type("P", (), {
            "is_ready": True,
            "state": type("S", (), {"is_playing": True, "track": type("T", (), {"name": "Song", "artist": "Artist", "album": "Album"})(),
                                    "position_ms": 1200, "duration_ms": 60000, "active_device_id": "d1"})(),
            "devices": (type("D", (), {"id": "d1", "name": "Speaker", "volume_percent": 42})(),),
        })()
        snap = sp.snapshot()
        assert snap["connected"] and snap["playing"] and snap["track"] == "Song" and snap["artist"] == "Artist" and snap["device"] == "Speaker"
        assert snap["progress_ms"] == 1200 and snap["duration_ms"] == 60000
        assert (await c.get("/frame/kiosk.json", headers=frame_tok)).status in (200, 404), "frame token may fetch kiosk updates"
        assert (await c.get("/frame/kiosk.apk")).status == 401, "kiosk APK needs a token"
        assert (await c.post("/presence/away", headers=frame_tok)).status == 403, "frame token must not set presence"
        tv = {"Authorization": "Bearer v"}
        assert (await c.get("/spotify.json", headers=tv)).status == 403
        assert (await c.post("/spotify/toggle", headers=tv)).status == 403
        r = await c.get("/dashboard.json", headers=tv)
        assert r.status == 200 and r.headers.get("Access-Control-Allow-Origin") == "*", r.status
        assert "photo" in await r.json()
        for path in ("/presence/away", "/device/front_door/unlock", "/device/front_door/toggle"):
            assert (await c.post(path, headers=tv)).status == 403, ("TV token must not", path)
        assert (await c.get("/status", headers=tv)).status == 403
        assert (await c.post("/tv/power_off", headers=tv)).status == 403, "TV token must not drive the remote"
        assert (await c.get("/tv", headers=frame_tok)).status == 403, "frame token must not drive the remote"
        assert (await c.get("/tv")).status == 401
        r = await c.get("/remote")
        assert r.status == 200
        assert "frame-ancestors http://127.0.0.1:5135" in r.headers["Content-Security-Policy"], "only the Phone app may embed"
        assert (await c.options("/dashboard.json")).status == 204, "CORS preflight must pass without a token"
        import json as _json
        os.environ["PHONE_FOCUS_FILE"] = os.path.join(tempfile.mkdtemp(), "focus.json")  # never the real one
        r = await c.post("/phone/focus", headers=main_tok, json={"on": True, "name": "Sleep"})
        assert r.status == 200, (r.status, await r.text())
        assert _json.load(open(os.environ["PHONE_FOCUS_FILE"]))["on"] is True
        assert (await c.post("/phone/focus", headers=main_tok, json={"on": "yes"})).status == 400
        assert (await c.post("/phone/focus", headers=frame_tok, json={"on": False})).status == 403, "frame token must not set focus"
        r = await c.post("/steps", headers=main_tok, data='{"today": Infinity}')
        assert r.status == 400, ("Infinity steps must be a 400", r.status)
        r = await c.post("/steps", headers=main_tok, json={"today": "8,123", "yesterday": "100\n200", "today_mi": ""})
        assert r.status == 200, ("Shortcuts-style text numbers must be accepted", r.status, await r.text())
        assert (await c.post("/steps", headers=main_tok, data="today=5")).status == 400, "non-JSON body must be a 400"
        for i in range(7):  # frame lock spam must not use up the unlock budget
            eng._rate_ok("lock")
        assert eng._rate_ok("unlock"), "lock and unlock budgets must be separate"
        # Loopback (Tailscale Serve): a new wrong token per request must still hit the shared limit.
        codes = [(await c.get("/status", headers={"Authorization": "Bearer guess%d" % i})).status for i in range(40)]
        assert codes[-1] == 429, codes
    from homeauto.api import encrypted_path
    assert encrypted_path("100.100.100.100") and encrypted_path("127.0.0.1") and encrypted_path("fd7a:115c:a1e0::1")
    assert not encrypted_path("192.168.1.30") and not encrypted_path("") and not encrypted_path(None)
    print("smoke test OK")


asyncio.run(main())
