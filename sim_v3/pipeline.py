"""Dual-Stage V3 Pipeline: Stage 1 (User-scoped) -> Stage 2 (Witness-scoped) -> Micro-Context Writer."""

from __future__ import annotations

import copy
from typing import Any, Callable

from . import (
    continuity,
    epistemic,
    living_world,
    location_tracker,
    memory,
    pools,
    presence,
    request_budget as rb,
    responder,
    spatial,
    stage1_logic,
    time_engine,
)
from .embeddings import DEFAULT_EMBED_MODEL, HybridRetriever, OpenRouterEmbedder

NARRATOR = "nguoi_dan_truyen"
SCENE_SPEAKER = "toan_canh"


def _name(pack: dict, cid: str | None) -> str:
    if not cid:
        return "Người dẫn chuyện"
    if cid == "user":
        return str((pack.get("user") or {}).get("name") or "Người chơi")
    if cid == NARRATOR:
        return "Người dẫn chuyện"
    if cid == SCENE_SPEAKER:
        return "Toàn cảnh"
    return str((((pack.get("characters") or {}).get(cid) or {}).get("meta") or {}).get("name") or cid)


def _visible_entry(entry: dict, viewers: list[str] | tuple[str, ...]) -> bool:
    known = entry.get("known_by")
    if known is None:
        return entry.get("visibility") != "private" and entry.get("status") != "secret"
    if not isinstance(known, list):
        return False
    return "all" in known or bool(viewers and set(viewers).issubset(set(known)))


def scoped_pack(pack: dict, viewers: list[str] | tuple[str, ...]) -> dict:
    """Return a copy of `pack` stripped of private goals, hidden lore, and unscoped opening."""
    result = copy.deepcopy(pack)
    vset = set(viewers or ())
    for entry in result.get("cast") or []:
        if isinstance(entry, dict) and (len(vset) != 1 or entry.get("char_id") not in vset):
            entry.pop("goal", None)
    result["lore"] = [entry for entry in (result.get("lore") or []) if _visible_entry(entry, list(vset))]
    opening = result.get("opening")
    if isinstance(opening, dict):
        opening["narration"] = ""
    elif opening:
        result["opening"] = ""
    return result


def scoped_lorebooks(books: list[dict], viewers: list[str] | tuple[str, ...]) -> list[dict]:
    """Filter lorebook entries strictly to those authorized for all `viewers`."""
    result = copy.deepcopy(books or [])
    for book in result:
        if not isinstance(book, dict):
            continue
        book["entries"] = [
            entry for entry in (book.get("entries") or [])
            if isinstance(entry, dict)
            and ("known_by" in entry or entry.get("visibility") == "public")
            and _visible_entry(entry, viewers)
        ]
    return result


def scoped_state_for_viewers(pack: dict, state: dict, viewers: list[str] | tuple[str, ...]) -> dict:
    """Project `state` strictly to facts, claims, agenda, and logs visible to all `viewers`."""
    snapshot = copy.deepcopy(state)
    vset = {v for v in (viewers or []) if isinstance(v, str) and v}

    for cid, entity in (snapshot.get("entities") or {}).items():
        if not isinstance(entity, dict):
            continue
        if len(vset) != 1 or cid not in vset:
            entity.pop("reaction_goal", None)
        if cid != "user" and cid not in vset:
            entity.pop("activity", None)
            if entity.get("transit"):
                entity["transit"] = {"active": True}

    snapshot["story_arc"] = ""
    snapshot["recent_scenes"] = []
    snapshot["summarized_upto"] = 0
    snapshot["tom_tat"] = ""
    snapshot["tom_tat_upto"] = 0

    snapshot["hard_memory"] = [
        fact for fact in (snapshot.get("hard_memory") or [])
        if isinstance(fact, dict)
        and ("all" in (fact.get("known_by") or []) or (vset and vset.issubset(set(fact.get("known_by") or []))))
    ]
    snapshot["claims"] = [
        cl for cl in (snapshot.get("claims") or [])
        if isinstance(cl, dict)
        and ("all" in (cl.get("witnesses") or []) or (vset and vset.issubset(set(cl.get("witnesses") or []))))
    ]
    snapshot["agenda"] = memory.active_agenda_for_viewers(snapshot, list(vset))

    lw = snapshot.get("living_world")
    if isinstance(lw, dict):
        lw["queue"] = []
        lw["log"] = [
            ev for ev in (lw.get("log") or [])
            if isinstance(ev, dict) and vset and vset.issubset(set(ev.get("witnesses") or []))
        ][-15:]

    ch_type = (snapshot.get("active_channel") or {}).get("channel_type", "in_person")
    if ch_type != "in_person":
        snapshot["_v3_remote_projection"] = True
        snapshot["dia_diem"] = ""
        snapshot["co_mat"] = []
        snapshot["locations"] = {}
        for entity in (snapshot.get("entities") or {}).values():
            if isinstance(entity, dict):
                entity["location_id"] = None
                entity.pop("transit", None)
                entity.pop("at_door", None)
    return snapshot


def sync_legacy_fields(pack: dict, state: dict) -> dict:
    """Keep V2 convenience fields (`dia_diem`, `co_mat`, `im_lang`) synchronized."""
    entities = state.get("entities") or {}
    user_loc = (entities.get("user") or {}).get("location_id")
    state["dia_diem"] = user_loc or ""
    present = presence.co_located_npcs(pack, state, user_loc)
    state["co_mat"] = list(present)
    state["im_lang"] = {
        cid: int((entities.get(cid) or {}).get("silence_turns") or 0)
        for cid in (pack.get("characters") or {})
        if cid in entities
    }
    ch = state.setdefault("active_channel", {"channel_type": "in_person", "participants": ["user"] + present})
    if ch.get("channel_type", "in_person") == "in_person":
        ch["participants"] = ["user"] + present
    return state


def make_embedder(key: str, options: dict | None, *, db_path: str | None = None) -> OpenRouterEmbedder | None:
    opts = options or {}
    if opts.get("rag_embedding_enabled") is False:
        return None
    embed_model = (opts.get("embed_model") or "").strip() or DEFAULT_EMBED_MODEL
    embed_key = (opts.get("embed_api_key") or "").strip() or (key or "").strip()
    return OpenRouterEmbedder(api_key=embed_key, model=embed_model, db_path=db_path)


def build_micro_context_pack(
    pack: dict,
    state: dict,
    history: list[dict],
    decision: dict,
    *,
    session_id: str = "",
    embedder: OpenRouterEmbedder | None = None,
    query_vec: list[float] | None = None,
) -> str:
    """Compile a compact, high-signal Writer injection block optimized for 26B/31B models."""
    speaker = decision.get("speaker")
    viewers = [speaker] if speaker in (pack.get("characters") or {}) else ["user"]
    frame = continuity.get_active_frame(pack, state)
    locations = state.get("locations") or pack.get("locations") or {}
    chars = pack.get("characters") or {}
    entities = state.get("entities") or {}
    user_ent = entities.get("user") or {}
    user_loc = user_ent.get("location_id")
    ch_type = (state.get("active_channel") or {}).get("channel_type", "in_person")
    time_info = decision.get("_v3_time_info") or {}
    clock_str = time_engine.format_clock_rich(state.get("clock"))

    lines = [
        "[NHẬN THỨC THỜI GIAN & KHÔNG GIAN HIỆN TẠI]",
        f"- Thời điểm hiện tại: {clock_str}.",
    ]
    mins_elapsed = int(time_info.get("duration_minutes") or 0)
    if mins_elapsed > 0:
        b_short = time_engine.format_clock_short(time_info.get("clock_before"))
        a_short = time_engine.format_clock_short(time_info.get("clock_after") or state.get("clock"))
        reason_t = str(time_info.get("reason") or "").strip()
        span = f"{b_short} → {a_short}" if (b_short and a_short) else ""
        detail = " · ".join(x for x in (span, reason_t) if x)
        lines.append(f"- Thời gian vừa trôi qua ở lượt này: +{mins_elapsed} phút" + (f" ({detail})." if detail else "."))

    if ch_type == "in_person":
        loc_id = ((entities.get(speaker) or {}).get("location_id") if speaker in chars else None) or user_loc
        loc_bc = time_engine.location_breadcrumb(locations, loc_id)
        loc_node = locations.get(loc_id) or {}
        loc_desc = str(loc_node.get("desc") or "").strip()
        sub_zone = frame.get("sub_zone", "main_area")
        present = presence.co_located_npcs(pack, state, loc_id)
        at_door = presence.at_door_npcs(pack, state, loc_id)
        here_names = (([_name(pack, "user")] if user_loc == loc_id else []) + [_name(pack, c) for c in present])
        present_names = ", ".join(here_names) or ("chỉ có một mình " + _name(pack, speaker) if speaker in chars else "chỉ có người chơi")
        lines.append(f"- Địa điểm hiện tại của {_name(pack, speaker)}: {loc_bc} (khu vực: {sub_zone}). Đang có mặt cùng chỗ: {present_names}.")
        if at_door:
            lines.append(f"- Đang đứng ngoài cửa: {', '.join(_name(pack, c) for c in at_door)}.")
        if loc_desc:
            lines.append(f"- Mô tả không gian: {loc_desc}.")
        adj_names = []
        for edge in loc_node.get("adjacent") or []:
            tgt = edge.get("to") if isinstance(edge, dict) else edge
            if isinstance(tgt, str) and tgt in locations:
                adj_names.append(str((locations.get(tgt) or {}).get("name") or tgt))
        if adj_names:
            lines.append(f"- Lối/không gian kề cận: {', '.join(adj_names[:4])}.")
    else:
        loc_id = user_loc
        part_names = ", ".join(_name(pack, c) for c in frame.get("participants") or [])
        lines.append(f"- Kênh liên lạc từ xa ({ch_type}): {part_names}. Không suy diễn vị trí vật lý xung quanh.")

    toward = decision.get("reaction_toward") or "user"
    if speaker in chars and (toward == "user" or toward in chars) and toward != speaker and isinstance(pack.get("user"), dict) and pack["user"].get("name"):
        try:
            from webui import rpformat

            local_ch = (["user"] if (ch_type != "in_person" or user_loc == loc_id) else []) + [
                c for c in presence.co_located_npcs(pack, state, loc_id) if c != speaker
            ]
            if toward not in local_ch:
                local_ch.append(toward)
            pr_focus = rpformat.resolve_pronouns(pack, state, speaker, local_ch, focus_id=toward)
            fp = pr_focus.get("focus_pair")
            if fp:
                lines.append(
                    f"- Xưng hô trọng tâm lượt này: Khi nói với {fp['target_name']}, {_name(pack, speaker)} xưng '{fp['self']}' – gọi '{fp['call']}'."
                )
        except Exception:
            pass

    lines.append(
        "- Nhận thức thực tế: Nhân vật ý thức rõ giờ giấc, buổi trong ngày và không gian đang đứng; "
        "nếu thời gian vừa trôi qua đáng kể (như lát sau, hàng chục phút hay chuyển buổi), hãy phản ánh tự nhiên qua nhịp cảnh, tiến độ việc đang làm hoặc lời thoại."
    )

    state_spec = pools.INTERACTION_STATE_POOL.get(frame["state_id"]) or pools.INTERACTION_STATE_POOL["public_room"]
    witness_names = ", ".join(_name(pack, c) for c in frame.get("participants") or [])
    lines.extend([
        "",
        "[TRẠNG THÁI TƯƠNG TÁC & RANH GIỚI TIẾP NHẬN]",
        f"- Chế độ hiện tại: {state_spec['label']} (`{frame['state_id']}`) — người tiếp nhận: {witness_names}.",
        f"- Góc nhìn lượt này: {_name(pack, speaker)}. Chỉ dùng dữ kiện thuộc lịch sử/ký ức của góc nhìn này; không bịa sự kiện ở nơi khác hay tiết lộ điều chưa chứng kiến.",
    ])

    # Witness-filtered Memory + Belief + Agenda RAG
    last_user_text = next((m.get("content", "") for m in reversed(history or []) if m.get("speaker") == "user"), "")
    all_items = memory.collect_searchable_items(pack, state, history)
    recalled = HybridRetriever.retrieve_memories(
        last_user_text or "tình huống hiện tại",
        all_items,
        viewers,
        session_id=session_id,
        top_k=5,
        embedder=embedder,
        query_vec=query_vec,
    )
    beliefs = memory.resolve_beliefs_for_viewer(pack, state, viewers[0]) if len(viewers) == 1 else []
    agenda_items = memory.active_agenda_for_viewers(state, viewers)
    lw_logs = [
        ev for ev in ((state.get("living_world") or {}).get("log") or [])
        if isinstance(ev, dict) and set(viewers).issubset(set(ev.get("witnesses") or []))
    ][-5:]

    mem_lines: list[str] = []
    for m in recalled[:5]:
        mem_lines.append(f"- [{m.get('_retrieval_reason', 'memory')}] {m['text']}")
    for b in beliefs[:4]:
        mem_lines.append(f"- [niềm tin:{b['certainty']}] {b['subject']} {b['predicate']}: {b['value']} (nguồn: {_name(pack, b['source_actor'])})")
    for ag in agenda_items[:3]:
        mem_lines.append(f"- [lịch hẹn] {ag['text']}")
    for ev in lw_logs:
        mem_lines.append(f"- [chứng kiến] {ev['text']}")
    if mem_lines:
        lines.append("\n[KÝ ỨC, NIỀM TIN & SỰ KIỆN CHỨNG KIẾN ĐÃ LỌC QUYỀN]")
        lines.extend(mem_lines)

    # Psychology & Directed Relationship Axes
    if speaker in (pack.get("characters") or {}):
        ent = (state.get("entities") or {}).get(speaker) or {}
        edge = (((state.get("relationships") or {}).get("edges") or {}).get(speaker) or {}).get("user") or {}
        action = decision.get("reaction_action", "reply")
        lines.append("\n[TÂM LÝ & QUAN HỆ LƯỢT NÀY]")
        lines.append(
            f"- Tâm trạng: {ent.get('mood', 'normal')} | Mục tiêu: {ent.get('reaction_goal', 'auto')} | Hành động: {action}."
        )
        lines.append(
            f"- Quan hệ với người chơi: thân thiết {edge.get('level', 50)}/100, tin tưởng {edge.get('trust', 50)}/100, căng thẳng {edge.get('friction', 0)}/100."
        )
        if decision.get("_group_answer"):
            lines.append("- Đáp lại câu hỏi chung ngắn gọn, tự nhiên; nếu không biết thì nói chưa rõ, không bịa tin đồn.")
        if decision.get("_collective_all"):
            lines.append("- Lượt gọi 'mọi người/cả nhóm': chỉ viết phản ứng/lời chào của riêng nhân vật lượt này, KHÔNG viết hộ lời thoại của các thành viên khác vì họ sẽ tự đáp nối tiếp.")
    return "\n".join(lines)


def _resolve_reaction_toward(
    pack: dict,
    state: dict,
    history: list[dict],
    speaker: str,
    reaction: dict,
    source: str,
    effective_user_turn: bool,
) -> str:
    """Resolve who `speaker` is primarily addressing in this turn (`user` or partner `char_id`)."""
    chars = pack.get("characters") or {}
    if speaker not in chars:
        return "user"
    roles = reaction.get("participant_roles") or []
    trigger_id = reaction.get("trigger_id")
    is_dyad = trigger_id == "observed_dyad_interaction" or any(
        isinstance(r, dict) and r.get("id") == speaker and r.get("role") in ("scene_co_actor", "action_target")
        for r in roles
    )
    if is_dyad:
        for r in roles:
            if not isinstance(r, dict):
                continue
            pid = r.get("id")
            if pid and pid != speaker and pid in chars and r.get("role") in ("scene_co_actor", "action_target", "direct_addressee"):
                return pid
    if (source == "npc_chain" or not effective_user_turn) and history:
        prev_sp = history[-1].get("speaker")
        if prev_sp in chars and prev_sp != speaker:
            return prev_sp
    ch_type = (state.get("active_channel") or {}).get("channel_type", "in_person")
    entities = state.get("entities") or {}
    sp_loc = (entities.get(speaker) or {}).get("location_id")
    user_loc = (entities.get("user") or {}).get("location_id")
    if ch_type != "in_person" or (sp_loc and sp_loc == user_loc):
        return "user"
    others = [c for c in presence.co_located_npcs(pack, state, sp_loc) if c != speaker]
    return others[0] if others else "user"


def route_v3_turn(
    key: str,
    director_model: str,
    extract_model: Any,
    pack: dict,
    state: dict,
    history: list[dict],
    *,
    source: str = "user",
    channel_override: str = "auto",
    mode: str = "single",
    force: str | None = None,
    new_user_turn: bool = False,
    options: dict | None = None,
    session_id: str = "",
    db_path: str | None = None,
    extract_fn: Callable[[str, str], tuple[dict, float]] | None = None,
    direct_fn: Callable[[dict, dict, list[dict]], dict] | None = None,
    embedder: OpenRouterEmbedder | None = None,
) -> tuple[dict, dict, float]:
    """Run the complete Dual-Stage V3 turn router."""
    opts = options or {}
    st = presence.ensure_v3_state(pack, state)
    if channel_override in ("in_person", "dm_text", "group_text"):
        ch = st.setdefault("active_channel", {})
        ch["channel_type"] = channel_override
        if channel_override == "in_person":
            ch["participants"] = ["user"] + presence.co_located_npcs(pack, st)
        st["interaction_frame"] = continuity.get_active_frame(pack, st)

    if embedder is None:
        embedder = make_embedder(key, opts, db_path=db_path)

    effective_user_turn = bool(new_user_turn) or (
        source != "npc_chain" and bool(history) and history[-1].get("speaker") == "user"
    )
    embed_cost_before = float(getattr(embedder, "total_cost", 0.0) or 0.0) if embedder is not None else 0.0
    logic_cost = 0.0
    user_text = ""
    if effective_user_turn and history and history[-1].get("speaker") == "user":
        user_text = str(history[-1].get("content") or "")

    # ----------------------------------------------------------------- STAGE 1
    if effective_user_turn and user_text:
        st["v3_turn_queue"] = {"pending_responders": [], "deferred_audience": [], "trigger_id": None}
        use_logic = opts.get("use_logic_llm", True) is not False
        stage1 = stage1_logic.run_stage1(
            pack,
            st,
            history[:-1],
            user_text,
            extract_fn=extract_fn,
            embedder=embedder,
            use_logic_llm=use_logic,
        )
        st = stage1["state"]
        logic_cost = round(float(stage1.get("logic_cost") or 0.0), 7)
        events = stage1["events"]
        last_ev = events[-1]
        history[-1]["events"] = events
        history[-1]["delivery_state"] = last_ev["delivery_state"]
        history[-1]["channel_type"] = st["active_channel"]["channel_type"]
        history[-1]["witnesses"] = list(last_ev["witnesses"])
        history[-1]["observers"] = list(last_ev["observers"])
        memory.ingest_stage1_extractions(
            st,
            stage1,
            turn_id=history[-1].get("turn_id", len(history)),
            clock=st.get("clock"),
        )
    else:
        # Continuation / npc_chain turn
        frame = continuity.get_active_frame(pack, st)
        present = presence.co_located_npcs(pack, st)
        target_npcs = [c for c in frame["participants"] if c != "user"] or present
        stage1 = {
            "state": st,
            "events": history[-1].get("events") if (history and isinstance(history[-1].get("events"), list)) else [
                {"delivery_state": frame["state_id"], "witnesses": ["user"] + target_npcs, "text": ""}
            ],
            "active_frame": frame,
            "continuity_action": "continue",
            "duration_minutes": 0,
            "stage1_source": "continuation",
            "candidate_states": [frame["state_id"]],
            "candidate_durations": [],
            "continuity_questions": {},
            "query_vec": None,
            "created_location": None,
        }

    # Living World tick when enabled
    lw_events = living_world.tick(pack, st)

    # ----------------------------------------------------------------- STAGE 2
    chars = pack.get("characters") or {}
    stage2_viewers = list(dict.fromkeys(
        cid
        for ev in (stage1.get("events") or [])
        if ev.get("delivery_state") != "inner_thought"
        for cid in (ev.get("witnesses") or [])
        if cid in chars
    ))
    queued_reason: str | None = None
    if not effective_user_turn and history:
        already: set[str] = set()
        for m in reversed(history):
            if m.get("speaker") == "user":
                break
            if m.get("speaker") in chars:
                already.add(m["speaker"])
        last_npc = history[-1].get("speaker") if history[-1].get("speaker") in chars else None

        if not force:
            q = st.get("v3_turn_queue") or {}
            pending = q.get("pending_responders") or []
            for idx, item in enumerate(pending):
                cand_id = item.get("id") if isinstance(item, dict) else None
                if cand_id and cand_id in stage2_viewers and cand_id not in already:
                    pending.pop(idx)
                    force = cand_id
                    queued_reason = item.get("reason") or "queued_continuation"
                    break

        if not force and stage2_viewers:
            unspoken = [c for c in stage2_viewers if c not in already]
            if not unspoken and last_npc in stage2_viewers and len(stage2_viewers) > 1:
                unspoken = [c for c in stage2_viewers if c != last_npc]
            if unspoken:
                stage2_viewers = unspoken
                unspoken_set = set(unspoken)
                stage1 = {
                    **stage1,
                    "events": [
                        {
                            **ev,
                            "witnesses": [
                                w for w in (ev.get("witnesses") or [])
                                if w == "user" or w in unspoken_set
                            ],
                        }
                        for ev in (stage1.get("events") or [])
                    ],
                }

    directed: dict = {}
    decision_cost = 0.0
    if stage2_viewers and direct_fn is not None:
        s2_pack = scoped_pack(pack, stage2_viewers)
        s2_state = scoped_state_for_viewers(pack, st, stage2_viewers)
        s2_history = epistemic.project_history(history, stage2_viewers, perspective="witness")
        try:
            with rb.role("decision"):
                directed = direct_fn(s2_pack, s2_state, s2_history) or {}
            decision_cost = round(float(directed.get("cost") or 0.0), 7)
        except rb.BudgetExceeded:
            raise
        except Exception:
            directed = {}

    embed_cost_route = (
        round(max(0.0, float(getattr(embedder, "total_cost", 0.0) or 0.0) - embed_cost_before), 7)
        if embedder is not None
        else 0.0
    )
    total_cost = round(logic_cost + decision_cost + embed_cost_route, 7)

    directed_probs = responder.parse_directed_probs(pack, directed.get("speaker_probs"))
    try:
        chain_max = int(opts.get("chain_max", 2)) if opts.get("chain_max") is not None else 2
    except (TypeError, ValueError):
        chain_max = 2
    reaction = epistemic.select_responder(
        pack,
        st,
        history,
        stage1,
        directed_speaker=directed.get("speaker"),
        directed_probs=directed_probs,
        suggested_actions=directed.get("_reaction_suggestions"),
        force=force,
        chain_max=chain_max,
        source=source,
    )
    if queued_reason:
        reaction["reason"] = queued_reason
    if effective_user_turn:
        st["v3_turn_queue"] = {
            "pending_responders": copy.deepcopy(reaction.get("queue") or []),
            "deferred_audience": copy.deepcopy(reaction.get("deferred_audience") or []),
            "trigger_id": reaction.get("trigger_id"),
            "collective_all": bool(reaction.get("collective_all")),
        }

    speaker = reaction.get("speaker") or NARRATOR
    reaction_toward = _resolve_reaction_toward(pack, st, history, speaker, reaction, source, effective_user_turn)
    active_frame = stage1["active_frame"]
    v3_meta = {
        "engine": "v3",
        "stage1_source": stage1.get("stage1_source"),
        "logic_error": stage1.get("logic_error"),
        "continuity_action": stage1.get("continuity_action"),
        "active_frame": copy.deepcopy(active_frame),
        "candidate_states": list(stage1.get("candidate_states") or []),
        "candidate_durations": list(stage1.get("candidate_durations") or []),
        "candidate_triggers": list(stage1.get("candidate_triggers") or []),
        "responder_trigger": reaction.get("trigger_id"),
        "participant_roles": list(reaction.get("participant_roles") or []),
        "candidates_debug": list(reaction.get("candidates_debug") or []),
        "queued_responders": [q.get("id") for q in (reaction.get("queue") or [])],
        "deferred_audience": [d.get("id") for d in (reaction.get("deferred_audience") or [])],
        "duration_minutes": stage1.get("duration_minutes", 0),
        "action_duration_group": stage1.get("action_duration_group"),
        "time_reason": stage1.get("time_reason") or "",
        "clock_before": stage1.get("clock_before"),
        "clock_after": stage1.get("clock_after") or copy.deepcopy(st.get("clock")),
        "created_location": stage1.get("created_location"),
        "entity_moves": list(stage1.get("entity_moves") or []),
        "occupied_locations": presence.occupied_locations_summary(pack, st),
        "stage2_viewers": stage2_viewers,
        "living_world_events": lw_events,
        "responder": {k: v for k, v in reaction.items() if k not in ("queue", "deferred_audience", "participant_roles", "candidates_debug")},
        "costs": {
            "logic": logic_cost,
            "decision": decision_cost,
            "embed": embed_cost_route,
        },
        "embedding": embedder.usage_summary() if embedder is not None else None,
    }

    decision = {
        "turn_source": source,
        "group_mode": "single",
        "channel_type": st["active_channel"]["channel_type"],
        "speaker": speaker,
        "speaker_name": _name(pack, speaker),
        "speaker_why": reaction.get("reason") or "v3_epistemic_router",
        "speaker_conf": directed.get("speaker_conf", 1.0 if speaker != NARRATOR else 0.0),
        "speaker_probs": directed.get("speaker_probs") or {},
        "reaction_action": reaction.get("action", "reply"),
        "reaction_toward": reaction_toward,
        "_group_answer": bool(reaction.get("is_group_question")),
        "_collective_all": bool(reaction.get("collective_all")),
        "owed": [],
        "requested_replies": [],
        "arriving": [],
        "entering": False,
        "moving_companions": [],
        "user_time_delta": "instant",
        "user_move_to": stage1.get("moved_to") or "stay",
        "turn_type": directed.get("turn_type") or "thoai",
        "turn_type_label": directed.get("turn_type_label") or "Đối thoại là chính",
        "scene_vibe": directed.get("scene_vibe") or st.get("scene_vibe") or "lively",
        "lore": directed.get("lore") or [],
        "lore_used": directed.get("lore_used") or [],
        "active_modules": directed.get("active_modules") or [],
        "cost": total_cost,
        "v3_meta": v3_meta,
        "_v3_query_vec": stage1.get("query_vec"),
        "_v3_time_info": {
            "duration_minutes": stage1.get("duration_minutes", 0),
            "group": stage1.get("action_duration_group"),
            "reason": stage1.get("time_reason") or "",
            "clock_before": stage1.get("clock_before"),
            "clock_after": stage1.get("clock_after") or copy.deepcopy(st.get("clock")),
        },
    }
    st = sync_legacy_fields(pack, st)
    return decision, st, total_cost


def commit_v3_npc_reply(
    pack: dict,
    state: dict,
    history: list[dict],
    decision: dict,
    text: str,
    *,
    session_id: str = "",
    embedder: OpenRouterEmbedder | None = None,
    chain_max: int = 2,
) -> tuple[dict, dict]:
    """Finalize an NPC reply turn with proper delivery_state, witnesses, observers, and cache."""
    st = presence.ensure_v3_state(pack, state)
    speaker = decision["speaker"]
    frame = (decision.get("v3_meta") or {}).get("active_frame") or continuity.get_active_frame(pack, st)
    turn_id = (history[-1].get("turn_id", 0) + 1) if history else 1

    if decision.get("reaction_action") == "silent" or not str(text or "").strip():
        turn_result = {
            "turn_id": turn_id,
            "speaker": speaker,
            "speaker_name": _name(pack, speaker),
            "content": "",
            "channel_type": (st.get("active_channel") or {}).get("channel_type", "in_person"),
            "witnesses": ["user", speaker] if speaker in (pack.get("characters") or {}) else ["user"],
            "events": [],
            "reaction_action": "silent",
            "v3_meta": decision.get("v3_meta"),
        }
        return turn_result, sync_legacy_fields(pack, st)

    reply_ev = epistemic.build_npc_reply_event(pack, st, speaker, text, frame, clock=st.get("clock"))
    # If an NPC switches out of a private frame into an overt public room action, promote the room frame
    if (
        reply_ev.get("delivery_state") == "public_room"
        and frame.get("state_id") in ("remote_dm", "private_whisper", "written_note", "nonverbal_signal", "voice_call")
    ):
        user_loc = (st.get("entities") or {}).get("user", {}).get("location_id")
        present_now = presence.co_located_npcs(pack, st, user_loc)
        st["interaction_frame"] = {
            "state_id": "public_room",
            "participants": ["user"] + present_now,
            "sub_zone": "main_area",
            "location_id": user_loc,
            "channel_type": (st.get("active_channel") or {}).get("channel_type", "in_person"),
            "barrier_id": None,
            "sticky": False,
        }
    entities = st.get("entities") or {}
    for cid in (pack.get("characters") or {}):
        ent = entities.get(cid)
        if isinstance(ent, dict):
            ent["silence_turns"] = 0 if cid == speaker else int(ent.get("silence_turns") or 0) + 1

    # Track post-reply NPC movements from the NPC's own reply narration
    applied_post_moves: list[dict] = []
    if speaker in (pack.get("characters") or {}):
        raw_post_moves = location_tracker.extract_chat_movements(pack, st, text, actor_id=speaker)
        _, applied_post_moves, _ = location_tracker.apply_tracked_movements(
            pack, st, raw_post_moves, clock=st.get("clock"),
        )

    # Embed new episodic events into SQLite cache once at commit time (if embedder active)
    if embedder is not None and session_id:
        to_cache: list[tuple[str, str]] = []
        if history and history[-1].get("speaker") == "user":
            utid = history[-1].get("turn_id")
            for idx, ev in enumerate(history[-1].get("events") or []):
                if isinstance(ev, dict) and ev.get("delivery_state") != "inner_thought" and ev.get("text"):
                    to_cache.append((f"turn:{utid}:{idx}", ev["text"]))
        if reply_ev.get("delivery_state") != "inner_thought" and reply_ev.get("text"):
            to_cache.append((f"turn:{turn_id}:0", reply_ev["text"]))
        if to_cache:
            embedder.embed_cached(f"session:{session_id}", to_cache)

    if embedder is not None and isinstance(decision.get("v3_meta"), dict):
        decision["v3_meta"]["embedding"] = embedder.usage_summary()
        decision["v3_meta"].setdefault("costs", {})["embed"] = round(
            float(getattr(embedder, "total_cost", 0.0) or 0.0), 7
        )

    turn_result = {
        "turn_id": turn_id,
        "speaker": speaker,
        "speaker_name": _name(pack, speaker),
        "content": str(text).strip(),
        "delivery_state": reply_ev["delivery_state"],
        "channel_type": (st.get("active_channel") or {}).get("channel_type", "in_person"),
        "witnesses": list(reply_ev["witnesses"]),
        "observers": list(reply_ev["observers"]),
        "events": [reply_ev],
        "reaction_action": decision.get("reaction_action", "reply"),
        "post_reply_moves": applied_post_moves,
        "v3_meta": decision.get("v3_meta"),
    }
    handoff = responder.evaluate_post_reply_handoff(
        pack, st, list(history or []) + [turn_result], decision, [reply_ev], chain_max=chain_max,
    )
    turn_result["handoff"] = handoff
    if isinstance(decision.get("v3_meta"), dict):
        decision["v3_meta"]["handoff"] = copy.deepcopy(handoff)
        if applied_post_moves:
            decision["v3_meta"]["post_reply_moves"] = copy.deepcopy(applied_post_moves)
        decision["v3_meta"]["occupied_locations"] = presence.occupied_locations_summary(pack, st)
    return turn_result, sync_legacy_fields(pack, st)
