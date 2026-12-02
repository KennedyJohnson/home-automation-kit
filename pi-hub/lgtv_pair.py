"""Pair the Pi with the LG TV once (run ON THE PI while someone is at the TV: a prompt appears, press Accept).
Saves the client key to ~/lgtv/ssap_key (mode 600, outside the deploy folder). Re-run if the TV forgets the Pi."""
import asyncio
import os
import sys

from aiowebostv import WebOsClient

KEY = os.path.expanduser("~/lgtv/ssap_key")


async def main(host):
    key = open(KEY).read().strip() if os.path.exists(KEY) else None
    c = WebOsClient(host, key, connect_timeout=60)
    await c.connect()
    try:
        os.makedirs(os.path.dirname(KEY), exist_ok=True)
        if c.client_key != key:
            fd = os.open(KEY, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as f:
                f.write(c.client_key)
            print("paired, key saved to", KEY)
        else:
            print("already paired")
        s = c.tv_state
        print("on", s.is_on, "app", s.current_app_id, "volume", s.volume, "muted", s.muted, "sound", s.sound_output)
        print("inputs", [(i["id"], i["label"]) for i in s.inputs.values()])
    finally:
        await c.disconnect()


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else input("TV IP address: ").strip()))
