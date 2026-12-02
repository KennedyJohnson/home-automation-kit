#!/usr/bin/env python3
"""Now playing (Apple Media Service) + exact battery from the paired iPhone, served on 127.0.0.1:5136.

GET  /status        -> {"connected", "battery" (exact, live), "battery_last": {"value", "at"}, "player", "track"}
GET  /photo?tel=&name= -> contact photo (JPEG) or 404
GET  /appicon?bundle=  -> notification app icon (PNG, App Store lookup, cached) or 404
GET  /contacts         -> {lowercase name: {tels, org, title, nickname, birthday, address, emails, url}} (what cards have)
GET  /history          -> {thread: lowercase text of stored messages} (search)
GET  /notifications/cleared -> notifications the iPhone cleared in the last 24 h, newest first (each has "cleared_at")
GET  /groups           -> {"group:name:hoopers": ["tel:+1...", ...]} from Tether's groups.json (group avatars)
GET  /art?artist=&title= -> album cover for a track (Apple music catalog, then Deezer; cached) or 404
/status also carries "focus": {"on", "name", "since"} from home-automation's POST /phone/focus (iOS Shortcut).
POST /media/<cmd>   -> play|pause|toggle|next|previous|volup|voldown|skipfwd|skipback (needs header X-Phonelink: 1)
POST /media/volume/<n> -> n volume steps (-16..16) in one call (same header)

Contact photos: Tether drops PHOTO from its contact sync, so this pulls the phonebook again with photos (PBAP via
obexd), borrowing the iPhone's single PBAP connection with `tether --bt-release pbap` / `--bt-claim pbap`.

AMS ids from Pebble's open-source client (google/pebble ams_types.h / ams_definition.h).
Uses only system packages: python3-dbus, python3-gi.
"""
import base64
import hashlib
import json
import os
import re
import socket
import subprocess
import tempfile
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import dbus
import dbus.mainloop.glib
from gi.repository import GLib

PORT = 5136
AMS_SERVICE = "89d3502b-0f36-433a-8ef4-c502ad55f8dc"
REMOTE_COMMAND = "9b3c81d8-57b1-4a8a-b8df-0e56f7ca51c2"
ENTITY_UPDATE = "2f7cabce-808d-411f-9a0c-bb92ba96c102"
COMMANDS = {"play": 0, "pause": 1, "toggle": 2, "next": 3, "previous": 4, "volup": 5, "voldown": 6,
            "skipfwd": 9, "skipback": 10}  # AMS RemoteCommandID; skip = jump ~15 s where the app supports it
PLAYER, TRACK = 0, 2
PLAYER_ATTRS = {0: "name", 1: "playback", 2: "volume", 3: "bundle"}
TRACK_ATTRS = {0: "artist", 1: "album", 2: "title", 3: "duration"}
STATES = {0: "paused", 1: "playing", 2: "rewinding", 3: "forwarding"}

PHOTO_DIR = os.path.expanduser("~/.cache/phonelink/photos")
PHOTO_EVERY = 24 * 3600  # a full phonebook pull with photos wakes the iPhone; once a day is plenty

state = {"connected": False, "battery": None, "battery_last": None, "ams": False, "last_media": None,
         "player": {}, "track": {}}

# The exact battery comes over the LE link, which the iPhone sometimes drops for a while. Keep the last exact reading
# (and when it was taken) so the app shows "73% at 3:41 PM" instead of HFP's 20%-step guess.
BATTERY_FILE = os.path.expanduser("~/.cache/phonelink/battery.json")
try:
    with open(BATTERY_FILE) as _f:
        last_battery = json.load(_f)
except (OSError, ValueError):
    last_battery = None


MEDIA_FILE = os.path.expanduser("~/.cache/phonelink/last-media.json")
_media_saved = 0.0
try:
    with open(MEDIA_FILE) as _f:
        state["last_media"] = json.load(_f)
except (OSError, ValueError):
    pass


# Notifications the iPhone cleared (read on the phone, or pulled by the app once seen elsewhere) vanish from tetherd's
# list. Keep them for a day so the Notifications page can still show them. Messages are left out: those texts are in
# the Messages tab.
CLEARED_FILE = os.path.expanduser("~/.cache/phonelink/notifications-cleared.json")
CLEARED_KEEP = 24 * 3600
CLEARED_MAX = 200
TETHERD_SOCK = os.path.join(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}", "tether/tetherd.sock")
live_notifications = {}  # uid -> notification, this ANCS session (uids start over with each session)
try:
    with open(CLEARED_FILE) as _f:
        cleared_notifications = json.load(_f)
except (OSError, ValueError):
    cleared_notifications = []


def notification_key(n):
    return [n.get("app_id"), n.get("title"), n.get("subtitle"), n.get("body"), n.get("timestamp")]


def note_notification_event(event, live, cleared, now):
    """Apply one tetherd event to the live map and the cleared list. True when the cleared list changed."""
    command = event.get("command")
    before = json.dumps(cleared)
    arrived = []
    if command == "bt_notifications":
        live.clear()
        arrived = [n for n in event.get("notifications") or [] if isinstance(n, dict)]
    elif command == "bt_notification":
        arrived = [event]
    elif command == "bt_notification_removed":
        gone = live.pop(event.get("uid"), None)
        if gone and gone.get("app_id") != "com.apple.MobileSMS":
            cleared.insert(0, {**gone, "cleared_at": int(now)})
    elif command == "bt_connection_changed" and event.get("ancs_ready") is not True:
        live.clear()  # session over: nothing was cleared, the same notifications come back with new uids
    for n in arrived:
        if "uid" not in n:
            continue
        live[n["uid"]] = {k: v for k, v in n.items() if k != "command"}
        # Back on the phone (a new session re-lists it): not cleared after all.
        cleared[:] = [c for c in cleared if notification_key(c) != notification_key(n)]
    cleared[:] = [c for c in cleared if now - c.get("cleared_at", 0) < CLEARED_KEEP][:CLEARED_MAX]
    return json.dumps(cleared) != before


def watch_notifications():
    """Follow tetherd's event stream (newline-delimited JSON on its unix socket) for as long as phoneinfo runs."""
    while True:
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                s.connect(TETHERD_SOCK)
                s.sendall(b'{"command":"subscribe"}\n{"command":"bt_list_notifications"}\n')
                with lock:
                    live_notifications.clear()
                for line in s.makefile("rb"):
                    try:
                        event = json.loads(line)
                    except ValueError:
                        continue
                    if not isinstance(event, dict):
                        continue
                    with lock:
                        changed = note_notification_event(event, live_notifications, cleared_notifications, time.time())
                        data = json.dumps(cleared_notifications) if changed else None
                    if data is not None:
                        os.makedirs(os.path.dirname(CLEARED_FILE), exist_ok=True)
                        with open(CLEARED_FILE + ".tmp", "w") as f:
                            f.write(data)
                        os.replace(CLEARED_FILE + ".tmp", CLEARED_FILE)
        except OSError:
            pass
        time.sleep(10)


def remember_media():
    """Called with `lock` held after a track update: keep the last thing that played (any app) and when."""
    global _media_saved
    if not state["track"].get("title"):
        return
    state["last_media"] = {"player": dict(state["player"]), "track": dict(state["track"]), "at": int(time.time())}
    if time.time() - _media_saved > 30:
        _media_saved = time.time()
        try:
            os.makedirs(os.path.dirname(MEDIA_FILE), exist_ok=True)
            with open(MEDIA_FILE + ".tmp", "w") as f:
                json.dump(state["last_media"], f)
            os.replace(MEDIA_FILE + ".tmp", MEDIA_FILE)
        except OSError:
            pass


def remember_battery(value):
    global last_battery
    if last_battery and last_battery.get("value") == value and time.time() - last_battery.get("at", 0) < 300:
        return
    last_battery = {"value": value, "at": int(time.time())}
    try:
        os.makedirs(os.path.dirname(BATTERY_FILE), exist_ok=True)
        with open(BATTERY_FILE + ".tmp", "w") as f:
            json.dump(last_battery, f)
        os.replace(BATTERY_FILE + ".tmp", BATTERY_FILE)
    except OSError:
        pass
photos = {"tel": {}, "name": {}}  # last 10 digits / lowercase name -> file name in PHOTO_DIR
details = {}  # lowercase name -> {org, title, nickname, birthday, address, emails, url}
lock = threading.Lock()
bus = None
chars = {}  # uuid -> object path of the current AMS characteristics
le_was_up = False  # the iPhone drops its AMS registration with the LE link; BlueZ keeps the same GATT paths


def objects():
    om = dbus.Interface(bus.get_object("org.bluez", "/"), "org.freedesktop.DBus.ObjectManager")
    return om.GetManagedObjects()


def refresh():
    """Find the iPhone + AMS, (re)subscribe if the characteristic paths changed. Safe to call often."""
    objs = objects()
    services = {p for p, i in objs.items()
                if str(i.get("org.bluez.GattService1", {}).get("UUID", "")).lower() == AMS_SERVICE}
    found = {}
    for path, ifaces in objs.items():
        c = ifaces.get("org.bluez.GattCharacteristic1")
        if c and str(c["Service"]) in services:
            found[str(c["UUID"]).lower()] = path
    battery, connected, le_up = None, False, False
    for path, ifaces in objs.items():
        dev = ifaces.get("org.bluez.Device1")
        if not dev or not dev.get("Paired"):
            continue
        connected = connected or bool(dev.get("Connected"))  # Classic link counts; LE (battery) may be down
        le_up = le_up or bool(ifaces.get("org.bluez.Bearer.LE1", {}).get("Connected"))
        if "org.bluez.Battery1" in ifaces:
            battery = int(ifaces["org.bluez.Battery1"]["Percentage"])
    if battery is not None:
        remember_battery(battery)
    with lock:
        state["battery"], state["connected"] = battery, connected
        state["battery_last"] = last_battery
    global le_was_up
    # A reconnected LE link keeps the cached GATT paths but not the registration: without this the app keeps
    # showing what was playing when the link dropped.
    le_back = le_up and not le_was_up
    le_was_up = le_up
    if not le_up:
        with lock:
            state["player"], state["track"] = {}, {}
    if ENTITY_UPDATE in found and le_up and (le_back or found.get(ENTITY_UPDATE) != chars.get(ENTITY_UPDATE)):
        chars.clear()
        chars.update(found)
        subscribe()
    elif ENTITY_UPDATE not in found:
        chars.clear()
    with lock:
        state["ams"] = ENTITY_UPDATE in chars
        if not state["ams"]:
            state["player"], state["track"] = {}, {}  # stale otherwise: the app would show it as still playing
    return True  # keep the GLib timeout running


def safe_refresh():
    """refresh() for GLib callbacks: an exception there would silently cancel the timer, so log it and carry on."""
    try:
        refresh()
    except Exception as e:  # noqa: BLE001 - keep the service and its timers alive
        print("refresh failed:", e, flush=True)
    return True


def subscribe():
    path = chars[ENTITY_UPDATE]
    ch = dbus.Interface(bus.get_object("org.bluez", path), "org.bluez.GattCharacteristic1")
    try:
        ch.StartNotify()
    except dbus.DBusException as e:
        if "InProgress" not in str(e) and "Already" not in str(e):
            print("StartNotify failed:", e, flush=True)
            chars.clear()
            return
    # Notifications must be on before registering the entities we care about.
    try:
        for payload in ([PLAYER, 0, 1, 2, 3], [TRACK, 0, 1, 2, 3]):  # player 2 = volume (0-1)
            ch.WriteValue(dbus.Array([dbus.Byte(b) for b in payload]), {"type": "request"})
    except dbus.DBusException as e:
        # LE link down while BlueZ still lists the phone's GATT objects: try again on the next refresh.
        print("AMS subscribe failed (will retry):", e, flush=True)
        chars.clear()
        return
    print("AMS subscribed at", path, flush=True)


def on_props(iface, changed, _invalidated, path=None):
    if iface == "org.bluez.GattCharacteristic1" and "Value" in changed and path == chars.get(ENTITY_UPDATE):
        handle_update(bytes(changed["Value"]))
    elif iface in ("org.bluez.Device1", "org.bluez.Battery1", "org.bluez.Bearer.LE1"):
        GLib.idle_add(lambda: safe_refresh() and False)


def handle_update(data):
    if len(data) < 3:
        return
    entity, attr, value = data[0], data[1], data[3:].decode("utf-8", "replace")
    with lock:
        if entity == PLAYER and attr in PLAYER_ATTRS:
            if attr == 1:  # "state,rate,elapsed"
                parts = (value.split(",") + ["", "", ""])[:3]
                state["player"].update(state=STATES.get(int(parts[0] or 0), "unknown"),
                                       rate=float(parts[1] or 0), elapsed=float(parts[2] or 0),
                                       elapsed_at=time.time())
            else:
                state["player"][PLAYER_ATTRS[attr]] = value
        elif entity == TRACK and attr in TRACK_ATTRS:
            state["track"][TRACK_ATTRS[attr]] = float(value or 0) if attr == 3 else value
        remember_media()


def send_command(name):
    """Runs on the GLib thread; returns an error string or None."""
    path = chars.get(REMOTE_COMMAND)
    if not path:
        return "media service not available (phone not connected over LE?)"
    ch = dbus.Interface(bus.get_object("org.bluez", path), "org.bluez.GattCharacteristic1")
    try:
        ch.WriteValue(dbus.Array([dbus.Byte(COMMANDS[name])]), {"type": "request"})
    except dbus.DBusException as e:
        return str(e)
    return None


def send_volume_steps(n):
    """n volume steps up (n > 0) or down, back to back on the GLib thread: one HTTP call for a whole slider move."""
    name = "volup" if n > 0 else "voldown"
    for _ in range(abs(n)):
        err = send_command(name)
        if err:
            return err
    return None


def tel_key(tel):
    digits = re.sub(r"\D", "", tel or "")
    return digits[-10:] if len(digits) >= 7 else ""


def parse_vcards(text):
    """-> list of dicts: name, tels, emails, photo (JPEG bytes or None), and when present org, title, nickname,
    birthday, address, url. vCard 3.0: folded lines start with a space; structured values use ';', escapes '\\,'."""
    def unescape(v):
        return v.replace("\\n", ", ").replace("\\,", ",").replace("\\;", ";").strip()

    text = re.sub(r"\r?\n[ \t]", "", text)
    cards = []
    for block in text.split("BEGIN:VCARD")[1:]:
        card = {"name": "", "tels": [], "emails": [], "photo": None}
        for line in block.splitlines():
            key, _, value = line.partition(":")
            field = key.split(";")[0].upper().split(".")[-1]  # "item1.ADR" -> "ADR"
            if field == "FN":
                card["name"] = unescape(value)
            elif field == "TEL":
                card["tels"].append(value.strip())
            elif field == "EMAIL" and value.strip():
                card["emails"].append(value.strip())
            elif field == "PHOTO" and value:
                try:
                    card["photo"] = base64.b64decode(value)
                except ValueError:
                    pass
            elif field == "ORG" and value.strip(";"):
                card["org"] = ", ".join(unescape(p) for p in value.split(";") if p.strip())
            elif field in ("TITLE", "NICKNAME", "URL") and value.strip():
                card[{"TITLE": "title", "NICKNAME": "nickname", "URL": "url"}[field]] = unescape(value)
            elif field == "BDAY" and value.strip():
                card["birthday"] = value.strip()[:10]
            elif field == "ADR" and value.strip(";"):
                # ;;street;city;region;postcode;country
                card["address"] = ", ".join(unescape(p) for p in value.split(";")[2:] if p.strip())
        cards.append(card)
    return cards


def pull_phonebook(path):
    """Borrow PBAP from tetherd, pull the phonebook with photos into path, give PBAP back."""
    session_bus = dbus.SessionBus(private=True)
    subprocess.run(["tether", "--bt-release", "pbap"], capture_output=True, timeout=30)
    time.sleep(3)
    client = dbus.Interface(session_bus.get_object("org.bluez.obex", "/org/bluez/obex"), "org.bluez.obex.Client1")
    session = None
    try:
        address = next((str(i["org.bluez.Device1"]["Address"]) for i in objects().values()
                        if "org.bluez.Battery1" in i and i.get("org.bluez.Device1", {}).get("Paired")), None)
        if not address:
            return False
        session = client.CreateSession(address, {"Target": "PBAP"})
        pb = dbus.Interface(session_bus.get_object("org.bluez.obex", session), "org.bluez.obex.PhonebookAccess1")
        pb.Select("int", "pb")
        fields = ["PHOTO", "TEL", "FN", "EMAIL", "ORG", "TITLE", "NICKNAME", "BDAY", "ADR", "URL"]
        pb.PullAll(path, {"Format": "vcard30", "Fields": dbus.Array(fields, signature="s")})
        # The transfer object disappears when it finishes; wait for the file to stop growing.
        last = -1
        for _ in range(120):
            time.sleep(2)
            size = os.path.getsize(path) if os.path.exists(path) else 0
            if size and size == last:
                return True
            last = size
        return False
    finally:
        if session:
            try:
                client.RemoveSession(session)
            except dbus.DBusException:
                pass
        subprocess.run(["tether", "--bt-claim", "pbap"], capture_output=True, timeout=30)
        session_bus.close()


def load_photo_index():
    for name, target in (("index.json", photos), ("details.json", details)):
        try:
            with open(os.path.join(PHOTO_DIR, name)) as f:
                target.update(json.load(f))
        except (OSError, ValueError):
            pass


def sync_photos():
    while True:
        try:
            with tempfile.TemporaryDirectory() as tmp:
                vcf = os.path.join(tmp, "pb.vcf")
                if pull_phonebook(vcf):
                    with open(vcf, encoding="utf-8", errors="replace") as f:
                        cards = parse_vcards(f.read())
                    os.makedirs(PHOTO_DIR, exist_ok=True)
                    index = {"tel": {}, "name": {}}
                    info = {}  # lowercase name -> extra fields for the Contacts view
                    for card in cards:
                        name, photo = card["name"], card.pop("photo")
                        # tels let the app reply to a notification by sender name
                        extra = {k: v for k, v in card.items() if k != "name" and v}
                        if name and extra:
                            info[name.lower()] = extra
                        if not photo:
                            continue
                        file = hashlib.sha1(photo).hexdigest()[:16] + ".jpg"
                        with open(os.path.join(PHOTO_DIR, file), "wb") as f:
                            f.write(photo)
                        if name:
                            index["name"][name.lower()] = file
                        for tel in card["tels"]:
                            if tel_key(tel):
                                index["tel"][tel_key(tel)] = file
                    with open(os.path.join(PHOTO_DIR, "details.json"), "w") as f:
                        json.dump(info, f)
                    details.clear()
                    details.update(info)
                    with open(os.path.join(PHOTO_DIR, "index.json"), "w") as f:
                        json.dump(index, f)
                    photos.update(index)
                    print(f"photos: {len(set(index['name'].values()))} of {len(cards)} contacts", flush=True)
                    time.sleep(PHOTO_EVERY)
                    continue
        except Exception as e:  # keep the service up; try again later
            print("photo sync failed:", e, flush=True)
        time.sleep(600)


ICON_DIR = os.path.expanduser("~/.cache/phonelink/appicons")
ART_DIR = os.path.expanduser("~/.cache/phonelink/art")
FOCUS_FILE = os.path.expanduser("~/.cache/phonelink/focus.json")  # written by home-automation POST /phone/focus
FOCUS_MAX_HOURS = 16  # a missed "Focus off" run must not mute PC alerts forever


def focus():
    try:
        with open(FOCUS_FILE) as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {"on": False}
    if data.get("on") and time.time() - data.get("since", 0) > FOCUS_MAX_HOURS * 3600:
        data["on"] = False
    return data


def cached_artwork(path, lookup_url, pick, key="results"):
    """Fetch artwork once via a public lookup and cache it (misses too, for a week). None if unavailable.
    lookup_url, pick and key may be lists: each lookup is tried in turn until one finds artwork."""
    lookups = list(zip(lookup_url, pick, key)) if isinstance(lookup_url, list) else [(lookup_url, pick, key)]
    miss = path + ".miss"
    if os.path.exists(path):
        try:
            os.utime(path)  # last used: prune_art keeps covers still being played
        except OSError:
            pass
        return path
    if os.path.exists(miss) and time.time() - os.path.getmtime(miss) < 7 * 86400:
        return None
    os.makedirs(os.path.dirname(path), exist_ok=True)
    try:
        art = None
        for url, choose, field in lookups:
            with urllib.request.urlopen(url, timeout=8) as r:
                results = json.load(r).get(field) or []
            art = next((a for a in map(choose, results[:5]) if a), None)
            if art:
                break
        if art:
            with urllib.request.urlopen(art, timeout=8) as r:
                data = r.read()
            with open(path, "wb") as f:
                f.write(data)
            return path
    except (OSError, ValueError) as e:
        print("artwork lookup failed:", [u for u, _, _ in lookups], e, flush=True)
        return None  # network trouble: do not cache a miss
    open(miss, "w").close()
    return None


def app_icon(query):
    """Notification app icon by bundle id, from Apple's App Store lookup. Built-in apps (com.apple.*) are mostly
    not in the store; the UI shows a symbol for those."""
    bundle = parse_qs(urlparse(query).query).get("bundle", [""])[0]
    if not re.fullmatch(r"[A-Za-z0-9.\-]{3,120}", bundle):
        return None
    return cached_artwork(os.path.join(ICON_DIR, bundle + ".png"),
                          f"https://itunes.apple.com/lookup?bundleId={bundle}&country=us",
                          lambda r: r.get("artworkUrl100") or r.get("artworkUrl60"))


ART_KEEP_DAYS = 30
_art_pruned = 0.0


def prune_art():
    """Album covers pile up one per song: drop those not shown for ART_KEEP_DAYS (at most once a day)."""
    global _art_pruned
    if time.time() - _art_pruned < 86400:
        return
    _art_pruned = time.time()
    cutoff = time.time() - ART_KEEP_DAYS * 86400
    try:
        for name in os.listdir(ART_DIR):
            f = os.path.join(ART_DIR, name)
            if os.path.getmtime(f) < cutoff:
                os.remove(f)
    except OSError:
        pass


def album_art(query):
    """Cover for the playing track by artist + title (AMS sends no artwork): Apple's music catalog, then Deezer's
    (no key needed), which also has releases that are not on Apple Music."""
    q = parse_qs(urlparse(query).query)
    artist, title = q.get("artist", [""])[0][:200], q.get("title", [""])[0][:200]
    if not title:
        return None
    prune_art()
    key = hashlib.sha1(f"v2\n{artist}\n{title}".lower().encode()).hexdigest()[:16]  # v2: cache key version (covers are checked)
    term = urllib.parse.quote(f"{artist} {title}")

    def core(t):  # "Ice On My Baby (feat. Kevin Gates) - Remix" -> "ice on my baby"
        t = re.sub(r"\s*[(\[].*?[)\]]", "", t.lower())
        return re.sub(r"\s+-\s+.*$", "", t).strip()

    lead = re.split(r",|&| feat\.? | x ", artist.lower())[0].strip()

    def matches(found_artist, found_title):
        # Both catalogs' searches are loose (a search for one song can return another artist's): only take a cover
        # whose lead artist and song title match what is playing.
        a, t, want = (found_artist or "").lower(), core(found_title or ""), core(title)
        return bool(t) and (not lead or lead in a or a in lead) and (want in t or t in want)

    def itunes(r):
        ok = matches(r.get("artistName"), r.get("trackName"))
        return (r.get("artworkUrl100") or "").replace("100x100bb", "600x600bb") or None if ok else None

    def deezer(r):
        return r.get("album", {}).get("cover_xl") if matches(r.get("artist", {}).get("name"), r.get("title")) else None

    return cached_artwork(os.path.join(ART_DIR, key + ".jpg"),
                          [f"https://itunes.apple.com/search?term={term}&entity=song&limit=5&country=us",
                           f"https://api.deezer.com/search?limit=5&q={term}"],
                          [itunes, deezer],
                          ["results", "data"])


def find_photo(query):
    q = parse_qs(urlparse(query).query)
    file = photos["tel"].get(tel_key(q.get("tel", [""])[0])) or photos["name"].get(q.get("name", [""])[0].strip().lower())
    return os.path.join(PHOTO_DIR, file) if file else None


def on_glib(fn, *args):
    done, out = threading.Event(), {}

    def run():
        out["r"] = fn(*args)
        done.set()
        return False
    GLib.idle_add(run)
    done.wait(10)
    return out.get("r", "timeout")


class Handler(BaseHTTPRequestHandler):
    def reply(self, code, body):
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def allowed_host(self):
        # DNS rebinding guard: a web page that points its own name at 127.0.0.1 could otherwise read contacts and
        # photos through the PC's tunnel. tether-web's proxy and the tray always use the literal address.
        if self.headers.get("Host") in ("127.0.0.1:5136", "localhost:5136"):
            return True
        self.reply(421, {"error": "wrong host"})
        return False

    def do_GET(self):
        if not self.allowed_host():
            return
        images = {"/photo": find_photo, "/appicon": app_icon, "/art": album_art}
        route = self.path.split("?")[0]
        if route in images and "?" in self.path:
            path = images[route](self.path)
            if not path or not os.path.exists(path):
                return self.reply(404, {"error": "no photo"})
            with open(path, "rb") as f:
                data = f.read()
            self.send_response(200)
            self.send_header("Content-Type", "image/png" if path.endswith(".png") else "image/jpeg")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "private, max-age=3600")
            self.end_headers()
            return self.wfile.write(data)
        if self.path == "/contacts":
            return self.reply(200, details)
        if self.path == "/history":
            # Stored message text per chat, for search in the app (same data tetherd keeps; read-only; capped).
            out = {}
            try:
                with open(os.path.expanduser("~/.local/share/tether/messages.ndjson"), encoding="utf-8") as f:
                    for line in f:
                        m = json.loads(line)
                        key = m.get("thread") or ""
                        out[key] = (out.get(key, "") + " " + (m.get("body") or "").lower())[-20000:]
            except (OSError, ValueError):
                pass
            return self.reply(200, out)
        if self.path == "/notifications/cleared":
            with lock:
                recent = [c for c in cleared_notifications if time.time() - c.get("cleared_at", 0) < CLEARED_KEEP]
            return self.reply(200, recent)
        if self.path == "/groups":  # member numbers per named group (Tether's groups.json) for group avatars
            try:
                with open(os.path.expanduser("~/.config/tether/groups.json")) as f:
                    return self.reply(200, json.load(f))
            except (OSError, ValueError):
                return self.reply(200, {})
        if self.path != "/status":
            return self.reply(404, {"error": "not found"})
        with lock:
            body = json.loads(json.dumps(state))
        # The phone sends the position only when playback changes (play, pause, seek, new track): move it on to now.
        player = body["player"]
        if player.get("state") == "playing" and "elapsed_at" in player:
            pos = player["elapsed"] + (time.time() - player["elapsed_at"]) * (player.get("rate") or 1)
            player["elapsed"] = min(pos, body["track"].get("duration") or pos)
        body["focus"] = focus()
        self.reply(200, body)

    def do_POST(self):
        # Only the tray app (through the SSH tunnel) may send commands, never a random web page in a browser.
        if self.headers.get("Host") not in ("127.0.0.1:5136", "localhost:5136") or self.headers.get("X-Phonelink") != "1":
            return self.reply(403, {"error": "forbidden"})
        name = self.path.removeprefix("/media/")
        if name.startswith("volume/"):  # POST /media/volume/<steps>, -16..16
            try:
                n = int(name.removeprefix("volume/"))
            except ValueError:
                n = 0
            if not n or abs(n) > 16:
                return self.reply(400, {"error": "steps must be -16..16, not 0"})
            err = on_glib(send_volume_steps, n)
            return self.reply(502 if err else 200, {"error": err} if err else {"ok": True})
        if not self.path.startswith("/media/") or name not in COMMANDS:
            return self.reply(404, {"error": "unknown command"})
        err = on_glib(send_command, name)
        self.reply(502 if err else 200, {"error": err} if err else {"ok": True})

    def log_message(self, *_):
        pass


def main():
    global bus
    dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
    bus = dbus.SystemBus()
    bus.add_signal_receiver(on_props, "PropertiesChanged", "org.freedesktop.DBus.Properties",
                            "org.bluez", path_keyword="path")
    # New GATT objects after the iPhone reconnects: paths can change, so look again.
    bus.add_signal_receiver(lambda *_: GLib.timeout_add(1500, lambda: safe_refresh() and False),
                            "InterfacesAdded", "org.freedesktop.DBus.ObjectManager", "org.bluez")
    safe_refresh()
    GLib.timeout_add_seconds(120, safe_refresh)  # backstop for missed signals (changes arrive as D-Bus signals)
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    threading.Thread(target=watch_notifications, daemon=True).start()
    load_photo_index()
    threading.Thread(target=lambda: (time.sleep(60), sync_photos()), daemon=True).start()
    print(f"phoneinfo on 127.0.0.1:{PORT}", flush=True)
    GLib.MainLoop().run()


if __name__ == "__main__":
    main()
