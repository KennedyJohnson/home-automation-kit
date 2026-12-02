# Desktop tweaks (KDE Plasma)

Small fixes and helpers for a Linux desktop, mostly KDE Plasma 6 on Wayland. Each one is independent: pick the ones you want. A few talk to the [Pi hub](../pi-hub) through the SSH tunnel from [desktop-app](../desktop-app) (`pi-tunnel.service`).

Tested on Kubuntu (KDE Plasma 6, Wayland) with an RTX 3070, a 1440p monitor on DisplayPort and an LG C5 TV on HDMI.

Unless it says otherwise, install a user service like this:
```bash
cp <name>.service ~/.config/systemd/user/ && systemctl --user daemon-reload && systemctl --user enable --now <name>
```
The services assume the repo is cloned to `~/home-automation-kit`. Change the `ExecStart` path if it isn't.

## The tweaks

| Tweak | What it does | Needs the Pi? |
|---|---|---|
| `tv-display.py` + `.service` | Turns the TV output on in KDE only while the LG TV is actually on, and moves sound to it. When the TV turns off, the monitor goes back to primary and sound goes to your speakers. The TV says "connected" over HDMI even when it's off, so this checks the TV's network port and asks the Pi. | Yes |
| `nightlight-reapply.py` + `.service` | KWin sometimes misses the Night Light day/night switch while the monitor is asleep, leaving the screen warm all day. This nudges it on unlock, resume and display changes. `--once` fixes it by hand. | No |
| `dnd-schedule.py` + `.service` | Do Not Disturb from 11 PM to 7 AM. Turning it off from the tray sticks until the next night. Hours are at the top of the file. | No |
| `clipboard-paste.py` + `.desktop`, `ydotoold.service` | Meta+V opens clipboard history at the mouse and pastes what you click, like Windows+V. | No |
| `kwin-osd-bottom/` | Moves the volume and brightness popup to the bottom middle of the screen. | No |
| `dashboard-wallpaper.sh` + `.service` + `.timer` | Sets your wallpaper, lock screen and login screen to the dashboard's photo of the day. | Yes |
| `plasmoid/phone-media/` | A panel widget for your iPhone's now playing (hover to control). | Yes (phone-link) |
| `plasmoid/pi-calendar/` + `pi-calendar.py` | A panel widget with your upcoming events from the Pi's calendars, with locations and notes. | Yes |
| `gcal-sync.service` + `.timer` | Syncs Google Calendar into the Plasma clock popup every 15 minutes (it otherwise only syncs at login). | No |
| `wireplumber-output-names.conf` | Gives audio outputs readable names ("Headphones", "TV soundbar") instead of the long ALSA names. | No |
| `sysctl-99-swappiness.conf` | Swappiness 10, so the desktop doesn't swap while there's free RAM. | No |
| `gpu/gpu-tune.py` + `.service` | A mild NVIDIA tune at boot through NVML (works on Wayland): 250 W power limit and +1000 memory offset on an RTX 3070. About 7% faster for local AI. | No |

## Setup notes

**tv-display:** set `TV_OUTPUT` if your TV isn't `HDMI-A-1` (`kscreen-doctor -o` lists outputs). It reads the TV's IP from `pi-hub/config.yaml`, or set `TV_HOST`. Log: `journalctl --user -u tv-display`.

**clipboard-paste:**
```bash
sudo apt install ydotool
sudo cp ydotoold.service /etc/systemd/system/ && sudo systemctl daemon-reload && sudo systemctl enable --now ydotoold
cp clipboard-paste.desktop ~/.local/share/applications/
```
Then in System Settings > Shortcuts, bind Meta+V to "clipboard-paste" and set the clipboard's "show at mouse" shortcut to none. `ydotoold.service` hands its socket to uid 1000; change it if your user id is different.

**kwin-osd-bottom:**
```bash
kpackagetool6 --type=KWin/Script -i kwin-osd-bottom
kwriteconfig6 --file kwinrc --group Plugins --key osd-bottomEnabled true && qdbus6 org.kde.KWin /KWin reconfigure
```

**dashboard-wallpaper:** `cp dashboard-wallpaper.service dashboard-wallpaper.timer ~/.config/systemd/user/`, then enable the timer. For the login screen too, once:
```bash
sudo install -d -o $USER -g $USER -m755 /var/lib/sddm-wallpaper
printf '[General]\nbackground=/var/lib/sddm-wallpaper/current.jpg\n' | sudo tee /usr/share/sddm/themes/breeze/theme.conf.user
```
(Use your SDDM theme's folder instead of `breeze`.)

**Plasma widgets:** `kpackagetool6 --type=Plasma/Applet -i plasmoid/phone-media` (same for `pi-calendar`), then add them to a panel.

**gcal-sync:** needs the Google account added in KDE first (`sudo apt install kdepim-addons kdepim-runtime merkuro`, then Merkuro > Settings > Accounts > Google), and the PIM Events plugin turned on in the clock's settings.

**wireplumber names:** edit the node names to yours, then `cp wireplumber-output-names.conf ~/.config/wireplumber/wireplumber.conf.d/51-output-names.conf && systemctl --user restart wireplumber`.

**swappiness:** `sudo cp sysctl-99-swappiness.conf /etc/sysctl.d/99-swappiness.conf && sudo sysctl --system`.

**gpu-tune:** read the top of `gpu/gpu-tune.py` first and set values for your card. `sudo gpu/gpu-tune.py show` prints the current values, `reset` puts it back to stock. Install lines are at the top of `gpu-tune.service`. If games or video glitch, lower `MEM_OFFSET_MHZ`.

## Using Claude Code

- "Install the Night Light fix and the OSD tweak on this machine and check they're running."
- "My TV is on HDMI-A-2 and my speakers are USB. Adapt tv-display.py for that."
- "I'm on GNOME, not KDE. Which of these tweaks still make sense, and can you port tv-display?"
- "Figure out safe gpu-tune values for my RTX 4060."
