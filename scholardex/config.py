"""Provider-neutral AI configuration (legacy Gemini settings are migrated)."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

import toml

from .errors import ConfigError

CONFIG_DIR = Path.home() / ".scholardex"
CONFIG_PATH = CONFIG_DIR / "config.toml"
DEFAULT_MODEL = "gemini-3.5-flash-lite"
_DEFAULTS = {
    "gemini": (DEFAULT_MODEL, "https://generativelanguage.googleapis.com/v1beta"),
    "openai": ("", "https://api.openai.com/v1"),
    "anthropic": ("", "https://api.anthropic.com/v1"),
}
_ALIASES = {"openai-compatible": "openai", "google": "gemini"}
_KEY_ENV = {
    "gemini": ("GEMINI_API_KEY", "GOOGLE_API_KEY"),
    "openai": ("OPENAI_API_KEY",),
    "anthropic": ("ANTHROPIC_API_KEY",),
}


def normalize_provider(provider: str) -> str:
    if not isinstance(provider, str):
        raise ConfigError("Invalid AI provider.")
    provider = provider.strip().lower()
    provider = _ALIASES.get(provider, provider)
    if provider not in _DEFAULTS:
        raise ConfigError("Unknown AI provider. Choose gemini, openai (compatible), or anthropic.")
    return provider


def _defaults(provider: str) -> dict:
    model_name, base_url = _DEFAULTS[provider]
    return {"provider": provider, "api_key": "", "model": model_name, "base_url": base_url}


def _normalize_url(value: str) -> str:
    if not isinstance(value, str):
        raise ConfigError("Invalid AI base URL.")
    value = value.strip().rstrip("/")
    try:
        parsed = urlsplit(value)
        hostname = parsed.hostname
        _ = parsed.port
    except ValueError:
        raise ConfigError("Invalid AI base URL.") from None
    if (
        not hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or parsed.scheme not in ("http", "https")
        or any(c.isspace() for c in value)
        or (parsed.scheme == "http" and hostname not in ("localhost", "127.0.0.1", "::1"))
    ):
        raise ConfigError("Use an HTTPS AI base URL (HTTP is allowed only for loopback).")
    return value


def _normalize(raw: dict) -> dict:
    if not isinstance(raw, dict):
        raise ConfigError("Configuration must be a TOML table.")
    config = dict(raw)
    ai = raw.get("ai")
    legacy_config = ai is None
    if legacy_config:
        legacy = raw.get("gemini", {})
        if not isinstance(legacy, dict):
            raise ConfigError("Invalid legacy Gemini configuration.")
        ai = dict(legacy, provider="gemini")
    if not isinstance(ai, dict):
        raise ConfigError("Invalid AI configuration.")
    provider = normalize_provider(ai.get("provider", "gemini"))
    settings = _defaults(provider)
    settings.update({k: ai[k] for k in ("model", "api_key", "base_url") if k in ai})
    if any(not isinstance(settings[k], str) for k in ("model", "base_url", "api_key")):
        raise ConfigError("Model, API key and base URL must be strings.")
    settings["model"] = settings["model"].strip()
    if legacy_config and provider == "gemini" and settings["model"] == "gemini-2.5-flash":
        settings["model"] = DEFAULT_MODEL
    settings["base_url"] = _normalize_url(settings["base_url"] or _DEFAULTS[provider][1])
    config["ai"] = settings
    config.pop("gemini", None)
    return config


def load_config() -> dict:
    """Read and normalize config without requiring a key or creating a file."""
    if not CONFIG_PATH.exists():
        return {"ai": _defaults("gemini")}
    try:
        raw = toml.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except Exception:
        # TOML parser errors can include the offending line (possibly a secret).
        raise ConfigError("Could not read config file; check TOML syntax.") from None
    return _normalize(raw)


def save_config(config: dict) -> None:
    """Atomically replace the config using a private temporary file."""
    normalized = _normalize(config)
    temp = None
    try:
        CONFIG_PATH.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=CONFIG_PATH.parent,
            prefix=".config-", suffix=".tmp", delete=False
        ) as f:
            temp = Path(f.name)
            f.write(toml.dumps(normalized))
        if os.name != "nt":
            temp.chmod(0o600)
        os.replace(temp, CONFIG_PATH)
    except Exception:
        raise ConfigError("Could not save AI configuration.") from None
    finally:
        if temp is not None:
            try:
                temp.unlink(missing_ok=True)
            except OSError:
                pass


def update_ai_config(
    provider: str | None = None,
    api_key: str | None = None,
    model: str | None = None,
    base_url: str | None = None,
) -> dict:
    """Persist changes. Switching API endpoint or provider clears old keys.

    Pass an empty API key to remove a stored credential. An empty base URL
    restores the selected provider's default endpoint.
    """
    cfg = load_config()
    previous = cfg["ai"]
    selected = normalize_provider(provider) if provider is not None else previous["provider"]
    settings = (dict(previous) if selected == previous["provider"] else _defaults(selected))
    if base_url is not None:
        endpoint = _normalize_url(base_url or _DEFAULTS[selected][1])
        if endpoint != settings["base_url"]:
            settings["api_key"] = ""
        settings["base_url"] = endpoint
    if model is not None:
        if not isinstance(model, str) or not model.strip():
            raise ConfigError("AI model must not be empty.")
        settings["model"] = model.strip()
    if api_key is not None:
        settings["api_key"] = api_key.strip()
    cfg["ai"] = settings
    save_config(cfg)
    return load_config()["ai"]


def ai_settings(require_key: bool = False) -> dict:
    """Effective provider settings with environment-variable overrides.

    Provider-specific API keys are never sent to arbitrary endpoints; for
    a custom endpoint explicitly supply SCHOLARDEX_AI_API_KEY instead.
    """
    saved = load_config()["ai"]
    selected = normalize_provider(os.environ.get("SCHOLARDEX_AI_PROVIDER", saved["provider"]))
    settings = dict(saved) if selected == saved["provider"] else _defaults(selected)
    if "SCHOLARDEX_AI_BASE_URL" in os.environ:
        endpoint = _normalize_url(os.environ["SCHOLARDEX_AI_BASE_URL"] or _DEFAULTS[selected][1])
        if endpoint != settings["base_url"]:
            settings["api_key"] = ""
        settings["base_url"] = endpoint
    if "SCHOLARDEX_AI_MODEL" in os.environ:
        settings["model"] = os.environ["SCHOLARDEX_AI_MODEL"].strip()
    if "SCHOLARDEX_AI_API_KEY" in os.environ:
        settings["api_key"] = os.environ["SCHOLARDEX_AI_API_KEY"].strip()
    elif settings["base_url"] == _DEFAULTS[selected][1]:
        settings["api_key"] = next(
            (os.environ[var].strip() for var in _KEY_ENV[selected] if os.environ.get(var, "").strip()),
            settings["api_key"],
        )
    if require_key:
        if not settings["model"]:
            raise ConfigError("No AI model configured. Use scholardex config --set-model MODEL.")
        host = urlsplit(settings["base_url"]).hostname
        local_openai = selected == "openai" and host in ("localhost", "127.0.0.1", "::1")
        if not settings["api_key"] and not local_openai:
            raise ConfigError("No API key configured. Set SCHOLARDEX_AI_API_KEY or use scholardex config --set-key.")
        if settings["api_key"] and any(c in settings["api_key"] for c in "\r\n"):
            raise ConfigError("Invalid API key.")
    return settings


def api_key() -> str:
    """Compatibility accessor for the selected provider's key."""
    return ai_settings(require_key=True)["api_key"]


def model() -> str:
    """Compatibility accessor for the selected provider's model name."""
    return ai_settings()["model"]
