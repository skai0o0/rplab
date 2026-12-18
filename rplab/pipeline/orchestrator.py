"""Phase 1 routing and Phase 2 prompt building for a turn."""

from rplab.epistemic import lorebook as lore4, projection as v3_epistemic
from rplab import schemas as rpformat
from . import group, v3_pipeline


def route_turn(key, director, extractor, pack, state, history, *, source, channel_override,
               force=None, reason=None, new_user_turn=False, options=None, session_id="", db_path=None,
               extract_fn=None, direct_fn=None, embedder=None, camera_location=None, director_note=None):
    """Run Phase 1: Logic, the reply plan and the state transition before the Writer."""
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
            force_reason=reason, turn_source=source, channel_override=channel_override,
        )
    decision_fn = (
        (lambda st_p, qs: group.DecisionProvider(key, director).ask(st_p, qs))
        if key else None
    )
    return v3_pipeline.route_v3_turn(
        key, director, extractor, pack, state, history,
        source=source, channel_override=channel_override,
        force=force, new_user_turn=new_user_turn, options=options,
        session_id=session_id, db_path=db_path,
        extract_fn=extract_fn, direct_fn=direct_fn, decision_fn=decision_fn, embedder=embedder,
        camera_location=camera_location, director_note=director_note,
    )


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
           or (ents.get("user") or {}).get("location_id"))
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
    """Run Phase 2: the Writer prompt as the speaker sees the world, plus the lorebook entries it pulled in.

    Returns (messages, lore log, lore tokens).
    """
    speaker = decision.get("speaker")
    viewers = [speaker] if speaker in (pack.get("characters") or {}) else ["user"]
    c_pack = v3_pipeline.scoped_pack(pack, viewers)
    c_state = v3_pipeline.scoped_state_for_viewers(pack, state, viewers)
    c_history = v3_epistemic.project_history(history, viewers, perspective="witness")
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
    opts = options or {}
    v3_sections["writer_style"] = str(opts.get("writer_style") or "neutral")
    v3_sections["world_first_mode"] = bool(opts.get("world_first_mode", False))
    books = [b for b in (lorebooks or []) if isinstance(b, dict) and b.get("format") == lore4.FORMAT]
    lore4_entries, entries, tokens = [], [], 0
    if books:
        lore4_entries, entries, tokens = lore4.activate(
            books, c_history, **lore4_scene(pack, state, decision, v3_sections, viewers),
            scan_depth=int(options.get("lore4_scan_depth", lore4.DEFAULT_SCAN_DEPTH)),
            budget=int(options.get("lore4_budget", lore4.DEFAULT_BUDGET)),
            max_entries=int(options.get("lore4_max_entries", lore4.DEFAULT_MAX_ENTRIES)),
        )
    messages = group.compile_context_4zones(
        c_pack, c_state, c_history, decision, v3_pack=v3_sections, lore4=lore4_entries,
    )
    return messages, entries, tokens
