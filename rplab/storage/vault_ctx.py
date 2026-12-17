"""Per-request vault context (kept free of DB imports so ``db`` and ``llm`` can use it)."""

from __future__ import annotations

import contextvars
from contextlib import contextmanager
from typing import Iterator

# API keys a vault may hold (encrypted under its key). CUSTOM_API_KEY: the OpenAI-compatible provider;
# LOGIC_API_KEY: a Logic model on an OpenAI-compatible server of its own (rplab.providers.endpoints).
SECRET_NAMES = ("OPENROUTER_API_KEY", "GEMINI_API_KEY", "VERTEX_API_KEY", "VENICE_API_KEY", "CUSTOM_API_KEY", "LOGIC_API_KEY")

_CURRENT: contextvars.ContextVar[dict | None] = contextvars.ContextVar("rplab_vault", default=None)


def current() -> dict | None:
    """``{"id", "name", "owner", "keys"}`` of the vault serving this request, or None (legacy server)."""
    return _CURRENT.get()


@contextmanager
def use(ctx: dict | None) -> Iterator[None]:
    token = _CURRENT.set(ctx)
    try:
        yield
    finally:
        _CURRENT.reset(token)


def session_owner_clause() -> tuple[str, tuple]:
    """SQL filter for the sessions table in the current vault (empty when no vault is active)."""
    ctx = current()
    if ctx is None:
        return "", ()
    if ctx.get("owner"):
        return " AND (vault_id IS NULL OR vault_id = ?)", (ctx["id"],)
    return " AND vault_id = ?", (ctx["id"],)


def scope_name(scope: str) -> str:
    """Settings / lorebooks / editor worlds are keyed by scope; other vaults get a prefix."""
    ctx = current()
    if ctx is None or ctx.get("owner"):
        return scope
    return f"vault:{ctx['id']}:{scope}"


def env_override(name: str) -> str | None:
    """Key for ``name`` in the current vault. None = use the server's .env (owner / no vault)."""
    ctx = current()
    if ctx is None:
        return None
    value = (ctx.get("keys") or {}).get(name)
    if value:
        return value
    return None if ctx.get("owner") else ""


def owns(vault_id: str | None) -> bool:
    """True when a row stamped ``vault_id`` belongs to the current vault (always True without one)."""
    ctx = current()
    if ctx is None:
        return True
    if ctx.get("owner"):
        return vault_id in (None, ctx["id"])
    return vault_id == ctx["id"]


def stamp_id() -> str | None:
    """``vault_id`` to write on new rows: NULL for the owner (keeps pre-vault data in one place)."""
    ctx = current()
    return None if ctx is None or ctx.get("owner") else ctx["id"]
