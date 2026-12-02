#!/usr/bin/env bash
# Optional. Runs on the Pi (autodeploy.timer): when pi-hub/ on your GitHub fork's master changes, test it and deploy it.
# Each pi-hub/ version is tried once; a failed try alerts via ntfy and waits for the next push.
set -euo pipefail
{ # braces: bash reads the whole script before running, so git reset can rewrite this file safely
SRC=~/home-automation-src
DST=~/home-automation
MARK=~/.ha-autodeploy-tree
cd "$SRC"
git fetch -q origin master
tree=$(git rev-parse origin/master:pi-hub)
[ "$tree" = "$(cat "$MARK" 2>/dev/null)" ] && exit 0
echo "$tree" > "$MARK"
git reset -q --hard origin/master
echo "deploying $(git log -1 --format='%h %s')"
cd pi-hub
old_lock=$(md5sum < "$DST/requirements.lock.txt" 2>/dev/null || true)
[ "$old_lock" = "$(md5sum < requirements.lock.txt)" ] || "$DST/.venv/bin/pip" install --only-binary=:all: -q -r requirements.lock.txt
"$DST/.venv/bin/python" test_smoke.py
# Same excludes as deploy.sh: never overwrite the Pi's secrets or runtime state.
rsync -a --exclude=__pycache__ --exclude=.venv --exclude=secrets.env --exclude=state.json --exclude=tuya_devices.json --exclude=config.yaml ./ "$DST/"
sudo cp ./*.service autodeploy.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl reset-failed home-automation
sudo systemctl restart home-automation
for i in 1 2 3 4 5 6 7 8; do sleep 5; curl -sf -o /dev/null http://localhost:8765/health && { echo "deployed, HTTP OK"; exit 0; }; done
echo "no HTTP answer on :8765 after 40 s"; exit 1
}
