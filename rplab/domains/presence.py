"""Entity presence, 3-axis directed relationships, and witnessed departure/arrival events."""

from __future__ import annotations

import copy

from . import pools
from .pools import MOOD_POOL, PRESENCE_MODES, REACTION_GOALS
from .pronouns import restore_authored_pronouns
from .spatial import normalize_locations, normalize_subzone


def _char_name(pack: dict, cid: str) -> str:
    if cid == "user":
        return str((pack.get("user") or {}).get("name") or "Người chơi")
    return str((((pack.get("characters") or {}).get(cid) or {}).get("meta") or {}).get("name") or cid)


def _loc_name(locations: dict[str, dict], loc_id: str | None) -> str:
    if not loc_id:
        return "nơi khác"
    node = locations.get(loc_id)
    return str(node.get("name") or loc_id) if isinstance(node, dict) else str(loc_id)


def _clamp_score(value: object, default: int) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    return max(0, min(100, int(round(value))))


def ensure_v3_state(pack: dict, state: dict | None) -> dict:
    """Non-destructively upgrade a world-v2 state into full V3 domain tracking."""
    st = copy.deepcopy(state) if isinstance(state, dict) else {}
    locations = normalize_locations(pack, st)
    st["locations"] = locations

    opening = pack.get("opening") if isinstance(pack.get("opening"), dict) else {}
    default_loc = opening.get("user_start_location")
    if not default_loc or default_loc not in locations:
        default_loc = next(iter(locations), None)

    if not isinstance(st.get("clock"), dict):
        st["clock"] = copy.deepcopy(pack.get("clock") or {"mode": "calendar", "year": 2026, "month": 10, "day": 17, "hour": 14, "minute": 0})

    entities = st.setdefault("entities", {})
    if not isinstance(entities, dict):
        entities = {}
        st["entities"] = entities

    user_ent = entities.setdefault("user", {})
    if not user_ent.get("location_id") or user_ent["location_id"] not in locations:
        user_ent["location_id"] = default_loc
    user_ent["sub_zone"] = normalize_subzone(user_ent.get("sub_zone"))
    if user_ent.get("presence_mode") not in PRESENCE_MODES:
        user_ent["presence_mode"] = "in_transit" if user_ent.get("transit") else "present"
    if not isinstance(user_ent.get("physical_state"), dict):
        user_ent["physical_state"] = {}

    for entry in pack.get("cast") or []:
        if not isinstance(entry, dict) or not isinstance(entry.get("char_id"), str):
            continue
        cid = entry["char_id"]
        ent = entities.setdefault(cid, {})
        if ent.get("status") == "departed" or ent.get("presence_mode") == "departed":
            ent["status"] = "departed"
            ent["presence_mode"] = "departed"
            ent["location_id"] = None
            ent.pop("transit", None)
            ent.pop("at_door", None)
            ent.setdefault("physical_state", {})
            continue
        loc = ent.get("location_id") or entry.get("start_location") or default_loc
        if loc not in locations:
            loc = default_loc
        ent["location_id"] = loc
        ent["sub_zone"] = normalize_subzone(ent.get("sub_zone"))
        if ent.get("presence_mode") not in PRESENCE_MODES:
            if ent.get("transit"):
                ent["presence_mode"] = "in_transit"
            elif ent.get("at_door"):
                ent["presence_mode"] = "at_door"
            else:
                ent["presence_mode"] = "present"
        if ent.get("mood") not in MOOD_POOL:
            ent["mood"] = "normal"
        ent["mood_intensity"] = max(0, min(3, int(ent.get("mood_intensity") or 1)))
        if ent.get("reaction_goal") not in REACTION_GOALS:
            ent["reaction_goal"] = "auto"
        ent.setdefault("activity", "")
        ent.setdefault("activity_until", None)
        ent["silence_turns"] = max(0, int(ent.get("silence_turns") or 0))
        if not isinstance(ent.get("physical_state"), dict):
            ent["physical_state"] = {}

    # Upgrade directed relationships to include level, trust, and friction
    rel = st.setdefault("relationships", {})
    if not isinstance(rel, dict):
        rel = {}
        st["relationships"] = rel
    edges = rel.setdefault("edges", {})
    pack_edges = ((pack.get("relationships") or {}).get("edges") or {})
    all_ids = ["user"] + [e["char_id"] for e in pack.get("cast") or [] if isinstance(e, dict) and isinstance(e.get("char_id"), str)]
    for src in all_ids:
        src_map = edges.setdefault(src, {})
        pack_src = pack_edges.get(src) if isinstance(pack_edges.get(src), dict) else {}
        for dst in all_ids:
            if src == dst:
                continue
            authored = pack_src.get(dst) if isinstance(pack_src.get(dst), dict) else {}
            cur = src_map.get(dst)
            if not isinstance(cur, dict):
                cur = copy.deepcopy(authored) if authored else {}
                src_map[dst] = cur
            cur["level"] = _clamp_score(cur.get("level", authored.get("level")), 50)
            cur["trust"] = _clamp_score(cur.get("trust", authored.get("trust")), 50)
            cur["friction"] = _clamp_score(cur.get("friction", authored.get("friction")), 0)

    if not isinstance(st.get("active_channel"), dict):
        ch_type = opening.get("channel_type") if opening.get("channel_type") in ("in_person", "dm_text", "group_text") else "in_person"
        st["active_channel"] = {"channel_type": ch_type, "participants": ["user"] + co_located_npcs(pack, st)}

    st.setdefault("interaction_frame", {
        "state_id": "public_room" if st["active_channel"].get("channel_type", "in_person") == "in_person" else (
            "remote_dm" if st["active_channel"].get("channel_type") == "dm_text" else "remote_group"
        ),
        "participants": list(st["active_channel"].get("participants") or ["user"]),
        "sub_zone": user_ent["sub_zone"],
        "location_id": user_ent["location_id"],
        "channel_type": st["active_channel"].get("channel_type", "in_person"),
        "barrier_id": None,
        "sticky": st["active_channel"].get("channel_type", "in_person") != "in_person",
    })
    st.setdefault("claims", [])
    st.setdefault("agenda", [])
    st.setdefault("scene_capsules", [])
    st.setdefault("arc_summaries", [])
    restore_authored_pronouns(pack, st)
    return st


def present_entities_at(pack: dict, state: dict, location_id: str | None) -> list[str]:
    """Return entity IDs (including 'user' if present) physically inside location_id."""
    if not location_id:
        return []
    entities = state.get("entities") or {}
    out: list[str] = []
    u = entities.get("user")
    if isinstance(u, dict) and u.get("location_id") == location_id and not u.get("transit") and u.get("presence_mode", "present") == "present":
        out.append("user")
    for entry in pack.get("cast") or []:
        cid = entry.get("char_id") if isinstance(entry, dict) else None
        ent = entities.get(cid) if cid else None
        if (
            isinstance(ent, dict)
            and ent.get("status") != "departed"
            and ent.get("location_id") == location_id
            and not ent.get("transit")
            and not ent.get("at_door")
            and ent.get("presence_mode", "present") == "present"
        ):
            out.append(cid)
    return list(dict.fromkeys(out))


def _here(state: dict, cid: str, location_id: str | None) -> bool:
    ent = (state.get("entities") or {}).get(cid) or {}
    return bool(location_id) and ent.get("location_id") == location_id and not ent.get("transit") and not ent.get("at_door")


def live_watchers(state: dict) -> list[dict]:
    """``state["watchers"]`` entries still true: the watcher and someone watched are both still there."""
    return [
        w for w in (state.get("watchers") or [])
        if isinstance(w, dict) and _here(state, w.get("id"), w.get("location_id"))
        and any(_here(state, c, w.get("location_id")) for c in w.get("watched") or [])
    ]


def watchers_of(state: dict, location_id: str | None, watched: list[str] | tuple[str, ...]) -> list[str]:
    """Who is secretly watching any of ``watched`` at ``location_id``."""
    return list(dict.fromkeys(
        w["id"] for w in live_watchers(state)
        if w["location_id"] == location_id and set(w.get("watched") or []) & set(watched)
    ))


def hidden_from(state: dict, viewer: str, location_id: str | None) -> set[str]:
    """People at ``location_id`` that ``viewer`` does not know are there (they are watching ``viewer``)."""
    return {w["id"] for w in live_watchers(state) if w["location_id"] == location_id and viewer in (w.get("watched") or [])}


def live_side_scenes(state: dict) -> list[dict]:
    """``state["side_scenes"]`` whose people are all still at the place.

    A side scene is a private group of characters, without the player, at one place: two people who
    took each other aside. It lives next to the player's own frame instead of replacing it."""
    out = []
    entities = state.get("entities") or {}
    for sc in state.get("side_scenes") or []:
        if not isinstance(sc, dict):
            continue
        ppl = [
            c for c in sc.get("participants") or []
            if (entities.get(c) or {}).get("location_id") == sc.get("location_id")
            and not (entities.get(c) or {}).get("transit")
        ]
        if len(ppl) >= 2 and len(ppl) == len(sc.get("participants") or []):
            out.append(sc)
    return out


def side_scene_partners(state: dict, cid: str) -> list[str]:
    """The others in ``cid``'s live side scene: who a private word of theirs goes to by default."""
    for sc in live_side_scenes(state):
        if cid in (sc.get("participants") or []):
            return [c for c in sc["participants"] if c != cid]
    return []


def start_watching(state: dict, watcher: str, location_id: str, watched: list[str]) -> None:
    rest = [w for w in (state.get("watchers") or []) if isinstance(w, dict) and w.get("id") != watcher]
    state["watchers"] = rest + [{"id": watcher, "location_id": location_id, "watched": [c for c in watched if c != watcher]}]


def prune_watchers(state: dict, frame: dict | None) -> None:
    """Watching ends when the watched frame does (the scene went public, someone left)."""
    if not state.get("watchers"):
        return
    spec = pools.INTERACTION_STATE_POOL.get((frame or {}).get("state_id") or "") or {}
    keep = [
        w for w in live_watchers(state)
        if spec.get("watchable") and w["location_id"] == (frame or {}).get("location_id")
        and w["id"] not in ((frame or {}).get("participants") or [])
    ]
    if keep:
        state["watchers"] = keep
    else:
        state.pop("watchers", None)


def co_located_npcs(pack: dict, state: dict, location_id: str | None = None) -> list[str]:
    """Return cast IDs co-located with the player (or at explicit location_id)."""
    entities = state.get("entities") or {}
    if location_id is None:
        user_ent = entities.get("user") or {}
        if user_ent.get("transit") or user_ent.get("presence_mode") == "in_transit":
            return []
        location_id = user_ent.get("location_id")
    return [cid for cid in present_entities_at(pack, state, location_id) if cid != "user"]


def at_door_npcs(pack: dict, state: dict, location_id: str | None = None) -> list[str]:
    """Return cast IDs standing at the doorway of location_id."""
    entities = state.get("entities") or {}
    if location_id is None:
        location_id = (entities.get("user") or {}).get("location_id")
    if not location_id:
        return []
    out = []
    for entry in pack.get("cast") or []:
        cid = entry.get("char_id") if isinstance(entry, dict) else None
        ent = entities.get(cid) if cid else None
        if isinstance(ent, dict) and (ent.get("at_door") == location_id or (ent.get("location_id") == location_id and ent.get("presence_mode") == "at_door")):
            out.append(cid)
    return list(dict.fromkeys(out))


_INTERNAL_MOVE_REASONS = frozenset({
    "stage1_move_to",
    "stage1_entity_move",
    "decision_location_pool",
})


def sanitize_move_reason(reason: object) -> str:
    """Strip internal engine provenance tokens so they never leak into narrative prose."""
    txt = str(reason or "").strip()
    if not txt or txt in _INTERNAL_MOVE_REASONS:
        return ""
    return txt


def apply_npc_move(
    pack: dict,
    state: dict,
    actor_id: str,
    destination_id: str,
    *,
    clock: dict | None = None,
    reason: str = "",
    sub_zone: str = "main_area",
    into_door: bool = False,
) -> list[dict]:
    """Move an NPC across locations and emit witnessed departure/arrival events.

    Ensures an NPC never disappears or materializes silently without witnesses at
    the origin and destination seeing the transition.
    """
    locations = state.get("locations") or pack.get("locations") or {}
    entities = state.get("entities") or {}
    if actor_id == "user" or actor_id not in entities or destination_id not in locations:
        return []

    ent = entities[actor_id]
    old_loc = ent.get("location_id")
    old_mode = ent.get("presence_mode", "present")
    name = _char_name(pack, actor_id)
    now_clock = copy.deepcopy(clock or state.get("clock") or {})
    clean_reason = sanitize_move_reason(reason)
    events: list[dict] = []

    if old_loc == destination_id and old_mode == ("at_door" if into_door else "present"):
        ent["sub_zone"] = normalize_subzone(sub_zone)
        return []

    # 1. Departure observation event at origin (if leaving a distinct location while present)
    if old_loc and old_loc != destination_id and old_mode == "present":
        origin_witnesses = present_entities_at(pack, state, old_loc)
        if actor_id not in origin_witnesses:
            origin_witnesses.append(actor_id)
        dest_label = _loc_name(locations, destination_id)
        note = f" ({clean_reason})" if clean_reason else ""
        events.append({
            "actor_id": actor_id,
            "kind": "departure",
            "delivery_state": "public_room",
            "text": f"*{name} rời khỏi {_loc_name(locations, old_loc)}, hướng sang {dest_label}{note}.*",
            "location_id": old_loc,
            "destination_id": destination_id,
            "sub_zone": ent.get("sub_zone", "main_area"),
            "clock": copy.deepcopy(now_clock),
            "witnesses": list(dict.fromkeys(origin_witnesses)),
            "observers": [],
        })

    # 2. Mutate entity location and presence mode
    ent["location_id"] = destination_id
    ent["sub_zone"] = normalize_subzone(sub_zone)
    ent.pop("transit", None)
    if into_door:
        ent["presence_mode"] = "at_door"
        ent["at_door"] = destination_id
    else:
        ent["presence_mode"] = "present"
        ent.pop("at_door", None)
    ent["silence_turns"] = 0

    # 3. Arrival observation event at destination
    dest_witnesses = present_entities_at(pack, state, destination_id)
    if actor_id not in dest_witnesses:
        dest_witnesses.append(actor_id)
    dest_label = _loc_name(locations, destination_id)
    if into_door:
        arrival_text = f"*{name} bước tới ngoài cửa {dest_label}.*"
        kind = "at_door"
    else:
        reason_tail = f", {clean_reason}" if clean_reason else ""
        arrival_text = f"*{name} bước vào {dest_label}{reason_tail}.*"
        kind = "arrival"
    events.append({
        "actor_id": actor_id,
        "kind": kind,
        "delivery_state": "public_room",
        "text": arrival_text,
        "location_id": destination_id,
        "sub_zone": ent["sub_zone"],
        "clock": copy.deepcopy(now_clock),
        "witnesses": list(dict.fromkeys(dest_witnesses)),
        "observers": [],
    })
    return events


def _breadcrumb(locations: dict[str, dict], loc_id: str | None) -> list[str]:
    if not loc_id:
        return ["Chưa rõ vị trí"]
    chain: list[str] = []
    seen: set[str] = set()
    cur: str | None = loc_id
    while cur and cur not in seen and cur in locations:
        seen.add(cur)
        node = locations.get(cur) or {}
        chain.append(str(node.get("name") or cur))
        cur = node.get("parent")
    return list(reversed(chain)) if chain else [str(loc_id)]


def occupied_locations_summary(pack: dict, state: dict) -> list[dict]:
    """Return ONLY locations that currently contain >= 1 entity (User or Cast NPC), user's location first."""
    locations = (state.get("locations") or pack.get("locations") or {}) if isinstance(state, dict) else {}
    entities = (state.get("entities") or {}) if isinstance(state, dict) else {}
    user_ent = entities.get("user") or {}
    user_loc = user_ent.get("location_id")

    cast_ids = [
        e["char_id"]
        for e in (pack.get("cast") or [])
        if isinstance(e, dict) and isinstance(e.get("char_id"), str)
    ]
    for cid in (pack.get("characters") or {}):
        if cid not in cast_ids:
            cast_ids.append(cid)

    buckets: dict[str, dict] = {}

    def _bucket(lid: str) -> dict:
        if lid not in buckets:
            path = _breadcrumb(locations, lid)
            node = locations.get(lid) or {}
            buckets[lid] = {
                "location_id": lid,
                "name": path[-1],
                "breadcrumb": " > ".join(path),
                "is_user_here": (lid == user_loc and not user_ent.get("transit")),
                "dynamic": bool(node.get("dynamic")),
                "occupants": [],
                "at_door": [],
                "in_transit": [],
            }
        return buckets[lid]

    for actor_id in ["user", *cast_ids]:
        ent = entities.get(actor_id)
        if not isinstance(ent, dict):
            continue
        transit = ent.get("transit") if isinstance(ent.get("transit"), dict) else None
        mode = ent.get("presence_mode", "present")
        at_door_loc = ent.get("at_door") if isinstance(ent.get("at_door"), str) else None
        loc_id = ent.get("location_id")

        info = {
            "id": actor_id,
            "name": _char_name(pack, actor_id),
            "is_user": actor_id == "user",
            "sub_zone": ent.get("sub_zone", "main_area"),
            "presence_mode": mode,
            "activity": str(ent.get("activity") or ""),
            "mood": str(ent.get("mood") or "normal"),
            "last_move": copy.deepcopy(ent.get("last_move")) if isinstance(ent.get("last_move"), dict) else None,
        }

        if transit and (transit.get("to") or loc_id):
            target_lid = str(transit.get("to") or loc_id)
            from_lid = str(transit.get("from") or loc_id or "")
            b = _bucket(target_lid)
            b["in_transit"].append({
                **info,
                "from_id": from_lid,
                "from_name": _loc_name(locations, from_lid) if from_lid else "",
                "to_id": target_lid,
                "to_name": _loc_name(locations, target_lid),
                "remaining_min": transit.get("remaining_min"),
            })
        elif at_door_loc or mode == "at_door":
            door_lid = str(at_door_loc or loc_id or user_loc or "__unmapped__")
            _bucket(door_lid)["at_door"].append(info)
        elif loc_id:
            _bucket(str(loc_id))["occupants"].append(info)

    ordered = sorted(
        buckets.values(),
        key=lambda b: (
            0 if b["is_user_here"] else 1,
            -(len(b["occupants"]) + len(b["at_door"]) + len(b["in_transit"])),
            b["name"],
        ),
    )
    return [b for b in ordered if (b["occupants"] or b["at_door"] or b["in_transit"])]
