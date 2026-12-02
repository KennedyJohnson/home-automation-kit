#!/usr/bin/env python3
"""Print the Pi's calendar events (from /frame.json) as JSON for the pi-calendar plasmoid.
Uses the SSH tunnel on 127.0.0.1:8765 (pi-tunnel.service); the API token is read from the Pi once and cached."""
import json
import os
import subprocess
import urllib.request

URL = "http://127.0.0.1:8765/frame.json"
CACHE = os.path.expanduser("~/.cache/pi-calendar-token")


def token(refresh=False):
    if not refresh and os.path.exists(CACHE):
        return open(CACHE).read().strip()
    out = subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", os.environ.get("HOME_PI", "pi@raspberrypi.local"),
                          "sed -n 's/^API_TOKEN=//p' ~/home-automation/secrets.env"],
                         capture_output=True, text=True, timeout=20).stdout.strip()
    os.makedirs(os.path.dirname(CACHE), exist_ok=True)
    with open(os.open(CACHE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
        f.write(out)
    return out


def fetch(tok):
    req = urllib.request.Request(URL, headers={"Authorization": f"Bearer {tok}"})
    with urllib.request.urlopen(req, timeout=25) as r:
        return json.load(r)


try:
    try:
        d = fetch(token())
    except urllib.error.HTTPError as e:
        if e.code != 401:
            raise
        d = fetch(token(refresh=True))
    print(json.dumps({"ok": True, "events": d.get("calendar") or []}))
except Exception as e:
    print(json.dumps({"ok": False, "error": type(e).__name__}))
