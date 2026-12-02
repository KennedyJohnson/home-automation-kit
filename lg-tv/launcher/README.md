# webOS Launcher, Apple TV edition

An Apple TV-style home screen for LG webOS TVs. Fork of [partridgeworks/webos-launcher](https://github.com/partridgeworks/webos-launcher), restyled after tvOS.

![Home screen with the top shelf](docs/home.png)

- **Top shelf**: the focused app's artwork fills the top, blurred, with its name in large type.
- **Grid**: wide rounded icons, five to a line. Only the focused icon shows its name.
- **Order**: your apps, then Live TV and HDMI inputs, then LG's home and Settings.
- **Fast on TV hardware**: only transforms and opacity animate; the blur is baked once per app.
- Inter Display type.
- A plain app in its own sandbox: no root, no background service.

![Scrolled down to the sources](docs/home-scrolled.png)

> Shared as-is. The original's design and most of the plumbing (catalogue, inputs, Settings, packaging) are by its authors.

## Using it

| Where | Key | Does |
|---|---|---|
| Home | Up / Down | Move between lines |
| Home | Left / Right | Move along a line |
| Home | OK | Open the app or input |
| Settings | OK | Add or remove an app/source |
| Settings | Hold OK (or **Re-order** button) | Enter/leave re-order mode |
| Re-order mode | OK, arrows, OK | Pick up a tile, move it, put it down |
| Re-order mode | Back | Cancel the move / leave re-order mode |
| Settings | Back | Return home |

- The Magic Remote pointer is hidden on open. Shake the remote to show it.
- The launcher does not take over the HOME button. On a rooted TV, map a button to it with [LG Input Hook](https://github.com/Simon34545/lginputhook) (app ID `works.partridge.webos-launcher`).

## Install

See [../README.md](../README.md) for installing it in LG Developer Mode with the webOS CLI, and for keeping Developer Mode alive.

## Build

Needs Node 18+.

```sh
npm install
npm run build      # type-check, then build dist/
npm run package    # dist/ -> build/works.partridge.webos-launcher_<version>_all.ipk
```

To install on a rooted TV over SSH, copy `tv.env.example` to `tv.env` (git-ignored) and set `TV_HOST` to an ssh alias or `root@<tv-ip>`. Then:

```sh
npm run install:tv   # copy the ipk over SSH, install, launch
npm run deploy       # build + package + install:tv
```

`npm run dev` serves the UI in a desktop browser with sample data, for layout work without a TV.

## Which apps appear

- webOS 6 does not let a sideloaded app list installed apps or read their icons.
- So the launcher ships a catalogue ([src/config/catalog.ts](src/config/catalog.ts)) with icons in [public/icons/apps/](public/icons/apps/).
- It shows only entries the TV reports as installed. Apps without an icon get a name tile.
- To add apps or change the default row without editing tracked files, copy [src/config/catalog.local.example.ts](src/config/catalog.local.example.ts) to `src/config/catalog.local.ts` (git-ignored) and rebuild.

### Option: live app list via Homebrew Channel (off by default)

*Settings > Options > Live app list via Homebrew Channel.*

- Needs a rooted TV with the [Homebrew Channel](https://github.com/webosbrew/webos-homebrew-channel).
- Reads the full installed-app list and real icons instead of the catalogue.
- **The commands run as root.** The launcher sends only fixed commands. Icon paths are validated and shell-quoted, and app IDs never reach the shell.
- Without the Homebrew Channel it says so and uses the catalogue.

## Compatibility

- Original tested on an LG OLED C1 (webOS 6.5, rooted, Homebrew Channel 0.7.3).
- This fork tested on an unrooted LG 65" TV in Developer Mode.
- Everything else is untested. Newer webOS should work; older (5 and earlier) is unknown.
- Only the UK app IDs in the catalogue were checked on a real TV. Wrong IDs are skipped.

## Notes for developers

- **Chrome 79 target.** [vite.config.ts](vite.config.ts) builds one classic IIFE script. No `?.` / `??`, no flex `gap`, `inset` or `aspect-ratio` in CSS. CI fails if ES2020 syntax slips in.
- **Luna calls used:** `applicationManager/launch`, `applicationManager/getAppLoadStatus`, `eim/getAllInputStatus`.
- **Denied to web apps on webOS 6:** `listLaunchPoints`, `listApps`, `getAppInfo`, `getForegroundAppInfo`.
- **Pointer:** hidden with `webOSSystem.setCursorHidden(true)` when the app comes to the front.
- **Debugging:** dev-mode or rooted TVs expose the web inspector on port 9998.

## Project layout

```
src/
  config/      constants and the app catalogue
  theme/       design tokens and stylesheet
  lib/         Luna bridge, launching, inputs, storage, pointer, icon colours
  hooks/       remote keys, OK press/hold
  components/  Grid, Tile, OptionList, Glyph, Toast
  screens/     Home, Settings
  app.tsx      state, data loading, wiring
scripts/       package.sh, install.sh, gen-manifest.mjs
public/        appinfo.json, icons, licence texts
```

## Licence and credits

- Code: [MIT](LICENSE). Bundled Preact (MIT) and Inter (SIL OFL 1.1): see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
- App and input icons in `public/icons/` belong to their owners and are not MIT. They are included only to show recognisable tiles. Rights holders can ask for removal via an issue.
- Not affiliated with LG, Apple or any app publisher. Apple TV and tvOS are trademarks of Apple Inc.
- Written with AI assistance (Claude Code), directed, tested and reviewed by a human on a real TV.
