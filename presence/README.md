# Auto away and home

When you leave, the house locks up and turns off by itself. When you get back, the thermostat goes back to normal. No phone app, no geofence: the [Pi hub](../pi-hub) just watches whether your phone is on the home Wi-Fi.

The code lives in the Pi hub (`homeauto/engine.py`). This folder explains how it works and how to set it up.

## What happens

**When you leave** (phone gone for `away_after_minutes`, then still gone after `away_delay_minutes`):
- Locks the door.
- Turns off the light and fan groups you list.
- Turns off the TV if it's on.
- Sets the thermostat to an away temperature, and keeps re-applying it every 10 minutes so the thermostat's own schedule can't undo it.
- Keeps retrying lights that didn't answer (like a lamp with a pull cord) until they do.

**When you come back:**
- Puts the thermostat back to what your normal schedule says for that time of day (or to what it was when you left).
- Turns the wall frame's screen back on.
- Does **not** unlock the door. Arriving only sends a notification. You can turn on `auto_unlock`, but I'd leave it off.

**At night while you're home:** locks the door if it's been unlocked for 10 minutes (`night_lock`).

## How it detects you

- Every minute the Pi pings your phone's last known IP. A sleeping iPhone ignores pings but still answers ARP, so a fresh ARP reply with your phone's MAC counts too. If the phone moved to a new IP, the Pi finds it again by MAC.
- iPhones put Wi-Fi to sleep, so it waits `away_after_minutes` (12 by default) and several misses in a row before deciding you left.
- If the router itself stops answering, the Pi's own network is down, so it doesn't count that as you leaving.
- If your phone is paired to the Pi over Bluetooth (from [phone-link](../phone-link)), being connected also counts as home, even with Wi-Fi off.
- Requests over Tailscale never count as home, so using the dashboard from work doesn't confuse it.
- When a Shortcut request comes from a new Wi-Fi address on your LAN, it learns that address too.

## What you need

- The [Pi hub](../pi-hub).
- An iPhone (Android works the same way: it's just a MAC address).
- A router where you can reserve an IP for the phone.

## Setup

1. On the iPhone: Settings > Wi-Fi > (i) next to your network. Set **Private Wi-Fi Address** to **Fixed** and note the address shown there.
2. In your router, reserve an IP for that address.
3. In `pi-hub/config.yaml`, under `presence.wifi`, put that MAC in `phone_mac`, the IP in `phone_ip`, and your router's IP in `gateway`. If you have a 2.4 GHz and a 5 GHz network with different names, the phone uses a different MAC on each, so list both.
4. Pick what happens in `away_actions` and `home_actions`. Fill in `thermostat_schedule` to match your thermostat's own routine.
5. Deploy and watch it: `journalctl -u home-automation -f` on the Pi, then walk out of Wi-Fi range for 15 minutes.

You can always force it from a Shortcut with `POST /presence/away` or `/presence/home`.

## Testing

`python pi-hub/test_presence.py` checks that away and home transitions never overlap (for example, coming home while the away routine is still running).

## Using Claude Code

- "Explain how presence decides I'm away. Point me to the code."
- "Add a second person: the house should only go away when both our phones are gone."
- "When I get home after sunset, turn on the evening lights."
- "I have an Android phone with MAC randomization. Help me set up presence for it."
