#!/usr/bin/env bash
# Run ON THE PI, once: ssh -t pi@raspberrypi.local ~/home-automation/setup_secrets.sh
# Prompts for secrets (nothing is echoed) and writes secrets.env next to this script (mode 600).
# The SmartRent password, if you use SmartRent, is stored encrypted with systemd-creds.
set -e
f="$(dirname "$0")/secrets.env"
read -r -p "SmartRent email (blank if you don't use SmartRent): " em
pw=""; tfa=""
if [ -n "$em" ]; then
  read -r -s -p "SmartRent password: " pw; echo
  read -r -p "SmartRent 2FA token (blank if none): " tfa
fi
read -r -p "ntfy.sh topic for alerts (blank for none; pick something long and random): " ntfy
read -r -s -p "Spotify cookie (sp_dc=..., blank to skip the now-playing card): " spot; echo
gen() { head -c 24 /dev/urandom | base64 | tr -d '/+='; }
tok=$(gen); frame_tok=$(gen); tv_tok=$(gen)
# The service always loads this credential, so it is created even when empty.
sudo mkdir -p /etc/credstore.encrypted
printf %s "$pw" | sudo systemd-creds encrypt --name=smartrent_password - /etc/credstore.encrypted/smartrent_password
umask 077
{
  echo "SMARTRENT_EMAIL=$em"; echo "SMARTRENT_TFA=$tfa"
  echo "API_TOKEN=$tok"          # full access: phone, Shortcuts, PC
  echo "FRAME_TOKEN=$frame_tok"  # wall frame: read + lights/thermostat/lock, never unlock
  echo "TV_TOKEN=$tv_tok"        # TV launcher: same limits as the frame
  echo "NTFY_TOPIC=$ntfy"
  if [ -n "$spot" ]; then echo "SPOTIFY_COOKIE=$spot"; fi
  echo "# FRAME_ICS_URLS=\"https://... https://...\"   # private iCal links for the dashboard calendar"
} > "$f"
chmod 600 "$f"  # umask only applies to new files
echo "Saved $f"
echo "API token (phone, Shortcuts, dashboard): $tok"
echo "Frame token (wall frame kiosk):          $frame_tok"
echo "TV token (LG launcher home row):         $tv_tok"
