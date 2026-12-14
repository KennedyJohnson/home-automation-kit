# home-automation-kit

A generalized copy of my own home setup: lights, plugs, thermostat, lock, TV, phone and PC working together around a small Raspberry Pi, with no cloud account or subscription. Everything runs on your own network, and each folder is a piece you can set up on its own.

Demo (dashboard, phone, TV and PC app, all with demo data):

https://github.com/user-attachments/assets/0eea2352-f549-412e-aa2e-8eaeaa97480e

| Folder | What it does | Needs the Pi hub? |
|---|---|---|
| [pi-hub](pi-hub) | A Pi that runs your lights, plugs, thermostat and lock, with schedules, a web dashboard and an API | This is the hub |
| [wall-frame-kiosk](wall-frame-kiosk) | Turns an old Skylight photo frame into a wall display for the dashboard | Yes |
| [phone-shortcuts](phone-shortcuts) | Siri and iPhone Shortcuts to control everything, plus a home screen dashboard | Yes |
| [presence](presence) | Automatic away and home mode based on whether your phone is on the Wi-Fi | Yes |
| [lg-tv](lg-tv) | A custom home screen for LG webOS TVs, a TV remote page for your phone, and Magic Remote pointer control for a PC over HDMI | The launcher and PC app work alone, the remote needs the hub |
| [phone-link](phone-link) | iPhone texts, notifications, calls and music on a Linux or Windows PC, through the Pi over Bluetooth | Runs on the same Pi |
| [desktop-app](desktop-app) | The tray app for the PC side of phone-link, plus a phone trackpad for the PC pointer | Yes |
| [privacy](privacy) | Pi-hole for network-wide ad and tracker blocking, and a local LLM so private stuff stays on your machine | No |

## Tested hardware

Other hardware will probably work; these are known to.

| Piece | Hardware |
|---|---|
| Hub | Raspberry Pi Zero 2 W (32-bit Raspberry Pi OS, wired through a USB Ethernet adapter) |
| Lights and plugs | TP-Link Kasa KP401 outdoor plug, Kasa KL125 color bulb, Tuya / Smart Life plugs |
| Lock, thermostat, leak sensor | SmartRent (the system a lot of apartments use) |
| Wall display | Skylight Frame (10", Android 7.1) |
| TV | LG C5 OLED (webOS 10) |
| Phone | iPhone (iOS Shortcuts, Bluetooth for phone-link) |
| PC | Desktop with an RTX 3070 (8 GB), dual booting Kubuntu (KDE Plasma 6, Wayland) and Windows 11 |

## Setting it up

The easiest way is an AI coding agent (OpenCode, Claude Code, Codex, Cursor...): clone the repo, open the agent in it, and tell it what you have, e.g. "I have a Raspberry Pi 4, two Kasa plugs and a Govee strip. Walk me through pi-hub and tell me what I'd need to change." The [AGENTS.md](AGENTS.md) tells it how the pieces fit and to ask before anything that needs your password. Each folder's README has setup steps and more prompts.

- Give the Pi, the TV, the frame and every smart plug a reserved IP in your router.
- Nothing needs a port forward. For access away from home, use [Tailscale](https://tailscale.com).
- Secrets live in `secrets.env` on the Pi (gitignored), never in the repo.

## Built with

- [Python 3](https://www.python.org/) and [aiohttp](https://docs.aiohttp.org/en/stable/) for the hub and its API.
- [python-kasa](https://github.com/python-kasa/python-kasa) for Kasa lights and plugs, [tinytuya](https://github.com/jasonacox/tinytuya) for Tuya devices, [smartrent-py](https://pypi.org/project/smartrent-py/) for SmartRent, and [astral](https://github.com/sffjunkie/astral) for sunrise/sunset schedules.
- [aiowebostv](https://github.com/home-assistant-libs/aiowebostv) and the [webOS TV SDK](https://webostv.developer.lge.com/) for the LG launcher, which is built with [Preact](https://preactjs.com/) and [Vite](https://vitejs.dev/).
- Android kiosk mode on the wall frame (see the [Android developer docs](https://developer.android.com/)).

Similar tools: [Home Assistant](https://www.home-assistant.io/) covers much of the same ground if you'd rather run an existing hub.

## Trademarks

Kasa, Tuya, SmartRent, LG and Skylight are trademarks of their respective owners. This kit is unofficial and not affiliated with or endorsed by any of them. The SmartRent client here is unofficial — check your lease and SmartRent's terms before pointing it at a lock you don't own.

## License

MIT, see [LICENSE](LICENSE). The LG launcher is a fork of an MIT project and keeps its own license and notices in [lg-tv/launcher](lg-tv/launcher). The fonts in `pi-hub/homeauto/fonts` are under the SIL Open Font License, see [fonts/OFL.txt](pi-hub/homeauto/fonts/OFL.txt).
