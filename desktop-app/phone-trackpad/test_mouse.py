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
        self.assertEqual(mouse.build_move(5000, -5000), ["ydotool", "mousemove", "-x", "80", "-y", "-80"])
        self.assertEqual(mouse.build_move(0.4, 0.6), ["ydotool", "mousemove", "-x", "0", "-y", "1"])

    def test_move_rejects_non_numbers(self):
        for bad in ("5", None, True, float("nan"), float("inf"), [1]):
            with self.assertRaises(ValueError):
                mouse.build_move(bad, 0)

    def test_abs_maps_into_a_display_at_the_origin(self):
        geom = {"x": 0, "y": 0, "width": 1920, "height": 1080}
        self.assertEqual(mouse.build_abs(0, 0, geom), ["ydotool", "mousemove", "-a", "-x", "0", "-y", "0"])
        self.assertEqual(mouse.build_abs(0.5, 0.5, geom), ["ydotool", "mousemove", "-a", "-x", "960", "-y", "540"])
        self.assertEqual(mouse.build_abs(1, 1, geom), ["ydotool", "mousemove", "-a", "-x", "1919", "-y", "1079"])

    def test_abs_respects_an_offset_display(self):
        right = {"x": 1920, "y": 0, "width": 1920, "height": 1080}
        self.assertEqual(mouse.build_abs(0, 0, right), ["ydotool", "mousemove", "-a", "-x", "1920", "-y", "0"])
        self.assertEqual(mouse.build_abs(0.5, 0.5, right), ["ydotool", "mousemove", "-a", "-x", "2880", "-y", "540"])
        self.assertEqual(mouse.build_abs(1, 0, right), ["ydotool", "mousemove", "-a", "-x", "3839", "-y", "0"])
        lowered = {"x": 0, "y": 72, "width": 2560, "height": 1440}
        self.assertEqual(mouse.build_abs(0, 0, lowered), ["ydotool", "mousemove", "-a", "-x", "0", "-y", "72"])
        self.assertEqual(mouse.build_abs(1, 1, lowered), ["ydotool", "mousemove", "-a", "-x", "2559", "-y", "1511"])

    def test_abs_clamps_outside_the_unit_square(self):
        geom = {"x": 100, "y": 50, "width": 1000, "height": 500}
        self.assertEqual(mouse.build_abs(-3, 9, geom), ["ydotool", "mousemove", "-a", "-x", "100", "-y", "549"])
        self.assertEqual(mouse.build_abs(2, -1, geom), ["ydotool", "mousemove", "-a", "-x", "1099", "-y", "50"])

    def test_abs_rejects_non_numbers_and_bad_geometry(self):
        geom = {"x": 0, "y": 0, "width": 1920, "height": 1080}
        for bad in ("0.5", None, True, float("nan"), float("inf"), [0.5]):
            with self.assertRaises(ValueError):
                mouse.build_abs(bad, 0.5, geom)
        with self.assertRaises(ValueError):
            mouse.build_abs(0.5, 0.5, {"x": 0, "y": 0, "width": 0, "height": 1080})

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


KSREEN = {
    "screen": {"currentSize": {"width": 4480, "height": 1440}},
    "outputs": [
        {"name": "DP-1", "pos": {"x": 0, "y": 0}, "size": {"width": 2560, "height": 1440}},
        {"name": "HDMI-A-1", "pos": {"x": 1920, "y": 0}, "size": {"width": 1920, "height": 1080}},
    ],
}


class GeometryTests(unittest.TestCase):
    def test_finds_output_by_name(self):
        self.assertEqual(
            mouse.find_geometry(KSREEN, "HDMI-A-1"),
            {"x": 1920, "y": 0, "width": 1920, "height": 1080},
        )
        self.assertEqual(
            mouse.find_geometry(KSREEN, "DP-1"),
            {"x": 0, "y": 0, "width": 2560, "height": 1440},
        )
        self.assertIsNone(mouse.find_geometry(KSREEN, "HDMI-A-2"))
        self.assertIsNone(mouse.find_geometry({}, "HDMI-A-1"))
        self.assertIsNone(mouse.find_geometry({"outputs": "nope"}, "HDMI-A-1"))

    def test_zero_sized_output_is_not_used(self):
        data = {"outputs": [{"name": "HDMI-A-1", "pos": {"x": 0, "y": 0}, "size": {"width": 0, "height": 0}}]}
        self.assertIsNone(mouse.find_geometry(data, "HDMI-A-1"))

    def test_whole_screen_fallback(self):
        self.assertEqual(
            mouse.whole_screen(KSREEN), {"x": 0, "y": 0, "width": 4480, "height": 1440}
        )
        self.assertIsNone(mouse.whole_screen({"screen": {"currentSize": {}}}))
        self.assertIsNone(mouse.whole_screen(None))

    def test_cache_uses_the_named_output(self):
        cache = mouse.GeometryCache(name="HDMI-A-1", source=lambda: KSREEN)
        self.assertEqual(cache.get(now=0)["x"], 1920)

    def test_cache_falls_back_to_whole_screen_once(self):
        cache = mouse.GeometryCache(name="HDMI-A-9", source=lambda: KSREEN)
        self.assertEqual(cache.get(now=0), {"x": 0, "y": 0, "width": 4480, "height": 1440})
        self.assertTrue(cache.warned)

    def test_cache_survives_kscreen_doctor_failing(self):
        calls = []

        def broken():
            calls.append(1)
            return None

        cache = mouse.GeometryCache(name="HDMI-A-1", source=broken)
        self.assertEqual(cache.get(now=0), mouse.FALLBACK_GEOMETRY)
        self.assertEqual(cache.get(now=100), mouse.FALLBACK_GEOMETRY)
        self.assertTrue(cache.warned)

    def test_cache_is_refreshed_after_the_ttl(self):
        data = {"outputs": [dict(KSREEN["outputs"][1])]}
        calls = []

        def source():
            calls.append(1)
            return data

        cache = mouse.GeometryCache(name="HDMI-A-1", ttl=5, source=source)
        cache.get(now=100)
        cache.get(now=104.9)
        self.assertEqual(len(calls), 1)
        data["outputs"][0]["pos"] = {"x": 0, "y": 72}  # layout changed, cache expires
        cache.get(now=105.1)
        self.assertEqual(len(calls), 2)
        self.assertEqual(cache.get(now=106)["y"], 72)

    def test_cache_defaults_to_mouse_screen_env(self):
        saved = os.environ.get("MOUSE_SCREEN")
        os.environ["MOUSE_SCREEN"] = "DP-3"
        try:
            self.assertEqual(mouse.GeometryCache(source=lambda: None).name, "DP-3")
            os.environ.pop("MOUSE_SCREEN")
            self.assertEqual(mouse.GeometryCache(source=lambda: None).name, "HDMI-A-1")
        finally:
            if saved is not None:
                os.environ["MOUSE_SCREEN"] = saved
            else:
                os.environ.pop("MOUSE_SCREEN", None)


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

    def call_headers(self, url, method="POST", body=None, token=TOKEN, extra=None):
        data = json.dumps(body).encode() if body is not None else None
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
                return response.status, response.headers
        except urllib.error.HTTPError as exc:
            return exc.code, exc.headers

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

    def test_move_is_clamped(self):
        server, base = self.serve()
        status, payload = self.call(base + "/api/move", body={"dx": 900, "dy": -900})
        self.assertEqual((status, payload), (200, {"ok": True}))
        self.assertEqual(server.sent[-1], ["ydotool", "mousemove", "-x", "80", "-y", "-80"])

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

    def test_x_mouse_token_header_works(self):
        _, base = self.serve()
        self.assertEqual(self.call(base + "/api/ping", "GET", token=None, extra={"X-Mouse-Token": TOKEN})[0], 200)

    def test_abs_maps_normalized_coords_to_the_tv_screen(self):
        geometry = mouse.GeometryCache(name="HDMI-A-1", source=lambda: KSREEN)
        server, base = self.serve(geometry=geometry)
        self.assertEqual(self.call(base + "/api/abs", body={"x": 0.25, "y": 0.5}), (200, {"ok": True}))
        self.assertEqual(server.sent[-1], ["ydotool", "mousemove", "-a", "-x", "2400", "-y", "540"])
        self.assertEqual(self.call(base + "/api/abs", body={"x": 0, "y": 1})[0], 200)
        self.assertEqual(server.sent[-1], ["ydotool", "mousemove", "-a", "-x", "1920", "-y", "1079"])

    def test_abs_clamps_and_rejects_bad_input(self):
        geometry = mouse.GeometryCache(name="HDMI-A-1", source=lambda: KSREEN)
        server, base = self.serve(geometry=geometry)
        self.assertEqual(self.call(base + "/api/abs", body={"x": -4, "y": 4})[0], 200)
        self.assertEqual(server.sent[-1], ["ydotool", "mousemove", "-a", "-x", "1920", "-y", "1079"])
        self.assertEqual(self.call(base + "/api/abs", body={"x": 0.5})[0], 400)
        self.assertEqual(self.call(base + "/api/abs", body={"x": "middle", "y": 0.5})[0], 400)
        self.assertEqual(self.call(base + "/api/abs", body={"x": 0.5, "y": 0.5}, token="b" * 32)[0], 401)
        self.assertEqual(len(server.sent), 1)

    def test_options_is_a_cors_preflight_without_a_token(self):
        _, base = self.serve()
        status, headers = self.call_headers(
            base + "/api/abs",
            "OPTIONS",
            token=None,
            extra={
                "Origin": "http://tv.local:1920",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "authorization, content-type",
            },
        )
        self.assertEqual(status, 204)
        self.assertEqual(headers["Access-Control-Allow-Origin"], "*")
        self.assertEqual(headers["Access-Control-Allow-Methods"], "GET, POST, OPTIONS")
        self.assertEqual(headers["Access-Control-Allow-Headers"], "Authorization, Content-Type")

    def test_api_responses_carry_cors_headers(self):
        _, base = self.serve()
        status, headers = self.call_headers(
            base + "/api/ping", "GET", extra={"Origin": "http://tv.local:1920"}
        )
        self.assertEqual(status, 200)
        self.assertEqual(headers["Access-Control-Allow-Origin"], "*")
        status, headers = self.call_headers(
            base + "/api/click", body={"button": "left"}, extra={"Origin": "http://tv.local:1920"}
        )
        self.assertEqual(status, 200)
        self.assertEqual(headers["Access-Control-Allow-Origin"], "*")


if __name__ == "__main__":
    unittest.main(verbosity=2)
