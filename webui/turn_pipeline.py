"""Shared routing and prompt preparation for live turns, preview and replay."""

import json
import group
import lore
import rpformat
import simulation
import translator


class NoEligibleReaction(ValueError):
    """No remaining participant can react to the last audible event."""


def _reaction_message(pack, message):
    """Annotate inferred targets without changing persisted event history."""
    import copy
    result = copy.deepcopy(message)
    for event in result.get("events") or []:
        if isinstance(event, dict) and event.get("kind") == "speech" and isinstance(event.get("target_id"), str):
            event["is_addressed"] = event["target_id"] in (group.resolve_addressees(pack, event.get("text") or "").get("addressed") or [])
    return result


def _after_silence_candidates(history, available):
    """Limit a continuation to listeners who have not already stayed silent."""
    if not history or history[-1].get("reaction_action") != "silent":
        return None
    silent = set()
    index = len(history) - 1
    while index >= 0 and history[index].get("reaction_action") == "silent":
        silent.add(history[index].get("speaker"))
        index -= 1
    if index < 0:
        return []
    events = history[index].get("events")
    if not isinstance(events, list):
        return []
    event = next((item for item in reversed(events) if isinstance(item, dict)
                  and item.get("kind") in ("speech", "whisper", "message")), None)
    witnesses = event.get("witnesses") if event else None
    if not isinstance(witnesses, list):
        return []
    actor = event.get("actor_id") if event else None
    return [cid for cid in available if cid in witnesses and cid not in silent and cid != actor]


def decision_models(options):
    director = (options.get("director_model") or "").strip() or "microsoft/microsoft-decision-1"
    ex_prov = (options.get("extract_provider") or "openrouter").strip().lower()
    ex_model = (options.get("extract_model") or "").strip()
    if ex_prov == "openrouter":
        if not ex_model and options.get("provider") == "openrouter":
            ex_model = options.get("model")
        return director, ex_model or "deepseek/deepseek-v4.1-flash-1017"
    fallback_default = "gpt-6-luna" if ex_prov == "agy_byom" else (options.get("model") or "")
    return director, {
        "provider": ex_prov,
        "model": ex_model or fallback_default,
        "base_url": options.get("extract_base_url") or "",
        "api_key": options.get("extract_api_key") or "",
        "agy_byom_url": options.get("agy_byom_url") or "",
    }


def _channel_candidates(pack, state, channel_type):
    if channel_type == "in_person":
        return rpformat.co_located_npcs(pack, state)
    active = state.get("active_channel") or {}
    if active.get("channel_type") != channel_type:
        return []
    cast = group.cast_by_id(pack)
    return [cid for cid in active.get("participants", []) if cid in cast]


def preview_speaker(pack, state, text, force_speaker, group_mode):
    cast = group.cast_by_id(pack)
    if force_speaker in cast or force_speaker in (group.NARRATOR, group.SCENE_SPEAKER):
        return force_speaker
    if group_mode == "scene" and len(cast) > 1:
        return group.SCENE_SPEAKER
    channel_type = (state.get("active_channel") or {}).get("channel_type", "in_person")
    available = _channel_candidates(pack, state, channel_type)
    resolved = group.resolve_addressees(pack, text)
    targets = resolved["addressed"]
    if targets:
        return next((cid for cid in targets if cid in available), group.NARRATOR)
    if resolved["ambiguous"]:
        return group.NARRATOR
    return next(iter(available), group.NARRATOR)


def _fallback_decision(pack, state, history, source, channel_override, mode, force, reason, error):
    active = state.get("active_channel") or {}
    channel_type = channel_override if channel_override in group.CHANNEL_TYPES else active.get("channel_type", "in_person")
    available = _channel_candidates(pack, state, channel_type)
    text = history[-1]["content"] if history and history[-1]["speaker"] == "user" and source == "user" else ""
    resolved = group.resolve_addressees(pack, text)
    targets = [cid for cid in resolved["addressed"] if cid in available]
    if group._requests_everyone_reply(text) and channel_type != "dm_text":
        targets = available
    if channel_type == "dm_text":
        targets = targets[:1]
    if force in available or force == group.NARRATOR:
        speaker = force
    elif mode == "scene" and len(available) > 1:
        speaker = group.SCENE_SPEAKER
    else:
        speaker = next(iter(targets), group.NARRATOR)
    owed = [cid for cid in targets if cid != speaker] if mode != "scene" else []
    if source == "npc_chain":
        owed = [cid for cid in (state.get("owed") or []) if cid in available and cid != speaker]
    movement = group.detect_location_change(pack, state, text, channel_type) if text else None
    return {
        "turn_source": source, "group_mode": mode, "channel_type": channel_type,
        "comm_medium": active.get("medium") if active.get("channel_type") == channel_type else None,
        "speaker": speaker, "speaker_name": group.name_of(pack, speaker),
        "speaker_why": reason if speaker == force and reason else f"định tuyến dự phòng ({error})",
        "speaker_conf": 0, "speaker_probs": {},
        "ambiguous_mentions": resolved["ambiguous"], "owed": owed,
        "requested_replies": targets if channel_type != "dm_text" else [],
        "addressee": targets[0] if targets else None,
        "is_group_address": len(targets) > 1,
        "arriving": [], "entering": False, "moving_companions": [],
        "user_time_delta": "instant", "user_move_to": "stay",
        "turn_type": "mo_ta", "turn_type_label": group.TURN_TYPES["mo_ta"],
        "lore": [], "lore_used": [], "active_modules": [], "cost": 0, "secs": 0,
        **(movement or {}),
    }


def route_turn(key, director, extractor, pack, state, history, *, source, channel_override, mode,
               force=None, reason=None, new_user_turn=False, simulation_events_override=None):
    """Run Phase 1 and apply the pre-render state transition on user turns."""
    if simulation.enabled(state):
        return _route_simulation(key, director, extractor, pack, state, history, source, channel_override, mode, force, new_user_turn,
                                 simulation_events_override)
    try:
        decision = group.direct(
            key, director, pack, state, history, force_speaker=force, force_reason=reason,
            turn_source=source, channel_override=channel_override, group_mode=mode,
        )
    except Exception as error:
        decision = _fallback_decision(pack, state, history, source, channel_override, mode, force, reason, error)

    cost = decision.get("cost") or 0
    if source == "user":
        state, extraction_cost = group.apply_pre_render_updates(key, extractor, pack, state, history, decision)
        cost += extraction_cost
        if new_user_turn:
            channel = state["active_channel"]
            history[-1]["channel_type"] = channel["channel_type"]
            history[-1]["witnesses"] = list(channel["participants"])
    return decision, state, cost


def _refresh_simulation_channel(pack, state):
    entities = state.get("entities") or {}
    user = entities.get("user") or {}
    available = [entry["char_id"] for entry in pack.get("cast") or []
                 if not user.get("transit") and (entities.get(entry["char_id"]) or {}).get("location_id") == user.get("location_id")
                 and not (entities.get(entry["char_id"]) or {}).get("transit")
                 and not (entities.get(entry["char_id"]) or {}).get("at_door")]
    channel = state.get("active_channel") or {}
    if channel.get("channel_type", "in_person") == "in_person":
        channel["participants"] = ["user"] + available
    else:
        available = [cid for cid in channel.get("participants", []) if cid in (pack.get("characters") or {})]
    return available, channel


def _process_background(pack, state, history, before):
    """Apply background events across the elapsed story interval."""
    from iso_engine import background
    background.process(pack, state, history, before.get("clock") or {})


def _route_simulation(key, director, extractor, pack, state, history, source, channel_override, mode, force, new_user_turn,
                      events_override=None):
    """Resolve movement locally before choosing a speaker and recording visibility."""
    import copy
    from iso_engine import request_budget as rb, turn_logic
    proposal = None

    before = copy.deepcopy(state)
    decision = _fallback_decision(pack, state, history, source, channel_override, "single", None, None, "simulation")
    from iso_engine import agenda
    planning = bool(new_user_turn and agenda.is_planning(history[-1]["content"]))
    planned_movement = (simulation.movement_before_plan(pack, state, history[-1]["content"], decision["channel_type"])
                        if new_user_turn and not planning else None)
    if planning:
        decision.update({"user_move_to": "stay", "user_time_delta": "instant"})
        decision.pop("move_status", None)
        decision.pop("explicit_time_override", None)
    elif planned_movement:
        decision.update(planned_movement)
    if new_user_turn and not planning and decision.get("user_move_to") in (None, "stay", "new_place"):
        movement = simulation.movement_before_speech(pack, state, history[-1]["content"], decision["channel_type"])
        if movement:
            decision.update(movement)
    decision.update({"speaker": group.NARRATOR, "seen_physical": [], "arriving": [],
                     "moving_companions": [], "owed": [], "requested_replies": []})
    if decision.get("channel_type") == "dm_text":
        active = state.get("active_channel") or {}
        existing = [cid for cid in active.get("participants") or [] if cid in (pack.get("characters") or {})]
        if active.get("channel_type") != "dm_text":
            existing = []
        text = history[-1].get("content", "") if history and history[-1].get("speaker") == "user" else ""
        named = group.resolve_addressees(pack, text).get("addressed") if text else []
        targets = existing or ([force] if force in (pack.get("characters") or {}) else named)
        if len(targets) != 1:
            raise ValueError("Hãy chọn chính xác một người nhận trước khi gửi tin nhắn riêng.")
        decision["addressee"] = targets[0]
    prior_transit = copy.deepcopy(((before.get("entities") or {}).get("user") or {}).get("transit"))
    if new_user_turn and not planning and not planned_movement and not group._is_pure_dialogue_time_mention(history[-1]["content"]):
        clock = group._detect_narration_clock(history[-1]["content"], state.get("clock"), is_opening=len(history) <= 1)
        if clock:
            decision.update({"user_time_delta": "explicit_time", "explicit_time_override": clock})
    if source == "user" and new_user_turn:
        state, _ = group.apply_pre_render_updates("", "", pack, state, history, decision)
    entities = state.get("entities") or {}
    user_entity = entities.get("user") or {}
    if decision.get("move_status") == "in_transit" and user_entity.get("transit"):
        user_entity["location_id"] = user_entity["transit"].get("from")
    elif prior_transit and decision.get("user_move_to") in (None, "stay"):
        user_entity["transit"] = prior_transit
        user_entity["location_id"] = prior_transit.get("from")
    elif (prior_transit and decision.get("user_move_to") == prior_transit.get("to")
          and decision.get("user_time_delta") == "instant"):
        state["clock"] = copy.deepcopy(before.get("clock") or {})
    if isinstance(state.get("background"), dict):
        _process_background(pack, state, history, before)
    available, channel = _refresh_simulation_channel(pack, state)
    from iso_engine import reactions
    continuation_candidates = _after_silence_candidates(history, available) if not new_user_turn else None
    pending_question_history = None
    if continuation_candidates is not None:
        source_index = len(history) - 1
        while source_index >= 0 and history[source_index].get("reaction_action") == "silent":
            source_index -= 1
        source_message = _reaction_message(pack, history[source_index]) if source_index >= 0 else None
        if source_message and reactions.is_group_question(source_message, available):
            question_listeners = [cid for cid in available if reactions.is_group_question(source_message, [cid])]
            continuation_candidates = [cid for cid in continuation_candidates if cid in question_listeners]
            pending_question_history = [*history[:source_index], source_message]
            if not continuation_candidates:
                continuation_candidates = question_listeners
            if force in question_listeners and force not in continuation_candidates:
                continuation_candidates = [*continuation_candidates, force]
        if not continuation_candidates:
            raise NoEligibleReaction("Không còn nhân vật phù hợp để tiếp diễn.")
        force = force if force in continuation_candidates else None
        if not pending_question_history and not force:
            possible = [reactions.choose(pack, state, history, continuation_candidates, target=cid,
                                         new_user_turn=False, co_present=available)
                        for cid in continuation_candidates]
            if all(item and item.get("action") == "silent" for item in possible):
                raise NoEligibleReaction("Không còn nhân vật phù hợp để tiếp diễn.")

    if new_user_turn:
        events = simulation.perception.build_events(pack, before, state, history[-1]["content"], decision)
        if events_override is not None:
            saved_moves = [event.get("destination_id") for event in events_override if event.get("kind") == "move"]
            current_moves = [event.get("destination_id") for event in events if event.get("kind") == "move"]
            if saved_moves != current_moves:
                raise ValueError("Di chuyển trong tin đã thay đổi so với sự kiện đã lưu, không thể tạo lại an toàn.")
            events = copy.deepcopy(events_override)
        if (events_override is None and rb.current() is not None and len(events) == 1 and events[0].get("kind") in ("speech", "message")
                and turn_logic.needs_logic(events[0].get("text", "")) and group._has_extract_auth(key, extractor)):
            try:
                payload = {"text": events[0]["text"], "characters": {cid: group.name_of(pack, cid) for cid in pack.get("characters") or {}},
                           "channel": channel.get("channel_type", "in_person")}
                with rb.role("logic"):
                    proposal, _ = group.extract_json(key, extractor, turn_logic.PROMPT, json.dumps(payload, ensure_ascii=False), max_tokens=600)
            except rb.BudgetExceeded:
                raise
            except Exception:
                proposal = None
        if proposal:
            events = turn_logic.refine(pack, events, proposal)
        history[-1]["events"] = events
        history[-1]["channel_type"] = channel.get("channel_type", "in_person")
        witnesses = [set(event.get("witnesses") or []) for event in events]
        history[-1]["witnesses"] = sorted(set.intersection(*witnesses)) if witnesses else []
    else:
        events = []

    def explicitly_addressed(event):
        target_id = event.get("target_id")
        if target_id not in available:
            return False
        if event.get("kind") in ("whisper", "message"):
            return True
        return target_id in (group.resolve_addressees(pack, event.get("text") or "").get("addressed") or [])
    target = next((event.get("target_id") for event in (events if rb.current() is not None else reversed(events))
                   if explicitly_addressed(event)), None)
    public_decision = {"speaker": group.SCENE_SPEAKER if available else group.NARRATOR}
    director_state, director_history = simulation.context(pack, state, history, public_decision)
    director_pack = simulation.scoped_pack(pack, simulation.audience(pack, state, public_decision))
    directed = {}
    if key:
        try:
            from iso_engine import request_budget as rb
            with rb.role("decision"):
                directed = group.direct(key, director, director_pack, director_state, director_history,
                                        force_speaker=force if force in available else None,
                                        turn_source=source, channel_override=channel_override, group_mode=mode)
        except rb.BudgetExceeded:
            raise
        except Exception:
            pass
    directed_delta = directed.get("user_time_delta")
    if (new_user_turn and not planning and not planned_movement and decision.get("user_time_delta") == "instant"
            and directed_delta in (*rpformat.TIME_DELTAS, "next_morning")
            and directed_delta != "instant"
            and not group._is_pure_dialogue_time_mention(history[-1]["content"])):
        old_state = copy.deepcopy(state)
        state["clock"] = rpformat.apply_time_delta(state.get("clock"), directed_delta)
        if isinstance(state.get("background"), dict):
            _process_background(pack, state, history, old_state)
            available, channel = _refresh_simulation_channel(pack, state)
        decision["user_time_delta"] = directed_delta
        events = simulation.perception.build_events(pack, before, state, history[-1]["content"], decision)
        if events_override is not None:
            events = copy.deepcopy(events_override)
        elif proposal:
            events = turn_logic.refine(pack, events, proposal)
        history[-1]["events"] = events
        witnesses = [set(event.get("witnesses") or []) for event in events]
        history[-1]["witnesses"] = sorted(set.intersection(*witnesses)) if witnesses else []
        target = next((event.get("target_id") for event in (events if rb.current() is not None else reversed(events))
                       if explicitly_addressed(event)), None)
    directed_speaker = directed.get("speaker")
    eligible = continuation_candidates if continuation_candidates is not None else available
    if source == "npc_chain":
        already_spoken = set(group.recent_chain_speakers(history))
        last_events = history[-1].get("events") or [] if history else []
        listeners = {cid for event in last_events if event.get("kind") in ("speech", "whisper", "message")
                     for cid in event.get("witnesses") or []}
        eligible = [cid for cid in eligible if cid not in already_spoken and cid in listeners]
    if new_user_turn and events and all(event.get("kind") in ("whisper", "message", "thought") for event in events):
        eligible = [cid for cid in available if any(event.get("kind") in ("whisper", "message")
                    and cid in (event.get("witnesses") or []) for event in events)]
    chain_target = force if source == "npc_chain" and force in eligible else target
    reaction_history = pending_question_history or ([*history[:-1], _reaction_message(pack, history[-1])] if history else history)
    reaction = reactions.choose(pack, state, reaction_history, eligible, target=chain_target, force=force if source != "npc_chain" else None,
                                suggested=directed_speaker, new_user_turn=new_user_turn or bool(pending_question_history),
                                co_present=available,
                                suggested_action=({cid: value for cid, value in (directed.get("_reaction_suggestions") or {}).items()
                                                   if cid in eligible and value in ("reply", "ask", "silent")}
                                                  if mode != "scene" or target or force else {}))
    if continuation_candidates is not None and reaction and reaction.get("action") == "silent":
        raise NoEligibleReaction("Không còn nhân vật phù hợp để tiếp diễn.")
    speaker = force if force in eligible else target if target in eligible else (directed_speaker if directed_speaker in eligible else None)
    speaker = speaker or (eligible[0] if eligible else group.NARRATOR)
    if reaction:
        speaker = reaction["speaker"]
    common_history = simulation.visible_history(history, available)
    asymmetric = any(simulation.visible_history(history, [cid]) != common_history for cid in available)
    asymmetric = asymmetric or any(
        "all" not in (fact.get("known_by") or [])
        and any(cid in (fact.get("known_by") or []) for cid in available)
        and not all(cid in (fact.get("known_by") or []) for cid in available)
        for fact in state.get("hard_memory") or []
    )
    if mode == "scene" and not reaction and not force and not target and len(available) > 1 and not asymmetric and eligible == available:
        speaker = group.SCENE_SPEAKER
    if mode == "scene" and speaker != group.SCENE_SPEAKER:
        mode = "single"
    decision.update({"speaker": speaker, "speaker_name": group.name_of(pack, speaker),
                     "speaker_why": "Định tuyến theo phạm vi tiếp nhận", "group_mode": mode,
                     "addressee": target, "ambiguous_mentions": []})
    if reaction:
        reasons = {"forced": "Người chơi chọn nhân vật", "addressed": "Nhân vật được gọi hoặc đến lượt phản ứng",
                   "owed": "Nhân vật còn lượt đáp", "urgent": "Nhân vật nghe tình huống khẩn cấp",
                   "goal": "Nhân vật chủ động theo mục tiêu"}
        decision["speaker_why"] = reasons.get(reaction.get("reason"), "Định tuyến theo phạm vi tiếp nhận")
        toward = reaction.get("toward")
        decision["reaction_action"] = reaction["action"]
        decision["reaction_toward"] = toward if toward == "user" or toward in available else "user"
        if reaction_history and reactions.is_group_question(reaction_history[-1], [speaker]) and not force and target is None:
            decision["_group_answer"] = True
        decision["_reaction"] = reaction
    elif (new_user_turn and available and not eligible and events) or (source == "npc_chain" and not eligible):
        decision["reaction_action"] = "silent"
        decision["reaction_toward"] = "user"
    owed_source = state.get("owed") if source == "npc_chain" or not new_user_turn else directed.get("owed")
    if rb.current() is not None and new_user_turn:
        owed_source = list(dict.fromkeys(event.get("target_id") for event in events
                                        if explicitly_addressed(event) and event.get("target_id") in eligible
                                        and event.get("target_id") != speaker))
    decision["owed"] = [cid for cid in (owed_source or []) if cid in available and cid != speaker]
    decision["requested_replies"] = [cid for cid in (directed.get("requested_replies") or [])
                                     if cid in available and cid != speaker]
    if decision.get("reaction_action") == "silent":
        decision["owed"] = [cid for cid in decision["owed"] if cid != speaker]
        decision["requested_replies"] = [cid for cid in decision["requested_replies"] if cid != speaker]
    state["owed"] = list(decision["owed"])
    state["requested_replies"] = list(decision["requested_replies"])
    for name in ("turn_type", "turn_type_label", "scene_vibe", "speaker_conf", "speaker_probs", "active_modules", "lore_used"):
        if name in directed:
            decision[name] = directed[name]
    return decision, rpformat.sync_legacy_state(pack, state), float(directed.get("cost") or 0)


def compile_turn(pack, state, history, decision, lorebooks, options):
    """Run Phase 2 with the same lore options in live, preview and replay."""
    active_lore, entries, tokens = [], [], 0
    if lorebooks:
        active_lore, entries, tokens = lore.activate(
            lorebooks, history,
            scan_depth=int(options.get("lore_scan_depth", 4)),
            recursive=bool(options.get("lore_recursive", True)),
            budget=int(options.get("lore_budget", 6000)),
            whole_words=bool(options.get("lore_whole_words", True)),
        )
    messages = group.compile_context_4zones(pack, state, history, decision, active_lore=active_lore)
    use_translation = translator.is_enabled(options)
    if use_translation:
        messages = translator.apply_pivot_instruction(messages, pack, state, decision, options)
    if simulation.enabled(state):
        messages[-1]["content"] += "\n\n" + simulation.writer_boundary(pack, state, decision)
        logs = state.get("_simulation_background_log") or []
        if logs:
            locations = state.get("locations") or pack.get("locations") or {}
            lines = []
            for item in logs:
                actor = group.name_of(pack, item.get("actor_id"))
                place = rpformat.location_breadcrumb(locations, item.get("location_id")) or "chưa rõ địa điểm"
                clock = rpformat.format_clock(item.get("clock") or {})
                lines.append(f"- {clock} · {place} · {actor}: {item['text']}")
            messages[-1]["content"] += "\n\n[SỰ KIỆN NỀN MÀ NHÂN VẬT ĐÃ CHỨNG KIẾN]\n" + "\n".join(lines)
        reaction = decision.get("_reaction")
        if reaction and reaction.get("speaker") == decision.get("speaker"):
            goal = {"protect": "thận trọng bảo vệ điều riêng tư", "verify": "muốn kiểm chứng trước khi tin",
                    "engage": "muốn chủ động trò chuyện", "observe": "ưu tiên quan sát", "auto": "phản ứng tự nhiên"}.get(reaction.get("goal"), "phản ứng tự nhiên")
            act = "hỏi lại để làm rõ" if reaction.get("action") == "ask" else "đáp lại"
            target = group.name_of(pack, decision.get("reaction_toward")) if decision.get("reaction_toward") != "user" else "người chơi"
            messages[-1]["content"] += (f"\n\n[Ý ĐỊNH CỦA NGƯỜI NÓI]\n- Với {target}, {act}, {goal}. "
                f"Mức tin tưởng {reaction.get('trust', 50)}/100, mức thân thiết {reaction.get('level', 50)}/100. "
                "Hai mức này độc lập. Thể hiện tự nhiên, chỉ dựa vào thông tin nhân vật được biết.")
            if reaction.get("cue") == "protect_private":
                messages[-1]["content"] += "\n- Nếu được hỏi công khai về điều riêng, tránh tiết lộ và phản ứng tự nhiên."
            if reaction.get("cue") == "group_answer" or decision.get("_group_answer"):
                messages[-1]["content"] += ("\n- Hãy đáp lại câu hỏi chung bằng lời tự nhiên. Nếu chưa biết, nói ngắn gọn là chưa biết hoặc hỏi lại. "
                    "Không tự xác nhận tin đồn, không suy đoán ai biết và không chỉ mô tả sự im lặng.")
    return messages, active_lore, entries, tokens, use_translation
