#!/usr/bin/env python3
"""Turn the TV output (HDMI-A-1) on in KDE when the LG TV is on, and off when it is off.
Sound follows: TV (HDMI) while it is on, analog line-out while it is off.

The TV reports "connected" over HDMI even when off, so this checks its webOS port (3001),
then asks the Pi's /tv endpoint whether the screen is really on.

Acts only when the TV changes state, so a manual Display settings change sticks.
Runs as a systemd user unit: tv-display.service. --once prints what it sees and exits.
"""
import json
import os
import re
import socket
import subprocess
import sys
import time
import urllib.request


def tv_host():
    """The TV's IP: TV_HOST env var, else tv.host from pi-hub/config.yaml in this repo (the same address the Pi uses)."""
    if os.environ.get("TV_HOST"):
        return os.environ["TV_HOST"]
    cfg = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "pi-hub", "config.yaml")
    m = re.search(r"^tv:\s*\n\s+host:\s*([\d.]+)", open(cfg).read(), re.M)
    return m.group(1)


TV_HOST, TV_PORT = tv_host(), 3001
API = "http://127.0.0.1:8765/tv"  # through pi-tunnel.service
TV_OUT = os.environ.get("TV_OUTPUT", "HDMI-A-1")  # `kscreen-doctor -o` lists your outputs
POLL = 3
OFF_CONFIRM = 2  # off readings in a row before turning the output off (avoids flicker on a dropped packet)

_token = None


def log(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def port_open():
    try:
        with socket.create_connection((TV_HOST, TV_PORT), timeout=1.5):
            return True
    except OSError:
        return False


def token():
    global _token
    if not _token:
        r = subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", os.environ.get("HOME_PI", "pi@raspberrypi.local"),
                            "sed -n 's/^API_TOKEN=//p' ~/home-automation/secrets.env"],
                           capture_output=True, text=True, timeout=20)
        _token = r.stdout.strip() or None
    return _token


def pi_says_on():
    """True/False from the Pi, or None when the Pi can't be asked."""
    try:
        req = urllib.request.Request(API, headers={"Authorization": f"Bearer {token()}"})
        with urllib.request.urlopen(req, timeout=25) as r:
            return bool(json.load(r).get("on"))
    except urllib.error.HTTPError as e:
        if e.code == 401:
            global _token
            _token = None
        return None
    except Exception:
        return None


def tv_on():
    if not port_open():
        return False
    pi = pi_says_on()
    return True if pi is None else pi  # TV on the network but Pi unreachable: assume on


def outputs():
    out = subprocess.run(["kscreen-doctor", "-j"], capture_output=True, text=True, timeout=10).stdout
    return json.loads(out).get("outputs", [])


def output_enabled():
    for o in outputs():
        if o.get("name") == TV_OUT:
            return bool(o.get("enabled"))
    return None


def main_out():
    """The monitor: the connected output that isn't the TV. Found each time, since its DisplayPort
    name (DP-1, DP-2, ...) changes with the port it's plugged into."""
    for o in outputs():
        if o.get("connected") and o.get("name") != TV_OUT:
            return o["name"]
    return None


def commands(on):
    """TV on: TV left of the monitor (its logical size is 1920x1080 at 200% scale).
    TV off: the monitor becomes the only (and primary) screen again."""
    main = main_out()
    tv = [f"output.{TV_OUT}.enable", f"output.{TV_OUT}.position.0,0"] if on else [f"output.{TV_OUT}.disable"]
    if not main:
        return tv
    return tv + [f"output.{main}.position.{1920 if on else 0},0", f"output.{main}.priority.1"]


# The RTX card has one audio card with a port per screen: port 0 (profile output:hdmi-stereo) is the LG TV and its
# soundbar, port 1 (output:hdmi-stereo-extra1) is the MSI monitor's speakers. Only one profile is active at a time,
# so the TV's profile has to be selected before its sink exists. Check with: grep monitor_name /proc/asound/card0/eld*
NV_CARD = "alsa_card.pci-0000_26_00.1"
TV_PROFILE, TV_SINK = "output:hdmi-stereo", "alsa_output.pci-0000_26_00.1.hdmi-stereo"
ANALOG_SINK = "alsa_output.pci-0000_28_00.4.analog-stereo"  # motherboard line-out (headphones)


def sinks():
    out = subprocess.run(["pactl", "list", "short", "sinks"], capture_output=True, text=True, timeout=10).stdout
    return [line.split("\t")[1] for line in out.splitlines() if "\t" in line]


def set_audio(on):
    """TV on: sound to the TV's HDMI port (the soundbar). Off: back to the analog line-out.
    The HDMI sink can take a few seconds to appear after the output is enabled."""
    want = TV_SINK if on else ANALOG_SINK
    for _ in range(15):
        if on:
            subprocess.run(["pactl", "set-card-profile", NV_CARD, TV_PROFILE], capture_output=True, timeout=10)
        if want in sinks():
            subprocess.run(["pactl", "set-default-sink", want], timeout=10)
            time.sleep(2)  # WirePlumber can override the choice if it thinks the output is unavailable
            got = subprocess.run(["pactl", "get-default-sink"], capture_output=True, text=True, timeout=10).stdout.strip()
            log(f"audio -> {want}" + ("" if got == want else f" (but WirePlumber kept {got})"))
            return
        time.sleep(1)
    log(f"audio: {want} not found")


def apply(on):
    r = subprocess.run(["kscreen-doctor", *commands(on)], capture_output=True, text=True, timeout=15)
    log(f"TV {'on' if on else 'off'}: {TV_OUT} {'enabled' if on else 'disabled'}"
        + ("" if r.returncode == 0 else f" (kscreen-doctor failed: {r.stderr.strip()[:200]})"))


def main():
    if "--once" in sys.argv:
        print(f"port {TV_PORT} open: {port_open()}  tv on: {tv_on()}  {TV_OUT} enabled: {output_enabled()}")
        return
    # First reading syncs the output to the TV; after that only changes act.
    last, offs = None, 0
    while True:
        on = tv_on()
        offs = 0 if on else offs + 1
        state = True if on else (False if offs >= OFF_CONFIRM or last is None else last)
        if state != last:
            if output_enabled() != state:
                apply(state)
            set_audio(state)
            last = state
        elif state is False and output_enabled():
            # KWin can refuse the change (e.g. "Atomic modeset test failed" while the screen locks) yet
            # kscreen-doctor still exits 0, so keep retrying while the TV is off and its output is still on.
            log(f"TV off but {TV_OUT} still enabled; retrying")
            apply(False)
        time.sleep(POLL)


if __name__ == "__main__":
    main()
