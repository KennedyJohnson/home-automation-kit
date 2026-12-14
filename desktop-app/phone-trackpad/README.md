# Phone trackpad for the PC pointer

Use an iPhone or Android phone as a mouse for the PC: drag to move, tap to
click, two-finger drag to scroll, plus left/right click and Enter/Back/Esc.
The same service also drives the pointer from the
[LG TV app](../lg-tv/pc-remote), which sends absolute positions.
Runs on the PC and uses local `ydotool`, so there is no cloud service.

![Phone trackpad](docs/phone-trackpad.png)

## What you need

- Linux with Wayland or X11 and `ydotool` (the input daemon).
- The PC and phone on the same network, or on a VPN such as Tailscale.
- Optional: a dashboard/remote page to link to it from (see
  [lg-tv](../lg-tv) for the TV remote page).
- Optional, for absolute moves: `kscreen-doctor` (part of KDE Plasma; the
  `kscreen` package) and your display's output name.

## Setup

1. Install and start the input daemon:

   ```bash
   sudo apt install ydotool
   systemctl --user enable --now ydotool
   ```

   `/dev/uinput` must be writable by your user. The package's udev rule
   normally handles this; if not, add yourself to the `input` group and log in
   again.

2. Install the service. Edit the path if the repo is not at
   `~/home-automation-kit`, then:

   ```bash
   cp desktop-app/phone-trackpad/mouse.service ~/.config/systemd/user/
   systemctl --user daemon-reload
   systemctl --user enable --now mouse
   ```

3. Open `http://<PC-IP>:8791/mouse` on the phone, paste the token, and add it to
   the home screen. Over Tailscale use the PC's Tailscale address instead.

The token is created on first run at `~/.config/homeauto/mouse_token` (mode
600). Set `MOUSE_TOKEN` to override it, or `MOUSE_DRY_RUN=1` to log the
`ydotool` commands without moving the pointer.

### The display used for absolute moves

The TV app points at the HDMI picture, so the server has to know which desktop
rectangle that picture is. It reads the layout from `kscreen-doctor -j`, takes
the output named `HDMI-A-1` by default, and caches it for 5 seconds. Change the
name with `MOUSE_SCREEN` in the service environment or `--screen`:

```bash
MOUSE_SCREEN=DP-2 systemctl --user restart mouse
```

Find the right name in `kscreen-doctor -j | grep '"name"'`. If the output is
missing, the server logs a warning once and falls back to the whole desktop
(`screen.currentSize`). A 0,0 top-left is normal; a TV used as a second screen
on the right or below gets that display's offset and size, never the desktop's.

After moving an application window onto the TV, restart the service or wait for
the cache to expire so the pointer lands inside the new layout.

## Security

- Every `/api/*` call needs the token; the HTML page is the only unauthenticated
  file. The server listens on `0.0.0.0:8791` for LAN/VPN use.
- The TV app runs from the TV's own origin, so the API answers CORS preflight
  (`OPTIONS`) and sends `Access-Control-Allow-Origin: *`. That header only lets a
  page *try*; every POST still needs the token, and a wrong or missing token is
  rejected before anything moves.
- Use it only on a trusted network or Tailscale. There is no TLS and no
  encryption between the phone/TV and the PC; do not port-forward it to the
  internet. The token crosses the LAN in a header, so anyone watching the
  network can replay it.
- Anyone with the token can move and click the pointer. Treat it like a password
  and rotate it by replacing the token file and restarting the service.
- `ydotool` injects at the local desktop session, so the service must run as the
  logged-in user (the provided unit is a user service).

## Buttons and gestures

- Drag: move the pointer. Speed slider changes sensitivity.
- Tap: left click.
- Two-finger drag: scroll.
- `Left` / `Right`: click.
- `Return` / `Delete` / `Esc`: send those keys.

## API

| Call | Body | Does |
|---|---|---|
| `GET /api/ping` | | health check |
| `POST /api/move` | `{dx, dy}` | relative pixels, clamped to ±80 |
| `POST /api/abs` | `{x, y}` | absolute, 0..1 inside the `MOUSE_SCREEN` display |
| `POST /api/click` | `{button}` | `left`, `right` or `middle` |
| `POST /api/scroll` | `{dy}` | wheel notches, clamped to ±20 |
| `POST /api/key` | `{key}` | `Enter`, `Escape`, `Backspace`, arrows, `Tab`... |

## Why the TV's Magic Remote can't do this over HDMI by itself

The LG Magic Remote points at the TV, not at the HDMI input. The TV consumes the
pointer and only passes CEC navigation keys, so software on the PC cannot see
it. A sideloaded webOS app can capture the pointer and forward it over the
network; [lg-tv/pc-remote](../lg-tv/pc-remote) does that and calls `/api/abs`
here. A phone trackpad needs no TV app at all, which is why both exist.

## Tests

```bash
python3 desktop-app/phone-trackpad/test_mouse.py
```

Covers command construction (including the `0xC0` press/release mask for
clicks), normalized absolute mapping for displays at 0,0, 1920,0 and 0,72,
`kscreen-doctor` parsing and caching, auth failures, CORS preflight, clamping,
and request handling. For a live check:

```bash
curl -s -o /dev/null -w '%{http_code}\n' http://<PC-IP>:8791/api/ping
```
