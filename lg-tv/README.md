# LG TV launcher, phone remote and PC pointer

Three things for an LG webOS TV:

1. **A custom home screen** (`launcher/`): an Apple TV style launcher with just the apps you use, your inputs, a clock and weather, and an optional row of home controls from the Pi. Sideloaded through LG Developer Mode, no root needed.
2. **A remote page** on the [Pi hub](../pi-hub) (`/remote`): power, volume, mute, D-pad, inputs and apps from your phone or PC browser. Also turns the TV off when you leave home.
3. **PC Remote** (`pc-remote/`): an app that shows the PC's HDMI input and turns the Magic Remote into a real mouse for that PC. No root and no extra hardware; needs the [phone trackpad](../desktop-app/phone-trackpad) service on the PC.

The launcher is a fork of [webos-launcher](https://github.com/partridgeworks/webos-launcher) (MIT). See `launcher/README.md` and `launcher/THIRD_PARTY_NOTICES.md` for its own details.

## What you need

- An **LG webOS TV**. Tested on an **LG C5 OLED with webOS 10**. The launcher should work back to webOS 6.
- A PC with Node.js 18+ and the [webOS CLI](https://webostv.developer.lge.com/develop/tools/cli-installation) (`npm install -g @webos-tools/cli`).
- An LG developer account (free) and the **Developer Mode** app from the LG Content Store.
- For the remote page and home row: the [Pi hub](../pi-hub).

## Launcher setup

1. On the TV: install **Developer Mode** from the LG Content Store, sign in with your LG developer account, and turn Dev Mode Status on. Turn Key Server on for now.
2. On the PC, register the TV and get its key:
   ```bash
   ares-setup-device -a mytv -i "host=<tv-ip>" -i "port=9922" -i "username=prisoner"
   ares-novacom -d mytv --getkey     # enter the passphrase shown on the TV
   ```
   You can turn Key Server off after this.
3. Optional, set your weather location in `launcher/src/config/constants.ts` (`WEATHER_LOCATION`, US only since it uses the National Weather Service).
4. Optional, home row: copy `launcher/src/config/home.local.example.ts` to `home.local.ts` and put in your Pi's address and `TV_TOKEN`.
5. Optional, pick your apps: copy `catalog.local.example.ts` to `catalog.local.ts`. You can also add and remove apps from the launcher's own Settings screen on the TV.
6. Build and install:
   ```bash
   cd launcher
   npm ci
   npm run build && npm run package
   ares-install -d mytv build/works.partridge.webos-launcher_1.0.0_all.ipk
   ares-launch -d mytv works.partridge.webos-launcher
   ```

The HOME button can't be remapped without root. Instead, open the launcher and hold a number key on the remote to assign it to Quick Access.

### Keep Developer Mode alive

This part matters. A Dev Mode session lasts 1000 hours, and when it runs out **LG turns Dev Mode off and deletes the launcher**. Being offline doesn't pause the timer.

`devmode/extend-devmode.sh` resets the timer. Run it daily on the Pi or any always-on machine:

1. Get the session token from the TV and save it (mode 600):
   ```bash
   ares-novacom -d mytv --run "cat /var/luna/preferences/devmode_enabled" | tail -1 | tr -d '\r\n' \
     | ssh you@your-pi.local 'mkdir -p ~/lgtv && umask 077 && cat > ~/lgtv/devmode_token'
   ```
2. Copy the script to `~/lgtv/` on the Pi, `chmod 700` it, and add it to `crontab -e`: `17 4 * * * $HOME/lgtv/extend-devmode.sh`
3. Check `~/lgtv/extend.log`. A good line ends with `"result":"success"`.

The token changes if you turn Dev Mode off and back on, so redo step 1 then.

## Remote page setup

1. Turn on **General > Devices > TV Management > Turn on via Wi-Fi** (or Quick Start+) on the TV, so it can be woken up.
2. Put the TV's IP and MAC under `tv:` in `pi-hub/config.yaml` and deploy.
3. Pair once: on the Pi, `cd ~/home-automation && .venv/bin/python lgtv_pair.py <tv-ip>`, then press Accept on the TV. The key is saved in `~/lgtv/ssap_key`.
4. Open `http://<pi-ip>:8765/remote` on your phone, paste the `API_TOKEN`, and Add to Home Screen.

Only the main `API_TOKEN` can use the remote. The frame and TV tokens can't.

## PC Remote setup

1. Install the [phone trackpad](../desktop-app/phone-trackpad) service on the PC and note its token. Set `MOUSE_SCREEN` to the output the TV is on (default `HDMI-A-1`).
2. Package and install the app in Developer Mode, open **PC Remote**, and enter the PC's IP, the token and the HDMI input.
3. Point, click and scroll from the Magic Remote. Red opens Settings, Back closes it.

Full steps, the webOS CLI commands and the picture-mode caveats are in
[pc-remote/README.md](pc-remote/README.md). No extra hardware, no root, and no
CEC workaround: the app captures the pointer and sends it to the PC.

## Other things I run on the TV

- [youtube-webos](https://github.com/webosbrew/youtube-webos): YouTube with ad blocking and SponsorBlock. Install the `.ipk` from its releases with `ares-install`. It's also a Dev Mode app.
- If you use Pi-hole, allowlist `us.nextlgsdp.com`. webOS 10 needs it for the LG store, sign in and the clock. Without it the TV shows the wrong date and certificate errors.

## Using Claude Code

- "Walk me through installing the launcher on my LG TV. I already have Developer Mode on."
- "Change the launcher's apps to Netflix, Disney+ and Plex, and add icons for them."
- "Add a 'Movie mode' button to the remote page that dims the lights and switches to HDMI 2."
- "My TV is a Samsung Tizen. How much of the remote page could work with it?"
- "Set up the Dev Mode auto-extend on my Pi and check it worked."
