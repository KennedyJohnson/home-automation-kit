"""Tests for the phone trackpad service: command building, auth, clamping and the HTTP API.
Run: python3 pc/mouse/test_mouse.py
"""
import email.message
import importlib.util
import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

spec = importlib.util.spec_from_file_location("mouse", Path(__file__).with_name("mouse.py"))
mouse = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mouse)

TOKEN = "a" * 32


class CommandTests(unittest.TestCase):
    def test_move_is_relative_pixels(self):
        self.assertEqual(mouse.build_move(3, -4), ["ydotool", "mousemove", "-x", "3", "-y", "-4"])

    def test_move_clamps_each_axis(self):
        self.assertEqual(mouse.build_move(5000, -5000), ["ydotool", "mousemove", "-x", "360", "-y", "-360"])
        self.assertEqual(mouse.build_move(0.4, 0.6), ["ydotool", "mousemove", "-x", "0", "-y", "1"])

    def test_move_rejects_non_numbers(self):
        for bad in ("5", None, True, float("nan"), float("inf"), [1]):
            with self.assertRaises(ValueError):
                mouse.build_move(bad, 0)

    def test_click_buttons(self):
        self.assertEqual(mouse.build_click("left"), ["ydotool", "click", "0xC0"])
        self.assertEqual(mouse.build_click("RIGHT"), ["ydotool", "click", "0xC1"])
        self.assertEqual(mouse.build_click("middle"), ["ydotool", "click", "0xC2"])
        with self.assertRaises(ValueError):
            mouse.build_click("side")

    def test_scroll_is_wheel_not_move(self):
        self.assertEqual(mouse.build_scroll(-3), ["ydotool", "mousemove", "-w", "-y", "-3"])
        self.assertEqual(mouse.build_scroll(999), ["ydotool", "mousemove", "-w", "-y", "20"])

    def test_keys_map_to_linux_codes(self):
        self.assertEqual(mouse.build_key("Enter"), ["ydotool", "key", "28:1", "28:0"])
        self.assertEqual(mouse.build_key("Escape"), ["ydotool", "key", "1:1", "1:0"])
        self.assertEqual(mouse.build_key("Backspace"), ["ydotool", "key", "14:1", "14:0"])
        self.assertEqual(mouse.build_key("arrowup"), ["ydotool", "key", "103:1", "103:0"])
        with self.assertRaises(ValueError):
            mouse.build_key("F13; rm -rf /")

    def test_dry_run_never_runs_ydotool(self):
        self.assertTrue(mouse.run(["ydotool", "click", "0xC0"], dry_run=True))


GEOM = {"x": 0, "y": 72, "width": 1920, "height": 1080, "total_w": 6015, "total_h": 1152}
KSCREEN = {
    "screen": {"currentSize": {"width": 6015, "height": 1152}},
    "outputs": [
        {"name": "HDMI-A-1", "pos": {"x": 0, "y": 72}, "size": {"width": 3840, "height": 2160}, "scale": 2},
        {"name": "DP-1", "pos": {"x": 1920, "y": 0}, "size": {"width": 2560, "height": 1440}, "scale": 1.25},
    ],
}


class AbsTests(unittest.TestCase):
    def test_map_abs_inside_the_tv_output(self):
        self.assertEqual(mouse.map_abs(0, 0, GEOM), (0, 4096))
        self.assertEqual(mouse.map_abs(1, 1, GEOM), (20908, 65478))
        self.assertEqual(mouse.map_abs(0.5, 0.5, GEOM), (10454, 34787))

    def test_map_abs_clamps_and_rejects_bad_input(self):
        self.assertEqual(mouse.map_abs(-2, 3, GEOM), (0, 65478))
        for bad in ("0.5", None, True, float("nan"), float("inf"), [0.5]):
            with self.assertRaises(ValueError):
                mouse.map_abs(bad, 0.5, GEOM)
        with self.assertRaises(ValueError):
            mouse.map_abs(0.5, 0.5, {"x": 0, "y": 0, "width": 0, "height": 1080, "total_w": 1, "total_h": 1})

    def test_output_geometry_uses_logical_size(self):
        self.assertEqual(mouse.output_geometry(KSCREEN, "HDMI-A-1"), GEOM)
        self.assertEqual(mouse.output_geometry(KSCREEN, "DP-1"),
                         {"x": 1920, "y": 0, "width": 2048, "height": 1152, "total_w": 6015, "total_h": 1152})

    def test_missing_output_falls_back_to_whole_desktop(self):
        self.assertEqual(mouse.output_geometry(KSCREEN, "DP-9"),
                         {"x": 0, "y": 0, "width": 6015, "height": 1152, "total_w": 6015, "total_h": 1152})
        self.assertIsNone(mouse.output_geometry({}, "HDMI-A-1"))

    def test_geometry_cache_ttl(self):
        calls = []
        def source():
            calls.append(1)
            return KSCREEN
        cache = mouse.GeometryCache(name="HDMI-A-1", ttl=5, source=source)
        cache.get(now=0)
        cache.get(now=4)
        self.assertEqual(len(calls), 1)
        cache.get(now=6)
        self.assertEqual(len(calls), 2)


class BigCursorTests(unittest.TestCase):
    def make(self, original="20", enabled=True, size=64, idle=30.0):
        calls = []
        state = {"size": original}
        def runner(cmd):
            calls.append(cmd)
            if cmd[0] == "kreadconfig6":
                if cmd[-1] == "cursorTheme":
                    return 0, "breeze_cursors"
                return 0, state["size"]
            if cmd[0] == "plasma-apply-cursortheme":
                state["size"] = cmd[2]
            return 0, ""
        clock = [0.0]
        state_path = Path(tempfile.mkdtemp()) / "cursor_size"
        cursor = mouse.BigCursor(size=size, idle=idle, runner=runner, clock=lambda: clock[0],
                                 enabled=enabled, state_path=state_path)
        return cursor, calls, state, clock

    def test_touch_boosts_then_restores_after_idle(self):
        cursor, calls, state, clock = self.make()
        cursor.touch()
        self.assertEqual(state["size"], "64")
        self.assertTrue(cursor.big)
        self.assertIn(["plasma-apply-cursortheme", "--size", "64", "breeze_cursors"], calls)
        count = len(calls)
        clock[0] = 10
        cursor.touch()
        self.assertEqual(len(calls), count)  # already big: no more config writes
        clock[0] = 41
        cursor.maybe_restore()
        self.assertEqual(state["size"], "20")
        self.assertFalse(cursor.big)
        clock[0] = 50
        cursor.touch()
        self.assertEqual(state["size"], "64")

    def test_no_change_when_already_big_or_disabled(self):
        cursor, calls, state, _ = self.make(original="96")
        cursor.touch()
        self.assertFalse(any(c[0] == "plasma-apply-cursortheme" for c in calls))
        self.assertEqual(state["size"], "96")
        cursor, calls, _, _ = self.make(enabled=False)
        cursor.touch()
        self.assertEqual(calls, [])
        cursor, calls, _, _ = self.make(size=0)
        cursor.touch()
        self.assertEqual(calls, [])

    def test_state_file_tracks_enlargement(self):
        cursor, _, state, clock = self.make(original="24")
        cursor.touch()
        self.assertEqual(state["size"], "64")
        self.assertEqual(cursor.state_path.read_text(), "24")
        clock[0] = 31
        cursor.maybe_restore()
        self.assertEqual(state["size"], "24")
        self.assertFalse(cursor.state_path.exists())

    def test_stale_big_cursor_is_restored_on_start(self):
        cursor, _, state, _ = self.make(original="64")
        cursor.state_path.write_text("24")
        cursor.repair()
        self.assertEqual(state["size"], "24")
        self.assertFalse(cursor.state_path.exists())

    def test_missing_kde_tools_are_ignored(self):
        state_path = Path(tempfile.mkdtemp()) / "cursor_size"
        cursor = mouse.BigCursor(size=64, idle=30, runner=lambda cmd: (127, ""), enabled=True,
                                 state_path=state_path)
        cursor.touch()
        self.assertFalse(cursor.big)


class AuthTests(unittest.TestCase):
    def headers(self, **values):
        message = email.message.Message()  # case-insensitive, like the real request headers
        for name, value in values.items():
            message[name] = value
        return message

    def test_headers(self):
        self.assertTrue(mouse.authorized(self.headers(Authorization="Bearer " + TOKEN), TOKEN))
        self.assertTrue(mouse.authorized(self.headers(authorization="bearer " + TOKEN), TOKEN))
        self.assertTrue(mouse.authorized(self.headers(**{"X-Mouse-Token": TOKEN}), TOKEN))
        self.assertTrue(mouse.authorized(self.headers(**{"x-mouse-token": TOKEN}), TOKEN))
        self.assertFalse(mouse.authorized(self.headers(), TOKEN))
        self.assertFalse(mouse.authorized(self.headers(Authorization="Bearer wrong"), TOKEN))
        self.assertFalse(mouse.authorized(self.headers(Authorization="Bearer " + TOKEN[:-1]), TOKEN))
        self.assertFalse(mouse.authorized(self.headers(**{"X-Mouse-Token": ""}), TOKEN))

    def test_token_file_is_private_hex(self):
        with tempfile.TemporaryDirectory() as home:
            saved = mouse.TOKEN_FILE
            mouse.TOKEN_FILE = Path(home) / "homeauto" / "mouse_token"
            old_env = os.environ.pop("MOUSE_TOKEN", None)
            try:
                token = mouse.load_token()
                self.assertEqual(len(token), 32)
                int(token, 16)
                self.assertEqual(mouse.load_token(), token)  # reused, not regenerated
                self.assertEqual(mouse.TOKEN_FILE.stat().st_mode & 0o777, 0o600)
                os.environ["MOUSE_TOKEN"] = "from-env"
                self.assertEqual(mouse.load_token(), "from-env")
            finally:
                if old_env is not None:
                    os.environ["MOUSE_TOKEN"] = old_env
                else:
                    os.environ.pop("MOUSE_TOKEN", None)
                mouse.TOKEN_FILE = saved


class ApiTests(unittest.TestCase):
    def serve(self, **kwargs):
        kwargs.setdefault("token", TOKEN)
        kwargs.setdefault("dry_run", True)
        kwargs.setdefault("host", "127.0.0.1")
        server = mouse.make_server(port=0, **kwargs)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server, f"http://127.0.0.1:{server.server_address[1]}"

    def call(self, url, method="POST", body=None, token=TOKEN, raw=None, extra=None):
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        headers = {}
        if token:
            headers["Authorization"] = "Bearer " + token
        if extra:
            headers.update(extra)
        if data is not None:
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return response.status, json.loads(response.read() or b"{}")
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read() or b"{}")

    def test_page_is_served_without_token(self):
        _, base = self.serve()
        with urllib.request.urlopen(base + "/mouse", timeout=5) as response:
            html = response.read().decode()
        self.assertEqual(response.status, 200)
        self.assertIn("PC mouse", html)
        self.assertIn("viewport-fit=cover", html)

    def test_missing_and_wrong_token_are_401(self):
        _, base = self.serve()
        self.assertEqual(self.call(base + "/api/ping", "GET", token=None)[0], 401)
        self.assertEqual(self.call(base + "/api/move", token="b" * 32, body={"dx": 1, "dy": 1})[0], 401)
        self.assertEqual(self.call(base + "/api/ping", "GET")[0], 200)

    def test_abs_dry_run_records_the_uinput_target(self):
        server, base = self.serve(geom_source=lambda: KSCREEN)
        status, payload = self.call(base + "/api/abs", body={"x": 0.5, "y": 0.5})
        self.assertEqual((status, payload), (200, {"ok": True}))
        self.assertEqual(server.sent[-1], ["abs", 10454, 34787])

    def test_abs_needs_the_token_and_valid_coords(self):
        server, base = self.serve(geom_source=lambda: KSCREEN)
        self.assertEqual(self.call(base + "/api/abs", body={"x": 0.5, "y": 0.5}, token=None)[0], 401)
        self.assertEqual(self.call(base + "/api/abs", body={"x": "mid", "y": 0.5})[0], 400)
        self.assertEqual(self.call(base + "/api/abs", body={})[0], 400)
        self.assertEqual(len(server.sent), 0)

    def test_move_is_clamped(self):
        server, base = self.serve()
        status, payload = self.call(base + "/api/move", body={"dx": 900, "dy": -900})
        self.assertEqual((status, payload), (200, {"ok": True}))
        self.assertEqual(server.sent[-1], ["ydotool", "mousemove", "-x", "360", "-y", "-360"])

    def test_click_and_key_build_the_right_argv(self):
        server, base = self.serve()
        self.assertEqual(self.call(base + "/api/click", body={"button": "right"})[0], 200)
        self.assertEqual(server.sent[-1], ["ydotool", "click", "0xC1"])
        self.assertEqual(self.call(base + "/api/key", body={"key": "Backspace"})[0], 200)
        self.assertEqual(server.sent[-1], ["ydotool", "key", "14:1", "14:0"])

    def test_bad_input_is_400(self):
        server, base = self.serve()
        self.assertEqual(self.call(base + "/api/move", raw=b"{not json")[0], 400)
        self.assertEqual(self.call(base + "/api/move", body={"dx": "left", "dy": 1})[0], 400)
        self.assertEqual(self.call(base + "/api/click", body={"button": "fourth"})[0], 400)
        self.assertEqual(self.call(base + "/api/key", body={"key": ""})[0], 400)
        self.assertEqual(len(server.sent), 0)

    def test_unknown_endpoint_is_404(self):
        _, base = self.serve()
        self.assertEqual(self.call(base + "/api/nope", body={})[0], 404)

    def test_rate_limit_is_429(self):
        _, base = self.serve(rate=1, burst=2)
        codes = [self.call(base + "/api/move", body={"dx": 1, "dy": 0})[0] for _ in range(4)]
        self.assertEqual(codes[:2], [200, 200])
        self.assertEqual(codes[2:], [429, 429])

    def test_cors_preflight_needs_no_token(self):
        _, base = self.serve()
        request = urllib.request.Request(
            base + "/api/move",
            method="OPTIONS",
            headers={
                "Origin": "app://com.kennedyjohnson.pcremote",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "authorization,content-type",
            },
        )
        with urllib.request.urlopen(request, timeout=5) as response:
            self.assertEqual(response.status, 204)
            self.assertEqual(response.headers["Access-Control-Allow-Origin"], "*")
            self.assertIn("Authorization", response.headers["Access-Control-Allow-Headers"])
            self.assertIn("POST", response.headers["Access-Control-Allow-Methods"])

    def test_api_responses_carry_cors_headers(self):
        _, base = self.serve()
        request = urllib.request.Request(base + "/api/ping", headers={"Authorization": "Bearer " + TOKEN})
        with urllib.request.urlopen(request, timeout=5) as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(response.headers["Access-Control-Allow-Origin"], "*")

    def test_x_mouse_token_header_works(self):
        _, base = self.serve()
        self.assertEqual(self.call(base + "/api/ping", "GET", token=None, extra={"X-Mouse-Token": TOKEN})[0], 200)


if __name__ == "__main__":
    unittest.main(verbosity=2)
