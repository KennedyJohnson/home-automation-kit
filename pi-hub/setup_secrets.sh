#!/usr/bin/env bash
# Run ON THE PI, once: ssh -t pi@raspberrypi.local ~/home-automation/setup_secrets.sh
# Prompts for secrets (nothing echoed) and writes secrets.env next to this script (mode 600).
# Unknown/optional keys already in secrets.env (FRAME_ICS_URLS, UNSPLASH_*, NTFY_HEARTBEAT_TOPIC)
# are preserved. The SmartRent password, if you use SmartRent, is stored encrypted with systemd-creds.
set -euo pipefail
f="$(dirname "$0")/secrets.env"
tmp="$(mktemp "$(dirname "$f")/.secrets.env.XXXXXX")"
trap 'rm -f "$tmp"' EXIT
umask 077
read -r -p "SmartRent email (blank if you don't use SmartRent): " em
pw=""; tfa=""
if [ -n "$em" ]; then
  read -r -s -p "SmartRent password: " pw; echo
  read -r -p "SmartRent 2FA token (blank if none): " tfa
fi
read -r -p "ntfy.sh topic for alerts (blank for none; pick something long and random): " ntfy
read -r -s -p "Spotify cookie (sp_dc=..., blank keeps existing): " spot; echo
gen() { head -c 24 /dev/urandom | base64 | tr -d '/+='; }
tok=$(gen); frame_tok=$(gen); tv_tok=$(gen)
# Keep optional keys and existing tokens not being rotated: rerunning for a Spotify cookie must
# not disconnect Shortcuts, the wall frame or the TV.
if [ -f "$f" ]; then
  grep -Ev '^(SMARTRENT_EMAIL|SMARTRENT_TFA|API_TOKEN|FRAME_TOKEN|TV_TOKEN|NTFY_TOPIC|SPOTIFY_COOKIE)=' "$f" > "$tmp" || true
  [ -n "$spot" ] || spot=$(sed -n 's/^SPOTIFY_COOKIE=//p' "$f" | head -1)
  old=$(sed -n 's/^API_TOKEN=//p' "$f" | head -1); [ -z "$old" ] || tok=$old
  old=$(sed -n 's/^FRAME_TOKEN=//p' "$f" | head -1); [ -z "$old" ] || frame_tok=$old
  old=$(sed -n 's/^TV_TOKEN=//p' "$f" | head -1); [ -z "$old" ] || tv_tok=$old
fi
# The service always loads this credential, so it is created even when empty.
sudo mkdir -p /etc/credstore.encrypted
printf %s "$pw" | sudo systemd-creds encrypt --name=smartrent_password - /etc/credstore.encrypted/smartrent_password
{
  echo "SMARTRENT_EMAIL=$em"; echo "SMARTRENT_TFA=$tfa"
  echo "API_TOKEN=$tok"          # full access: phone, Shortcuts, PC
  echo "FRAME_TOKEN=$frame_tok"  # wall frame: read + lights/thermostat/lock, never unlock
  echo "TV_TOKEN=$tv_tok"        # TV launcher: same limits as the frame
  echo "NTFY_TOPIC=$ntfy"
  if [ -n "$spot" ]; then echo "SPOTIFY_COOKIE=$spot"; fi
} >> "$tmp"
chmod 600 "$tmp"
mv "$tmp" "$f"
trap - EXIT
echo "Saved $f"
echo "API token (phone, Shortcuts, dashboard): $tok"
echo "Frame token (wall frame kiosk):          $frame_tok"
echo "TV token (LG launcher home row):         $tv_tok"
