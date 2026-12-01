"""The providers' API keys dsh uses, kept in DSH_HOME/.env (mode 600). Never logged."""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from pathlib import Path

import net
import paths
import providers

ENV_NAME = providers.PROVIDERS[providers.DEEPSEEK]["env"]
TIMEOUT = 15


def env_file() -> Path:
    return paths.DSH_HOME / ".env"


def clean(key: str) -> str:
    key = key.strip()
    if not key or len(key) > 256 or any(ch.isspace() or ord(ch) < 33 or ch in "\"'#$`\\" for ch in key):
        raise ValueError("invalid key")
    return key


def _request(url: str, provider: str, key: str) -> urllib.request.Request:
    auth = providers.PROVIDERS[provider]["auth"]
    headers = {"User-Agent": "DeckyDSH"}
    if auth == "anthropic":
        headers.update({"x-api-key": key, "anthropic-version": "2023-06-01"})
    elif auth == "google":
        headers["x-goog-api-key"] = key
    else:
        headers["Authorization"] = f"Bearer {key}"
    return urllib.request.Request(url, headers=headers)


def probe(key: str, provider: str = providers.DEEPSEEK, opener=net.open_url) -> tuple[str, list[str]]:
    """('ok', chat model ids), ('invalid', []) if the provider refused the key, or
    ('network', []) if it couldn't be asked."""
    spec = providers.PROVIDERS.get(provider)
    if spec is None:
        return "invalid", []
    try:
        key = clean(key)
    except ValueError:
        return "invalid", []
    try:
        if "key_url" in spec:
            with opener(_request(spec["key_url"], provider, key), timeout=TIMEOUT) as response:
                json.load(response)
        with opener(_request(spec["models_url"], provider, key), timeout=TIMEOUT) as response:
            data = json.load(response)
    except urllib.error.HTTPError as error:
        # Google answers a bad key with 400 API_KEY_INVALID.
        refused = error.code in (401, 403) or (provider == "google" and error.code == 400)
        return ("invalid" if refused else "network"), []
    except (urllib.error.URLError, TimeoutError, ConnectionError, OSError, ValueError):
        return "network", []
    if not isinstance(data, dict) or not isinstance(data.get("models" if provider in ("google", "xai") else "data"), list):
        return "network", []
    return "ok", providers.chat_models(provider, data)


def check(key: str, provider: str = providers.DEEPSEEK, opener=net.open_url) -> str:
    """'ok', 'invalid' (the provider refused it) or 'network' (couldn't ask)."""
    return probe(key, provider, opener)[0]


def read(provider: str = providers.DEEPSEEK) -> str | None:
    name = providers.PROVIDERS[provider]["env"]
    for line in _read_lines() or []:
        if line.startswith(name + "="):
            return line[len(name) + 1:] or None
    return None


def has_key(provider: str = providers.DEEPSEEK) -> bool:
    return provider in providers.PROVIDERS and read(provider) is not None


def keyed() -> list[str]:
    """The providers a key is saved for."""
    return [provider for provider in providers.PROVIDERS if read(provider) is not None]


def environment() -> dict[str, str]:
    """Every saved key under the variable dsh reads it from."""
    result = {}
    for provider in keyed():
        result[providers.PROVIDERS[provider]["env"]] = read(provider)
    return result


def save(key: str, provider: str = providers.DEEPSEEK) -> None:
    """Replace only this provider's line in the .env, keep any others, and write it readable by its owner alone."""
    key = clean(key)
    name = providers.PROVIDERS[provider]["env"]
    lines = [line for line in (_read_lines() or []) if not line.startswith(name + "=")]
    lines.append(f"{name}={key}")
    path = env_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(".env.tmp")
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as out:
        out.write("\n".join(lines) + "\n")
    os.chmod(temp, 0o600)
    os.replace(temp, path)


def use(key: str, provider: str = providers.DEEPSEEK, opener=net.open_url) -> str:
    """Check a key; when it works, save it with its model list and switch new chats to that
    provider. 'ok', 'invalid' or 'network'."""
    import plugin_settings
    result, models = probe(key, provider, opener)
    if result != "ok":
        return result
    model = providers.default_model(provider, models)
    if model is None:
        return "no_models"
    try:
        save(key, provider)
    except ValueError:
        return "invalid"
    providers.store_models(provider, models)
    values = plugin_settings.load()
    if values["provider"] != provider:
        plugin_settings.save({"provider": provider, "model": model})
    return "ok"


def _read_lines() -> list[str] | None:
    try:
        return env_file().read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
