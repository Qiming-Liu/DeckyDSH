---
name: game-tweaks
description: Change things inside a single-player game for the player - more HP, gold or items, easier difficulty, unlocked FPS or resolution, skipped intros, mods - by researching the game and then editing its config, its save (RPG Maker MV/MZ saves included), enabling its console, or installing a mod.
whenToUse: The player asks how to change a value or rule in a game ("raise max HP", "more money", "make it easier", "unlock 60 FPS", "skip the intro", "install a mod", "enable the console", "cheat"), or asks where a game's settings are.
---

# Game tweaks

Goal: the player says what they want changed; you find the safest way that works
for this exact game, do it, and say how to undo it.

## 1. Which game, which copy

- Get the game from the request, or from what is running or on screen (`player-context`
  skill, `now`). Find its folder (`steam` skill, `library.py find` / `paths`; non-Steam
  games: the shortcut's `exe` and `start_dir`).
- Inspect it: `python3 scripts/gamefiles.py inspect <game folder>` names the engine and
  lists config and save-like files, newest first.

## 2. Research before touching anything

Search the web for the game plus the request, in English and in the player's
language: "<game> max HP edit", "<game> save editor", "<game> console commands",
"<game> cheat", "<game> ini tweaks", "<game> mod". Good sources: PCGamingWiki
(config and save paths, FPS and resolution fixes), the game's Steam Community
guides, Nexus Mods, the game's wiki and Reddit. Prefer, in this order:

1. A built-in option (difficulty, assist mode, accessibility settings). Tell the player
   where it is; nothing to edit.
2. A built-in console or debug command the community documents.
3. A config file setting (`.ini`, `.cfg`, `.json`, Unity PlayerPrefs).
4. Editing the save.
5. A mod or community fix.
6. A memory trainer or Cheat Engine table, last: run on Proton and easy to break.

## 3. By engine

- **RPG Maker MV / MZ** (saves `www/save/*.rpgsave`, `save/*.rmmzsave`): back up, then
  `gamefiles.py decode <save>` writes `<save>.json`; edit values there (party stats in
  `actors._data[n]`: `_hp`, `_mp`, `_paramPlus` adds to `[maxHP, maxMP, ATK, DEF, MAT,
  MDF, AGI, LUK]`; gold `party._gold`; items `party._items {id: count}`), then
  `gamefiles.py encode <save>.json <save>`. It keeps a `.bak` and checks the result.
  Close the game first; load the save in game to see it.
- **Ren'Py**: enable the console by writing `init 999 python:\n    config.console = True`
  into `game/zz_console.rpy`; in game press Shift+O (Steam keyboard: Steam + X) and
  type e.g. `money = 9999` after finding the variable name with `dir()` or the game's
  `.rpy` scripts. Remove the file to undo.
- **Unity**: settings often in PlayerPrefs. For Windows games under Proton they are in
  the prefix's registry, `compatdata/<appid>/pfx/user.reg`, section
  `[Software\\<Company>\\<Product>]` (values are hex `dword` or `hex:` strings). Saves
  in `AppData/LocalLow/<Company>/<Product>` are often JSON or Easy Save (`.es3`, may be
  encrypted). Mono games (`Assembly-CSharp.dll`) can take BepInEx mods.
- **Unreal**: config in the prefix under
  `AppData/Local/<Game>/Saved/Config/Windows*/` (`Engine.ini`, `GameUserSettings.ini`);
  FPS caps, resolution and post-processing go there. Saves `.sav` are binary; use a
  community save editor only if one exists.
- **GameMaker / Godot / custom**: research first; many store saves as INI or JSON.
- **Native Linux games**: configs under `~/.config/<game>`, `~/.local/share/<game>`.

## 4. Rules

- Single-player only. Refuse to modify online or competitive games and anything with
  anti-cheat (bans); say why.
- Back up before every edit: saves with the `game-files` skill, a single file with
  `cp file file.bak-<date>`. The game must be closed while you edit its files (`steam` skill,
  `running`).
- Change the smallest thing that does what the player asked; keep values plausible
  (raising max HP to 9999 can break balance or overflow; say so and offer a middle value).
- Mods: download only from the mod's official page or Nexus/Thunderstore/GitHub
  releases, into the workspace first; tell the player what it is before installing.
  Nexus downloads need the player's account; give them the page instead of logging in.
- After the change, say exactly what changed, how to see it in game, and how to undo it.
