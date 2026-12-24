#!/usr/bin/env bash
# Keep the LG TV PC Remote app running. webOS does not auto-launch apps, so after a
# TV power cycle or a PC reboot the Magic Remote stops moving the PC pointer until the
# app is opened again. Run from tv-app-keepalive.timer (see README.md).
set -u
DEVICE="${PCREMOTE_DEVICE:-mytv}"
APP_ID="${PCREMOTE_APP_ID:-com.homeautomationkit.pcremote}"

# ares-inspect attaches to a running app and prints "Application Debugging";
# a missing app fails fast with "not exist". The TV being off is normal: exit 0.
probe=$(timeout 10 ares-inspect -d "$DEVICE" "$APP_ID" 2>&1) && grep -q "Application Debugging" <<<"$probe" && exit 0
grep -qE "EHOSTUNREACH|ENETUNREACH|No route|timed out|not exist" <<<"$probe" && exit 0
out=$(timeout 20 ares-launch -d "$DEVICE" "$APP_ID" 2>&1); rc=$?
if [ "$rc" -ne 0 ]; then
  grep -qE "EHOSTUNREACH|ENETUNREACH|No route|timed out" <<<"$out" && exit 0
  echo "$out" >&2; exit "$rc"
fi
