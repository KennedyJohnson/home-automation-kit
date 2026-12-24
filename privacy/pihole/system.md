# Pi system settings

Settings outside Pi-hole that help a Pi on an SD card. Apply by hand.

- **Pi-hole logs on tmpfs** (`/etc/fstab`):
  `tmpfs /var/log/pihole tmpfs defaults,noatime,nosuid,nodev,size=64m,mode=0755,uid=997,gid=1001 0 0`
- **journald on disk**, capped (`/etc/systemd/journald.conf.d/*.conf`): `[Journal]` `Storage=persistent` `SystemMaxUse=50M`. Logs survive reboots and a noisy service can't push yesterday out of RAM.
- **Root filesystem:** ext4 with `noatime`.
- **Wi-Fi power save off:** `wifi.powersave = 2` on the NetworkManager Wi-Fi connection. That file also holds the Wi-Fi password, so it is not copied here.
- **Boot waits for NTP** before services start.
- **Services:** `pihole-FTL` and `home-automation`. The unit files for the latter are in `pi-hub/`.
- **Pi-hole software auto-update:** `pihole-update.timer` runs `pihole -up` weekly (Monday 04:30, `pihole-update.service`) and logs failures to the journal. Unit files are in `privacy/pihole/`. This covers core, web and FTL, which `unattended-upgrades` does not touch.
