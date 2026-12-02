#!/usr/bin/env bash
# Rebuild and install only tetherd + tether CLI on the Pi, from ~/src/tether as it is (patches already applied).
# Run on the Pi: bash ~/home-automation-kit/phone-link/rebuild-tetherd.sh [--tests]
#
# Never run ninja/make for Tether by hand on the Pi: two C++ compilers freeze it until a power cycle.
# This script (build.sh uses the same guard) adds 2 GB temporary swap, builds one file at a time at lowest
# priority, and stops the build if free memory gets too low.
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
SRC=~/src/tether
TARGETS=(tetherd tether_cli)
[ "${1:-}" = "--tests" ] && TARGETS+=(tether_test)

# shellcheck source=build-guard.sh
. "$HERE/build-guard.sh"
guarded_build "$SRC" "${TARGETS[@]}"

if [ "${1:-}" = "--tests" ]; then
  "$SRC/build/test/tether_test" --gtest_brief=1
fi
systemctl --user stop tether-web tetherd
sudo install -m755 "$SRC/build/tetherd" "$SRC/build/tether" /usr/local/bin/
systemctl --user start tetherd tether-web
sleep 3
systemctl --user is-active tetherd tether-web
