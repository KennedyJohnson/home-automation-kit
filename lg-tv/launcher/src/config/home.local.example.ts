// Copy to home.local.ts (git-ignored) to show the Home row (lights, groups, thermostat, lock) from your Pi.
// Use the TV_TOKEN from the Pi's secrets.env, not the main API token: it can't unlock the door or change presence.
export const HOME_API = {url: 'http://192.168.1.10:8765', token: 'paste-your-TV_TOKEN-here'};
