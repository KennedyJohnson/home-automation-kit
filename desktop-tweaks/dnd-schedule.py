#!/usr/bin/env python3
"""Do Not Disturb from 23:00 to 07:00 on the KDE desktop.

Runs all session (dnd-schedule.service) and holds the inhibit during quiet hours.
Turning DND off from the tray still works; it returns the next night.
"""
from datetime import datetime

from gi.repository import Gio, GLib

START_HOUR, END_HOUR = 23, 7
BUS_NAME = "org.freedesktop.Notifications"
PATH = "/org/freedesktop/Notifications"

bus = Gio.bus_get_sync(Gio.BusType.SESSION)
cookie = None


def quiet_hours():
    h = datetime.now().hour
    return h >= START_HOUR or h < END_HOUR


def call(method, params, reply=None):
    return bus.call_sync(BUS_NAME, PATH, BUS_NAME, method, params,
                         GLib.VariantType(reply) if reply else None,
                         Gio.DBusCallFlags.NONE, -1, None)


def inhibit():
    global cookie
    try:
        cookie = call("Inhibit", GLib.Variant("(ssa{sv})", ("dnd-schedule", "Quiet hours", {})),
                      "(u)").unpack()[0]
        print("Do Not Disturb on", flush=True)
    except GLib.Error as e:
        print("inhibit failed:", e.message, flush=True)


def uninhibit():
    global cookie
    try:
        call("UnInhibit", GLib.Variant("(u)", (cookie,)))
    except GLib.Error:
        pass  # already gone (tray toggle or plasmashell restart)
    cookie = None
    print("Do Not Disturb off", flush=True)


def tick():
    # Checked every 30 s against the wall clock, so suspend/resume is fine.
    if quiet_hours() and cookie is None:
        inhibit()
    elif not quiet_hours() and cookie is not None:
        uninhibit()
    return True


def on_appeared(*_):
    # plasmashell (re)started: any old inhibit died with it.
    global cookie
    cookie = None
    tick()


Gio.bus_watch_name_on_connection(bus, BUS_NAME, Gio.BusNameWatcherFlags.NONE, on_appeared, None)
GLib.timeout_add_seconds(30, tick)
GLib.MainLoop().run()
