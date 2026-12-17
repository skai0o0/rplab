"""FastAPI router for pure Chat + System Prompt LLM Test Playground (V1)."""

from __future__ import annotations

import time
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

from rplab.api_sse import require_vault, sse_response, vault_ctx_dict
from rplab.providers import llm
from rplab.storage import db, vault

router = APIRouter(prefix="/v4", tags=["playground"])


def _default_playground_state() -> dict[str, Any]:
    return {
        "config": {
            "provider": "openrouter",
            "model": "",
            "base_url": "",
            "temperature": 1.0,
            "top_p": 0.95,
            "max_tokens": 2048,
            "reasoning": "high",
            "json_mode": False,
            "or_providers": "",
            "or_quant": "",
            "or_fallbacks": True,
            "venice_cache_key": "rplab-pg-test",
            "include_venice_system_prompt": False,
        },
        "presets": [
            {
                "id": "blank",
                "name": "Trống (không System Prompt)",
                "system_prompt": "",
            },
            {
                "id": "vi_prose",
                "name": "Test văn phong tiếng Việt",
                "system_prompt": (
                    "Viết lời thoại và văn xuôi tiếng Việt tự nhiên, đời thường, không sáo rỗng hay dịch từ tiếng Anh. "
                    "Lời thoại đặt trong ngoặc kép \"...\", hành động và cảm xúc ngắn gọn lồng tự nhiên."
                ),
            },
            {
                "id": "logic_json",
                "name": "Test JSON có cấu trúc (Logic)",
                "system_prompt": (
                    "Chỉ trả về một object JSON hợp lệ theo yêu cầu của người dùng, không thêm giải thích hay markdown fence."
                ),
            },
        ],
        "chats": [
            {
                "id": "pg_default",
                "title": "Phiên test #1",
                "system_prompt": "",
                "messages": [],
                "updated_at": time.time(),
            }
        ],
    }


@router.get("/playground/state")
async def get_playground_state(request: Request) -> Response:
    v, err = require_vault(request)
    if err:
        return err
    with vault.use(vault_ctx_dict(v)):
        cur = db.get_vault_doc("playground_state", None)
        if not isinstance(cur, dict) or not cur.get("chats"):
            cur = _default_playground_state()
    return JSONResponse({"state": cur})


@router.put("/playground/state")
async def save_playground_state(request: Request) -> Response:
    v, err = require_vault(request)
    if err:
        return err
    try:
        body = await request.json()
    except ValueError:
        body = {}
    st = (body or {}).get("state")
    if not isinstance(st, dict):
        return JSONResponse({"error": "Thiếu state."}, 400)
    with vault.use(vault_ctx_dict(v)):
        db.save_vault_doc("playground_state", st)
    return JSONResponse({"ok": True})


@router.post("/playground/chat")
async def playground_chat(request: Request) -> Response:
    v, err = require_vault(request)
    if err:
        return err
    try:
        body = await request.json()
    except ValueError:
        body = {}
    b = body if isinstance(body, dict) else {}
    cfg = b.get("config") if isinstance(b.get("config"), dict) else {}
    sys_prompt = str(b.get("system_prompt") or "")
    raw_msgs = b.get("messages") if isinstance(b.get("messages"), list) else []

    msgs: list[dict[str, str]] = []
    if sys_prompt.strip():
        msgs.append({"role": "system", "content": sys_prompt})
    for m in raw_msgs:
        if not isinstance(m, dict):
            continue
        role = str(m.get("role") or "user")
        if role not in ("user", "assistant", "system"):
            role = "user"
        content = str(m.get("content") or "")
        if content:
            msgs.append({"role": role, "content": content})
    if not msgs or all(m["role"] == "system" for m in msgs):
        return JSONResponse({"error": "Cần ít nhất một tin nhắn để gửi."}, 400)

    prov = str(cfg.get("provider") or "openrouter").strip().lower()
    opts: dict[str, Any] = {
        "provider": prov,
        "model": str(cfg.get("model") or "").strip(),
        "base_url": str(cfg.get("base_url") or "").strip(),
        "temperature": float(cfg.get("temperature") if cfg.get("temperature") is not None else 1.0),
        "top_p": float(cfg.get("top_p") if cfg.get("top_p") is not None else 0.95),
        "max_tokens": max(64, min(32768, int(cfg.get("max_tokens") or 2048))),
        "reasoning": str(cfg.get("reasoning") or "off").strip().lower(),
        "json_mode": bool(cfg.get("json_mode")),
        "or_providers": str(cfg.get("or_providers") or ""),
        "or_quant": str(cfg.get("or_quant") or ""),
        "or_fallbacks": cfg.get("or_fallbacks", True) is not False,
        "include_venice_system_prompt": bool(cfg.get("include_venice_system_prompt", False)),
        "agy_byom_url": str(cfg.get("agy_byom_url") or ""),
        "safety": str(cfg.get("safety") or "BLOCK_ONLY_HIGH"),
    }
    cache_key = str(cfg.get("venice_cache_key") or "").strip() or None

    def _work(emit) -> None:
        t_start = time.monotonic()
        first_tok_at: float | None = None
        last_usage: dict[str, Any] = {}
        finish_reason = "stop"
        stream_fn = llm.stream_gemini if llm.is_gemini_provider(prov) else llm.stream_openai

        for ev in stream_fn(msgs, opts):
            et = ev.get("type")
            if et in ("reasoning", "content") and first_tok_at is None and ev.get("text"):
                first_tok_at = time.monotonic()
            if et == "notice":
                txt = str(ev.get("text") or "")
                if "Max tokens" in txt:
                    finish_reason = "length"
                elif "Bị chặn" in txt or "content_filter" in txt:
                    finish_reason = "content_filter"
            if et == "usage":
                last_usage = dict(ev)
                continue
            emit(ev)

        t_end = time.monotonic()
        total_ms = round((t_end - t_start) * 1000)
        ttft_ms = round(((first_tok_at or t_end) - t_start) * 1000)
        comp_toks = int(last_usage.get("completion_tokens") or 0)
        gen_secs = max(0.05, (t_end - (first_tok_at or t_start)))
        tok_per_s = round(comp_toks / gen_secs, 1) if comp_toks > 0 else None

        emit({
            "type": "usage",
            **last_usage,
            "ttft_ms": ttft_ms,
            "total_ms": total_ms,
            "tok_per_s": tok_per_s,
            "finish_reason": finish_reason,
        })
        emit({"type": "done"})

    return sse_response(v, route="/v4/playground/chat", purpose="playground", session_id=cache_key, worker=_work)
