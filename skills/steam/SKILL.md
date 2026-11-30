---
name: steam
description: Everything about Steam on this handheld - read the library from disk (installed games, sizes, playtime, Proton, non-Steam shortcuts, a game's folders, leftovers, updates), control the running client (launch or quit games, install/uninstall/verify, launch options, Proton version, add or change non-Steam games, brightness, sleep/restart, a toast), and read or click Steam's own menus, settings and dialogs.
whenToUse: The player asks what is installed, what takes space or what they played; wants a game started, stopped, installed, uninstalled, verified, renamed or added to Steam; wants launch options, Proton, brightness or power changed; or wants a Steam setting, a game's properties or a Steam dialog handled. Also whenever another task needs a game's appid or folders.
---

# Steam

Three scripts, run with `python3`, all printing JSON:

- `scripts/library.py` reads Steam's files on disk. Read-only; works without Steam.
- `scripts/steamclient.py` calls the running Steam client's own API through its local
  debugging port (127.0.0.1:8080, kept open by Decky).
- `scripts/ui.py` reads and clicks Steam's Game Mode window, as the player would.

Always find the appid first (`library.py find` or `steamclient.py search`). Speech
recognition misspells game names: match loosely, and ask when two games fit.

## Library (library.py)

| Command | Answers |
|---|---|
| `games [--sort recent\|size\|name] [--all]` | Installed games; `--all` adds Proton and runtimes. |
| `find <name or appid>` | Installed games and non-Steam shortcuts matching a name. |
| `paths <appid>` | Install folder, Proton prefix, shader cache, workshop, Steam Cloud copy, screenshots. |
| `shortcuts` | Non-Steam games: name, exe, start folder, launch options. |
| `unlisted` | Game folders in `~/Games`, Downloads and SD cards that no shortcut starts. |
| `leftovers` / `caches` | Prefixes and shader caches of removed games; cache totals per library. |
| `compat-tools` | Installed Proton versions and per-game overrides. |
| `downloads` / `accounts` | Games waiting to download or update; Steam accounts. |

Libraries include SD cards (`library` in each result). Non-Steam appids are above
2^31; their prefix is `compatdata/<that id>`. Say times as dates and sizes in GB.

## Control (steamclient.py)

| Command | Effect |
|---|---|
| `search <text>` / `info <appid>` | Apps by name, installed or not; one app's launch options, Proton, playtime, Deck compatibility (0 unknown, 1 unsupported, 2 playable, 3 verified). |
| `running` / `run <appid>` / `stop <appid>` | Games running; launch; force-quit (unsaved progress is lost). |
| `install` / `uninstall` / `verify <appid>` | Open Steam's install or uninstall dialog (the player confirms); verify files. |
| `edit-launch-options <appid> [--before X] [--after=Y] [--remove Z]` | Add or remove parts, keeping the rest. `--before` for variables and wrappers (`PROTON_LOG=1`, `mangohud`), `--after=-dx11` for game arguments, `--remove` exact text. |
| `set-launch-options <appid> "<all>"` | Replace everything; only to restore a value shown earlier. |
| `set-compat-tool <appid> <tool>` | Force `proton_experimental`, `proton_11`, `GE-Proton10-25`...; `""` restores the default. |
| `add-shortcut "<name>" <exe> [--start-dir D] [--options O]` | Add a program or .exe as a non-Steam game; prints its appid. |
| `update-shortcut <appid> [--name N] [--exe P] [--start-dir D] [--options O]` | Rename it or point it at a moved folder. |
| `remove-shortcut <appid>` | Remove a non-Steam game from the library (files stay). |
| `brightness <0-100>` / `suspend` / `restart` / `shutdown` | Screen and power. |
| `notify "<title>" "<body>"` | A toast, for the end of a long job. |

- Never retype launch options; edit them, and undo with the opposite flag. Other
  tools write quotes and backslashes there that break when copied.
- Useful options: `PROTON_LOG=1 %command%` (log in `~/steam-<appid>.log`),
  `PROTON_USE_WINED3D=1`, `mangohud %command%`, `gamemoderun %command%`, `-dx11`.
- Changes apply at once. Never edit `localconfig.vdf`, `config.vdf` or `shortcuts.vdf`
  while Steam runs; Steam overwrites them.

## Steam's menus (ui.py)

For what has no command above: a Steam setting, a toggle in a game's properties
(Steam Cloud, overlay, Steam Input), a dialog Steam opened, a menu the player is
stuck in. Output: `page` (route), `dialog` (its text or `null`), `page_text`, and
`items` with `text`, `kind` (`button`, `tab`, `checkbox`, `field`, `menuitem`...),
`on` for toggles, `focused`, `offscreen`. With a dialog open, `items` are its items.

| Command | Effect |
|---|---|
| `screen` | What is open now. |
| `click "<text>" [--exact] [--index N]` | Click the item showing this text; a toggle flips. Prints the screen after. |
| `go <where>` | `home`, `library`, `downloads`, `store`, `settings [section]` (`display`, `audio`, `cloud`...), `game <appid>`, `properties <appid>`, or a `/path`. |
| `back` | Cancel the open dialog or menu, else go back a page. |
| `type "<text>" [--field "<label>"] [--enter]` | Fill a text field. |

- Check each click's result in the printed screen; undo a toggle by clicking again.
- Labels follow Steam's language: match the words in `items`.
- The page changes behind this chat; to show the player something, tell them to
  close the panel. Leave them where they were after only looking something up.

## Rules

- `stop`, `uninstall`, `restart`, `shutdown`, `suspend`, and clicking Uninstall,
  Delete, Remove, Reset, Sign Out, Purchase or Send need the player's yes first,
  unless they asked for exactly that.
- Never touch account, password, Family, payment or Steam Guard settings, and never
  accept agreements for the player.
- If the debugging port is closed, Steam is not running or Decky is not loaded; say
  so instead of editing Steam's files by hand.
