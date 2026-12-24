"""Spotify Connect now-playing and controls through SpotAPI (optional).

SPOTIFY_COOKIE (Pi secret, e.g. ``sp_dc=...``) is the only credential. A local
Player listener keeps one Connect session and a cached snapshot for the
dashboard; nothing here blocks /dashboard.json. If the cookie is missing the
feature is off; if it expires or Spotify is unreachable the loop records a
short error state and keeps retrying without raising into the Pi supervisor.
"""
import asyncio
import logging
import os
import time

log = logging.getLogger(__name__)

ACTIONS = ("toggle", "play", "pause", "next", "previous")


def _cookie():
    cookie = os.environ.get("SPOTIFY_COOKIE", "").strip()
    if cookie and "sp_dc=" not in cookie:
        cookie = "sp_dc=" + cookie
    return cookie


class Spotify:
    def __init__(self):
        self._client = None
        self._player = None
        self._error = None
        self._lock = asyncio.Lock()
        self._meta = {}
        self._meta_tasks = set()

    @property
    def configured(self):
        return bool(_cookie())

    def snapshot(self):
        player = self._player
        state = getattr(player, "state", None) if player else None
        connected = bool(player and getattr(player, "is_ready", False) and state)
        track = getattr(state, "track", None) if state else None
        uri = getattr(track, "uri", None) if track else None
        meta = self._meta.get(uri) or {}
        devices = getattr(player, "devices", ()) if player else ()
        active = next(
            (d for d in devices if d.id == getattr(state, "active_device_id", None)),
            None,
        ) if devices else None
        error = self._error
        if self.configured and not connected and not error:
            error = "waiting"
        return {
            "configured": self.configured,
            "connected": connected,
            "playing": bool(getattr(state, "is_playing", False)),
            "track": getattr(track, "name", None) or meta.get("track") or None,
            "artist": getattr(track, "artist", None) or meta.get("artist") or None,
            "album": getattr(track, "album", None) or meta.get("album") or None,
            "progress_ms": int(getattr(state, "position_ms", 0) or 0) if state else 0,
            "duration_ms": int(getattr(state, "duration_ms", 0) or 0) if state else 0,
            "device": getattr(active, "name", None),
            "volume": getattr(active, "volume_percent", None),
            "updated_ms": int(time.time() * 1000),
            "error": None if connected else error,
        }

    async def action(self, action):
        if action not in ACTIONS:
            raise ValueError("unknown Spotify action")
        player = self._player
        if player is None or not getattr(player, "is_ready", False):
            raise ValueError("Spotify is not connected")
        method = {
            "toggle": player.toggle,
            "play": player.resume,
            "pause": player.pause,
            "next": player.next,
            "previous": player.previous,
        }[action]
        async with self._lock:
            try:
                async with asyncio.timeout(15):
                    await method()
            except Exception as e:
                log.warning("spotify %s failed (%s)", action, type(e).__name__)
                raise ValueError("Spotify %s failed" % action) from None
        return self.snapshot()

    async def _fetch_meta(self, player, uri):
        """Some Connect snapshots carry only the track URI; fill title/artist/album from the catalogue once."""
        try:
            async with asyncio.timeout(15):
                details = await player.current_track_details()
            if details and getattr(details, "uri", None) != uri:
                return
            if details and getattr(details, "name", ""):
                artist = ""
                group = getattr(details, "first_artist", None)
                for a in (getattr(group, "items", None) or []) if group else []:
                    profile = getattr(a, "profile", None)
                    if profile and getattr(profile, "name", ""):
                        artist = profile.name
                        break
                album = getattr(getattr(details, "album_of_track", None), "name", "") or ""
                if len(self._meta) >= 20:
                    self._meta.clear()
                self._meta[uri] = {"track": details.name, "artist": artist, "album": album}
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.debug("spotify metadata lookup failed (%s)", type(e).__name__)

    def _request_meta(self, player, state):
        track = getattr(state, "track", None)
        uri = getattr(track, "uri", None)
        if not uri or getattr(track, "name", "") or uri in self._meta or uri in self._meta_tasks:
            return
        task = asyncio.create_task(self._fetch_meta(player, uri))
        self._meta_tasks.add(task)
        task.add_done_callback(self._meta_tasks.discard)

    async def run(self):
        """Supervised background loop; returns quietly when unconfigured or rejected."""
        cookie = _cookie()
        if not cookie:
            log.info("spotify: SPOTIFY_COOKIE not set; card disabled")
            return
        try:
            from spotapi import AsyncClient, LoginExpired, Player
        except Exception as e:
            self._error = "unavailable"
            log.warning("spotify: spotapi unavailable (%s)", type(e).__name__)
            return
        err = None
        try:
            while True:
                try:
                    client = await AsyncClient.from_cookies(cookie)
                except LoginExpired:
                    self._error = "login_expired"
                    log.warning("spotify: SPOTIFY_COOKIE is invalid or expired")
                    return
                except Exception as e:
                    self._error = "connection error"
                    log.warning("spotify: sign-in failed (%s)", type(e).__name__)
                    await asyncio.sleep(60)
                    continue
                player = Player(client, name="Home Automation")

                @player.listen("error")
                async def on_error(error):
                    self._error = "connection error"
                    log.warning("spotify: connection error (%s)", type(error).__name__)

                @player.listen("state_update")
                async def on_state(before, state):
                    self._error = None
                    self._request_meta(player, state)

                self._client, self._player = client, player
                try:
                    await player.start(reconnect=True)
                except asyncio.CancelledError:
                    raise
                except Exception as e:
                    self._error = "connection error"
                    log.warning("spotify: player stopped (%s)", type(e).__name__)
                finally:
                    self._player = None
                    self._client = None
                    try:
                        await player.close()
                    except Exception:
                        pass
                    try:
                        await client.close()
                    except Exception:
                        pass
                if err is None:
                    log.info("spotify: session ended; retrying")
                    err = True
                await asyncio.sleep(60)
        except asyncio.CancelledError:
            self._player = None
            self._client = None
            raise
