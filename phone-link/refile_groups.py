#!/usr/bin/env python3
"""Move stored group-chat messages that Tether filed as 1:1 into their group thread (one-off repair).

Tether files a group message under its group only when the Messages notification arrives within 30 s of it, so
messages from before group support was on (or pulled at reconnect) sit in the sender's 1:1 thread. The iPhone's
notification list still has their group name (subtitle). Run on the Pi (it stops and restarts tetherd itself):

    python3 refile_groups.py --dry-run   # show what would move, change nothing
    python3 refile_groups.py --known pairs.json   # also use [tel, text prefix, group] pairs seen earlier
    python3 refile_groups.py

Keeps a backup next to the history file. Matches on exact text + sender number, and leaves ambiguous ones alone.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request

HISTORY = os.path.expanduser("~/.local/share/tether/messages.ndjson")
# Matches saved while the notification link was up, so a refile still works after the iPhone clears them.
PAIRS = os.path.expanduser("~/.cache/phonelink/group-pairs.json")
# Texts whose notification had no group line (real 1:1 texts), so infer_groups never moves them into a group.
DIRECT = os.path.expanduser("~/.cache/phonelink/direct-pairs.json")
DIRECT_KEEP = 5000  # newest pairs kept


def slug(name):
    return "-".join(name.strip().lower().split())


def digits(value):
    return re.sub(r"\D", "", value or "")[-10:]


def notifications():
    """The mirrored notification list, via tether-web (one bt_notifications event after asking for it)."""
    stream = urllib.request.urlopen(
        urllib.request.Request(
            "http://127.0.0.1:5135/api/v1/events",
            headers={"Accept": "text/event-stream"},
        ),
        timeout=15,
    )
    urllib.request.urlopen(
        urllib.request.Request(
            "http://127.0.0.1:5135/api/v1/commands",
            data=json.dumps({"command": "bt_list_notifications"}).encode(),
            headers={"Content-Type": "application/json"},
        ),
        timeout=10,
    )
    deadline = time.time() + 10
    for raw in stream:
        line = raw.decode("utf-8", "replace").strip()
        if line.startswith("data:") and '"bt_notifications"' in line:
            return json.loads(line[5:])["notifications"]
        if time.time() > deadline:
            break
    return []


def clean_pair(title, subtitle, body):
    """Notification (sender name, subtitle, text) as the stored message has it: iOS writes replies' subtitle as
    "Replied to you – Group" and reactions' text as "Sydney Rakow laughed at “…”" (stored: "Laughed at “…”")."""
    subtitle = re.sub(r"^Replied to .+? [–—-] ", "", subtitle.strip())
    if re.match(r"(?i)replied to\b", subtitle):  # "Replied to you" with no group after it: a 1:1 reply
        subtitle = ""
    body = body.strip()
    if title and body.lower().startswith(title.lower() + " "):
        rest = body[len(title) + 1 :]
        if re.match(r"(?:liked|loved|disliked|laughed at|emphasized|questioned|reacted)\b", rest):
            body = rest[:1].upper() + rest[1:]
    return subtitle, body


def group_index(direct=None):
    """(sender's last 10 digits, text) -> {group names}, from Messages notifications that name a group.

    direct: a set that also collects (digits, text) of Messages notifications with no group line (1:1 texts)."""
    contacts = json.load(
        urllib.request.urlopen("http://127.0.0.1:5136/contacts", timeout=10)
    )
    tels = {
        name: {digits(t) for t in v.get("tels", [])} for name, v in contacts.items()
    }
    index = {}
    for n in notifications():
        sub, title, body = (
            n.get("subtitle") or "",
            n.get("title") or "",
            (n.get("body") or "").strip(),
        )
        sub, body = clean_pair(title, sub, body)
        if n.get("app_id") != "com.apple.MobileSMS":
            continue
        if not sub:
            if direct is not None:
                direct.update((tel, body) for tel in tels.get(title.lower(), ()))
            continue
        if re.match(r"(?i)to you\b", sub):
            continue
        for tel in tels.get(title.lower(), ()):
            index.setdefault((tel, body), set()).add(sub)
    return index


# Unpatched tetherd takes iOS's reply subtitle as the group name:
# "Replied to Alice Moss – Book Club" -> group:name:replied-to-alice-moss-–-book-club.
REPLY_THREAD = re.compile(r"^group:name:replied-to-.+?-[–—-]-(.+)$")


def reply_thread_fix(m):
    """The thread a "Replied to …" pseudo-group message belongs in, or "" when it is not one."""
    thread = str(m.get("thread", ""))
    if not thread.startswith("group:name:replied-to-"):
        return ""
    match = REPLY_THREAD.match(thread)
    if match:
        return "group:name:" + match.group(1)
    address = m.get("address") or ""
    # "Replied to you" with no group after it: a reply in a 1:1 chat
    return "tel:" + address if digits(address) else ""


def refile(lines, index):
    moved, out, seen = [], [], set()
    for line in lines:
        m = json.loads(line)
        fixed = reply_thread_fix(m)
        if fixed:
            m["thread"] = fixed
            moved.append((fixed, (m.get("body") or "")[:40]))
        # Same line stored twice: keep the first. The handle is part of the key: copies of one text can carry
        # different phone handles, and dropping the one the phone still lists makes tetherd re-add it as 1:1.
        same = (
            m.get("handle"),
            m.get("thread"),
            m.get("timestamp"),
            m.get("outgoing"),
            m.get("body"),
        )
        if same in seen:
            continue
        seen.add(same)
        key = (
            digits(m.get("address") or m.get("thread")),
            (m.get("body") or "").strip(),
        )
        names = {
            slug(n) for n in index.get(key, set())
        }  # "Lowballing FB" and "lowballing-fb" are one group
        if (
            not m.get("outgoing")
            and str(m.get("thread", "")).startswith("tel:")
            and len(names) == 1
        ):
            m["thread"] = "group:name:" + slug(next(iter(names)))
            moved.append((m["thread"], (m.get("body") or "")[:40]))
        out.append(json.dumps(m, ensure_ascii=False))
    return moved, out


def known(path):
    """Pairs seen earlier, when the notifications were still on the phone: [[tel, text prefix, group], ...]."""
    return [
        (digits(tel), prefix, group)
        for tel, prefix, group in json.load(open(path, encoding="utf-8"))
    ]


def saved_direct():
    """(digits, text) pairs of texts known to be 1:1 from their own notification."""
    try:
        return {(tel, body) for tel, body in json.load(open(DIRECT, encoding="utf-8"))}
    except (OSError, ValueError, TypeError):
        return set()


def saved_pairs():
    try:
        out = []
        for tel, body, group in json.load(open(PAIRS, encoding="utf-8")):
            group, _ = clean_pair("", group, "")
            out.append((tel, body, group))
            if re.match(r"\S+ \S+ (?:liked|loved|disliked|laughed at|emphasized|questioned|reacted)\b", body):
                # older snapshots kept the reaction as "Name Surname laughed at …": add the stored form too
                rest = body.split(" ", 2)[2]
                out.append((tel, rest[:1].upper() + rest[1:], group))
        return out
    except (OSError, ValueError):
        return []


if __name__ == "__main__":
    if (
        "--snapshot" in sys.argv
    ):  # called by le-watchdog while the link is up: keep matches for later refiles
        direct = set()
        pairs = set(map(tuple, saved_pairs())) | {
            (tel, body, next(iter(g)))
            for (tel, body), g in group_index(direct).items()
            if len(g) == 1
        }
        os.makedirs(os.path.dirname(PAIRS), exist_ok=True)
        with open(PAIRS + ".tmp", "w", encoding="utf-8") as f:
            json.dump(sorted(pairs), f, ensure_ascii=False)
        os.replace(PAIRS + ".tmp", PAIRS)
        # 1:1 pairs: append new ones, keep the newest DIRECT_KEEP (file order is oldest first)
        try:
            old_direct = [tuple(p) for p in json.load(open(DIRECT, encoding="utf-8"))]
        except (OSError, ValueError, TypeError):
            old_direct = []
        known = set(old_direct)
        merged = (old_direct + sorted(p for p in direct if p not in known))[-DIRECT_KEEP:]
        with open(DIRECT + ".tmp", "w", encoding="utf-8") as f:
            json.dump(merged, f, ensure_ascii=False)
        os.replace(DIRECT + ".tmp", DIRECT)
        sys.exit(0)
    index = group_index()  # needs tetherd + tether-web up
    for (
        tel,
        body,
        group,
    ) in (
        saved_pairs()
    ):  # matches saved earlier, when the notifications were still there
        index.setdefault((tel, body), set()).add(group)
    if "--known" in sys.argv:
        pairs = known(sys.argv[sys.argv.index("--known") + 1])
        for line in open(HISTORY, encoding="utf-8"):
            m = json.loads(line)
            body = (m.get("body") or "").strip()
            for tel, prefix, group in pairs:
                if digits(
                    m.get("address") or m.get("thread")
                ) == tel and body.startswith(prefix):
                    index.setdefault((tel, body), set()).add(group)
    if "--dry-run" in sys.argv:
        print(f"{len(index)} group notifications indexed")
        moved, _ = refile(open(HISTORY, encoding="utf-8").read().splitlines(), index)
        for thread, body in moved:
            print(thread, "|", body)
        sys.exit(0)
    if (
        "--auto" in sys.argv
    ):  # called by le-watchdog: only touch tetherd when something actually needs moving
        moved, _ = refile(open(HISTORY, encoding="utf-8").read().splitlines(), index)
        if not moved:
            print("nothing to move")
            sys.exit(0)
    # Edit the history only while tetherd is stopped, or it would write its own copy back.
    subprocess.run(["systemctl", "--user", "stop", "tetherd"], check=True)
    try:
        lines = open(HISTORY, encoding="utf-8").read().splitlines()
        shutil.copy2(HISTORY, HISTORY + f".bak-{int(time.time())}")
        moved, out = refile(lines, index)
        with open(HISTORY + ".tmp", "w", encoding="utf-8") as f:
            f.write("\n".join(out) + "\n")
        os.chmod(HISTORY + ".tmp", 0o600)
        os.replace(HISTORY + ".tmp", HISTORY)
        print(f"moved {len(moved)} of {len(lines)} messages into group threads")
    finally:
        subprocess.run(["systemctl", "--user", "start", "tetherd"], check=True)
