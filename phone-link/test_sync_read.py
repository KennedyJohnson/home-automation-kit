"""Checks for sync_read.to_mark on made-up threads. Run: python3 test_sync_read.py"""

import sync_read as s

NOW = 1_800_000_000
OLD = NOW - 3600
THREADS = [
    {"thread": "tel:+15550000001", "name": "Sam Lee", "address": "+15550000001", "group": False},
    {"thread": "tel:+15550000002", "name": "Jo", "address": "+15550000002", "group": False},
    {"thread": "group:name:the-crew", "name": "Sam Lee", "address": "+15550000001", "group": True},
    {"thread": "tel:22000", "name": "22000", "address": "22000", "group": False},
]


def m(handle, ts, read=False, outgoing=False):
    return {"handle": handle, "timestamp": ts, "read": read, "outgoing": outgoing}


def note(title, subtitle="", body="hi", app="com.apple.MobileSMS"):
    return {"app_id": app, "title": title, "subtitle": subtitle, "body": body}


# Rule 1: the newest text is read, so older ones are too; newer unread stays (link down).
msgs = {"tel:+15550000002": [m("a", OLD), m("b", OLD + 1, read=True), m("c", OLD + 2)]}
assert s.to_mark(THREADS, msgs, [], NOW, False) == {"tel:+15550000002": ["a"]}

# Link down, nothing read: nothing marked.
msgs = {"tel:+15550000002": [m("a", OLD)]}
assert s.to_mark(THREADS, msgs, [], NOW, False) == {}

# Rule 2: link trusted, no notification for Jo: all of Jo's old unread texts are marked.
assert s.to_mark(THREADS, msgs, [], NOW, True) == {"tel:+15550000002": ["a"]}

# Jo's notification still on the phone: kept unread.
assert s.to_mark(THREADS, msgs, [note("Jo")], NOW, True) == {}

# A text from the last 2 min waits for its notification.
msgs = {"tel:+15550000002": [m("a", OLD), m("z", NOW - 30)]}
assert s.to_mark(THREADS, msgs, [], NOW, True) == {"tel:+15550000002": ["a"]}

# A named-group notification blocks only the group, not Sam's 1:1.
msgs = {"group:name:the-crew": [m("g", OLD)], "tel:+15550000001": [m("s", OLD)]}
assert s.to_mark(THREADS, msgs, [note("Sam Lee", "The Crew")], NOW, True) == {"tel:+15550000001": ["s"]}

# A reply's subtitle ("Replied to you – The Crew") still names the group.
assert s.to_mark(THREADS, msgs, [note("Sam Lee", "Replied to you – The Crew")], NOW, True) == {
    "tel:+15550000001": ["s"]
}

# A group Tether has no thread for: the text sits under the sender, so Sam's 1:1 is blocked.
assert s.to_mark(THREADS, msgs, [note("Sam Lee", "Unknown Group")], NOW, True) == {"group:name:the-crew": ["g"]}

# Unnamed group ("To you & Jo"): sender's 1:1 and every group thread are blocked.
msgs = {"group:name:the-crew": [m("g", OLD)], "tel:+15550000001": [m("s", OLD)], "tel:+15550000002": [m("j", OLD)]}
assert s.to_mark(THREADS, msgs, [note("Sam Lee", "To you & Jo")], NOW, True) == {"tel:+15550000002": ["j"]}

# A notification that matches no thread at all blocks everything.
assert s.to_mark(THREADS, msgs, [note("Someone New")], NOW, True) == {}

# A short code matches by number; other apps' notifications are ignored.
msgs = {"tel:22000": [m("c", OLD)]}
assert s.to_mark(THREADS, msgs, [note("22000")], NOW, True) == {}
assert s.to_mark(THREADS, msgs, [note("Someone New", app="com.burbn.instagram")], NOW, True) == {"tel:22000": ["c"]}

# Outgoing texts never count as the newest read one.
msgs = {"tel:+15550000002": [m("a", OLD), m("o", OLD + 5, read=True, outgoing=True)]}
assert s.to_mark(THREADS, msgs, [], NOW, False) == {}

print("ok")
