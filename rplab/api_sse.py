"""Shared vault context and SSE streaming helpers for FastAPI ``/v4/*`` routers."""

from __future__ import annotations

import contextlib
import contextvars
import json
import queue
import threading
from typing import Any, Callable, Iterator

from fastapi import Request
from fastapi.responses import JSONResponse, StreamingResponse

from rplab import turn_registry
from rplab.providers import spend
from rplab.storage import vault

HEARTBEAT_SECS = 10


def require_vault(request: Request) -> tuple[dict | None, JSONResponse | None]:
    """Verify the request's vault cookie using ``web.v4_app`` (avoids circular imports)."""
    from web import v4_app

    v = v4_app.opened_vault(request)
    if not v:
        return None, JSONResponse({"error": "Vault đang khóa."}, 401)
    return v, None


def vault_ctx_dict(v: dict) -> dict:
    from web import v4_app

    return v4_app._ctx(v)


def sse_response(
    v: dict,
    *,
    route: str,
    purpose: str | None = None,
    session_id: str | None = None,
    worker: Callable[[Callable[[dict[str, Any]], None]], None],
) -> StreamingResponse:
    """Run ``worker(emit)`` in a background thread inside vault + spend context and stream SSE."""
    q: queue.Queue = queue.Queue()
    done = object()

    def emit(ev: dict[str, Any]) -> None:
        q.put(f"data: {json.dumps(ev, ensure_ascii=False)}\n\n".encode("utf-8"))

    ctx = vault_ctx_dict(v)

    def _run() -> None:
        purpose_ctx = spend.purpose(purpose) if purpose else contextlib.nullcontext()
        try:
            with vault.use(ctx), spend.tag(session=session_id, route=route), purpose_ctx:
                worker(emit)
        except turn_registry.TurnStopped:
            pass  # the player stopped it: nothing to report
        except Exception as exc:  # noqa: BLE001
            emit({"type": "error", "text": str(exc)})
        finally:
            q.put(done)

    threading.Thread(target=contextvars.copy_context().run, args=(_run,), daemon=True).start()

    def _chunks() -> Iterator[bytes]:
        while True:
            try:
                item = q.get(timeout=HEARTBEAT_SECS)
            except queue.Empty:
                yield b": ping\n\n"
                continue
            if item is done:
                return
            yield item

    return StreamingResponse(
        _chunks(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
