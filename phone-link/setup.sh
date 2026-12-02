#!/usr/bin/env bash
# One-time Bluetooth host setup + services for Tether on the Pi. Run after build.sh, BEFORE pairing the iPhone.
# Copy tether-web (armv7 build, see README) to /usr/local/bin first.
set -euo pipefail
cd "$(dirname "$0")"

# bluetoothd with the experimental LE bearer API (needed for ANCS notifications; must be on before pairing), and
# restarted if it ever crashes (Debian's unit does not restart it). No A2DP/AVRCP: the Pi is never a speaker, or the
# iPhone sends its audio here when it reconnects. (Now playing uses Apple Media Service over LE, not AVRCP.)
sudo mkdir -p /etc/systemd/system/bluetooth.service.d
printf '[Service]\nExecStart=\nExecStart=/usr/libexec/bluetooth/bluetoothd --experimental --noplugin=a2dp,avrcp\nRestart=always\nRestartSec=5\n' \
  | sudo tee /etc/systemd/system/bluetooth.service.d/experimental.conf >/dev/null

# The radio is soft-blocked (rfkill) and BlueZ leaves the adapter unpowered; unblock it and power it on at every boot.
for r in /sys/class/rfkill/rfkill*; do [ "$(cat "$r/type")" = bluetooth ] && echo 0 | sudo tee "$r/soft" >/dev/null; done
sudo sed -i 's/^#\?\s*AutoEnable\s*=.*/AutoEnable=true/' /etc/bluetooth/main.conf

# LE connection parameters stay at the Linux defaults: a slower interval + slave latency makes the notification
# link drop and never come back without toggling the iPhone's Bluetooth.

# Class of Device = A/V Hands-Free, or iOS never offers the message/contacts permissions. bluetoothd resets it
# on every start, so Tether's oneshot unit reapplies it.
sudo cp ~/src/tether/packaging/systemd/tether-btclass@.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now bluetooth avahi-daemon tether-btclass@hci0
sudo systemctl restart bluetooth

# User services (linger keeps them running with no SSH session open).
sudo loginctl enable-linger "$USER"
# Linger also starts PipeWire (or PulseAudio), which grabs the iPhone's hands-free link so BlueZ never exports
# Telephony1 (no calls, no battery) and offers the iPhone a Bluetooth speaker. The Pi plays no audio, so mask both.
systemctl --user mask --now pipewire.socket pipewire pipewire-pulse.socket pipewire-pulse wireplumber filter-chain \
  pulseaudio.socket pulseaudio >/dev/null 2>&1 || true
sudo systemctl --global mask pulseaudio.socket pulseaudio.service >/dev/null 2>&1 || true
# Desktop leftovers the headless Pi does not need (history is plaintext, so no keyring; no media player): ~20 MB.
systemctl --user mask --now gnome-keyring-daemon.socket gnome-keyring-daemon mpris-proxy xdg-permission-store \
  >/dev/null 2>&1 || true
sudo install -m644 tether.logrotate /etc/logrotate.d/tether
# Security: tetherd's Wi-Fi peer port stays off the network. (Keep avahi: the PC finds the Pi by its .local name through it.)
sudo install -m644 phonelink.nft /etc/phonelink.nft
sudo install -m644 phonelink-firewall.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now phonelink-firewall
mkdir -p ~/.config/systemd/user
cp tetherd.service tether-web.service phoneinfo.service le-watchdog.service le-watchdog.timer ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now tetherd tether-web phoneinfo le-watchdog.timer
sleep 5

# Group chats: MAP has no conversation id, so Tether matches each message to its notification (whose subtitle is
# the group name) and files it under the group. Off by default upstream.
cfg=~/.config/tether/bluetooth.json
systemctl --user stop tetherd  # so it cannot write its own copy over this edit
mkdir -p ~/.config/tether && { [ -f "$cfg" ] || echo '{}' > "$cfg"; }
python3 - "$cfg" <<'EOF'
import json, sys
p = sys.argv[1]; c = json.load(open(p)); c["group_messages_enabled"] = True; c["calls_enabled"] = True
json.dump(c, open(p, "w"), indent=2)
EOF
systemctl --user restart tetherd
sleep 5
tether --bt-status || true
systemctl --user is-active tetherd tether-web
