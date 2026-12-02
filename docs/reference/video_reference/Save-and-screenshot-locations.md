# Where Steam games put screenshots & saves (on this PC)

Captures and save data from a Steam game are scattered across several places —
they are almost never all in one folder. Below are the confirmed locations for
**Ghost of Tsushima Director's Cut** (Steam app id `2215430`), followed by the
general patterns that apply to other Steam games.

Two Steam IDs show up in these paths:
- **SteamID3** `88574590` — used in the `userdata` path.
- **SteamID64** `76561198048840318` — used by the game's own save folder.

## Ghost of Tsushima Director's Cut — confirmed

| What | Location |
|------|----------|
| **Steam overlay screenshots** (F12) | `C:\Program Files (x86)\Steam\userdata\88574590\760\remote\2215430\screenshots\` — `.jpg`, filenames like `20260716184415_1.jpg` |
| **NVIDIA app captures** (Alt+F1) | `D:\QuickTransfer\Game Captures\Ghost of Tsushima Directors Cut\` — `.jxr` (HDR) or `.png` (SDR); this is a user-set folder in the NVIDIA app |
| **Save games** | `C:\Users\wolfr\Documents\Ghost of Tsushima DIRECTOR'S CUT\76561198048840318\` — `auto.sav`, `manual_00NN.sav`, `backup_0N.sav` |
| **Settings / config / crash reports** | `C:\Users\wolfr\AppData\Roaming\Sucker Punch Productions\Ghost of Tsushima DIRECTOR'S CUT\` (`user.pso`, `crs\`) |
| **In-game Photo Mode exports** | `C:\Users\wolfr\Documents\Ghost of Tsushima DIRECTOR'S CUT\Screenshots\` (empty unless you save from Photo Mode) |
| **Steam Cloud sync manifest** | `steam_autocloud.vdf` inside the save folder above |
| **Game install** | `D:\SteamLibrary\steamapps\common\Ghost of Tsushima DIRECTOR'S CUT\` |

> Note: the `.jxr` HDR screenshots won't thumbnail in Explorer and most apps
> can't open them — convert them with `jxr_to_sdr.py` (see
> `HDR-JXR-to-SDR.md`).

## Screenshots — general Steam patterns

- **Steam overlay (F12):**
  `Steam\userdata\<SteamID3>\760\remote\<appid>\screenshots\`
  The `760` is Steam's built-in screenshot app; every game gets an `<appid>`
  subfolder. View them via Steam → **View → Screenshots**.
  (On this PC Steam lives at `C:\Program Files (x86)\Steam\`.)
- **NVIDIA app / GeForce Experience (Alt+F1):** a user-configured folder —
  default is `%USERPROFILE%\Videos\<Game Name>\`. Here it's redirected to
  `D:\QuickTransfer\Game Captures\`. HDR → `.jxr`, SDR → `.png`.
- **Xbox Game Bar (Win+Alt+PrtScn):** `%USERPROFILE%\Videos\Captures\`.
- **Some games' own screenshot key:** often `Documents\<Game>\` or the install
  folder.

## Save games — general Steam patterns

Steam games don't have one standard save location. Common spots (check these
first when hunting for a game's saves):

1. `%USERPROFILE%\Documents\<Publisher or Game>\`  ← very common
2. `%APPDATA%\<Publisher or Game>\`  (`C:\Users\<you>\AppData\Roaming\...`)
3. `%LOCALAPPDATA%\<Game>\`  (`...\AppData\Local\...`)
4. `%LOCALAPPDATA%Low\<Publisher>\<Game>\`  (Unity games, `AppData\LocalLow`)
5. **Steam Cloud / Steam userdata:**
   `Steam\userdata\<SteamID3>\<appid>\` — cloud-synced saves and per-user
   config for games that use Steam Cloud (distinct from the `760` screenshots
   folder).
6. Inside the install dir: `steamapps\common\<Game>\` (older / DRM-free games).

Handy references:
- **PCGamingWiki** (`pcgamingwiki.com`) lists the exact save/config path and
  cloud status per game — the fastest way to find any game's save location.
- Find your **SteamID3** by browsing `Steam\userdata\` — the numeric folder(s)
  there. Convert to/from SteamID64 with `steamid.io` if needed.
- To find a specific game's `<appid>`, check its Steam store URL
  (`store.steampowered.com/app/<appid>/`) or SteamDB.

## Quick backup tip

For GoT specifically, the two things worth backing up are the **save folder**
(`Documents\Ghost of Tsushima DIRECTOR'S CUT\76561198048840318\`) and your
**captures** (`D:\QuickTransfer\Game Captures\`). Screenshots in the Steam
`userdata\...\760\...` folder are also uploaded to Steam Cloud, so they're
recoverable from the Steam website / another PC even if this drive is lost.
