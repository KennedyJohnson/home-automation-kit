#!/bin/bash
# One-command health check for phone messages and notifications. Run on the Pi: ~/home-automation-kit/phone-link/check.sh
# From the PC: ssh pi@raspberrypi.local ~/home-automation-kit/phone-link/check.sh
cd "$(dirname "$0")" || exit 1
ok() { printf "  %-26s %s\n" "$1" "$2"; }

echo "Link"
tether --bt-connection 2>/dev/null | grep -E "^(BR/EDR|LE|Messages \(MAP\)):" | sed 's/^/  /'
ok "last link change" "$(tail -n 1 ~/.cache/phonelink/le-history.log 2>/dev/null)"
ok "LE timeout (10 ms units)" "$(sudo -n cat /sys/kernel/debug/bluetooth/hci0/supervision_timeout 2>/dev/null || echo '?')"

echo "Services"
for u in tetherd tether-web phoneinfo le-watchdog.timer infer-groups.timer; do ok "$u" "$(systemctl --user is-active "$u")"; done
for u in ble-supervision home-automation; do ok "$u" "$(systemctl is-active "$u")"; done

echo "Messages"
python3 -X utf8 - <<'PY'
import json, os, time
lines = open(os.path.expanduser("~/.local/share/tether/messages.ndjson"), encoding="utf-8").read().splitlines()
last = max((json.loads(l) for l in lines), key=lambda m: int(m.get("timestamp") or 0))
age = (time.time() - int(last.get("timestamp") or 0)) / 60
print(f"  {'stored':26} {len(lines)} lines, newest {age:.0f} min ago")
PY
ok "group texts still in 1:1" "$(python3 -X utf8 infer_groups.py | tail -n 1 | grep -o '[0-9]\+' | head -1)"
