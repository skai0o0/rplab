"""Shared routing and prompt preparation for live turns, preview and replay."""

from rplab.epistemic import lore, lorebook as lore4, projection as v3_epistemic
from rplab.providers.decisions import decision_models
from rplab import schemas as rpformat
from . import group, translator, v3_pipeline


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
    if group.requests_everyone_reply(text) and channel_type != "dm_text":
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
               force=None, reason=None, new_user_turn=False, options=None, session_id="", db_path=None,
               extract_fn=None, direct_fn=None, embedder=None, camera_location=None, director_note=None):
    """Run Phase 1 and apply the pre-render state transition on user turns."""
    if state.get("simulation_enabled") is True:
        opts = options or {}
        logic_reasoning = str(opts.get("extract_reasoning") or "medium").strip().lower()
        try:
            logic_max_tokens = max(900, min(16000, int(opts.get("extract_max_tokens") or 3200)))
        except (TypeError, ValueError):
            logic_max_tokens = 3200
        if extract_fn is None and group.has_extract_auth(key, extractor):
            extract_fn = lambda sys_p, u_txt: group.extract_json(
                key, extractor, sys_p, u_txt, max_tokens=logic_max_tokens, reasoning=logic_reasoning,
            )
        if direct_fn is None and key:
            direct_fn = lambda s2_pack, s2_state, s2_hist: group.direct(
                key, director, s2_pack, s2_state, s2_hist,
                force_speaker=force if force in (s2_pack.get("characters") or {}) else None,
                force_reason=reason, turn_source=source, channel_override=channel_override, group_mode="single",
            )
        decision_fn = (
            (lambda st_p, qs: group.DecisionProvider(key, director).ask(st_p, qs))
            if key else None
        )
        return v3_pipeline.route_v3_turn(
            key, director, extractor, pack, state, history,
            source=source, channel_override=channel_override, mode=mode,
            force=force, new_user_turn=new_user_turn, options=options,
            session_id=session_id, db_path=db_path,
            extract_fn=extract_fn, direct_fn=direct_fn, decision_fn=decision_fn, embedder=embedder,
            camera_location=camera_location, director_note=director_note,
        )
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


def lore4_scene(pack, state, decision, v3_sections, viewers):
    """Ngu canh de do lorebook V4: ai co mat, dang o dau, kenh nao, nhip canh nao."""
    speaker = decision.get("speaker")
    ents = state.get("entities") or {}
    ch = state.get("active_channel") or {}
    present = set(ch.get("participants") or []) | set(rpformat.co_located_npcs(pack, state))
    if speaker in (pack.get("characters") or {}):
        present.add(speaker)
    v3 = v3_sections if isinstance(v3_sections, dict) else {}
    loc = (v3.get("speaker_location_id")
           or (ents.get(speaker) or {}).get("location_id")
           or (ents.get("user") or {}).get("location_id") or state.get("dia_diem"))
    mode = v3.get("effective_mode_key")
    if not mode:
        ch_type = ch.get("channel_type", "in_person")
        mode = "in_person" if ch_type == "in_person" or ch.get("medium") == "spoken" else "texting"
    return {
        "viewers": list(viewers or []),
        "present": present,
        "locations": lore4.location_chain(state.get("locations") or pack.get("locations") or {}, loc),
        "channel": "texting" if mode == "texting" else "in_person",
        "vibe": group.resolve_scene_vibe(state, loc)[0],
    }


def compile_turn(pack, state, history, decision, lorebooks, options, *, session_id="", embedder=None):
    """Run Phase 2 with the same lore options in live, preview and replay."""
    sim = state.get("simulation_enabled") is True
    if sim:
        speaker = decision.get("speaker")
        viewers = [speaker] if speaker in (pack.get("characters") or {}) else ["user"]
        c_pack = v3_pipeline.scoped_pack(pack, viewers)
        c_state = v3_pipeline.scoped_state_for_viewers(pack, state, viewers)
        c_history = v3_epistemic.project_history(history, viewers, perspective="witness")
        c_lorebooks = v3_pipeline.scoped_lorebooks(lorebooks, viewers)
    else:
        c_pack, c_state, c_history, c_lorebooks = pack, state, history, lorebooks

    v4_books = [b for b in (lorebooks or []) if isinstance(b, dict) and b.get("format") == lore4.FORMAT]
    c_lorebooks = [b for b in (c_lorebooks or []) if isinstance(b, dict) and b.get("format") != lore4.FORMAT]
    active_lore, entries, tokens = [], [], 0
    if c_lorebooks:
        active_lore, entries, tokens = lore.activate(
            c_lorebooks, c_history,
            scan_depth=int(options.get("lore_scan_depth", 4)),
            recursive=bool(options.get("lore_recursive", True)),
            budget=int(options.get("lore_budget", 6000)),
            whole_words=bool(options.get("lore_whole_words", True)),
        )
    v3_sections = None
    if sim:
        window_tids = {
            m.get("turn_id")
            for m in c_history[group.v3_window_start(len(c_history)):]
            if isinstance(m, dict) and m.get("turn_id") is not None
        }
        v3_sections = v3_pipeline.build_v3_context_sections(
            pack, state, history, decision,
            session_id=session_id,
            embedder=embedder,
            query_vec=decision.get("_v3_query_vec"),
            exclude_turn_ids=window_tids,
        )
        # "v2" (default): the writer prompt V2 used, plus V4 facts; "v4": the V4 prompt layout.
        v3_sections["writer_layout"] = str(options.get("writer_layout") or "v2")
        v3_sections["writer_style"] = str(options.get("writer_style") or "neutral")
    lore4_entries = []
    if v4_books:
        lore4_entries, log4, tokens4 = lore4.activate(
            v4_books, c_history, **lore4_scene(pack, state, decision, v3_sections, viewers if sim else ["user"]),
            scan_depth=int(options.get("lore4_scan_depth", lore4.DEFAULT_SCAN_DEPTH)),
            budget=int(options.get("lore4_budget", lore4.DEFAULT_BUDGET)),
            max_entries=int(options.get("lore4_max_entries", lore4.DEFAULT_MAX_ENTRIES)),
        )
        entries, tokens = entries + log4, tokens + tokens4
    messages = group.compile_context_4zones(
        c_pack, c_state, c_history, decision, active_lore=active_lore, v3_pack=v3_sections,
        lore4=lore4_entries,
    )
    use_translation = translator.is_enabled(options)
    if use_translation:
        messages = translator.apply_pivot_instruction(messages, c_pack, c_state, decision, options)
    return messages, active_lore, entries, tokens, use_translation
