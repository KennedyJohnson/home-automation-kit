# home-automation-kit

Public set of home automation pieces people adapt to their own hardware. Ken's real config lives in the private `home-automation` repo and never comes here.

- Stack: Python 3.13 + aiohttp on the Pi (`pi-hub/`), shell + systemd units, ES5 dashboard page, TypeScript/Vite LG TV app (`lg-tv/launcher/`).

## Commands
```bash
cd ~/Documents/Github/home-automation-kit
python3 -m venv .venv && .venv/bin/pip install -r pi-hub/requirements.lock.txt   # only if .venv is missing; never system Python
.venv/bin/python pi-hub/test_smoke.py && .venv/bin/python pi-hub/test_presence.py   # CI runs these; each prints "... OK"
.venv/bin/python phone-link/test_infer_groups.py; .venv/bin/python phone-link/test_sync_read.py; .venv/bin/python desktop-app/linux/test_phone_tray.py; python3 desktop-app/phone-trackpad/test_mouse.py
bash scripts/check.sh   # all Python tests; CI runs this
node lg-tv/pc-remote/test/ui.test.cjs   # headless TV app UI test; finds a global playwright
cd lg-tv/launcher && npm ci && npm run build       # tsc --noEmit + vite
```
- `phone-link/test_phoneinfo.py` needs `dbus` (Pi only). `npm run deploy` installs on a real TV: ask first.
- Dashboard visual check: `mobile-check pi-hub/homeauto/frame.html`.

## How the pieces fit
- `pi-hub/` is the center. Config `pi-hub/config.yaml` (from `config.example.yaml`, gitignored); secrets in `secrets.env` on the Pi (made by `setup_secrets.sh`).
- `presence/` documents code in `pi-hub/homeauto/engine.py`.
- `wall-frame-kiosk/`, `phone-shortcuts/`, `lg-tv/`, `desktop-app/` are clients of the hub API. `phone-link/` runs on the same Pi; `desktop-app/` is its PC side. `privacy/` is standalone.

## Rules
- Public repo: no real IPs, MACs, usernames, tokens, Tuya keys, Wi-Fi passwords or calendar links in tracked files. Placeholders only; real values go in gitignored `secrets.env`, `config.yaml`, `tv.env`, `*.local.ts`. Never open or print those.
- Helping someone: ask what hardware they have and which piece; say plainly when something needs new code. Ask before anything needing their password, a sign-in, `sudo`, or router changes.
- `pi-hub/homeauto/frame.html` stays ES5, no CDN (Android 7 WebView).
- On a Pi Zero 2 W never run a C/C++ build by hand; use `phone-link/build.sh` (memory guard).

Done when: `bash scripts/check.sh` passes (plus `node lg-tv/pc-remote/test/ui.test.cjs` when touching that app), `git diff` has no real IPs/MACs/tokens/names, and the changed piece's README still matches its setup steps.
