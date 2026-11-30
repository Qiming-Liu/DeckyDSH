---
name: game-troubleshoot
description: Fix a game that will not start, crashes, shows a black screen, stutters, has no sound, does not see the controller, or fails online/anti-cheat - using ProtonDB, Proton logs, Proton version switches, file verification and prefix resets.
whenToUse: The player says a game does not work, crashes, freezes, stutters, runs badly, has audio, video, controller or online problems, or asks whether a game runs on the handheld.
---

# Game troubleshooting

Work from cheap and reversible to expensive. Change one thing at a time and ask
the player to try the game after each step.

## 0. Facts first

1. appid and current setup: `steam` skill, `steamclient.py info <appid>` (launch options,
   forced Proton, Deck compatibility). Native Linux games have no Proton.
2. What others report:
   `curl -s https://www.protondb.com/api/v1/reports/summaries/<appid>.json`
   (`tier`: platinum, gold, silver, bronze, borked). For tips, search the web for
   "<game> protondb" or "<game> steam deck".
3. Anti-cheat games: check https://areweanticheatyet.com for the game; "Denied" or
   "Broken" cannot be fixed on this device.

## 1. Will not start, crashes, black screen

0. See what happened first: `player-context` skill, `games --since 2h --appid <appid>`
   (`quit_within_a_minute`, `launch_error`), then `game-log <appid> --grep error`.
   The game's own log often names the cause before any change is needed.
1. Verify files: `steamclient.py verify <appid>` (`steam` skill).
2. Switch Proton: list installed ones (`library.py compat-tools`), then
   `set-compat-tool <appid> proton_experimental`, or the newest GE-Proton if one is
   installed. Revert with `""` when it does not help.
3. Collect a log: `edit-launch-options <appid> --before PROTON_LOG=1`, ask the
   player to start the game once, then read `~/steam-<appid>.log` (look at the last
   errors: `grep -n -i -E "err:|exception|fatal" ~/steam-<appid>.log | tail -40`).
   Remove it afterwards with `--remove PROTON_LOG=1`.
4. Common fixes through `edit-launch-options`: `--before PROTON_USE_WINED3D=1` (old
   DirectX games), `--after=-dx11` or `--after=-vulkan` (engines with a switch),
   `--before PROTON_NO_ESYNC=1 --before PROTON_NO_FSYNC=1` (random freezes).
5. Missing video codecs or launcher problems often need GE-Proton. Installing it:
   ProtonPlus or ProtonUp-Qt from Flatpak (`device` skill); they install
   into `~/.local/share/Steam/compatibilitytools.d`. Steam sees new versions after a
   restart of Steam.
6. Last resort, reset the prefix: back up saves (`game-files` skill), close the
   game, move `compatdata/<appid>` aside (`mv` to `<appid>.bak`), start the game so
   Steam builds a fresh one, restore saves. Delete the old prefix only when the game
   works.

## 2. Stutter and low FPS

- First runs stutter while shaders compile; it settles. Deleting the shader cache
  makes it worse, not better.
- Check temperature and power (`device` skill, and `player-context` `system` for the last hour): heat throttling or a low power
  profile explain sudden drops.
- Lower in-game resolution, cap FPS in the Quick Access performance tab, and turn
  on FSR there when running below native resolution.
- `mangohud %command%` shows FPS and frame time for diagnosis.

## 3. No sound, controller, online

- No sound: check the output device and volume (`device` skill). In the
  game, a wrong audio device setting is common after Bluetooth changes.
- Controller not detected: the game may want Steam Input on or off: game
  Properties > Controller. Some launchers need the touch screen or a mouse.
- Online or launcher login fails: check the network, then whether the game needs
  a launcher (EA, Ubisoft) that has its own Proton issues on ProtonDB.

## Report

Say what you changed, what the player should try, and how to undo it.
