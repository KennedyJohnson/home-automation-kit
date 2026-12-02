# home-automation-kit

This is a generalized copy of my own home setup, split into pieces you can set up on your own. Basically I wanted my lights, thermostat, lock, TV, phone and PC to work together without a cloud account or a subscription, so I built it around a small Raspberry Pi and wrote the rest as I needed it. Everything here runs on your own network.

Here's a quick video of what it looks like running (the dashboard, phone, TV and PC app all use demo data):

https://github.com/user-attachments/assets/0eea2352-f549-412e-aa2e-8eaeaa97480e

Each folder is one piece. Most of them work on their own, but a few depend on the Pi hub.

| Folder | What it does | Needs the Pi hub? |
|---|---|---|
| [pi-hub](pi-hub) | A Pi that runs your lights, plugs, thermostat and lock, with schedules, a web dashboard and an API | This is the hub |
| [wall-frame-kiosk](wall-frame-kiosk) | Turns an old Skylight photo frame into a wall display for the dashboard | Yes |
| [phone-shortcuts](phone-shortcuts) | Siri and iPhone Shortcuts to control everything, plus a home screen dashboard | Yes |
| [presence](presence) | Automatic away and home mode based on whether your phone is on the Wi-Fi | Yes |
| [lg-tv](lg-tv) | A custom home screen for LG webOS TVs and a TV remote page for your phone | The launcher works alone, the remote needs the hub |
| [phone-link](phone-link) | iPhone texts, notifications, calls and music on a Linux or Windows PC, through the Pi over Bluetooth | Runs on the same Pi |
| [desktop-app](desktop-app) | The tray app for the PC side of phone-link, for Windows and Linux | Yes |
| [privacy](privacy) | Pi-hole for network-wide ad and tracker blocking, and a local LLM so private stuff stays on your machine | No |

## What I used

This is the hardware it was built and tested on. Other hardware will probably work, but these are the models I know work.

| Piece | Hardware |
|---|---|
| Hub | Raspberry Pi Zero 2 W (32-bit Raspberry Pi OS, wired through a USB Ethernet adapter) |
| Lights and plugs | TP-Link Kasa KP401 outdoor plug, Kasa KL125 color bulb, Tuya / Smart Life plugs |
| Lock, thermostat, leak sensor | SmartRent (the system a lot of apartments use) |
| Wall display | Skylight Frame (10", Android 7.1) |
| TV | LG C5 OLED (webOS 10) |
| Phone | iPhone (iOS Shortcuts, Bluetooth for phone-link) |
| PC | Desktop with an RTX 3070 (8 GB), dual booting Kubuntu (KDE Plasma 6, Wayland) and Windows 11 |

## Using Claude Code to set it up

I built most of this with [Claude Code](https://claude.com/claude-code), and it's the easiest way to adapt it to your own stuff. Clone the repo, open Claude Code in it, and tell it what you have. The repo has a [CLAUDE.md](CLAUDE.md) that tells it how the pieces fit together and to ask before anything that needs your password.

Some prompts to start with:

- "I have a Raspberry Pi 4, two Kasa plugs and a Govee strip. Walk me through setting up pi-hub and tell me what I'd need to change."
- "Help me fill in pi-hub/config.yaml. Here's what the Kasa app shows for my devices: ..."
- "I don't have SmartRent. Take it out of the config and make sure nothing breaks."
- "Walk me through phone-shortcuts step by step and check my Pi answers before each one."
- "I have a Samsung TV instead of LG. What would it take to make the remote page work?"

Every folder's README has a few more prompts for that piece.

## Before you start

- Give the Pi, the TV, the frame and every smart plug a reserved IP in your router. A lot of things break when an IP changes.
- Nothing here needs a port forward. For access away from home I use [Tailscale](https://tailscale.com).
- Secrets (tokens, passwords, keys) never go in the repo. They live in `secrets.env` on the Pi, which is gitignored. If you fork this, keep it that way.

## License

MIT, see [LICENSE](LICENSE). The LG launcher is a fork of an MIT project and keeps its own license and notices in [lg-tv/launcher](lg-tv/launcher). The fonts in `pi-hub/homeauto/fonts` are under the SIL Open Font License.
