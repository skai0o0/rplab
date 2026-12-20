"""``/v4/turns/*``: how a turn ended, stopping one, and whether any is running."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

from rplab import turn_registry
from rplab.api_sse import require_vault, vault_ctx_dict
from rplab.storage import vault

router = APIRouter(prefix="/v4/turns")


def _refused(request: Request, session_id: str, request_id: str) -> JSONResponse | None:
    v, err = require_vault(request)
    if err:
        return err
    if not session_id or not request_id:
        return JSONResponse({"error": "Thiếu session_id hoặc request_id."}, 400)
    with vault.use(vault_ctx_dict(v)):
        if not vault.may_access_session(session_id):
            return JSONResponse({"error": "Phiên này thuộc vault khác."}, 403)
    return None


@router.get("/status")
def turn_status(request: Request, session_id: str = "", request_id: str = "") -> Response:
    # ``error`` is the body key for a failed request, so the turn's own error travels as ``reason``.
    refused = _refused(request, session_id, request_id)
    if refused:
        return refused
    st = turn_registry.status(request_id, session_id)
    return JSONResponse({"status": st["status"], "reason": st["error"], "info": st["info"]})


@router.post("/stop")
async def stop_turn(request: Request) -> Response:
    try:
        body = await request.json()
    except ValueError:
        body = None
    body = body if isinstance(body, dict) else {}
    session_id, request_id = str(body.get("session_id") or ""), str(body.get("request_id") or "")
    refused = _refused(request, session_id, request_id)
    if refused:
        return refused
    turn_registry.cancel(request_id)
    return JSONResponse({"ok": True})


@router.get("/running")
def running_turns(request: Request) -> Response:
    """For ``deploy/update.sh``, which waits for running turns before it restarts the server."""
    if not request.client or request.client.host not in ("127.0.0.1", "::1"):
        return JSONResponse({"error": "Chỉ dùng trên máy chủ."}, 403)
    return JSONResponse({"running": turn_registry.running_count()})
