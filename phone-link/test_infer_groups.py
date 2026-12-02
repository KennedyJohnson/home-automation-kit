"""Checks for infer_groups.infer on a made-up message store. Run: python3 test_infer_groups.py"""

import infer_groups as ig

A, B, C, D, X = "5550000001", "5550000002", "5550000003", "5550000004", "5559999999"
ROSTERS = {
    "group:name:small": {A, B, C},
    "group:name:big": {A, B, C, D},
    "group:name:other": {A, D},
}
T0 = 1_800_000_000


def msg(sender, minute, body, thread=None, outgoing=False):
    return {
        "address": "+1" + sender,
        "thread": thread or "tel:+1" + sender,
        "timestamp": T0 + minute * 60,
        "body": body,
        "outgoing": outgoing,
        "handle": f"{sender}-{minute}-{body[:5]}",
    }


def run(msgs):
    return {msgs[i]["body"]: g for i, g in ig.infer(msgs, ROSTERS).items()}


# A single sender with nobody else around stays 1:1.
assert run([msg(A, 0, "are you free tonight?")]) == {}

# One other member texting nearby is not enough: it may be a 1:1 chat about them.
assert run([msg(A, 0, "the gang would not go"), msg(D, 10, "anyone around?")]) == {}

# A reaction quoting a message already in a group goes to that group.
got = run(
    [
        msg(B, 0, "I made it speak German", thread="group:name:small"),
        msg(A, 2, "Laughed at “I made it speak German”"),
    ]
)
assert got == {"Laughed at “I made it speak German”": "group:name:small"}, got

# A reaction to a photo goes where the photo is.
got = run(
    [
        msg(D, 0, "Attachment: 1 Photo", thread="group:name:other"),
        msg(A, 3, "Loved an image"),
    ]
)
assert got == {"Loved an image": "group:name:other"}, got

# Three members of both groups talking: the group active most recently wins, else the smaller group.
burst = [msg(A, 0, "lol"), msg(B, 1, "same"), msg(C, 2, "fr")]
assert set(run(burst).values()) == {"group:name:small"}, run(burst)
recent_big = [msg(B, -30, "earlier", thread="group:name:big")] + burst
assert set(run(recent_big).values()) == {"group:name:big"}, run(recent_big)

# Someone outside a group joining in (D) rules out the small group: the conversation is in "big".
got = run(
    [
        msg(A, 0, "Halloween?"),
        msg(B, 1, "trunk or treat"),
        msg(D, 2, "Loved “trunk or treat”"),
    ]
)
assert set(got.values()) == {"group:name:big"}, got

# Unknown senders and outgoing texts are never moved.
assert run([msg(X, 0, "hi"), msg(A, 1, "yo", outgoing=True), msg(B, 1, "yo")]) == {}

print("infer_groups checks passed")

# A text whose own notification showed it as 1:1 stays 1:1, even right after the group was talking
# (here: B's side chat).
side_chat = [
    msg(A, 0, "on my way", thread="group:name:small"),
    msg(C, 1, "same", thread="group:name:small"),
    msg(B, 2, "did you see what she said"),
]
assert {side_chat[i]["body"] for i in ig.infer(side_chat, ROSTERS)} == {"did you see what she said"}
assert ig.infer(side_chat, ROSTERS, direct={(B, "did you see what she said")}) == {}

# A reaction filed in one member's 1:1 thread quoting another member's 1:1 text: both were in their shared group.
# (D is in "big" and "other" with A; with B only in "big", so B and D share exactly one group.)
cross = [
    msg(D, 0, "who is bringing chairs"),
    msg(B, 3, "Laughed at “who is bringing chairs”"),
]
assert {cross[i]["body"]: g for i, g in ig.infer(cross, ROSTERS).items()} == {
    "who is bringing chairs": "group:name:big",
    "Laughed at “who is bringing chairs”": "group:name:big",
}

# "Replied to …" pseudo-groups from tetherd's unpatched subtitle parsing go back where they belong.
import refile_groups as rg

assert rg.reply_thread_fix({"thread": "group:name:replied-to-alice-moss-–-the-book-club"}) == (
    "group:name:the-book-club"
)
assert rg.reply_thread_fix({"thread": "group:name:replied-to-you---hikers"}) == "group:name:hikers"
assert rg.reply_thread_fix({"thread": "group:name:replied-to-you", "address": "+15550000001"}) == "tel:+15550000001"
assert rg.reply_thread_fix({"thread": "group:name:hikers"}) == ""
assert rg.reply_thread_fix({"thread": "tel:+15550000001"}) == ""

# Notification subtitles: replies name the group after the dash; a bare "Replied to you" is a 1:1 reply.
assert rg.clean_pair("Alice", "Replied to Bob – Book Club", "hi") == ("Book Club", "hi")
assert rg.clean_pair("Alice", "Replied to you", "hi") == ("", "hi")
assert rg.clean_pair("Alice", "Book Club", "Alice loved “x”") == ("Book Club", "Loved “x”")

print("ok")
