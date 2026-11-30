"""What the player did recently, kept on the device so the agent can tell what is going on.

The frontend, which lives in Steam for the whole session, reports Steam's own events
(games started and stopped, launch errors, pages and dialogs, downloads, achievements,
screenshots, controllers, sleep). A thread here samples battery, heat and load once a
minute. Each category is one JSON-lines file under ~/homebrew/data/DeckyDSH/activity,
read by the player-context skill one category at a time. Only the last few days are
kept, nothing leaves the device by itself, and turning the setting off deletes it all.
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Callable

import paths

FOLDER = paths.ACTIVITY_DIR
CATEGORIES = ("games", "steam", "downloads", "system")
KEEP_SECONDS = 3 * 24 * 3600
KEEP_LINES = 3000
TRIM_EVERY = 100
SAMPLE_SECONDS = 60
MAX_DATA = 2000


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""


def sample(sys_root: Path = Path("/sys"), proc_root: Path = Path("/proc")) -> dict:
    """Battery, the hottest sensor, load and memory right now."""
    result: dict = {}
    for supply in sorted((sys_root / "class/power_supply").glob("*")):
        if _read(supply / "type") == "Battery" and _read(supply / "scope") != "Device":
            capacity, power = _read(supply / "capacity"), _read(supply / "power_now")
            result["battery"] = int(capacity) if capacity.isdigit() else None
            result["charging"] = _read(supply / "status") in ("Charging", "Full")
            if power.isdigit():
                result["draw_watts"] = round(int(power) / 1e6, 1)
            break
    temps = [int(_read(p)) for p in (sys_root / "class/hwmon").glob("hwmon*/temp*_input") if _read(p).isdigit()]
    if temps:
        result["hottest_c"] = round(max(temps) / 1000, 1)
    load = _read(proc_root / "loadavg").split()
    if load:
        result["load"] = float(load[0])
    memory = {}
    for line in _read(proc_root / "meminfo").splitlines():
        key, _, value = line.partition(":")
        if key in ("MemTotal", "MemAvailable") and value.split():
            memory[key] = int(value.split()[0])
    if memory.get("MemTotal"):
        result["memory_used_pct"] = round(100 * (1 - memory.get("MemAvailable", 0) / memory["MemTotal"]))
    return result


class ActivityLog:
    def __init__(self, folder: Path = FOLDER, enabled: Callable[[], bool] = lambda: True,
                 clock: Callable[[], float] = time.time):
        self.folder = Path(folder)
        self.enabled = enabled
        self.clock = clock
        self._lock = threading.Lock()
        self._writes = 0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def record(self, category: str, kind: str, data: dict | None = None) -> bool:
        """Append one event. Refuses unknown categories and oversized data; never raises on I/O."""
        if category not in CATEGORIES or not isinstance(kind, str) or not kind or len(kind) > 40:
            return False
        if not self.enabled():
            return False
        entry = {"t": round(self.clock(), 1), "kind": kind}
        if isinstance(data, dict):
            entry.update({k: v for k, v in data.items() if k not in ("t", "kind")})
        line = json.dumps(entry, ensure_ascii=False)
        if len(line) > MAX_DATA:
            return False
        path = self.folder / f"{category}.jsonl"
        with self._lock:
            try:
                self.folder.mkdir(parents=True, exist_ok=True)
                with path.open("a", encoding="utf-8") as handle:
                    handle.write(line + "\n")
            except OSError:
                return False
            self._writes += 1
            if self._writes % TRIM_EVERY == 0:
                self._trim()
        return True

    def _trim(self) -> None:
        """Drop entries older than KEEP_SECONDS and beyond KEEP_LINES, per file."""
        oldest = self.clock() - KEEP_SECONDS
        for category in CATEGORIES:
            path = self.folder / f"{category}.jsonl"
            try:
                lines = path.read_text(encoding="utf-8").splitlines()
            except OSError:
                continue
            kept = []
            for line in lines[-KEEP_LINES:]:
                try:
                    if json.loads(line).get("t", 0) >= oldest:
                        kept.append(line)
                except ValueError:
                    continue
            if len(kept) != len(lines):
                temp = path.with_name(path.name + ".tmp")
                try:
                    temp.write_text("".join(line + "\n" for line in kept), encoding="utf-8")
                    os.replace(temp, path)
                except OSError:
                    pass

    def clear(self) -> None:
        with self._lock:
            for category in CATEGORIES:
                (self.folder / f"{category}.jsonl").unlink(missing_ok=True)

    def start(self) -> None:
        """Sample the system once a minute until stop()."""
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        with self._lock:
            self._trim()
        self._thread = threading.Thread(target=self._sample_loop, name="activity-sampler", daemon=True)
        self._thread.start()

    def _sample_loop(self) -> None:
        while not self._stop.is_set():
            try:
                values = sample()
                if values:
                    self.record("system", "sample", values)
            except Exception:  # noqa: BLE001  A bad sensor must not end the sampler.
                pass
            self._stop.wait(SAMPLE_SECONDS)

    def stop(self) -> None:
        self._stop.set()
