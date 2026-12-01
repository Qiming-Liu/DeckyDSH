"""The model providers a player can bring a key for.

DeepSeek is served by dsh's own DeepSeek route with a fixed pair of models. Every other
provider runs through dsh's pi-ai adapter (`llm-pi-ai`), whose route names and key
variables are the ones below; its models are whatever the provider's model listing
returned when the key was checked, kept in MODELS_FILE.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

import paths

DEEPSEEK = "deepseek"
# DeepSeek's two models. Flash is the default: it reads images, so the agent can look at
# screenshots, and costs less; Pro reasons better at a higher price.
DEEPSEEK_MODELS = ("deepseek-flash", "deepseek-v4-pro")

# id: display name, the variable dsh reads the key from, how the key is checked
# (listing models needs a valid key and costs nothing), and where to make a key.
# `auth`: "bearer", "anthropic" (x-api-key), "google" (x-goog-api-key).
PROVIDERS: dict[str, dict] = {
    DEEPSEEK: {"name": "DeepSeek", "env": "DEEPSEEK_API_KEY", "auth": "bearer",
               "models_url": "https://api.deepseek.com/models", "console": "platform.deepseek.com"},
    "openai": {"name": "OpenAI", "env": "OPENAI_API_KEY", "auth": "bearer",
               "models_url": "https://api.openai.com/v1/models", "console": "platform.openai.com"},
    "anthropic": {"name": "Anthropic", "env": "ANTHROPIC_API_KEY", "auth": "anthropic",
                  "models_url": "https://api.anthropic.com/v1/models?limit=1000", "console": "console.anthropic.com"},
    "google": {"name": "Google Gemini", "env": "GEMINI_API_KEY", "auth": "google",
               "models_url": "https://generativelanguage.googleapis.com/v1beta/models?pageSize=1000",
               "console": "aistudio.google.com"},
    # OpenRouter lists models without a key, so the key is checked on its own endpoint first.
    "openrouter": {"name": "OpenRouter", "env": "OPENROUTER_API_KEY", "auth": "bearer",
                   "key_url": "https://openrouter.ai/api/v1/key",
                   "models_url": "https://openrouter.ai/api/v1/models", "console": "openrouter.ai/keys"},
    "moonshotai-cn": {"name": "Kimi (moonshot.cn)", "env": "MOONSHOT_API_KEY", "auth": "bearer",
                      "models_url": "https://api.moonshot.cn/v1/models", "console": "platform.moonshot.cn"},
    "moonshotai": {"name": "Kimi (moonshot.ai)", "env": "MOONSHOT_API_KEY", "auth": "bearer",
                   "models_url": "https://api.moonshot.ai/v1/models", "console": "platform.moonshot.ai"},
    # Its language-models listing says which models take images; /v1/models does not.
    "xai": {"name": "xAI Grok", "env": "XAI_API_KEY", "auth": "bearer",
            "models_url": "https://api.x.ai/v1/language-models", "console": "console.x.ai"},
    "mistral": {"name": "Mistral", "env": "MISTRAL_API_KEY", "auth": "bearer",
                "models_url": "https://api.mistral.ai/v1/models", "console": "console.mistral.ai"},
}

# Listings also hold embedding, speech, image and moderation models no chat can use.
_NOT_CHAT = re.compile(r"embed|tts|whisper|transcribe|audio|realtime|image|dall-e|moderation|search|"
                       r"davinci|babbage|instruct|ocr|vision-preview|imagen|veo|aqa|guard", re.I)
_MAX_MODELS = 400
_MODEL_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,127}$")


def models_file() -> Path:
    return paths.DATA_DIR / "models.json"


def valid_model_id(model: object) -> bool:
    return isinstance(model, str) and bool(_MODEL_ID.match(model))


# Whether a model can look at images, for listings that do not say. Claude 3 and later and
# every Gemini read images; OpenAI's do from GPT-4o and o1 on, except the small reasoning ones.
_OPENAI_VISION = re.compile(r"^(chatgpt-4o|gpt-4o|gpt-4\.1|gpt-4\.5|gpt-4-turbo|gpt-5|o1(?!-mini)|o3(?!-mini)|o4)")
_KIMI_VISION = re.compile(r"vision|kimi-k2\.5|kimi-k3|kimi-latest|thinking-preview")


def _vision(provider: str, model: str, entry: dict) -> bool:
    """Whether `model` reads images: the listing's own field where it has one, else its name."""
    if provider == "openrouter":
        return "image" in ((entry.get("architecture") or {}).get("input_modalities") or [])
    if provider == "xai":
        return "image" in (entry.get("input_modalities") or [])
    if provider == "mistral":
        return bool((entry.get("capabilities") or {}).get("vision"))
    if provider.startswith("moonshotai"):
        if isinstance(entry.get("supports_image_in"), bool):
            return entry["supports_image_in"]
        return bool(_KIMI_VISION.search(model))
    if provider == "anthropic":
        return not model.startswith(("claude-2", "claude-instant"))
    if provider == "google":
        return True
    if provider == "openai":
        return bool(_OPENAI_VISION.match(model))
    if provider == DEEPSEEK:
        return model == "deepseek-flash"
    return False


def chat_models(provider: str, listing: object) -> list[dict]:
    """The chat models in a provider's model listing as {id, vision}, newest-looking first."""
    if not isinstance(listing, dict):
        return []
    found: dict[str, dict] = {}
    for entry in listing.get("models" if provider in ("google", "xai") else "data") or []:
        if not isinstance(entry, dict):
            continue
        if provider == "google":
            if "generateContent" not in (entry.get("supportedGenerationMethods") or []):
                continue
            model = str(entry.get("name", "")).removeprefix("models/")
            if not model.startswith("gemini"):
                continue
        else:
            model = entry.get("id")
        if valid_model_id(model) and not _NOT_CHAT.search(model) and model not in found:
            found[model] = {"id": model, "vision": _vision(provider, model, entry)}
    return [found[model] for model in sorted(found, key=str.lower, reverse=True)][:_MAX_MODELS]


def _record(provider: str, model: object) -> dict | None:
    """A stored model; a bare id (from 1.0.4's first test builds) gets its vision from the name."""
    if isinstance(model, str):
        model = {"id": model, "vision": _vision(provider, model, {})}
    if isinstance(model, dict) and valid_model_id(model.get("id")):
        return {"id": model["id"], "vision": bool(model.get("vision"))}
    return None


def load_models() -> dict[str, list[dict]]:
    """Each keyed provider's models as {id, vision}, from its last key check. DeepSeek's are fixed."""
    try:
        stored = json.loads(models_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        stored = {}
    result: dict[str, list[dict]] = {}
    if isinstance(stored, dict):
        for provider, models in stored.items():
            if provider in PROVIDERS and provider != DEEPSEEK and isinstance(models, list):
                result[provider] = [r for r in (_record(provider, m) for m in models) if r]
    result[DEEPSEEK] = [{"id": model, "vision": _vision(DEEPSEEK, model, {})} for model in DEEPSEEK_MODELS]
    return result


def vision(provider: str, model: str) -> bool | None:
    """Whether a saved model reads images; None when it is not in the saved list."""
    for record in load_models().get(provider, []):
        if record["id"] == model:
            return record["vision"]
    return None


def store_models(provider: str, models: list[dict]) -> None:
    if provider == DEEPSEEK:
        return
    current = {k: v for k, v in load_models().items() if k != DEEPSEEK}
    current[provider] = models
    target = models_file()
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(target.name + ".tmp")
    temp.write_text(json.dumps(current, indent=1) + "\n", encoding="utf-8")
    os.replace(temp, target)


def default_model(provider: str, models: list[dict]) -> str | None:
    """What a provider starts on when picked: a capable everyday model that reads screenshots."""
    if provider == DEEPSEEK:
        return DEEPSEEK_MODELS[0]
    preferred = {
        "openai": ("gpt-5", "gpt-4.1", "gpt-4o"),
        "anthropic": ("claude-sonnet", "claude-opus"),
        "google": ("gemini-3-flash", "gemini-2.5-flash", "gemini-flash-latest", "gemini"),
        "openrouter": ("google/gemini-2.5-flash", "anthropic/claude-sonnet", "openai/gpt-5"),
        "moonshotai": ("kimi-k", "kimi-latest"),
        "moonshotai-cn": ("kimi-k", "kimi-latest"),
        "xai": ("grok-4", "grok"),
        "mistral": ("mistral-medium", "mistral-large"),
    }.get(provider, ())
    # Screenshots are how the agent sees the game, so a model that reads them comes first.
    for pool in ([m["id"] for m in models if m["vision"]], [m["id"] for m in models]):
        for prefix in preferred:
            # Dated snapshots sort after their alias; prefer the shortest match (the alias).
            matches = sorted((m for m in pool if m.startswith(prefix)), key=lambda m: (len(m), m))
            if matches:
                return matches[0]
        if pool:
            return pool[0]
    return None
