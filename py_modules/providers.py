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
    "xai": {"name": "xAI Grok", "env": "XAI_API_KEY", "auth": "bearer",
            "models_url": "https://api.x.ai/v1/models", "console": "console.x.ai"},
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


def chat_models(provider: str, listing: object) -> list[str]:
    """The chat model ids in a provider's model listing, sorted, newest-looking first."""
    if not isinstance(listing, dict):
        return []
    ids: list[str] = []
    if provider == "google":
        for entry in listing.get("models") or []:
            if not isinstance(entry, dict):
                continue
            if "generateContent" not in (entry.get("supportedGenerationMethods") or []):
                continue
            name = str(entry.get("name", "")).removeprefix("models/")
            if name.startswith("gemini"):
                ids.append(name)
    else:
        for entry in listing.get("data") or []:
            if isinstance(entry, dict) and isinstance(entry.get("id"), str):
                ids.append(entry["id"])
    ids = [model for model in dict.fromkeys(ids) if valid_model_id(model) and not _NOT_CHAT.search(model)]
    return sorted(ids, key=lambda model: (model.lower()), reverse=True)[:_MAX_MODELS]


def load_models() -> dict[str, list[str]]:
    """Each keyed provider's model ids, from its last key check. DeepSeek's are fixed."""
    try:
        stored = json.loads(models_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        stored = {}
    result: dict[str, list[str]] = {}
    if isinstance(stored, dict):
        for provider, models in stored.items():
            if provider in PROVIDERS and provider != DEEPSEEK and isinstance(models, list):
                result[provider] = [m for m in models if valid_model_id(m)]
    result[DEEPSEEK] = list(DEEPSEEK_MODELS)
    return result


def store_models(provider: str, models: list[str]) -> None:
    if provider == DEEPSEEK:
        return
    current = {k: v for k, v in load_models().items() if k != DEEPSEEK}
    current[provider] = models
    target = models_file()
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(target.name + ".tmp")
    temp.write_text(json.dumps(current, indent=1) + "\n", encoding="utf-8")
    os.replace(temp, target)


def default_model(provider: str, models: list[str]) -> str | None:
    """What a provider starts on when its key is added: a capable everyday model if listed."""
    if provider == DEEPSEEK:
        return DEEPSEEK_MODELS[0]
    preferred = {
        "openai": ("gpt-5", "gpt-4.1", "gpt-4o"),
        "anthropic": ("claude-sonnet", "claude-opus"),
        "google": ("gemini-3-flash", "gemini-2.5-flash", "gemini-flash-latest", "gemini"),
        "openrouter": ("deepseek/", "anthropic/claude-sonnet", "openai/gpt-5"),
        "moonshotai": ("kimi-k", "kimi-latest"),
        "moonshotai-cn": ("kimi-k", "kimi-latest"),
        "xai": ("grok-4", "grok"),
        "mistral": ("mistral-medium", "mistral-large"),
    }.get(provider, ())
    for prefix in preferred:
        # Dated snapshots sort after their alias; prefer the shortest match (the alias).
        matches = sorted((m for m in models if m.startswith(prefix)), key=lambda m: (len(m), m))
        if matches:
            return matches[0]
    return models[0] if models else None
