"""Shared routing and prompt preparation for live turns, preview and replay."""

import os
import sys

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

import group
import lore
import rpformat
import translator
from sim_v3 import epistemic as v3_epistemic, pipeline as v3_pipeline


def decision_models(options):
    director = (options.get("director_model") or "").strip() or "microsoft/microsoft-decision-1"
    ex_prov = (options.get("extract_provider") or "openrouter").strip().lower()
    ex_model = (options.get("extract_model") or "").strip()
    if ex_prov == "openrouter":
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
               force=None, reason=None, new_user_turn=False, options=None, session_id="", db_path=None,
               extract_fn=None, direct_fn=None, embedder=None):
    """Run Phase 1 and apply the pre-render state transition on user turns."""
    if state.get("simulation_enabled") is True:
        opts = options or {}
        logic_reasoning = str(opts.get("extract_reasoning") or "medium").strip().lower()
        try:
            logic_max_tokens = max(900, min(16000, int(opts.get("extract_max_tokens") or 3200)))
        except (TypeError, ValueError):
            logic_max_tokens = 3200
        if extract_fn is None and group._has_extract_auth(key, extractor):
            extract_fn = lambda sys_p, u_txt: group.extract_json(
                key, extractor, sys_p, u_txt, max_tokens=logic_max_tokens, reasoning=logic_reasoning,
            )
        if direct_fn is None and key:
            direct_fn = lambda s2_pack, s2_state, s2_hist: group.direct(
                key, director, s2_pack, s2_state, s2_hist,
                force_speaker=force if force in (s2_pack.get("characters") or {}) else None,
                force_reason=reason, turn_source=source, channel_override=channel_override, group_mode="single",
            )
        return v3_pipeline.route_v3_turn(
            key, director, extractor, pack, state, history,
            source=source, channel_override=channel_override, mode=mode,
            force=force, new_user_turn=new_user_turn, options=options,
            session_id=session_id, db_path=db_path,
            extract_fn=extract_fn, direct_fn=direct_fn, embedder=embedder,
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

    active_lore, entries, tokens = [], [], 0
    if c_lorebooks:
        active_lore, entries, tokens = lore.activate(
            c_lorebooks, c_history,
            scan_depth=int(options.get("lore_scan_depth", 4)),
            recursive=bool(options.get("lore_recursive", True)),
            budget=int(options.get("lore_budget", 6000)),
            whole_words=bool(options.get("lore_whole_words", True)),
        )
    messages = group.compile_context_4zones(c_pack, c_state, c_history, decision, active_lore=active_lore)
    use_translation = translator.is_enabled(options)
    if use_translation:
        messages = translator.apply_pivot_instruction(messages, c_pack, c_state, decision, options)
    if sim and messages:
        micro = v3_pipeline.build_micro_context_pack(
            pack, state, history, decision,
            session_id=session_id,
            embedder=embedder,
            query_vec=decision.get("_v3_query_vec"),
        )
        messages[-1]["content"] = (messages[-1].get("content") or "") + "\n\n" + micro
    return messages, active_lore, entries, tokens, use_translation
