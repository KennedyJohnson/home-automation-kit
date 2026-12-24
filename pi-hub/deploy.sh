#!/usr/bin/env bash
# Copy code to the Pi, install deps, (re)start the service. Run from your PC (bash on Linux/macOS, or Git Bash on Windows).
# Usage: PI=pi@raspberrypi.local ./deploy.sh   (defaults to pi@raspberrypi.local)
set -euo pipefail
cd "$(dirname "$0")"
KIOSK=../wall-frame-kiosk/build
H=${PI:-pi@raspberrypi.local}
[ -f config.yaml ] || { echo "Copy config.example.yaml to config.yaml and fill it in first."; exit 1; }
ssh $H 'mkdir -p ~/home-automation'
tar --exclude=.git --exclude=.venv --exclude=__pycache__ --exclude=secrets.env --exclude=state.json --exclude=tuya_devices.json -cf - . | ssh $H 'tar -xf - -C ~/home-automation'
# Frame kiosk build (if built): the frame updates itself from the Pi over Wi-Fi (wall-frame-kiosk/README.md).
if [ -f $KIOSK/framekiosk.apk ] && [ -f $KIOSK/kiosk.json ]; then
  ssh $H 'mkdir -p ~/home-automation/kiosk'
  scp -q $KIOSK/framekiosk.apk $KIOSK/kiosk.json $H:home-automation/kiosk/
fi
# reset-failed: repeated deploys must not trip StartLimitBurst (kept for real crash loops).
# No TCP ECN: some routers drop ECN-marked replies to iPhones, so pages time out on the phone. Harmless otherwise.
ssh $H 'echo net.ipv4.tcp_ecn=0 | sudo tee /etc/sysctl.d/90-no-ecn.conf >/dev/null && sudo sysctl -q -w net.ipv4.tcp_ecn=0'
ssh $H 'cd ~/home-automation && chmod +x setup_secrets.sh && { [ -d .venv ] || python3 -m venv .venv; } && .venv/bin/pip install -q -r requirements.lock.txt && .venv/bin/python test_smoke.py && sudo cp home-automation.service home-automation-alert.service /etc/systemd/system/ && sudo mkdir -p /etc/credstore.encrypted && { sudo test -f /etc/credstore.encrypted/smartrent_password || { printf "" | sudo systemd-creds encrypt --name=smartrent_password - /etc/credstore.encrypted/smartrent_password; }; } && sudo systemctl daemon-reload && sudo systemctl enable home-automation >/dev/null 2>&1 && sudo systemctl reset-failed home-automation && sudo systemctl restart home-automation && sleep 6 && systemctl is-active home-automation && journalctl -u home-automation -n 15 --no-pager'
# Fail unless HTTP answers (the unit can be "active" while main.py still crashes).
for i in 1 2 3 4 5 6; do ssh $H 'curl -sf -o /dev/null http://localhost:8765/health' && { echo "HTTP OK"; exit 0; }; sleep 5; done
echo "DEPLOY FAILED: no HTTP answer on :8765 after 30 s"; exit 1
