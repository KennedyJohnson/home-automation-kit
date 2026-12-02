# Phone control and Siri Shortcuts

Control the house from your iPhone with Siri ("Hey Siri, lights off"), home screen buttons, and automations. Every shortcut is one web request to the [Pi hub](../pi-hub), so there's no app to install and no cloud in between.

## What you need

- An **iPhone** with the Shortcuts app (tested on recent iOS).
- The [Pi hub](../pi-hub) running, and the `API_TOKEN` from `setup_secrets.sh`.
- Optional: [Tailscale](https://tailscale.com) on the Pi and the phone, so shortcuts also work away from home.

## The building block

Every shortcut is the same single action:

1. Add **Get Contents of URL**.
2. URL: `http://<pi-ip>:8765/<path>` (or your Tailscale address).
3. Tap **Show More**: Method **POST**, add a header `Authorization` with the value `Bearer <your API_TOKEN>` (one space after Bearer).
4. Optional: **Show Result** to see `{"ok": true}` while you test.

Name the shortcut what you want to say to Siri.

## Paths

Device and group names come from your `config.yaml`.

| Shortcut | Path |
|---|---|
| Lights on / off | `POST /group/all_lights/on`, `/group/all_lights/off` |
| One device on / off | `POST /device/porch_lights/on`, `.../off` |
| Everything off | `POST /group/everything/off` |
| Lock door / Unlock door | `POST /device/front_door/lock`, `/device/front_door/unlock` |
| Set the thermostat | `POST /device/thermostat/set` with a JSON body, e.g. `heat` = 68, `cool` = 74, or `mode` = `auto` |
| Status | `GET /status` |
| Force away / home | `POST /presence/away`, `/presence/home` |
| Open the dashboard | **Open URLs** `http://<pi-ip>:8765/` (the token is saved in Safari after the first time) |

Unlocking only works over Tailscale, not plain home Wi-Fi. That's on purpose: the token travels unencrypted on your Wi-Fi.

## Dashboard and remote as home screen apps

Open `http://<pi-ip>:8765/home` (home controls) or `/remote` (TV remote) in Safari, paste the token once, then Share > **Add to Home Screen**. They open full screen like an app.

## Optional extras

These feed the dashboard and the PC. Skip them if you don't need them.

### Steps on the dashboard

Apple Health has no web API, so the phone sends the totals.

1. **Find Health Samples** Steps where Start Date is Today > **Calculate Statistics** Sum > **Round Number**. Name it `Today`. Same for Yesterday.
2. **Get Contents of URL** `POST /steps` with the token header and a JSON body: `today` and `yesterday` (Number). Optional: `today_mi` and `yesterday_mi` from Walking + Running Distance.
3. Automation: **App > Messages > Is Opened**, Run Immediately, Notify When Run off. Add a check at the top that stops it unless you're on your home Wi-Fi (Get Network Details), and one that limits it to once every couple hours (save the time to a file in the Shortcuts folder).

Turn on Settings > Shortcuts > Advanced > **Allow Sharing Large Amounts of Data**, and give Shortcuts read access to Steps in the Health app.

### Reminders on the dashboard

1. **Find Reminders** where Is Not Completed, sorted by due date.
2. **Repeat with Each**: Text `Title | Due Date`. Then **Combine Text** with new lines.
3. **Get Contents of URL** `POST /reminders`, JSON body `text` = the combined text.
4. Automation: **App > Reminders > Is Closed**.

### Focus to the PC

If you use [phone-link](../phone-link), the PC can hold its popups while a Focus is on. Make two automations per Focus (Do Not Disturb, Sleep): **When Turning On** posts `POST /phone/focus` with JSON `on` = true and `name` = the Focus name, **When Turning Off** posts `on` = false.

### Fix the PC link

When the iPhone drops the Bluetooth notification link to the Pi, only a Bluetooth restart on the phone brings it back. Make a shortcut **Fix PC link**: `GET /phone/link`, get the value `action`, and **If** it is `restart`: Set Bluetooth Off, Wait 3 s, Set Bluetooth On. Run it from automations like Messages Is Opened or Charger Is Connected. The Pi only says `restart` when the link is actually down, at most once per 10 minutes.

## Troubleshooting

- **401:** wrong token, or a stray space in the header. Retype it.
- **"hostname could not be found":** typo or a hidden character in the URL.
- **Works on the PC but times out on the phone:** some routers drop ECN replies to iPhones. `deploy.sh` turns ECN off on the Pi for this.
- On the Pi: `journalctl -u home-automation -f` shows each request that fails.

## Using Claude Code

- "Give me the exact Shortcuts steps for a 'Movie mode' shortcut that turns off the lights and turns on the TV."
- "Add an endpoint to pi-hub that runs a scene I define in config.yaml, then tell me how to call it from Shortcuts."
- "My steps shortcut returns 400. Here's the Pi log: ..."
- "How do I make these shortcuts work from my Apple Watch?"
