"""FastAPI router for Single-Character (1-1 RP) sessions and Player Personas."""

from __future__ import annotations

import copy
import time
import uuid
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

from rplab import schemas as rpformat
from rplab.api_sse import require_vault, sse_response, vault_ctx_dict
from rplab.domains import presence as v3_presence
from rplab.domains.constants import SCENE_VIBES
from rplab.pipeline import single_turn
from rplab.storage import db, vault
from rplab.world import state as world_state

router = APIRouter(prefix="/v4", tags=["single"])
LORE4_SCOPE = "lore4"


def _default_personas() -> list[dict[str, Any]]:
    return [{"id": "default", "name": "Nem", "gender": "nam", "persona": "", "is_default": True}]


@router.get("/personas")
async def list_personas(request: Request) -> Response:
    v, err = require_vault(request)
    if err:
        return err
    with vault.use(vault_ctx_dict(v)):
        items = db.get_vault_doc("personas", None)
        if not isinstance(items, list) or not items:
            items = _default_personas()
    return JSONResponse({"personas": items})


@router.post("/personas")
async def save_persona(request: Request) -> Response:
    v, err = require_vault(request)
    if err:
        return err
    try:
        body = await request.json()
    except ValueError:
        body = {}
    b = body if isinstance(body, dict) else {}
    name = str(b.get("name") or "").strip()
    if not name:
        return JSONResponse({"error": "Thiếu tên persona."}, 400)
    pid = str(b.get("id") or "").strip() or f"p_{uuid.uuid4().hex[:8]}"
    gender = str(b.get("gender") or "nam").strip()
    persona = str(b.get("persona") or "").strip()
    is_default = bool(b.get("is_default"))
    with vault.use(vault_ctx_dict(v)):
        items = db.get_vault_doc("personas", None)
        if not isinstance(items, list):
            items = _default_personas()
        entry = {"id": pid, "name": name, "gender": gender, "persona": persona, "is_default": is_default}
        if is_default:
            for it in items:
                it["is_default"] = False
        idx = next((i for i, it in enumerate(items) if it.get("id") == pid), None)
        if idx is not None:
            items[idx] = entry
        else:
            items.append(entry)
        db.save_vault_doc("personas", items)
    return JSONResponse({"personas": items, "persona": entry})


@router.delete("/personas/{pid}")
async def delete_persona(pid: str, request: Request) -> Response:
    v, err = require_vault(request)
    if err:
        return err
    with vault.use(vault_ctx_dict(v)):
        items = db.get_vault_doc("personas", None)
        if not isinstance(items, list):
            items = _default_personas()
        items = [it for it in items if it.get("id") != pid] or _default_personas()
        db.save_vault_doc("personas", items)
    return JSONResponse({"personas": items})


@router.post("/single/create")
async def create_single_session(request: Request) -> Response:
    v, err = require_vault(request)
    if err:
        return err
    try:
        body = await request.json()
    except ValueError:
        body = {}
    b = body if isinstance(body, dict) else {}
    with vault.use(vault_ctx_dict(v)):
        card_id = str(b.get("card_id") or "").strip()
        card_data = b.get("card_data")
        if card_id:
            item = db.get_library_item(card_id)
            if not item or item["kind"] != "char":
                return JSONResponse({"error": "Không tìm thấy nhân vật trong thư viện."}, 404)
            card_data = item["data"]
        if not isinstance(card_data, dict):
            return JSONResponse({"error": "Thiếu nhân vật để tạo phiên 1-1."}, 400)

        engine_mode = str(b.get("engine_mode") or "sim_lite")
        if engine_mode not in ("sim_lite", "direct"):
            engine_mode = "sim_lite"

        pack = rpformat.build_single_world_pack(
            card_data,
            user_name=str(b.get("user_name") or "Nem"),
            user_gender=str(b.get("user_gender") or "nam"),
            user_persona=str(b.get("user_persona") or ""),
            custom_style=str(b.get("custom_style") or ""),
            greeting_idx=int(b.get("greeting_idx") or 0),
            include_card_lore=b.get("include_card_lore", True) is not False,
        )
        cid = pack["cast"][0]["char_id"]
        pr = b.get("pronouns")
        if isinstance(pr, dict) and (pr.get("self") or pr.get("call") or pr.get("tag") or pr.get("level") is not None):
            edge = pack["relationships"]["edges"][cid]["user"]
            if pr.get("self"):
                edge["default"]["self"] = str(pr["self"]).strip()
            if pr.get("call"):
                edge["default"]["call"] = str(pr["call"]).strip()
            if pr.get("tag"):
                edge["tag"] = str(pr["tag"]).strip()
            if pr.get("level") is not None:
                edge["level"] = max(0, min(100, int(pr["level"])))
            edge["lock"] = "manual"

        state = v3_presence.ensure_v3_state(pack, world_state.new_state(pack))
        state["single_engine_mode"] = engine_mode
        if isinstance(b.get("lorebook_ids"), list):
            state["single_lorebook_ids"] = [str(x) for x in b["lorebook_ids"]]
        if card_id:
            state["single_source_card_id"] = card_id
        pack.pop("state", None)

        sid = f"single_{uuid.uuid4().hex[:10]}"
        cname = ((pack.get("characters") or {}).get(cid) or {}).get("meta", {}).get("name") or cid
        title = str(b.get("title") or "").strip() or cname
        db.upsert_session(sid, "single", title, pack, state, [])
        sess = db.get_session(sid)
    return JSONResponse({"ok": True, "session_id": sid, "session": sess})


@router.post("/single/{session_id}/greeting")
async def update_single_greeting(session_id: str, request: Request) -> Response:
    v, err = require_vault(request)
    if err:
        return err
    try:
        body = await request.json()
    except ValueError:
        body = {}
    b = body if isinstance(body, dict) else {}
    with vault.use(vault_ctx_dict(v)):
        sess = db.get_session(session_id)
        if not sess or sess.get("mode") != "single":
            return JSONResponse({"error": "Không tìm thấy phiên 1-1."}, 404)
        if sess.get("history"):
            return JSONResponse({"error": "Chỉ đổi lời mở đầu trước khi bắt đầu nhắn."}, 400)
        pack = copy.deepcopy(sess["pack"])
        smeta = pack.setdefault("single_meta", {})
        greetings = list(smeta.get("greetings") or [])
        if "greeting_idx" in b and greetings:
            idx = max(0, min(len(greetings) - 1, int(b["greeting_idx"])))
            smeta["greeting_idx"] = idx
            cname = (((pack.get("characters") or {}).get(smeta.get("char_id") or "") or {}).get("meta") or {}).get("name") or ""
            uname = (pack.get("user") or {}).get("name") or "Nem"
            pack.setdefault("opening", {})["narration"] = rpformat.fill_placeholders(greetings[idx], user_name=uname, char_name=cname)
        elif "narration" in b:
            pack.setdefault("opening", {})["narration"] = str(b["narration"] or "")
        db.upsert_session(session_id, "single", sess["title"], pack, sess["state"], sess["history"])
        updated = db.get_session(session_id)
    return JSONResponse({"ok": True, "session": updated})


@router.post("/single/{session_id}/config")
async def update_single_config(session_id: str, request: Request) -> Response:
    v, err = require_vault(request)
    if err:
        return err
    try:
        body = await request.json()
    except ValueError:
        body = {}
    b = body if isinstance(body, dict) else {}
    with vault.use(vault_ctx_dict(v)):
        sess = db.get_session(session_id)
        if not sess or sess.get("mode") != "single":
            return JSONResponse({"error": "Không tìm thấy phiên 1-1."}, 404)
        pack = copy.deepcopy(sess["pack"])
        state = copy.deepcopy(sess["state"])
        cid = str((pack.get("cast") or [{}])[0].get("char_id") or "")
        ents = state.setdefault("entities", {})

        if b.get("engine_mode") in ("sim_lite", "direct"):
            state["single_engine_mode"] = b["engine_mode"]
        if b.get("channel_type") in ("in_person", "dm_text"):
            ch = b["channel_type"]
            state["active_channel"] = {
                "channel_type": ch,
                "medium": "texting" if ch == "dm_text" else "spoken",
                "participants": ["user", cid],
                "group_id": None,
            }
            user_loc = (ents.get("user") or {}).get("location_id")
            if ch == "in_person" and user_loc and cid in ents:
                ents[cid]["location_id"] = user_loc
            state["interaction_frame"] = {
                "state_id": "remote_dm" if ch == "dm_text" else "public_room",
                "participants": ["user", cid],
                "sub_zone": "main_area",
                "location_id": user_loc,
                "channel_type": ch,
                "barrier_id": None,
                "sticky": ch == "dm_text",
            }
        if b.get("location_id") and b["location_id"] in (state.get("locations") or pack.get("locations") or {}):
            loc = str(b["location_id"])
            if "user" in ents:
                ents["user"]["location_id"] = loc
            if cid in ents and (state.get("active_channel") or {}).get("channel_type", "in_person") == "in_person":
                ents[cid]["location_id"] = loc
        if b.get("outfit") and cid in ents:
            ents[cid]["outfit"] = str(b["outfit"])
        if b.get("mood") and cid in ents:
            ents[cid]["mood"] = str(b["mood"])
        if b.get("scene_vibe") in SCENE_VIBES:
            state["scene_vibe"] = b["scene_vibe"]
        if "lorebook_ids" in b:
            state["single_lorebook_ids"] = list(b["lorebook_ids"]) if isinstance(b["lorebook_ids"], list) else None
        if isinstance(b.get("pronouns"), dict) and cid:
            pr = b["pronouns"]
            edge = state.setdefault("relationships", {}).setdefault("edges", {}).setdefault(cid, {}).setdefault("user", {
                "tag": "bạn trò chuyện 1-1", "level": 65, "default": {"self": "tui", "call": "bạn", "ref_3rd": "Bạn"}, "overrides": {},
            })
            if pr.get("self"):
                edge.setdefault("default", {})["self"] = str(pr["self"]).strip()
            if pr.get("call"):
                edge.setdefault("default", {})["call"] = str(pr["call"]).strip()
            if pr.get("tag") is not None:
                edge["tag"] = str(pr["tag"]).strip()
            if pr.get("level") is not None:
                edge["level"] = max(0, min(100, int(pr["level"])))
            edge["lock"] = "manual"

        db.upsert_session(session_id, "single", sess["title"], pack, state, sess["history"])
        updated = db.get_session(session_id)
    return JSONResponse({"ok": True, "state": updated["state"], "pack": updated["pack"]})


@router.post("/single/{session_id}/timeline")
async def single_timeline(session_id: str, request: Request) -> Response:
    v, err = require_vault(request)
    if err:
        return err
    try:
        body = await request.json()
    except ValueError:
        body = {}
    b = body if isinstance(body, dict) else {}
    action = str(b.get("action") or "list").strip()
    with vault.use(vault_ctx_dict(v)):
        sess = db.get_session(session_id)
        if not sess or sess.get("mode") != "single":
            return JSONResponse({"error": "Không tìm thấy phiên 1-1."}, 404)
        if action == "list":
            return JSONResponse({"checkpoints": db.list_checkpoints(session_id)})
        rev = int(b.get("simulation_revision", sess["state"].get("simulation_revision") or 0))
        try:
            res = db.timeline_action(
                session_id, rev, action,
                label=b.get("label"),
                checkpoint_id=b.get("checkpoint_id"),
                trace_sid=session_id,
            )
            return JSONResponse(res)
        except Exception as exc:  # noqa: BLE001
            return JSONResponse({"error": str(exc)}, 400)


@router.post("/single/{session_id}/turn")
async def single_turn_route(session_id: str, request: Request) -> Response:
    v, err = require_vault(request)
    if err:
        return err
    try:
        body = await request.json()
    except ValueError:
        body = {}
    b = body if isinstance(body, dict) else {}

    def _work(emit) -> None:
        options = db.get_settings("group")
        books = [bk for bk in db.get_lorebooks(LORE4_SCOPE) if isinstance(bk, dict) and bk.get("enabled", True)]
        single_turn.run_single_turn(session_id, b, options=options, lorebooks=books, emit=emit)

    return sse_response(v, route="/v4/single/turn", purpose="writer", session_id=session_id, worker=_work)


@router.post("/single/{session_id}/promote")
async def promote_single_to_world(session_id: str, request: Request) -> Response:
    """Clone a 1-1 session's pack into a World item in ``library_items`` for multi-NPC expansion."""
    v, err = require_vault(request)
    if err:
        return err
    with vault.use(vault_ctx_dict(v)):
        sess = db.get_session(session_id)
        if not sess or sess.get("mode") != "single":
            return JSONResponse({"error": "Không tìm thấy phiên 1-1."}, 404)
        pack = copy.deepcopy(sess["pack"])
        pack.pop("single_meta", None)
        pack.pop("state", None)
        pack["format"] = "world-v2"
        pack.setdefault("meta", {})["genre"] = "Mở rộng từ 1-1"
        if sess.get("title"):
            pack["meta"]["name"] = f"Thế giới · {sess['title']}"
        item = db.save_library_item("world", pack)
    return JSONResponse({"ok": True, "item": item})
