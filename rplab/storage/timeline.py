"""Player-safe session projections and God Mode preview/apply edits."""

from __future__ import annotations

import copy
from typing import Any

from rplab.domains import living_world, pools, presence, spatial
from rplab.epistemic import continuity
from rplab.epistemic import projection as epistemic
from rplab.pipeline import stage1_logic


def _name(pack: dict, cid: str) -> str:
    if cid == "user":
        return str((pack.get("user") or {}).get("name") or "Người chơi")
    return str((((pack.get("characters") or {}).get(cid) or {}).get("meta") or {}).get("name") or cid)


def player_view(session: dict) -> dict[str, Any]:
    """Return strictly player-safe state & messages (zero hidden NPC secrets or admin logs)."""
    if not isinstance(session, dict):
        raise ValueError("Phiên không hợp lệ.")
    pack = session.get("pack") if isinstance(session.get("pack"), dict) else {}
    state = presence.ensure_v3_state(pack, session.get("state") if isinstance(session.get("state"), dict) else {})
    history = session.get("history") if isinstance(session.get("history"), list) else []

    entities = state.get("entities") or {}
    user_ent = entities.get("user") or {}
    user_loc = user_ent.get("location_id")
    locations = state.get("locations") or {}
    loc_node = locations.get(user_loc) or {}

    frame = continuity.get_active_frame(pack, state)
    present = presence.co_located_npcs(pack, state, user_loc)

    user_agenda = [
        {
            "text": item.get("text"),
            "place_id": item.get("place_id"),
            "status": item.get("status"),
            "due_clock": item.get("due_clock"),
        }
        for item in (state.get("agenda") or [])
        if isinstance(item, dict) and ("all" in (item.get("witnesses") or []) or "user" in (item.get("witnesses") or []))
    ]

    user_messages = epistemic.project_history(history, ["user"], perspective="user")
    history_ui = [
        {"speaker": _name(pack, m.get("speaker")), "content": m.get("content")}
        for m in user_messages
    ]
    observations = [
        ev["text"]
        for ev in ((state.get("living_world") or {}).get("log") or [])
        if isinstance(ev, dict) and isinstance(ev.get("text"), str) and "user" in (ev.get("witnesses") or [])
    ][-8:]
    if frame["state_id"] != "public_room":
        part_txt = ", ".join(_name(pack, c) for c in frame["participants"] if c != "user")
        frame_note = f"[{pools.INTERACTION_STATE_POOL[frame['state_id']]['label']}" + (f" · {part_txt}]" if part_txt else "]")
        observations.append(frame_note)

    return {
        "session_id": session.get("id") or "",
        "title": session.get("title") or (pack.get("meta") or {}).get("name") or "",
        "simulation_revision": state.get("simulation_revision", 0),
        "clock": copy.deepcopy(state.get("clock") or {}),
        "location_id": user_loc,
        "location": loc_node.get("name") or user_loc or "Không rõ",
        "sub_zone": user_ent.get("sub_zone", "main_area"),
        "channel_type": (state.get("active_channel") or {}).get("channel_type", "in_person"),
        "participants": [_name(pack, c) for c in present],
        "observations": observations,
        "history": history_ui,
        "interaction_frame": {
            "state_id": frame["state_id"],
            "label": pools.INTERACTION_STATE_POOL[frame["state_id"]]["label"],
            "participants": [{"id": c, "name": _name(pack, c)} for c in frame["participants"] if c != "user"],
            "sub_zone": frame["sub_zone"],
        },
        "present_npcs": [
            {"id": c, "name": _name(pack, c), "sub_zone": (entities.get(c) or {}).get("sub_zone", "main_area")}
            for c in present
        ],
        "locations": {
            lid: {"name": node.get("name") or lid, "parent": node.get("parent")}
            for lid, node in locations.items()
        },
        "messages": user_messages,
        "agenda": user_agenda,
    }


def preview_god_edit(pack: dict, state: dict, changes: dict) -> dict[str, Any]:
    """Validate and preview God Mode edits without mutating the input state."""
    if not isinstance(changes, dict):
        raise ValueError("Thay đổi God Mode phải là object.")
    st = presence.ensure_v3_state(pack, copy.deepcopy(state))
    diffs: list[dict[str, Any]] = []
    locations = st.get("locations") or {}
    entities = st.get("entities") or {}

    # 1. Clock edits (+ time skip / next morning)
    clock = st.get("clock") or {}
    for field, lo, hi in (("hour", 0, 23), ("minute", 0, 59), ("day", 1, 31)):
        if field in changes and changes[field] is not None:
            val = changes[field]
            if isinstance(val, bool) or not isinstance(val, int) or not (lo <= val <= hi):
                raise ValueError(f"Giá trị {field} không hợp lệ.")
            old_val = clock.get(field)
            if old_val != val:
                clock[field] = val
                diffs.append({"scope": "clock", "field": field, "before": old_val, "after": val})
    if "time_skip_minutes" in changes and changes["time_skip_minutes"] is not None:
        mins = changes["time_skip_minutes"]
        if isinstance(mins, bool) or not isinstance(mins, int) or not (1 <= mins <= 1440):
            raise ValueError("Số phút tua phải nằm trong 1..1440.")
        old_clock = copy.deepcopy(clock)
        new_clock = stage1_logic.advance_clock(old_clock, mins)
        st["clock"] = new_clock
        clock = new_clock
        diffs.append({"scope": "clock", "field": "time_skip_minutes", "before": old_clock, "after": new_clock})
    if changes.get("next_morning") is True:
        old_clock = copy.deepcopy(clock)
        next_c = stage1_logic.advance_clock(old_clock, 1440)
        next_c["hour"] = 7
        next_c["minute"] = 30
        st["clock"] = next_c
        clock = next_c
        diffs.append({"scope": "clock", "field": "next_morning", "before": old_clock, "after": next_c})

    # 2. Living World toggle
    if "living_world_enabled" in changes and isinstance(changes["living_world_enabled"], bool):
        lw = living_world.ensure_living_world(st)
        if lw["enabled"] != changes["living_world_enabled"]:
            diffs.append({"scope": "living_world", "field": "enabled", "before": lw["enabled"], "after": changes["living_world_enabled"]})
            lw["enabled"] = changes["living_world_enabled"]

    # 3. Entity location / sub_zone / presence / mood / reaction_goal
    actor_id = changes.get("actor_id")
    if actor_id is not None:
        if actor_id not in entities:
            raise ValueError(f"Không tìm thấy thực thể '{actor_id}'.")
        ent = entities[actor_id]
        if "location_id" in changes and changes["location_id"]:
            dest = changes["location_id"]
            if dest not in locations:
                raise ValueError(f"Địa điểm '{dest}' không tồn tại.")
            if ent.get("location_id") != dest:
                diffs.append({"scope": "entity", "actor_id": actor_id, "field": "location_id", "before": ent.get("location_id"), "after": dest})
                ent["location_id"] = dest
                ent.pop("transit", None)
                ent.pop("at_door", None)
                ent["presence_mode"] = "present"
        if "sub_zone" in changes and changes["sub_zone"]:
            sz = spatial.normalize_subzone(changes["sub_zone"])
            if ent.get("sub_zone") != sz:
                diffs.append({"scope": "entity", "actor_id": actor_id, "field": "sub_zone", "before": ent.get("sub_zone"), "after": sz})
                ent["sub_zone"] = sz
        if "presence_mode" in changes and changes["presence_mode"]:
            pm = changes["presence_mode"]
            if pm not in pools.PRESENCE_MODES:
                raise ValueError(f"presence_mode không hợp lệ: {pm}")
            if ent.get("presence_mode") != pm:
                diffs.append({"scope": "entity", "actor_id": actor_id, "field": "presence_mode", "before": ent.get("presence_mode"), "after": pm})
                ent["presence_mode"] = pm
        if "mood" in changes and changes["mood"]:
            m = changes["mood"]
            if m not in pools.MOOD_POOL:
                raise ValueError(f"mood không hợp lệ: {m}")
            if ent.get("mood") != m:
                diffs.append({"scope": "entity", "actor_id": actor_id, "field": "mood", "before": ent.get("mood"), "after": m})
                ent["mood"] = m
        if "reaction_goal" in changes and changes["reaction_goal"]:
            rg = changes["reaction_goal"]
            if rg not in pools.REACTION_GOALS:
                raise ValueError(f"reaction_goal không hợp lệ: {rg}")
            if ent.get("reaction_goal") != rg:
                diffs.append({"scope": "entity", "actor_id": actor_id, "field": "reaction_goal", "before": ent.get("reaction_goal"), "after": rg})
                ent["reaction_goal"] = rg
        if "activity" in changes and isinstance(changes["activity"], str):
            act = changes["activity"].strip()[:120]
            if ent.get("activity") != act:
                diffs.append({"scope": "entity", "actor_id": actor_id, "field": "activity", "before": ent.get("activity"), "after": act})
                ent["activity"] = act
        if isinstance(changes.get("physical_state"), dict):
            phys = ent.setdefault("physical_state", {})
            if not isinstance(phys, dict):
                phys = {}
                ent["physical_state"] = phys
            for pk, pv in changes["physical_state"].items():
                if not isinstance(pk, str) or not pk.strip():
                    continue
                clean_k = pk.strip()[:40]
                clean_v = str(pv or "").strip()[:120]
                old_pv = phys.get(clean_k)
                if not clean_v:
                    if clean_k in phys:
                        del phys[clean_k]
                        diffs.append({"scope": "entity", "actor_id": actor_id, "field": f"physical_state.{clean_k}", "before": old_pv, "after": None})
                elif old_pv != clean_v:
                    phys[clean_k] = clean_v
                    diffs.append({"scope": "entity", "actor_id": actor_id, "field": f"physical_state.{clean_k}", "before": old_pv, "after": clean_v})

    # 4. Directed 3-axis relationship edits (level / trust / friction)
    rel_src, rel_dst = changes.get("rel_src"), changes.get("rel_dst")
    if rel_src and rel_dst:
        edges = (st.get("relationships") or {}).get("edges") or {}
        edge = (edges.get(rel_src) or {}).get(rel_dst)
        if not isinstance(edge, dict):
            raise ValueError(f"Không tìm thấy cạnh quan hệ {rel_src} -> {rel_dst}.")
        for axis in pools.PSYCHOLOGY_AXES:
            if axis in changes and changes[axis] is not None:
                val = changes[axis]
                if isinstance(val, bool) or not isinstance(val, int) or not (0 <= val <= 100):
                    raise ValueError(f"Giá trị {axis} phải nằm trong 0..100.")
                if edge.get(axis) != val:
                    diffs.append({"scope": "relationship", "pair": f"{rel_src}->{rel_dst}", "field": axis, "before": edge.get(axis), "after": val})
                    edge[axis] = val

    # 5. Scoped fact injection
    if isinstance(changes.get("fact"), str) and changes["fact"].strip():
        known_by = changes.get("known_by")
        if not isinstance(known_by, list) or not known_by:
            raise ValueError("Sự kiện mới cần danh sách known_by rõ ràng.")
        fact_text = changes["fact"].strip()[:300]
        facts = st.setdefault("hard_memory", [])
        new_fact = {
            "id": f"god_{len(facts) + 1}",
            "text": fact_text,
            "known_by": list(dict.fromkeys(str(k) for k in known_by if isinstance(k, str) and k)),
            "status": "active",
            "source": "god_mode",
        }
        facts.append(new_fact)
        diffs.append({"scope": "fact", "field": "add", "before": None, "after": new_fact})

    # 6. Reset interaction frame if requested
    if changes.get("reset_interaction_frame"):
        ch_type = "in_person"
        st["active_channel"] = {"channel_type": ch_type, "medium": "spoken"}
        st["v3_turn_queue"] = {}
        st["interaction_frame"] = {
            "state_id": continuity.default_state_for_channel(ch_type),
            "participants": ["user"] + presence.co_located_npcs(pack, st),
            "sub_zone": (entities.get("user") or {}).get("sub_zone", "main_area"),
            "location_id": (entities.get("user") or {}).get("location_id"),
            "channel_type": ch_type,
            "barrier_id": None,
            "sticky": False,
        }
        diffs.append({"scope": "interaction_frame", "field": "reset", "before": None, "after": st["interaction_frame"]["state_id"]})

    # Keep active_channel aligned when in_person
    if (st.get("active_channel") or {}).get("channel_type", "in_person") == "in_person":
        st["active_channel"]["participants"] = ["user"] + presence.co_located_npcs(pack, st)

    if any(d.get("field") in ("location_id", "presence_mode", "sub_zone") for d in diffs):
        st["interaction_frame"] = continuity.get_active_frame(pack, st)
        st["v3_turn_queue"] = {}
    st["dia_diem"] = entities["user"].get("location_id")
    st["co_mat"] = presence.co_located_npcs(pack, st)
    return {"ok": True, "diffs": diffs, "preview_state": st}


def apply_god_edit(pack: dict, state: dict, changes: dict) -> tuple[dict, list[dict]]:
    res = preview_god_edit(pack, state, changes)
    return res["preview_state"], res["diffs"]
