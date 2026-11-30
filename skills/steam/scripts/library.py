#!/usr/bin/env python3
"""Read the Steam library from disk: games, sizes, playtime, Proton, leftovers.

Reads only; nothing here changes Steam's files. Works while Steam runs.
Usage: library.py <command> [args]   (run with --help for the list)
Output is JSON on stdout; errors go to stderr with exit code 1.
"""
from __future__ import annotations

import argparse
import json
import os
import struct
import sys
from pathlib import Path

HOME = Path.home()
CANDIDATE_ROOTS = [HOME / ".local/share/Steam", HOME / ".steam/steam", HOME / ".var/app/com.valvesoftware.Steam/data/Steam"]
# Steam ships these as apps; they are not games.
TOOL_NAMES = ("Proton", "Steam Linux Runtime", "Steamworks Common Redistributables", "SteamVR")


def steam_root() -> Path:
    for root in CANDIDATE_ROOTS:
        if (root / "steamapps").is_dir():
            return root.resolve()
    raise SystemExit("error: no Steam installation found")


# --- Valve's text KeyValues ---------------------------------------------------

def parse_vdf(text: str) -> dict:
    """Parse Valve's text KeyValues (keys are compared case-insensitively by Steam; kept as written)."""
    tokens: list[str] = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c in " \t\r\n":
            i += 1
        elif c == "/" and text.startswith("//", i):
            i = text.find("\n", i)
            i = n if i < 0 else i
        elif c in "{}":
            tokens.append(c)
            i += 1
        elif c == '"':
            j, out = i + 1, []
            while j < n and text[j] != '"':
                if text[j] == "\\" and j + 1 < n:
                    j += 1
                    out.append({"n": "\n", "t": "\t"}.get(text[j], text[j]))
                else:
                    out.append(text[j])
                j += 1
            tokens.append("\0" + "".join(out))
            i = j + 1
        else:
            j = i
            while j < n and text[j] not in ' \t\r\n{}"':
                j += 1
            tokens.append("\0" + text[i:j])
            i = j
    position = 0

    def block() -> dict:
        nonlocal position
        result: dict = {}
        while position < len(tokens):
            token = tokens[position]
            if token == "}":
                position += 1
                return result
            key = token[1:]
            position += 1
            if position < len(tokens) and tokens[position] == "{":
                position += 1
                result[key] = block()
            elif position < len(tokens):
                result[key] = tokens[position][1:]
                position += 1
        return result

    return block()


def read_vdf(path: Path) -> dict:
    try:
        return parse_vdf(path.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return {}


def lower_keys(tree: dict, *path: str):
    """Walk nested keys case-insensitively."""
    node = tree
    for key in path:
        if not isinstance(node, dict):
            return None
        node = next((value for name, value in node.items() if name.lower() == key.lower()), None)
    return node


# --- Valve's binary KeyValues (shortcuts.vdf) ------------------------------------

def parse_binary_vdf(data: bytes) -> dict:
    position = 0

    def cstring() -> str:
        nonlocal position
        end = data.index(b"\0", position)
        value = data[position:end].decode("utf-8", "replace")
        position = end + 1
        return value

    def block() -> dict:
        nonlocal position
        result: dict = {}
        while position < len(data):
            kind = data[position]
            position += 1
            if kind == 0x08:
                return result
            key = cstring()
            if kind == 0x00:
                result[key] = block()
            elif kind == 0x01:
                result[key] = cstring()
            elif kind == 0x02:
                result[key] = struct.unpack_from("<i", data, position)[0]
                position += 4
            elif kind == 0x07:
                result[key] = struct.unpack_from("<Q", data, position)[0]
                position += 8
            else:
                raise ValueError(f"unknown binary VDF type {kind}")
        return result

    return block()


# --- Library -------------------------------------------------------------------

def library_folders(root: Path) -> list[Path]:
    folders = [root]
    tree = read_vdf(root / "steamapps" / "libraryfolders.vdf")
    for entry in (lower_keys(tree, "libraryfolders") or {}).values():
        if isinstance(entry, dict) and entry.get("path"):
            path = Path(entry["path"])
            if path.resolve() not in [f.resolve() for f in folders]:
                folders.append(path)
    return folders


def user_dirs(root: Path) -> list[Path]:
    base = root / "userdata"
    return [d for d in base.iterdir() if d.is_dir() and d.name.isdigit() and d.name != "0"] if base.is_dir() else []


def playtime(root: Path) -> dict[str, dict]:
    """appid -> {last_played, minutes} from every local Steam user's localconfig.vdf."""
    result: dict[str, dict] = {}
    for user in user_dirs(root):
        apps = lower_keys(read_vdf(user / "config" / "localconfig.vdf"), "UserLocalConfigStore", "Software", "Valve", "Steam", "apps") or {}
        for appid, values in apps.items():
            if not isinstance(values, dict):
                continue
            last = int(values.get("LastPlayed", 0) or 0)
            minutes = int(values.get("Playtime", 0) or 0)
            old = result.get(appid)
            if not old or last > old["last_played"]:
                result[appid] = {"last_played": last, "minutes": minutes}
    return result


def compat_mapping(root: Path) -> dict[str, str]:
    """appid -> forced compatibility tool ("0" is the global default)."""
    tree = read_vdf(root / "config" / "config.vdf")
    mapping = lower_keys(tree, "InstallConfigStore", "Software", "Valve", "Steam", "CompatToolMapping") or {}
    return {appid: values.get("name", "") for appid, values in mapping.items() if isinstance(values, dict) and values.get("name")}


def dir_size(path: Path) -> int:
    total = 0
    for dirpath, _dirs, files in os.walk(path, onerror=lambda _e: None):
        for name in files:
            try:
                total += os.lstat(os.path.join(dirpath, name)).st_size
            except OSError:
                pass
    return total


def installed_apps(root: Path, include_tools: bool = False) -> list[dict]:
    played = playtime(root)
    compat = compat_mapping(root)
    apps = []
    for folder in library_folders(root):
        steamapps = folder / "steamapps"
        for manifest in sorted(steamapps.glob("appmanifest_*.acf")):
            state = lower_keys(read_vdf(manifest), "AppState") or {}
            name = state.get("name", "")
            appid = state.get("appid", manifest.stem.split("_", 1)[1])
            is_tool = name.startswith(TOOL_NAMES)
            if is_tool and not include_tools:
                continue
            flags = int(state.get("StateFlags", 0) or 0)
            apps.append({
                "appid": int(appid), "name": name, "library": str(folder),
                "install_dir": str(steamapps / "common" / state.get("installdir", "")),
                "size_bytes": int(state.get("SizeOnDisk", 0) or 0),
                "fully_installed": flags == 4,
                "update_pending": bool(flags & 2) or int(state.get("BytesToDownload", 0) or 0) > int(state.get("BytesDownloaded", 0) or 0),
                "last_played": played.get(str(appid), {}).get("last_played", int(state.get("LastPlayed", 0) or 0)),
                "minutes_played": played.get(str(appid), {}).get("minutes", 0),
                "compat_tool": compat.get(str(appid)) or None,
                "is_tool": is_tool,
            })
    return apps


def cmd_games(root: Path, args) -> object:
    apps = installed_apps(root, args.all)
    key = {"size": lambda a: -a["size_bytes"], "recent": lambda a: -a["last_played"], "name": lambda a: a["name"].lower()}[args.sort]
    return sorted(apps, key=key)


def cmd_find(root: Path, args) -> object:
    text = args.text.lower()
    matches = [a for a in installed_apps(root, True) if text in a["name"].lower() or text == str(a["appid"])]
    shortcuts = [s for s in cmd_shortcuts(root, args) if text in s["name"].lower()]
    return {"installed": matches, "non_steam": shortcuts}


def cmd_paths(root: Path, args) -> object:
    appid = str(args.appid)
    found = next((a for a in installed_apps(root, True) if str(a["appid"]) == appid), None)
    folders = library_folders(root)
    def existing(paths):
        return [str(p) for p in paths if p.exists()]
    return {
        "appid": int(appid), "name": found["name"] if found else None,
        "install_dir": found["install_dir"] if found else None,
        "proton_prefix": existing(f / "steamapps" / "compatdata" / appid / "pfx" for f in folders),
        "shader_cache": existing(f / "steamapps" / "shadercache" / appid for f in folders),
        "workshop": existing(f / "steamapps" / "workshop" / "content" / appid for f in folders),
        "steam_cloud_saves": existing(u / appid / "remote" for u in user_dirs(root)),
        "screenshots": existing(u / "760" / "remote" / appid / "screenshots" for u in user_dirs(root)),
    }


def cmd_leftovers(root: Path, args) -> object:
    """Proton prefixes and shader caches of apps that are no longer installed."""
    installed = {str(a["appid"]) for a in installed_apps(root, True)}
    shortcut_ids = {str(s["appid"]) for s in cmd_shortcuts(root, args)}
    played = playtime(root)
    result = []
    for folder in library_folders(root):
        for kind in ("compatdata", "shadercache"):
            base = folder / "steamapps" / kind
            if not base.is_dir():
                continue
            for entry in base.iterdir():
                # Non-Steam games keep their prefix under their shortcut id; those are in use.
                if not entry.is_dir() or entry.name in installed or entry.name in shortcut_ids or entry.name == "0":
                    continue
                result.append({"appid": entry.name, "kind": kind, "path": str(entry), "size_bytes": dir_size(entry),
                               "last_played": played.get(entry.name, {}).get("last_played", 0)})
    return sorted(result, key=lambda e: -e["size_bytes"])


def cmd_caches(root: Path, args) -> object:
    result = []
    for folder in library_folders(root):
        for kind in ("shadercache", "compatdata", "downloading", "temp"):
            base = folder / "steamapps" / kind
            if base.is_dir():
                result.append({"kind": kind, "path": str(base), "size_bytes": dir_size(base)})
    return result


def cmd_shortcuts(root: Path, args) -> list[dict]:
    result = []
    for user in user_dirs(root):
        path = user / "config" / "shortcuts.vdf"
        if not path.is_file():
            continue
        try:
            tree = parse_binary_vdf(path.read_bytes())
        except (ValueError, IndexError, struct.error):
            continue
        for entry in (lower_keys(tree, "shortcuts") or {}).values():
            if not isinstance(entry, dict):
                continue
            appid = (lower_keys(entry, "appid") or 0) & 0xFFFFFFFF
            result.append({"appid": appid, "name": lower_keys(entry, "AppName") or "",
                           "exe": lower_keys(entry, "Exe") or "", "start_dir": lower_keys(entry, "StartDir") or "",
                           "launch_options": lower_keys(entry, "LaunchOptions") or "",
                           "last_played": lower_keys(entry, "LastPlayTime") or 0})
    return result


def cmd_compat_tools(root: Path, args) -> object:
    tools = [{"name": a["name"], "install_dir": a["install_dir"], "source": "steam"}
             for a in installed_apps(root, True) if a["name"].startswith("Proton")]
    for base in (root / "compatibilitytools.d", Path("/usr/share/steam/compatibilitytools.d")):
        if base.is_dir():
            for entry in sorted(base.iterdir()):
                if (entry / "compatibilitytool.vdf").is_file():
                    tool = lower_keys(read_vdf(entry / "compatibilitytool.vdf"), "compatibilitytools", "compat_tools") or {}
                    for internal, values in tool.items():
                        tools.append({"name": values.get("display_name", internal) if isinstance(values, dict) else internal,
                                      "internal_name": internal, "install_dir": str(entry), "source": "custom"})
    names = {str(a["appid"]): a["name"] for a in installed_apps(root, True)}
    names.update({str(s["appid"]): s["name"] + " (non-Steam)" for s in cmd_shortcuts(root, args)})
    forced = [{"appid": int(appid), "name": names.get(appid), "installed": appid in names, "tool": tool}
              for appid, tool in compat_mapping(root).items() if appid != "0"]
    return {"tools": tools, "forced_per_game": forced, "default_tool": compat_mapping(root).get("0")}


def cmd_downloads(root: Path, args) -> object:
    pending = [a for a in installed_apps(root, True) if not a["fully_installed"] or a["update_pending"]]
    return {"pending": pending}


def cmd_accounts(root: Path, args) -> object:
    users = lower_keys(read_vdf(root / "config" / "loginusers.vdf"), "users") or {}
    return [{"steamid64": sid, "account": v.get("AccountName"), "persona": v.get("PersonaName"),
             "account_id": int(sid) - 76561197960265728 if sid.isdigit() else None,
             "most_recent": v.get("MostRecent") == "1"} for sid, v in users.items() if isinstance(v, dict)]


SKIP_EXE = ("unins", "setup", "install", "vcredist", "vc_redist", "dxsetup", "directx", "crash", "report",
            "ue4prereq", "dotnet", "oalinst", "physx", "notification_helper", "uploader", "easyanticheat")


def game_roots() -> list[Path]:
    roots = [HOME / "Games", HOME / "games", HOME / "Downloads"]
    mounts = Path("/proc/mounts")
    for line in mounts.read_text(encoding="utf-8", errors="replace").splitlines() if mounts.exists() else []:
        parts = line.split()
        if len(parts) > 2 and parts[1].startswith(("/run/media/", "/media/", "/mnt/")):
            mount = Path(parts[1].replace(r"\040", " "))
            roots += [mount / "Games", mount / "games", mount]
    return [r for r in dict.fromkeys(roots) if r.is_dir()]


def cmd_unlisted(root: Path, args) -> object:
    """Game folders under ~/Games, Downloads and SD cards whose program no non-Steam shortcut starts."""
    used = " ".join((s["exe"] + " " + s["start_dir"] + " " + s["launch_options"]).replace('"', "")
                    for s in cmd_shortcuts(root, args))
    result = []
    for base in game_roots():
        for folder in sorted(p for p in base.iterdir() if p.is_dir() and not p.name.startswith(".")):
            if folder.name in ("SteamLibrary", "steamapps", "Steam", "Games", "games") or str(folder) in used:
                continue
            programs = []
            for dirpath, dirs, names in os.walk(folder):
                if len(Path(dirpath).relative_to(folder).parts) >= 3:
                    dirs[:] = []
                for name in names:
                    lower = name.lower()
                    if lower.endswith((".exe", ".appimage", ".sh", ".x86_64")) and not lower.startswith(SKIP_EXE):
                        programs.append(str(Path(dirpath) / name))
            if programs:
                result.append({"folder": str(folder), "size_bytes": dir_size(folder), "programs": programs[:6]})
    return result


COMMANDS = {
    "games": (cmd_games, "installed games (--sort size|recent|name, --all includes Proton and runtimes)"),
    "find": (cmd_find, "find installed games and non-Steam shortcuts by name or appid"),
    "paths": (cmd_paths, "every folder that belongs to one app: install, Proton prefix, shader cache, cloud saves"),
    "leftovers": (cmd_leftovers, "Proton prefixes and shader caches of uninstalled apps, largest first"),
    "caches": (cmd_caches, "size of shader cache, compatdata, downloading and temp per library"),
    "shortcuts": (cmd_shortcuts, "non-Steam games added to Steam"),
    "compat-tools": (cmd_compat_tools, "installed Proton versions and per-game overrides"),
    "downloads": (cmd_downloads, "apps not fully installed or waiting for an update"),
    "accounts": (cmd_accounts, "Steam accounts on this device"),
    "unlisted": (cmd_unlisted, "game folders in ~/Games, Downloads and SD cards that no non-Steam shortcut starts"),
}


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Read the Steam library from disk.")
    sub = parser.add_subparsers(dest="command", required=True)
    for name, (_fn, help_text) in COMMANDS.items():
        sub.add_parser(name, help=help_text)
    sub.choices["games"].add_argument("--sort", choices=("size", "recent", "name"), default="recent")
    sub.choices["games"].add_argument("--all", action="store_true")
    sub.choices["find"].add_argument("text")
    sub.choices["paths"].add_argument("appid", type=int)
    args = parser.parse_args(argv)
    print(json.dumps(COMMANDS[args.command][0](steam_root(), args), ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
