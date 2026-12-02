#!/usr/bin/env python3
"""Mark texts read on the PC once they have been read on the iPhone.

The iPhone's message link (MAP) keeps reporting texts as unread after they are read on the phone, so Tether's
unread counts only ever grow. Two signals do reach the Pi, and this uses them (timer, every 2 min):

1. The newest text in a conversation is read: every older one there is read too.
2. The notification link is up and the iPhone has no Messages notification left for a conversation: it was opened
   or cleared on the phone (iOS removes a conversation's notifications when it is opened), so it is read.
   Skipped for a conversation while a Messages notification that cannot be tied to one thread might be its own,
   for texts newer than 2 min (their notification may still be on its way), and for 90 s after the link comes up
   (the iPhone is still replaying what is on it).

    python3 sync_read.py            # dry run: print what would be marked
    python3 sync_read.py --apply    # mark them (also marks them read on the iPhone, where they already are)
"""

import json
import os
import queue
import re
import sys
import threading
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import refile_groups as r  # noqa: E402

BASE = "http://127.0.0.1:5135/api/v1"
MESSAGES_APP = "com.apple.MobileSMS"
SETTLE = 120  # s: a text this new may still be waiting for its notification
REPLAY = 90  # s after the notification link comes up before its list is trusted
READY_SINCE = os.path.expanduser("~/.cache/phonelink/ancs-ready-since")
ALL = "*"


def sender_threads(title, threads):
    """Threads whose contact name or number is the notification's title."""
    tel = r.digits(title) if len(r.digits(title)) >= 5 else ""
    return {
        t["thread"]
        for t in threads
        if title and (t.get("name") or "").lower() == title.lower()
        or tel and r.digits(t.get("address")) == tel
    }


def blocked_by(n, threads):
    """Thread keys a Messages notification still on the phone could belong to (ALL when it cannot be placed)."""
    title = (n.get("title") or "").strip()
    sub, _ = r.clean_pair(title, n.get("subtitle") or "", n.get("body") or "")
    senders = {k for k in sender_threads(title, threads) if not k.startswith("group:")}
    if sub and not re.match(r"(?i)to you\b", sub):  # named group
        group = "group:name:" + r.slug(sub)
        if any(t["thread"] == group for t in threads):
            return {group}
        return senders or {ALL}  # a group Tether has not set up files the text under the sender
    if sub:  # unnamed group ("To you & Sam"): sender's 1:1 or any group thread
        return (senders | {t["thread"] for t in threads if t.get("group")}) if senders else {ALL}
    return senders or {ALL}


def to_mark(threads, messages, notifications, now, link_trusted):
    """{thread: [handles]} to mark read. messages: {thread: [message, ...]} for threads with unread texts."""
    blocked = set()
    if link_trusted:
        for n in notifications:
            if n.get("app_id") == MESSAGES_APP:
                blocked |= blocked_by(n, threads)
    out = {}
    for key, msgs in messages.items():
        inc = sorted((m for m in msgs if not m.get("outgoing")), key=lambda m: m["timestamp"])
        unread = [m for m in inc if not m.get("read")]
        if not unread:
            continue
        newest_read = max((m["timestamp"] for m in inc if m.get("read")), default=None)
        if newest_read is not None:  # rule 1
            pick = [m for m in unread if m["timestamp"] <= newest_read]
        else:
            pick = []
        if link_trusted and ALL not in blocked and key not in blocked:  # rule 2
            pick = [m for m in unread if m["timestamp"] <= now - SETTLE]
        if pick:
            out[key] = [m["handle"] for m in pick]
    return out


class Tether:
    def __init__(self):
        self.q = queue.Queue()
        threading.Thread(target=self._listen, daemon=True).start()

    def _listen(self):
        req = urllib.request.Request(BASE + "/events", headers={"Accept": "text/event-stream"})
        for raw in urllib.request.urlopen(req, timeout=60):
            line = raw.decode("utf-8", "replace").strip()
            if line.startswith("data:"):
                self.q.put(json.loads(line[5:]))

    def send(self, command):
        urllib.request.urlopen(
            urllib.request.Request(
                BASE + "/commands",
                data=json.dumps(command).encode(),
                headers={"Content-Type": "application/json"},
            ),
            timeout=10,
        )

    def wait(self, name, timeout=10):
        end = time.time() + timeout
        while time.time() < end:
            try:
                e = self.q.get(timeout=max(0.1, end - time.time()))
            except queue.Empty:
                break
            if e.get("command") == name:
                return e
        return None


def link_trusted(ready, now):
    """True once the notification link has been up for REPLAY seconds (remembered across runs)."""
    if not ready:
        try:
            os.remove(READY_SINCE)
        except OSError:
            pass
        return False
    try:
        since = float(open(READY_SINCE).read())
    except (OSError, ValueError):
        os.makedirs(os.path.dirname(READY_SINCE), exist_ok=True)
        with open(READY_SINCE, "w") as f:
            f.write(str(now))
        return False
    return now - since >= REPLAY


def main():
    apply = "--apply" in sys.argv
    t = Tether()
    time.sleep(1)  # the stream starts with the current connection state
    conn = t.wait("bt_connection_changed", 5) or {}
    now = time.time()
    trusted = link_trusted(conn.get("ancs_ready") is True, now)
    notifications = []
    if trusted:
        t.send({"command": "bt_list_notifications"})
        e = t.wait("bt_notifications")
        if e is None:
            trusted = False  # no list: cannot tell what is still on the phone
        else:
            notifications = e["notifications"]
    t.send({"command": "bt_list_threads"})
    e = t.wait("bt_threads")
    if e is None:
        print("no thread list from tether-web")
        return 1
    threads = e["threads"]
    messages = {}
    for th in threads:
        if th.get("unread"):
            t.send({"command": "bt_list_messages", "thread": th["thread"]})
            e = t.wait("bt_messages")
            if e is not None and e.get("thread", th["thread"]) == th["thread"]:
                messages[th["thread"]] = e["messages"]
    marks = to_mark(threads, messages, notifications, now, trusted)
    names = {th["thread"]: th.get("name") or th["thread"] for th in threads}
    for key, handles in marks.items():
        print(f"{'marking' if apply else 'would mark'} {len(handles)} read: {key} ({names.get(key)})")
        if apply:
            for i in range(0, len(handles), 50):
                t.send({"command": "bt_mark_read", "handles": handles[i : i + 50], "read": True})
    if not marks:
        print(f"nothing to mark (notification link {'trusted' if trusted else 'not used'})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
