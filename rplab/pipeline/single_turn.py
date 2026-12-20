"""Single-character (1-1 RP) turn execution supporting ``sim_lite`` and ``direct`` modes.

Runs on the unified V4 state (``STATE_VERSION = 1``), reuses ``compile_turn``,
``writer.render_turn``, ``commit_v3_npc_reply``, ``turn_snapshots``, and ``traces``
while keeping 1-1 sessions fast and free of multi-NPC overhead.
"""

from __future__ import annotations

import copy
import time
from typing import Any, Callable

from rplab import schemas as rpformat, turn_registry
from rplab.domains import living_world, presence as v3_presence
from rplab.domains.constants import SCENE_VIBES, TENSION_TO_VIBE
from rplab.epistemic import projection as v3_epistemic
from rplab.pipeline import group, orchestrator, v3_pipeline, writer as turn_writer
from rplab.providers import decisions, endpoints, llm, spend
from rplab.storage import db, prompts, settings as rp_settings
from rplab.world.state import normalize_state


def _stream_fn_for(provider: str | None):
    return llm.stream_gemini if llm.is_gemini_provider(provider) else llm.stream_openai


def _writer_streams() -> dict[str, Any]:
    return {"openai": llm.stream_openai, "gemini": llm.stream_gemini}


def _name(pack: dict, cid: str) -> str:
    if cid == "user":
        return str((pack.get("user") or {}).get("name") or "Bạn")
    return str((((pack.get("characters") or {}).get(cid) or {}).get("meta") or {}).get("name") or cid)


def run_single_turn(
    session_id: str,
    req: dict[str, Any],
    *,
    options: dict[str, Any],
    lorebooks: list[dict[str, Any]],
    emit: Callable[[dict[str, Any]], None],
) -> None:
    """Run one 1-1 turn under its request id, so it can be stopped and its result asked for later."""
    request_id = str(req.get("request_id") or "").strip()
    with turn_registry.track(request_id, session_id):
        _run(session_id, req, options=options, lorebooks=lorebooks, emit=turn_registry.event_writer(request_id, emit))


def _run(
    session_id: str,
    req: dict[str, Any],
    *,
    options: dict[str, Any],
    lorebooks: list[dict[str, Any]],
    emit: Callable[[dict[str, Any]], None],
) -> None:
    """Execute one 1-1 RP turn (``sim_lite`` or ``direct``) and emit SSE frames."""
    t0 = time.time()
    sess = db.get_session(session_id)
    if not sess or sess.get("mode") != "single":
        raise ValueError("Không tìm thấy phiên chat 1-1.")

    pack = sess.get("pack") or {}
    if pack.get("format") != "world-v2":
        pack, _ = rpformat.load_world(pack)
    cast = pack.get("cast") or []
    if not cast:
        raise ValueError("Phiên 1-1 không có nhân vật.")
    cid = str(cast[0]["char_id"])
    cname = _name(pack, cid)

    raw_state = copy.deepcopy(sess.get("state") or {})
    state = v3_presence.ensure_v3_state(pack, normalize_state(pack, raw_state))
    history = group.rp_history(sess.get("history") or [])
    v3_epistemic.sanitize_legacy_history_witnesses(pack, state, history)

    request_id = str(req.get("request_id") or "").strip()
    revision = int(state.get("simulation_revision") or 0)
    regen = req.get("regenerate_index")
    seen = req.get("simulation_revision")  # what the player had on screen when they sent this

    if regen is not None:
        if not isinstance(regen, int) or not (0 <= regen < len(history)):
            raise ValueError("Vị trí tạo lại không hợp lệ.")
        snap = db.turn_snapshot(session_id, history[regen])
        if isinstance(snap, dict) and isinstance(snap.get("entities"), dict):
            state = v3_presence.ensure_v3_state(pack, normalize_state(pack, snap))
        history = history[:regen]
    elif request_id:
        cached = db.check_simulation_turn(session_id, request_id, revision)
        if cached is not None:
            emit({"type": "state", "state": cached["state"], "info": cached.get("info") or {}})
            emit({**cached, "type": "commit"})
            emit({"type": "done"})
            return
    if isinstance(seen, int) and seen != revision:
        raise ValueError("Phiên đã thay đổi. Hãy tải lại trước khi tiếp tục.")

    state_before = copy.deepcopy(state)
    o = {"provider": "openrouter", **rp_settings.strip_secrets(options)}
    if not o.get("provider"):
        o["provider"] = "openrouter"
    engine_mode = str(req.get("engine_mode") or state.get("single_engine_mode") or "sim_lite")
    if engine_mode not in ("sim_lite", "direct"):
        engine_mode = "sim_lite"
    state["single_engine_mode"] = engine_mode

    allowed_lb = state.get("single_lorebook_ids")
    if isinstance(allowed_lb, list):
        allow_set = set(allowed_lb)
        active_books = [b for b in (lorebooks or []) if b.get("id") in allow_set]
    else:
        active_books = list(lorebooks or [])

    user_input = str(req.get("user_msg") or "").strip()
    channel_override = str(req.get("channel_override") or "auto")
    director_note = str(req.get("director_note") or "").strip()[:900]

    if user_input:
        next_tid = max([int(m.get("turn_id") or 0) for m in history] + [0]) + 1
        history.append({"speaker": "user", "content": user_input, "turn_id": next_tid})

    or_key = endpoints.provider_key("openrouter")
    embedder = None if engine_mode == "direct" else v3_pipeline.make_embedder(or_key, o, db_path=db.DB_PATH)
    extra_cost = 0.0

    if engine_mode == "direct":
        emit({"type": "phase", "phase": "1", "label": "Chế độ nhanh (Direct)..."})
        ch_cur = (state.get("active_channel") or {}).get("channel_type") or "in_person"
        ch = channel_override if channel_override in ("in_person", "dm_text") else ("dm_text" if ch_cur == "dm_text" else "in_person")
        ents = state.setdefault("entities", {})
        user_loc = (ents.get("user") or {}).get("location_id")
        if ch == "in_person" and user_loc and cid in ents:
            ents[cid]["location_id"] = user_loc
        state["active_channel"] = {
            "channel_type": ch,
            "medium": "texting" if ch == "dm_text" else "spoken",
            "participants": ["user", cid],
            "group_id": None,
        }
        state["interaction_frame"] = {
            "state_id": "remote_dm" if ch == "dm_text" else "public_room",
            "participants": ["user", cid],
            "sub_zone": "main_area",
            "location_id": user_loc,
            "channel_type": ch,
            "barrier_id": None,
            "sticky": ch == "dm_text",
        }
        if user_input and isinstance(state.get("clock"), dict):
            mins = living_world.clock_minutes(state["clock"])
            if mins is not None:
                state["clock"] = living_world.minutes_to_clock(mins + 1, state["clock"])
        ds = "remote_dm" if ch == "dm_text" else "public_room"
        if user_input and history:
            history[-1]["channel_type"] = ch
            history[-1]["channel_types"] = [ch]
            history[-1]["delivery_state"] = ds
            history[-1]["witnesses"] = ["user", cid]
            history[-1]["events"] = [{
                "kind": "speech",
                "actor_id": "user",
                "delivery_state": ds,
                "witnesses": ["user", cid],
                "observers": [],
                "text": user_input,
            }]
        vibe = state.get("scene_vibe") or "lively"
        if vibe not in SCENE_VIBES:
            vibe = "lively"
        dec = {
            "turn_source": "user" if user_input else "continue",
            "channel_type": ch,
            "speaker": cid,
            "speaker_name": cname,
            "speaker_why": "single_direct",
            "speaker_conf": 1.0,
            "reaction_action": "reply",
            "reaction_toward": "user",
            "scene_vibe": vibe,
            "director_note": director_note,
            "v3_meta": {
                "engine": "v3",
                "single_mode": "direct",
                "active_frame": copy.deepcopy(state["interaction_frame"]),
                "costs": {"logic": 0.0, "decision": 0.0, "embed": 0.0},
            },
        }
    else:
        emit({"type": "phase", "phase": "1", "label": "Pha 1: Logic & Ngữ cảnh (Sim-lite)..."})
        dmodel, lmodel = decisions.decision_models(o)
        lite_opts = {
            **o,
            "use_director": False,
            "director_script": False,
            "chain_max": 0,
            "use_appraisal": False,
            "memory_gate": False,
            "appraisal_escalation": False,
            "offscreen_life": False,
            "ambient_bubble": False,
        }
        logic_reasoning = str(o.get("extract_reasoning") or "medium").strip().lower()
        try:
            logic_max_tokens = max(900, min(16000, int(o.get("extract_max_tokens") or 3200)))
        except (TypeError, ValueError):
            logic_max_tokens = 3200
        extract_fn = None
        if lite_opts.get("use_logic_llm", True) is not False and decisions.has_extract_auth(or_key, lmodel):
            extract_fn = lambda sys_p, u_txt: decisions.extract_json(
                or_key, lmodel, sys_p, u_txt, max_tokens=logic_max_tokens, reasoning=logic_reasoning,
            )
        tension_before = int(state.get("tension", 1))
        dec, state, route_cost = v3_pipeline.route_v3_turn(
            or_key, dmodel, lmodel, pack, state, history,
            source=("user" if user_input else "continue"),
            channel_override=channel_override,
            force=cid,
            new_user_turn=bool(user_input),
            options=lite_opts,
            session_id=session_id,
            db_path=db.DB_PATH,
            extract_fn=extract_fn,
            direct_fn=None,
            decision_fn=None,
            embedder=embedder,
            director_note=director_note or None,
        )
        dec["speaker"] = cid
        dec["speaker_name"] = cname
        dec["_ambient"] = []
        dec.setdefault("v3_meta", {})["single_mode"] = "sim_lite"
        # Sync vibe when Logic adjusted tension without a Decision R2 round.
        if int(state.get("tension", 1)) != tension_before:
            state["scene_vibe"] = TENSION_TO_VIBE.get(min(4, max(0, int(state.get("tension", 1)))), state.get("scene_vibe") or "lively")
            dec["scene_vibe"] = state["scene_vibe"]
        extra_cost += float(route_cost or 0.0)

    emit({"type": "director", **{k: v for k, v in dec.items() if k not in ("decision_trace", "_v3_query_vec", "_script_beat")}})
    emit({"type": "phase", "phase": "2", "label": "Pha 2: Biên dịch ngữ cảnh 4 Zone..."})

    msgs, lore_log, lore_tokens = orchestrator.compile_turn(
        pack, state, history, dec, active_books, o, session_id=session_id, embedder=embedder,
    )
    if active_books:
        emit({"type": "lore", "entries": lore_log, "tokens": lore_tokens})
    zones_info = prompts.split_4zones(msgs)

    w_opts = llm.effective_writer_options(o)
    gen = _stream_fn_for(w_opts.get("provider"))
    with spend.purpose("writer"):
        rendered = turn_writer.render_turn(pack, state, history, dec, w_opts, gen, msgs, _writer_streams(), emit)
    text = rendered["text"]

    turn_result, final_state = v3_pipeline.commit_v3_npc_reply(
        pack, state, history, dec, text,
        session_id=session_id, embedder=embedder, chain_max=0, decision_fn=None,
    )
    if rendered.get("writer_route"):
        turn_result["writer_route"] = rendered["writer_route"]
    if user_input and history:
        turn_result["user_channel_type"] = history[-1].get("channel_type")
        turn_result["user_channel_types"] = list(history[-1].get("channel_types") or [])
        turn_result["user_delivery_state"] = history[-1].get("delivery_state")
        turn_result["user_witnesses"] = list(history[-1].get("witnesses") or [])
        turn_result["user_events"] = list(history[-1].get("events") or [])

    sinfo = {"engine": "v3", "single_mode": engine_mode, "next_speaker": None}
    commit_payload: dict[str, Any] = {"type": "commit", "state": final_state, "info": sinfo, "turn": turn_result}
    turn_registry.raise_if_cancelled(request_id)
    if regen is not None:
        resp, cutoff = db.commit_regenerated_turn(
            session_id, request_id or f"regen_{int(time.time() * 1000)}", revision,
            regen, commit_payload, state_before, session_id,
        )
        if cutoff is not None:
            prompts.forget_trace_suffix(session_id, cutoff)
        commit_payload = resp
        final_state = resp["state"]
    elif request_id:
        commit_payload = db.commit_simulation_turn(
            session_id, request_id, revision, commit_payload, user_input,
        )
        final_state = commit_payload["state"]
    else:
        db.upsert_session(session_id, "single", sess.get("title") or cname, pack, final_state, history + [turn_result])
    turn_registry.mark_saved(request_id)

    usage = rendered.get("usage") or {}
    writer_cost = float(usage["cost"]) if usage.get("cost") is not None else None
    embed_total = float(getattr(embedder, "total_cost", 0.0) or 0.0) if embedder is not None else 0.0
    if engine_mode == "direct":
        extra_cost += embed_total
    total_cost = round((writer_cost or 0.0) + extra_cost, 7) if (writer_cost is not None or extra_cost > 0) else None
    usage_out = {
        **usage,
        "secs": round(time.time() - t0, 1),
        "extra_cost": round(extra_cost, 7),
        "cost": total_cost,
        **({"embedding": embedder.usage_summary()} if embedder is not None else {}),
    }

    ai_turn_id = turn_result["turn_id"]
    trace_obj = {
        "session_id": session_id,
        "turn_id": ai_turn_id,
        "ts": int(time.time()),
        "speaker": cid,
        "speaker_name": cname,
        "channel_type": turn_result.get("channel_type"),
        "user_msg": user_input,
        "zones_info": zones_info,
        "v3_meta": dec.get("v3_meta"),
        "state_diff": prompts.compute_state_diff(pack, state_before, final_state),
        "lore4": {"entries": lore_log, "tokens": lore_tokens},
        "writer_route": rendered.get("writer_route"),
        "writer_pass1": rendered.get("pass1"),
        "writer_pass2": rendered.get("pass2"),
        "usage": usage_out,
        "reasoning": rendered.get("reasoning") or "",
        "reply": text,
    }
    db.save_trace(session_id, ai_turn_id, trace_obj, prefix_hash=zones_info.get("prefix_hash") or "")

    emit({"type": "state", "state": final_state, "info": sinfo})
    emit({**commit_payload, "type": "commit"})
    emit({**usage_out, "type": "usage"})
    emit({"type": "phase", "phase": "done", "label": ""})
    emit({"type": "done"})
