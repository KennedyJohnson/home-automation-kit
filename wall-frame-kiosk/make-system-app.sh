#!/usr/bin/env bash
# One time, over USB: install the kiosk as a system app (/system/priv-app) so it can update itself over Wi-Fi
# without a tap. Keeps its saved token and URL. Needs the frame on USB (adb is root on this frame) and a fresh
# build (bash build.sh). Later updates: bash build.sh, then ./deploy.sh from the repo root; the frame picks
# the new version up within 6 h (or at its next restart + 2 min).
set -euo pipefail
cd "$(dirname "$0")"
ADB=${ADB:-$( [ "$(uname -s)" = Linux ] && echo ~/Tools/android-sdk/platform-tools/adb || echo adb )}
APK=build/framekiosk.apk
[ -f "$APK" ] || { echo "build first: bash build.sh"; exit 1; }
"$ADB" wait-for-device
"$ADB" install -r "$APK"                       # update the installed copy first: its data (token, URL) stays
"$ADB" remount
"$ADB" shell mkdir -p /system/priv-app/FrameKiosk
"$ADB" push "$APK" /system/priv-app/FrameKiosk/FrameKiosk.apk
"$ADB" shell chmod 755 /system/priv-app/FrameKiosk
"$ADB" shell chmod 644 /system/priv-app/FrameKiosk/FrameKiosk.apk
"$ADB" reboot
echo "Rebooting. After it is back: $ADB shell dumpsys package com.example.framekiosk | grep -E 'INSTALL_PACKAGES|PRIVILEGED|versionCode'"
