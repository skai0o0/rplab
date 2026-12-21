"""Stage 1: User-scoped Logic LLM + Decision Continuity + Physical Boundary Validator."""

from __future__ import annotations

import copy
import datetime
import json
from typing import Any, Callable

from rplab.domains import location_tracker, places, pools, presence, spatial
from rplab.epistemic import continuity, scenes, segments as msg_segments
from rplab.epistemic.embeddings import HybridRetriever, OpenRouterEmbedder
from rplab.epistemic import projection as epistemic
from . import request_budget as rb
from rplab.storage import prompts
from rplab.text import names
from . import camera, director as scene_director
from rplab.world import commitments, laws

def system_prompt(*, direct: bool = False, script: bool = True) -> str:
    """The Logic system prompt, from the registry (``logic.*``): the locked frame with its rules and thinking
    steps; with ``direct`` the director section too (``script`` = a list of steps, else world events only)."""
    return prompts.compose(
        "logic.frame",
        role_extra=prompts.get_text("logic.director_role") if direct else "",
        director=scene_director.prompt_section(script=script) if direct else "",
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


KNOWN_LOCATIONS_MAX = 24
# What the director reads of the story: the last eight messages (oldest -> newest), before them every
# message no summary covers yet (up to HISTORY_MAX, cut shorter), and before that the summaries.
HISTORY_CLIP = (200, 200, 250, 250, 300, 300, 500, 700)
OLDER_CLIP = 150
HISTORY_MAX = 24
STORY_CHARS = 2_000


def _compact_history(msgs: list[dict]) -> list[dict]:
    """Keep the last messages short: Logic needs the thread, not every sentence of old replies."""
    out = []
    clips = ((OLDER_CLIP,) * max(0, len(msgs) - len(HISTORY_CLIP)) + HISTORY_CLIP[-len(msgs):]) if msgs else ()
    for m, limit in zip(msgs, clips):
        text = str(m.get("content") or "")
        if len(text) > limit:
            text = text[:limit].rstrip() + "…"
        out.append({"speaker": m.get("speaker"), "content": text})
    return out


def _history_window(state: dict, seen: list[dict]) -> list[dict]:
    """The messages Logic reads word for word: the last eight, and before them every message that no
    summary covers yet, so nothing falls between ``story_so_far`` and the conversation."""
    upto = int(state.get("summarized_upto") or 0)
    start = max(0, len(seen) - len(HISTORY_CLIP))
    while start > 0 and len(seen) - start < HISTORY_MAX:
        tid = seen[start - 1].get("turn_id")
        if isinstance(tid, int) and tid <= upto:
            break
        start -= 1
    return seen[start:]


REACTION_LABELS = {1: "rất không hài lòng", 2: "không hài lòng", 3: "bình thường", 4: "hài lòng", 5: "rất hài lòng"}


def player_feedback(pack: dict, history: list[dict], *, window: int = 12) -> list[dict]:
    """The player's 1-5 ratings on recent character messages (oldest first), for Logic and the writer."""
    chars = pack.get("characters") or {}
    out = []
    for m in (history or [])[-window:]:
        level = m.get("reaction")
        if m.get("speaker") in chars and level in REACTION_LABELS:
            text = " ".join(str(m.get("content") or "").split())
            out.append({
                "speaker": m["speaker"],
                "level": level,
                "label": REACTION_LABELS[level],
                "excerpt": text[:160] + ("…" if len(text) > 160 else ""),
            })
    return out


def _reply_to(pack: dict, rt: dict | None) -> dict | None:
    if isinstance(rt, dict) and rt.get("speaker") in (pack.get("characters") or {}):
        return {"speaker": rt["speaker"], "excerpt": rt.get("excerpt") or ""}
    return None


def _known_locations(pack: dict, state: dict, locations: dict[str, dict], user_text: str) -> dict[str, dict]:
    """The map as the player would describe it from where they stand: nearest first, with owners and floors.

    Big maps are cut to ``KNOWN_LOCATIONS_MAX``; places with somebody in them, the camera's and the one the message
    names stay whatever their distance."""
    entities = state.get("entities") or {}
    here = (entities.get("user") or {}).get("location_id")
    minutes, beside = spatial.travel_times(locations, here), spatial.neighbours(locations, here)
    keep = {here, camera.current(state), *((entities.get(c) or {}).get("location_id") for c in pack.get("characters") or {})}
    keep.add(places.resolve_location_mention(locations, names.strip_quotes(user_text), pack=pack, here=here))
    nearest = sorted(locations, key=lambda lid: minutes.get(lid, 10**6))
    room = KNOWN_LOCATIONS_MAX - len([lid for lid in nearest if lid in keep])
    far = [lid for lid in nearest if lid not in keep][max(0, room):]
    out: dict[str, dict] = {}
    for lid in nearest:
        if lid in far:
            continue
        node = locations[lid]
        own, floor = places.owners(pack, node), places.level(locations, lid)
        out[lid] = {
            "name": node["name"],
            **({"aliases": node["aliases"]} if node.get("aliases") else {}),
            **({"owners": own} if own else {}),
            **({"floor": "sân thượng" if floor == places.ROOF_LEVEL else floor} if floor is not None else {}),
            **({"inside": node["parent"]} if node["parent"] else {}),
            **({"min": minutes[lid]} if lid in minutes else {}),
            **({"next_door": True} if lid in beside else {}),
        }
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
    reply_to: dict | None = None,
    world_first: bool = False,
) -> dict[str, Any]:
    """Build compact User-scoped payload (0% hidden NPC secrets)."""
    frame = continuity.get_active_frame(pack, state)
    locations = spatial.normalize_locations(pack, state)
    user_ent = (state.get("entities") or {}).get("user") or {}
    user_loc = user_ent.get("location_id")
    present = presence.co_located_npcs(pack, state, user_loc)
    chars = pack.get("characters") or {}
    world_order = laws.summary_for_logic(pack, state)
    world_laws = laws.get_world_laws(pack)
    has_roles = bool(world_laws["roles"]) or any(laws.actor_roles(pack, state, eid) for eid in ["user", *chars])
    user_roles = laws.actor_roles(pack, state, "user") if has_roles else []

    def _npc_row(cid: str, *, include_loc: bool = False) -> dict[str, Any]:
        row: dict[str, Any] = {
            "id": cid,
            "name": ((chars.get(cid) or {}).get("meta") or {}).get("name", cid),
        }
        if include_loc:
            row["location_id"] = ((state.get("entities") or {}).get(cid) or {}).get("location_id")
        if has_roles and (r := laws.actor_roles(pack, state, cid)):
            row["roles"] = r
        return row

    def _is_departed(cid: str) -> bool:
        ent = ((state.get("entities") or {}).get(cid) or {})
        return ent.get("status") == "departed" or ent.get("presence_mode") == "departed"

    shown = _history_window(state, epistemic.project_history(history, ["user"], perspective="user"))
    arcs, caps = scenes.old_story(state, shown[0].get("turn_id") if shown else None, budget=STORY_CHARS, viewer="user")

    return {
        "user_name": str((pack.get("user") or {}).get("name") or "Người chơi"),
        **({"user_roles": user_roles} if user_roles else {}),
        "user_location": user_loc,
        "user_sub_zone": user_ent.get("sub_zone", "main_area"),
        "camera_location": camera.current(state) or user_loc,
        "clock": state.get("clock") or {},
        "active_frame": frame,
        "present_npcs": [_npc_row(cid) for cid in present if not _is_departed(cid)],
        "absent_npcs": [_npc_row(cid, include_loc=True) for cid in chars if cid not in present and not _is_departed(cid)],
        "known_locations": _known_locations(pack, state, locations, user_text),
        **({"world_order": world_order} if world_order else {}),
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
        "player_feedback": [] if world_first else player_feedback(pack, history),
        **({"user_reply_to": reply} if (reply := _reply_to(pack, reply_to)) else {}),
        **({"story_so_far": [*arcs, *caps]} if arcs or caps else {}),
        "recent_user_history": _compact_history(shown),
        "open_commitments": commitments.logic_payload(state, history, present_ids=present),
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


def _ids(value: Any) -> list[str]:
    return [v for v in value if isinstance(v, str)] if isinstance(value, list) else []


def _is_room_event(ev: dict) -> bool:
    """Said or done face to face (not a text, a call or a thought), so it happens at a place."""
    state_id = ev.get("delivery_state")
    return state_id != "inner_thought" and (pools.INTERACTION_STATE_POOL.get(state_id) or {}).get("channel") == "in_person"


def _play_events_at(pack: dict, result: dict, location_id: str, *, asked: list[str], with_player: set[str],
                    by_wording: bool = False) -> None:
    """Cut scene: the message's room events happen at ``location_id``, among the people who are there.

    When the wording itself set the scene there (``by_wording``) but Logic filed the whole message as a text or a
    thought of the player, it is still that scene.

    The player's own frame is left as a plain room: nobody is whispering to them while the story
    looks elsewhere."""
    st = result["state"]
    there = presence.co_located_npcs(pack, st, location_id)
    result["events"] = camera.split_events(pack, st, result["events"], with_player=with_player)
    last = result["events"][-1]
    last_state = last.get("delivery_state")
    moved: list[dict] = []
    misfiled = by_wording and not any(_is_room_event(ev) for ev in result["events"])
    for ev in result["events"]:
        if ev.pop("at_player", False) or not (_is_room_event(ev) or misfiled):
            continue
        text = str(ev.get("text") or "")
        # A whisper between two people there is heard by those two, anything else by everyone there.
        named = names.find_names(pack, text, there) if ev.get("delivery_state") != "public_room" else []
        hearing = named if len(named) >= 2 else there
        targets = continuity.resolve_vocative_addressees(pack, text, hearing) or [t for t in asked if t in hearing]
        ev.pop("target_id", None)
        ev.update(
            delivery_state="public_room", location_id=location_id, sub_zone="main_area", target_ids=targets,
            witnesses=["user", *hearing], observers=[c for c in there if c not in hearing],
        )
        moved.append(ev)
    for claim in result.get("claims") or []:
        ev = next((e for e in moved if claim.get("evidence_quote") and claim["evidence_quote"] in e["text"]), None)
        if ev:
            claim["witnesses"] = list(ev["witnesses"])
    if not any(ev is last for ev in moved):
        return
    if last_state != "public_room":
        user_loc = ((st.get("entities") or {}).get("user") or {}).get("location_id")
        room = ["user", *presence.co_located_npcs(pack, st, user_loc)]
        st["interaction_frame"] = {
            "state_id": "public_room", "participants": room, "sub_zone": "main_area", "location_id": user_loc,
            "channel_type": "in_person", "barrier_id": None, "sticky": False,
        }
        st["active_channel"] = {"channel_type": "in_person", "medium": "spoken", "participants": list(room)}
    result["active_frame"] = {
        "state_id": "public_room", "participants": list(last["witnesses"]), "sub_zone": "main_area",
        "location_id": location_id, "channel_type": "in_person", "barrier_id": None, "sticky": False,
    }
    result["vocatives"] = list(last["target_ids"])
    result["participant_roles"] = []


def _refresh_reception(pack: dict, result: dict, user_text: str, user_loc: str | None, *, cut_to: str | None) -> None:
    """Someone moved: work out again who hears the room events that stay with the player."""
    present = presence.co_located_npcs(pack, result["state"], user_loc)
    for ev in result["events"]:
        if ev.get("delivery_state") != "public_room" or (cut_to and ev.get("location_id") == cut_to):
            continue
        called = continuity.resolve_vocative_addressees(pack, str(ev.get("text") or user_text), present)
        ev["location_id"] = user_loc
        ev["witnesses"], ev["observers"], _ = continuity.compute_reception(
            pack, result["state"], "public_room", "user", called,
        )
        if called:
            ev["target_ids"] = called
        if ev is result["events"][-1]:
            result["vocatives"] = called
            result["participant_roles"] = []


def retrieve_candidates(pack: dict, st: dict, user_text: str, embedder=None, query_vec=None) -> tuple[list, list, list]:
    """State Pool RAG for Logic: the only states, durations and triggers it may pick from."""
    active_frame = continuity.get_active_frame(pack, st)
    cue_states, _ = continuity.detect_explicit_state_cues(pack, user_text)
    cand_states = HybridRetriever.retrieve_states(
        user_text, active_frame["state_id"], active_frame["channel_type"], top_k=5, embedder=embedder, query_vec=query_vec,
        pin_state_ids=cue_states,
    )
    cand_durations = HybridRetriever.retrieve_durations(
        user_text, top_k=4, embedder=embedder, query_vec=query_vec,
    )
    # A short message naming two present people ("Ánh với Ngân thấy sao?") is too close to an open question
    # for embeddings to tell apart, so the multi-address pattern is pinned whenever 2+ present NPCs are named.
    named_present = names.find_names(pack, user_text, presence.co_located_npcs(pack, st))
    cand_triggers = HybridRetriever.retrieve_responder_triggers(
        user_text, active_frame["state_id"], top_k=4, embedder=embedder, query_vec=query_vec,
        pin_trigger_ids=["direct_address_multi"] if len(named_present) >= 2 else None,
    )
    return cand_states, cand_durations, cand_triggers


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
    reply_to: dict | None = None,
    direct: bool = False,
    script: bool = True,
    world_first: bool = False,
    hooks: list[dict] | None = None,
) -> dict[str, Any]:
    """Run Stage 1 (User-scoped State Pool RAG + Logic/Decision + Physical Validator).

    ``direct=True`` makes the same Logic call act as the scene director too (``director.py``):
    the prompt gains the ``direction`` field and the payload the cast's places, mood, bonds and plans.
    ``script=False`` asks only for world changes, not the script of beats.
    """
    st = presence.ensure_v3_state(pack, state)

    if query_vec is None and embedder is not None:
        query_vec = HybridRetriever.embed_query(user_text, embedder)

    cand_states, cand_durations, cand_triggers = retrieve_candidates(pack, st, user_text, embedder, query_vec)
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
            reply_to=reply_to,
            world_first=world_first,
        )
        if direct:
            idle_hint = not names.QUOTED_RE.search(user_text)
            payload.update(scene_director.payload_extras(
                pack, st, script=script, scene_loc=camera.current(st), hooks=hooks, scene_idle=idle_hint,
            ))
        system = system_prompt(direct=direct, script=script)
        try:
            with rb.role("logic"):
                raw_obj, cost = extract_fn(system, json.dumps(payload, ensure_ascii=False))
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
            from_logic=source == "logic_llm",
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
    law_blocks: list[dict[str, Any]] = []
    law_violations: list[dict[str, Any]] = []
    checked_moves: list[dict] = []
    for mv in raw_moves:
        aid = mv.get("actor_id")
        trans = mv.get("transition")
        to_loc = mv.get("to_location_id")
        if aid and to_loc and trans in ("arrive_known", "depart_in_transit", "at_door"):
            res_law = laws.check_location_access(pack, result["state"], aid, to_loc)
            if res_law["blocked_by"]:
                rule = res_law["blocked_by"]
                law_blocks.append({
                    "actor_id": aid,
                    "kind": "location",
                    "target": to_loc,
                    "rule_id": rule["id"],
                    "label": rule["label"],
                })
                continue
            for rule in res_law["violations"]:
                w_here = presence.present_entities_at(pack, result["state"], to_loc)
                v_rec = laws.record_violation(
                    result["state"],
                    actor_id=aid,
                    rule=rule,
                    kind=rule["kind"],
                    location_id=to_loc,
                    clock=result["state"].get("clock"),
                    witnesses=[aid, *w_here],
                    detail=f"{aid} đi tới {to_loc}",
                )
                law_violations.append(v_rec)
        checked_moves.append(mv)
    raw_moves = checked_moves

    if camera.ordered_cut(pack, result["state"], user_text):
        # "Cắt cảnh sang căn tin" moves the camera: the player stays where they are.
        raw_moves = [mv for mv in raw_moves if mv.get("actor_id") != "user"]

    user_loc_before = ((result["state"].get("entities") or {}).get("user") or {}).get("location_id")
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

    # Where this message's scene is (around the player, or a cut), then who takes it in there.
    u_loc_now = (result["state"].get("entities") or {}).get("user", {}).get("location_id")
    scene = camera.decide(
        pack, result["state"], user_text,
        explicit=camera_location.strip() if isinstance(camera_location, str) else None,
        logic=(proposal or {}).get("camera") if source == "logic_llm" else None,
        user_from=user_loc_before if moved_to else None,
        with_player=with_user_before,
        in_room=any(_is_room_event(ev) for ev in result["events"]),
    )
    cut_to = scene["location_id"] if scene["cut"] else None
    if cut_to:
        _play_events_at(
            pack, result, cut_to, asked=_ids((proposal or {}).get("target_ids")), with_player=with_user_before,
            by_wording=scene["by"] == "narration",
        )
    if applied_moves or arrived:
        _refresh_reception(pack, result, user_text, u_loc_now, cut_to=cut_to)

    for ev in result["events"]:
        ev["clock"] = copy.deepcopy(result["state"]["clock"])
        if ev.get("delivery_state") == "inner_thought":
            continue
        ev_actor = ev.get("actor_id") or "user"
        ev_loc = ev.get("location_id") or u_loc_now
        res_ch = laws.check_channel_access(
            pack, result["state"], ev_actor, ev.get("delivery_state"), ev_loc, clock=result["state"].get("clock"),
        )
        if res_ch["blocked_by"]:
            rule = res_ch["blocked_by"]
            law_blocks.append({
                "actor_id": ev_actor,
                "kind": "channel",
                "target": ev.get("delivery_state"),
                "rule_id": rule["id"],
                "label": rule["label"],
            })
        for rule in res_ch["violations"]:
            v_rec = laws.record_violation(
                result["state"],
                actor_id=ev_actor,
                rule=rule,
                kind=rule["kind"],
                location_id=ev_loc,
                clock=result["state"].get("clock"),
                witnesses=list(ev.get("witnesses") or [ev_actor]),
                detail=f"dùng kênh {ev.get('delivery_state')}",
            )
            law_violations.append(v_rec)

    # Ground optional natural plans into agenda
    plans: list[dict] = []
    raw_plans = proposal.get("plans") if isinstance(proposal, dict) else None
    for pl in (raw_plans if isinstance(raw_plans, list) else []):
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
        raw_place = pl.get("place_id")
        place_id = raw_place if isinstance(raw_place, str) and raw_place in (result["state"].get("locations") or {}) else None
        raw_with = pl.get("with_actors")
        plans.append({
            "text": text[:240],
            "place_id": place_id,
            "with_actors": [a for a in (raw_with if isinstance(raw_with, list) else []) if isinstance(a, str) and a in (pack.get("characters") or {})],
            "due_clock": due_clock,
            "evidence_quote": quote,
            "status": "planned",
            "witnesses": list(parent_ev["witnesses"]),
        })

    roles_now = result.get("participant_roles") or []
    has_direct = any(isinstance(r, dict) and r.get("role") == "direct_addressee" for r in roles_now)
    user_moved = any(m.get("actor_id") == "user" for m in applied_moves)
    result["scene_idle"] = bool(not has_direct and not names.QUOTED_RE.search(user_text) and not user_moved)
    result["plans"] = plans
    result["moved_to"] = moved_to
    result["scene_location_id"] = scene["location_id"]
    result["camera"] = scene
    result["entity_moves"] = applied_moves
    result["move_events"] = move_events
    result["law_blocks"] = law_blocks
    result["law_violations"] = law_violations
    if loc_sensor_meta is not None:
        result["location_sensor"] = loc_sensor_meta
    result["stage1_source"] = source
    result["logic_error"] = logic_error
    result["next_questions_raw"] = (proposal or {}).get("next_questions") if source == "logic_llm" else None
    result["direction_raw"] = (proposal or {}).get("direction") if source == "logic_llm" and direct else None
    result["commitments_raw"] = (proposal or {}).get("commitments") if source == "logic_llm" else None
    result["logic_retry"] = (proposal or {}).get("_logic_retry") if source == "logic_llm" else None
    result["logic_cost"] = round(stage1_cost, 7)
    result["candidate_states"] = [s["id"] for s in cand_states]
    result["candidate_durations"] = [d["id"] for d in cand_durations]
    result["candidate_triggers"] = [t["id"] for t in cand_triggers]
    result["continuity_questions"] = questions
    result["query_vec"] = query_vec
    return result
