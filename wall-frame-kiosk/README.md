# Wall frame kiosk

Turns a Skylight photo frame into a wall display for the Pi's dashboard: clock, weather, calendar, photos and tap-to-toggle home controls. The Skylight app and its cloud get turned off, so the frame only talks to your Pi.

It's a tiny Android app (one WebView, no Gradle) that sets itself as the frame's home screen and loads `http://<pi>:8765/frame`.

## What it does

- Full-screen dashboard that follows rotation (portrait on a shelf, landscape on a wall).
- Screen schedule: the Pi tells the frame when to sleep. On only during the hours in `frame.screen` in `config.yaml`, and only while you're home.
- Tap tiles to toggle lights, adjust the thermostat, lock the door (never unlock).
- Updates itself over Wi-Fi from the Pi when you deploy a new build.
- Reloads itself if the page stalls, retries when the Pi is down.

## What you need

- A **Skylight Frame** (tested on the 10" model 100-FRM: Rockchip RK3126C, Android 7.1.2, 1280x800). Other cheap Android frames and tablets should work as long as you can install an APK. Sideloading may void the frame's warranty.
- A micro-USB data cable and `adb` (Android platform-tools).
- To build: JDK 17, Android build-tools 34 and platform 34 (from the Android SDK command line tools).
- The [Pi hub](../pi-hub) running, and its `FRAME_TOKEN`.

## Setup

1. **Build** the APK:
   ```bash
   TOOLS=~/path/to/your/tools bash build.sh   # or set ANDROID_HOME and JAVA_HOME
   ```
   The first build makes a signing key at `~/.android/framekiosk.keystore`. Keep it: updates have to be signed with the same key.

2. **Connect the frame.** On the Skylight, the micro-USB port on the back is a data port and `adb` shows it as already authorized with root. No exploit needed (credit to [khevans.com](https://khevans.com/2024/01/20/skylight.html) for figuring that out).
   ```bash
   adb devices
   ```

3. **Back up and turn off the Skylight apps** (all reversible, see Undo):
   ```bash
   adb shell pm disable skylight.watchdog     # first: it relaunches and updates the app
   adb shell pm disable com.skylight
   adb shell pm disable skylight.keyboard
   adb shell setprop persist.sys.timezone America/New_York   # your time zone
   ```
   Optional: block the Skylight cloud in `/system/etc/hosts` (`adb remount` first, keep a copy as `hosts.orig`), or just block the frame in Pi-hole and your router (see [privacy](../privacy)).

4. **Install and point it at your Pi:**
   ```bash
   adb install -r build/framekiosk.apk
   adb shell am start -n com.example.framekiosk/.MainActivity --es url http://<pi-ip>:8765/frame
   adb shell settings put system screen_off_timeout 60000
   ```
   Paste the `FRAME_TOKEN` when the page asks. Only home network and Tailscale addresses are accepted as the URL.

5. **Silent updates (optional).** Run `./make-system-app.sh` once with the frame on USB. After that, bump `VERSION_CODE` in `build.sh`, build, and run `pi-hub/deploy.sh`. The frame picks up the new version within 6 hours. Without this step, Android shows an Install button on the frame.

Leave network adb off. On this frame it would be unauthenticated root.

## Using it

- Hold two fingers still on the screen for 2 seconds to get out to Android settings. It comes back to the dashboard after 2 minutes.
- Change the URL: run the `--es url ...` command again. Force a reload: `--ez reload true`.

## Undo

```bash
adb shell pm enable skylight.keyboard && adb shell pm enable com.skylight && adb shell pm enable skylight.watchdog
adb uninstall com.example.framekiosk
# if you edited hosts: adb remount && adb shell cp /system/etc/hosts.orig /system/etc/hosts
adb reboot
```

## Using Claude Code

- "Walk me through building the kiosk APK on my machine. I have Android Studio installed already."
- "I have a Fire HD 8 instead of a Skylight. What do I change to use it as the wall frame?"
- "Change the package name from com.example.framekiosk to my own."
- "The frame shows a blank page. Help me debug it with adb logcat."
