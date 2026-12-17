"""Where each model call goes and which key it sends: the one place that decides it.

Key order (settled in 865f90a): a Logic server of its own uses ``LOGIC_API_KEY``; every other call uses
its provider's key. Each name is read from the vault first, then from ``.env`` (``env``). Settings and
turn options never hold a key: a key left there by an old page once silently replaced the one just saved
in the vault, and every call was refused with 401.
"""

from __future__ import annotations

import os
from typing import Callable

from rplab.storage import vault_ctx

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ENV_PATHS = [
    os.path.join(ROOT_DIR, "..", ".env"),
    os.path.join(ROOT_DIR, ".env"),
    os.path.join(ROOT_DIR, "web", ".env"),
]
DEFAULT_AGY_BYOM_URL = "http://127.0.0.1:24180"
DEFAULT_LOGIC_MODEL = "deepseek/deepseek-v4.1-flash-1214"

# The vault entries (then .env names) holding each provider's key, in the order they are tried.
PROVIDER_KEYS = {
    "openrouter": ("OPENROUTER_API_KEY",),
    "venice": ("VENICE_API_KEY",),
    "google": ("GEMINI_API_KEY",),
    "vertex": ("VERTEX_API_KEY", "GEMINI_API_KEY"),
    "custom": ("CUSTOM_API_KEY",),
}
# A Logic model on an OpenAI-compatible server other than the Writer's.
LOGIC_KEY = "LOGIC_API_KEY"

Env = Callable[[str], str]


def env(name: str) -> str:
    """A key or setting by name: the current vault's (a friend's vault sees only its own), else .env."""
    override = vault_ctx.env_override(name)
    if override is not None:
        return override
    if os.environ.get(name):
        return os.environ[name]
    for p in ENV_PATHS:
        if os.path.exists(p):
            with open(p, encoding="utf-8") as env_file:
                for line in env_file:
                    if line.strip().startswith(name + "="):
                        return line.split("=", 1)[1].strip()
    return ""


def _first(names, env_fn: Env | None) -> str:
    _env = env_fn or env
    for name in names:
        value = str(_env(name) or "").strip()
        if value:
            return value
    return ""


def provider_key(provider: str, env_fn: Env | None = None) -> str:
    """The key a call to ``provider`` sends ("" for agy-byom, which takes none)."""
    return _first(PROVIDER_KEYS.get((provider or "").strip().lower(), ()), env_fn)


def agy_byom_base_url(o=None, env_fn: Env | None = None) -> str:
    """Root URL of the local agy-byom gateway."""
    raw = (o or {}).get("agy_byom_url") or (env_fn or env)("AGY_BYOM_URL") or DEFAULT_AGY_BYOM_URL
    base = str(raw).strip().rstrip("/")
    low = base.lower()
    for suffix in ("/v1beta/models", "/v1beta", "/models"):
        if low.endswith(suffix):
            base = base[: -len(suffix)].rstrip("/")
            break
    return base or DEFAULT_AGY_BYOM_URL


def custom_base_url(raw) -> str:
    """Root of an OpenAI-compatible API (``.../v1``) from what a person may paste: the root or an endpoint under it."""
    base = str(raw or "").strip().rstrip("/")
    low = base.lower()
    for suffix in ("/chat/completions", "/completions", "/models"):
        if low.endswith(suffix):
            base = base[: -len(suffix)].rstrip("/")
            break
    return base


def logic_endpoint(options: dict, env_fn: Env | None = None):
    """The Logic call: an OpenRouter model id, or ``{provider, model, base_url, key, agy_byom_url}``.

    Logic on the Writer's OpenAI-compatible server needs no second Base URL or key. A server of its own
    takes ``LOGIC_API_KEY``; without one it is sent the OpenAI-compatible key, as before.
    """
    options = options or {}
    provider = (options.get("extract_provider") or "openrouter").strip().lower()
    model = (options.get("extract_model") or "").strip()
    if provider == "openrouter":
        return model or DEFAULT_LOGIC_MODEL
    writer_base = custom_base_url(options.get("base_url")) if (options.get("provider") or "") == "custom" else ""
    base = options.get("extract_base_url") or (writer_base if provider == "custom" else "")
    same_server = provider == "custom" and bool(writer_base) and custom_base_url(base) == writer_base
    own_server = provider == "custom" and bool(options.get("extract_base_url")) and not same_server
    key = _first((LOGIC_KEY,) + PROVIDER_KEYS["custom"], env_fn) if own_server else provider_key(provider, env_fn)
    return {
        "provider": provider,
        "model": model or ("gpt-6-luna" if provider == "agy_byom" else (options.get("model") or "")),
        "base_url": base,
        "key": key,
        "agy_byom_url": agy_byom_base_url(options, env_fn),
    }
