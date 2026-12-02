"""Device drivers. Every device exposes async on/off/status; locks and thermostats add more."""

import asyncio
import functools
import json
import logging
import os
import ssl
import time

import aiohttp
import certifi

log = logging.getLogger(__name__)


class Device:
    kind = "device"

    def __init__(self, name, cfg):
        self.name, self.cfg = name, cfg

    async def status(self):
        raise NotImplementedError

    async def on(self):
        raise NotImplementedError("%s cannot turn on" % self.name)

    async def off(self):
        raise NotImplementedError("%s cannot turn off" % self.name)


class KasaDevice(Device):
    kind = "kasa"

    _lock = None

    async def _run(self, fn):
        if self._lock is None:
            self._lock = asyncio.Lock()
        async with self._lock:  # the KP401 fails on parallel connections
            async with asyncio.timeout(90):
                return await self._run_locked(fn)

    OFFLINE_RECHECK = 300  # seconds between status polls of a device that is unreachable (switched off at the wall)

    async def _run_locked(self, fn):
        """Connect, update, run fn(dev). Retries: the KP401 intermittently fails the first handshake, so single
        failed attempts are normal and only logged at debug. Going offline and coming back are logged once each."""
        from kasa import Discover

        last = None
        for attempt in range(3):
            d = None
            try:
                d = await Discover.discover_single(
                    self.cfg["host"], discovery_timeout=5
                )
                await d.update()
                r = await fn(d)
                if getattr(self, "_offline_since", None):
                    log.info("kasa %s back online", self.name)
                self._offline_since, self._fails = None, 0
                return r
            except Exception as e:
                last = e
                log.debug("kasa %s attempt %d failed: %s", self.name, attempt + 1, e)
                # Counted across calls: the dashboard poll's 8 s cap cuts a call short after one or two attempts.
                self._fails = getattr(self, "_fails", 0) + 1
                self._last_fail = time.time()
                if self._fails >= 3 and not getattr(self, "_offline_since", None):
                    log.warning("kasa %s unreachable (%s); off at the switch or unplugged?", self.name, e)
                    self._offline_since = time.time()
                if attempt < 2:
                    await asyncio.sleep(1)
            finally:
                if d is not None:
                    try:
                        await d.disconnect()
                    except Exception:
                        pass
        if await self._rediscover():
            return await self._run_locked(fn)
        raise last

    async def _rediscover(self):
        """Broadcast discovery, match by MAC (at most every 10 min). True if the IP changed."""
        mac = (self.cfg.get("mac") or "").lower()
        if not mac or time.time() - getattr(self, "_last_scan", 0) < 600:
            return False
        self._last_scan = time.time()
        from kasa import Discover

        try:
            found = await Discover.discover(discovery_timeout=5)
        except Exception:
            return False
        for ip, d in found.items():
            if (getattr(d, "mac", "") or "").lower().replace(
                "-", ":"
            ) == mac and ip != self.cfg["host"]:
                log.warning(
                    "kasa %s found at %s; was %s. Reserve this IP in the router.",
                    self.name,
                    ip,
                    self.cfg["host"],
                )
                self.cfg["host"] = ip
                return True
        return False

    async def status(self):
        async def f(d):
            out = {"on": d.is_on, "alias": d.alias, "model": d.model}
            light = d.modules.get("Light")
            has = getattr(light, "has_feature", lambda _: False)
            if light is not None and has("brightness"):
                out["brightness"] = light.brightness
            if light is not None and has("hsv"):
                hsv = light.hsv
                out["hue"], out["saturation"] = int(hsv.hue), int(hsv.saturation)
            if light is not None and has("color_temp"):
                out["color_temp"] = (
                    light.color_temp
                )  # Kelvin; 0 while the bulb is in color mode
                try:
                    out["temp_min"], out["temp_max"] = light.valid_temperature_range
                except Exception:
                    pass
            return out

        # Known offline: answer at once and only re-check every few minutes (on/off commands always try).
        if getattr(self, "_offline_since", None) and time.time() - getattr(self, "_last_fail", 0) < self.OFFLINE_RECHECK:
            raise ConnectionError("%s offline" % self.name)
        return await self._run(f)

    async def set(self, brightness=None, hue=None, saturation=None, color_temp=None):
        """Dim a bulb (brightness 1-100) and/or set its color (hue 0-360 + saturation 0-100) or
        white temperature (Kelvin). Turns it on if it is off."""
        if (
            brightness is None
            and hue is None
            and saturation is None
            and color_temp is None
        ):
            raise ValueError("nothing to set")
        if brightness is not None and not 1 <= int(brightness) <= 100:
            raise ValueError("brightness must be 1-100")
        if hue is not None and not 0 <= int(hue) <= 360:
            raise ValueError("hue must be 0-360")
        if saturation is not None and not 0 <= int(saturation) <= 100:
            raise ValueError("saturation must be 0-100")
        if color_temp is not None and not 1500 <= int(color_temp) <= 9000:
            raise ValueError("color_temp must be 1500-9000 K")

        async def f(d):
            light = d.modules.get("Light")
            if light is None:
                raise ValueError("%s is not dimmable" % self.name)
            b = int(brightness) if brightness is not None else None
            if color_temp is not None:
                ct = light.get_feature("color_temp")
                lo, hi = ct.minimum_value, ct.maximum_value
                await light.set_color_temp(
                    min(hi, max(lo, int(color_temp))), brightness=b
                )
            elif hue is not None or saturation is not None:
                cur = light.hsv
                await light.set_hsv(
                    int(hue) if hue is not None else int(cur.hue),
                    int(saturation) if saturation is not None else int(cur.saturation),
                    value=b,
                )
            else:
                await light.set_brightness(b)
            if not d.is_on:
                await d.turn_on()

        await self._run(f)

    async def on(self):
        async def f(d):
            await d.turn_on()

        await self._run(f)

    async def off(self):
        async def f(d):
            await d.turn_off()

        await self._run(f)


class TuyaDevice(Device):
    """Local LAN control via tinytuya. Keys come from tuya_devices.json (gitignored).
    If the plug stops answering (new IP after a router change, firmware switched protocol version),
    it is found again by its device id with a LAN scan."""

    kind = "tuya"
    _version = None
    _last_scan = 0.0

    def _dev(self):
        import tinytuya

        path = os.path.join(
            os.path.dirname(os.path.dirname(__file__)), "tuya_devices.json"
        )
        keys = {d["id"]: d for d in json.load(open(path))}
        k = keys[self.cfg["tuya_id"]]
        d = tinytuya.OutletDevice(k["id"], self.cfg["host"], k["key"])
        d.set_version(float(self._version or k.get("version") or 3.4))
        d.set_socketTimeout(5)
        return d

    async def _rediscover(self):
        """Scan the LAN for this device id (at most every 10 min). True if its IP/version changed."""
        if time.time() - self._last_scan < 600:
            return False
        self._last_scan = time.time()
        import tinytuya

        found = await asyncio.to_thread(lambda: tinytuya.deviceScan(False, 6))
        for ip, v in found.items():
            if v.get("gwId") == self.cfg["tuya_id"]:
                ver = v.get("version")
                changed = ip != self.cfg["host"] or (
                    ver and str(ver) != str(self._version or "")
                )
                if changed:
                    log.warning(
                        "tuya %s found at %s (protocol %s); was %s. Reserve this IP in the router.",
                        self.name,
                        ip,
                        ver,
                        self.cfg["host"],
                    )
                    self.cfg["host"], self._version = ip, ver
                return changed
        return False

    async def _try(self, fn):
        import tinytuya

        try:
            return await asyncio.to_thread(lambda: fn(self._dev()))
        except tinytuya.DecodeError as e:  # tinytuya >= 1.20 raises on bad frames instead of returning an Error dict
            return {"Error": str(e)}

    async def _call(self, fn):
        r = await self._try(fn)
        if isinstance(r, dict) and "Error" in r:
            if await self._rediscover():
                r = await self._try(fn)
            if isinstance(r, dict) and "Error" in r:
                raise RuntimeError("tuya %s: %s" % (self.name, r["Error"]))
        return r

    async def status(self):
        s = await self._call(lambda d: d.status())
        if "dps" not in s:
            raise RuntimeError("tuya %s: no state" % self.name)
        return {"on": bool(s["dps"].get("1"))}

    async def _set(self, on):
        await self._call(lambda d: d.set_status(on, 1))

    async def on(self):
        await self._set(True)

    async def off(self):
        await self._set(False)


def smartrent_password():
    """Encrypted systemd credential first (see home-automation.service), env var as fallback."""
    d = os.environ.get("CREDENTIALS_DIRECTORY")
    if d and os.path.exists(os.path.join(d, "smartrent_password")):
        return open(os.path.join(d, "smartrent_password")).read().strip()
    return os.environ["SMARTRENT_PASSWORD"]


class SmartRentHub:
    """One shared SmartRent login with timeouts. Re-logs in once if a call fails."""

    LOGIN_TIMEOUT = 30
    CALL_TIMEOUT = 20

    def __init__(self):
        self._api = None
        self._session = None
        self._lock = asyncio.Lock()
        self.last_ok = None  # time.time() of the last successful call

    RETIRE_AFTER = 60  # seconds an old session stays open after a re-login, so calls still using it can finish

    async def _close(self):
        s, self._api, self._session = self._session, None, None
        if s:
            try:
                await s.close()
            except Exception:
                pass

    def _retire(self):
        """Drop the current login but close its session later. Closing it at once breaks other calls that are
        mid-request on it ("Connector is closed"), and their re-logins then break this one."""
        s, self._api, self._session = self._session, None, None
        if s:
            async def later():
                await asyncio.sleep(self.RETIRE_AFTER)
                try:
                    await s.close()
                except Exception:
                    pass
            self._retiring = getattr(self, "_retiring", set())
            t = asyncio.ensure_future(later())
            self._retiring.add(t)
            t.add_done_callback(self._retiring.discard)

    async def api(self, fresh=False, failed=None):
        """The shared login. fresh=True logs in again, unless `failed` is given and another call already replaced
        that login, in which case the new one is reused (no chain of re-logins knocking each other out)."""
        async with self._lock:
            if fresh and (failed is None or self._api is failed):
                self._retire()
            if self._api is None:
                import websockets
                from smartrent import async_login

                ctx = ssl.create_default_context(cafile=certifi.where())
                if not getattr(websockets.connect, "_ha_patched", False):
                    patched = functools.partial(websockets.connect, ssl=ctx)
                    patched._ha_patched = True
                    websockets.connect = patched
                self._session = aiohttp.ClientSession(
                    # default DNS cache is 10 s: every status poll re-resolved control.smartrent.com
                    connector=aiohttp.TCPConnector(ssl=ctx, ttl_dns_cache=300)
                )
                try:
                    async with asyncio.timeout(self.LOGIN_TIMEOUT):
                        self._api = await async_login(
                            os.environ["SMARTRENT_EMAIL"],
                            smartrent_password(),
                            aiohttp_session=self._session,
                            tfa_token=os.environ.get("SMARTRENT_TFA") or None,
                        )
                except BaseException:
                    await self._close()
                    raise
            return self._api

    async def call(self, fn, fresh=False):
        """fn(api) -> awaitable. Retry once with a fresh login (not for config errors)."""
        api = None
        try:
            async with asyncio.timeout(self.LOGIN_TIMEOUT + self.CALL_TIMEOUT):
                api = await self.api(fresh=fresh)
                r = await fn(api)
        except LookupError:
            raise
        except Exception as e:
            log.warning(
                "SmartRent call failed (%s: %s); retrying with a new login", type(e).__name__, e
            )
            async with asyncio.timeout(self.LOGIN_TIMEOUT + self.CALL_TIMEOUT):
                r = await fn(await self.api(fresh=True, failed=api))
        self.last_ok = time.time()
        return r


def _pick(devs, name):
    if name:
        for d in devs:
            if name.lower() in (d.get_name() or "").lower():
                return d
        raise LookupError("no SmartRent device matching %r" % name)
    if len(devs) != 1:
        raise LookupError("set smartrent_name; found %s" % [d.get_name() for d in devs])
    return devs[0]


class SmartRentLock(Device):
    kind = "lock"

    def __init__(self, name, cfg, hub):
        super().__init__(name, cfg)
        self.hub = hub

    async def status(self, fresh=False):
        async def f(api):
            d = _pick(api.get_locks(), self.cfg.get("smartrent_name"))
            await (
                d._async_fetch_state()
            )  # device values are only loaded at login; re-read them
            return {
                "locked": d.get_locked(),
                "online": d.get_online(),
                "battery": d.get_battery_level(),
                "alias": d.get_name(),
            }

        return await self.hub.call(f, fresh=fresh)

    async def _set(self, locked):
        async def f(api):
            await _pick(
                api.get_locks(), self.cfg.get("smartrent_name")
            ).async_set_locked(locked)

        await self.hub.call(f)

    async def lock(self):
        await self._set(True)

    async def unlock(self):
        await self._set(False)


class SmartRentLeakSensor(Device):
    """All leak sensors on the account, reported as one: leak is True if any of them is wet."""

    kind = "leak"

    def __init__(self, name, cfg, hub):
        super().__init__(name, cfg)
        self.hub = hub
        self._fetched = time.time()  # values are loaded at login

    REFRESH = 6 * 3600  # rarely: the SmartRent app sends its own leak alerts

    async def status(self, fresh=False):
        async def f(api):
            s = api.get_leak_sensors()
            if not s:
                raise LookupError("no SmartRent leak sensors found")
            if time.time() - self._fetched > self.REFRESH:
                for x in s:
                    await x._async_fetch_state()
                self._fetched = time.time()
            return {
                "leak": any(x.get_active() for x in s),
                "online": all(x.get_online() is not False for x in s),
                "count": len(s),
            }

        return await self.hub.call(f, fresh=fresh)


class SmartRentThermostat(Device):
    kind = "thermostat"

    def __init__(self, name, cfg, hub):
        super().__init__(name, cfg)
        self.hub = hub

    async def status(self, fresh=False):
        async def f(api):
            t = _pick(api.get_thermostats(), self.cfg.get("smartrent_name"))
            await (
                t._async_fetch_state()
            )  # device values are only loaded at login; re-read them
            return {
                "temp": t.get_current_temp(),
                "mode": t.get_mode(),
                "heat": t.get_heating_setpoint(),
                "cool": t.get_cooling_setpoint(),
                "alias": t.get_name(),
                "humidity": t.get_current_humidity(),
                "fan": t.get_fan_mode(),
                "state": t.get_operating_state(),
            }

        return await self.hub.call(f, fresh=fresh)

    async def set(self, heat=None, cool=None, mode=None):
        for v in (heat, cool):
            if v is not None and not 60 <= int(v) <= 80:
                raise ValueError("setpoint %s outside 60-80" % v)
        if heat is not None and cool is not None and int(heat) >= int(cool):
            raise ValueError("heat setpoint must be below cool")
        if mode is not None and mode not in ("aux_heat", "heat", "cool", "auto", "off"):
            raise ValueError("bad mode %r" % mode)

        async def f(api):
            t = _pick(api.get_thermostats(), self.cfg.get("smartrent_name"))
            if mode is not None:
                await t.async_set_mode(mode)
            if heat is not None:
                await t.async_set_heating_setpoint(int(heat))
            if cool is not None:
                await t.async_set_cooling_setpoint(int(cool))

        await self.hub.call(f)


def build_devices(cfg):
    hub, out = SmartRentHub(), {}
    for name, d in cfg["devices"].items():
        t = d["type"]
        if t == "kasa":
            out[name] = KasaDevice(name, d)
        elif t == "tuya":
            out[name] = TuyaDevice(name, d)
        elif t == "smartrent_lock":
            out[name] = SmartRentLock(name, d, hub)
        elif t == "smartrent_thermostat":
            out[name] = SmartRentThermostat(name, d, hub)
        elif t == "smartrent_leak":
            out[name] = SmartRentLeakSensor(name, d, hub)
        else:
            raise ValueError("unknown device type %r for %s" % (t, name))
    return out
