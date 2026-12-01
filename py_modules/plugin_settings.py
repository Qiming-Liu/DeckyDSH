"""The plugin's own settings: defaults for new dsh sessions."""
from __future__ import annotations

import json
import os
from pathlib import Path

import paths
import providers

# dsh permission presets a new session may start with. "auto" (model-reviewed
# actions) needs Harness's experimental Auto review and is offered later.
PERMISSIONS = ("workspace-write", "danger-full-access")
MODELS = providers.DEEPSEEK_MODELS
DEFAULTS = {"default_permission": "workspace-write", "workspace": str(paths.DEFAULT_WORKSPACE),
            "risk_accepted": False, "live_voice_text": True, "record_activity": True,
            "disabled_skills": [], "provider": providers.DEEPSEEK, "model": MODELS[0],
            "notify_on_reply": False, "show_text_input": False, "show_no_vision": False}


def _model_ok(values: dict) -> bool:
    if values["provider"] == providers.DEEPSEEK:
        return values["model"] in MODELS
    return values["provider"] in providers.PROVIDERS and providers.valid_model_id(values["model"])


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
    if values["default_permission"] == "danger-full-access" and not values["risk_accepted"]:
        raise ValueError("full access needs the risk confirmation")
    if not isinstance(values["workspace"], str) or not os.path.isabs(values["workspace"]):
        raise ValueError("workspace must be an absolute path")
    skills = values["disabled_skills"]
    if not isinstance(skills, list) or not all(isinstance(s, str) and 0 < len(s) <= 64 for s in skills):
        raise ValueError("disabled_skills must be a list of skill names")
    values["disabled_skills"] = sorted(set(skills))
    for key in ("risk_accepted", "live_voice_text", "record_activity", "notify_on_reply", "show_text_input",
                "show_no_vision"):
        values[key] = bool(values[key])
    target = path or paths.SETTINGS_FILE
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(target.name + ".tmp")
    temp.write_text(json.dumps(values, indent=2) + "\n", encoding="utf-8")
    os.replace(temp, target)
    Path(values["workspace"]).mkdir(parents=True, exist_ok=True)
    return values
