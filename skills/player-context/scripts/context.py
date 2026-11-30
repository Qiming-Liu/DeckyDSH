#!/usr/bin/env python3
"""What the player sees and does, one category at a time.

Right now:  `now` (running game, Steam page, battery, heat, volume, network, space)
            and `screenshot` (the screen as PNG; `--frames` for a short series).
            Screenshots try gamescope (Game Mode, game included), the desktop
            compositor, then Steam's own UI over its debugging port (no game).
Recently:   `games`, `steam`, `downloads`, `system` read the activity record the
            plugin keeps (~/homebrew/data/DeckyDSH/activity), filtered by `--since`.
Game:       `game-log` tails the running (or given) game's own log files.

Output is JSON. Run any command with --help for its options.
"""
from __future__ import annotations

import argparse
import base64
import importlib.util
import json
import re
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "steam" / "scripts"))
import steamclient  # noqa: E402

_spec = importlib.util.spec_from_file_location(
    "library", Path(__file__).resolve().parents[2] / "steam" / "scripts" / "library.py")
library = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(library)

HOME = Path.home()
SHOTS = Path(os.environ.get("DSH_SCREENSHOT_DIR", HOME / "DeckyDSH" / "screenshots"))
KEEP = 10
ACTIVITY = Path(os.environ.get("DSH_ACTIVITY_DIR", HOME / "homebrew" / "data" / "DeckyDSH" / "activity"))


def runtime_env() -> dict:
    env = dict(os.environ)
    runtime = Path(env.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}")
    env["XDG_RUNTIME_DIR"] = str(runtime)
    return env


def wait_for(path: Path, seconds: float = 6) -> bool:
    end = time.time() + seconds
    last = -1
    while time.time() < end:
        if path.is_file():
            size = path.stat().st_size
            if size > 0 and size == last:
                return True
            last = size
        time.sleep(0.25)
    return path.is_file() and path.stat().st_size > 0


def via_gamescope(target: Path) -> bool:
    env = runtime_env()
    runtime = Path(env["XDG_RUNTIME_DIR"])
    displays = sorted(p.name for p in runtime.glob("gamescope-*") if p.name.split("-")[-1].isdigit()) if runtime.is_dir() else []
    if not displays or not shutil.which("gamescopectl"):
        return False
    for display in displays:
        env["GAMESCOPE_WAYLAND_DISPLAY"] = display
        try:
            subprocess.run(["gamescopectl", "screenshot", str(target)], env=env, capture_output=True, timeout=8)
        except (OSError, subprocess.TimeoutExpired):
            continue
        if wait_for(target):
            return True
    return False


def via_desktop(target: Path) -> bool:
    env = runtime_env()
    runtime = Path(env["XDG_RUNTIME_DIR"])
    wayland = next((p.name for p in sorted(runtime.glob("wayland-[0-9]")) if not p.name.endswith(".lock")), None) if runtime.is_dir() else None
    if wayland:
        env.setdefault("WAYLAND_DISPLAY", wayland)
    if (runtime / "bus").exists():
        env.setdefault("DBUS_SESSION_BUS_ADDRESS", f"unix:path={runtime / 'bus'}")
    commands = [["spectacle", "-b", "-n", "-f", "-o", str(target)], ["grim", str(target)]]
    for command in commands:
        if not shutil.which(command[0]):
            continue
        try:
            subprocess.run(command, env=env, capture_output=True, timeout=20)
        except (OSError, subprocess.TimeoutExpired):
            continue
        if wait_for(target, 3):
            return True
    return False


# The Game Mode window's title follows Steam's language ("Steam Big Picture Mode",
# "Steam 大屏幕模式"), so it is read from Steam rather than assumed.
MAIN_WINDOW_JS = """
const main = SteamUIStore?.WindowStore?.GamepadUIMainWindowInstance;
return main?.BrowserWindow?.document?.title ?? null;
"""
# With a side menu open (this chat lives in one), Steam lays a blurred, darkened layer
# over the whole page. It is hidden for the moment of the capture and then put back.
UNBLUR_JS = """
const win = SteamUIStore.WindowStore.GamepadUIMainWindowInstance.BrowserWindow;
const hidden = [];
for (const el of win.document.querySelectorAll("*")) {
  const style = win.getComputedStyle(el);
  if (style.backdropFilter === "none" && !/blur/.test(style.filter)) continue;
  const r = el.getBoundingClientRect();
  if (r.width >= win.innerWidth * 0.9 && r.height >= win.innerHeight * 0.9) {
    hidden.push([el, el.style.visibility]);
    el.style.visibility = "hidden";
  }
}
win.__dshHidden = hidden;
await new Promise(resolve => win.requestAnimationFrame(() => win.requestAnimationFrame(resolve)));
return hidden.length;
"""
REBLUR_JS = """
const win = SteamUIStore.WindowStore.GamepadUIMainWindowInstance.BrowserWindow;
for (const [el, value] of win.__dshHidden ?? []) el.style.visibility = value;
delete win.__dshHidden;
return true;
"""


def via_steam_ui(target: Path) -> bool:
    try:
        title = steamclient.evaluate(MAIN_WINDOW_JS)
        pages = steamclient.targets()
    except steamclient.SteamError:
        return False
    url = next((t["webSocketDebuggerUrl"] for t in pages if title and t.get("title") == title), None) or next(
        (t["webSocketDebuggerUrl"] for t in pages if t.get("title") == "Steam Big Picture Mode"), None)
    if not url:
        return False
    try:
        steamclient.evaluate(UNBLUR_JS)
    except steamclient.SteamError:
        pass
    ws = steamclient._Socket(url, 20)
    try:
        ws.send(json.dumps({"id": 1, "method": "Page.captureScreenshot", "params": {"format": "png"}}))
        while True:
            reply = json.loads(ws.receive())
            if reply.get("id") == 1:
                break
    finally:
        ws.close()
        try:
            steamclient.evaluate(REBLUR_JS)
        except steamclient.SteamError:
            pass
    data = reply.get("result", {}).get("data")
    if not data:
        return False
    target.write_bytes(base64.b64decode(data))
    return True


def take_screenshot(steam_ui: bool) -> dict:
    SHOTS.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    target = SHOTS / f"screen-{stamp}.png"
    count = 1
    while target.exists():
        count += 1
        target = SHOTS / f"screen-{stamp}-{count}.png"
    methods = [("steam-ui", via_steam_ui)] if steam_ui else [
        ("gamescope", via_gamescope), ("desktop", via_desktop), ("steam-ui", via_steam_ui)]
    for name, method in methods:
        try:
            if method(target):
                for old in sorted(SHOTS.glob("screen-*.png"))[:-KEEP]:
                    old.unlink(missing_ok=True)
                note = {"gamescope": "The whole screen. The Quick Access panel the player talks to you from may cover the right side.",
                        "desktop": "The desktop screen, including open windows.",
                        "steam-ui": "Steam's own interface only; a running game is not in this picture."}[name]
                return {"path": str(target), "method": name, "note": note}
        except Exception:  # noqa: BLE001  One method failing must not stop the next.
            target.unlink(missing_ok=True)
    raise SystemExit("error: no screenshot method worked (no gamescope, desktop capture tool or Steam UI)")


def cmd_screenshot(args) -> dict:
    frames = max(1, min(5, args.frames))
    if frames == 1:
        return take_screenshot(args.steam_ui)
    shots = []
    for index in range(frames):
        if index:
            time.sleep(max(0.2, args.interval))
        shots.append(take_screenshot(args.steam_ui))
    return {"paths": [shot["path"] for shot in shots], "method": shots[0]["method"],
            "interval_seconds": args.interval,
            "note": shots[0]["note"] + " Compare the frames to see what moves, changes or is stuck."}


NOW_JS = """
const running = (SteamUIStore?.RunningApps ?? []).map(a => {
  const o = appStore.GetAppOverviewByAppID(a.appid);
  return {appid: a.appid, name: a.display_name, non_steam: o?.BIsShortcut?.() ?? false,
    started: o?.rt_last_time_played ?? null, minutes_played_total: o?.minutes_playtime_forever ?? null};
});
const page = SteamUIStore?.WindowStore?.GamepadUIMainWindowInstance?.m_history?.location?.pathname ?? null;
let pageApp = null;
const m = page && page.match(/\\/app\\/(\\d+)/);
if (m) { const o = appStore.GetAppOverviewByAppID(Number(m[1])); pageApp = o && {appid: o.appid, name: o.display_name}; }
return {running, steam_page: page, steam_page_app: pageApp};
"""


def read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""


def run(*argv: str) -> str:
    if not shutil.which(argv[0]):
        return ""
    try:
        return subprocess.run(argv, capture_output=True, text=True, timeout=5, env=runtime_env()).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def battery() -> dict | None:
    for supply in Path("/sys/class/power_supply").glob("*"):
        if read(supply / "type") == "Battery" and read(supply / "scope") != "Device":
            power = read(supply / "power_now")
            return {"percent": int(read(supply / "capacity") or 0), "status": read(supply / "status"),
                    "draw_watts": round(int(power) / 1e6, 1) if power.isdigit() else None}
    return None


def hottest() -> float | None:
    values = [int(read(p)) for p in Path("/sys/class/hwmon").glob("hwmon*/temp*_input") if read(p).lstrip("-").isdigit()]
    return round(max(values) / 1000, 1) if values else None


def free_space() -> list[dict]:
    result = []
    points = [str(HOME)]
    for line in read(Path("/proc/mounts")).splitlines():
        parts = line.split()
        if len(parts) > 2 and parts[1].startswith(("/run/media/", "/media/", "/mnt/")):
            points.append(parts[1].replace("\\040", " "))
    for point in points:
        try:
            stat = os.statvfs(point)
        except OSError:
            continue
        result.append({"mount": point, "free_gb": round(stat.f_bavail * stat.f_frsize / 1e9, 1)})
    return result


def recent_game_screenshots(appids: list[int]) -> list[str]:
    files = []
    for user in (HOME / ".local/share/Steam/userdata").glob("*"):
        for appid in appids:
            folder = user / "760" / "remote" / str(appid) / "screenshots"
            files += [p for p in folder.glob("*.jpg")] if folder.is_dir() else []
    return [str(p) for p in sorted(files, key=lambda p: p.stat().st_mtime)[-3:]]


def cmd_now(args) -> dict:
    result: dict = {"time": time.strftime("%Y-%m-%d %H:%M")}
    try:
        steam = steamclient.evaluate(NOW_JS)
        result.update(steam)
    except steamclient.SteamError as error:
        result["steam"] = f"unavailable: {error}"
        steam = {"running": []}
    result["battery"] = battery()
    result["hottest_sensor_celsius"] = hottest()
    volume = run("wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@")
    result["volume"] = volume.replace("Volume: ", "") or None
    wifi = [line.split(":")[1:3] for line in run("nmcli", "-t", "-f", "ACTIVE,SSID,SIGNAL", "dev", "wifi").splitlines() if line.startswith("yes:")]
    result["wifi"] = {"ssid": wifi[0][0], "signal": wifi[0][1]} if wifi else None
    result["free_space"] = free_space()
    downloading = HOME / ".local/share/Steam/steamapps/downloading"
    result["steam_downloading"] = sorted(p.name for p in downloading.iterdir()) if downloading.is_dir() else []
    appids = [app["appid"] for app in steam.get("running", [])]
    if steam.get("steam_page_app"):
        appids.append(steam["steam_page_app"]["appid"])
    result["latest_game_screenshots"] = recent_game_screenshots(appids)
    return result


def since_seconds(text: str) -> float:
    match = re.fullmatch(r"(\d+(?:\.\d+)?)\s*([smhd]?)", text.strip().lower())
    if not match:
        raise SystemExit(f"error: --since takes a span like 30m, 2h or 3d, not {text!r}")
    return float(match.group(1)) * {"s": 1, "m": 60, "h": 3600, "d": 86400, "": 60}[match.group(2)]


def ago(seconds: float) -> str:
    seconds = max(0, int(seconds))
    if seconds < 90:
        return f"{seconds} s ago"
    if seconds < 5400:
        return f"{round(seconds / 60)} min ago"
    if seconds < 172800:
        return f"{round(seconds / 3600, 1)} h ago"
    return f"{round(seconds / 86400, 1)} days ago"


def stamp(entry: dict, now: float) -> dict:
    when = entry.get("t", 0)
    return {"time": time.strftime("%m-%d %H:%M:%S", time.localtime(when)), "ago": ago(now - when),
            **{k: v for k, v in entry.items() if k != "t" and v is not None}}


def activity(category: str, since: float, now: float) -> list[dict] | None:
    """Entries of one category newer than `since` seconds, oldest first; None when nothing is recorded."""
    path = ACTIVITY / f"{category}.jsonl"
    if not path.is_file():
        return None
    entries = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict) and entry.get("t", 0) >= now - since:
            entries.append(entry)
    return entries


NOT_RECORDED = {"recorded": False, "note": "Nothing recorded yet, or the player turned off \"Remember what I do\" "
                                          "in the plugin's settings. Use `now` and the other skills instead."}


def cmd_games(args) -> dict:
    now = time.time()
    entries = activity("games", since_seconds(args.since), now)
    if entries is None:
        return NOT_RECORDED
    if args.appid:
        entries = [e for e in entries if str(e.get("appid")) == str(args.appid)]
    sessions, open_runs, events = [], {}, []
    for entry in entries:
        kind = entry.get("kind")
        if kind == "start":
            open_runs[entry.get("appid")] = entry
        elif kind == "exit":
            began = open_runs.pop(entry.get("appid"), None)
            seconds = entry.get("seconds")
            if seconds is None and began:
                seconds = entry["t"] - began["t"]
            session = {"appid": entry.get("appid"), "name": entry.get("name"),
                       "started": stamp(began, now)["time"] if began else None,
                       "ended": stamp(entry, now)["time"], "ended_ago": ago(now - entry["t"]),
                       "minutes": round(seconds / 60, 1) if seconds is not None else None}
            if seconds is not None and seconds < 60:
                session["quit_within_a_minute"] = True
            sessions.append(session)
        else:
            events.append(stamp(entry, now))
    running = [{"appid": e.get("appid"), "name": e.get("name"), "started": stamp(e, now)["time"],
                "minutes": round((now - e["t"]) / 60, 1)} for e in open_runs.values()]
    return {"since": args.since, "running": running, "sessions": sessions[-args.limit:], "events": events[-args.limit:]}


def cmd_steam(args) -> dict:
    now = time.time()
    entries = activity("steam", since_seconds(args.since), now)
    if entries is None:
        return NOT_RECORDED
    if args.only:
        entries = [e for e in entries if e.get("kind") == args.only]
    return {"since": args.since, "events": [stamp(e, now) for e in entries[-args.limit:]]}


def cmd_downloads(args) -> dict:
    now = time.time()
    entries = activity("downloads", since_seconds(args.since), now)
    if entries is None:
        return NOT_RECORDED
    return {"since": args.since, "events": [stamp(e, now) for e in entries[-args.limit:]]}


def cmd_system(args) -> dict:
    now = time.time()
    entries = activity("system", since_seconds(args.since), now)
    if entries is None:
        return NOT_RECORDED
    samples = [e for e in entries if e.get("kind") == "sample"]
    events = [stamp(e, now) for e in entries if e.get("kind") != "sample"]
    result: dict = {"since": args.since, "events": events[-args.limit:], "samples_count": len(samples)}
    if samples:
        def span(key):
            values = [s[key] for s in samples if isinstance(s.get(key), (int, float))]
            return {"min": min(values), "max": max(values), "latest": values[-1]} if values else None
        result["summary"] = {key: span(key) for key in ("battery", "hottest_c", "load", "memory_used_pct", "draw_watts")}
        if args.samples:
            result["samples"] = [stamp(s, now) for s in samples[-args.samples:]]
    return result


LOG_PATTERNS_PREFIX = ("AppData/LocalLow/*/*/Player*.log", "AppData/LocalLow/*/*/output_log.txt",
                       "AppData/Local/*/Saved/Logs/*.log", "AppData/Roaming/Godot/app_userdata/*/logs/*.log",
                       "AppData/Local/*/*.log", "AppData/Roaming/*/*.log", "AppData/Local/*/Logs/*.log",
                       "AppData/Roaming/*/logs/*.log", "Documents/*/*.log", "Documents/My Games/*/*.log")
LOG_PATTERNS_GAME = ("*.log", "*/*.log", "*_Data/output_log.txt", "*/Saved/Logs/*.log", "logs/*.txt")


def game_log_files(appid: int) -> list[Path]:
    """Log files a game writes: Proton's, Unity's, Unreal's, Godot's, and logs in its own folder."""
    root = library.steam_root()
    candidates: list[Path] = [HOME / f"steam-{appid}.log"]
    for folder in library.library_folders(root):
        user = folder / "steamapps" / "compatdata" / str(appid) / "pfx" / "drive_c" / "users" / "steamuser"
        if user.is_dir():
            for pattern in LOG_PATTERNS_PREFIX:
                candidates += user.glob(pattern)
    game_dirs = [Path(a["install_dir"]) for a in library.installed_apps(root, True)
                 if str(a["appid"]) == str(appid) and a.get("install_dir")]
    game_dirs += [Path(s["start_dir"].strip('"')) for s in library.cmd_shortcuts(root, None)
                  if str(s["appid"]) == str(appid) and s.get("start_dir")]
    for folder in game_dirs:
        for pattern in LOG_PATTERNS_GAME:
            candidates += folder.glob(pattern)
    files = list(dict.fromkeys(p for p in candidates if p.is_file()))
    return sorted(files, key=lambda p: p.stat().st_mtime, reverse=True)


def tail(path: Path, lines: int, pattern: str | None) -> list[str]:
    try:
        with path.open("rb") as handle:
            handle.seek(0, os.SEEK_END)
            handle.seek(max(0, handle.tell() - 2_000_000))
            text = handle.read().decode("utf-8", "replace")
    except OSError:
        return []
    rows = [row[:300] for row in text.splitlines() if row.strip()]
    if pattern:
        rows = [row for row in rows if pattern.lower() in row.lower()]
    return rows[-lines:]


def cmd_game_log(args) -> dict:
    appid = args.appid
    if appid is None and not args.file:
        try:
            running = steamclient.evaluate("return (SteamUIStore?.RunningApps ?? []).map(a => a.appid);")
        except steamclient.SteamError as error:
            raise SystemExit(f"error: give an appid; Steam is unavailable ({error})")
        if not running:
            raise SystemExit("error: no game is running; give the game's appid")
        appid = running[0]
    files = [Path(args.file)] if args.file else game_log_files(appid)
    if not files:
        return {"appid": appid, "files": [], "note": "No log files found. Proton writes one with the launch option "
                                                      "PROTON_LOG=1 (steam skill, steamclient.py edit-launch-options --before)."}
    now = time.time()
    listed = [{"path": str(p), "size_kb": round(p.stat().st_size / 1024), "modified": ago(now - p.stat().st_mtime)}
              for p in files[:8]]
    shown = files[:3] if args.grep else files[:1]
    return {"appid": appid, "files": listed, "lines": {str(p): tail(p, args.lines, args.grep) for p in shown}}


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="What the player sees and does, one category at a time.")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("now", help="the running game, Steam page, battery, heat, volume, network, storage")
    shot = sub.add_parser("screenshot", help="save the current screen as PNG and print its path")
    shot.add_argument("--steam-ui", action="store_true", help="capture only Steam's interface")
    shot.add_argument("--frames", type=int, default=1, help="take up to 5 shots in a row")
    shot.add_argument("--interval", type=float, default=1.0, help="seconds between frames (default 1)")

    def recorded(name: str, help_text: str, since: str, limit: int = 30):
        command = sub.add_parser(name, help=help_text)
        command.add_argument("--since", default=since, help=f"how far back: 30m, 2h, 3d (default {since})")
        command.add_argument("--limit", type=int, default=limit, help=f"at most this many entries (default {limit})")
        return command
    recorded("games", "games started and stopped (sessions, quick quits), launch errors, achievements, screenshots",
             "1d").add_argument("--appid", type=int, help="only this game")
    recorded("steam", "Steam pages the player opened and dialogs that appeared", "30m").add_argument(
        "--only", choices=("page", "dialog"), help="only pages or only dialogs")
    recorded("downloads", "downloads and updates that started, paused or finished", "1d")
    recorded("system", "battery, heat, load and memory over time; sleep, resume, controllers", "1h", 20).add_argument(
        "--samples", type=int, default=0, help="also list the last N one-minute samples")
    log = sub.add_parser("game-log", help="the newest lines of a game's own log files")
    log.add_argument("appid", type=int, nargs="?", help="default: the running game")
    log.add_argument("--lines", type=int, default=60, help="how many lines (default 60)")
    log.add_argument("--grep", help="only lines containing this text, from the three newest logs")
    log.add_argument("--file", help="read this file from the list instead of the newest")
    args = parser.parse_args(argv)
    handler = {"now": cmd_now, "screenshot": cmd_screenshot, "games": cmd_games, "steam": cmd_steam,
               "downloads": cmd_downloads, "system": cmd_system, "game-log": cmd_game_log}[args.command]
    print(json.dumps(handler(args), ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
