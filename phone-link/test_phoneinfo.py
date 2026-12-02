"""Run on the Pi: python3 phonelink/test_phoneinfo.py (needs python3-dbus/python3-gi, like phoneinfo.py)."""
import base64

from phoneinfo import note_notification_event, parse_vcards, tel_key

jpeg = b"\xff\xd8fakejpeg"
b64 = base64.b64encode(jpeg).decode()
vcf = ("BEGIN:VCARD\r\nVERSION:3.0\r\nFN:Ryan Bird\r\nTEL;TYPE=CELL:+1 (555) 555-0101\r\n"
       f"PHOTO;ENCODING=b;TYPE=JPEG:{b64[:6]}\r\n {b64[6:]}\r\n"
       "ORG:Acme\\, Inc.;Sales\r\nTITLE:Manager\r\nBDAY:1998-04-02\r\nEMAIL;TYPE=INTERNET:ryan@example.com\r\n"
       "item1.ADR;TYPE=HOME:;;12 Main St;Springfield;IL;62701;USA\r\nEND:VCARD\r\n"
       "BEGIN:VCARD\r\nVERSION:3.0\r\nFN:No Photo\r\nTEL:555-0102\r\nEND:VCARD\r\n")
a, b = parse_vcards(vcf)
assert a["name"] == "Ryan Bird" and a["tels"] == ["+1 (555) 555-0101"], a
assert a["photo"] == jpeg  # folded PHOTO line rejoined
assert a["org"] == "Acme, Inc., Sales" and a["title"] == "Manager" and a["birthday"] == "1998-04-02", a
assert a["emails"] == ["ryan@example.com"] and a["address"] == "12 Main St, Springfield, IL, 62701, USA", a
assert b == {"name": "No Photo", "tels": ["555-0102"], "emails": [], "photo": None}, b
assert tel_key("+1 (555) 555-0101") == tel_key("5555550101") == "5555550101"
assert tel_key("12") == ""

# Cleared notifications: kept for a day, except Messages; a new session's uids never count as cleared.
gmail = {"uid": 3, "app_id": "com.google.Gmail", "title": "Bank", "subtitle": "", "body": "Code", "timestamp": 100}
live, cleared = {}, []
assert not note_notification_event({"command": "bt_notification", **gmail}, live, cleared, 1000)
assert note_notification_event({"command": "bt_notification_removed", "uid": 3}, live, cleared, 1060)
assert cleared == [{**gmail, "cleared_at": 1060}] and not live, cleared
assert not note_notification_event({"command": "bt_notification_removed", "uid": 3}, live, cleared, 1061)  # unknown uid
note_notification_event({"command": "bt_notification", "uid": 4, "app_id": "com.apple.MobileSMS"}, live, cleared, 1070)
assert not note_notification_event({"command": "bt_notification_removed", "uid": 4}, live, cleared, 1071)
note_notification_event({"command": "bt_notification", "uid": 5, "app_id": "x"}, live, cleared, 1080)
note_notification_event({"command": "bt_connection_changed", "ancs_ready": False}, live, cleared, 1081)
assert not live and len(cleared) == 1
# The phone lists it again after a reconnect: no longer cleared.
assert note_notification_event({"command": "bt_notifications", "notifications": [{**gmail, "uid": 0}]}, live, cleared, 1090)
assert cleared == [] and list(live) == [0]
note_notification_event({"command": "bt_notification_removed", "uid": 0}, live, cleared, 1100)
assert note_notification_event({"command": "bt_status"}, live, cleared, 1100 + 24 * 3600) and cleared == []  # expired
print("ok")
