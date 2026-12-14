"""Stage 1: User-scoped Logic LLM + Decision Continuity + Physical Boundary Validator."""

from __future__ import annotations

import copy
import datetime
import json
from typing import Any, Callable

from rplab.domains import location_tracker, pools, presence, spatial
from rplab.epistemic import continuity, next_questions, segments as msg_segments
from rplab.epistemic.embeddings import HybridRetriever, OpenRouterEmbedder
from rplab.epistemic import projection as epistemic
from . import request_budget as rb
from rplab.text import names

STAGE1_SYSTEM_PROMPT = (
    "Bạn là tầng Logic phân rã ngữ cảnh cho RP Lab V3 (chỉ dùng góc nhìn người chơi).\n"
    "Dựa vào active_frame, candidate_states (từ State Pool RAG), candidate_durations ([min, max] phút), "
    "candidate_triggers (từ Responder Trigger Pool RAG), known_locations, recent_user_history và message_segments "
    "(tin nhắn mới đã được engine đánh số s1, s2…; KHÔNG chép lại chữ của tin nhắn, chỉ trỏ tới id đoạn), "
    "hãy phân tích tin nhắn mới của người chơi và trả về JSON minified hợp lệ trên 1 dòng theo schema:\n"
    '{"continuity_action":"continue|exit_to_default|switch_state|split_events",'
    '"delivery_state":"<state_id trong candidate_states>",'
    '"target_ids":["<char_id>"],'
    '"responder_trigger":"<trigger_id trong candidate_triggers>",'
    '"participant_roles":[{"id":"<char_id>","role":"direct_addressee|scene_co_actor|action_target|frame_partner|collective_member|intended_audience|bystander_witness|mentioned_only","priority":1,"reason":"..."}],'
    '"sub_zone":"main_area|corner|doorway|window_balcony|<tên ngắn>",'
    '"time_continuity":"simultaneous|sequential|ongoing_activity|time_skip|future_mention_only",'
    '"action_duration_group":"<group_id trong candidate_durations>",'
    '"duration_minutes":<số nguyên trong [min_min, max_min]>,'
    '"move_to":null,"moving_companions":[],'
    '"new_location":null,'
    '"location_updates":[{"actor_id":"user|<char_id>","phase":"arrived|in_transit|at_door|left_unspecified","to_location_id":null,"new_location_name":null,"new_location_scale":null,"new_location_parent_id":null,"travel_min":null,"evidence_segments":["<id đoạn dẫn truyện, vd s1>"]}],'
    '"events":[{"segments":["<id đoạn liên tiếp, vd s1,s2>"],"delivery_state":"<state_id>","target_ids":["<char_id>"]}],'
    '"claims":[{"subject":"...","predicate":"...","value":"...","permanent":true,"evidence_segments":["<id đoạn>"]}],'
    '"plans":[{"text":"...","place_id":null,"with_actors":[],"due_hours":null,"evidence_segments":["<id đoạn>"]}]'
    + next_questions.SCHEMA_FIELD + "}\n"
    "Quy tắc cứng: events[] chia tin nhắn theo thứ tự, mỗi event gồm các đoạn liên tiếp và tất cả events phủ hết s1..sN; không thêm nhân vật vắng mặt hoặc khán giả gián tiếp vào target_ids của sự kiện kín; "
    "với claims, đặt permanent=true cho dữ kiện bền vững (quê quán, bí mật, lời thề) và permanent=false cho hoạt động, vị trí và trạng thái tạm thời; "
    "về vị trí (location_updates): CHỈ ghi nhân vật THỰC SỰ bước đi/rời đi/bước vào ở phần dẫn truyện, kèm evidence_segments trỏ tới đoạn dẫn truyện (ngoài ngoặc kép); KHÔNG ghi nhận suy nghĩ, mong muốn ('khao khát rời', 'muốn về') hay lời nói rủ rê trong ngoặc kép; "
    "nếu điểm đến CHƯA có trong danh sách địa điểm: để to_location_id null, ghi new_location_name là tên riêng có dấu đầy đủ (không phải id), "
    "new_location_scale chọn 1 trong sub_area (khu bên trong nơi đang đứng, như nhà vệ sinh của quán) | next_door (sát vách, thông cửa) | "
    "same_building (cùng tòa/khuôn viên) | nearby (đi bộ vài phút) | city (phải đi xe trong thành phố) | far (liên tỉnh, về quê), "
    "new_location_parent_id là id địa điểm đã có chứa nơi mới nếu biết, travel_min là số phút đi ước tính nếu câu chuyện cho biết; "
    "nếu cùng 1 câu có nhiều nhóm nhân vật ở các nơi khác nhau, tách rõ từng actor trong location_updates theo đúng vị trí của họ và đặt move_to đúng điểm đến của riêng user; "
    "nếu nhắn/nói riêng cho A làm trò cho B coi thì đặt A là direct_addressee (trong target_ids) và B là intended_audience (NGOÀI target_ids); "
    "nếu người chơi quan sát 2 nhân vật A và B đang tương tác trực tiếp với nhau thì đặt cả A và B là scene_co_actor; "
    "nếu người chơi nói với 'mọi người / cả nhóm / cả phòng / tất cả / các cậu' (kể cả khi gọi thêm tên riêng 1 người như 'tạm biệt mọi người, chào Ngân nha!'), "
    "đặt responder_trigger='collective_all_present', người được gọi tên riêng là 'direct_addressee', và TẤT CẢ nhân vật có mặt còn lại là 'collective_member'; "
    "về thời gian: lời trao đổi/hành động thực tế luôn trôi >= 1 phút (dialogue_turn 1-4p), 'lát sau/một lúc sau' dùng brief_pause (5-15p), "
    "'sau 1 tiếng 30 phút/2 tiếng' dùng explicit_duration_skip với đúng tổng phút, chuyển buổi dùng day_part_shift; "
    "về trạng thái tương tác (delivery_state): nhắn tin riêng 1-1 dùng 'remote_dm' (kể cả khi đang ngồi cùng phòng), "
    "nhắn nhóm chat dùng 'remote_group', gọi điện/video/loa ngoài dùng 'voice_call'/'video_call'/'speakerphone_call', "
    "truyền giấy dùng 'written_note', nháy mắt/ra hiệu dùng 'nonverbal_signal', đưa màn hình dùng 'screen_share', "
    "cất điện thoại/nói ra tiếng cho cả phòng nghe dùng 'public_room' với continuity_action='exit_to_default', "
    "và nếu cùng một tin người chơi kết hợp nhiều kênh (vd vừa nói/hành động công khai vừa nhắn riêng hoặc thì thầm), "
    "hãy đặt continuity_action='split_events' và tách thành từng mục riêng trong events[] (theo id đoạn) với đúng delivery_state và target_ids của từng phần; "
    "nếu không có dấu hiệu thoát/đổi trạng thái rõ ràng thì giữ continuity_action='continue' với active_frame"
    + next_questions.PROMPT_RULE + "."
)


def advance_clock(clock: dict | None, minutes: int) -> dict:
    """Advance calendar or day_counter clock monotonically by `minutes` (>= 0)."""
    c = copy.deepcopy(clock or {"mode": "calendar", "year": 2026, "month": 10, "day": 17, "hour": 14, "minute": 0})
    mins = max(0, int(minutes or 0))
    if mins == 0:
        return c
    mode = c.get("mode", "calendar")
    if mode == "calendar":
        try:
            dt = datetime.datetime(
                int(c.get("year", 2026)),
                int(c.get("month", 10)),
                int(c.get("day", 17)),
                int(c.get("hour", 14)),
                int(c.get("minute", 0)),
            )
        except ValueError:
            dt = datetime.datetime(2026, 10, 17, 14, 0)
        dt += datetime.timedelta(minutes=mins)
        return {
            "mode": "calendar",
            "year": dt.year,
            "month": dt.month,
            "day": dt.day,
            "hour": dt.hour,
            "minute": dt.minute,
        }
    total = int(c.get("day", 1)) * 1440 + int(c.get("hour", 12)) * 60 + int(c.get("minute", 0)) + mins
    day, rem = divmod(total, 1440)
    return {"mode": mode, "day": day, "hour": rem // 60, "minute": rem % 60}


HISTORY_CLIP = (300, 300, 500, 700)  # oldest -> newest of the last 4 messages


def _compact_history(msgs: list[dict]) -> list[dict]:
    """Keep the last messages short: Logic needs the thread, not every sentence of old replies."""
    out = []
    clips = HISTORY_CLIP[-len(msgs):] if msgs else ()
    for m, limit in zip(msgs, clips):
        text = str(m.get("content") or "")
        if len(text) > limit:
            text = text[:limit].rstrip() + "…"
        out.append({"speaker": m.get("speaker"), "content": text})
    return out


def build_stage1_payload(
    pack: dict,
    state: dict,
    history: list[dict],
    user_text: str,
    *,
    candidate_states: list[dict],
    candidate_durations: list[dict],
    candidate_triggers: list[dict] | None = None,
    continuity_questions: dict[str, dict],
) -> dict[str, Any]:
    """Build compact User-scoped payload (0% hidden NPC secrets)."""
    frame = continuity.get_active_frame(pack, state)
    locations = spatial.normalize_locations(pack, state)
    user_ent = (state.get("entities") or {}).get("user") or {}
    user_loc = user_ent.get("location_id")
    present = presence.co_located_npcs(pack, state, user_loc)
    chars = pack.get("characters") or {}

    return {
        "user_name": str((pack.get("user") or {}).get("name") or "Người chơi"),
        "user_location": user_loc,
        "user_sub_zone": user_ent.get("sub_zone", "main_area"),
        "clock": state.get("clock") or {},
        "active_frame": frame,
        "present_npcs": [
            {"id": cid, "name": ((chars.get(cid) or {}).get("meta") or {}).get("name", cid)}
            for cid in present
        ],
        "absent_npcs": [
            {
                "id": cid,
                "name": ((chars.get(cid) or {}).get("meta") or {}).get("name", cid),
                "location_id": ((state.get("entities") or {}).get(cid) or {}).get("location_id"),
            }
            for cid in chars
            if cid not in present
        ],
        "known_locations": {
            lid: {"name": node["name"], "parent": node["parent"], "travel_min": node["travel_min"]}
            for lid, node in list(locations.items())[:24]
        },
        "candidate_states": [
            {
                "id": s["id"],
                "label": s["label"],
                "sticky": s["sticky"],
                "reception_scope": s["reception_scope"],
            }
            for s in candidate_states
        ],
        "candidate_durations": [
            {
                "id": d["id"],
                "label": d["label"],
                "min_min": d["min_min"],
                "max_min": d["max_min"],
                "default_min": d["default_min"],
            }
            for d in candidate_durations
        ],
        "candidate_triggers": [
            {
                "id": t["id"],
                "label": t["label"],
                "max_responders": t["max_responders"],
                "allows_chain": t["allows_chain"],
                "conditional_handoff": t["conditional_handoff"],
            }
            for t in (candidate_triggers or [])
        ],
        # continuity_questions are not sent: their options repeat candidate_* and present_npcs,
        # and the extra choices only made the reasoning model deliberate longer.
        "recent_user_history": _compact_history(epistemic.project_history(history, ["user"], perspective="user")[-4:]),
        "user_message": user_text,
        "message_segments": msg_segments.for_payload(msg_segments.split(user_text)),
    }


def run_decision_continuity(
    decision_fn: Callable[[dict, dict], dict],
    pack: dict,
    state: dict,
    history: list[dict],
    user_text: str,
    questions: dict[str, dict],
) -> tuple[dict | None, float]:
    """Evaluate Continuity Question Pool via Decision API (`choice` answers)."""
    if decision_fn is None:
        return None, 0.0
    frame = continuity.get_active_frame(pack, state)
    recent_user = epistemic.project_history(history, ["user"], perspective="user")[-4:]
    st_dict = {
        "active_frame": f"{frame['state_id']} ({', '.join(frame['participants'])})",
        "location": str(frame.get("location_id") or ""),
        "recent_history": "\n".join(f"{m['speaker']}: {m['content']}" for m in recent_user),
        "user_message": user_text,
    }
    try:
        with rb.role("decision"):
            res = decision_fn(st_dict, questions)
    except rb.BudgetExceeded:
        raise
    except Exception:
        return None, 0.0

    ans = (res or {}).get("answers") or {}
    cost = float((res or {}).get("cost") or 0.0)
    if not isinstance(ans, dict) or not ans:
        return None, cost

    cont_ans = ans.get("interaction_continuity") or {}
    cont_choice = cont_ans.get("choice")
    cont_conf = float(cont_ans.get("confidence", 0.0) or 0.0)
    state_ans = ans.get("interaction_state_next") or {}
    next_state = state_ans.get("choice")
    state_conf = float(state_ans.get("confidence", 0.0) or 0.0)
    tgt_ans = ans.get("target_continuity") or {}
    tgt_choice = tgt_ans.get("choice")
    tgt_conf = float(tgt_ans.get("confidence", 0.0) or 0.0)
    time_ans = ans.get("time_continuity") or {}
    dur_ans = ans.get("action_duration_group") or {}

    if cont_choice == "continue" and cont_conf >= 0.45:
        delivery_state = frame["state_id"]
    elif next_state in pools.INTERACTION_STATE_POOL and state_conf >= 0.50:
        delivery_state = next_state
    elif cont_choice == "exit_to_default" and cont_conf >= 0.55:
        delivery_state = continuity.default_state_for_channel(frame["channel_type"])
    else:
        delivery_state = frame["state_id"] if frame.get("sticky") else continuity.default_state_for_channel(frame["channel_type"])

    if tgt_choice in (pack.get("characters") or {}) and tgt_conf >= 0.45:
        targets = [tgt_choice]
    elif tgt_choice in ("__group__", "__none__"):
        targets = []
    elif delivery_state == frame["state_id"] and frame.get("sticky"):
        targets = [c for c in frame.get("participants") or [] if c != "user"]
    else:
        targets = []

    proposal = {
        "continuity_action": cont_choice or "continue",
        "delivery_state": delivery_state,
        "target_ids": targets,
        "time_continuity": time_ans.get("choice") if float(time_ans.get("confidence", 0.0) or 0.0) >= 0.5 else "sequential",
        "action_duration_group": dur_ans.get("choice") if dur_ans.get("choice") in pools.ACTION_DURATION_POOL else "dialogue_turn",
        "events": [{"text": user_text.strip(), "delivery_state": delivery_state, "target_ids": targets}],
    }
    return proposal, cost


def _apply_validated_movement(
    pack: dict,
    state: dict,
    proposal: dict,
    *,
    duration_minutes: int,
) -> tuple[int, str | None]:
    """Validate optional user movement + companions and compute travel_min from spatial graph."""
    move_to = proposal.get("move_to")
    if not isinstance(move_to, str) or not move_to or move_to == "stay":
        return duration_minutes, None
    locations = state.get("locations") or {}
    entities = state.get("entities") or {}
    user_ent = entities.get("user") or {}
    cur_loc = user_ent.get("location_id")
    if move_to not in locations or move_to == cur_loc:
        return duration_minutes, None

    travel = spatial.travel_time(locations, cur_loc, move_to)
    travel = 2 if travel is None else max(1, travel)
    present_before = set(presence.co_located_npcs(pack, state, cur_loc))
    companions = [
        cid for cid in (proposal.get("moving_companions") or [])
        if isinstance(cid, str) and cid in present_before
    ]

    user_ent["location_id"] = move_to
    user_ent["sub_zone"] = "main_area"
    user_ent["presence_mode"] = "present"
    user_ent.pop("transit", None)
    for cid in companions:
        ent = entities.get(cid)
        if isinstance(ent, dict):
            ent["location_id"] = move_to
            ent["sub_zone"] = "main_area"
            ent["presence_mode"] = "present"
            ent.pop("transit", None)

    # Reset sticky in-person frame when changing rooms (unless moved together into new place? keep clean public_room)
    state["interaction_frame"] = {
        "state_id": continuity.default_state_for_channel((state.get("active_channel") or {}).get("channel_type", "in_person")),
        "participants": ["user"] + presence.co_located_npcs(pack, state, move_to),
        "sub_zone": "main_area",
        "location_id": move_to,
        "channel_type": (state.get("active_channel") or {}).get("channel_type", "in_person"),
        "barrier_id": None,
        "sticky": False,
    }
    return max(duration_minutes, travel), move_to


_ONE_TO_ONE_REMOTE = ("remote_dm", "voice_call", "video_call", "speakerphone_call")


def _phone_partner_arrived(pack: dict, result: dict, arrived: list[str]) -> None:
    """A texting/call partner who is now standing next to the player ends the remote frame.

    The turn's events become in-person scene events, so reception is recomputed from who is
    physically there (the caller of this helper refreshes witnesses for ``public_room`` events).
    """
    st = result["state"]
    frame = result.get("active_frame") or st.get("interaction_frame") or {}
    if frame.get("state_id") not in _ONE_TO_ONE_REMOTE:
        return
    partners = [c for c in (frame.get("participants") or []) if c != "user"]
    here = set(presence.co_located_npcs(pack, st))
    if not partners or not set(partners) <= here or not set(partners) & set(arrived):
        return
    st["active_channel"] = {"channel_type": "in_person", "participants": ["user", *sorted(here)]}
    st["interaction_frame"] = {"state_id": "public_room", "participants": ["user", *sorted(here)], "sticky": False}
    st["interaction_frame"] = continuity.get_active_frame(pack, st)
    result["active_frame"] = copy.deepcopy(st["interaction_frame"])
    for ev in result.get("events") or []:
        if ev.get("delivery_state") in _ONE_TO_ONE_REMOTE:
            ev["delivery_state"] = "public_room"


def run_stage1(
    pack: dict,
    state: dict,
    history: list[dict],
    user_text: str,
    *,
    extract_fn: Callable[[str, str], tuple[dict, float]] | None = None,
    decision_fn: Callable[[dict, dict], dict] | None = None,
    embedder: OpenRouterEmbedder | None = None,
    use_logic_llm: bool = True,
    query_vec: list[float] | None = None,
    camera_location: str | None = None,
    forced_state: str | None = None,
) -> dict[str, Any]:
    """Run Stage 1 (User-scoped State Pool RAG + Logic/Decision + Physical Validator)."""
    st = presence.ensure_v3_state(pack, state)
    active_frame = continuity.get_active_frame(pack, st)
    ch_type = active_frame["channel_type"]

    if query_vec is None and embedder is not None:
        query_vec = HybridRetriever.embed_query(user_text, embedder)

    cue_states, _ = continuity.detect_explicit_state_cues(pack, user_text)
    cand_states = HybridRetriever.retrieve_states(
        user_text, active_frame["state_id"], ch_type, top_k=5, embedder=embedder, query_vec=query_vec,
        pin_state_ids=cue_states,
    )
    cand_durations = HybridRetriever.retrieve_durations(
        user_text, top_k=4, embedder=embedder, query_vec=query_vec,
    )
    cand_triggers = HybridRetriever.retrieve_responder_triggers(
        user_text, active_frame["state_id"], top_k=4, embedder=embedder, query_vec=query_vec,
    )
    questions = continuity.build_continuity_questions(
        pack, st, user_text, candidate_states=cand_states, candidate_durations=cand_durations,
    )

    proposal: dict[str, Any] | None = None
    source = "deterministic"
    stage1_cost = 0.0
    logic_error: str | None = None

    if use_logic_llm and extract_fn is not None:
        payload = build_stage1_payload(
            pack, st, history, user_text,
            candidate_states=cand_states,
            candidate_durations=cand_durations,
            candidate_triggers=cand_triggers,
            continuity_questions=questions,
        )
        try:
            with rb.role("logic"):
                raw_obj, cost = extract_fn(STAGE1_SYSTEM_PROMPT, json.dumps(payload, ensure_ascii=False))
            stage1_cost += float(cost or 0.0)
            if isinstance(raw_obj, dict):
                raw_obj = msg_segments.expand(raw_obj, user_text, msg_segments.split(user_text))
            if isinstance(raw_obj, dict) and (raw_obj.get("events") or raw_obj.get("delivery_state")):
                proposal = raw_obj
                source = "logic_llm"
            else:
                logic_error = "invalid_json_or_missing_events"
        except rb.BudgetExceeded:
            raise
        except Exception as exc:
            logic_error = f"{type(exc).__name__}: {str(exc)[:240]}"
            proposal = None

    elif not use_logic_llm:
        logic_error = "Logic đang tắt trong cài đặt (use_logic_llm = false)."
    else:
        # Not configured: say so instead of silently falling back, so Debug shows why Logic is missing.
        logic_error = "Logic không chạy: chưa có khóa/URL cho model Logic (extractor)."

    if proposal is None and decision_fn is not None:
        dec_prop, dcost = run_decision_continuity(decision_fn, pack, st, history, user_text, questions)
        stage1_cost += dcost
        if dec_prop is not None:
            proposal = dec_prop
            source = "decision_continuity"

    if proposal is not None or forced_state:
        result = continuity.validate_stage1_proposal(
            pack, st, user_text, proposal or {}, history=history, forced_state=forced_state,
        )
    else:
        result = continuity.deterministic_stage1(pack, st, history, user_text, embedder=embedder, query_vec=query_vec)

    # Validate user & NPC chat movements (AI-first Logic LLM location_updates / 3-tier Decision Sensor -> deterministic fallback)
    loc_sensor_meta: dict[str, Any] | None = None
    dec_loc_moves: list[dict] = []
    if source != "logic_llm" and decision_fn is not None and location_tracker.has_motion_signal(user_text):
        loc_cands = location_tracker.resolve_location_candidates(
            pack, result["state"], user_text, actor_id="user", context_stage="stage1",
        )
        dec_loc_moves, loc_cost, loc_meta = location_tracker.evaluate_location_with_decision(
            decision_fn, pack, result["state"], user_text, loc_cands, context_stage="stage1",
        )
        stage1_cost += float(loc_cost or 0.0)
        if not loc_meta.get("error"):
            loc_sensor_meta = {
                "evaluated": sorted(loc_meta.get("evaluated_actors") or ()),
                "confirmed_stay": sorted(loc_meta.get("confirmed_stay") or ()),
                "probs": loc_meta.get("probs") or {},
                "cost": round(float(loc_cost or 0.0), 7),
            }
            det_moves = location_tracker.extract_chat_movements(
                pack,
                result["state"],
                user_text,
                actor_id="user",
                llm_proposal=proposal if isinstance(proposal, dict) else None,
                confirmed_stay=loc_meta.get("confirmed_stay"),
                skip_deterministic_for=loc_meta.get("evaluated_actors"),
            )
            raw_moves = dec_loc_moves + det_moves
        else:
            raw_moves = location_tracker.extract_chat_movements(
                pack, result["state"], user_text, actor_id="user", llm_proposal=proposal if isinstance(proposal, dict) else None,
            )
    else:
        raw_moves = location_tracker.extract_chat_movements(
            pack, result["state"], user_text, actor_id="user", llm_proposal=proposal if isinstance(proposal, dict) else None,
        )
    with_user_before = set(presence.co_located_npcs(pack, result["state"]))
    travel_min, applied_moves, move_events = location_tracker.apply_tracked_movements(
        pack, result["state"], raw_moves, clock=result["state"].get("clock"),
    )
    moved_to = next((m["to"] for m in applied_moves if m["actor_id"] == "user"), None)
    if applied_moves:
        result["duration_minutes"] = max(result["duration_minutes"], travel_min)
        result["active_frame"] = copy.deepcopy(result["state"]["interaction_frame"])
        if not result.get("created_location"):
            result["created_location"] = next(
                (m["created_location"] for m in applied_moves if m.get("created_location")), None,
            )

    # Advance the clock and finish journeys BEFORE deciding who hears this turn: someone whose
    # trip ends inside this turn's time ("Sau 15 phút thì Ánh cũng tới") is in the scene by now.
    clock_before = copy.deepcopy(result["state"].get("clock"))
    result["state"]["clock"] = advance_clock(clock_before, result["duration_minutes"])
    result["clock_before"] = clock_before
    result["clock_after"] = copy.deepcopy(result["state"]["clock"])
    transit_events = location_tracker.advance_in_transit_entities(
        pack, result["state"], result["duration_minutes"], clock=result["state"].get("clock"),
    )
    if transit_events:
        move_events = list(move_events) + list(transit_events)
    arrived = [c for c in presence.co_located_npcs(pack, result["state"]) if c not in with_user_before]
    result["arrived"] = arrived
    if arrived:
        _phone_partner_arrived(pack, result, arrived)

    # Refresh reception on public_room events (supporting both user-loc moves and off-screen director scenes)
    chars_map = pack.get("characters") or {}
    u_loc_now = (result["state"].get("entities") or {}).get("user", {}).get("location_id")
    present_at_user = presence.co_located_npcs(pack, result["state"], u_loc_now)
    locs_now = result["state"].get("locations") or {}
    explicit_camera = (
        camera_location.strip()
        if isinstance(camera_location, str) and camera_location.strip() in locs_now
        else None
    )
    scene_location_id = explicit_camera or u_loc_now
    moved_away_unspec = {
        m["actor_id"] for m in applied_moves if m.get("transition") == "depart_unspecified"
    }
    for ev in result["events"]:
        if ev.get("delivery_state") != "public_room":
            continue
        ev_text = str(ev.get("text") or user_text)
        if explicit_camera and explicit_camera != u_loc_now:
            ev_npcs = presence.co_located_npcs(pack, result["state"], explicit_camera)
            ev["location_id"] = explicit_camera
            ev["witnesses"] = list(dict.fromkeys(["user"] + ev_npcs))
            ev["observers"] = []
            voc_cam = continuity.resolve_vocative_addressees(pack, ev_text, ev_npcs)
            if voc_cam:
                ev["target_ids"] = voc_cam
            scene_location_id = explicit_camera
            if result["active_frame"].get("state_id") == "public_room":
                result["active_frame"]["location_id"] = explicit_camera
                result["active_frame"]["participants"] = list(ev["witnesses"])
            if ev is result["events"][-1]:
                result["vocatives"] = voc_cam
                result["participant_roles"] = []
            continue
        ev_unquoted = names.strip_quotes(ev_text)
        voc_at_user = continuity.resolve_vocative_addressees(pack, ev_text, present_at_user)
        has_user_speech = bool(names.QUOTED_RE.search(ev_text))
        moved_with_user = {
            m["actor_id"] for m in applied_moves
            if m["actor_id"] != "user" and m.get("to") == u_loc_now
        }
        speech_voc_at_user = (
            voc_at_user
            if has_user_speech
            else [c for c in voc_at_user if c not in moved_with_user]
        )
        mentioned_all = names.find_names(pack, ev_unquoted or ev_text, list(chars_map.keys()))

        offscreen_by_loc: dict[str, list[str]] = {}
        for cid in mentioned_all:
            if cid in moved_away_unspec:
                continue
            c_loc = ((result["state"].get("entities") or {}).get(cid) or {}).get("location_id")
            if c_loc and c_loc != u_loc_now:
                offscreen_by_loc.setdefault(c_loc, []).append(cid)

        offscreen_loc = None
        if offscreen_by_loc and not speech_voc_at_user and not (has_user_speech and present_at_user):
            ranked_locs = sorted(
                offscreen_by_loc.items(),
                key=lambda kv: (-len(kv[1]), -len(presence.co_located_npcs(pack, result["state"], kv[0]))),
            )
            best_loc, best_cids = ranked_locs[0]
            user_loc_mentioned = [c for c in mentioned_all if c in present_at_user and c not in moved_with_user]
            if len(best_cids) >= 2 or not user_loc_mentioned:
                offscreen_loc = best_loc

        if offscreen_loc:
            ev_npcs = presence.co_located_npcs(pack, result["state"], offscreen_loc)
            ev["location_id"] = offscreen_loc
            ev["witnesses"] = list(dict.fromkeys(["user"] + ev_npcs))
            ev["observers"] = []
            voc_off = continuity.resolve_vocative_addressees(pack, ev_text, ev_npcs)
            if voc_off:
                ev["target_ids"] = voc_off
            scene_location_id = offscreen_loc
            if result["active_frame"].get("state_id") == "public_room":
                result["active_frame"]["location_id"] = offscreen_loc
                result["active_frame"]["participants"] = list(ev["witnesses"])
            if ev is result["events"][-1]:
                result["vocatives"] = voc_off
                result["participant_roles"] = []
        elif applied_moves or arrived:
            ev["location_id"] = u_loc_now
            w_now, o_now, _ = continuity.compute_reception(pack, result["state"], "public_room", "user", voc_at_user)
            ev["witnesses"] = w_now
            ev["observers"] = o_now
            if voc_at_user:
                ev["target_ids"] = voc_at_user
            if ev is result["events"][-1]:
                result["vocatives"] = voc_at_user
                result["participant_roles"] = []

    for ev in result["events"]:
        ev["clock"] = copy.deepcopy(result["state"]["clock"])

    # Ground optional natural plans into agenda
    plans: list[dict] = []
    for pl in (proposal.get("plans") or []) if isinstance(proposal, dict) else []:
        if not isinstance(pl, dict):
            continue
        quote = str(pl.get("evidence_quote") or "").strip()
        text = str(pl.get("text") or "").strip()
        if not quote or quote not in user_text or not text:
            continue
        matches = [e for e in result["events"] if quote in e["text"]]
        if len(matches) != 1:
            continue
        parent_ev = matches[0]
        due_clock = None
        due_hours = pl.get("due_hours")
        if isinstance(due_hours, (int, float)) and not isinstance(due_hours, bool) and 0 < float(due_hours) <= 720:
            due_clock = advance_clock(result["state"]["clock"], int(round(float(due_hours) * 60)))
        place_id = pl.get("place_id") if pl.get("place_id") in (result["state"].get("locations") or {}) else None
        plans.append({
            "text": text[:240],
            "place_id": place_id,
            "with_actors": [a for a in (pl.get("with_actors") or []) if a in (pack.get("characters") or {})],
            "due_clock": due_clock,
            "evidence_quote": quote,
            "status": "planned",
            "witnesses": list(parent_ev["witnesses"]),
        })

    result["plans"] = plans
    result["moved_to"] = moved_to
    result["scene_location_id"] = scene_location_id
    result["entity_moves"] = applied_moves
    result["move_events"] = move_events
    if loc_sensor_meta is not None:
        result["location_sensor"] = loc_sensor_meta
    result["stage1_source"] = source
    result["logic_error"] = logic_error
    result["next_questions_raw"] = (proposal or {}).get("next_questions") if source == "logic_llm" else None
    result["logic_retry"] = (proposal or {}).get("_logic_retry") if source == "logic_llm" else None
    result["logic_cost"] = round(stage1_cost, 7)
    result["candidate_states"] = [s["id"] for s in cand_states]
    result["candidate_durations"] = [d["id"] for d in cand_durations]
    result["candidate_triggers"] = [t["id"] for t in cand_triggers]
    result["continuity_questions"] = questions
    result["query_vec"] = query_vec
    return result
