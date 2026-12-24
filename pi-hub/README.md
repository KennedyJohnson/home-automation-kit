# Pi hub and dashboard

A Raspberry Pi that runs the house. It talks to your smart plugs, bulbs, thermostat and lock directly on your network (no vendor cloud for the plugs), runs schedules like "lights on 10 minutes before sunset", handles away and home mode, and serves a dashboard you can open on your phone, your PC, a wall frame or the TV.

It's one small Python service (aiohttp). No Home Assistant, no database, no build step for the web pages.

## What it does

- **Devices:** Kasa plugs and bulbs, Tuya / Smart Life plugs (local keys, no cloud), SmartRent lock, thermostat and leak sensors, and an LG webOS TV.
- **Schedules:** sunset or clock time, with offsets. Groups like `evening_lights` so one schedule covers several devices.
- **Presence:** away and home mode from your phone being on the Wi-Fi. See [presence](../presence).
- **API:** `POST /device/<name>/on`, `/group/<name>/off`, `/device/thermostat/set` and so on, behind a bearer token. This is what [phone-shortcuts](../phone-shortcuts) uses.
- **Dashboard** (`/`, `/dashboard`, `/frame`): clock, weather (National Weather Service), hourly and 5-day forecast, your calendars, device tiles, thermostat, lock, leak sensor and Pi health. One HTML file, no CDN, works on old browsers.
- **Home controls page** (`/home`): just the device column, handy as a phone home screen app.
- **TV remote page** (`/remote`): see [lg-tv](../lg-tv).
- **Alerts** through [ntfy.sh](https://ntfy.sh): door left unlocked, a device that stopped answering, lock battery low, the service crashing. Deduped so it doesn't spam you.
- **Optional:** daily nature photo from Unsplash on the dashboard, a Spotify now-playing card with play/pause/skip controls, step counts and reminders from your iPhone, auto-deploy from GitHub, and a dead-man switch that alerts you if the Pi goes quiet.

## What you need

- A Raspberry Pi. I use a **Pi Zero 2 W** (512 MB RAM, 32-bit Raspberry Pi OS). Anything newer works and has more headroom. A wired connection (USB Ethernet adapter on the Zero) is more reliable than Wi-Fi.
- Python 3.11 or newer (Raspberry Pi OS Trixie ships 3.13).
- Devices you want to control. Tested with a **Kasa KP401** outdoor plug, a **Kasa KL125** color bulb, **Tuya / Smart Life** plugs, and **SmartRent**. Anything else needs a driver (see "Adding a device type").
- Optional: an LG webOS TV (tested on an LG C5), a [Tailscale](https://tailscale.com) account for access away from home, an ntfy topic for alerts, an Unsplash API key for the photo.

## Setup

1. **Flash the Pi.** Raspberry Pi Imager, Raspberry Pi OS Lite. Turn on SSH and set your username in the imager. Reserve its IP in your router.

2. **Get the code onto your PC** and make your config:
   ```bash
   git clone https://github.com/<you>/home-automation-kit && cd home-automation-kit/pi-hub
   cp config.example.yaml config.yaml
   ```
   Edit `config.yaml`: your location (for sunset and weather), your devices and their IPs, groups and schedules. The comments in the file explain each part. `config.yaml` is gitignored.

3. **Tuya keys (if you have Tuya plugs).** Tuya devices need a local key. Run `python -m tinytuya wizard` once (it walks you through a free Tuya IoT developer account), then copy the devices it finds into `tuya_devices.json` next to `main.py` on the Pi. That file is gitignored. Put each device's `id` in `config.yaml` as `tuya_id`.

4. **Deploy.** From your PC:
   ```bash
   PI=you@your-pi.local ./deploy.sh
   ```
   It copies the code, makes a virtualenv, installs the pinned packages, runs the smoke test and starts the systemd service. Before the first deploy, edit `User=` and the paths in `home-automation.service` and the two `*-alert.service` files if your Pi user isn't `pi`.

5. **Secrets.** Once, on the Pi:
   ```bash
   ssh -t you@your-pi.local ~/home-automation/setup_secrets.sh
   sudo systemctl restart home-automation
   ```
   It asks for your SmartRent login (skip if you don't have it), an ntfy topic and an optional Spotify cookie, and makes three tokens: the main `API_TOKEN` for your phone and PC, a `FRAME_TOKEN` for the wall frame and a `TV_TOKEN` for the TV launcher. The frame and TV tokens can switch lights and lock the door but can never unlock it.

   Optional lines you can add to `~/home-automation/secrets.env` by hand: `FRAME_ICS_URLS="..."` (private iCal links for the calendar), `UNSPLASH_ACCESS_KEY=...`, `NTFY_HEARTBEAT_TOPIC=...`, `SPOTIFY_COOKIE=sp_dc=...` (the `sp_dc` cookie from a signed-in open.spotify.com browser session; the dashboard then shows a now-playing card).

   The Spotify card uses the unofficial `spotapi` Python library and a Spotify Connect session named "Home Automation". The dashboard controls follow the player's active device.

6. **Open the dashboard** at `http://<pi-ip>:8765/` and paste the API token. It's saved in that browser only.

7. **LG TV (optional).** Turn the TV on, then on the Pi: `cd ~/home-automation && .venv/bin/python lgtv_pair.py <tv-ip>` and press Accept on the TV.

### Away from home

Install Tailscale on the Pi and your phone. Run `sudo tailscale up --accept-dns=false` on the Pi (so Pi-hole keeps doing DNS, if you use it). For the dashboard over HTTPS: `sudo tailscale serve --bg --https=8443 8765`, then put that address in `api.tailscale_url` in `config.yaml`.

Unlocking the door is only accepted over Tailscale or from the Pi itself, never over plain home Wi-Fi.

### Photos on the dashboard

`tools/frame_photos.py` resizes photos on your PC and copies them to the Pi: `HOME_PI=you@your-pi.local python tools/frame_photos.py ~/Pictures/some-folder`. Needs Pillow. Or set `UNSPLASH_ACCESS_KEY` and it shows one nature photo a day instead.

### Auto-deploy and dead-man switch (optional)

- `autodeploy.sh` + `autodeploy.timer`: the Pi checks your fork on GitHub every 5 minutes and deploys `pi-hub/` when it changes (smoke test first, ntfy alert if it fails). Needs a read-only deploy key and a clone at `~/home-automation-src`. Paths are at the top of the script.
- `github-actions/deadman.yml`: copy it into `.github/workflows/` in your fork. The Pi posts a heartbeat every 10 minutes and this alerts you when it stops for 45 minutes. Needs `NTFY_TOPIC` and `NTFY_HEARTBEAT_TOPIC` as repo secrets.

## Service supervision

`home-automation.service` is already built to survive a bad day:

- `Restart=always` and `RestartSec=10` bring the hub back after a crash; `WantedBy=multi-user.target` starts it at boot.
- `StartLimitIntervalSec=600` + `StartLimitBurst=5` stop a crash loop after five starts in ten minutes instead of hammering the Pi.
- `OnFailure=home-automation-alert.service` sends an ntfy alert when the service gives up. After fixing the cause, clear the counter and start it again:
  ```bash
  sudo systemctl reset-failed home-automation
  sudo systemctl start home-automation
  ```
- `GET /health` answers `{"ok": true}` with no token, so a monitor can tell "process up" from "process listening and serving". Point a cron, a systemd timer, Tailscale, or your router's uptime check at `http://127.0.0.1:8765/health` on the Pi; keep it on the LAN or Tailscale, not the public internet.
- `GET /status` (token) reports per-device state — the same data behind the dashboard's Pi health row — and is the quickest way to see one dead plug among working ones.

## When a vendor API changes or a token expires

- **Check the log first:** `journalctl -u home-automation -n 100` plus the ntfy "device stopped answering" alert name the driver and the exception.
- **Tuya:** a re-pair or app reset rotates the local key. Re-run `python -m tinytuya wizard` and copy the fresh ids/keys into `tuya_devices.json`, then restart.
- **Kasa:** a firmware update can change the LAN protocol. Run `.venv/bin/python -m kasa discover`, then bump `python-kasa` in `requirements.txt` (and the lock) if the devices answer but calls fail; run `test_smoke.py` before redeploying.
- **SmartRent:** an expired session or a password/TFA change means re-running `setup_secrets.sh` (it rewrites `secrets.env` and the encrypted credential). The hub re-logs in on its own; a changed vendor endpoint needs a newer `smartrent-py`.
- **LG TV:** pairing lives on the Pi (`~/lgtv/`), and the TV forgets clients after an update or a reset. Re-pair with `.venv/bin/python lgtv_pair.py <tv-ip>`; if the TV's IP moved, update `tv.host` in `config.yaml`.
- **API/frame/TV tokens:** rotate with `openssl rand -hex 24`, put the new values in `secrets.env`, restart, then update the phone shortcuts, frame and TV app. The frame and TV tokens still cannot unlock the door.

## Testing

```bash
pip install -r requirements.lock.txt
python test_smoke.py      # starts the real app with every device offline and checks the endpoints and token rules
python test_presence.py   # away/home transitions never overlap
```
They use `config.yaml` if it exists, else `config.example.yaml`. The same tests run in GitHub Actions on every push.

## Adding a device type

Drivers are in `homeauto/drivers.py`. Each one is a small class based on `Device` with `status()`, `on()` and `off()` (and `set()` for things like a dimmable bulb or a thermostat). Add your class, add its type name in `build_devices()` at the bottom of that file, and the API, dashboard and schedules pick it up.

## Using Claude Code

- "Read pi-hub and explain how a schedule turns into a device call."
- "Help me fill in config.yaml. Here are my devices from the Kasa app: ..."
- "Add a driver for my Govee lights using their LAN API, with a test, following the Kasa driver."
- "I don't have SmartRent or a TV. Strip those out of my config and run the smoke test."
- "My Pi user is `alex`. Update the systemd units and deploy.sh for that."
- "Walk me through setting up Tailscale serve for the dashboard."
