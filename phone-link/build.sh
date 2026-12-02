#!/usr/bin/env bash
# Build BlueZ (newer than Debian's, for iPhone notifications) and Tether's daemon + CLI on the Pi.
# Run on the Pi: bash ~/home-automation-kit/phone-link/build.sh   (takes 1-2 hours on a Pi Zero 2 W)
set -euo pipefail
BLUEZ=5.86  # 5.87 fails to compile with Debian trixie's GCC (src/shared/ad.c)
TETHER=v0.2.40
SRC=~/src
HERE=$(cd "$(dirname "$0")" && pwd)
mkdir -p "$SRC"

# The Pi has only 424 MB zram swap; C++ builds need more. Temporary disk swap, removed at the end.
if [ ! -f /var/tmp/build.swap ]; then
  sudo fallocate -l 2G /var/tmp/build.swap && sudo chmod 600 /var/tmp/build.swap
  sudo mkswap -q /var/tmp/build.swap
fi
sudo /sbin/swapon -p 1 /var/tmp/build.swap 2>/dev/null || true
trap 'sudo /sbin/swapoff /var/tmp/build.swap 2>/dev/null; sudo rm -f /var/tmp/build.swap' EXIT

# BlueZ: Tether needs >= 5.86 (experimental LE bearer API) for ANCS notifications. Debian trixie ships 5.82.
if ! /usr/libexec/bluetooth/bluetoothd --version | grep -qx "$BLUEZ"; then
  cd "$SRC" && rm -rf "bluez-$BLUEZ"
  curl -sL "https://www.kernel.org/pub/linux/bluetooth/bluez-$BLUEZ.tar.xz" | tar -xJ
  cd "bluez-$BLUEZ"
  ./configure -q --prefix=/usr --sysconfdir=/etc --localstatedir=/var --libexecdir=/usr/libexec \
    --with-udevdir=/usr/lib/udev --with-systemdsystemunitdir=/usr/lib/systemd/system \
    --with-systemduserunitdir=/usr/lib/systemd/user \
    --enable-experimental --disable-manpages --disable-cups --disable-midi --disable-a2dp \
    --disable-avrcp --disable-network --disable-hid --disable-hog --disable-mesh --disable-btpclient
  make -j2
  sudo make install
  # Keep apt from putting 5.82 back over this build.
  sudo apt-mark hold bluez bluez-obexd >/dev/null
fi

# Tether: only the headless pieces (tetherd + tether CLI). The GTK/TUI apps and browser extensions are skipped.
cd "$SRC"
[ -d tether ] || git clone -q https://github.com/zackb/tether
cd tether && git fetch -q --tags && git checkout -q -f "$TETHER"
# phonelink: iOS reply subtitles name the group after the dash, and a notification only files a text into a group
# when it came from the same sender (see README "Group chats").
git apply "$HERE/tetherd-groups.patch"
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release -DTETHER_BUILD_TUI=OFF -DTETHER_BUILD_EXTENSIONS=OFF \
  -DCMAKE_EXE_LINKER_FLAGS= -DCMAKE_CXX_STANDARD_LIBRARIES=-latomic >/dev/null  # 32-bit ARM: libatomic, last on the link line
# One compiler at a time with a free-memory watchdog, so the build cannot freeze the Pi (build-guard.sh).
. "$HERE/build-guard.sh"
guarded_build "$PWD" tetherd tether_cli
sudo install -m755 build/tetherd build/tether /usr/local/bin/
echo "BUILD OK: bluetoothd $(/usr/libexec/bluetooth/bluetoothd --version), $(tether --version 2>&1 | head -1)"
