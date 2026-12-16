"""One ledger for every paid model call, so "where did the money go" has a single answer.

Costs used to live only inside each turn's X-Ray trace. A regenerated turn overwrote the old
trace, and background jobs (memory atoms, scene summaries) and dev runs (logic_eval, benchmark)
had no trace at all, so the OpenRouter bill could not be matched against anything.

Every call site that talks to a provider calls :func:`record` with the provider's own ``usage``
block. The row is tagged with the vault, the session, the HTTP route (or dev tool) and the purpose
(writer / logic / decision / embed / ...). Recording is off until :func:`enable` is called, so the
unit tests never write to a real database.
"""

from __future__ import annotations

import contextvars
import sys
import time
from contextlib import contextmanager
from typing import Iterator

_enabled = False
_db_path: str | None = None
_tag: contextvars.ContextVar[dict] = contextvars.ContextVar("rplab_spend_tag", default={})
_purpose: contextvars.ContextVar[str | None] = contextvars.ContextVar("rplab_spend_purpose", default=None)


def enable(db_path: str | None = None) -> None:
    """Start recording (server start-up and dev tools that spend real money)."""
    global _enabled, _db_path
    _enabled, _db_path = True, db_path


def disable() -> None:
    global _enabled
    _enabled = False


@contextmanager
def tag(**fields) -> Iterator[None]:
    """Attach ``session`` / ``route`` to every call made inside (copied into worker threads too)."""
    token = _tag.set({**_tag.get(), **{k: v for k, v in fields.items() if v}})
    try:
        yield
    finally:
        _tag.reset(token)


@contextmanager
def purpose(name: str) -> Iterator[None]:
    token = _purpose.set(name)
    try:
        yield
    finally:
        _purpose.reset(token)


def current_purpose() -> str | None:
    return _purpose.get()


def current_session() -> str | None:
    return _tag.get().get("session")


def set_purpose(name: str) -> None:
    """Label the rest of the current context (a background worker running in its own copied context)."""
    _purpose.set(name)


@contextmanager
def dev_run(name: str) -> Iterator[None]:
    """Wrap a dev tool (logic_eval, benchmark...): record its calls as ``dev:<name>`` and, when
    ``OPENROUTER_DEV_API_KEY`` is set (environment or .env), bill them to that key instead of the
    play key, so test runs never eat the budget friends play on."""
    import os

    from rplab.providers import llm

    dev_key = llm.env("OPENROUTER_DEV_API_KEY")
    if dev_key:
        os.environ["OPENROUTER_API_KEY"] = dev_key
        print(f"[{name}] using OPENROUTER_DEV_API_KEY", file=sys.stderr)
    enable(_db_path)
    with tag(route=f"dev:{name}"):
        yield


def cached_tokens(usage: dict | None) -> int | None:
    """Prompt tokens the provider actually served from its cache (OpenAI / OpenRouter / Gemini shapes)."""
    u = usage or {}
    det = u.get("prompt_tokens_details") or {}
    for v in (det.get("cached_tokens"), u.get("cached_tokens"), u.get("cachedContentTokenCount")):
        if isinstance(v, (int, float)):
            return int(v)
    return None


def record(usage: dict | None, *, model: str | None, provider: str | None = None,
           kind: str = "chat", ok: bool = True, gen_id: str | None = None) -> None:
    """Write one ledger row. Never raises: losing a row must not lose a turn."""
    if not _enabled:
        return
    try:
        from rplab.storage import db, vault_ctx

        u = usage or {}
        det = u.get("completion_tokens_details") or {}
        cost = u.get("cost")
        tag_now = _tag.get()
        vault = vault_ctx.current() or {}
        db.record_spend({
            "ts": time.time(),
            "vault_id": vault.get("id"),
            "session_id": tag_now.get("session"),
            "route": tag_now.get("route"),
            "purpose": _purpose.get() or kind,
            "model": model,
            "provider": provider or u.get("provider"),
            "prompt_tokens": u.get("prompt_tokens") or u.get("promptTokenCount"),
            "cached_tokens": cached_tokens(u),
            "completion_tokens": u.get("completion_tokens") or u.get("candidatesTokenCount"),
            "reasoning_tokens": det.get("reasoning_tokens") or u.get("reasoning_tokens") or u.get("thoughtsTokenCount"),
            "cost": float(cost) if isinstance(cost, (int, float)) else None,
            "ok": 1 if ok else 0,
            "gen_id": gen_id,
        }, db_path=_db_path)
    except Exception as err:  # pragma: no cover - ledger must never break a call
        print(f"spend ledger: {type(err).__name__}: {err}", file=sys.stderr)


def main(argv: list[str] | None = None) -> None:
    """``python -m rplab.providers.spend [--days N] [--db PATH]``: where the money went."""
    import argparse

    from rplab.storage import db

    ap = argparse.ArgumentParser(description="RP Lab spend report")
    ap.add_argument("--days", type=float, default=1.0)
    ap.add_argument("--db", default=None)
    a = ap.parse_args(argv)
    rep = db.spend_summary(since=time.time() - a.days * 86400, db_path=a.db)
    print(f"Last {a.days:g} day(s): ${rep['total']['cost']:.4f} over {rep['total']['calls']} calls")
    for title, key in (("By purpose", "by_purpose"), ("By model", "by_model"), ("By route", "by_route")):
        print(f"\n{title}:")
        for r in rep[key]:
            hit = f"{r['cached_tokens'] / r['prompt_tokens']:.0%}" if r["prompt_tokens"] else "-"
            print(f"  {r['name'] or '-':<44} ${r['cost']:.4f}  {r['calls']:>4} calls  "
                  f"prompt {r['prompt_tokens']:>8}  cache {hit:>4}  out {r['completion_tokens']:>7} "
                  f"(think {r['reasoning_tokens']})")


if __name__ == "__main__":
    main()
