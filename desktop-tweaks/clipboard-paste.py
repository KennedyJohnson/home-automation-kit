#!/usr/bin/env python3
"""Meta+V: open Plasma's clipboard menu at the mouse, and paste whatever item gets clicked (Windows-style).

Plasma's menu only copies the clicked item. This waits for the click, then presses Ctrl+V (ydotool).
Gives up after TIMEOUT seconds, so Esc pastes nothing.

Setup: docs/pc-linux-setup.md ("Clipboard menu pastes on click"). Log: journalctl --user -t clipboard-paste
"""
import os
import select
import subprocess
import time

TIMEOUT = 15
SOCKET = "/run/ydotoold.sock"
MATCH = "type='signal',interface='org.kde.klipper.klipper',member='clipboardHistoryUpdated'"


def log(msg):
    subprocess.run(["logger", "-t", "clipboard-paste", msg])


def main():
    # Listen first, so a quick click can't beat the listener.
    mon = subprocess.Popen(["dbus-monitor", "--session", MATCH], stdout=subprocess.PIPE, text=True)
    try:
        time.sleep(0.15)
        subprocess.run(["qdbus6", "org.kde.kglobalaccel", "/component/plasmashell",
                        "org.kde.kglobalaccel.Component.invokeShortcut", "show-on-mouse-pos"], timeout=5)
        end = time.time() + TIMEOUT
        while time.time() < end:
            ready, _, _ = select.select([mon.stdout], [], [], end - time.time())
            if not ready:
                break
            if "member=clipboardHistoryUpdated" in mon.stdout.readline():
                time.sleep(0.2)  # let the menu close and focus return to the window
                # Key codes: 29 = Left Ctrl, 47 = V (:1 press, :0 release)
                r = subprocess.run(["ydotool", "key", "29:1", "47:1", "47:0", "29:0"],
                                   env={**os.environ, "YDOTOOL_SOCKET": SOCKET},
                                   capture_output=True, text=True, timeout=5)
                if r.returncode:
                    log(f"ydotool failed: {r.stderr.strip()[:200]}")
                return
    finally:
        mon.kill()


if __name__ == "__main__":
    main()
