---
name: player-context
description: Know what the player is doing and has just done, one category at a time - the screen now (screenshot, or a few frames in a row), a snapshot of the running game and device, and from the plugin's activity record the recent game sessions (quick quits, launch errors, achievements), Steam pages and dialogs, downloads, and battery/heat/load over time, plus the running game's own log.
whenToUse: The request depends on what is on screen or happened recently - "this", "here", "this game", "just now", "it crashed", "it got slow", "what is this error", "why did it stop", a question about the current game without naming it, or any time you need to know which game is running before acting.
---

# Player context

The player talks to you while playing. "This game", "this error", "just now" mean
what is on their screen or what just happened. Look before you guess, and ask for
only the category the question needs.

`scripts/context.py <category> [options]` (run with `python3`) prints JSON.

## Right now

| Command | Gives |
|---|---|
| `now` | Running games (appid, name, start), the Steam page on screen (`/library/app/<appid>` and its game), battery, hottest sensor, volume, Wi-Fi, free space, active downloads, the game's latest Steam screenshots. Cheap; start here. |
| `screenshot [--steam-ui]` | The screen as PNG in the workspace's `screenshots` folder. Open it with `read_image`. |
| `screenshot --frames 3 [--interval 1]` | Up to 5 shots in a row: shows whether the picture moves, changes or is frozen, and catches messages that flash by. |

## Recently (the activity record)

The plugin records Steam's events while Steam runs. Each category is read on its
own, filtered by `--since` (`30m`, `2h`, `3d`) and `--limit`.

| Command | Default span | Gives |
|---|---|---|
| `games [--appid N]` | 1 day | `running`; `sessions` with start, end, minutes and `quit_within_a_minute` (a crash or failed start); `events`: `launch_error`, `achievement`, `screenshot`. |
| `steam [--only page\|dialog]` | 30 min | Steam pages the player opened (`path`, game) and the text of dialogs that appeared, such as errors. |
| `downloads` | 1 day | Downloads and updates by game: `state`, `paused`, `percent`; `idle` when nothing downloads. |
| `system [--samples N]` | 1 hour | `summary` of battery, `hottest_c`, `load`, `memory_used_pct`, `draw_watts` (min, max, latest over one-minute samples); `events`: `suspend`, `resume`, `shutdown`, `controllers`. `--samples` lists the last N samples to see when something changed. |

`recorded: false` means the record is empty or the player turned it off in the
plugin's settings ("Remember what I do"); then use `now` and other skills.

## The game's own log

| Command | Gives |
|---|---|
| `game-log [appid] [--lines 60]` | Log files of the running (or given) game, newest first: Proton's `~/steam-<appid>.log`, Unity `Player.log`, Unreal `Saved/Logs`, Godot logs, logs in the game folder; the last lines of the newest. |
| `game-log [appid] --grep error` | Only matching lines, from the three newest logs. |
| `game-log --file <path>` | Another file from the list. |

## Which category for which question

- "What is this / what do I do here?" → `now`, then `screenshot`.
- "It crashed / will not start" → `games --since 2h` (quick quits, `launch_error`),
  then `game-log --grep error`.
- "It is stuck / frozen" → `screenshot --frames 3`, then `system --since 15m`.
- "It got laggy / hot / battery drains" → `system --since 1h --samples 30` next to
  `games` for what ran at the time.
- "What was that message?" → `steam --only dialog`.
- "Is my download done?" → `downloads`.
- "What did I play today?" → `games`.

## Notes

- `method: gamescope` screenshots show the whole Game Mode screen; the Quick Access
  panel (this chat) usually covers the right part. Ask the player to close it and
  say "again" when that part matters. `method: steam-ui` shows only Steam's menus.
- Steam screenshots the player took are listed by `now`; they show the game without
  the panel.
- Say what you found briefly; do not read the record back to the player.
- The record and screenshots stay on the device. What you read is sent to the model
  provider, so ask for the category and span the question needs, not everything.
