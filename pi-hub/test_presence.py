"""Presence transitions never interleave: the phone coming back while away actions are still
running must wait for them, then run the home actions. Run: python test_presence.py"""
import asyncio
import os
import tempfile

import yaml

os.environ.update(API_TOKEN="t", FRAME_TOKEN="f", TV_TOKEN="v", NTFY_TOPIC="", NTFY_HEARTBEAT_TOPIC="")
from homeauto import engine as engine_mod  # noqa: E402


async def main():
    engine_mod.STATE = os.path.join(tempfile.mkdtemp(), "state.json")  # never touch the real state file
    cfg = yaml.safe_load(open(next(p for p in (os.path.join(os.path.dirname(os.path.abspath(__file__)), n) for n in ("config.yaml", "config.example.yaml")) if os.path.exists(p))))
    eng = engine_mod.Engine(cfg)
    log = []

    async def slow_away():
        eng.presence = "away"
        log.append("away start")
        await asyncio.sleep(0.1)  # lock verify, thermostat setback, ...
        log.append("away end")

    async def come_home():
        eng.presence = "home"
        log.append("home")

    eng._go_away, eng._come_home = slow_away, come_home
    eng.presence = "home"
    leaving = asyncio.create_task(eng._transition("away"))
    await asyncio.sleep(0.01)  # away actions are mid-flight; presence already reads "away"
    assert eng.presence == "away"
    await eng._transition("home")  # what presence_loop / learn_phone / the API do on return
    await leaving
    assert log == ["away start", "away end", "home"], log
    assert eng.presence == "home"
    assert await eng._transition("home") is False, "already home: no-op"

    # API 'away' then return before the delay: the pending away is dropped, nothing runs
    log.clear()
    cfg["presence"]["away_delay_minutes"] = 0.002  # 0.12 s
    await eng.presence_set("away")
    assert eng.presence_phase() == "leaving"
    await eng.presence_set("home")
    assert eng.presence_phase() == "home"
    await asyncio.sleep(0.2)
    assert log == [] and eng.presence == "home", log
    print("presence test OK")


asyncio.run(main())
