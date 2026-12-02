# Phone link (iPhone on a Linux or Windows PC)

My own version of Microsoft's Phone Link, hosted on the Pi. Your iPhone's texts, notifications, calls, contacts and now playing show up on your PC, and you can reply to texts from there. It works on Linux, which Phone Link and Intel Unison never did.

The Pi does the Bluetooth part, since it's always on and always near the phone. The PC just opens a window and a tray icon through an SSH tunnel (see [desktop-app](../desktop-app)).

```
PC tray app -> SSH tunnel -> Pi 127.0.0.1:5135 tether-web -> tetherd -> BlueZ -> iPhone
                          -> Pi 127.0.0.1:5136 phoneinfo.py (now playing, battery, photos)
```

It's built on two open source projects, with patches:
- [Tether](https://github.com/zackb/tether) (`tetherd`): talks to the iPhone over Bluetooth (MAP for messages, PBAP for contacts, ANCS for notifications, HFP for calls).
- [tether-web](https://github.com/napisani/tether-web): a browser UI for `tetherd`. `tether-web.patch` adds a Music tab, contact photos, app icons, group chat names, reactions, themes, and Dashboard and TV tabs that show the Pi hub's pages.

## What you need

- A **Raspberry Pi** with Bluetooth. Tested on a **Pi Zero 2 W**, 32-bit Raspberry Pi OS Trixie. It can be the same Pi as the [Pi hub](../pi-hub).
- An **iPhone** within Bluetooth range of the Pi.
- A PC (Linux or Windows) with Go and Node.js to build tether-web, and key-based SSH to the Pi.

## Setup (Pi)

1. **Build BlueZ and Tether** on the Pi. This takes 1 to 2 hours on a Zero 2 W:
   ```bash
   git clone https://github.com/<you>/home-automation-kit ~/home-automation-kit
   bash ~/home-automation-kit/phone-link/build.sh
   ```
   iPhone notifications need BlueZ 5.86 or newer, and Tether only ships 64-bit builds, so both are built from source. The script adds temporary swap and runs one compiler at a time with a memory watchdog (`build-guard.sh`), because a normal build freezes a 512 MB Pi. **Don't run make or ninja on the Pi by hand.** It also holds the Debian `bluez` packages so an update doesn't replace your build.

2. **Build tether-web on your PC** (pure Go, cross-compiled for the Pi) and install it there:
   ```bash
   PI=you@your-pi.local bash build-tether-web.sh
   ```

3. **Set up the services**, before pairing (or iOS hides the message permission):
   ```bash
   bash ~/home-automation-kit/phone-link/setup.sh
   ```
   This turns on BlueZ's experimental LE support, sets the Bluetooth class iOS wants, masks PipeWire (the Pi plays no audio), firewalls tetherd's unused network port, and starts `tetherd`, `tether-web` (loopback only), `phoneinfo` and the link watchdog.

4. **Pair the iPhone:**
   ```bash
   systemctl --user stop tether-web tetherd
   bluetoothctl   # agent DisplayYesNo, default-agent, scan on, pair <addr>, yes, trust <addr>, quit
   systemctl --user start tetherd tether-web
   tether --bt-pair <addr>
   mkdir -p ~/.config/phonelink && echo <addr> > ~/.config/phonelink/phone-bt
   ```

5. **On the iPhone:** Settings > Bluetooth > (i) next to the Pi. Turn on **Show Message Notifications** and **Sync Contacts**. They take a few minutes to show up.

6. Optional: `sync-read.timer` and `infer-groups.timer` keep read state and group chats tidy (see below). `touch ~/.config/phonelink/messages-enabled` and enable both timers if you use the Messages tab.

Then set up the PC side with [desktop-app](../desktop-app). `bash check.sh` on the Pi prints a quick health check.

## How the rough edges are handled

iOS doesn't make this easy, so a few scripts patch over its limits:

- **The notification link drops.** The LE link doesn't reconnect by itself. `le-watchdog.timer` runs every 2 minutes and does a short LE scan when it's down, so an outage lasts about 2 minutes. If that fails, the [Fix PC link shortcut](../phone-shortcuts#fix-the-pc-link) restarts the phone's Bluetooth.
- **Group chats.** MAP gives a group text only its sender. Tether matches each one to its notification to find the group. `tetherd-groups.patch` fixes some misfilings, and `infer_groups.py` moves texts that landed in a 1:1 thread back into their group. Name a group's members in `~/.config/tether/groups.json` to reply to it.
- **Read state.** The iPhone keeps reporting read texts as unread. `sync_read.py` marks them read once the phone has no notification left for that conversation.
- Keep Bluetooth on overnight on the phone. Turning it off leaves the LE side stuck.
- Leave the LE connection parameters at the Linux defaults. A slower interval makes the link drop for good.

## Limits

- Live only while the iPhone is in Bluetooth range of the Pi. No history from before it connected.
- Texts you type on the iPhone itself never show up (iOS doesn't share them), except ones someone reacted to.
- No photos in texts and no replying to unnamed group chats (iOS limits, same as Microsoft's Phone Link).
- Call audio stays on the phone.
- Tether's call support is experimental upstream.

## Security

- tether-web and phoneinfo listen on the Pi's loopback only. The PC reaches them through SSH (key only).
- Both reject requests with a foreign Host header (DNS rebinding), and phoneinfo's POSTs need an `X-Phonelink: 1` header.
- Message history is stored unencrypted in `~/.local/share/tether` (mode 600). Contact photos and app icons are cached in `~/.cache/phonelink`. None of it goes in git.
- BlueZ is built from source, so its security fixes need a rebuild with `build.sh`.

## Using Claude Code

- "Walk me through building BlueZ and Tether on my Pi 4 with 64-bit Pi OS. What changes from the Zero 2 W steps?"
- "Pair my iPhone to the Pi and check every service is running. Stop and tell me when I need to tap something on the phone."
- "Messages stopped showing up. Run check.sh and help me figure out why."
- "Update tether-web.patch to a newer tether-web commit and fix the conflicts."
