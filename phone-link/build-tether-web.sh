#!/usr/bin/env bash
# Build tether-web with the phonelink patch (Music tab, contact photos, app icons, Devices + status bar under
# Settings, "Home Automation" title) for the Pi's 32-bit ARM, and install it. Run on the PC (bash, or Git Bash on Windows).
# PI=user@host overrides the Pi address (default ${PI:-pi@raspberrypi.local}).
# Needs git, node/npm and Go (GO=/path/to/go to override). To move to a newer tether-web, change REV and fix
# any patch conflicts, then regenerate tether-web.patch with `git diff` in the work dir.
set -euo pipefail
REV=d6ab251
GO=${GO:-go}
HERE=$(cd "$(dirname "$0")" && pwd)
WORK=${TMPDIR:-/tmp}/tether-web-build
rm -rf "$WORK" && git clone -q https://github.com/napisani/tether-web "$WORK" && cd "$WORK"
git checkout -q "$REV"
git apply "$HERE/tether-web.patch"
(cd ui && npm ci --silent && npm run build --silent)
CGO_ENABLED=0 GOOS=linux GOARCH=arm GOARM=7 "$GO" build -trimpath -ldflags="-X main.version=phonelink" -o bin/tether-web ./cmd/tether-web
scp -q bin/tether-web "${PI:-pi@raspberrypi.local}":/tmp/tether-web
ssh "${PI:-pi@raspberrypi.local}" 'sudo install -m755 /tmp/tether-web /usr/local/bin/tether-web && systemctl --user restart tether-web && sleep 2 && systemctl --user is-active tether-web'
