# Groups and clients

Pi-hole groups let some devices get different rules. This is the layout I use. Swap in your own IPs and MACs.

| Group | Purpose |
|---|---|
| Default | Normal filtering: all adlists and the rules in `domains.tsv` |
| iot-offline | Smart plugs and bulbs (Tuya, Kasa). No internet, local control only. Rules: regex deny `.*`, plus exact allow for `pool.ntp.org` and `time.nist.gov` (when NTP was blocked, one Kasa plug retried it ~27,000 times a day) |
| wall-frame | The wall photo frame running the kiosk. No internet DNS at all. Only rule: regex deny `.*` |

## iot-offline
Put these clients in this group only (remove them from Default).

| IP | Device |
|---|---|
| 192.168.1.50 | Kasa smart plug |
| 192.168.1.51 | Kasa color bulb |
| 192.168.1.52 | Tuya plug |
| 192.168.1.53 | Tuya plug |

## wall-frame
Matched by MAC so it still works if the IP changes.

| MAC | IP | Device |
|---|---|---|
| aa:bb:cc:dd:ee:30 | 192.168.1.70 | wall frame (wall-frame-kiosk) |

- Block the frame's internet in the router too if it has a parental control or access schedule feature.
- The dashboard page shows the Pi's time, so the frame doesn't need NTP.

## Warning
These are DHCP reservations on the router. If an IP changes, the device falls out of its group and gets normal internet DNS. Re-check after a router reset.
