"""FastAPI router for Creator Studio: Library CRUD, Engine Verify, Dry-Run, AI Co-Pilot, and Sandbox."""

from __future__ import annotations

import base64
import copy
import json
import logging
import struct
from typing import Any, Callable

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response
from starlette.concurrency import run_in_threadpool

from rplab import schemas as rpformat
from rplab.api_sse import require_vault, sse_response, vault_ctx_dict
from rplab.epistemic import lorebook as lore4
from rplab.pipeline import creator_assist, creator_preview
from rplab.providers import spend
from rplab.schemas import verify
from rplab.storage import db, vault

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/v4", tags=["creator"])
LORE4_SCOPE = "lore4"


def _parse_card_bytes(raw: bytes) -> dict:
    """Parse SillyTavern CCv2/CCv3 JSON or PNG (tEXt ccv3/chara) bytes."""
    if raw[:8] == b"\x89PNG\r\n\x1a\n":
        pos, found = 8, {}
        while pos + 8 <= len(raw):
            ln = struct.unpack(">I", raw[pos:pos + 4])[0]
            typ = raw[pos + 4:pos + 8]
            body = raw[pos + 8:pos + 8 + ln]
            if typ == b"tEXt" and b"\x00" in body:
                k, val = body.split(b"\x00", 1)
                found[k.decode("latin-1").lower()] = val
            pos += 12 + ln
        chunk = found.get("ccv3") or found.get("chara")
        if not chunk:
            raise ValueError("PNG không có dữ liệu character card (tEXt chara/ccv3)")
        card = json.loads(base64.b64decode(chunk).decode("utf-8"))
    else:
        card = json.loads(raw.decode("utf-8-sig"))
    d = card.get("data") or card
    if not isinstance(d, dict) or not d.get("name"):
        raise ValueError("Card không có tên nhân vật")
    return {"data": d}


def _clean_user(u: dict | None) -> dict[str, str]:
    u = u if isinstance(u, dict) else {}
    return {
        "name": str(u.get("name") or "Nem"),
        "gender": str(u.get("gender") or "nam"),
        "persona": str(u.get("persona") or ""),
    }


@router.get("/library")
async def list_library(request: Request, kind: str | None = None) -> Response:
    v, err = require_vault(request)
    if err:
        return err
    if kind is not None and kind not in ("char", "world"):
        return JSONResponse({"error": "kind phải là 'char' hoặc 'world'."}, 400)
    with vault.use(vault_ctx_dict(v)):
        db.ensure_library_migrated()
        items = db.list_library(kind)
    return JSONResponse({"items": items})


@router.get("/library/{item_id}")
async def get_library_item(item_id: str, request: Request) -> Response:
    v, err = require_vault(request)
    if err:
        return err
    with vault.use(vault_ctx_dict(v)):
        item = db.get_library_item(item_id)
    if not item:
        return JSONResponse({"error": "Không tìm thấy tài nguyên."}, 404)
    return JSONResponse({"item": item})


@router.post("/library")
async def create_library_item(request: Request) -> Response:
    v, err = require_vault(request)
    if err:
        return err
    try:
        body = await request.json()
    except ValueError:
        body = {}
    body = body if isinstance(body, dict) else {}
    with vault.use(vault_ctx_dict(v)):
        clone_from = str(body.get("clone_from") or "").strip()
        if clone_from:
            src = db.get_library_item(clone_from)
            if not src:
                return JSONResponse({"error": "Không tìm thấy bản gốc để nhân bản."}, 404)
            kind = src["kind"]
            data = copy.deepcopy(src["data"])
            meta = data.setdefault("meta", {})
            meta["name"] = f"{meta.get('name') or src['name']} (bản sao)"
            item = db.save_library_item(kind, data)
            return JSONResponse({"item": item})
        kind = str(body.get("kind") or "").strip()
        data = body.get("data")
        if kind not in ("char", "world") or not isinstance(data, dict):
            return JSONResponse({"error": "Thiếu kind ('char'|'world') hoặc data."}, 400)
        item = db.save_library_item(kind, data)
    return JSONResponse({"item": item})


@router.post("/library/import")
async def import_library_file(request: Request) -> Response:
    """Import .json (char-v2, rplab-char-1, world-v2, rplab-world-1, rplab-group-1, CCv2/3) or .png card."""
    v, err = require_vault(request)
    if err:
        return err
    raw = await request.body()
    if not raw:
        return JSONResponse({"error": "File rỗng."}, 400)
    save_now = request.query_params.get("save", "1") != "0"
    obj: dict | None = None
    is_png = raw[:8] == b"\x89PNG\r\n\x1a\n"
    if not is_png:
        try:
            obj = json.loads(raw.decode("utf-8-sig"))
        except Exception:
            obj = None
    try:
        with vault.use(vault_ctx_dict(v)):
            if isinstance(obj, dict) and obj.get("format") in ("world-v2", "rplab-world-1", "rplab-group-1"):
                pack, warnings = rpformat.load_world(obj)
                pack.pop("state", None)
                item = db.save_library_item("world", pack) if save_now else {"kind": "world", "data": pack}
                return JSONResponse({"kind": "world", "item": item, "warnings": warnings, "is_png": False})

            mo_dau = None
            converted = False
            if isinstance(obj, dict) and obj.get("format") in ("char-v2", "rplab-char-1"):
                char_raw = copy.deepcopy(obj)
                cid = (char_raw.get("id") or "").strip() or rpformat.slug(((char_raw.get("meta") or {}).get("name")) or char_raw.get("name") or "nhan_vat")
                char_raw["id"] = cid
                if char_raw.get("format") == "rplab-char-1":
                    converted = True
            else:
                char_raw, mo_dau = rpformat.ccv3_to_char(_parse_card_bytes(raw), [])
                converted = True
            member = rpformat.char_to_internal(char_raw)
            v2 = member["v2"]
            # Preserve greetings / scenario on char-v2 so 1-on-1 chat keeps them!
            if isinstance(obj, dict):
                if isinstance(obj.get("greetings"), list) and obj["greetings"]:
                    v2["greetings"] = [str(g) for g in obj["greetings"] if str(g).strip()]
                if obj.get("scenario"):
                    v2["scenario"] = str(obj["scenario"])
            if mo_dau:
                if mo_dau.get("loi_dan") and not v2.get("greetings"):
                    v2["greetings"] = [mo_dau["loi_dan"]]
                if mo_dau.get("boi_canh") and not v2.get("scenario"):
                    v2["scenario"] = mo_dau["boi_canh"]
            if not is_png:
                # Check if ST card had character_book -> attach hint
                d = (obj or {}).get("data") or obj or {}
                if isinstance(d.get("character_book"), dict):
                    v2.setdefault("meta", {})["_has_character_book"] = True
            item = db.save_library_item("char", v2) if save_now else {"kind": "char", "data": v2}
            return JSONResponse({
                "kind": "char",
                "item": item,
                "mo_dau": mo_dau,
                "converted": converted,
                "is_png": is_png,
            })
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"error": f"Không đọc được file: {exc}"}, 400)


@router.put("/library/{item_id}")
async def update_library_item(item_id: str, request: Request) -> Response:
    v, err = require_vault(request)
    if err:
        return err
    try:
        body = await request.json()
    except ValueError:
        body = {}
    data = (body or {}).get("data")
    if not isinstance(data, dict):
        return JSONResponse({"error": "Thiếu data."}, 400)
    with vault.use(vault_ctx_dict(v)):
        cur = db.get_library_item(item_id)
        if not cur:
            return JSONResponse({"error": "Không tìm thấy tài nguyên."}, 404)
        try:
            item = db.save_library_item(cur["kind"], data, item_id=item_id)
        except PermissionError as exc:
            return JSONResponse({"error": str(exc)}, 403)
    return JSONResponse({"item": item})


@router.delete("/library/{item_id}")
async def delete_library_item(item_id: str, request: Request) -> Response:
    v, err = require_vault(request)
    if err:
        return err
    with vault.use(vault_ctx_dict(v)):
        try:
            ok = db.delete_library_item(item_id)
        except PermissionError as exc:
            return JSONResponse({"error": str(exc)}, 403)
    if not ok:
        return JSONResponse({"error": "Không tìm thấy tài nguyên."}, 404)
    return JSONResponse({"ok": True})


@router.post("/creator/verify")
async def creator_verify(request: Request) -> Response:
    v, err = require_vault(request)
    if err:
        return err
    try:
        body = await request.json()
    except ValueError:
        body = {}
    kind = str((body or {}).get("kind") or "").strip()
    data = (body or {}).get("data")
    world = (body or {}).get("world")
    if kind == "char":
        return JSONResponse(verify.verify_char(data if isinstance(data, dict) else {}))
    if kind == "world":
        return JSONResponse(verify.verify_world(data if isinstance(data, dict) else {}))
    if kind == "lore":
        return JSONResponse(verify.verify_lorebook(data if isinstance(data, dict) else {}, world if isinstance(world, dict) else None))
    return JSONResponse({"error": "kind phải là 'char', 'world' hoặc 'lore'."}, 400)


@router.post("/creator/quick-fix")
async def creator_quick_fix(request: Request) -> Response:
    v, err = require_vault(request)
    if err:
        return err
    try:
        body = await request.json()
    except ValueError:
        body = {}
    kind = str((body or {}).get("kind") or "").strip()
    data = (body or {}).get("data")
    fix = (body or {}).get("fix")
    if kind not in ("char", "world") or not isinstance(data, dict) or not isinstance(fix, dict):
        return JSONResponse({"error": "Thiếu kind, data hoặc fix."}, 400)
    fixed = verify.apply_quick_fix(kind, data, fix)
    rep = verify.verify_char(fixed) if kind == "char" else verify.verify_world(fixed)
    return JSONResponse({"data": fixed, "report": rep})


@router.post("/creator/preview")
async def creator_preview_route(request: Request) -> Response:
    v, err = require_vault(request)
    if err:
        return err
    try:
        body = await request.json()
    except ValueError:
        body = {}
    b = body if isinstance(body, dict) else {}
    mode = str(b.get("mode") or "").strip()
    kind = str(b.get("kind") or "world").strip()
    data = b.get("data")
    if kind not in ("char", "world") or not isinstance(data, dict):
        return JSONResponse({"error": "Thiếu kind hoặc data."}, 400)
    try:
        with vault.use(vault_ctx_dict(v)):
            books = db.get_lorebooks(LORE4_SCOPE)
            settings = db.get_settings("group")
            user = _clean_user(b.get("user"))
            if mode == "pronouns":
                res = creator_preview.preview_pronouns(
                    kind, data,
                    location_id=b.get("location_id"),
                    channel=str(b.get("channel") or "in_person"),
                    situation=str(b.get("situation") or "normal"),
                    user=user,
                )
                return JSONResponse(res)
            if mode == "triggers":
                res = creator_preview.preview_triggers(
                    kind, data,
                    lorebooks=books,
                    speaker_id=b.get("speaker_id"),
                    location_id=b.get("location_id"),
                    channel=str(b.get("channel") or "in_person"),
                    vibe=str(b.get("vibe") or "lively"),
                    sample_text=str(b.get("sample_text") or ""),
                    user=user,
                )
                return JSONResponse(res)
            if mode == "zones":
                res = creator_preview.preview_zones(
                    kind, data,
                    lorebooks=books,
                    speaker_id=b.get("speaker_id"),
                    location_id=b.get("location_id"),
                    channel=str(b.get("channel") or "in_person"),
                    vibe=str(b.get("vibe") or "lively"),
                    sample_text=str(b.get("sample_text") or ""),
                    writer_style=str(b.get("writer_style") or settings.get("writer_style") or "neutral"),
                    user=user,
                )
                return JSONResponse(res)
            if mode == "schedule":
                if kind != "world":
                    return JSONResponse({"error": "Lịch sinh hoạt chỉ áp dụng cho World."}, 400)
                return JSONResponse(creator_preview.preview_schedule(data))
            return JSONResponse({"error": f"mode không hợp lệ: {mode}"}, 400)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"error": str(exc)}, 400)


def _run_assist_action(b: dict, emit: Callable[[dict[str, Any]], None] | None = None) -> dict:
    action = str(b.get("action") or "").strip()
    prefer_model = str(b.get("prefer_model") or "logic").strip()
    options = db.get_settings("group")
    if action == "draft_char":
        brief = str(b.get("brief") or "").strip()
        if not brief:
            raise ValueError("Vui lòng nhập mô tả ngắn ý tưởng.")
        return creator_assist.draft_char(
            brief,
            options,
            dialect=str(b.get("dialect") or ""),
            age_hint=str(b.get("age_hint") or ""),
            nsfw=bool(b.get("nsfw")),
            prefer_model=prefer_model,
            emit=emit,
        )
    if action == "draft_world":
        brief = str(b.get("brief") or "").strip()
        if not brief:
            raise ValueError("Vui lòng nhập mô tả ngắn ý tưởng.")
        existing_ids = list(b.get("char_ids") or [])
        existing_chars = []
        for cid in existing_ids:
            it = db.get_library_item(str(cid))
            if it and it["kind"] == "char":
                existing_chars.append(it["data"])
        return creator_assist.draft_world(
            brief,
            options,
            existing_chars=existing_chars,
            char_count=int(b.get("char_count") or 3),
            nsfw=bool(b.get("nsfw")),
            prefer_model=prefer_model,
            emit=emit,
        )
    kind = str(b.get("kind") or "char").strip()
    data = b.get("data")
    if not isinstance(data, dict):
        raise ValueError("Thiếu data.")
    if emit and action == "fix_issues":
        emit({"type": "phase", "label": "AI đang phân tích và sửa lỗi Verify…"})
    return creator_assist.assist_field(
        action, kind, data, options, payload=b.get("payload") if isinstance(b.get("payload"), dict) else {},
    )


@router.post("/creator/assist")
async def creator_assist_route(request: Request) -> Response:
    v, err = require_vault(request)
    if err:
        return err
    try:
        body = await request.json()
    except ValueError:
        body = {}
    b = body if isinstance(body, dict) else {}

    def _work() -> dict:
        with vault.use(vault_ctx_dict(v)), spend.tag(route="/v4/creator/assist"):
            return _run_assist_action(b)

    try:
        res = await run_in_threadpool(_work)
        return JSONResponse(res)
    except Exception as exc:  # noqa: BLE001
        logger.warning("POST /v4/creator/assist action=%s failed: %s", b.get("action"), exc)
        return JSONResponse({"error": str(exc)}, 400)


@router.post("/creator/assist-stream")
async def creator_assist_stream_route(request: Request) -> Response:
    v, err = require_vault(request)
    if err:
        return err
    try:
        body = await request.json()
    except ValueError:
        body = {}
    b = body if isinstance(body, dict) else {}

    def _work(emit: Callable[[dict[str, Any]], None]) -> None:
        try:
            res = _run_assist_action(b, emit=emit)
            emit({"type": "done", "result": res})
        except Exception as exc:  # noqa: BLE001
            logger.warning("POST /v4/creator/assist-stream action=%s failed: %s", b.get("action"), exc)
            emit({"type": "error", "text": str(exc)})

    return sse_response(v, route="/v4/creator/assist-stream", purpose="creator", worker=_work)


@router.post("/creator/sandbox-turn")
async def creator_sandbox_turn(request: Request) -> Response:
    v, err = require_vault(request)
    if err:
        return err
    try:
        body = await request.json()
    except ValueError:
        body = {}
    b = body if isinstance(body, dict) else {}
    kind = str(b.get("kind") or "char").strip()
    data = b.get("data")
    if kind not in ("char", "world") or not isinstance(data, dict):
        return JSONResponse({"error": "Thiếu kind hoặc data."}, 400)

    def _work(emit) -> None:
        options = db.get_settings("group")
        books = [bk for bk in db.get_lorebooks(LORE4_SCOPE) if isinstance(bk, dict) and bk.get("enabled", True)]
        creator_assist.run_sandbox_turn(
            kind,
            data,
            history=list(b.get("history") or []),
            user_msg=str(b.get("user_msg") or ""),
            speaker_id=b.get("speaker_id"),
            location_id=b.get("location_id"),
            channel=str(b.get("channel") or "in_person"),
            vibe=str(b.get("vibe") or "lively"),
            run_logic=bool(b.get("run_logic")),
            lorebooks=books,
            options=options,
            emit=emit,
        )

    return sse_response(v, route="/v4/creator/sandbox-turn", purpose="creator", worker=_work)


@router.post("/lore4/save-book")
async def save_lore4_book(request: Request) -> Response:
    """Create or update an ``rplab-lore-1`` book visually from the Studio."""
    v, err = require_vault(request)
    if err:
        return err
    try:
        body = await request.json()
    except ValueError:
        body = {}
    raw_book = (body or {}).get("book")
    prev_id = str((body or {}).get("prev_id") or "").strip()
    book, errors, warnings = lore4.parse_book(raw_book)
    if errors:
        return JSONResponse({"ok": False, "errors": errors, "warnings": warnings}, 400)
    assert book is not None
    with vault.use(vault_ctx_dict(v)):
        books = db.get_lorebooks(LORE4_SCOPE)
        target_id = prev_id or book["id"]
        old = next((b for b in books if b.get("id") == target_id or b.get("id") == book["id"]), None)
        if old is not None:
            book["enabled"] = old.get("enabled", True)
            books = [book if b is old else b for b in books]
        else:
            books.append(book)
        db.save_lorebooks(LORE4_SCOPE, books)
    return JSONResponse({"ok": True, "book": book, "books": books, "warnings": warnings})
