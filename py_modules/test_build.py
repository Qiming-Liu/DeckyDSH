"""The once-per-version notice that the installed plugin is a test build.

A test build's version ends in "-testN" (1.0.2-test3). The first time the panel
opens after one is installed, the player is told it is experimental; which version
they have seen is kept in the plugin's settings folder, so the next test build
shows it again and a release never does.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

import decky

NOTICE_FILE = Path(decky.DECKY_PLUGIN_SETTINGS_DIR) / "test_notice.json"
TEST_VERSION = re.compile(r"^\d+(\.\d+)*-test\d+$")


def current(version: str | None = None) -> str:
    """The installed version when it is a test build, else ""."""
    version = (version if version is not None else decky.DECKY_PLUGIN_VERSION or "").strip()
    return version if TEST_VERSION.match(version) else ""


def pending(version: str | None = None, path: Path = NOTICE_FILE) -> str:
    """The test version whose notice the player has not seen yet, else ""."""
    build = current(version)
    if not build:
        return ""
    try:
        seen = json.loads(path.read_text(encoding="utf-8")).get("seen")
    except (OSError, ValueError, AttributeError):
        seen = None
    return "" if seen == build else build


def acknowledge(version: str | None = None, path: Path = NOTICE_FILE) -> None:
    build = current(version)
    if not build:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(json.dumps({"seen": build}) + "\n", encoding="utf-8")
    os.replace(temp, path)
