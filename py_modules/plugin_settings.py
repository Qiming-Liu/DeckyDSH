"""The plugin's own settings: defaults for new dsh sessions."""
from __future__ import annotations

import json
import os
import posixpath
import re
from pathlib import Path

import paths
import providers

# dsh permission presets a new session may start with. "auto" (model-reviewed
# actions) needs Harness's experimental Auto review and is offered later.
PERMISSIONS = ("read-only", "workspace-write", "danger-full-access")
# Folders besides the workspace that "workspace-write" may write in without asking.
MAX_WRITABLE_DIRS = 20
EFFORT = re.compile(r"^[A-Za-z0-9_-]{0,32}$")
MODELS = providers.DEEPSEEK_MODELS
# "" and the speech model's language codes (voice.LANGUAGES).
VOICE_LANGUAGES = ("", "auto", "zh", "en", "ja", "ko", "yue")
DEFAULTS = {"default_permission": "workspace-write", "workspace": str(paths.DEFAULT_WORKSPACE),
            "risk_accepted": False, "live_voice_text": True, "record_activity": True,
            "disabled_skills": [], "provider": providers.DEEPSEEK, "model": MODELS[0],
            "notify_on_reply": False, "show_text_input": False,
            # What the player speaks; "" follows Steam's language.
            "voice_language": "",
            # "" keeps the provider's default reasoning effort.
            "reasoning_effort": "", "writable_dirs": []}


def _model_ok(values: dict) -> bool:
    if values["provider"] == providers.DEEPSEEK:
        return values["model"] in MODELS
    return values["provider"] in providers.PROVIDERS and providers.valid_model_id(values["model"])


def _writable_dirs(value) -> list[str]:
    """Absolute, normalized, distinct folders; the root and the home folder itself are refused."""
    if not isinstance(value, list) or len(value) > MAX_WRITABLE_DIRS:
        raise ValueError("writable_dirs must be a short list of folders")
    result: list[str] = []
    for entry in value:
        if not isinstance(entry, str) or not posixpath.isabs(entry):
            raise ValueError("writable folders must be absolute paths")
        folder = posixpath.normpath(entry)
        if folder == "/" or folder == str(paths.USER_HOME):
            raise ValueError("that folder is too broad")
        if folder not in result:
            result.append(folder)
    return result


def load(path: Path | None = None) -> dict:
    try:
        stored = json.loads((path or paths.SETTINGS_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        stored = {}
    values = dict(DEFAULTS)
    if isinstance(stored, dict):
        values.update({key: stored[key] for key in DEFAULTS if key in stored})
    if values["workspace"] == str(paths.OLD_DEFAULT_WORKSPACE):
        values["workspace"] = DEFAULTS["workspace"]
    skills = values["disabled_skills"]
    values["disabled_skills"] = [s for s in skills if isinstance(s, str)] if isinstance(skills, list) else []
    try:
        values["writable_dirs"] = _writable_dirs(values["writable_dirs"])
    except ValueError:
        values["writable_dirs"] = []
    if not isinstance(values["reasoning_effort"], str) or not EFFORT.match(values["reasoning_effort"]):
        values["reasoning_effort"] = ""
    if values["voice_language"] not in VOICE_LANGUAGES:
        values["voice_language"] = ""
    if not _model_ok(values):
        values["provider"], values["model"] = providers.DEEPSEEK, MODELS[0]
    return values


def save(changes: dict, path: Path | None = None) -> dict:
    """Merge known keys, validate them, write atomically, and return the result."""
    values = load(path)
    for key, value in changes.items():
        if key not in DEFAULTS:
            raise ValueError(f"unknown setting {key}")
        values[key] = value
    if values["default_permission"] not in PERMISSIONS:
        raise ValueError("unknown permission preset")
    if not _model_ok(values):
        raise ValueError("unknown model")
    if values["voice_language"] not in VOICE_LANGUAGES:
        raise ValueError("unknown voice language")
    if values["default_permission"] == "danger-full-access" and not values["risk_accepted"]:
        raise ValueError("full access needs the risk confirmation")
    if not isinstance(values["workspace"], str) or not os.path.isabs(values["workspace"]):
        raise ValueError("workspace must be an absolute path")
    skills = values["disabled_skills"]
    if not isinstance(skills, list) or not all(isinstance(s, str) and 0 < len(s) <= 64 for s in skills):
        raise ValueError("disabled_skills must be a list of skill names")
    values["disabled_skills"] = sorted(set(skills))
    values["writable_dirs"] = _writable_dirs(values["writable_dirs"])
    if not isinstance(values["reasoning_effort"], str) or not EFFORT.match(values["reasoning_effort"]):
        raise ValueError("bad reasoning effort")
    for key in ("risk_accepted", "live_voice_text", "record_activity", "notify_on_reply", "show_text_input"):
        values[key] = bool(values[key])
    target = path or paths.SETTINGS_FILE
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(target.name + ".tmp")
    temp.write_text(json.dumps(values, indent=2) + "\n", encoding="utf-8")
    os.replace(temp, target)
    Path(values["workspace"]).mkdir(parents=True, exist_ok=True)
    return values
