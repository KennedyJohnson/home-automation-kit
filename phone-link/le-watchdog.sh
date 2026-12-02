#!/usr/bin/env bash
# Notification-link watchdog (user timer, every 2 min). When the iPhone's LE link (notifications, now playing,
# battery) has been down 4+ min while Classic Bluetooth (messages) is up, the iPhone side is stuck and only a
# Bluetooth toggle on the phone brings it back: send one ntfy push, and one more when it recovers.
set -u
STATE=~/.cache/phonelink/le-down-since
mkdir -p "$(dirname "$STATE")"
# Stuck Messages (MAP) session: Tether logs "SetFolder ... failed" / "MAP session is not answering" and then stops
# ingesting new texts until the connection is cycled (texts sit on the phone). Release
# and re-claim the MAP profile once per new error; that makes Tether reopen the session and re-read the inbox.
LOG=~/.local/state/tether/tetherd.log
FIXED=~/.cache/phonelink/map-fixed-at
bad=$(grep -E "SetFolder\(telecom/msg\) failed|MAP session is not answering" "$LOG" 2>/dev/null | tail -1 \
      | sed -E 's/^\[([^]]*)\.[0-9]+\].*/\1/')
if [ -n "$bad" ]; then
  bad_at=$(date -d "$bad" +%s 2>/dev/null || echo 0)
  if [ "$bad_at" -gt "$(cat "$FIXED" 2>/dev/null || echo 0)" ]; then
    tether --bt-release map >/dev/null 2>&1; sleep 3; tether --bt-claim map >/dev/null 2>&1
    date +%s > "$FIXED"
  fi
fi

status=$(tether --bt-connection 2>&1)

# Classic (texts, contacts, calls) down while the phone is right here on LE: tetherd restarts (refile, rebuild) leave
# it like that and the iPhone does not reconnect by itself (the Messages tab says "Reconnect to tetherd").
# Ask BlueZ to connect; over D-Bus because bluetoothctl gives no answer when run from a timer or SSH.
# Your iPhone's Bluetooth address, in ~/.config/phonelink/phone-bt (e.g. AA:BB:CC:DD:EE:FF; `bluetoothctl devices` shows it).
PHONE_BT=$(tr -d ' \n' < ~/.config/phonelink/phone-bt 2>/dev/null || true)
PHONE=/org/bluez/hci0/dev_${PHONE_BT//:/_}
if [ -n "$PHONE_BT" ] && grep -q "^LE: *yes" <<<"$status" && grep -q "^BR/EDR: *no" <<<"$status"; then
  timeout 40 busctl --timeout=35 call org.bluez "$PHONE" org.bluez.Device1 Connect >/dev/null 2>&1
  sleep 8
  status=$(tether --bt-connection 2>&1)
fi

# History of link changes (when the notification link drops/returns, and whether Messages stays up), to look for
# patterns: ~/.cache/phonelink/le-history.log, one line per change, last 500 kept.
HIST=~/.cache/phonelink/le-history.log
cur="BR=$(grep -q "^BR/EDR: *yes" <<<"$status" && echo yes || echo no) LE=$(grep -q '^LE: *yes' <<<"$status" && echo yes || echo no) MAP=$(grep -q '^Messages (MAP): *yes' <<<"$status" && echo yes || echo no)"
if [ "$(tail -1 "$HIST" 2>/dev/null | cut -d' ' -f2-)" != "$cur" ]; then
  echo "$(date -Is) $cur" >> "$HIST"
  tail -n 500 "$HIST" > "$HIST.tmp" && mv "$HIST.tmp" "$HIST"
fi
ntfy() {
  # Off by default: the iPhone Shortcut (GET /phone/link) restarts Bluetooth itself, so these pushes are noise.
  # touch ~/.config/phonelink/ntfy-enabled to turn them on.
  [ -f ~/.config/phonelink/ntfy-enabled ] || return 0
  # NTFY_TOPIC lives in home-automation's secrets.env (never printed).
  topic=$(sed -n 's/^NTFY_TOPIC=//p' ~/home-automation/secrets.env | head -1)
  [ -n "$topic" ] && curl -s -m 15 -o /dev/null -H "Title: $1" -d "$2" "https://ntfy.sh/$topic"
}

if [ -n "$PHONE_BT" ] && grep -q "^LE: *yes" <<<"$status" || ! grep -q "^Messages (MAP): *yes" <<<"$status"; then
  # LE fine, or the phone is simply away (Classic down too): nothing to ask for.
  # While LE is up, keep the notification-to-group matches on disk so a later outage can still be refiled.
  # Only when ~/.config/phonelink/messages-enabled exists (Messages on).
  [ -f ~/.config/phonelink/messages-enabled ] && grep -q "^LE: *yes" <<<"$status" &&
    python3 ~/home-automation-kit/phone-link/refile_groups.py --snapshot >/dev/null 2>&1
  if [ -f "$STATE" ] && grep -q "^LE: *yes" <<<"$status"; then
    # The link just came back. Do not refile here: that restarts tetherd, which drops the link it just got back.
    # infer-groups.timer moves the texts later (it also uses the snapshot above).
    [ -f "$STATE.alerted" ] && ntfy "PC notifications back" "The iPhone notification link reconnected."
  fi
  rm -f "$STATE" "$STATE.alerted" "$STATE.attempts"
  exit 0
fi

[ -f "$STATE" ] || date +%s > "$STATE"
down=$(( $(date +%s) - $(cat "$STATE") ))

# The kernel does not background-scan for the iPhone while LE is down. A short LE scan (~15 s) reconnects it.
bluetoothctl --timeout 15 scan le >/dev/null 2>&1
sleep 3
if tether --bt-connection 2>&1 | grep -q "^LE: *yes"; then
  echo "$(date -Is) BR=yes LE=yes MAP=yes (scan)" >> "$HIST"
  rm -f "$STATE" "$STATE.alerted" "$STATE.attempts"
  exit 0
fi

# Fallback if the scan did not bring it back: the Pi texts the iPhone's own number (Messages
# stays up in an outage) and an iPhone Shortcuts automation, "When I get a message containing phonelink-reset",
# turns Bluetooth off and on. One-time setup, see SHORTCUTS.md; enabled by creating ~/.config/phonelink/reset-enabled.
ENABLED=~/.config/phonelink/reset-enabled
ATTEMPTS=$STATE.attempts      # "count epoch-of-last"
read -r tries last < "$ATTEMPTS" 2>/dev/null || { tries=0; last=0; }
now=$(date +%s)
if [ -f "$ENABLED" ] && [ "$down" -ge 120 ] && [ "$tries" -lt 3 ] && [ $(( now - last )) -ge 300 ]; then
  me=$(curl -s -m 8 127.0.0.1:5136/contacts | python3 -c 'import json,sys; print((json.load(sys.stdin).get("my number",{}).get("tels") or [""])[0])' 2>/dev/null)
  if [ -n "$me" ]; then
    tether --bt-send "tel:$me" "phonelink-reset" >/dev/null 2>&1
    echo "$((tries + 1)) $now" > "$ATTEMPTS"
  fi
fi

# Ask for help only when the automatic reset is off or has failed 3 times (about 15 min).
if { [ ! -f "$ENABLED" ] && [ "$down" -ge 240 ]; } || [ "$tries" -ge 3 -a $(( now - last )) -ge 300 ]; then
  if [ ! -f "$STATE.alerted" ]; then
    ntfy "PC notifications paused" "Toggle Bluetooth off and on on your iPhone (Settings > Bluetooth) to reconnect notifications to the Pi."
    touch "$STATE.alerted"
  fi
fi
