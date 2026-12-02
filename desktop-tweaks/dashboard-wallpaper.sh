#!/usr/bin/env bash
# KDE wallpaper and lock screen = the dashboard's photo of the day (no credit shown). Copies it from the Pi over SSH: the full-size copy
# the Pi saves for this (homeauto/frame.py), else the frame's own 1280 px one. Applies it only when it changed.
# Runs daily (and at login) from dashboard-wallpaper.timer (install lines in desktop-tweaks/README.md).
set -euo pipefail
PI=${HOME_PI:-pi@raspberrypi.local}
DIR=~/.local/share/wallpapers/dashboard
mkdir -p "$DIR"
tmp=$(mktemp "$DIR/.new-XXXXXX")
trap 'rm -f "$tmp"' EXIT
ssh -o BatchMode=yes -o ConnectTimeout=10 "$PI" \
  'f=~/Pictures/frame/.unsplash-full.jpg; [ -s "$f" ] || f=~/Pictures/frame/.unsplash.jpg; cat "$f"' > "$tmp"
[ -s "$tmp" ] || { echo "no photo from the Pi"; exit 1; }
# Plasma caches wallpapers by path, so each photo gets its own file name.
out="$DIR/$(sha1sum "$tmp" | cut -c1-12).jpg"
[ -f "$out" ] && { echo "unchanged"; exit 0; }
mv "$tmp" "$out"
plasma-apply-wallpaperimage "$out"
# Lock screen: same photo (Plasma reads this when it next locks).
kwriteconfig6 --file kscreenlockerrc --group Greeter --group Wallpaper --group org.kde.image --group General \
  --key Image "file://$out"
kwriteconfig6 --file kscreenlockerrc --group Greeter --group Wallpaper --group org.kde.image --group General \
  --key PreviewImage "file://$out"
# Login screen (SDDM): same photo, if the one-time setup in desktop-tweaks/README.md was done. SDDM runs as its own user
# and can't read ~, so it gets a world-readable copy in a folder you own.
SDDM_DIR=/var/lib/sddm-wallpaper
if [ -w "$SDDM_DIR" ]; then
  install -m644 "$out" "$SDDM_DIR/.new.jpg" && mv -f "$SDDM_DIR/.new.jpg" "$SDDM_DIR/current.jpg"
fi
find "$DIR" -name '*.jpg' ! -path "$out" -delete  # keep only the current one
echo "wallpaper set: $out"
