#!/usr/bin/env python3
"""Re-push KWin Night Light colors to the display after it wakes up.

Works around KWin's day/night transition being lost while the monitor was
asleep (screen stays dim/warm even though Night Light reports daytime).

Triggers: screen unlock / screensaver end, resume from suspend, display
re-added, and shortly after each Night Light day/night transition.
Run with --once to re-apply immediately and exit.
"""
import sys
import time

import dbus
from dbus.mainloop.glib import DBusGMainLoop
from gi.repository import GLib

NL_SERVICE = "org.kde.KWin"
NL_PATH = "/org/kde/KWin/NightLight"
NL_IFACE = "org.kde.KWin.NightLight"


def log(msg):
    print(msg, flush=True)


def reapply(bus, reason):
    try:
        obj = bus.get_object(NL_SERVICE, NL_PATH)
        props = dbus.Interface(obj, "org.freedesktop.DBus.Properties")
        nl = dbus.Interface(obj, NL_IFACE)
        temp = int(props.Get(NL_IFACE, "currentTemperature"))
        # Nudge to a slightly different value, then restore, so KWin can't
        # skip the update as "unchanged". 100K is not visible.
        nl.preview(dbus.UInt32(max(1000, temp - 100)))
        time.sleep(0.3)
        nl.stopPreview()
        log(f"re-applied {temp}K ({reason})")
    except dbus.DBusException as e:
        log(f"re-apply failed ({reason}): {e}")
    return False  # for GLib.timeout_add: don't repeat


def schedule(bus, reason, delay_s=2):
    GLib.timeout_add_seconds(delay_s, reapply, bus, reason)


def main():
    DBusGMainLoop(set_as_default=True)
    session = dbus.SessionBus()

    if "--once" in sys.argv:
        reapply(session, "manual")
        return

    system = dbus.SystemBus()

    def on_screensaver(active):
        if not active:
            schedule(session, "screen unlocked / woke")

    def on_sleep(going_to_sleep):
        if not going_to_sleep:
            schedule(session, "resumed from suspend", 5)

    def on_display_added(*_):
        schedule(session, "display added")

    def on_nl_props(iface, changed, _inv):
        if iface == NL_IFACE and "daylight" in changed:
            # Transition just started; re-apply after it should have finished.
            try:
                obj = session.get_object(NL_SERVICE, NL_PATH)
                dur_ms = int(dbus.Interface(obj, "org.freedesktop.DBus.Properties")
                             .Get(NL_IFACE, "previousTransitionDuration"))
            except dbus.DBusException:
                dur_ms = 30 * 60 * 1000
            schedule(session, "after day/night transition", dur_ms // 1000 + 60)

    session.add_signal_receiver(on_screensaver, "ActiveChanged",
                                "org.freedesktop.ScreenSaver")
    session.add_signal_receiver(on_display_added, "DisplayAdded",
                                "org.kde.ScreenBrightness")
    session.add_signal_receiver(on_nl_props, "PropertiesChanged",
                                "org.freedesktop.DBus.Properties",
                                path=NL_PATH)
    system.add_signal_receiver(on_sleep, "PrepareForSleep",
                               "org.freedesktop.login1.Manager")

    log("watching for display wake events")
    GLib.MainLoop().run()


if __name__ == "__main__":
    main()
