#!/usr/bin/env python3
"""Find, back up and restore game saves on a Steam handheld.

Windows games keep saves inside their Proton prefix; Steam Cloud keeps a copy
under userdata/<account>/<appid>/remote; native Linux games use ~/.local/share
or ~/.config. `find` lists candidates, `backup` archives chosen folders with
their original paths, `restore` puts an archive back after backing up what it
replaces.

Usage: saves.py find <appid> [--name HINT] | backup <appid> <dir>... | list | restore <archive>
Output is JSON on stdout; errors go to stderr with exit code 1.
"""
from __future__ import annotations

import argparse
import io
import json
import os
import shutil
import sys
import tarfile
import time
from pathlib import Path

HOME = Path.home()
BACKUP_DIR = Path(os.environ.get("DSH_SAVE_BACKUP_DIR", HOME / "DeckyDSH" / "save-backups"))
STEAM_ROOTS = [HOME / ".local/share/Steam", HOME / ".steam/steam"]
# Folders every prefix has that never hold saves.
NOISE = {"microsoft", "temp", "dxvk", "vkd3d", "nvidia corporation", "amd", "d3dscache", "crashdumps", "cache",
         "packages", "connecteddevicesplatform", "comms", "history", "inetcache", "fontcache", "openal",
         "pictures", "music", "videos", "downloads", "templates", "desktop", "contacts", "favorites", "links",
         "searches"}
PREFIX_DIRS = ["AppData/Roaming", "AppData/Local", "AppData/LocalLow", "Documents", "Documents/My Games", "Saved Games"]


def fail(message: str) -> None:
    print(f"error: {message}", file=sys.stderr)
    raise SystemExit(1)


def steam_root() -> Path:
    for root in STEAM_ROOTS:
        if (root / "steamapps").is_dir():
            return root.resolve()
    fail("no Steam installation found")
    raise AssertionError


def library_folders(root: Path) -> list[Path]:
    folders = [root]
    try:
        text = (root / "steamapps" / "libraryfolders.vdf").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return folders
    for line in text.splitlines():
        parts = line.strip().split('"')
        if len(parts) >= 4 and parts[1].lower() == "path":
            path = Path(parts[3])
            if path.resolve() != root:
                folders.append(path)
    return folders


def summarize(path: Path) -> dict:
    files, size, newest = 0, 0, 0.0
    for dirpath, _dirs, names in os.walk(path, onerror=lambda _e: None):
        for name in names:
            try:
                stat = os.lstat(os.path.join(dirpath, name))
            except OSError:
                continue
            files += 1
            size += stat.st_size
            newest = max(newest, stat.st_mtime)
    return {"path": str(path), "files": files, "size_bytes": size,
            "modified": time.strftime("%Y-%m-%d %H:%M", time.localtime(newest)) if newest else None}


def cmd_find(args) -> object:
    root = steam_root()
    appid = str(args.appid)
    candidates = []
    for folder in library_folders(root):
        user = folder / "steamapps" / "compatdata" / appid / "pfx" / "drive_c" / "users" / "steamuser"
        for relative in PREFIX_DIRS:
            base = user / relative
            if not base.is_dir():
                continue
            for entry in sorted(base.iterdir()):
                if entry.is_dir() and not entry.is_symlink() and entry.name.lower() not in NOISE and entry.name != "My Games":
                    info = summarize(entry)
                    if info["files"]:
                        candidates.append({"where": f"proton prefix: {relative}", **info})
    for user in (root / "userdata").glob("*"):
        remote = user / appid / "remote"
        if remote.is_dir():
            candidates.append({"where": "steam cloud copy", **summarize(remote)})
    if args.name:
        hint = args.name.lower()
        for base in (HOME / ".local/share", HOME / ".config", HOME / ".var/app"):
            if base.is_dir():
                for entry in base.iterdir():
                    if hint in entry.name.lower() and entry.is_dir():
                        candidates.append({"where": f"native: {base.relative_to(HOME)}", **summarize(entry)})
    return {"appid": int(appid), "candidates": candidates,
            "note": "The newest 'modified' folder named after the game or its studio is usually the save."}


def cmd_backup(args) -> object:
    folders = [Path(p).expanduser().resolve() for p in args.dirs]
    for folder in folders:
        if not folder.is_dir():
            fail(f"not a folder: {folder}")
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    label = "".join(c if c.isalnum() or c in "-_" else "-" for c in (args.label or str(args.appid)))[:40]
    archive = BACKUP_DIR / f"{args.appid}-{label}-{time.strftime('%Y%m%d-%H%M%S')}.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        manifest = json.dumps({"appid": args.appid, "folders": [str(f) for f in folders], "created": time.time()}).encode()
        info = tarfile.TarInfo("dsh-save-manifest.json")
        info.size = len(manifest)
        tar.addfile(info, io.BytesIO(manifest))
        for index, folder in enumerate(folders):
            tar.add(folder, arcname=f"{index}")
    return {"archive": str(archive), "size_bytes": archive.stat().st_size, "folders": [str(f) for f in folders]}


def read_manifest(archive: Path) -> dict:
    with tarfile.open(archive, "r:gz") as tar:
        member = tar.extractfile("dsh-save-manifest.json")
        if member is None:
            fail("not a save backup made by this script")
        return json.load(member)


def cmd_list(args) -> object:
    result = []
    for archive in sorted(BACKUP_DIR.glob("*.tar.gz"), reverse=True):
        try:
            manifest = read_manifest(archive)
        except (tarfile.TarError, KeyError, SystemExit):
            continue
        result.append({"archive": str(archive), "appid": manifest["appid"], "folders": manifest["folders"],
                       "size_bytes": archive.stat().st_size})
    return result


def cmd_restore(args) -> object:
    archive = Path(args.archive).expanduser().resolve()
    manifest = read_manifest(archive)
    folders = [Path(f) for f in manifest["folders"]]
    # Keep what is there now, so a restore can itself be undone.
    existing = [f for f in folders if f.is_dir()]
    safety = None
    if existing:
        safety = cmd_backup(argparse.Namespace(appid=manifest["appid"], dirs=[str(f) for f in existing], label="before-restore"))
    with tarfile.open(archive, "r:gz") as tar:
        for index, folder in enumerate(folders):
            prefix = f"{index}/"
            members = []
            for member in tar.getmembers():
                if member.name == str(index) or member.name.startswith(prefix):
                    member = member.replace(name=member.name[len(str(index)):].lstrip("/") or ".")
                    members.append(member)
            folder.mkdir(parents=True, exist_ok=True)
            for member in members:
                if member.name.startswith("/") or ".." in Path(member.name).parts or member.issym() or member.islnk():
                    fail(f"unsafe path in archive: {member.name}")
            tar.extractall(folder, members=members)
    return {"restored": [str(f) for f in folders], "previous_saves_backup": safety and safety["archive"]}


def cmd_copy(args) -> object:
    """Put saves from one folder into another (another copy of the game, a USB stick, an
    older prefix), backing up the destination first."""
    source = Path(args.source).expanduser().resolve()
    target = Path(args.target).expanduser().resolve()
    if not source.is_dir():
        fail(f"not a folder: {source}")
    if target == source or source in target.parents:
        fail("the destination is inside the source")
    safety = None
    if target.is_dir() and any(target.iterdir()):
        safety = cmd_backup(argparse.Namespace(appid=args.appid, dirs=[str(target)], label="before-copy"))["archive"]
    target.mkdir(parents=True, exist_ok=True)
    copied = 0
    for path in source.rglob("*"):
        if path.is_file() and not path.is_symlink():
            destination = target / path.relative_to(source)
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, destination)
            copied += 1
    return {"copied_files": copied, "into": str(target), "previous_saves_backup": safety}


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Find, back up and restore game saves.")
    sub = parser.add_subparsers(dest="command", required=True)
    find = sub.add_parser("find", help="list folders that may hold an app's saves")
    find.add_argument("appid", type=int)
    find.add_argument("--name", help="game or studio name to also search native Linux folders")
    backup = sub.add_parser("backup", help=f"archive save folders into {BACKUP_DIR}")
    backup.add_argument("appid", type=int)
    backup.add_argument("dirs", nargs="+")
    backup.add_argument("--label", help="game name for the archive file name")
    copy = sub.add_parser("copy", help="copy saves from one folder into another; the destination is backed up first")
    copy.add_argument("appid", type=int, help="the game the destination belongs to (names the backup)")
    copy.add_argument("source")
    copy.add_argument("target")
    sub.add_parser("list", help="save backups made so far")
    restore = sub.add_parser("restore", help="put a backup back; current saves are backed up first")
    restore.add_argument("archive")
    args = parser.parse_args(argv)
    handler = {"find": cmd_find, "backup": cmd_backup, "list": cmd_list, "restore": cmd_restore,
               "copy": cmd_copy}[args.command]
    print(json.dumps(handler(args), ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
