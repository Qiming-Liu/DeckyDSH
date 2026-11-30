---
name: game-files
description: Game folders and saves on disk - where games live (internal, SD card), non-Steam games not yet in Steam, renaming and moving games between internal storage and the SD card, removing a game completely, copying games from a PC; and saves - find them, back them up, restore, and move saves to where a game reads them.
whenToUse: The player asks which games are on the device or SD card, to add, rename, move or delete a game folder, why a non-Steam game stopped starting after a move, where saves are, to back up or restore saves, to put saves in the right place (after a move, a reinstall, from a PC, between two copies), or before anything that could lose progress.
---

# Game files

Steam commands below are from the `steam` skill (`library.py`, `steamclient.py`).
Saves use `scripts/saves.py` (run with `python3`, prints JSON).

## Where games are

- Internal: `~/Games`, sometimes `~/Downloads` or `~/games`.
- SD card: `/run/media/deck/<label>` (older SteamOS) or `/run/media/<label>`;
  Steam games in `<card>/steamapps/`, loose games usually in `<card>/Games`.
- A non-Steam game is a folder plus a Steam shortcut pointing at a program in it.
  Every move or rename of the folder is followed by `update-shortcut`, or it stops
  starting.

## Games not in Steam yet

`library.py unlisted` lists folders no shortcut starts, with sizes and candidate
programs. Pick the real game program (not launchers, crash reporters or setup), then
`add-shortcut "<Game Name>" <program>`, and for a Windows `.exe`
`set-compat-tool <appid> proton_experimental`. Use the real title (check the web when
the folder name is cryptic).

## Rename or move a game

1. The game must not be running; for a move, check free space on the target.
2. Rename: `mv "<old>" "<new>"`. Move: `cp -a "<src>" "<dest parent>/"`, compare
   `du -s --apparent-size` on both, delete the source only when they match. Large
   games take minutes; say so, and `notify` when done.
3. `update-shortcut <appid> --exe "<new program>" --start-dir "<new folder>"`, plus
   `--name "<title>"` when the Steam name should change. Launch options that mention
   the old path need `edit-launch-options` too.
4. Saves in the Proton prefix (`compatdata/<appid>`) stay where they are.
5. Steam games: Steam's own Move install folder (Properties > Installed Files); never
   move `steamapps` content by hand.

## Remove a non-Steam game completely

Ask first, listing what goes and its size: the folder; the Steam entry
(`remove-shortcut`); its prefix `compatdata/<appid>` (back up saves first) and
`shadercache/<appid>`; leftover settings of the game or its launcher in `~/.config`,
`~/.local/share`, `~/.cache`; artwork `userdata/<id>/config/grid/<appid>*`. Report the
space freed.

## Games from another computer

The player shares a folder from the PC (`smb://<pc>/<share>`, mounted with `gio mount`
in Desktop Mode) or sends files with LocalSend (Flatpak `org.localsend.localsend_app`).
Copy into `~/Games` or the card's `Games`, then add to Steam as above.

## Saves (saves.py)

Backups go to the workspace's `save-backups` folder as `<appid>-<name>-<date>.tar.gz`,
with the original paths inside.

| Command | Effect |
|---|---|
| `find <appid> [--name "<game or studio>"]` | Candidate save folders in the Proton prefix (`AppData`, `Documents`, `Saved Games`), the Steam Cloud copy, and with `--name` native folders in `~/.local/share`, `~/.config`, `~/.var/app`; each with files, size, last change. |
| `backup <appid> <folder>... [--label "<name>"]` | Archive the folders. |
| `list` | Backups made so far. |
| `restore <archive>` | Put a backup back; what is there now is archived first. |
| `copy <appid> <from> <to>` | Copy saves to where the game reads them; the destination is archived first. |

Picking the folder: the one named after the game or studio whose change time matches
when the player last played. Ignore trainer, crash-reporter and engine cache folders.
When unsure, look inside or search "<game> save location PCGamingWiki"; its Windows
paths map into `compatdata/<appid>/pfx/drive_c/users/steamuser/...`. Back up whole
game folders, not single files.

### Saves in the wrong place

A moved or reinstalled non-Steam game gets a new appid and an empty prefix; the
player may also switch between a Steam and a non-Steam copy, or bring saves from a PC.

1. Where the game reads saves now: start it once to the title screen, close it, then
   `find <appid>` and pick the folder that just changed (or PCGamingWiki's path).
2. Where the old saves are: `find` on the old appid, `leftovers` for prefixes of
   removed shortcuts, a USB or network folder, or the PC path mapped into the prefix.
3. `copy <appid> <old folder> <new folder>`, matching levels (the folder that holds
   the save files).
4. Ask the player to load it in game.

### Rules

- Back up before anything that can lose progress, without being asked.
- Restore or copy only while the game is not running (`steamclient.py running`).
- Steam Cloud may put the cloud copy back at the next launch. When the restored save
  should win, turn Steam Cloud off for that game in its properties (`ui.py go
  properties <appid>`, then its Steam Cloud toggle) after the player's yes.
- To keep a backup elsewhere (SD card, USB drive), copy the archive file.
