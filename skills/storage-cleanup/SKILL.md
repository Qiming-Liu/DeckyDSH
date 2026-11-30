---
name: storage-cleanup
description: Find what fills the handheld's storage and free space safely - game sizes, shader caches, Proton prefixes left by uninstalled games, download leftovers, Flatpak runtimes, logs, trash, big files in Downloads.
whenToUse: The player says storage is full, asks what takes space, wants to free space or clean up, or a download or update fails for lack of space.
---

# Storage cleanup

Measure first, then propose, then delete only what the player approves.

## 1. Measure

1. Free space per drive: `python3 <device>/scripts/status.py disks`.
2. Games by size: `python3 <steam>/scripts/library.py games --sort size`.
3. Steam caches: `library.py caches`; leftovers of uninstalled games:
   `library.py leftovers`.
4. Everything else in home, biggest first:
   `du -xh --max-depth=2 ~ 2>/dev/null | sort -rh | head -25`.
5. Other usual suspects:
   - Flatpak unused runtimes: `flatpak uninstall --unused` lists them before asking.
   - Journal: `journalctl --disk-usage`.
   - Trash: `du -sh ~/.local/share/Trash`.
   - Caches: `du -sh ~/.cache`.
   - Downloads: `ls -lhS ~/Downloads | head`.
   - Steam crash dumps and logs: `du -sh ~/.local/share/Steam/logs ~/.local/share/Steam/dumps`.

`<steam>` and `<device>` are the sibling skill folders next to this one.

Stop measuring once the big items are known: a handful of commands is enough.

## 2. Propose

Give the five largest safe items at most, one line each with its size and cost,
then ask which to delete. Only these kinds of items may be proposed:

| Item | Safe? | Cost of deleting |
|---|---|---|
| Shader cache of an installed game | Yes | Stutter on the next run while Steam rebuilds it. |
| Shader cache of an uninstalled game | Yes | None. |
| Proton prefix (`compatdata/<id>`) of an uninstalled game | Only after backing up saves | Its local saves and settings, unless Steam Cloud has them. |
| `steamapps/downloading`, `steamapps/temp` | When no download runs | A paused download restarts. |
| Unused Flatpak runtimes | Yes | None. |
| Trash, `~/.cache` | Yes | Apps rebuild caches. |
| Steam `logs` and `dumps` | Yes | Old crash reports. |
| Journal over 100 MB | Yes (`sudo journalctl --vacuum-size=100M`) | Older logs. |
| Uninstalling a game | Ask | Re-download; use Steam's dialog (`steam` skill, `steamclient.py uninstall`). |

Never propose, even when large:

- Proton, Steam Linux Runtime and Steamworks Redistributables apps: Steam needs them
  and reinstalls them itself.
- Steam's own folders: `package`, `appcache`, `config`, `steamrt*`, `ubuntu12_*`,
  `steamui`, `userdata`, and `compatdata/0` (Steam's shared prefix).
- Prefixes under `compatdata/<id>` where `<id>` is a Proton or runtime app, or that
  `library.py leftovers` does not list.
- Decky (`~/homebrew`), other plugins' data, and anything the player made (games
  outside Steam, documents) unless they ask about that folder by name.

## 3. Delete

- Only what the player picked. Never delete a Proton prefix of an installed game,
  anything under `steamapps/common` by hand, or anything in Steam's `userdata`.
- Back up saves first for any prefix (`game-files` skill).
- Prefer moving personal files to the trash (`gio trash <path>`) over `rm`, so the player
  can recover them.
- Close the game before touching its shader cache or prefix.
- Report the space freed with a second `status.py disks`.

## Moving games to an SD card

Steam does this itself: game Properties > Installed Files > Move install folder.
Explain the steps; do not move game folders by hand.
