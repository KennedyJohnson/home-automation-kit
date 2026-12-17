#!/usr/bin/env bash
# Fast checks; CI runs this on every PR. Uses .venv when present.
set -euo pipefail
cd "$(dirname "$0")/.."
PY=python3
[ -x .venv/bin/python ] && PY=.venv/bin/python
"$PY" pi-hub/test_smoke.py
"$PY" pi-hub/test_presence.py
"$PY" phone-link/test_infer_groups.py
"$PY" phone-link/test_sync_read.py
"$PY" desktop-app/linux/test_phone_tray.py
"$PY" desktop-app/phone-trackpad/test_mouse.py
