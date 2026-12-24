#!/usr/bin/env bash
# Keep the LG TV PC Remote app running. webOS does not auto-launch apps, so after a
# TV power cycle or a PC reboot the Magic Remote stops moving the PC pointer until the
# app is opened again. Run from tv-app-keepalive.timer (see README.md).
set -u
DEVICE="${PCREMOTE_DEVICE:-mytv}"
APP_ID="${PCREMOTE_APP_ID:-com.homeautomationkit.pcremote}"

# ares-inspect attaches to a running app and prints "Application Debugging";
# a missing app fails fast with "not exist". The TV being off is normal: exit 0.
# Unreachable patterns and a timeout (exit 124) on either call mean the TV is off, not a failure.
UNREACHABLE="EHOSTUNREACH|ENETUNREACH|ECONNREFUSED|Connection refused|ETIMEDOUT|No route|timed out"
probe=$(timeout 10 ares-inspect -d "$DEVICE" "$APP_ID" 2>&1); rc=$?
if [ "$rc" -eq 0 ] && grep -q "Application Debugging" <<<"$probe"; then
  exit 0
fi
if [ "$rc" -eq 124 ] || grep -qE "$UNREACHABLE" <<<"$probe"; then
  exit 0
fi
out=$(timeout 20 ares-launch -d "$DEVICE" "$APP_ID" 2>&1); rc=$?
if [ "$rc" -ne 0 ]; then
  if [ "$rc" -eq 124 ] || grep -qE "$UNREACHABLE" <<<"$out"; then
    exit 0
  fi
  echo "$out" >&2; exit "$rc"
fi
