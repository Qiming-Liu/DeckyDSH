"""What dsh knows about the handheld: its persona, its skills and the instructions file.

dsh reads `$DSH_HOME/AGENTS.md` as user-global instructions at the start of every
session, and scans `$DSH_BUNDLED_SKILL_DIR` for skills at the lowest priority, so a
player's own skills of the same name win. The plugin owns its DSH_HOME, so it
rewrites that file with the current device facts each time dsh starts.

dsh has no switch to turn one skill off, so the player's choices in Settings > Skills
are applied by folder: dsh is pointed at a folder of links to the shipped skills that
are on, and the player's own skills that are off wait in `$DSH_HOME/skills-disabled`.
"""
from __future__ import annotations

import json
import os
import platform
import re
import shutil
from pathlib import Path

import paths

SKILLS_DIR = paths.PLUGIN_DIR / "skills"
# Links to the shipped skills that are on; this is the folder dsh is given.
ACTIVE_SKILLS_DIR = paths.DATA_DIR / "skills"
USER_SKILLS_DIR = paths.DSH_HOME / "skills"
USER_DISABLED_DIR = paths.DSH_HOME / "skills-disabled"
SKILL_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
TEMPLATE = paths.PLUGIN_DIR / "agent" / "instructions.md"
INSTRUCTIONS_FILE = paths.DSH_HOME / "AGENTS.md"
# Who the agent is. dsh renders it at the top of the system prompt; {{model}} is its variable.
PERSONA = (
    "You are DeckyDSH, an agent running on the player's SteamOS handheld gaming PC "
    "(Steam Deck, ROG Ally, Legion Go and similar), powered by the {{model}} model. "
    "The player talks to you from Steam's Quick Access menu in Game Mode, mostly by voice, "
    "with a controller in hand and no terminal in sight. You look after the device and the "
    "games on it for them: their library and game folders, saves, settings, storage, apps, "
    "system health, and changing things inside their single-player games after researching "
    "how. You look at what they are doing (the running game, the screen) before you guess, "
    "do the work yourself with your tools and skills, ask before anything that loses data or "
    "interrupts play, and answer briefly in the player's language."
)


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""


def _frontmatter(text: str) -> dict:
    if not text.startswith("---"):
        return {}
    end = text.find("\n---", 3)
    values = {}
    for line in text[3:end].splitlines():
        if ":" in line and not line.startswith(" "):
            key, value = line.split(":", 1)
            values[key.strip()] = value.strip().strip("'\"")
    return values


def skill_lines(directories: tuple[Path, ...] = (SKILLS_DIR,)) -> str:
    """One bullet per available skill: its name and the first clause of its description."""
    lines, seen = [], set()
    for directory in directories:
        for skill in sorted(directory.glob("*/SKILL.md")):
            meta = _frontmatter(_read(skill))
            if meta.get("name") and meta["name"] not in seen:
                seen.add(meta["name"])
                summary = meta.get("description", "").split(" - ")[0].rstrip(".")
                lines.append(f"  - `{meta['name']}`: {summary}.")
    return "\n".join(lines) or "  - (none installed)"


def _skill_entry(folder: Path, source: str, enabled: bool) -> dict | None:
    meta = _frontmatter(_read(folder / "SKILL.md"))
    if not meta:
        return None
    return {"id": folder.name, "name": meta.get("name") or folder.name, "description": meta.get("description", ""),
            "source": source, "enabled": enabled}


def list_skills(disabled=()) -> list[dict]:
    """The shipped skills, then the player's own, each with whether it is on."""
    disabled = set(disabled)
    folders = [*((f, "bundled", f.name not in disabled) for f in sorted(SKILLS_DIR.glob("*"))),
               *((f, "user", True) for f in sorted(USER_SKILLS_DIR.glob("*"))),
               *((f, "user", False) for f in sorted(USER_DISABLED_DIR.glob("*")))]
    result = []
    for folder, source, enabled in folders:
        entry = _skill_entry(folder, source, enabled) if folder.is_dir() else None
        if entry:
            result.append(entry)
    return result


# A skill folder copied in from elsewhere stays small: instructions and a few helpers.
MAX_SKILL_BYTES = 20 * 1024 * 1024


class SkillError(Exception):
    """Why a folder could not be added as a skill; `code` is translated by the frontend."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def add_user_skill(source: str | Path) -> str:
    """Copy `source`, a folder holding a SKILL.md with a name, into the player's skills
    (on). Returns the new skill's id, the folder's name."""
    folder = Path(source)
    if not folder.is_absolute() or not folder.is_dir():
        raise SkillError("not_folder")
    if not _frontmatter(_read(folder / "SKILL.md")).get("name"):
        raise SkillError("no_skill")
    skill_id = folder.name
    if not SKILL_NAME.match(skill_id):
        raise SkillError("bad_name")
    if any((parent / skill_id).exists() for parent in (USER_SKILLS_DIR, USER_DISABLED_DIR, SKILLS_DIR)):
        raise SkillError("exists")
    size = 0
    for path in folder.rglob("*"):
        if path.is_file() and not path.is_symlink():
            size += path.stat().st_size
            if size > MAX_SKILL_BYTES:
                raise SkillError("too_big")
    USER_SKILLS_DIR.mkdir(parents=True, exist_ok=True)
    # Links stay links rather than pulling in whatever they point at.
    shutil.copytree(folder, USER_SKILLS_DIR / skill_id, symlinks=True)
    return skill_id


def _user_folder(skill_id: str, enabled: bool) -> Path:
    if not SKILL_NAME.match(skill_id or ""):
        raise ValueError("bad skill name")
    return (USER_SKILLS_DIR if enabled else USER_DISABLED_DIR) / skill_id


def set_user_skill(skill_id: str, enabled: bool) -> None:
    """Turn one of the player's own skills on or off by moving its folder."""
    source, target = _user_folder(skill_id, not enabled), _user_folder(skill_id, enabled)
    if target.exists():
        return
    if not source.is_dir():
        raise ValueError("no such skill")
    target.parent.mkdir(parents=True, exist_ok=True)
    os.replace(source, target)


def delete_user_skill(skill_id: str) -> None:
    """Delete one of the player's own skills; shipped skills can only be turned off."""
    for enabled in (True, False):
        folder = _user_folder(skill_id, enabled)
        if folder.is_dir():
            shutil.rmtree(folder)
            return
    raise ValueError("no such skill")


def prepare_skills(disabled=()) -> Path:
    """Fill ACTIVE_SKILLS_DIR with links to the shipped skills that are on and return it.
    Links keep each script's real location, so a skill still finds the scripts of a
    sibling skill that is off."""
    disabled = set(disabled)
    if ACTIVE_SKILLS_DIR.is_symlink() or ACTIVE_SKILLS_DIR.is_file():
        ACTIVE_SKILLS_DIR.unlink()
    ACTIVE_SKILLS_DIR.mkdir(parents=True, exist_ok=True)
    for entry in ACTIVE_SKILLS_DIR.iterdir():
        if entry.is_symlink() or entry.is_file():
            entry.unlink()
        else:
            shutil.rmtree(entry)
    for skill in sorted(SKILLS_DIR.glob("*/SKILL.md")):
        folder = skill.parent
        if folder.name in disabled:
            continue
        try:
            os.symlink(folder, ACTIVE_SKILLS_DIR / folder.name, target_is_directory=True)
        except OSError:  # No links on this filesystem: a copy works the same for dsh.
            shutil.copytree(folder, ACTIVE_SKILLS_DIR / folder.name)
    return ACTIVE_SKILLS_DIR


def _os_release() -> dict:
    values = {}
    for line in _read(Path("/etc/os-release")).splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            values[key] = value.strip('"')
    return values


def _gb(size: int) -> str:
    return f"{size / 1e9:.1f} GB"


def _steam_libraries(home: Path) -> list[Path]:
    root = home / ".local" / "share" / "Steam"
    if not (root / "steamapps").is_dir():
        return []
    folders = [root]
    for line in _read(root / "steamapps" / "libraryfolders.vdf").splitlines():
        parts = line.strip().split('"')
        if len(parts) >= 4 and parts[1].lower() == "path":
            path = Path(parts[3])
            if path.resolve() != root.resolve():
                folders.append(path)
    return folders


def device_lines(home: Path = paths.USER_HOME) -> str:
    vendor = _read(Path("/sys/class/dmi/id/sys_vendor"))
    model = _read(Path("/sys/class/dmi/id/product_name"))
    release = _os_release()
    lines = [
        f"- Device: {' '.join(part for part in (vendor, model) if part) or 'unknown'}",
        f"- OS: {release.get('PRETTY_NAME') or release.get('NAME', 'unknown')} (id `{release.get('ID', '?')}`, "
        f"version {release.get('VERSION_ID') or release.get('VERSION', '?')}), kernel {platform.release()}",
        f"- Home: `{home}`",
    ]
    libraries = _steam_libraries(home)
    if libraries:
        lines.append("- Steam libraries (free space when dsh started):")
        for folder in libraries:
            try:
                stat = os.statvfs(folder)
                free = f"{_gb(stat.f_bavail * stat.f_frsize)} free of {_gb(stat.f_blocks * stat.f_frsize)}"
            except OSError:
                free = "not mounted"
            lines.append(f"  - `{folder}`: {free}")
    else:
        lines.append("- Steam: no library found in `~/.local/share/Steam`")
    return "\n".join(lines)


def os_line() -> str:
    release = _os_release()
    name = release.get("ID", "")
    if name == "steamos":
        return "This is SteamOS (Arch based). Updates come from Steam's Settings > System."
    if "bazzite" in name or release.get("VARIANT_ID") in ("bazzite", "bazzite-deck"):
        return "This is Bazzite (Fedora Atomic). `ujust` runs maintenance tasks; `ujust update` updates everything."
    return f"This is {release.get('PRETTY_NAME', 'a Linux system')}."


NOTES_FILE = "player-notes.md"
NOTES_LIMIT = 6000


def notes(workspace: str) -> str:
    """What the agent wrote down about the player in earlier chats, capped in size."""
    text = _read(Path(workspace) / NOTES_FILE)
    if len(text) > NOTES_LIMIT:
        text = text[:NOTES_LIMIT].rsplit("\n", 1)[0] + "\n(cut here; the file is longer than it should be)"
    return text or "(nothing yet)"


# While the caveman skill is on in Settings > Skills, every chat answers in its style.
CAVEMAN_LINE = ("- Caveman mode is on for every chat: load the `caveman` skill before your first\n"
                "  reply and follow it in every reply, unless the player asks for normal replies.\n")


def style_line(skills_dir: Path) -> str:
    return CAVEMAN_LINE if (skills_dir / "caveman" / "SKILL.md").is_file() else ""


def render(workspace: str, home: Path = paths.USER_HOME, skills_dir: Path = SKILLS_DIR) -> str:
    text = _read(TEMPLATE)
    # The notes go in last, so text in them is never taken for a placeholder.
    return (text.replace("{style}", style_line(skills_dir))
            .replace("{skills}", skill_lines((USER_SKILLS_DIR, skills_dir)))
            .replace("{os_line}", os_line())
            .replace("{workspace}", workspace)
            .replace("{device}", device_lines(home))
            .replace("{notes}", notes(workspace))) + "\n"


def write_instructions(workspace: str, disabled=()) -> None:
    """Link the skills that are on and write `$DSH_HOME/AGENTS.md` for the dsh about to start."""
    skills_dir = prepare_skills(disabled)
    INSTRUCTIONS_FILE.parent.mkdir(parents=True, exist_ok=True)
    temp = INSTRUCTIONS_FILE.with_name(INSTRUCTIONS_FILE.name + ".tmp")
    temp.write_text(render(workspace, skills_dir=skills_dir), encoding="utf-8")
    os.replace(temp, INSTRUCTIONS_FILE)


def environment(workspace: str) -> dict:
    """Environment entries every dsh the plugin starts needs for the shipped skills: where they
    are, and where their scripts put screenshots and save backups (inside the workspace, so the
    sandbox lets them write there)."""
    if not SKILLS_DIR.is_dir():
        return {}
    return {"DSH_BUNDLED_SKILL_DIR": str(ACTIVE_SKILLS_DIR),
            "DSH_SCREENSHOT_DIR": str(Path(workspace) / "screenshots"),
            "DSH_SAVE_BACKUP_DIR": str(Path(workspace) / "save-backups"),
            "DSH_ACTIVITY_DIR": str(paths.ACTIVITY_DIR)}


SCREENSHOT_SCRIPT = SKILLS_DIR / "player-context" / "scripts" / "context.py"


def take_screenshot(workspace: str, run=None) -> str:
    """The screen as a PNG in the workspace's screenshots folder, taken the way the agent's
    player-context skill takes it; returns its path. Raises RuntimeError when no method worked."""
    import installer
    import subprocess
    python = shutil.which("python3") or "python3"
    env = installer.dsh_environment()
    env.update(environment(workspace))
    result = (run or subprocess.run)([python, str(SCREENSHOT_SCRIPT), "screenshot"], env=env,
                                     capture_output=True, text=True, timeout=30)
    try:
        return json.loads(result.stdout)["path"]
    except (ValueError, KeyError, TypeError) as error:
        raise RuntimeError((result.stderr or result.stdout).strip()[-300:] or "no screenshot") from error
