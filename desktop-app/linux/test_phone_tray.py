"""Tests for phone-tray-linux.py's popup rules. Run: python3 desktop-app/linux/test_phone_tray.py"""
import importlib.util
import os

spec = importlib.util.spec_from_file_location("tray", os.path.join(os.path.dirname(__file__), "phone-tray-linux.py"))
tray = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tray)

NOW = 1_000_000
text = {"handle": "1", "thread": "tel:36726", "name": "36726", "address": "36726", "body": "Your code is 123456",
        "timestamp": NOW - 5, "outgoing": False, "read": False}

# a fresh incoming unread text alerts; replays, old, read and outgoing texts do not
assert tray.text_alert(text, NOW, NOW - 100)
assert not tray.text_alert(text, NOW, NOW - 3)
assert not tray.text_alert(text, NOW, float("inf"))
assert not tray.text_alert({**text, "timestamp": NOW - 3600}, NOW, NOW - 100)
assert not tray.text_alert({**text, "read": True}, NOW, NOW - 100)
assert not tray.text_alert({**text, "outgoing": True}, NOW, NOW - 100)

# the iPhone's notification covers a text from the same sender or with the same words
assert tray.same_message("36726", "Your code is 123456", "36726", "something else")
assert tray.same_message("Mom", "Your code is 123456 and it expires soon", "", "your code is  123456 and it expires soon, do not share")
assert not tray.same_message("Mom", "hi", "Dad", "hello")
assert not tray.same_message("", "", "", "")

# popup text and reply target
assert tray.text_popup_parts(text) == ("Messages: 36726", "Your code is 123456", ("tel:36726", "36726"))
group = {**text, "thread": "group:name:whole-family", "name": "Sam"}
assert tray.text_popup_parts(group) == ("Messages: Sam", "Whole Family\nYour code is 123456", ("group:name:whole-family", "Whole Family"))
assert tray.text_popup_parts({**text, "thread": "group:abc"})[2] is None
print("ok")
