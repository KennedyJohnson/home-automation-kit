"""LG webOS TV remote (for /remote on the phone and PC). Paired once with lgtv_pair.py; the key lives in
~/lgtv/ssap_key, outside the deploy folder. Connects on demand: a TV that is off is a normal state, not an error."""
import asyncio
import logging
import os
import re
import socket

from aiowebostv import WebOsClient
from aiowebostv.buttons import BUTTONS
from aiowebostv.exceptions import WebOsTvServiceNotFoundError

log = logging.getLogger(__name__)
KEY_FILE = os.path.expanduser("~/lgtv/ssap_key")
CONNECT_TIMEOUT = 4


class LgTv:
    def __init__(self, cfg):
        self.host, self.mac = cfg["host"], cfg.get("mac", "")
        self.hide_apps = set(cfg.get("hide_apps") or [])
        self.client = None
        self.lock = asyncio.Lock()

    async def _connect(self):
        """The connected client, or None when the TV is off/unreachable."""
        async with self.lock:
            if self.client and self.client.is_connected():
                return self.client
            try:
                key = open(KEY_FILE).read().strip()
            except FileNotFoundError:
                raise ValueError("TV not paired: run lgtv_pair.py on the Pi")
            c = WebOsClient(self.host, key, connect_timeout=CONNECT_TIMEOUT)
            try:
                await asyncio.wait_for(c.connect(), CONNECT_TIMEOUT + 1)
            except Exception as e:
                log.info("tv not reachable (%s)", type(e).__name__)
                try:
                    await c.disconnect()
                except Exception:
                    pass
                return None
            self.client = c
            return c

    async def state(self):
        c = await self._connect()
        if not c or not c.tv_state.is_on:
            return {"on": False}
        s = c.tv_state
        apps = [{"id": a["id"], "title": a.get("title", a["id"])} for a in s.apps.values()
                if not a["id"].startswith(("com.webos.", "com.palmdts.")) and not a.get("systemApp")
                and a["id"] not in self.hide_apps]
        apps.sort(key=lambda a: (a["id"] != "works.partridge.webos-launcher", a["title"].lower()))
        inputs = [{"id": "com.webos.app.livetv", "label": "Live TV"}] + \
                 [{"id": i["appId"], "label": i["label"]} for i in s.inputs.values()]
        return {"on": True, "app": s.current_app_id, "volume": s.volume, "muted": s.muted,
                "sound": s.sound_output, "apps": apps, "inputs": inputs}

    async def action(self, action, body):
        if action == "power_on":
            self.wake()
            c = await self._connect()  # already on but screen off (standby+): turn the screen back on
            if c and not c.tv_state.is_on:
                try:
                    await c.power_on()
                except WebOsTvServiceNotFoundError:  # standby without the turnOn service: Wake-on-LAN does it
                    log.info("tv power_on not offered in standby; relying on Wake-on-LAN")
            return
        c = await self._connect()
        if not c:
            raise ValueError("TV is off")
        if action == "power_off":
            await c.power_off()
        elif action in ("volume_up", "volume_down"):
            await (c.volume_up() if action == "volume_up" else c.volume_down())
        elif action == "volume":
            level = int(body.get("level", -1))
            if not 0 <= level <= 100:
                raise ValueError("level must be 0-100")
            await c.set_volume(level)
        elif action == "mute":
            await c.set_mute(bool(body.get("on")))
        elif action == "launch":
            app = str(body.get("id", ""))
            if not re.fullmatch(r"[\w.-]+", app):
                raise ValueError("bad app id")
            await c.launch_app(app)
        elif action == "button":
            name = str(body.get("name", "")).upper()
            if name not in BUTTONS:
                raise ValueError("unknown button %s" % name)
            await c.button(name)
        else:
            raise ValueError("unknown TV action %s" % action)

    async def off(self):
        """Turn the TV off if it is on; off or unreachable already counts as done (leaving home)."""
        c = await self._connect()
        if c and c.tv_state.is_on:
            await c.power_off()

    def wake(self):
        """Wake-on-LAN (the TV's "Turn on via Wi-Fi" setting must be on)."""
        mac = bytes.fromhex(self.mac.replace(":", ""))
        if len(mac) != 6:
            raise ValueError("tv.mac missing in config.yaml")
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            for _ in range(3):
                s.sendto(b"\xff" * 6 + mac * 16, ("255.255.255.255", 9))
