#!/bin/sh
# Keeps LG Developer Mode alive. A Dev Mode session lasts 1000 hours; when it runs out the TV turns Dev Mode off and
# deletes every sideloaded app (the launcher too). Run this daily from cron on the Pi (or any always-on machine):
#   17 4 * * * $HOME/lgtv/extend-devmode.sh
# Needs the session token in ~/lgtv/devmode_token (mode 600). See lg-tv/README.md for how to get it.
T=$(cat "$HOME/lgtv/devmode_token")
R=$(curl -s -m 30 "https://developer.lge.com/secure/ResetDevModeSession.dev?sessionToken=$T")
echo "$(date -Is) $R" >> "$HOME/lgtv/extend.log"
tail -n 60 "$HOME/lgtv/extend.log" > "$HOME/lgtv/extend.log.tmp" && mv "$HOME/lgtv/extend.log.tmp" "$HOME/lgtv/extend.log"
