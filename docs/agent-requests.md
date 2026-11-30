# What players ask DeckyDSH to do

One hundred things a player may ask from the Quick Access panel while using their
handheld, and how the agent handles each. Many come from real sessions of managing
a ROG Ally: sorting out non-Steam games and the SD card, fixing saves, deleting
leftovers. This list decided what is in the skills (`skills/`), the instructions
(`agent/instructions.md`) and the persona (`py_modules/agent_context.py`).

## What is happening right now

| # | Player says | Agent does | Skill |
|---|---|---|---|
| 1 | What is this error? | Screenshot, `steam --only dialog` for flashed messages, explain and fix | player-context |
| 2 | What do I do here? (stuck in a game) | Screenshot, identify game and place, search a guide | player-context |
| 3 | Translate what is on screen. | Screenshot, translate the text | player-context |
| 4 | Why is this game so laggy right now? | `system --since 30m --samples` next to `games`, fix or suggest settings | player-context, game-troubleshoot |
| 5 | This game froze, close it. | `now` for the running game, `stop` | player-context, steam |
| 6 | How long have I been playing? | `games` (running, today's sessions) | player-context |
| 7 | Will the battery last this session? | Battery and draw from `now` | player-context |
| 8 | What is this item / enemy / character? | Screenshot plus a wiki search | player-context |
| 9 | Save a picture of this. | Screenshot kept in the workspace | player-context |
| 10 | Tell me when the download finishes. | Watch downloads, `notify` | player-context, steam |

## Changing things inside games

| # | Player says | Agent does | Skill |
|---|---|---|---|
| 11 | How do I raise my max HP? | Research the game; save edit, config or console | game-tweaks |
| 12 | Give me more gold. | Decode the save (RPG Maker), edit, encode | game-tweaks |
| 13 | Make this game easier. | Built-in difficulty first, then tweaks | game-tweaks |
| 14 | Unlock 60 / 90 FPS. | PCGamingWiki fix, config edit | game-tweaks |
| 15 | Skip the intro videos. | Rename intro files or a launch argument | game-tweaks |
| 16 | Enable the console. | Engine-specific switch (Ren'Py, Unreal) | game-tweaks |
| 17 | Install a mod (a translation, a fix). | Official mod page, install, explain undo | game-tweaks |
| 18 | Remove the mods I installed. | Find mod files and loader, restore originals | game-tweaks |
| 19 | Change the game's language. | Config or launch option | game-tweaks |
| 20 | Change resolution / turn off motion blur. | Config file in the prefix | game-tweaks |
| 21 | Where are this game's settings? | `gamefiles.py inspect` and prefix paths | game-tweaks |
| 22 | Unlock all items / max stats. | Save edit when single-player; refuse online games | game-tweaks |

## Saves

| # | Player says | Agent does | Skill |
|---|---|---|---|
| 23 | Where are my saves for X? | `saves.py find` | game-files |
| 24 | Back up my saves. | `backup` | game-files |
| 25 | Back up all my saves. | `find` + `backup` per game | game-files |
| 26 | Go back to my earlier save. | `list`, `restore` | game-files |
| 27 | My save is gone after I moved the game. | Find the old prefix, `copy` into the new one | game-files |
| 28 | Put my PC saves on here. | Map the Windows path into the prefix, `copy` | game-files |
| 29 | Move saves from the Steam copy to my other copy. | `find` both appids, `copy` | game-files |
| 30 | Copy my saves to the SD card / USB stick. | Copy the backup archive | game-files |
| 31 | Start this game over. | Back up, then remove the save folder | game-files |
| 32 | Steam Cloud keeps overwriting my save. | Explain, turn off cloud in the game's properties | game-files, steam |

## Game folders and the SD card

| # | Player says | Agent does | Skill |
|---|---|---|---|
| 33 | Which games are on my SD card? | Library folders and `Games` on the card | game-files |
| 34 | Which non-Steam games do I have? | `shortcuts` with sizes | steam |
| 35 | Did I forget to add any games to Steam? | `unlisted` | game-files |
| 36 | Add all of them to Steam. | `add-shortcut` + Proton for .exe | game-files |
| 37 | Rename the game folders to the game names. | `mv` + `update-shortcut` | game-files |
| 38 | Rename this game in Steam. | `update-shortcut --name` | steam |
| 39 | Move these games to the SD card. | Copy, verify, delete, `update-shortcut` | game-files |
| 40 | Move this game back to internal storage. | Same, reversed | game-files |
| 41 | Delete game X completely. | Folder, shortcut, prefix, shader cache, leftovers | game-files |
| 42 | This game stopped starting after I moved it. | Fix exe and start folder | game-files |
| 43 | Copy this game from my PC / NAS. | Network share or LocalSend into `~/Games` | game-files |
| 44 | Move a Steam game to the SD card. | Steam's Move install folder, explained | game-files |

## Steam library and launching

| # | Player says | Agent does | Skill |
|---|---|---|---|
| 45 | What games do I have installed? | `games` | steam |
| 46 | What takes the most space? | `games --sort size` | steam |
| 47 | What did I play recently? | `games --sort recent` | steam |
| 48 | Start X. | `search`, `run` | steam |
| 49 | Uninstall X. | Steam's uninstall dialog | steam |
| 50 | Install X. | Steam's install dialog | steam |
| 51 | Anything downloading or waiting to update? | `downloads` | steam |
| 52 | Show FPS in X. | `edit-launch-options --before mangohud` | steam |
| 53 | Remove that launch option again. | `edit-launch-options --remove` | steam |
| 54 | Does X run well on this? | ProtonDB, Deck compatibility | game-troubleshoot |
| 55 | Turn on 24-hour clock / change this Steam setting. | Open the settings section, click the toggle | steam |
| 56 | Hide the Steam overlay in X / turn off Steam Input. | Game properties, click the toggle | steam |
| 57 | What does this Steam dialog want? Press OK. | Read the dialog, click after a yes when it changes data | steam |

## Fixing games

| # | Player says | Agent does | Skill |
|---|---|---|---|
| 58 | X will not start. | `games` (quick quits, launch errors), `game-log --grep error`, then verify / Proton | player-context, game-troubleshoot |
| 59 | X crashes after the logo. | `game-log`, Proton log, ProtonDB tips | player-context, game-troubleshoot |
| 60 | Black screen. | WineD3D, `-dx11`, other Proton | game-troubleshoot |
| 61 | Stutters. | Shader compile, heat, FPS cap | game-troubleshoot |
| 62 | No sound in X. | Output device, in-game setting | game-troubleshoot |
| 63 | Controller does not work in X. | Steam Input per game | game-troubleshoot |
| 64 | Videos in X are black or missing. | GE-Proton (codecs) | game-troubleshoot |
| 65 | Use GE-Proton for X. | ProtonPlus, `set-compat-tool` | game-troubleshoot |
| 66 | Can I play X online here? | Anti-cheat status | game-troubleshoot |
| 67 | Reset X's Proton prefix. | Back up saves, move prefix aside, restore saves | game-troubleshoot |
| 68 | The emulator game runs badly. | Emulator settings from its wiki | game-tweaks |

## Storage

| # | Player says | Agent does | Skill |
|---|---|---|---|
| 69 | Storage is full. | Measure, propose five safe items, delete on yes | storage-cleanup |
| 70 | How much space is left? | `status.py disks` | device |
| 71 | Clear leftovers of uninstalled games. | `leftovers` | storage-cleanup |
| 72 | Clear shader caches. | Per game, after explaining the cost | storage-cleanup |
| 73 | Remove apps' leftover data. | Find by name in `~/.config`, `~/.local/share` | storage-cleanup |
| 74 | Tidy my Downloads folder. | Propose, move, trash not delete | storage-cleanup |
| 75 | Delete old backups. | List with sizes, delete on yes | storage-cleanup |

## Device and settings

| # | Player says | Agent does | Skill |
|---|---|---|---|
| 76 | Battery health? | Full vs design capacity, cycles | device |
| 77 | Is it overheating? | Temperatures, fans | device |
| 78 | Why is it slow? | CPU, memory, processes | device |
| 79 | Is anything wrong with my handheld? | Disks, battery, heat, errors | device |
| 80 | Update the system. | Where to update (SteamOS) or `ujust update` (Bazzite) | device |
| 81 | Why did it crash last time? | Last boot's journal | device |
| 82 | Volume to 30%. | `wpctl` | device |
| 83 | Use my headphones. | Switch the default output | device |
| 84 | Pair my earbuds / controller. | `bluetoothctl` | device |
| 85 | Which Wi-Fi am I on? Connect to X. | `nmcli` | device |
| 86 | Test my internet. | Download speed, ping | device |
| 87 | Lower the brightness. | `brightness` | steam |
| 88 | Battery saver mode. | Power profile or Quick Access | device |
| 89 | Switch to desktop mode. | `steamos-session-select` after warning | device |
| 90 | Sleep / restart / shut down. | Through Steam, after a yes | steam |
| 91 | What is my user name / SD card path? | `whoami`, mounts | device |

## Apps and sharing

| # | Player says | Agent does | Skill |
|---|---|---|---|
| 92 | Install a browser / Discord. | User Flatpak, add to Steam | device |
| 93 | Install an emulator. | Flathub id, add to Steam | device |
| 94 | Uninstall an app and its data. | `flatpak uninstall`, `~/.var/app/<id>` | device |
| 95 | Update my apps. | `flatpak update` | device |
| 96 | Play my Epic / GOG games. | Heroic, add to Steam | device |
| 97 | Run this AppImage / .exe. | `add-shortcut`, Proton for .exe | device |
| 98 | Which Decky plugins do I have? | `~/homebrew/plugins` | device |
| 99 | A plugin stopped working. | Its log, the loader log | device |
| 100 | Send these screenshots to my phone / PC. | LocalSend or a temporary local share | game-files |
