"""Finds and deletes what deleted chats leave behind: dsh's record of the conversation, the
pictures the agent looked at (dsh keeps its own copies) and the screenshots in the workspace.

dsh never cleans these up. Which pictures a chat still uses is only written in dsh's session
logs, so they are read for it; when one that is still needed cannot be read, nothing goes.
"""
from __future__ import annotations

import re
import shutil
import subprocess
import time
from pathlib import Path

LOG_TIMEOUT = 20
# A screenshot nobody has sent yet may still be waiting in the panel.
UNSENT_AGE = 24 * 60 * 60
ATTACHMENT = re.compile(r"^[0-9a-f]{64}$")
# The names context.py gives the screenshots it takes; other pictures in the folder are the player's.
SCREENSHOT = re.compile(r"^screen-\d{8}-\d{6}(-\d+)?\.png$")


def read_log(folder: Path, env: dict) -> bytes | None:
    """The text of a session's log, or None when it cannot be read in full."""
    text = b""
    logs = [path for path in folder.glob("*.jsonl*") if path.is_file()]
    for path in logs:
        if path.suffix != ".zstd":
            text += path.read_bytes()
            continue
        try:
            done = subprocess.run(["zstd", "-dcq", "--", str(path)], env=env, stdin=subprocess.DEVNULL,
                                  capture_output=True, timeout=LOG_TIMEOUT)
        except (OSError, subprocess.TimeoutExpired):
            return None
        if done.returncode != 0:
            return None
        text += done.stdout
    return text if logs else None


def _files(folder: Path, name: re.Pattern) -> list[Path]:
    if folder.is_symlink() or not folder.is_dir():
        return []
    return [path for path in folder.rglob("*") if name.match(path.name) and path.is_file() and not path.is_symlink()]


def _folders(dsh_home: Path) -> dict[str, Path]:
    return {path.name: path for path in (dsh_home / "sessions").glob("*/*") if path.is_dir() and not path.is_symlink()}


def clean(dsh_home: Path, workspace: Path, sessions: set[str], env: dict) -> int:
    """Delete what no chat uses any more; `sessions` are dsh's ids of the chats there are.
    Only while dsh is down. Returns how many things went."""
    folders = _folders(dsh_home)
    kept, used = {name for name in folders if name in sessions}, b""
    waiting = set(kept)
    while waiting:
        for name in waiting:
            text = read_log(folders[name], env)
            if text is None:
                return 0
            used += text
        # A session another one started is named in that one's log.
        waiting = {name for name in folders if name not in kept and name.encode() in used}
        kept |= waiting
    gone = [path for name, path in folders.items() if name not in kept]
    for path in gone:
        shutil.rmtree(path, ignore_errors=True)
    pictures = [path for path in _files(dsh_home / "attachments", ATTACHMENT) if path.name.encode() not in used]
    if pictures:
        # Resized copies of the pictures; dsh makes them again when it needs one.
        shutil.rmtree(dsh_home / "cache" / "attachments", ignore_errors=True)
    old = time.time() - UNSENT_AGE
    pictures += [path for path in _files(workspace / "screenshots", SCREENSHOT)
                 if path.name.encode() not in used and path.stat().st_mtime < old]
    for path in pictures:
        path.unlink(missing_ok=True)
    return len(gone) + len(pictures)


def clear(dsh_home: Path, workspace: Path) -> None:
    """Delete every conversation dsh kept, and all of their pictures. Only while dsh is down."""
    for folder in (dsh_home / "sessions", dsh_home / "storages" / "session_projcache", dsh_home / "attachments",
                   dsh_home / "cache" / "attachments"):
        if not folder.is_symlink():
            shutil.rmtree(folder, ignore_errors=True)
    # Which pictures were uploaded to DeepSeek, and under which name.
    (dsh_home / "llm-deepseek" / "files-v3.json").unlink(missing_ok=True)
    for path in _files(workspace / "screenshots", SCREENSHOT):
        path.unlink(missing_ok=True)
