# PC Remote for LG webOS

Use the TV's Magic Remote as a pointer for a PC that is plugged into the TV's HDMI
input. Point, click, right-click and scroll reach the PC over your LAN. No dongle,
no root, no extra remote, and no HDMI-CEC tricks.

The app shows the HDMI picture in a full-screen `<video>` (`ext://hdmi:N`) with a
transparent overlay that captures the remote's pointer. It sends the pointer's
position (0..1 over the picture) to the
[phone-trackpad service](../../desktop-app/phone-trackpad) on the PC, which places
the cursor on the matching spot of the TV display through a uinput absolute
pointer device. The cursor follows the remote exactly and clicks land where the
remote points; on KDE the PC cursor is enlarged while the remote moves it (see
the phone-trackpad `MOUSE_BIG_CURSOR`) so it is easy to see on the TV.

## What you need

- An LG webOS TV with **Developer Mode** (free LG developer account). Tested
  pattern on webOS 6+; see the [lg-tv README](../README.md).
- A PC on the same network with the phone-trackpad service running.
- An HDMI cable from the PC to the TV, and the TV input number it uses.

## Setup

### 1. PC side

Follow [desktop-app/phone-trackpad](../../desktop-app/phone-trackpad): install
`ydotool`, install the `mouse` user service, and note the token from
`~/.config/homeauto/mouse_token`.

The output name defaults to `HDMI-A-1`; if yours differs, set `MOUSE_SCREEN`
in the service environment. The service reads the output's logical rectangle
from `kscreen-doctor -j` and opens `/dev/uinput` (the same permission `ydotool`
needs). Put the mouse on the TV: the pointer follows it.

If the PC has a firewall, allow TCP 8791 from the TV's IP (for ufw:
`sudo ufw allow from <tv-ip> to any port 8791 proto tcp`); otherwise the app hangs
at "Connecting…".

Check it from the PC: `curl -s -o /dev/null -w '%{http_code}\n' -H "Authorization: Bearer <token>" http://127.0.0.1:8791/api/ping`

### 2. TV app

The app is plain HTML/JS with no build step. You still need the webOS CLI to
package it, and Developer Mode to install it.

1. On the TV: LG Content Store → **Developer Mode** → sign in → Dev Mode Status
   on → Key Server on. Note the TV's IP and passphrase.
2. On the PC, register the TV (once):
   ```bash
   npm install -g @webos-tools/cli
   ares-setup-device -a mytv -i "host=<tv-ip>" -i "port=9922" -i "username=prisoner"
   ares-novacom -d mytv --getkey     # enter the passphrase shown on the TV
   ```
3. Package and install from the repo:
   ```bash
   cd lg-tv/pc-remote
   ares-package . --no-minify -o build
   ares-install -d mytv build/com.homeautomationkit.pcremote_1.0.0_all.ipk
   ares-launch -d mytv com.homeautomationkit.pcremote
   ```
   [webOS Dev Manager](https://github.com/webosbrew/dev-manager-desktop/releases)
   does the same job with a GUI: add the TV, then drag the `.ipk` from `build/`
   onto it. `npm run deploy` in [../launcher](../launcher) shows the rooted-SSH
   alternative for the launcher; it does not cover this app.

4. On the TV, open **PC Remote** (not the HDMI input tile). Press **Red** to open
   Settings, enter the PC's IP, paste the token, pick the HDMI input (1–4) and
   Save. Press **Back** to close Settings.

The token is stored in the app's `localStorage` on the TV so you only enter it
once. It is sent in the `Authorization: Bearer` header, never in a URL, and is
never logged.

### 3. Try it

Move the remote: the PC pointer follows. Press OK (click/tap) on the remote to
left click. Hold it about half a second, or press **Green**, for a right click.
Roll the wheel to scroll.

| Input | Does |
|---|---|
| Pointer move | move the PC pointer |
| OK / click | left click |
| Hold OK ~0.55 s, or Green | right click |
| Wheel | scroll |
| Red | open Settings |
| Back | close Settings (otherwise Back leaves the app to the TV) |

### 4. Keep the app running (optional)

webOS does not auto-launch apps, so after a TV power cycle or a PC reboot the
Magic Remote stops moving the PC pointer until you open PC Remote again.
`keepalive.sh` checks whether the app is running and launches it if not; a TV
that is off or unreachable is treated as normal and exits quietly.

```bash
cp keepalive.sh ~/.local/bin/tv-app-keepalive.sh && chmod +x ~/.local/bin/tv-app-keepalive.sh
cp tv-app-keepalive.service tv-app-keepalive.timer ~/.config/systemd/user/
systemctl --user daemon-reload && systemctl --user enable --now tv-app-keepalive.timer
```

The timer checks every 2 minutes. The script defaults to the `mytv` ares device
from step 2 and the app ID `com.homeautomationkit.pcremote`; set
`PCREMOTE_DEVICE` (or `PCREMOTE_APP_ID`) in the service environment if yours
differ. Needs the `ares` CLI that Developer Mode setup already installs.

## Why this needs no root or extra hardware

- The Magic Remote is a Bluetooth remote paired with the TV. The TV knows where
  it points, but the HDMI input only gets CEC navigation keys, not the pointer.
- This app runs inside webOS, so the TV delivers its pointer events to the page.
  It forwards them to the PC over HTTP.
- On the PC, `ydotool` injects pointer events into the local session through
  `/dev/uinput`, the same path the phone trackpad uses. No X11 grab, no driver,
  no dongle, no TV rooting.

The TV does need Developer Mode because unsigned apps cannot be installed from
the store. A Dev Mode app is deleted when the 1000-hour session ends unless you
extend it; see [../README.md](../README.md#keep-developer-mode-alive).

## Caveats

- **HDMI-in inside an app is not the same as the TV's input tile.** The TV treats
  the picture as app video, so it may skip the PC/Game Optimizer picture mode and
  the input-specific settings you configured. Expect slightly different picture
  and latency than selecting HDMI 1 directly.
- **Screensaver blocked while open.** The app declines webOS's screensaver
  request (`registerScreenSaverRequest` / `responseScreenSaverRequest`) while
  it is visible, so the TV does not show its idle prompt over the PC picture.
- **The TV pointer stays visible.** webOS draws the Magic Remote pointer above
  every app and a page cannot hide it, so you see the system pointer as well as
  the PC's. Hiding the CSS cursor does not remove it.
- The picture is a video element, so HDR/VRR of the direct input is not
  guaranteed; the direct TV input remains the better choice for gaming.
- Turn off Simplink (HDMI-CEC) if the PC input keeps pulling the TV away from the
  app at boot.
- Only the PC app's pointer path is forwarded. Typing, media keys and the TV's
  own volume/Home buttons stay on the TV.
- Keep the service on the LAN or Tailscale. There is no TLS, and the token can be
  replayed by anyone who can sniff the network.

## How it talks to the PC

| TV app call | PC endpoint |
|---|---|
| startup and offline retry (every 3 s) | `GET /api/ping` |
| pointer (coalesced per animation frame) | `POST /api/abs {x, y}` with 0..1 over the TV display |
| click / long press / Green | `POST /api/click {button: "left"\|"right"}` |
| wheel | `POST /api/scroll {dy}` |

The server answers CORS preflight so the TV's own origin can POST, and still
requires the token on every call. Positions are coalesced per animation frame
and the latest one replaces a queued position while a request is in flight. The
bridge sends one request at a time, in order, so a click waits for the position
before it and lands on target. Each request gives up after 3 s so a dropped
connection cannot stall the queue, and the app checks `/api/ping` on startup and
every 3 s while offline, so it reconnects without waiting for pointer input.
The app never uses `/api/key`; Back is handled locally so it only closes Settings.

## How the absolute pointer works

The TV app sends `POST /api/abs {x, y}` with 0..1 inside the HDMI picture.
The PC service maps that to the logical desktop rectangle of `MOUSE_SCREEN`
(kscreen `size / scale`, position as reported) and writes `ABS_X` / `ABS_Y` on
a uinput absolute pointer. KWin maps 0..65535 linearly over the whole logical
desktop bounding box (measured on a 6015×1152 desktop: 32768 → centre,
16384 → 25 %). This avoids `ydotool mousemove -a`, which needs `ydotoold -T`
and passes device pixels as absolute values; it also avoids relative moves,
which pass through pointer acceleration and can hit a screen edge while the
remote still has room.

## Tests

No TV or PC service needed. The test serves the app locally, mocks `fetch`, and
checks the pointer, clicks, wheel, settings, persistence, the offline banner and
the 1920x1080 layout. `ext://` cannot load in Chromium, which is exactly the
"no HDMI signal" path the test also covers.

```bash
# from the repo root; playwright may be installed globally
NODE_PATH=$(npm root -g) node lg-tv/pc-remote/test/ui.test.cjs
```

## Credits

The `ext://hdmi:N` video source and the normalised-pointer capture pattern are
adapted from [iMagicRemote](https://github.com/gbuc/iMagicRemote) by Grzegorz
Buciuto (MIT). This app is rewritten for the phone-trackpad HTTP API; see
[NOTICES.md](NOTICES.md).
