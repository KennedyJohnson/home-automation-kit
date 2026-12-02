# Sourced by build.sh and rebuild-tetherd.sh: build C++ on the Pi without freezing it (see rebuild-tetherd.sh).
# guarded_build DIR TARGET... runs `ninja -C DIR/build -j1 TARGET...` with disk swap on and a free-memory watchdog.

GUARD_SWAP=/var/tmp/build.swap
GUARD_MIN_AVAIL_MB=${GUARD_MIN_AVAIL_MB:-45}  # stop the build below this much available RAM...
GUARD_MIN_SECONDS=${GUARD_MIN_SECONDS:-20}    # ...for this long

guard_swap_on() {
  if [ ! -f "$GUARD_SWAP" ]; then
    sudo fallocate -l 2G "$GUARD_SWAP" && sudo chmod 600 "$GUARD_SWAP"
    sudo mkswap -q "$GUARD_SWAP"
  fi
  sudo /sbin/swapon -p 1 "$GUARD_SWAP" 2>/dev/null || true
  if ! /sbin/swapon --show=NAME --noheadings | grep -qx "$GUARD_SWAP"; then
    echo "build-guard: could not enable $GUARD_SWAP; not building (the Pi would run out of memory)" >&2
    return 1
  fi
  trap 'sudo /sbin/swapoff '"$GUARD_SWAP"' 2>/dev/null; sudo rm -f '"$GUARD_SWAP" EXIT
}

guarded_build() {
  local dir=$1
  shift
  guard_swap_on
  # own process group, so stopping it also stops the compilers under ninja
  setsid nice -n 19 ionice -c 3 ninja -C "$dir/build" -j1 "$@" &
  local build=$! low=0 avail
  while kill -0 "$build" 2>/dev/null; do
    avail=$(awk '/^MemAvailable:/ {print int($2 / 1024)}' /proc/meminfo)
    if [ "$avail" -lt "$GUARD_MIN_AVAIL_MB" ]; then
      low=$((low + 2))
      if [ "$low" -ge "$GUARD_MIN_SECONDS" ]; then
        echo "build-guard: only ${avail} MB available for ${low} s; stopping the build to keep the Pi responsive" >&2
        kill -TERM -- "-$build" 2>/dev/null || true
        wait "$build" 2>/dev/null || true
        return 1
      fi
    else
      low=0
    fi
    sleep 2
  done
  wait "$build"
}
