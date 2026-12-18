"""Dynamic NPC adaptation and live session hot-swap (add/depart/purge)."""

from __future__ import annotations

import copy
import json
from typing import Any, Callable

from rplab.domains import living_world, presence, pronouns
from rplab.schemas import cards, world as world_schema
from rplab.world import laws

ADAPT_SYSTEM_PROMPT = (
    "Bạn giúp một nhân vật mới thích nghi vào thế giới nhập vai đang chạy đúng theo luật và trật tự của thế giới đó.\n"
    "Chỉ trả về đúng 1 JSON object:\n"
    "{\n"
    '  "social_role": "id vai trong world_laws.roles (hoặc chuỗi rỗng nếu không có)",\n'
    '  "role_in_world": "vai trò ngắn gọn trong thế giới mới (<= 140 ký tự)",\n'
    '  "start_location": "id địa điểm hợp lệ từ locations (không bị luật chặn)",\n'
    '  "schedule_hint": {"morning":"loc_id","afternoon":"loc_id","evening":"loc_id","night":"loc_id"},\n'
    '  "goal": "mục tiêu ngắn hạn hợp bối cảnh (<= 25 từ)",\n'
    '  "adaptation_note": "1-2 câu ngắn giải thích tính cách gốc vận hành ra sao dưới luật thế giới này",\n'
    '  "entry_event": "1 câu sự kiện xuất hiện tại start_location (ngôi thứ ba)",\n'
    '  "edges": {\n'
    '    "to_cast": {"<id>": {"tag": "nhận xét ngắn", "level": 50, "trust": 50, "friction": 0, "default": {"self": "...", "call": "..."}}},\n'
    '    "from_cast": {"<id>": {"tag": "nhận xét ngắn", "level": 50, "trust": 50, "friction": 0, "default": {"self": "...", "call": "..."}}}\n'
    "  }\n"
    "}\n"
    "Chỉ dùng loc_id có trong locations và vai có trong roles. Không bịa nhân vật hay địa điểm lạ."
)


def _unique_char_id(pack: dict, raw_id: str) -> str:
    taken = set((pack.get("characters") or {}).keys()) | {
        c.get("char_id") for c in (pack.get("cast") or []) if isinstance(c, dict) and c.get("char_id")
    }
    base = cards.slug(raw_id or "nv")
    cid = base
    n = 2
    while cid in taken:
        cid = f"{base}_{n}"
        n += 1
    return cid


def _allowed_locations(pack: dict, state: dict, cid: str, roles: list[str]) -> list[str]:
    locs = state.get("locations") or pack.get("locations") or {}
    if not locs:
        return []
    tmp_pack = copy.deepcopy(pack)
    tmp_pack.setdefault("cast", []).append({"char_id": cid, "social_role": roles})
    tmp_state = copy.deepcopy(state)
    tmp_state.setdefault("entities", {})[cid] = {"social_roles": list(roles)}
    return [
        lid for lid in locs
        if not laws.check_location_access(tmp_pack, tmp_state, cid, lid)["blocked_by"]
    ]


def _clamp_score(val: Any, default: int) -> int:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return default
    return max(0, min(100, int(round(val))))


def _norm_edge_patch(raw_edge: Any, fallback_edge: dict) -> dict:
    edge = copy.deepcopy(fallback_edge)
    if not isinstance(raw_edge, dict):
        return edge
    if str(raw_edge.get("tag") or "").strip():
        edge["tag"] = str(raw_edge["tag"]).strip()[:100]
    for ax, dflt in (("level", 50), ("trust", 50), ("friction", 0)):
        if ax in raw_edge:
            edge[ax] = _clamp_score(raw_edge.get(ax), int(edge.get(ax, dflt)))
    dflt_p = raw_edge.get("default")
    if isinstance(dflt_p, dict):
        self_p = str(dflt_p.get("self") or "").strip()
        call_p = str(dflt_p.get("call") or "").strip()
        if self_p and call_p:
            edge.setdefault("default", {})
            edge["default"]["self"] = self_p[:24]
            edge["default"]["call"] = call_p[:32]
            edge["is_fallback"] = False
    return edge


def deterministic_adapt(
    pack: dict,
    state: dict,
    char_card: dict,
    *,
    preferred_location: str | None = None,
    preferred_role: str | None = None,
) -> dict[str, Any]:
    """Build a valid, rule-compliant adaptation plan with zero LLM calls."""
    v2 = cards.upgrade_char_v1_to_v2(char_card)
    cid = _unique_char_id(pack, v2["id"])
    cname = v2["meta"]["name"]

    wl = laws.get_world_laws(pack)
    roles_map = wl.get("roles") or {}
    pref_roles = laws.norm_role_list(preferred_role)
    chosen_role = ""
    if pref_roles:
        if not roles_map or pref_roles[0] in roles_map:
            chosen_role = pref_roles[0]
    if not chosen_role and roles_map:
        sorted_roles = sorted(roles_map.items(), key=lambda kv: (int((kv[1] or {}).get("authority") or 0), kv[0]))
        chosen_role = sorted_roles[0][0]
    role_list = [chosen_role] if chosen_role else []

    locs = state.get("locations") or pack.get("locations") or {}
    allowed = _allowed_locations(pack, state, cid, role_list)
    user_loc = ((state.get("entities") or {}).get("user") or {}).get("location_id")
    if preferred_location and preferred_location in locs and (not allowed or preferred_location in allowed):
        start_loc = preferred_location
    elif user_loc and user_loc in allowed:
        start_loc = user_loc
    elif allowed:
        start_loc = allowed[0]
    else:
        start_loc = user_loc or next(iter(locs), "")

    sched_pool = allowed or ([start_loc] if start_loc else [])
    schedule_hint: dict[str, str] = {}
    if sched_pool:
        for idx, slot in enumerate(living_world.SCHEDULE_SLOTS):
            schedule_hint[slot] = sched_pool[idx % len(sched_pool)]

    one_liner = str((v2.get("core") or {}).get("one_liner") or cname).strip()[:140]
    values = str((v2.get("core") or {}).get("values") or "").strip()
    role_lbl = (roles_map.get(chosen_role) or {}).get("label") or chosen_role
    role_in_world = f"{role_lbl}: {one_liner}"[:140] if role_lbl else one_liner
    goal = " ".join(values.split()[:22]) if values else f"Hòa nhập và giữ vai trò {role_lbl or 'của mình'} trong thế giới mới"

    world_rules = ((pack.get("rules") or {}).get("world_rules") or [])
    note_bits = []
    if role_lbl:
        note_bits.append(f"Giữ vị trí {role_lbl} trong trật tự thế giới")
    if world_rules:
        note_bits.append(f"tuân thủ luật: {str(world_rules[0])[:100]}")
    adaptation_note = "; ".join(note_bits)

    loc_name = str((locs.get(start_loc) or {}).get("name") or start_loc or "nơi này")
    entry_event = f"{cname} vừa xuất hiện tại {loc_name}."

    # Precompute pronoun-safe fallback edges to/from active cast + user
    tmp_pack = copy.deepcopy(pack)
    tmp_pack.setdefault("characters", {})[cid] = v2
    active_ids = ["user"] + [
        c["char_id"] for c in (pack.get("cast") or [])
        if isinstance(c, dict) and c.get("char_id") and ((state.get("entities") or {}).get(c["char_id"]) or {}).get("status") != "departed"
    ]
    to_cast = {}
    from_cast = {}
    for other in active_ids:
        to_cast[other] = pronouns._resolve_sparse_edge(tmp_pack, {}, cid, other)
        from_cast[other] = pronouns._resolve_sparse_edge(tmp_pack, {}, other, cid)

    return {
        "char_id": cid,
        "social_role": chosen_role,
        "role_in_world": role_in_world,
        "start_location": start_loc,
        "schedule_hint": schedule_hint,
        "goal": goal,
        "adaptation_note": adaptation_note,
        "entry_event": entry_event,
        "edges": {"to_cast": to_cast, "from_cast": from_cast},
    }


def adapt_npc_to_world(
    pack: dict,
    state: dict,
    char_card: dict,
    extract_fn: Callable[[str, str], tuple[Any, float]] | None = None,
    *,
    preferred_location: str | None = None,
    preferred_role: str | None = None,
    user_hint: str = "",
) -> tuple[dict[str, Any], float]:
    """Adapt ``char_card`` to fit ``pack`` and ``state``; validates every LLM suggestion."""
    base = deterministic_adapt(
        pack, state, char_card,
        preferred_location=preferred_location, preferred_role=preferred_role,
    )
    if extract_fn is None:
        return base, 0.0

    v2 = cards.upgrade_char_v1_to_v2(char_card)
    locs = state.get("locations") or pack.get("locations") or {}
    wl = laws.get_world_laws(pack)
    active_cast = [
        {
            "id": c["char_id"],
            "name": (((pack.get("characters") or {}).get(c["char_id"]) or {}).get("meta") or {}).get("name", c["char_id"]),
            "role_in_world": c.get("role_in_world", ""),
            "social_role": c.get("social_role", ""),
        }
        for c in (pack.get("cast") or [])
        if isinstance(c, dict) and c.get("char_id")
        and ((state.get("entities") or {}).get(c["char_id"]) or {}).get("status") != "departed"
    ]
    payload = {
        "character": {
            "name": v2["meta"]["name"],
            "age": v2["meta"].get("age"),
            "gender": v2["meta"].get("gender"),
            "one_liner": (v2.get("core") or {}).get("one_liner"),
            "personality": (v2.get("core") or {}).get("personality"),
            "values": (v2.get("core") or {}).get("values"),
            "tone": (v2.get("voice") or {}).get("tone"),
        },
        "world": {
            "name": (pack.get("meta") or {}).get("name"),
            "genre": (pack.get("meta") or {}).get("genre"),
            "world_order": laws.summary_for_logic(pack, state),
            "roles": wl.get("roles") or {},
            "locations": {lid: (node or {}).get("name", lid) for lid, node in locs.items()},
            "user": {"name": (pack.get("user") or {}).get("name"), "social_role": (pack.get("user") or {}).get("social_role", "")},
            "active_cast": active_cast,
        },
        "preferences": {
            "preferred_location": preferred_location,
            "preferred_role": preferred_role,
            "hint": user_hint[:240],
        },
    }
    try:
        raw, cost = extract_fn(ADAPT_SYSTEM_PROMPT, json.dumps(payload, ensure_ascii=False))
    except Exception:
        return base, 0.0
    cost = float(cost or 0.0)
    if not isinstance(raw, dict):
        return base, cost

    out = copy.deepcopy(base)
    roles_map = wl.get("roles") or {}
    cand_role = laws.norm_role_list(raw.get("social_role"))
    if cand_role and (not roles_map or cand_role[0] in roles_map) and not preferred_role:
        out["social_role"] = cand_role[0]

    role_list = [out["social_role"]] if out["social_role"] else []
    allowed = set(_allowed_locations(pack, state, out["char_id"], role_list))
    cand_loc = raw.get("start_location")
    if isinstance(cand_loc, str) and cand_loc in locs and (not allowed or cand_loc in allowed) and not preferred_location:
        out["start_location"] = cand_loc

    if isinstance(raw.get("schedule_hint"), dict):
        for slot, lid in raw["schedule_hint"].items():
            if slot in living_world.SCHEDULE_SLOTS and isinstance(lid, str) and lid in locs and (not allowed or lid in allowed):
                out["schedule_hint"][slot] = lid

    for key, limit in (("role_in_world", 140), ("goal", 160), ("adaptation_note", 240), ("entry_event", 220)):
        val = " ".join(str(raw.get(key) or "").split()).strip()
        if val:
            out[key] = val[:limit]

    raw_edges = raw.get("edges") if isinstance(raw.get("edges"), dict) else {}
    for bucket in ("to_cast", "from_cast"):
        src_map = raw_edges.get(bucket) if isinstance(raw_edges.get(bucket), dict) else {}
        for other, fb in out["edges"][bucket].items():
            if other in src_map:
                out["edges"][bucket][other] = _norm_edge_patch(src_map[other], fb)
    return out, cost


def apply_add_npc(
    pack: dict,
    state: dict,
    char_card: dict,
    adaptation: dict | None = None,
    *,
    turn_id: int = 0,
) -> tuple[dict, dict, dict]:
    """Insert a new adapted NPC into a live session's pack and state."""
    new_pack = copy.deepcopy(pack)
    new_state = copy.deepcopy(state)
    v2 = cards.upgrade_char_v1_to_v2(char_card)
    adapt = copy.deepcopy(adaptation) if isinstance(adaptation, dict) else deterministic_adapt(new_pack, new_state, v2)

    taken = set((new_pack.get("characters") or {}).keys()) | {
        c.get("char_id") for c in (new_pack.get("cast") or []) if isinstance(c, dict) and c.get("char_id")
    }
    req_id = str(adapt.get("char_id") or v2["id"] or "nv")
    cid = req_id if req_id not in taken else _unique_char_id(new_pack, req_id)
    v2["id"] = cid
    new_pack.setdefault("characters", {})[cid] = v2

    locs = new_state.get("locations") or new_pack.get("locations") or {}
    start_loc = adapt.get("start_location")
    if not isinstance(start_loc, str) or start_loc not in locs:
        start_loc = ((new_state.get("entities") or {}).get("user") or {}).get("location_id") or next(iter(locs), "")

    role_list = laws.norm_role_list(adapt.get("social_role"))
    sched = {
        slot: lid for slot, lid in (adapt.get("schedule_hint") or {}).items()
        if slot in living_world.SCHEDULE_SLOTS and isinstance(lid, str) and lid in locs
    }
    cast_entry: dict[str, Any] = {
        "char_id": cid,
        "role_in_world": str(adapt.get("role_in_world") or v2["core"]["one_liner"])[:140],
        "start_location": start_loc,
        "start_outfit": "default",
        "goal": str(adapt.get("goal") or "")[:160],
        "secrets": [],
        **({"social_role": role_list[0]} if role_list else {}),
        **({"schedule_hint": sched} if sched else {}),
        **({"adaptation_note": str(adapt.get("adaptation_note") or "")[:240]} if adapt.get("adaptation_note") else {}),
    }
    new_pack.setdefault("cast", []).append(cast_entry)

    # Merge adapted edges into pack and state
    pack_edges = new_pack.setdefault("relationships", {}).setdefault("edges", {})
    state_edges = new_state.setdefault("relationships", {}).setdefault("edges", {})
    adapt_edges = adapt.get("edges") if isinstance(adapt.get("edges"), dict) else {}
    for target, edge in (adapt_edges.get("to_cast") or {}).items():
        if isinstance(edge, dict) and (target == "user" or target in new_pack["characters"]):
            pack_edges.setdefault(cid, {})[target] = copy.deepcopy(edge)
            state_edges.setdefault(cid, {})[target] = copy.deepcopy(edge)
    for src, edge in (adapt_edges.get("from_cast") or {}).items():
        if isinstance(edge, dict) and (src == "user" or src in new_pack["characters"]):
            pack_edges.setdefault(src, {})[cid] = copy.deepcopy(edge)
            state_edges.setdefault(src, {})[cid] = copy.deepcopy(edge)

    new_state = world_schema.fill_session(new_pack, new_state)
    new_state = presence.ensure_v3_state(new_pack, new_state)
    ent = new_state["entities"][cid]
    ent["location_id"] = start_loc
    ent["presence_mode"] = "present"
    ent["entered_turn"] = int(turn_id or 0)
    if role_list:
        ent["social_roles"] = role_list

    # Sync face-to-face active channel if added alongside user
    user_loc = (new_state["entities"].get("user") or {}).get("location_id")
    ch = new_state.setdefault("active_channel", {"channel_type": "in_person", "participants": ["user"]})
    if ch.get("channel_type", "in_person") == "in_person":
        ch["participants"] = ["user"] + presence.co_located_npcs(new_pack, new_state, user_loc)

    # Witnessed arrival memory + living_world log
    entry_text = str(adapt.get("entry_event") or f"{v2['meta']['name']} vừa xuất hiện.").strip()
    witnesses = list(dict.fromkeys([cid, *presence.present_entities_at(new_pack, new_state, start_loc)]))
    clk = copy.deepcopy(new_state.get("clock") or {})
    new_state.setdefault("hard_memory", []).append({
        "id": f"fact_join_{cid}_{turn_id}",
        "time": f"lượt #{turn_id}" if turn_id else "lúc vào",
        "text": entry_text,
        "entities": [cid],
        "known_by": witnesses,
        "keywords": [v2["meta"]["name"]],
        "status": "active",
        "clock": clk,
    })
    lw = living_world.ensure_living_world(new_state)
    lw["log"].append({
        "kind": "npc_arrival",
        "actor_id": cid,
        "location_id": start_loc,
        "text": entry_text,
        "witnesses": witnesses,
        "clock": clk,
    })
    return new_pack, new_state, {
        "added": cid,
        "name": v2["meta"]["name"],
        "location_id": start_loc,
        "social_role": role_list[0] if role_list else "",
    }


def apply_remove_npc(
    pack: dict,
    state: dict,
    char_id: str,
    *,
    mode: str = "depart",
    reason: str = "",
) -> tuple[dict, dict, dict]:
    """Remove an NPC from active play: ``depart`` (preserve history) or ``purge`` (delete completely)."""
    if mode not in ("depart", "purge"):
        raise ValueError("mode phải là 'depart' hoặc 'purge'.")
    new_pack = copy.deepcopy(pack)
    new_state = copy.deepcopy(state)
    chars = new_pack.get("characters") or {}
    if char_id not in chars:
        raise KeyError(f"Không tìm thấy nhân vật '{char_id}'.")

    cname = ((chars[char_id].get("meta") or {}).get("name") or char_id)
    entities = new_state.get("entities") or {}
    old_ent = entities.get(char_id) or {}
    old_loc = old_ent.get("location_id")

    # Clean transient references in channels, watchers, side scenes, and script queue
    ch = new_state.get("active_channel")
    if isinstance(ch, dict) and isinstance(ch.get("participants"), list):
        ch["participants"] = [p for p in ch["participants"] if p != char_id]
    frame = new_state.get("interaction_frame")
    if isinstance(frame, dict) and isinstance(frame.get("participants"), list):
        frame["participants"] = [p for p in frame["participants"] if p != char_id]
    if isinstance(new_state.get("watchers"), list):
        new_state["watchers"] = [
            {**w, "watched": [x for x in (w.get("watched") or []) if x != char_id]}
            for w in new_state["watchers"]
            if isinstance(w, dict) and w.get("id") != char_id
        ]
        new_state["watchers"] = [w for w in new_state["watchers"] if w.get("watched")]
    if isinstance(new_state.get("side_scenes"), list):
        kept_sc = []
        for sc in new_state["side_scenes"]:
            if not isinstance(sc, dict):
                continue
            parts = [p for p in (sc.get("participants") or []) if p != char_id]
            if len(parts) >= 2:
                kept_sc.append({**sc, "participants": parts})
        if kept_sc:
            new_state["side_scenes"] = kept_sc
        else:
            new_state.pop("side_scenes", None)
    sq = new_state.get("script_queue")
    if isinstance(sq, dict) and isinstance(sq.get("steps"), list):
        cur = int(sq.get("cursor") or 0)
        head = sq["steps"][:cur]
        tail = [s for s in sq["steps"][cur:] if isinstance(s, dict) and s.get("actor") != char_id]
        sq["steps"] = head + tail

    if mode == "depart":
        witnesses = [w for w in presence.present_entities_at(new_pack, new_state, old_loc) if w != char_id] if old_loc else []
        if not witnesses:
            witnesses = ["user"]
        ent = entities.setdefault(char_id, {})
        ent["status"] = "departed"
        ent["presence_mode"] = "departed"
        ent["location_id"] = None
        ent.pop("transit", None)
        ent.pop("at_door", None)
        dep_text = f"{cname} đã rời khỏi thế giới này" + (f" ({reason.strip()})" if reason.strip() else ".")
        clk = copy.deepcopy(new_state.get("clock") or {})
        new_state.setdefault("hard_memory", []).append({
            "id": f"fact_depart_{char_id}",
            "time": "vừa mới",
            "text": dep_text,
            "entities": [char_id],
            "known_by": list(dict.fromkeys(witnesses)),
            "keywords": [cname],
            "status": "active",
            "clock": clk,
        })
        lw = living_world.ensure_living_world(new_state)
        lw["log"].append({
            "kind": "npc_departure",
            "actor_id": char_id,
            "location_id": old_loc,
            "text": dep_text,
            "witnesses": list(dict.fromkeys(witnesses)),
            "clock": clk,
        })
    else:
        new_pack["cast"] = [c for c in (new_pack.get("cast") or []) if isinstance(c, dict) and c.get("char_id") != char_id]
        new_pack.get("characters", {}).pop(char_id, None)
        pack_edges = (new_pack.get("relationships") or {}).get("edges") or {}
        pack_edges.pop(char_id, None)
        for row in pack_edges.values():
            if isinstance(row, dict):
                row.pop(char_id, None)
        entities.pop(char_id, None)
        state_edges = (new_state.get("relationships") or {}).get("edges") or {}
        state_edges.pop(char_id, None)
        for row in state_edges.values():
            if isinstance(row, dict):
                row.pop(char_id, None)
        if isinstance(new_state.get("law_violations"), list):
            new_state["law_violations"] = [v for v in new_state["law_violations"] if v.get("actor_id") != char_id]
        if isinstance(new_state.get("commitments"), list):
            new_state["commitments"] = [c for c in new_state["commitments"] if c.get("owner") != char_id]
        if isinstance(new_state.get("hard_memory"), list):
            cleaned_hm = []
            for f in new_state["hard_memory"]:
                if not isinstance(f, dict):
                    continue
                if f.get("id") == f"fact_join_{char_id}" or str(f.get("id") or "").startswith(f"fact_join_{char_id}_"):
                    continue
                f["known_by"] = [k for k in (f.get("known_by") or []) if k != char_id]
                f["entities"] = [e for e in (f.get("entities") or []) if e != char_id]
                if f["known_by"]:
                    cleaned_hm.append(f)
            new_state["hard_memory"] = cleaned_hm

    return new_pack, new_state, {"removed": char_id, "name": cname, "mode": mode}
