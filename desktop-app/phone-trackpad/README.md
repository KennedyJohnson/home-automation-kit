# Phone trackpad for the PC pointer

Use an iPhone or Android phone as a mouse for the PC: drag to move, tap to
click, two-finger drag to scroll, plus left/right click and Enter/Back/Esc.
Runs on the PC and uses local `ydotool`, so there is no cloud service.

![Phone trackpad](docs/phone-trackpad.png)

## What you need

- Linux with Wayland or X11 and `ydotool` (the input daemon).
- The PC and phone on the same network, or on a VPN such as Tailscale.
- Optional: a dashboard/remote page to link to it from (see
  [lg-tv](../lg-tv) for the TV remote page).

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

## Security

- Every `/api/*` call needs the token; the HTML page is the only unauthenticated
  file. The server listens on `0.0.0.0:8791` for LAN/VPN use.
- Use it only on a trusted network or Tailscale. There is no TLS and no
  encryption between the phone and the PC; do not port-forward it to the
  internet.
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

## Why the TV's Magic Remote can't do this over HDMI

The LG Magic Remote points at the TV, not at the HDMI input. The TV consumes the
pointer and only passes CEC navigation keys, so software on the PC cannot see
it. Use the phone trackpad, or a TV-side app that captures the remote and
forwards it over the network (which needs a sideloaded webOS app and, for the
pointer over HDMI, extra work).

## Tests

```bash
python3 desktop-app/phone-trackpad/test_mouse.py
```

Covers command construction (including the `0xC0` press/release mask for
clicks), auth failures, clamping, and request handling. For a live check:

```bash
curl -s -o /dev/null -w '%{http_code}\n' http://<PC-IP>:8791/api/ping
```
