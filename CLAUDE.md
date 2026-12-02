# Notes for Claude Code

This repo is a set of independent home automation pieces that people set up on their own hardware. Usually the person you're helping is adapting one piece to their own devices.

## How the pieces fit

- `pi-hub/` is the center: a Python (aiohttp) service on a Raspberry Pi. Config in `pi-hub/config.yaml` (copied from `config.example.yaml`, gitignored), secrets in `secrets.env` on the Pi (made by `setup_secrets.sh`, never in git).
- `presence/` is documentation for code that lives in `pi-hub/homeauto/engine.py`.
- `wall-frame-kiosk/`, `phone-shortcuts/`, `lg-tv/` (remote page and home row) and `desktop-app/` are clients of the Pi hub's API.
- `phone-link/` runs on the same Pi (Bluetooth to an iPhone). `desktop-app/` is its PC side.
- `desktop-tweaks/` and `privacy/` are mostly standalone.

## When helping someone set this up

- Start by asking what hardware they have and which piece they want. Map their devices to the closest tested ones in the README, and say plainly when something will need new code.
- Ask before any step that needs their password, a sign-in, `sudo` on their machine, or that changes their router.
- Never write tokens, passwords, Tuya local keys, Wi-Fi passwords, or personal calendar links into tracked files. They go in `secrets.env` or other gitignored files.
- Use their real IPs, MACs and usernames only in gitignored files (`config.yaml`, `home.local.ts`, `tv.env`, systemd units they install locally). Keep placeholders in tracked files.
- After changing `pi-hub/`, run `python pi-hub/test_smoke.py` and `python pi-hub/test_presence.py`.
- The dashboard page (`pi-hub/homeauto/frame.html`) must stay ES5 with no CDN: it runs on an Android 7 WebView.
- On a Pi Zero 2 W, never run a C/C++ build by hand. Use `phone-link/build.sh`, which guards memory.
