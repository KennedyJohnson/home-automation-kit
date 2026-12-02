"""Wall-frame dashboard data: calendar (iCal feeds), NWS forecast and a local photo folder.
Served by api.py as /frame (page shell, no data) and /frame.json + /frame/photo/{name} (bearer auth)."""
import asyncio
import datetime as dt
import html
import logging
import math
import os
import re
import time

import aiohttp

log = logging.getLogger(__name__)

PHOTO_EXT = (".jpg", ".jpeg", ".png", ".webp", ".gif")
PHOTO_TYPES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp", ".gif": "image/gif"}


def plain_text(s, limit=1500):
    """Google puts HTML in event descriptions: keep line breaks, drop tags, decode entities, cap the length."""
    s = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>", "\n", s)
    s = html.unescape(re.sub(r"<[^>]+>", "", s))
    s = re.sub(r"\n{3,}", "\n\n", s).strip()
    return s if len(s) <= limit else s[:limit].rstrip() + "..."


def _number(v):
    """A Shortcuts value as a number, or None when missing. Takes numbers, numeric text ("8,123"), and a list or
    one-per-line text of samples, which are summed (Find Health Samples without Calculate Statistics)."""
    if v is None or v == "" or v == []:
        return None
    if isinstance(v, bool):
        raise TypeError("expected a number, got bool")
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, list):
        return sum(_number(x) or 0 for x in v)
    if isinstance(v, str):
        lines = [x.strip().replace(",", "") for x in v.splitlines() if x.strip()]
        try:
            return sum(float(x) for x in lines) if lines else None
        except ValueError:
            raise ValueError("not a number (%d lines of text)" % len(lines)) from None
    raise TypeError("expected a number, got %s" % type(v).__name__)


class Frame:
    CAL_TTL = 900        # calendar feeds: refetch every 15 min
    FC_TTL = 1800        # NWS forecast updates about hourly
    CAL_DAYS = 7

    def __init__(self, engine):
        self.engine = engine
        fcfg = engine.cfg.get("frame") or {}
        self.photo_dir = os.path.expanduser(fcfg.get("photos_dir", "~/Pictures/frame"))
        # FRAME_ICS_URLS (secrets.env): space-separated private iCal links. They are secrets, never logged or returned.
        # config.yaml frame.public_ics: public feeds (e.g. holidays) that are fine to keep in git.
        self.ics_urls = os.environ.get("FRAME_ICS_URLS", "").split() + list(fcfg.get("public_ics") or [])
        self._cal = None
        self._fc = None
        self.unsplash_file = os.path.join(self.photo_dir, ".unsplash.jpg")  # dot file: not listed as a local photo
        self.screen_off = False  # "turn off screen" button: holds the screen off until the schedule itself goes off
        self.page_seen = self.kiosk_seen = time.time()  # last /frame.json (page script running) and /frame/screen (kiosk app) request

    # ---- calendar
    async def _swr(self, name, ttl, fetch):
        """Stale-while-revalidate: a fresh cache is returned as is, a stale one is returned immediately while a single
        background fetch refreshes it, and only the very first call waits. A slow feed can't stall /frame.json."""
        c = getattr(self, name)
        if c and time.monotonic() - c[0] < ttl:
            return c[1]
        if c:
            if not getattr(self, name + "_busy", False):
                setattr(self, name + "_busy", True)

                async def bg():
                    try:
                        await fetch()
                    finally:
                        setattr(self, name + "_busy", False)
                self.engine.spawn(bg())
            return c[1]
        return await fetch()

    async def _calendar(self):
        return await self._swr("_cal", self.CAL_TTL, self._calendar_fetch)

    async def _calendar_fetch(self):
        data = self._cal[1] if self._cal else []
        if not self.ics_urls:
            return []
        try:
            import icalendar
            import recurring_ical_events
            tz = self.engine.tz
            start = dt.datetime.now(tz).replace(hour=0, minute=0, second=0, microsecond=0)
            end = start + dt.timedelta(days=self.CAL_DAYS)
            events = []
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as s:
                for i, url in enumerate(self.ics_urls):
                    async with s.get(url) as r:
                        r.raise_for_status()
                        cal = icalendar.Calendar.from_ical(await r.read())
                    for ev in recurring_ical_events.of(cal).between(start, end):
                        b, e = ev.get("DTSTART").dt, ev.get("DTEND").dt if ev.get("DTEND") else None
                        all_day = not isinstance(b, dt.datetime)
                        if all_day:
                            b_s, e_s = b.isoformat(), (e.isoformat() if e else None)
                        else:
                            b_s = b.astimezone(tz).isoformat(timespec="minutes")
                            e_s = e.astimezone(tz).isoformat(timespec="minutes") if isinstance(e, dt.datetime) else None
                        events.append({"title": str(ev.get("SUMMARY") or "(busy)"), "start": b_s, "end": e_s,
                                       "all_day": all_day, "cal": i, "where": str(ev.get("LOCATION") or ""),
                                       "desc": plain_text(str(ev.get("DESCRIPTION") or ""))})
            events.sort(key=lambda x: (x["start"][:10], not x["all_day"], x["start"]))
            data = events
        except Exception as e:
            log.warning("calendar fetch failed (%s)", type(e).__name__)
        self._cal = (time.monotonic(), data)
        return data

    # ---- forecast
    async def _forecast(self):
        return await self._swr("_fc", self.FC_TTL, self._forecast_fetch)

    async def _forecast_fetch(self):
        data = self._fc[1] if self._fc else {"daily": [], "hourly": []}
        try:
            loc = self.engine.cfg["location"]
            async with aiohttp.ClientSession(headers=self.engine.WX_HEADERS, timeout=aiohttp.ClientTimeout(total=15)) as s:
                async with s.get("https://api.weather.gov/points/%.4f,%.4f" % (loc["latitude"], loc["longitude"])) as r:
                    r.raise_for_status()
                    props = (await r.json())["properties"]
                out = {}
                for key, url, n in (("daily", props["forecast"], 10), ("hourly", props["forecastHourly"], 12)):
                    async with s.get(url) as r:
                        r.raise_for_status()
                        periods = (await r.json())["properties"]["periods"][:n]
                    out[key] = [{"name": p["name"], "day": p["isDaytime"], "temp": p["temperature"],
                                 "short": p["shortForecast"], "start": p["startTime"],
                                 "pop": (p.get("probabilityOfPrecipitation") or {}).get("value"),
                                 "wind": ("%s %s" % (p.get("windSpeed") or "", p.get("windDirection") or "")).strip(),
                                 "detail": (p.get("detailedForecast") or "") if key == "daily" else ""} for p in periods]
                try:  # NWS has no UV index; Open-Meteo is keyless. A failure here keeps the NWS forecast.
                    async with s.get("https://api.open-meteo.com/v1/forecast", params={
                            "latitude": loc["latitude"], "longitude": loc["longitude"], "current": "uv_index",
                            "daily": "uv_index_max", "timezone": "auto", "forecast_days": 1}) as r:
                        r.raise_for_status()
                        j = await r.json()
                    out["uv"] = {"now": j["current"]["uv_index"], "max": j["daily"]["uv_index_max"][0]}
                except Exception as e:
                    log.warning("uv fetch failed (%s)", type(e).__name__)
                try:  # US AQI, same keyless provider (its pollen data covers Europe only)
                    async with s.get("https://air-quality-api.open-meteo.com/v1/air-quality", params={
                            "latitude": loc["latitude"], "longitude": loc["longitude"], "current": "us_aqi", "timezone": "auto"}) as r:
                        r.raise_for_status()
                        out["aqi"] = (await r.json())["current"]["us_aqi"]
                except Exception as e:
                    log.warning("aqi fetch failed (%s)", type(e).__name__)
            data = out
        except Exception as e:
            log.warning("forecast fetch failed (%s)", type(e).__name__)
        self._fc = (time.monotonic(), data)
        return data

    # ---- photos
    async def unsplash_loop(self):
        """Once a day: one random photo from Unsplash's Nature topic (UNSPLASH_ACCESS_KEY). It is the only photo on
        the frame all day (replaces the local folder), credited to the photographer; we ping download_location as the API
        terms ask. The Pi downloads it and serves it like a local photo: the frame's Android 7 WebView would not load
        images.unsplash.com directly."""
        key = os.environ.get("UNSPLASH_ACCESS_KEY")
        if not key:
            log.info("no UNSPLASH_ACCESS_KEY; frame uses the local photo folder")
            return
        api, hdr = "https://api.unsplash.com", {"Authorization": "Client-ID " + key, "Accept-Version": "v1"}
        while True:
            st = self.engine._load()
            if st.get("unsplash_day") != dt.date.today().isoformat() or not os.path.exists(self.unsplash_file):
                try:
                    async with aiohttp.ClientSession(headers=hdr, timeout=aiohttp.ClientTimeout(total=20)) as s:
                        topic = st.get("unsplash_topic")
                        if not topic:
                            async with s.get(api + "/topics/nature") as r:
                                r.raise_for_status()
                                topic = (await r.json())["id"]
                        # 10 landscape candidates in one call; the PC wallpaper is 5K, so take the first one at least
                        # 5120 px wide, else the widest (tall or small photos get cropped and upscaled on the desktop).
                        async with s.get(api + "/photos/random", params={"topics": topic, "content_filter": "high",
                                                                         "orientation": "landscape", "count": 10}) as r:
                            r.raise_for_status()
                            cands = await r.json()
                        p = next((c for c in cands if c.get("width", 0) >= 5120),
                                 max(cands, key=lambda c: c.get("width", 0)))
                        async with s.get(p["links"]["download_location"]) as r:
                            pass
                        async with s.get(p["urls"]["raw"] + "&w=1280&q=80&fm=jpg&fit=max", headers={"Authorization": ""}) as r:
                            r.raise_for_status()
                            img = await r.read()
                        # The PC's desktop wallpaper (pc/dashboard-wallpaper.sh) uses the same photo at full size.
                        wide = None
                        try:
                            async with s.get(p["urls"]["raw"] + "&q=95&fm=jpg", headers={"Authorization": ""},
                                             timeout=aiohttp.ClientTimeout(total=120)) as r:
                                r.raise_for_status()
                                wide = await r.read()
                        except (aiohttp.ClientError, asyncio.TimeoutError):
                            log.info("unsplash: no full-size copy today")
                    os.makedirs(self.photo_dir, exist_ok=True)
                    with open(self.unsplash_file + ".tmp", "wb") as f:
                        f.write(img)
                    os.replace(self.unsplash_file + ".tmp", self.unsplash_file)
                    wide_file = os.path.join(self.photo_dir, ".unsplash-full.jpg")
                    if wide:
                        with open(wide_file + ".tmp", "wb") as f:
                            f.write(wide)
                        os.replace(wide_file + ".tmp", wide_file)
                    elif os.path.exists(wide_file):
                        os.remove(wide_file)  # yesterday's photo: the PC falls back to today's frame copy
                    # name changes daily so the frame never shows yesterday's cached copy
                    photo = {"name": "unsplash-%s.jpg" % dt.date.today().isoformat(), "by": p["user"]["name"],
                             "link": p["user"]["links"]["html"] + "?utm_source=home_frame&utm_medium=referral",
                             "id": p["id"], "raw": p["urls"]["raw"]}
                    self.engine._save(unsplash=[photo], unsplash_topic=topic,
                                      unsplash_day=dt.date.today().isoformat())
                    log.info("unsplash: new photo by %s", photo["by"])
                    await self.engine.alerts.ok(("frame", "unsplash"), "Unsplash photos")
                except Exception as e:
                    await self.engine.alerts.fail(("frame", "unsplash"), "Unsplash daily photo failed (%s)" % type(e).__name__)
            await asyncio.sleep(3600)  # retries hourly after a failure; a new day is picked up within the hour

    def photos(self):
        """Today's Unsplash photo ({name, by, link}) when there is one, else the local folder's file names."""
        u = self.engine._load().get("unsplash")
        if u:
            return u
        try:
            return sorted(f for f in os.listdir(self.photo_dir)
                          if f.lower().endswith(PHOTO_EXT) and not f.startswith("."))
        except FileNotFoundError:
            return []

    def photo_path(self, name):
        """Only plain file names listed by photos(): no paths, so nothing outside the folder is reachable."""
        if any(isinstance(p, dict) and p.get("name") == name for p in self.photos()):
            # The state can list a photo whose download failed or that was since deleted; returning the path
            # anyway makes FileResponse raise while preparing the reply (and the 24h Cache-Control then pins
            # the broken image). Fall through to "no such photo" instead.
            if os.path.exists(self.unsplash_file):
                return self.unsplash_file, "image/jpeg"
            return None, None
        if name not in self.photos() or not name.lower().endswith(PHOTO_EXT):
            return None, None
        return os.path.join(self.photo_dir, name), PHOTO_TYPES[os.path.splitext(name)[1].lower()]

    def screen(self):
        """Should the frame's screen be on? Only during active hours (frame.screen start/weekend_start/end/weekend_end in config) while
        presence is home. The kiosk app polls this every minute and lets the backlight sleep when it is False."""
        sc = (self.engine.cfg.get("frame") or {}).get("screen") or {}
        t = dt.datetime.now(self.engine.tz)
        on_at, off_at = str(sc.get("start", "07:00")), str(sc.get("end", "23:00"))
        if t.weekday() >= 5:  # Sat/Sun: optional later start
            on_at = str(sc.get("weekend_start", on_at))
        if t.weekday() in (4, 5):  # Fri/Sat nights: optional later end
            off_at = str(sc.get("weekend_end", off_at))
        now = t.strftime("%H:%M")
        hours = on_at <= now < off_at if on_at < off_at else (now >= on_at or now < off_at)
        if not hours:
            self.screen_off = False
        home = self.engine.presence != "away"
        on = hours and home and not self.screen_off
        reason = "on" if on else ("night" if not hours else "away" if not home else "button")
        return {"on": on, "reason": reason, "hours": [on_at, off_at]}

    def set_steps(self, today, yesterday=None, today_mi=None, yesterday_mi=None):
        """From the iPhone shortcut: today's (and yesterday's) step totals and optional miles walked.
        Keeps the last 8 days by the Pi's date; a total only grows within a day, so the higher value wins."""
        st = self.engine._load()
        days, miles = dict(st.get("steps") or {}), dict(st.get("miles") or {})
        d = dt.date.today()
        for day, n, mi in ((d, today, today_mi), (d - dt.timedelta(days=1), yesterday, yesterday_mi)):
            k = day.isoformat()
            n, mi = _number(n), _number(mi)
            if n is not None:
                n = float(n)
                if not math.isfinite(n):
                    raise ValueError("steps out of range")
                n = int(n)
                if not 0 <= n < 200000:
                    raise ValueError("steps out of range")
                days[k] = max(n, days.get(k, 0))
            if mi is not None:
                mi = round(float(mi), 2)
                if not 0 <= mi < 100:
                    raise ValueError("miles out of range")
                miles[k] = max(mi, miles.get(k, 0))
        days, miles = dict(sorted(days.items())[-8:]), dict(sorted(miles.items())[-8:])
        self.engine._save(steps=days, miles=miles, steps_at=int(time.time() * 1000))
        return days

    def steps(self):
        """The last 7 days, oldest first, 0 for days with no upload (null if nothing was ever sent). mi is null when unknown."""
        st = self.engine._load()
        days, miles = st.get("steps"), st.get("miles") or {}
        if not days:
            return None
        d = dt.date.today()
        out = []
        for i in range(6, -1, -1):
            k = (d - dt.timedelta(days=i)).isoformat()
            out.append({"date": k, "n": days.get(k, 0), "mi": miles.get(k)})
        return out

    def set_reminders(self, text):
        """From the iPhone shortcut: all incomplete reminders, one per line as "Title" or "Title | due". Replaces the list."""
        items = []
        for line in str(text).splitlines()[:50]:
            title, _, due = line.partition("|")
            if title.strip():
                items.append({"title": title.strip()[:120], "due": due.strip()[:40] or None})
        self.engine._save(reminders=items, reminders_at=int(time.time() * 1000))
        return items

    def health(self):
        """Open problems with the wall frame and its iPhone feeds: [(key, bad, message)]."""
        now, st, home = time.time(), self.engine._load(), self.engine.presence != "away"
        def old(k, hours):  # iPhone uploads only run on home Wi-Fi, so don't nag while away
            return home and now - (st.get(k) or 0) / 1000 > hours * 3600
        return [("kiosk", now - self.kiosk_seen > 600, "Wall frame app not checking in for 10+ min (off, crashed or off Wi-Fi)"),
                ("page", self.screen()["on"] and now - self.page_seen > 900, "Wall frame page not loading data for 15+ min (script broken?)"),
                ("steps", old("steps_at", 26), "No steps upload from the iPhone in over a day"),
                ("reminders", old("reminders_at", 26), "No reminders upload from the iPhone in over a day")]

    async def watch_loop(self):
        """Every 5 min: alert (ntfy + dashboard Problems) when the frame or its data feeds stop, 'recovered' when they resume."""
        await asyncio.sleep(900)  # let the frame reconnect after a restart/deploy
        while True:
            for key, bad, msg in self.health():
                if bad:
                    await self.engine.alerts.fail(("frame", key), msg)
                else:
                    await self.engine.alerts.ok(("frame", key), "wall frame " + key)
            await asyncio.sleep(300)

    async def snapshot(self):
        # page: frame.html's modification time. The page reloads itself when this changes, so a deploy reaches
        # the wall frame within one refresh (5 min) without touching the device.
        page = int(os.path.getmtime(os.path.join(os.path.dirname(os.path.abspath(__file__)), "frame.html")))
        return {"calendar": await self._calendar(), "forecast": await self._forecast(), "photos": self.photos(), "steps": self.steps(), "steps_at": self.engine._load().get("steps_at"), "reminders": self.engine._load().get("reminders"), "reminders_at": self.engine._load().get("reminders_at"), "page": page,
                "now": int(time.time() * 1000)}
