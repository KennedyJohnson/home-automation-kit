import asyncio
import logging
import os
import subprocess
import sys

import yaml
from aiohttp import web

from homeauto.api import make_app
from homeauto.engine import Engine

HERE = os.path.dirname(os.path.abspath(__file__))


async def wait_for_clock(max_s=120):
    """The Pi has no battery clock: wait for NTP so sunset/23:00 schedules are computed on real time."""
    for _ in range(max_s // 5):
        try:
            out = subprocess.run(["timedatectl", "show", "-p", "NTPSynchronized", "--value"],
                                 capture_output=True, text=True, timeout=5).stdout.strip()
        except Exception:
            return
        if out == "yes":
            return
        await asyncio.sleep(5)
    logging.warning("clock not NTP-synchronized after %ss; continuing anyway", max_s)


async def run():
    cfg = yaml.safe_load(open(os.path.join(HERE, "config.yaml")))
    eng = Engine(cfg)  # validates config; a bad config fails the unit so systemd OnFailure alerts
    await wait_for_clock()
    await eng.catch_up()
    runner = web.AppRunner(make_app(eng))  # before start_background: make_app attaches eng.frame
    tasks = eng.start_background()
    await runner.setup()
    await web.TCPSite(runner, cfg["api"]["host"], cfg["api"]["port"]).start()
    logging.info("api on %s:%s, presence=%s", cfg["api"]["host"], cfg["api"]["port"], eng.presence)
    await asyncio.gather(*tasks)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", stream=sys.stdout)
    # SmartRent warns on every routine token refresh (~15 min): hide that.
    logging.getLogger("smartrent.utils").addFilter(lambda r: "InvalidAuth detected" not in r.getMessage())
    # Cut log noise to spare the SD card: log only failed requests (4xx/5xx) and SmartRent warnings.
    logging.getLogger("aiohttp.access").addFilter(lambda r: int(getattr(r, "response_status", 0) or 0) >= 400)
    logging.getLogger("smartrent").setLevel(logging.WARNING)
    asyncio.run(run())
