# Desktop app (Windows and Linux)

The PC side of [phone-link](../phone-link) and the [Pi hub](../pi-hub). One tray icon and one app window that give you:

- Your iPhone's battery in the tray icon (green, amber, red, or grey when it's out of range).
- Now playing with play/pause, next/previous, skip 15 s and volume in the tray menu.
- A popup for every phone notification. Messages popups have a Reply box that texts back through the phone.
- The app window (left-click the tray icon): Messages, Notifications, Calls, Contacts, Music, plus the dashboard and TV remote from the Pi hub.
- No popups while a Focus is on (if you set up the [Focus shortcut](../phone-shortcuts#focus-to-the-pc)).

There are two versions with the same features: `windows/phone-tray.ps1` (PowerShell, nothing to install) and `linux/phone-tray-linux.py` (PySide6, tested on KDE Plasma).

Both reach the Pi through an SSH tunnel: 5135 (tether-web), 5136 (phone status) and 8765 (the Pi hub). Nothing on the Pi is open to the network.

## What you need

- [phone-link](../phone-link) running on the Pi. For just the dashboard and remote tabs, the [Pi hub](../pi-hub) is enough.
- Key-based SSH from the PC to the Pi (`ssh-keygen`, then `ssh-copy-id you@your-pi.local`). The tray reads the API token from the Pi over SSH, so it's never saved on the PC.
- Brave (recommended) or Edge on Windows, Brave on Linux. The app window is the web UI in a browser app window.

Tested on Windows 11 and Kubuntu (KDE Plasma 6, Wayland).

## Windows

1. Set up the tray to start at login, with a watchdog that restarts it if it dies:
   ```powershell
   cd desktop-app\windows
   powershell -ExecutionPolicy Bypass -File install.ps1 -Pi you@your-pi.local
   ```
2. Log out and in, or start it now: `powershell -File phone-tray.ps1`.
3. Check it: `powershell -File phone-tray.ps1 -SelfTest` prints the tunnel, battery and now playing. `-ToastTest` shows one test notification with a Reply box and sends nothing.
4. Optional: open `http://127.0.0.1:5135/` in Brave or Edge and use **Install page as app**. The tray opens the installed app when it finds one.

Toasts are native Windows notifications. Dismiss one on the phone and it goes away on the PC too.

## Linux

1. Install the dependencies (Debian/Ubuntu names):
   ```bash
   sudo apt install python3-pyside6.qtwidgets python3-dbus
   ```
2. The SSH tunnel runs as a systemd user service. Edit the Pi login at the end of `ExecStart` in `linux/pi-tunnel.service`, then:
   ```bash
   cp linux/pi-tunnel.service ~/.config/systemd/user/
   systemctl --user daemon-reload && systemctl --user enable --now pi-tunnel
   ```
3. The app window as its own Brave instance (so its sound and mute are separate from your main browser), with the house icon:
   ```bash
   python3 ../phone-link/make_icons.py /tmp/icons
   install -Dm644 /tmp/icons/icon-512.png ~/.local/share/icons/hicolor/512x512/apps/home-automation.png
   cp linux/home-automation-app.desktop ~/.local/share/applications/brave-127.0.0.1__-Default.desktop
   ```
4. Start the tray at login. The autostart file assumes the repo is at `~/home-automation-kit`:
   ```bash
   cp linux/phone-tray.desktop ~/.config/autostart/
   ```
   Set `HOME_PI=you@your-pi.local` in your environment (for example in `~/.config/environment.d/home-pi.conf`) if your Pi isn't `pi@raspberrypi.local`.
5. Check it: `python3 linux/phone-tray-linux.py --selftest`. Tests for the popup rules: `python3 linux/test_phone_tray.py`.

On Linux a text the iPhone sends no notification for still gets its own popup after 8 seconds.

## PC stats tray (Linux)

`linux/stats-tray.py` puts a small PC-utilisation icon in the system tray: three bars for CPU, RAM and GPU. Click it for CPU/thread usage, RAM, GPU temperature and power, VRAM, VRAM by task, and the top CPU and RAM tasks. It reads `/proc`, `psutil` and NVIDIA's NVML library; without an NVIDIA GPU the GPU rows say unavailable.

1. Install the dependencies (Debian/Ubuntu names):
   ```bash
   sudo apt install python3-pyside6.qtwidgets python3-psutil
   ```
2. Start it at login. The autostart file assumes the repo is at `~/home-automation-kit`:
   ```bash
   cp linux/stats-tray.desktop ~/.config/autostart/
   ```
   Or run it now: `python3 linux/stats-tray.py`.
3. Check it: `python3 linux/stats-tray.py --selftest` prints a snapshot and exits.

Right-click the tray icon to quit. The `Driver / display` row in VRAM by task is memory NVIDIA reserves for the driver/firmware plus display/desktop surfaces that its per-process list does not attribute.

## Using Claude Code

- "Set up the Windows phone tray on this PC. My Pi is at 192.168.1.10 and my user there is alex."
- "Port the Linux tray to GNOME. It currently assumes KDE Plasma."
- "Popups stopped on Windows. Run the self test and help me figure out what's wrong."
- "Make the tray use Firefox instead of Brave for the app window."

## Phone trackpad (Linux)

[phone-trackpad](phone-trackpad) turns a phone browser into a mouse for the PC: drag to move, tap to click, two-finger scroll, plus click and key buttons. It runs locally through `ydotool`; see its README for setup, token and security notes.

The same service also takes absolute positions from the [PC Remote TV app](../lg-tv/pc-remote), so an LG Magic Remote can drive the PC over HDMI with no extra hardware.
