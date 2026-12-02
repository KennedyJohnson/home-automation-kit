#!/usr/bin/env python3
"""Move group texts that Tether filed as 1:1 into their group, using only the message store.

Tether can only tell a group text from a 1:1 text by the iPhone notification that arrives with it, and the
notification link is down much of the time (the iPhone rarely reopens it). This works without it, from the
real member lists in ~/.config/tether/groups.json:

- a reaction quoting a message ("Loved “...”") belongs where the quoted message is;
- a text sent while other members of one group are talking (within 15 min) belongs to that group;
- a reaction quoting someone outside a group rules that group out;
- ties go to the group with the most recent activity; single-sender stretches stay 1:1;
- a text whose own notification had no group line is a real 1:1 text (a side chat with a group member) and
  never moves (le-watchdog saves those notifications, refile_groups.saved_direct()).

    python3 infer_groups.py            # dry run: print what would move
    python3 infer_groups.py --apply    # move them (backup kept)
    python3 infer_groups.py --auto     # timer: apply only if something moves

Moving means restarting tetherd, which drops the notification (LE) link. A short LE scan right after brings it back
(~20 s, the same scan le-watchdog uses). If the same texts would move again on the next run, the move did not stick
(tetherd re-filed them), so --auto skips them instead of restarting tetherd every 20 minutes.
"""

import json
import os
import re
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import refile_groups as r  # noqa: E402

GROUPS = os.path.expanduser("~/.config/tether/groups.json")
WINDOW = 15 * 60
LAST_MOVE = os.path.expanduser("~/.cache/phonelink/infer-last-move.json")
QUOTE = re.compile(
    r"^(?:Liked|Loved|Disliked|Laughed at|Emphasized|Questioned|Reacted .{1,24}? to|"
    r"\S+ (?:liked|loved|disliked|laughed at|emphasized|questioned)) “(.+?)”?\s*$",
    re.S,
)
IMAGE_REACTION = re.compile(
    r"^(?:(?:Liked|Loved|Disliked|Laughed at|Emphasized|Questioned)|Reacted .{1,24}? to|"
    r"\S+ (?:liked|loved|disliked|laughed at|emphasized|questioned)) an? "
    r"(?:image|photo|video|movie|sticker|attachment|gif)$",
    re.I,
)


def norm(text):
    return " ".join((text or "").replace("…", "").split()).lower()


def quoted(body):
    m = QUOTE.match((body or "").strip())
    return norm(m.group(1))[:25] if m else ""


def infer(msgs, rosters, direct=frozenset()):
    """Return {index in msgs: group thread} for incoming 1:1 messages that belong to a group.

    direct: (sender's last 10 digits, text) pairs whose notification showed them as 1:1; those never move."""

    def sender(m):
        return r.digits(m.get("address") or m.get("thread"))

    def incoming(m):
        return (
            str(m.get("outgoing")) not in ("True", "true")
            and m.get("outgoing") is not True
        )

    groups_of = {}
    for g, members in rosters.items():
        for tel in members:
            groups_of.setdefault(tel, set()).add(g)
    ts = [int(m.get("timestamp") or 0) for m in msgs]
    thread = [str(m.get("thread", "")) for m in msgs]
    try:  # handles of real 1:1 texts that the rules below would wrongly move (moved back by hand once)
        keep = set(
            json.load(open(os.path.expanduser("~/.config/phonelink/keep-1to1.json")))
        )
    except (OSError, ValueError):
        keep = set()
    cand = [
        i
        for i, m in enumerate(msgs)
        if incoming(m)
        and thread[i].startswith("tel:")
        and sender(m) in groups_of
        and m.get("handle") not in keep
        and (sender(m), (m.get("body") or "").strip()) not in direct
    ]

    # Quote links: message i reacts to message j (latest earlier message whose text starts with the quote).
    link = {}
    for i, m in enumerate(msgs):
        q = quoted(m.get("body"))
        if not q:
            continue
        best = None
        for j, other in enumerate(msgs):
            if (
                j != i
                and 0 <= ts[i] - ts[j] <= 3 * 86400
                and norm(other.get("body")).startswith(q)
            ):
                if best is None or ts[j] > ts[best]:
                    best = j
        if best is not None:
            link[i] = best
    # Reactions to a photo, video or sticker ("Loved an image") quote no text: link them to the latest earlier
    # attachment someone else sent within 3 hours.
    for i, m in enumerate(msgs):
        if i in link or not IMAGE_REACTION.match((m.get("body") or "").strip()):
            continue
        best = None
        for j, other in enumerate(msgs):
            if (
                j != i
                and 0 <= ts[i] - ts[j] <= 3 * 3600
                and (other.get("body") or "").startswith("Attachment:")
                and sender(other) != sender(m)
            ):
                if best is None or ts[j] > ts[best]:
                    best = j
        if best is not None:
            link[i] = best
    linked = {}
    for i, j in link.items():
        linked.setdefault(i, set()).add(j)
        linked.setdefault(j, set()).add(i)

    assigned = {i: t for i, t in enumerate(thread) if t in rosters}
    for _ in range(3):  # later passes use earlier answers as context
        changed = False
        last_seen = {}
        for i in sorted(assigned, key=lambda k: ts[k]):
            last_seen.setdefault(assigned[i], []).append(ts[i])
        for i in cand:
            if i in assigned and not thread[i].startswith("tel:"):
                continue
            s = sender(msgs[i])
            near = [
                j
                for j in range(len(msgs))
                if j != i
                and abs(ts[j] - ts[i]) <= WINDOW
                and incoming(msgs[j])
                and sender(msgs[j]) != s
            ]
            near_senders = {sender(msgs[j]) for j in near}
            quote_senders = {
                sender(msgs[j])
                for j in linked.get(i, ())
                if incoming(msgs[j]) and sender(msgs[j]) != s
            }
            scores = {}
            for g in groups_of[s]:
                if any(q not in rosters[g] for q in quote_senders):
                    continue  # reacting with someone outside this group
                members_near = len(near_senders & rosters[g])
                quotes_in = sum(1 for j in linked.get(i, ()) if assigned.get(j) == g)
                anchor_near = any(assigned.get(j) == g for j in near)
                # One other member texting nearby is not enough (it may be a 1:1 chat about them).
                if not (
                    members_near >= 2
                    or quotes_in
                    or anchor_near
                    or (quote_senders & rosters[g])
                ):
                    continue
                # Another member reacting to this text (or this text quoting theirs) while both sit in 1:1 threads:
                # they both saw it, so it was in a conversation they share.
                quote_member = bool(quote_senders & rosters[g])
                score = members_near + 3 * quotes_in + 2 * anchor_near + 2 * quote_member
                if score:
                    recent = max(
                        [t for t in last_seen.get(g, []) if t <= ts[i]], default=0
                    )
                    scores[g] = (score, recent, -len(rosters[g]))
            if not scores:
                continue
            ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
            if len(ranked) > 1 and ranked[0][1] == ranked[1][1]:
                continue  # a real tie: leave it 1:1
            if len(ranked) > 1 and ranked[0][1][0] == ranked[1][1][0]:
                infer.guessed.add(
                    i
                )  # same evidence for two groups, decided by recent activity
            else:
                infer.guessed.discard(i)
            if assigned.get(i) != ranked[0][0]:
                assigned[i] = ranked[0][0]
                changed = True
        if not changed:
            break
    return {i: g for i, g in assigned.items() if i in cand}


infer.guessed = set()


def reconnect_le():
    """The restart dropped the notification link; a short LE scan lets the kernel reconnect it (see le-watchdog)."""
    for _ in range(3):
        time.sleep(5)
        subprocess.run(["bluetoothctl", "--timeout", "15", "scan", "le"], capture_output=True, timeout=40)
        time.sleep(3)
        if link_up():
            print("notification link back")
            return
    print("notification link still down; le-watchdog keeps trying")


def link_up():
    out = subprocess.run(
        ["tether", "--bt-connection"], capture_output=True, text=True, timeout=20
    ).stdout
    return bool(re.search(r"^LE:\s*yes", out, re.M))


def load():
    rosters = {
        g: {r.digits(t) for t in tels}
        for g, tels in json.load(open(GROUPS, encoding="utf-8")).items()
    }
    lines = open(r.HISTORY, encoding="utf-8").read().splitlines()
    return rosters, lines


def index_for(lines, rosters):
    msgs = [json.loads(line) for line in lines]
    index = {}
    for i, g in infer(msgs, rosters, r.saved_direct()).items():
        m = msgs[i]
        index.setdefault(
            (
                r.digits(m.get("address") or m.get("thread")),
                (m.get("body") or "").strip(),
            ),
            set(),
        ).add(g.split(":", 2)[2])
    for (
        tel,
        body,
        group,
    ) in r.saved_pairs():  # notification matches saved while the link was up
        index.setdefault((tel, body), set()).add(group)
    return index


if __name__ == "__main__":
    rosters, lines = load()
    moved, _ = r.refile(lines, index_for(lines, rosters))
    if "--apply" not in sys.argv and "--auto" not in sys.argv:
        import datetime

        msgs = [json.loads(line) for line in lines]
        for i, g in sorted(
            infer(msgs, rosters, r.saved_direct()).items(),
            key=lambda kv: int(msgs[kv[0]].get("timestamp") or 0),
        ):
            m = msgs[i]
            when = datetime.datetime.fromtimestamp(
                int(m.get("timestamp") or 0)
            ).strftime("%m-%d %H:%M")
            flag = "GUESS" if i in infer.guessed else "     "
            print(
                when,
                flag,
                g.split(":", 2)[2][:14].ljust(14),
                (m.get("name") or "")[:10].ljust(10),
                (m.get("body") or "").replace("\n", " ")[:40],
            )
        print(f"would move {len(moved)} (duplicates counted once per stored copy)")
        sys.exit(0)
    if not moved:
        print("nothing to move")
        sys.exit(0)
    key = json.dumps(sorted(set(moved)), ensure_ascii=False)
    if "--auto" in sys.argv:
        try:
            last = open(LAST_MOVE, encoding="utf-8").read()
        except OSError:
            last = ""
        if key == last:
            print(f"{len(moved)} to move, skipped: the same texts were moved last run and did not stay")
            sys.exit(0)
    le_was_up = link_up()
    subprocess.run(["systemctl", "--user", "stop", "tetherd"], check=True)
    try:
        rosters, lines = load()
        r.shutil.copy2(r.HISTORY, r.HISTORY + f".bak-{int(r.time.time())}")
        moved, out = r.refile(lines, index_for(lines, rosters))
        with open(r.HISTORY + ".tmp", "w", encoding="utf-8") as f:
            f.write("\n".join(out) + "\n")
        os.chmod(r.HISTORY + ".tmp", 0o600)
        os.replace(r.HISTORY + ".tmp", r.HISTORY)
        print(f"moved {len(moved)} messages into group threads")
        os.makedirs(os.path.dirname(LAST_MOVE), exist_ok=True)
        with open(LAST_MOVE, "w", encoding="utf-8") as f:
            f.write(key)
    finally:
        subprocess.run(["systemctl", "--user", "start", "tetherd"], check=True)
    if le_was_up:
        reconnect_le()
