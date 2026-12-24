"""Automation logic: schedules, Wi-Fi presence, away/home rules, alerts and heartbeat.

Design rules: no loop may die silently (everything is supervised), every external call has a
timeout, state survives restarts, and alerts are deduplicated and never raise.
"""
import asyncio
import collections
import datetime as dt
import json
import logging
import os
import shutil
import socket
import struct
import time
from zoneinfo import ZoneInfo

import aiohttp
from astral import LocationInfo
from astral.sun import sun

from .drivers import KasaDevice, SmartRentLock, SmartRentThermostat, build_devices
from .spotify import Spotify

log = logging.getLogger(__name__)
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATE = os.path.join(HERE, "state.json")



def _dns_probe(name):
    """Ask the local resolver (Pi-hole) for an A record. Returns the first address or None."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.settimeout(2)
    try:
        q = struct.pack(">HHHHHH", 0x4861, 0x0100, 1, 0, 0, 0)
        q += b"".join(bytes([len(p)]) + p.encode() for p in name.split(".")) + b"\0\0\1\0\1"
        sock.sendto(q, ("127.0.0.1", 53))
        r = sock.recvfrom(512)[0]
        return socket.inet_ntoa(r[-4:]) if len(r) > 16 else None
    except OSError:
        return None
    finally:
        sock.close()


def _read(path):
    try:
        with open(path) as f:
            return f.read()
    except OSError:
        return ""


def pi_stats():
    """Health of the Pi itself. Blocking (a few /proc reads, two DNS probes); call via a thread."""
    out = {}
    t = _read("/sys/class/thermal/thermal_zone0/temp").strip()
    if t.isdigit():
        out["temp_c"] = round(int(t) / 1000, 1)
    mem = {}
    for line in _read("/proc/meminfo").splitlines():
        k, _, v = line.partition(":")
        mem[k] = int(v.split()[0]) if v.split() else 0
    if mem.get("MemTotal"):
        out["mem_total_mb"] = mem["MemTotal"] // 1024
        out["mem_used_mb"] = (mem["MemTotal"] - mem.get("MemAvailable", 0)) // 1024
        out["swap_total_mb"] = mem.get("SwapTotal", 0) // 1024
        out["swap_used_mb"] = (mem.get("SwapTotal", 0) - mem.get("SwapFree", 0)) // 1024
    try:
        du = shutil.disk_usage("/")
        out["disk_total_gb"] = round(du.total / 1e9, 1)
        out["disk_used_gb"] = round(du.used / 1e9, 1)
    except OSError:
        pass
    la = _read("/proc/loadavg").split()
    if len(la) >= 2:
        out["load1"], out["load5"] = float(la[0]), float(la[1])
    up = _read("/proc/uptime").split()
    if up:
        out["uptime_s"] = int(float(up[0]))
    out["cpus"] = os.cpu_count()
    # Wi-Fi signal (dBm): /proc/net/wireless columns are iface status link level noise
    for line in _read("/proc/net/wireless").splitlines()[2:]:
        parts = line.split()
        if len(parts) > 3:
            try:
                out["wifi_dbm"] = int(float(parts[3].rstrip(".")))
            except ValueError:
                pass
            break
    out.update(_dns_health())
    return out


_dns_cache = (0.0, None)


def _dns_health():
    """Pi-hole: the resolver answers, and a known ad domain is sinkholed to 0.0.0.0.
    A healthy result is reused for 10 min (this ran on every status poll); a bad one is re-probed at once."""
    global _dns_cache
    at, res = _dns_cache
    if res and time.monotonic() - at < 600:
        return res
    good = _dns_probe("example.com")
    ad = _dns_probe("doubleclick.net")
    res = {"dns_ok": bool(good) and good != "0.0.0.0",
           "blocking_ok": (ad == "0.0.0.0") if ad is not None else None}
    _dns_cache = (time.monotonic(), res if res["dns_ok"] and res["blocking_ok"] else None)
    return res


async def _reap(p):
    """Kill and reap a timed-out child. It may have exited on its own in the meantime (a busy Pi),
    which makes kill() raise ProcessLookupError; that is fine."""
    try:
        p.kill()
    except ProcessLookupError:
        pass
    await p.wait()


async def _output(*args, timeout=None):
    """Run a command and return its stdout as text (stderr dropped). On timeout the child is killed and
    asyncio.TimeoutError raised."""
    p = await asyncio.create_subprocess_exec(*args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    try:
        out = (await asyncio.wait_for(p.communicate(), timeout))[0]
    except asyncio.TimeoutError:
        await _reap(p)
        raise
    return out.decode()


def _config_macs(wifi):
    """The phone's Wi-Fi MAC(s) from config (presence.wifi.phone_mac: one string or a list), lowercased."""
    m = wifi.get("phone_mac", "")
    return [x.lower() for x in (m if isinstance(m, list) else [m])]


class UnknownName(KeyError):
    pass


class Alerts:
    """ntfy.sh alerts. Dedupe per key (1h, doubling to 6h), 'recovered' message, 20/hour cap."""

    def __init__(self, cfg):
        # topic acts like a password: keep it in secrets.env (NTFY_TOPIC), not in the repo
        self.topic = os.environ.get("NTFY_TOPIC") or (cfg.get("notify") or {}).get("ntfy_topic") or ""
        self.failing = {}  # key -> (last_sent, interval)
        self.active = {}  # key -> message, for problems that are open right now (dashboard)
        self.on_event = None  # callback(what, status, detail) for new problems and recoveries
        self.sent = collections.deque()

    async def _post(self, msg, prio, title):
        if not self.topic:
            return
        now = time.time()
        while self.sent and now - self.sent[0] > 3600:
            self.sent.popleft()
        if prio != "high" and len(self.sent) >= 20:
            log.warning("alert rate cap hit, dropped: %s", msg)
            return
        self.sent.append(now)
        try:
            async with aiohttp.ClientSession() as s:
                async with s.post("https://ntfy.sh/" + self.topic, data=msg.encode(),
                                  headers={"Priority": prio, "Title": title},
                                  timeout=aiohttp.ClientTimeout(total=10)) as r:
                    if r.status >= 300:
                        log.warning("ntfy returned %s", r.status)
        except Exception as e:
            log.warning("ntfy failed: %s", e)

    async def info(self, msg, prio="default", title="Home"):
        """Routine events (startup, presence, manual commands) are logged only; only high priority
        events reach the phone. Breakages go through fail()/ok()."""
        log.info("event: %s", msg)
        if prio == "high":
            await self._post(msg, prio, title)

    async def fail(self, key, msg, prio="default"):
        now = time.time()
        self.active[key] = msg
        last, interval = self.failing.get(key, (0, 3600))
        if key in self.failing and now - last < interval:
            return
        if key not in self.failing and self.on_event:
            self.on_event(msg, "failed")
        self.failing[key] = (now, min(interval * 2, 21600) if key in self.failing else 3600)
        log.error("alert: %s", msg)
        await self._post(msg, prio, "Home problem")

    async def ok(self, key, msg=None):
        self.active.pop(key, None)
        if key in self.failing:
            del self.failing[key]
            if self.on_event:
                self.on_event("Recovered: %s" % (msg or key[-1]), "ok")
            await self._post("Recovered: %s" % (msg or key[-1]), "default", "Home")


class Engine:
    def __init__(self, cfg):
        self.cfg = cfg
        self.devices = build_devices(cfg)
        self._validate()
        loc = cfg["location"]
        self.tz = ZoneInfo(loc["timezone"])
        self.loc = LocationInfo(loc["name"], "USA", loc["timezone"], loc["latitude"], loc["longitude"])
        self.alerts = Alerts(cfg)
        self.alerts.on_event = self._event
        self.events = collections.deque(maxlen=20)  # recent action results, in memory only (SD card wear)
        self._status_cache = None  # (monotonic time, status dict) shared by dashboard requests
        self._status_gen = 0  # bumped by every device command: a poll that started before it is stale
        self._status_lock = asyncio.Lock()
        self.beats = {}
        self.presence = self._load().get("presence", "home")
        self.last_seen = time.monotonic()
        # Presence is a 3-state machine: home -> (leaving: _away_task pending) -> away -> home.
        # All home/away changes go through _transition(), which holds this lock so the away and
        # home action lists never interleave (e.g. the phone reappearing mid-setback).
        self._away_task = None
        self._presence_lock = asyncio.Lock()
        self._misses = 0
        self._lock_calls = {"lock": collections.deque(), "unlock": collections.deque()}
        self._bg = set()  # strong refs to fire-and-forget tasks (the loop only holds them weakly)
        self.frame = self.tv = None  # set by api.make_app
        self.spotify = Spotify()
        self._pi_cache = self._wx_cache = None  # (monotonic time, data)
        self._wx_stations = None
        self._last_sweep = 0
        self._phone_ips = {}  # phone MAC -> last IP it answered on

    # ---- config validation (fail fast at boot; systemd then alerts)
    def _validate(self):
        c, d = self.cfg, self.devices
        for g, names in c.get("groups", {}).items():
            for n in names:
                if n not in d:
                    raise ValueError("group %s: unknown device %s" % (g, n))
        for s in c.get("schedules", []):
            if s["group"] not in c["groups"]:
                raise ValueError("schedule %s: unknown group %s" % (s["name"], s["group"]))
            if s["action"] not in ("on", "off"):
                raise ValueError("schedule %s: bad action" % s["name"])
        a = c.get("presence", {}).get("away_actions", {})
        for n in a.get("lock", []):
            if not isinstance(d.get(n), SmartRentLock):
                raise ValueError("away lock %s is not a SmartRent lock" % n)
        for g in a.get("lights_off", []):
            if g not in c["groups"]:
                raise ValueError("away lights_off: unknown group %s" % g)
        nl = c.get("presence", {}).get("night_lock")
        if nl and not isinstance(d.get(nl.get("name", "front_door")), SmartRentLock):
            raise ValueError("night_lock %s is not a SmartRent lock" % nl.get("name", "front_door"))
        t = a.get("thermostat")
        if t and not isinstance(d.get(t["name"]), SmartRentThermostat):
            raise ValueError("away thermostat %s is not a SmartRent thermostat" % t["name"])

    # ---- state (atomic, survives restarts)
    def _load(self):
        for path in (STATE, STATE + ".bak"):
            try:
                with open(path) as f:
                    return json.load(f)
            except FileNotFoundError:
                continue
            except Exception as e:
                log.warning("state file %s unreadable (%s); %s", path, type(e).__name__,
                            "trying the backup" if path == STATE else "starting empty")
        return {}

    def _save(self, **kv):
        s = self._load()
        s.update(kv)
        s = {k: v for k, v in s.items() if v is not None}
        try:
            if os.path.exists(STATE):
                with open(STATE) as f:
                    json.load(f)  # only rotate a valid current state; never overwrite .bak with a corrupt file
                shutil.copyfile(STATE, STATE + ".bak")
        except Exception:
            pass
        tmp = STATE + ".tmp"
        with open(tmp, "w") as f:
            json.dump(s, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, STATE)

    # ---- helpers
    def dev(self, name):
        if name not in self.devices:
            raise UnknownName(name)
        return self.devices[name]

    def group(self, name):
        if name not in self.cfg["groups"]:
            if name in self.devices:  # /group/<device>/on works too (easy to mix up in Shortcuts)
                return [self.devices[name]]
            raise UnknownName(name)
        return [self.devices[n] for n in self.cfg["groups"][name]]

    async def _guard(self, key, label, coro, prio="default"):
        """Run coro; alert (deduped) on failure, send 'recovered' on next success. Returns error text or None."""
        try:
            await coro
            await self.alerts.ok(key, label)
            return None
        except Exception as e:
            log.error("%s failed: %s: %s", label, type(e).__name__, e)
            await self.alerts.fail(key, "%s failed (%s)" % (label, type(e).__name__), prio)
            return "%s: %s" % (type(e).__name__, e)

    # ---- actions
    def _optional(self, d):
        """Devices that may be unpowered on purpose (e.g. a lamp on a pull cord): failures are logged only."""
        return bool(d.cfg.get("optional"))

    async def _try(self, d, action):
        try:
            await (d.on() if action == "on" else d.off())
        except Exception as e:
            log.info("%s %s skipped: %s (optional device, probably switched off at the lamp)", d.name, action, type(e).__name__)

    async def set_group(self, group, action):
        devs = self.group(group)
        errs = await asyncio.gather(*[
            self._try(d, action) if self._optional(d) else
            self._guard(("dev", d.name), "%s %s" % (d.name, action), d.on() if action == "on" else d.off())
            for d in devs])
        errs = [e for e in errs if e]
        self._event("%s %s" % (group, action), "failed" if errs else "ok",
                    "%d of %d failed" % (len(errs), len(devs)) if errs else "")
        return errs

    def _rate_ok(self, kind, limit=6, window=60):
        """Lock and unlock have separate budgets: the frame/TV tokens may lock, and spamming that must never
        block an unlock from the phone."""
        q, now = self._lock_calls[kind], time.time()
        while q and now - q[0] > window:
            q.popleft()
        if len(q) >= limit:
            return False
        q.append(now)
        return True

    def spawn(self, coro):
        t = asyncio.ensure_future(coro)
        self._bg.add(t)
        t.add_done_callback(self._bg.discard)
        return t

    async def device_action(self, name, action, **kw):
        what = "%s %s" % (name, action)
        try:
            done = await self._device_action(name, action, **kw)
        except Exception as e:
            self._status_cache, self._status_gen = None, self._status_gen + 1  # next dashboard poll reads fresh state
            self._event(what, "failed", type(e).__name__)
            raise
        self._status_cache, self._status_gen = None, self._status_gen + 1
        self._event(what, "ok")
        return done

    async def _device_action(self, name, action, **kw):
        d = self.dev(name)
        if action in ("on", "off"):
            await (d.on() if action == "on" else d.off())
        elif action in ("lock", "unlock", "toggle") and isinstance(d, SmartRentLock):
            if not self._rate_ok("lock" if action == "lock" else "unlock"):
                raise ValueError("too many lock commands, wait a minute")
            if action == "toggle":
                action = "unlock" if (await d.status(fresh=True)).get("locked") else "lock"
            await (d.lock() if action == "lock" else d.unlock())
            await self.alerts.info("%s %sed (manual)" % (name, action))
            return action
        elif action == "set" and isinstance(d, SmartRentThermostat):
            bad = set(kw) - {"heat", "cool", "mode"}
            if bad:
                raise ValueError("unsupported fields: %s" % sorted(bad))
            await d.set(**kw)
        elif action == "set" and isinstance(d, KasaDevice):
            bad = set(kw) - {"brightness", "hue", "saturation", "color_temp"}
            if bad:
                raise ValueError("unsupported fields: %s" % sorted(bad))
            await d.set(**kw)
        else:
            raise ValueError("%s does not support %s" % (name, action))

    async def status(self, timeout=None):
        async def one(n, d):
            try:
                return n, await (asyncio.wait_for(d.status(), timeout) if timeout else d.status())
            except Exception as e:
                return n, {"error": type(e).__name__}
        return dict(await asyncio.gather(*[one(n, d) for n, d in self.devices.items()]))

    # ---- read-only dashboard data
    DASH_TTL = 45  # seconds; devices are polled over the network, so concurrent viewers share one poll
    DASH_KEYS = ("on", "brightness", "locked", "online", "battery", "temp", "mode", "heat", "cool", "humidity", "fan", "state",
                 "leak", "hue", "saturation", "color_temp", "temp_min", "temp_max", "error")

    def _event(self, what, status, detail=""):
        """Record an action result (status: ok | failed | skipped | info). Detail is an exception type or
        a short reason only, never device addresses."""
        self.events.append({"time": dt.datetime.now(self.tz).isoformat(timespec="seconds"),
                            "what": what, "status": status, "detail": detail})

    async def _cached_status(self):
        """Fresh within DASH_TTL. A stale snapshot is returned immediately while one background poll refreshes it,
        so a slow or unreachable device can never make the dashboard hang; only the very first call waits."""
        c = self._status_cache
        if c and time.monotonic() - c[0] < self.DASH_TTL:
            return c[1]
        if c:
            if not self._status_lock.locked():
                self.spawn(self._refresh_status())
            return c[1]
        return await self._refresh_status()

    async def _refresh_status(self):
        async with self._status_lock:
            c = self._status_cache
            if c and time.monotonic() - c[0] < self.DASH_TTL:
                return c[1]
            # never fresh=True: that forces a SmartRent login per call; 8 s cap per device so one dead plug can't stall it
            for _ in range(3):  # a command during the poll makes its result stale (tap off, still shows on): poll again
                gen = self._status_gen
                data = await self.status(timeout=8)
                if gen == self._status_gen:
                    break
            self._status_cache = (time.monotonic(), data)
            return data

    async def _pi_stats_cached(self):
        c = self._pi_cache
        if c and time.monotonic() - c[0] < 30:
            return c[1]

        async def cmd(*args):
            return (await _output(*args, timeout=5)).strip()
        try:
            data = await asyncio.to_thread(pi_stats)
            for key, unit in (("pihole_active", "pihole-FTL"), ("ha_active", "home-automation")):
                try:
                    data[key] = await cmd("systemctl", "is-active", unit) == "active"
                except Exception:
                    data[key] = None
            try:
                v = int((await cmd("vcgencmd", "get_throttled")).split("=")[1], 16)
                data["undervoltage_now"] = bool(v & 0x1)
                data["undervoltage_since_boot"] = bool(v & 0x10000)
                data["throttled_now"] = bool(v & 0x4)
            except Exception:
                pass
        except Exception:
            log.exception("pi stats failed")
            data = {}
        self._pi_cache = (time.monotonic(), data)
        return data

    WX_TTL = 600  # NWS stations report about hourly; no need to ask more often than this
    WX_HEADERS = {"User-Agent": "home-automation (personal Raspberry Pi dashboard)", "Accept": "application/geo+json"}

    async def _weather(self):
        """Outdoor temp/humidity from the nearest National Weather Service station with a reading.
        Cached; failures return the last good value (or None) and never raise."""
        c = self._wx_cache
        if c and time.monotonic() - c[0] < self.WX_TTL:
            return c[1]
        data = c[1] if c else None
        try:
            loc = self.cfg["location"]
            to = aiohttp.ClientTimeout(total=10)
            async with aiohttp.ClientSession(headers=self.WX_HEADERS, timeout=to) as s:
                stations = self._wx_stations
                if not stations:
                    async with s.get("https://api.weather.gov/points/%.4f,%.4f" % (loc["latitude"], loc["longitude"])) as r:
                        r.raise_for_status()
                        url = (await r.json())["properties"]["observationStations"]
                    async with s.get(url) as r:
                        r.raise_for_status()
                        stations = [f["properties"]["stationIdentifier"] for f in (await r.json())["features"][:4]]
                    self._wx_stations = stations
                for sid in stations:
                    async with s.get("https://api.weather.gov/stations/%s/observations/latest" % sid) as r:
                        if r.status != 200:
                            continue
                        p = (await r.json())["properties"]
                    t = (p.get("temperature") or {}).get("value")
                    if t is None:
                        continue  # station is up but not reporting temperature; try the next nearest
                    h = (p.get("relativeHumidity") or {}).get("value")
                    data = {"temp_f": round(t * 9 / 5 + 32), "humidity": round(h) if h is not None else None,
                            "desc": p.get("textDescription") or "", "station": sid, "observed": p.get("timestamp")}
                    break
        except Exception as e:
            log.warning("weather fetch failed (%s)", type(e).__name__)
        self._wx_cache = (time.monotonic(), data)
        return data

    def _sun_today(self, now):
        try:
            t = sun(self.loc.observer, date=now.date(), tzinfo=self.tz)
            return {"sunrise": t["sunrise"].isoformat(timespec="minutes"), "sunset": t["sunset"].isoformat(timespec="minutes")}
        except Exception:
            return None  # polar day/night or astral failure; the card just shows a dash

    async def dashboard(self):
        """Snapshot for the status page. Whitelists device fields so hosts, MACs and IDs never leave the Pi."""
        st = await self._cached_status()
        now = dt.datetime.now(self.tz)
        devices = []
        for n in self.devices:
            cfg = self.cfg["devices"].get(n) or {}
            s = st.get(n) or {}
            if cfg.get("optional") and s.get("error"):
                # Optional devices (a bulb switched off at the lamp) answer nothing when they have no power:
                # show them as simply off instead of as an error.
                s = {"on": False, "online": True}
            devices.append({"name": n, "type": cfg.get("type", ""), "room": cfg.get("room", ""),
                            "note": cfg.get("note", ""), "status": {k: s[k] for k in self.DASH_KEYS if k in s}})
        schedules = []
        for s in self.cfg.get("schedules", []):
            try:
                nxt = self.next_run(s, now)
                nxt = nxt.isoformat(timespec="minutes") if nxt else None
            except Exception:
                nxt = None
            schedules.append({"name": s["name"], "group": s["group"], "action": s["action"],
                              "at": str(s["at"]), "next": nxt})
        schedules.sort(key=lambda x: (x["next"] is None, x["next"] or ""))
        wifi = self.cfg["presence"].get("wifi") or {}
        return {
            "generated": now.isoformat(timespec="seconds"),
            "presence": {"state": self.presence,
                         "phase": self.presence_phase(),  # home | leaving | away: what pages should show
                         "away_pending": self._away_pending(),
                         "phone_seen_s_ago": int(time.monotonic() - self.last_seen) if wifi.get("enabled") else None},
            "problems": list(self.alerts.active.values()),
            "devices": devices,
            "schedules": schedules,  # the schedule loop skips these while away
            "groups": [{"name": g, "size": len(m), "members": m} for g, m in (self.cfg.get("groups") or {}).items() if len(m) > 1],  # single-device groups are just that device
            "events": list(reversed(self.events)),
            "pi": await self._pi_stats_cached(),
            "weather": await self._weather(),
            "sun": self._sun_today(now),
            "photo": next((p for p in self.frame.photos() if isinstance(p, dict)), None) if self.frame else None,  # today's Unsplash photo, for the TV
        }

    # ---- presence: shared transitions
    async def presence_set(self, state):
        """API entry (Shortcuts). 'away' waits away_delay_minutes; 'home' takes effect immediately."""
        if state not in ("home", "away"):
            raise ValueError("state must be home or away")
        self._cancel_pending_away()
        if state == "away":
            delay = self.cfg["presence"].get("away_delay_minutes", 10) * 60
            self._away_task = asyncio.create_task(self._delayed_away(delay))
            return "away in %d s unless you return" % delay
        self.last_seen = time.monotonic()
        self._misses = 0
        await self._transition("home")
        return "home"

    def _away_pending(self):
        return bool(self._away_task and not self._away_task.done())

    def presence_phase(self):
        """'leaving' = still home, but an API 'away' is counting down (away_delay_minutes)."""
        return "away" if self.presence == "away" else "leaving" if self._away_pending() else "home"

    def _cancel_pending_away(self):
        """Leave the 'leaving' state: drop a scheduled away (API 'away' delay) if one is waiting."""
        if self._away_task:
            self._away_task.cancel()
            self._away_task = None

    async def _transition(self, target):
        """The only way presence changes. Serialized; a no-op if already at `target` once the lock is held."""
        async with self._presence_lock:
            if self.presence == target:
                return False
            await (self._go_away() if target == "away" else self._come_home())
            return True

    async def _delayed_away(self, delay):
        try:
            await asyncio.sleep(delay)
            await self._transition("away")
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.exception("delayed away failed")
            await self.alerts.fail(("away",), "Away mode failed (%s)" % type(e).__name__, "high")

    async def _go_away(self):
        self.presence = "away"
        self._save(presence="away")
        a = self.cfg["presence"]["away_actions"]
        problems = []
        for n in a.get("lock", []):
            e = await self._guard(("lock", n), "lock " + n, self.devices[n].lock(), "high")
            if e:
                problems.append("lock failed")
                continue
            try:  # confirm with a fresh login: never trust the command alone
                st = await self.devices[n].status(fresh=True)
                if st.get("locked") is not True:
                    problems.append("door NOT confirmed locked")
                    await self.alerts.fail(("lockverify", n), "Door not confirmed locked after leaving", "high")
                else:
                    await self.alerts.ok(("lockverify", n), "door locked")
            except Exception as ex:
                problems.append("lock unverified")
                await self.alerts.fail(("lockverify", n), "Could not verify door lock (%s)" % type(ex).__name__, "high")
        for g in a.get("lights_off", []):
            if await self.set_group(g, "off"):
                problems.append("lights")
        th = a.get("thermostat")
        if th:
            t = self.devices[th["name"]]
            try:
                if "thermostat" not in self._load():  # never overwrite the real setpoints with setback ones
                    snap = await t.status(fresh=True)
                    self._save(thermostat={k: snap[k] for k in ("heat", "cool", "mode")})
                await t.set(heat=th.get("heat"), cool=th.get("cool"))
                await self.alerts.ok(("thermo",), "thermostat")
            except Exception as e:
                problems.append("thermostat")
                log.error("setback failed: %s", e)
                await self.alerts.fail(("thermo",), "Thermostat setback failed (%s)" % type(e).__name__, "high")
        if a.get("tv_off") and self.tv:
            try:
                await self.tv.off()
            except Exception as e:
                problems.append("TV")
                log.error("tv off failed: %s", e)
        self._event("away mode", "failed" if problems else "ok", ", ".join(problems))
        if problems:
            await self.alerts.info("Left home, but: %s" % ", ".join(problems), "high")
        else:
            log.info("away mode on")

    async def _come_home(self):
        self.presence = "home"
        self._save(presence="home")
        th = self.cfg["presence"]["away_actions"].get("thermostat")
        saved = self._load().get("thermostat")
        restored = None
        # Prefer the thermostat's own routine (what it would be set to right now); else what it was when we left.
        target = self._scheduled_setpoints(dt.datetime.now(self.tz)) or saved
        if self.cfg["presence"].get("home_actions", {}).get("restore_thermostat") and th and target:
            err = await self._guard(("thermo",), "thermostat restore",
                                    self.devices[th["name"]].set(heat=target.get("heat"), cool=target.get("cool")), "high")
            restored = err is None
            if restored:
                self._save(thermostat=None)  # keep the snapshot if restore failed, retry next time
        self._event("home mode", "failed" if restored is False else "ok",
                    "thermostat not restored" if restored is False else "")
        if restored is False:
            await self.alerts.info("Back home, but the thermostat was NOT restored", "high")
        log.info("home (thermostat restored: %s)", restored)
        await self.catch_up()

    def _scheduled_setpoints(self, now):
        """The thermostat routine's setpoints in effect at `now` (from presence.thermostat_schedule), or None."""
        sched = self.cfg["presence"].get("thermostat_schedule") or []
        best = None
        for back in (1, 0):
            day = now.date() - dt.timedelta(days=back)
            weekend = day.weekday() >= 5
            for e in sched:
                if e.get("days", "all") not in ("all", "weekends" if weekend else "weekdays"):
                    continue
                h, m = map(int, str(e["at"]).split(":"))
                t = dt.datetime.combine(day, dt.time(h, m), tzinfo=self.tz)
                if t <= now and (best is None or t > best[0]):
                    best = (t, e)
        return {"heat": best[1]["heat"], "cool": best[1]["cool"]} if best else None

    async def thermostat_guard_loop(self):
        """While away, keep the away setpoints: the thermostat's own schedule (5:00, 21:00, ...) would
        otherwise switch it back to comfort temperatures. Re-checks every 10 minutes."""
        th = self.cfg["presence"]["away_actions"].get("thermostat")
        if not th:
            return
        t = self.devices[th["name"]]
        while True:
            self.beats["thermo_guard"] = time.monotonic()
            if self.presence == "away":
                try:
                    st = await t.status(fresh=True)
                    if st.get("heat") != th.get("heat") or st.get("cool") != th.get("cool"):
                        log.info("thermostat drifted to heat %s / cool %s while away (its own schedule?); resetting",
                                 st.get("heat"), st.get("cool"))
                        await t.set(heat=th.get("heat"), cool=th.get("cool"))
                    await self.alerts.ok(("thermo_guard",), "thermostat away setpoints")
                except Exception as e:
                    await self.alerts.fail(("thermo_guard",), "Could not hold away thermostat setting (%s)" % type(e).__name__)
            await asyncio.sleep(600)

    def _away_optional_lights(self):
        """Optional devices (e.g. bedroom_lamp) in the away lights_off groups."""
        names = []
        for g in self.cfg["presence"]["away_actions"].get("lights_off", []):
            names += [d.name for d in self.group(g) if self._optional(d) and d.name not in names]
        return names

    async def away_lights_loop(self):
        """While away, keep trying to turn off optional lights until each one succeeds once. The bedroom bulb's
        Wi-Fi often misses the off when you leave and reconnects minutes later, still on."""
        done = set()
        while True:
            if self.presence != "away":
                done.clear()
            else:
                for n in self._away_optional_lights():
                    if n in done:
                        continue
                    try:
                        await self.devices[n].off()
                        done.add(n)
                        log.info("%s turned off while away", n)
                    except Exception as e:
                        log.debug("%s still unreachable while away: %s", n, e)
            await asyncio.sleep(120)

    async def night_lock_loop(self):
        """While home at night (presence.night_lock start..end), lock the door once it has been seen unlocked for
        after_minutes. Silent when it works; a failed lock alerts like any other lock failure."""
        nl = self.cfg["presence"].get("night_lock")
        if not nl:
            return
        name = nl.get("name", "front_door")
        door, after = self.devices[name], nl.get("after_minutes", 10) * 60
        start, end = str(nl.get("start", "23:00")), str(nl.get("end", "06:00"))
        unlocked_since = None
        while True:
            self.beats["night_lock"] = time.monotonic()
            now = dt.datetime.now(self.tz).strftime("%H:%M")
            night = start <= now < end if start < end else (now >= start or now < end)
            locked = None
            if night and self.presence == "home":
                try:
                    locked = (await door.status()).get("locked")
                except Exception as e:
                    log.info("night lock: status failed (%s)", type(e).__name__)
            if locked is False:
                unlocked_since = unlocked_since or time.monotonic()
                if time.monotonic() - unlocked_since >= after:
                    if not await self._guard(("lock", name), "night auto-lock " + name, door.lock(), "high"):
                        log.info("night auto-lock: %s locked", name)
                        self._event("night auto-lock", "ok")
                        self._status_cache = None
                        unlocked_since = None
            elif locked is True or not night or self.presence != "home":
                unlocked_since = None  # a failed status read keeps the timer running
            await asyncio.sleep(120)

    async def arriving(self):
        """Assisted by default: notify only. Never unlocks unless auto_unlock is on (not implemented)."""
        if not self.cfg["presence"].get("auto_unlock"):
            # "notify only" means it has to actually reach the phone, so it must be high priority —
            # Alerts.info() with the default priority only writes to the log.
            await self.alerts.info("Arriving. Auto-unlock is off.", "high")
            return "notified"
        raise NotImplementedError("auto_unlock needs the safety checks from the plan")

    # ---- Wi-Fi presence (Pi-side; no phone app)
    async def _ping(self, ip, count=2):
        p = await asyncio.create_subprocess_exec("ping", "-c", str(count), "-W", "2", ip,
                                                 stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
        try:
            return await asyncio.wait_for(p.wait(), 15) == 0
        except asyncio.TimeoutError:
            await _reap(p)
            return False

    async def _neigh_ip_for_mac(self, mac, reachable_only=False):
        """IPv4 the kernel's neighbour table has for this MAC (not failed), or None."""
        for line in (await _output("ip", "-4", "neigh", "show")).lower().splitlines():
            parts = line.split()
            if "lladdr" in parts and parts[parts.index("lladdr") + 1] == mac and parts[-1] not in ("failed", "incomplete"):
                if not reachable_only or parts[-1] == "reachable":
                    return parts[0]
        return None

    async def _sweep(self, prefix):
        """Ping the /24 once so the neighbour table learns every live host (rate limited by caller)."""
        sem = asyncio.Semaphore(48)

        async def one(i):
            async with sem:
                p = await asyncio.create_subprocess_exec("ping", "-c", "1", "-W", "1", "%s.%d" % (prefix, i),
                                                         stdout=asyncio.subprocess.DEVNULL,
                                                         stderr=asyncio.subprocess.DEVNULL)
                try:
                    await p.wait()
                except asyncio.CancelledError:  # sweep timed out: don't leave the ping running or unreaped
                    await _reap(p)
                    raise
        await asyncio.wait_for(asyncio.gather(*[one(i) for i in range(1, 255)]), 90)

    async def _alive(self, ip, mac):
        """Ping it; iPhones in Wi-Fi sleep ignore ICMP but still answer ARP, so a REACHABLE neighbour entry
        (fresh ARP reply to our probe) with the right MAC also counts. STALE entries never count."""
        if await self._ping(ip):
            return True
        out = (await _output("ip", "neigh", "show", ip)).lower()
        return mac in out and "reachable" in out

    async def _find_by_mac(self, mac, ip, w):
        """Is the device with this MAC alive? Starts at its last known IP, else looks it up by MAC."""
        if ip and await self._alive(ip, mac):
            return ip
        found = await self._neigh_ip_for_mac(mac)
        if found is None and time.monotonic() - self._last_sweep > 300:
            self._last_sweep = time.monotonic()
            try:
                await self._sweep(w["phone_ip"].rsplit(".", 1)[0])
            except Exception as e:
                log.warning("subnet sweep failed: %s", e)
            found = await self._neigh_ip_for_mac(mac)
        if found:
            ok = await self._ping(found)
            if not ok:  # asleep phone: our packets made the kernel re-probe; REACHABLE soon = alive, FAILED = gone
                await asyncio.sleep(8)
                ok = await self._neigh_ip_for_mac(mac, reachable_only=True) == found
            if ok:
                return found
        return None

    async def _bt_connected(self, addr):
        """BlueZ says the paired phone is connected right now (Classic or LE, via phonelink's pairing)."""
        path = "/org/bluez/hci0/dev_" + addr.upper().replace(":", "_")
        try:
            out = await _output("busctl", "get-property", "org.bluez", path, "org.bluez.Device1", "Connected", timeout=10)
        except asyncio.TimeoutError:
            return False
        return out.strip() == "b true"

    async def _phone_seen(self, w):
        """True/False, or None if our own network looks down (then we learn nothing about the phone).
        The phone is tracked by MAC (one per Wi-Fi network when Private Wi-Fi Address is on), so an IP
        change or a 2.4/5 GHz switch cannot cause a false 'away'. A live Bluetooth link to the Pi also
        counts as home, even with Wi-Fi off."""
        if w.get("phone_bt") and await self._bt_connected(w["phone_bt"]):
            return True
        macs = _config_macs(w)
        macs += [m for m in self._load().get("learned_phone_macs", []) if m not in macs]
        for i, mac in enumerate(m.lower() for m in macs):
            known = self._phone_ips.get(mac) or (w["phone_ip"] if i == 0 else None)
            now_ip = await self._find_by_mac(mac, known, w)
            if now_ip:
                if now_ip != known:
                    log.info("phone (%s) now at %s (tracked by MAC)", mac, now_ip)
                self._phone_ips[mac] = now_ip
                return True
        gw = w.get("gateway")
        if gw and not await self._ping(gw):
            return None
        return False

    async def presence_loop(self):
        w = self.cfg["presence"].get("wifi") or {}
        if not w.get("enabled"):
            return
        absent_after = w.get("away_after_minutes", 12) * 60
        every = w.get("check_seconds", 60)
        need_misses = w.get("min_misses", 3)
        self.last_seen = time.monotonic()
        log.info("wifi presence on: %s, away after %d s", w["phone_ip"], absent_after)
        first = True
        while True:
            self.beats["presence"] = time.monotonic()
            seen = await self._phone_seen(w)
            if first:
                log.info("startup presence check: phone %s", {True: "seen", False: "NOT seen", None: "unknown"}[seen])
                first = False
            if seen is None:
                log.warning("gateway unreachable; skipping presence check")
            elif seen:
                self.last_seen, self._misses = time.monotonic(), 0
                self._cancel_pending_away()  # phone is here: a pending API 'away' was a mistake
                if self.presence == "away":
                    log.info("phone back on wifi -> home")
                    await self._transition("home")
            else:
                self._misses += 1
                if (self.presence == "home" and self._misses >= need_misses
                        and time.monotonic() - self.last_seen > absent_after):
                    log.info("phone absent %d s -> away", absent_after)
                    self._cancel_pending_away()
                    await self._transition("away")
            await asyncio.sleep(every)

    async def learn_phone(self, ip):
        """An authenticated Shortcut request came from the phone on the LAN: it is home, and if its
        private Wi-Fi address changed (forgot/rejoined a network) remember the new one."""
        parts = (await _output("ip", "neigh", "show", ip)).lower().split()
        mac = parts[parts.index("lladdr") + 1] if "lladdr" in parts else None
        known = _config_macs(self.cfg["presence"].get("wifi") or {})
        learned = self._load().get("learned_phone_macs", [])
        if mac and mac not in known and mac not in learned:
            self._save(learned_phone_macs=learned + [mac])
            log.warning("learned new phone Wi-Fi address %s at %s", mac, ip)
            await self.alerts.info("Learned your phone's new Wi-Fi address (%s)" % mac)
        self.last_seen, self._misses = time.monotonic(), 0
        if self.presence == "away":
            await self._transition("home")

    # ---- schedules (wall-clock based, DST safe)
    def _when(self, sched, day):
        at = sched["at"]
        if at == "sunset":
            t = sun(self.loc.observer, date=day, tzinfo=self.tz)["sunset"]
            return t + dt.timedelta(minutes=sched.get("offset_minutes", 0))
        h, m = map(int, str(at).split(":"))
        return dt.datetime.combine(day, dt.time(h, m), tzinfo=self.tz)

    def next_run(self, sched, after):
        for add in range(0, 3):
            t = self._when(sched, after.astimezone(self.tz).date() + dt.timedelta(days=add))
            if t.timestamp() > after.timestamp():
                return t

    async def _schedule_loop(self, sched):
        key = "sched:" + sched["name"]
        after = dt.datetime.now(self.tz)
        while True:
            t = self.next_run(sched, after)
            log.info("%s next at %s", sched["name"], t.isoformat())
            while True:  # short sleeps: survive clock jumps (NTP sync after boot, DST)
                self.beats[key] = time.monotonic()
                remaining = t.timestamp() - time.time()
                if remaining <= 0:
                    break
                await asyncio.sleep(min(60, remaining))
            if time.time() - t.timestamp() > 300:
                log.warning("%s overdue by >5 min (clock jump?); skipping", sched["name"])
                self._event(sched["name"], "skipped", "overdue (clock jump)")
            elif self.presence == "away":
                log.info("%s skipped (away)", sched["name"])
                self._event(sched["name"], "skipped", "away")
            else:
                await self.set_group(sched["group"], sched["action"])
            after = max(dt.datetime.now(self.tz), t + dt.timedelta(seconds=1))

    async def catch_up(self):
        """If now is inside an evening-on..off window (even across midnight), turn that group on."""
        if self.presence == "away":
            return
        now = dt.datetime.now(self.tz)
        for on in [s for s in self.cfg["schedules"] if s["action"] == "on"]:
            offs = [s for s in self.cfg["schedules"] if s["action"] == "off" and s["group"] == on["group"]]
            if not offs:
                continue
            for back in (1, 0):
                day = now.date() - dt.timedelta(days=back)
                on_t, off_t = self._when(on, day), self._when(offs[0], day)
                if off_t <= on_t:
                    off_t += dt.timedelta(days=1)
                if on_t <= now < off_t:
                    log.info("catch-up: %s should be on", on["group"])
                    await self.set_group(on["group"], "on")
                    break

    # ---- maintenance + heartbeat
    async def maintenance_loop(self):
        """Every 6h: poll every device (finds dead ones early) and check the lock battery."""
        await asyncio.sleep(60)
        while True:
            self.beats["maintenance"] = time.monotonic()
            for n, d in self.devices.items():
                if self._optional(d):
                    continue  # manual-only devices (e.g. bedroom_lamp pull cord) are often off; polling just logs timeouts
                try:
                    st = await d.status()
                    await self.alerts.ok(("poll", n), n)
                    b = st.get("battery") if isinstance(st, dict) else None
                    if isinstance(b, (int, float)) and b <= 20:
                        await self.alerts.fail(("battery", n), "%s battery low (%s%%)" % (n, b))
                    elif b is not None:
                        await self.alerts.ok(("battery", n), "%s battery ok" % n)
                except Exception as e:
                    if not self._optional(d):
                        await self.alerts.fail(("poll", n), "%s unreachable (%s)" % (n, type(e).__name__))
            await asyncio.sleep(6 * 3600)

    async def heartbeat_loop(self):
        """Dead-man's switch: every 10 min, if every loop is alive, post a heartbeat to a private ntfy topic
        (NTFY_HEARTBEAT_TOPIC). A GitHub Actions job (.github/workflows/deadman.yml) alerts if they stop."""
        hb_topic = os.environ.get("NTFY_HEARTBEAT_TOPIC")
        if not hb_topic:
            log.info("no heartbeat target set; dead-man's switch disabled")
            return
        while True:
            now = time.monotonic()
            limits = {"presence": 300, "maintenance": 7 * 3600, "thermo_guard": 1500, "night_lock": 900}
            stale = [k for k, v in self.beats.items() if now - v > limits.get(k, 300)]
            if stale:
                log.error("heartbeat withheld, stale loops: %s", stale)
            else:
                try:
                    async with aiohttp.ClientSession() as s:
                        async with s.post("https://ntfy.sh/" + hb_topic, data=b"alive",
                                          headers={"Priority": "min"}, timeout=aiohttp.ClientTimeout(total=15)):
                            pass  # leaving the block releases the response (else "Unclosed connection")
                except Exception as e:
                    log.warning("heartbeat failed: %s", e)
            await asyncio.sleep(600)

    # ---- supervision: no loop may die silently
    async def _supervise(self, name, factory):
        while True:
            try:
                await factory()
                return
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log.exception("loop %s crashed", name)
                await self.alerts.fail(("loop", name), "Internal loop '%s' crashed (%s), restarting" % (name, type(e).__name__), "high")
                await asyncio.sleep(10)

    def start_background(self):
        loops = [("sched:" + s["name"], (lambda s=s: self._schedule_loop(s))) for s in self.cfg["schedules"]]
        loops += [("presence", self.presence_loop), ("maintenance", self.maintenance_loop),
                  ("thermo_guard", self.thermostat_guard_loop), ("away_lights", self.away_lights_loop),
                  ("night_lock", self.night_lock_loop),
                  ("heartbeat", self.heartbeat_loop)]
        if self.frame:
            loops.append(("frame_watch", self.frame.watch_loop))
            loops.append(("unsplash", self.frame.unsplash_loop))
        if self.spotify.configured:
            loops.append(("spotify", self.spotify.run))
        return [asyncio.create_task(self._supervise(n, f)) for n, f in loops]
