#!/usr/bin/env python3
"""Phone tray for Linux (tested on Kubuntu / KDE Plasma): the Linux port of phone-tray.ps1.

- Tray icon shows the iPhone battery. The menu shows now playing and media controls.
- Each phone notification becomes a desktop popup. Messages popups have an inline Reply box.
- A text the iPhone sends no notification for (link down, phone in hand) still gets a popup, from the text itself.
- Left-click opens messages/calls (tether-web) in a Brave app window.
- The SSH tunnel comes from pi-tunnel.service, not from here.

Needs: sudo apt install python3-pyside6.qtwidgets python3-dbus
Starts at login from ~/.config/autostart/phone-tray.desktop. --selftest prints the status and exits.
"""
import json
import os
import queue
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import uuid

WEB_URL = "http://127.0.0.1:5135/"
INFO_URL = "http://127.0.0.1:5136"
PI = os.environ.get("HOME_PI", "pi@raspberrypi.local")  # your Pi's SSH login
STATE_DIR = os.path.expanduser("~/.local/state/phone-tray")
# Known harmless iPhone alerts: no desktop popup (they still show in the app window). Shortcuts' Send Steps fails
# with this when Messages opens while the phone is locked (CarPlay, Siri); the next run uploads the steps anyway.
QUIET = [("com.apple.shortcuts", "Protected health data is inaccessible")]


SETTLE = 15  # s after the event stream or the iPhone's notification session (re)starts: replayed alerts, no popups
TEXT_WAIT = 8  # s a new text waits for its iPhone notification before it gets a popup of its own


def same_text(a, b):
    """Whether two bodies are the same text (the notification's copy may be cut short)."""
    a, b = " ".join((a or "").split()).lower(), " ".join((b or "").split()).lower()
    n = min(len(a), len(b), 40)
    return n > 0 and a[:n] == b[:n]


def same_message(sender, body, sender2, body2):
    """Whether a Messages notification and a text are the same message: same sender or same words."""
    return (bool(sender) and sender.strip().lower() == (sender2 or "").strip().lower()) or same_text(body, body2)


def text_alert(e, now, opened):
    """Whether a new-text event deserves a popup: incoming, unread, just sent, and not a replay."""
    return (not e.get("outgoing") and not e.get("read") and now - opened >= SETTLE
            and abs(now - (e.get("timestamp") or 0)) < 300)


def text_popup_parts(e):
    """(head, body, reply target or None) for a popup made from a text."""
    thread, name = e.get("thread") or "", e.get("name") or e.get("address") or "Unknown"
    group = thread[len("group:name:"):].replace("-", " ").title() if thread.startswith("group:name:") else ""
    target = (thread, group or name) if thread.startswith(("tel:", "group:name:")) else None
    return "Messages: " + name, "\n".join(x for x in (group, e.get("body")) if x) or " ", target


def clip(s, n):
    return s if len(s) <= n else s[: n - 1] + "…"


def get_status():
    try:
        with urllib.request.urlopen(INFO_URL + "/status", timeout=2) as r:
            return json.load(r)
    except Exception:
        return None


def summarize(s):
    """(battery % or None, tooltip, now-playing line, play label or None when nothing is playing)."""
    if not s or not s.get("connected"):
        tip = "Phone: iPhone not connected to the Pi" if s else "Phone: Pi not reachable"
        return None, tip, "Not connected", None
    # Exact % comes over the LE link, which drops at times: fall back to the last reading with its time.
    if s.get("battery") is not None:
        pct = int(s["battery"]); batt = f"{pct}%"
    elif s.get("battery_last"):
        pct = int(s["battery_last"]["value"])
        batt = f"{pct}% at " + time.strftime("%-I:%M %p", time.localtime(int(s["battery_last"]["at"])))
    else:
        pct = None; batt = "battery unknown"
    t, p = s.get("track") or {}, s.get("player") or {}
    if t.get("title"):
        icon = "▶" if p.get("state") == "playing" else "⏸"
        now = clip(f"{icon} {t['title']} - {t.get('artist', '')}  ({p.get('name', '')})", 70)
        return pct, clip(f"iPhone {batt} | {icon} {t['title']}", 63), now, "Pause" if p.get("state") == "playing" else "Play"
    return pct, f"iPhone {batt}", "Nothing playing", None


def read_events(q):
    """Background thread: tether-web's event stream (SSE) into a queue, reconnecting forever."""
    while True:
        try:
            req = urllib.request.Request(WEB_URL + "api/v1/events", headers={"Accept": "text/event-stream"})
            with urllib.request.urlopen(req, timeout=120) as r:
                q.put({"command": "_stream_open"})
                for raw in r:
                    line = raw.decode("utf-8", "replace").strip()
                    if line.startswith("data:"):
                        try:
                            q.put(json.loads(line[5:].strip()))
                        except ValueError:
                            pass
        except Exception:
            pass
        time.sleep(5)


# Home Automation runs as its own Brave instance (own profile folder): Brave plays all sound through one audio stream
# per instance, so in the main Brave the panel's mute button on this window also muted every Brave tab.
APP_PROFILE = os.path.expanduser("~/.local/share/home-automation-brave")


def app_command(url):
    return ["brave-browser", f"--user-data-dir={APP_PROFILE}", "--no-first-run", "--no-default-browser-check",
            f"--app={url}"]


def open_phone():
    # First launch only: hand the home-automation API token to the app in the URL fragment (never sent to a server).
    # Read from the Pi over SSH so it is never written on the PC; the marker keeps it off later command lines.
    url = WEB_URL
    marker = os.path.join(STATE_DIR, "ha-token-handed-over-brave-instance")  # per profile: separate storage
    if not os.path.exists(marker):
        try:
            tok = subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", PI,
                                  "sed -n 's/^API_TOKEN=//p' ~/home-automation/secrets.env"],
                                 capture_output=True, text=True, timeout=15).stdout.strip().splitlines()
        except Exception:
            tok = []
        if tok:
            url = WEB_URL + "#ha-token=" + urllib.parse.quote(tok[0].strip(), safe="")
            os.makedirs(STATE_DIR, exist_ok=True)
            open(marker, "w").write(time.strftime("%Y-%m-%dT%H:%M:%S"))
    subprocess.Popen(app_command(url), start_new_session=True,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def tel_key(raw):
    """Tetherd's 1:1 thread key for a number (same rule as the app's NotificationReply.tsx)."""
    digits = "".join(c for c in raw if c.isdigit())
    if len(digits) == 10:
        return "tel:+1" + digits
    if len(digits) == 11 and digits.startswith("1"):
        return "tel:+" + digits
    return "tel:+" + digits if len(digits) >= 7 else ""


def reply_thread(e, contacts):
    """(thread, name) to reply to a Messages notification, or ("", name) when there is none.
    Named group (subtitle = group name): tetherd's group thread. 1:1: the sender's first number."""
    title, sub = e.get("title") or "", e.get("subtitle") or ""
    if sub and not sub.lower().startswith("to you"):
        return "group:name:" + "-".join(sub.lower().split()), sub
    if sub:
        return "", title  # unnamed group: only the Messages tab can reply
    tels = (contacts.get(title.lower()) or {}).get("tels") or []
    return (tel_key(tels[0]) if tels else ""), title


def get_contacts():
    try:
        with urllib.request.urlopen(INFO_URL + "/contacts", timeout=5) as r:
            return json.load(r)
    except Exception:
        return None


def send_message(thread, body, op_id):
    """Ask tetherd (through tether-web) to send a text; the result arrives later as a bt_send_result event."""
    data = json.dumps({"command": "bt_send_message", "thread": thread, "body": body, "operation_id": op_id}).encode()
    req = urllib.request.Request(WEB_URL + "api/v1/commands", data=data, method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        urllib.request.urlopen(req, timeout=10).close()
        return True
    except Exception:
        return False


class Notifier:
    """Desktop popups over D-Bus so they can be clicked (opens the app) and, on Plasma, replied to inline.
    Signals arrive on Qt's event loop: Qt on Linux runs GLib's main loop, which dbus-python hooks into."""

    def __init__(self, on_click, on_reply):
        import dbus
        from dbus.mainloop.glib import DBusGMainLoop
        DBusGMainLoop(set_as_default=True)
        self.dbus = dbus
        bus = dbus.SessionBus()
        obj = bus.get_object("org.freedesktop.Notifications", "/org/freedesktop/Notifications")
        self.iface = dbus.Interface(obj, "org.freedesktop.Notifications")
        self.can_reply = "inline-reply" in [str(c) for c in self.iface.GetCapabilities()]
        self.ctx = {}  # popup id -> context (thread, name), kept for the last 200 popups
        self.on_click, self.on_reply = on_click, on_reply
        bus.add_signal_receiver(self._action, "ActionInvoked", "org.freedesktop.Notifications")
        bus.add_signal_receiver(self._replied, "NotificationReplied", "org.freedesktop.Notifications")

    def show(self, head, body, reply_to=None, replace_id=0):
        d = self.dbus
        actions = ["default", "Open"]
        hints = {}
        if reply_to and self.can_reply:
            actions += ["inline-reply", "Reply"]
            hints["x-kde-reply-placeholder-text"] = d.String(f"Reply to {reply_to[1]}")
            hints["x-kde-reply-submit-button-text"] = d.String("Send")
        try:
            nid = int(self.iface.Notify("iPhone", d.UInt32(replace_id), "phone", head, body,
                                        d.Array(actions, signature="s"), d.Dictionary(hints, signature="sv"),
                                        d.Int32(-1)))
        except Exception:
            return 0
        self.ctx[nid] = reply_to
        while len(self.ctx) > 200:
            self.ctx.pop(next(iter(self.ctx)))
        return nid

    def close(self, nid):
        """Take a popup off the screen and out of Plasma's notification history."""
        try:
            self.iface.CloseNotification(self.dbus.UInt32(nid))
        except Exception:
            pass
        self.ctx.pop(nid, None)

    def _action(self, nid, key):
        if int(nid) in self.ctx and str(key) == "default":
            self.on_click()

    def _replied(self, nid, text):
        target = self.ctx.get(int(nid))
        if target and str(text).strip():
            self.on_reply(target, str(text).strip())


def main():
    if "--open" in sys.argv:  # the iPhone panel widget's click: open the app window and exit
        open_phone()
        return
    if "--selftest" in sys.argv:
        s = get_status()
        print("status reachable:", s is not None)
        print("summary:", summarize(s))
        print("app:", " ".join(app_command(WEB_URL)))
        return

    from PySide6.QtCore import QRectF, Qt, QTimer
    from PySide6.QtGui import QAction, QColor, QFont, QIcon, QPainter, QPen, QPixmap
    from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setApplicationName("Phone tray")

    def battery_icon(pct):
        px = QPixmap(32, 32); px.fill(Qt.transparent)
        g = QPainter(px); g.setRenderHint(QPainter.Antialiasing)
        light = QColor(235, 235, 242)
        fill = (QColor(110, 110, 125) if pct is None else QColor(235, 87, 87) if pct <= 20
                else QColor(240, 180, 60) if pct <= 40 else QColor(80, 200, 120))
        g.fillRect(11, 1, 10, 4, light)                       # nub
        g.setPen(QPen(light, 2.4)); g.drawRect(6, 5, 20, 25)  # body
        if pct is not None:
            inner = 21
            h = max(1, round(inner * min(100, max(0, pct)) / 100))
            g.fillRect(8, 7 + inner - h, 16, h, fill)
        else:
            f = QFont(); f.setPixelSize(17); f.setBold(True); g.setFont(f); g.setPen(fill)
            g.drawText(QRectF(6, 6, 20, 24), Qt.AlignCenter, "?")
        g.end()
        return QIcon(px)

    tray = QSystemTrayIcon(battery_icon(None))
    tray.setToolTip("Phone: connecting")
    menu = QMenu()
    menu.addAction("Open messages and calls", open_phone)
    menu.addSeparator()
    now_item = menu.addAction("Not connected"); now_item.setEnabled(False)
    state = {"status": None, "icon_key": "x", "stream_opened": float("inf"), "seen": set(), "ancs": None}

    def media(cmd):
        try:
            req = urllib.request.Request(f"{INFO_URL}/media/{cmd}", method="POST", headers={"X-Phonelink": "1"})
            urllib.request.urlopen(req, timeout=5).close()
        except Exception:
            pass
        QTimer.singleShot(400, update_status)

    prev_item = menu.addAction("Previous", lambda: media("previous"))
    play_item = menu.addAction("Play", lambda: media("toggle"))
    next_item = menu.addAction("Next", lambda: media("next"))
    media_items = (prev_item, play_item, next_item)
    menu.addSeparator()
    menu.addAction("Quit", app.quit)
    tray.setContextMenu(menu)

    def update_status():
        s = get_status(); state["status"] = s
        pct, tip, now, play = summarize(s)
        if str(pct) != state["icon_key"]:
            state["icon_key"] = str(pct); tray.setIcon(battery_icon(pct))
        tray.setToolTip(tip); now_item.setText(now)
        for m in media_items:
            m.setEnabled(play is not None)
        if play:
            play_item.setText(play)

    events = queue.Queue()
    threading.Thread(target=read_events, args=(events,), daemon=True).start()

    contacts = {"data": {}, "at": 0}
    pending = {}  # operation id -> (popup id, name, text, sent at)
    shown = {}  # iPhone notification uid -> desktop popup id (to close it when it is dismissed on the phone)

    def reply(target, text):
        thread, name = target
        op = uuid.uuid4().hex
        if not send_message(thread, text, op):
            notifier.show(f"Not sent to {name}", "Could not reach the Pi. " + clip(text, 200), target)
            return
        pending[op] = (notifier.show(f"Sending to {name}…", clip(text, 250)), name, text, time.time(), target)

    def send_result(e):
        p = pending.pop(str(e.get("operation_id")), None)
        if not p:
            return
        nid, name, text, _, target = p
        if e.get("success"):
            notifier.show(f"Sent to {name}", clip(text, 250), replace_id=nid)
        else:
            notifier.show(f"Not sent to {name}", (e.get("message") or "The iPhone did not send it.") + "\n"
                          + clip(text, 200), target, replace_id=nid)

    def expire_pending():
        for op, (nid, name, text, at, target) in list(pending.items()):
            if time.time() - at > 60:
                del pending[op]
                notifier.show(f"Maybe not sent to {name}", "No answer from the iPhone; check it before retrying.",
                              target, replace_id=nid)

    try:
        notifier = Notifier(open_phone, reply)
    except Exception as err:  # no dbus-python / no notification server: plain popups as before
        print("phone-tray: notification actions off:", err, file=sys.stderr)
        notifier = None

    sms_notes = []  # (time, sender, body) of recent Messages notifications from the iPhone
    text_popups = []  # (time, sender, body, popup id) of popups made from the text itself
    texts_seen = set()  # message handles already considered

    def focus_on():
        s = state["status"]
        return bool(s and (s.get("focus") or {}).get("on"))

    def popup(head, body, target=None, replace_id=0):
        if notifier:
            return notifier.show(clip(head, 63), clip(body, 250), target, replace_id)
        subprocess.Popen(["notify-send", "-a", "iPhone", "-i", "phone", clip(head, 63), clip(body, 250)])
        return 0

    def text_popup(e, at):
        """A text arrived TEXT_WAIT ago: pop it up unless the iPhone's own notification covered it."""
        sender, body = e.get("name") or e.get("address") or "", e.get("body") or ""
        if focus_on() or any(abs(t - at) < 60 and same_message(s, b, sender, body) for t, s, b in sms_notes):
            return
        head, text, target = text_popup_parts(e)
        text_popups.append((time.time(), sender, body, popup(head, text, target)))
        del text_popups[:-50]

    def drain_events():
        while True:
            try:
                e = events.get_nowait()
            except queue.Empty:
                return
            if e.get("command") == "_stream_open":
                state["stream_opened"] = time.time(); state["ancs"] = None; continue
            if e.get("command") == "bt_connection_changed" and "ancs_ready" in e:
                # A new notification session numbers its alerts from 0 again and replays Notification Center:
                # forget the old ids (or new alerts that reuse one stay silent) and sit out the replay.
                ready = e.get("ancs_ready") is True
                if ready and state["ancs"] is not True:
                    state["seen"].clear(); shown.clear()
                    if state["ancs"] is False:
                        state["stream_opened"] = time.time()
                state["ancs"] = ready
                continue
            if e.get("command") == "bt_message":
                handle = str(e.get("handle") or "")
                if handle and handle not in texts_seen:
                    if len(texts_seen) > 2000:
                        texts_seen.clear()
                    texts_seen.add(handle)
                    now = time.time()
                    if text_alert(e, now, state["stream_opened"]):
                        QTimer.singleShot(TEXT_WAIT * 1000, lambda e=e, now=now: text_popup(e, now))
                continue
            if e.get("command") == "bt_send_result":
                send_result(e); continue
            if e.get("command") == "bt_notification_removed":
                # Dismissed or cleared on the iPhone: take our copy off the desktop too.
                nid = shown.pop(str(e.get("uid")), None)
                if nid and notifier:
                    notifier.close(nid)
                continue
            if e.get("command") != "bt_notification":
                continue
            uid = str(e.get("uid"))
            sms = e.get("app_id") == "com.apple.MobileSMS"
            if sms:
                sms_notes.append((time.time(), e.get("title") or "", e.get("body") or ""))
                del sms_notes[:-50]
            # On (re)connect the iPhone replays Notification Center: alert only on new ones.
            if time.time() - state["stream_opened"] < SETTLE or uid in state["seen"]:
                state["seen"].add(uid); continue
            state["seen"].add(uid)
            if focus_on():
                continue  # Focus / DND on the iPhone: stay quiet (still shows in the app window)
            text = " ".join(str(e.get(k) or "") for k in ("title", "subtitle", "body"))
            if any(e.get("app_id", "").lower() == app and msg in text for app, msg in QUIET):
                continue
            head = ": ".join(x for x in (e.get("app_name"), e.get("title")) if x)
            body = "\n".join(x for x in (e.get("subtitle"), e.get("body")) if x) or " "
            if not notifier:
                popup(head, body)
                continue
            target, replace = None, 0
            if sms:
                # Late notification for a text that already got its own popup: update that popup, not a second one.
                replace = next((nid for t, s, b, nid in text_popups if time.time() - t < 120
                                and same_message(e.get("title") or "", e.get("body") or "", s, b)), 0)
                if time.time() - contacts["at"] > 600:
                    c = get_contacts()
                    if c is not None:
                        contacts.update(data=c, at=time.time())
                thread, name = reply_thread(e, contacts["data"])
                target = (thread, name) if thread else None
            nid = popup(head, body, target, replace)
            if nid:
                shown[uid] = nid
                while len(shown) > 200:
                    shown.pop(next(iter(shown)))

    tray.activated.connect(lambda r: open_phone() if r == QSystemTrayIcon.Trigger else None)
    menu.aboutToShow.connect(update_status)
    tray.show()
    t1 = QTimer(); t1.timeout.connect(update_status); t1.start(5000)
    t2 = QTimer(); t2.timeout.connect(drain_events); t2.start(1000)
    if notifier:
        t3 = QTimer(); t3.timeout.connect(expire_pending); t3.start(5000)
    update_status()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
