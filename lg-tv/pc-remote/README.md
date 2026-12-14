# PC Remote for LG webOS

Use the TV's Magic Remote as a pointer for a PC that is plugged into the TV's HDMI
input. Point, click, right-click and scroll reach the PC over your LAN. No dongle,
no root, no extra remote, and no HDMI-CEC tricks.

The app shows the HDMI picture in a full-screen `<video>` (`ext://hdmi:N`) with a
transparent overlay that captures the remote's pointer. Each move is sent to the
[phone-trackpad service](../../desktop-app/phone-trackpad) on the PC, which moves
the real pointer with `ydotool`.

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

Then tell the service which desktop display the TV is:

```bash
kscreen-doctor -j | grep '"name"'          # find the output, e.g. HDMI-A-1
MOUSE_SCREEN=HDMI-A-1 systemctl --user restart mouse
```

`MOUSE_SCREEN` defaults to `HDMI-A-1`. If the TV is a second screen placed to the
right or below, the service uses that output's own rectangle, so 0..1 from the TV
lands on the TV's desktop, not on the whole desktop. The layout is cached for 5
seconds and re-read from `kscreen-doctor`, so rearranging displays takes effect
on its own.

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
| Pointer move | absolute move on the PC display named by `MOUSE_SCREEN` |
| OK / click | left click |
| Hold OK ~0.55 s, or Green | right click |
| Wheel | scroll |
| Red | open Settings |
| Back | close Settings (otherwise Back leaves the app to the TV) |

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
| pointer (once per animation frame) | `POST /api/abs {x, y}` with x/y 0..1 |
| click / long press / Green | `POST /api/click {button: "left"\|"right"}` |
| wheel | `POST /api/scroll {dy}` |

The server answers CORS preflight so the TV's own origin can POST, and still
requires the token on every call. The app never uses `/api/key`; Back is handled
locally so it only closes Settings.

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
