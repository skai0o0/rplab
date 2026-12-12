"""Player-safe projections and validated administrative state edits."""

from __future__ import annotations

import copy

from . import agenda

_MOODS = {"normal", "happy", "anxious", "angry", "sad"}
_FIELDS = {"actor_id", "location_id", "mood", "activity", "target_id", "level", "fact", "known_by", "hour", "minute"}
_NARRATORS = {"nguoi_dan_truyen", "toan_canh", "narrator", "scene"}


def _name(pack, cid):
    if cid == "user":
        return str((pack.get("user") or {}).get("name") or "Người chơi")
    if cid in _NARRATORS:
        return "Người dẫn chuyện"
    char = (pack.get("characters") or {}).get(cid)
    if not isinstance(char, dict):
        return None
    name = (char.get("meta") or {}).get("name")
    return name if isinstance(name, str) and name else None


def _seen(item):
    witnesses = item.get("witnesses")
    return isinstance(witnesses, list) and all(isinstance(x, str) for x in witnesses) and "user" in witnesses


def _safe_text(text):
    return isinstance(text, str) and bool(text.strip()) and not text.lstrip().startswith("/")


def player_view(session):
    if not isinstance(session, dict):
        raise ValueError("Phiên không hợp lệ")
    pack = session.get("pack") if isinstance(session.get("pack"), dict) else {}
    state = session.get("state") if isinstance(session.get("state"), dict) else {}
    entities = state.get("entities") if isinstance(state.get("entities"), dict) else {}
    user = entities.get("user") if isinstance(entities.get("user"), dict) else {}
    location_id = user.get("location_id") if not user.get("transit") else None
    locations = state.get("locations") if isinstance(state.get("locations"), dict) else {}
    place = locations.get(location_id) if isinstance(location_id, str) else None
    location = (place.get("name") if isinstance(place, dict) and isinstance(place.get("name"), str) else "Không rõ")
    if user.get("transit"):
        location = "Đang di chuyển"
    participants = []
    if location_id:
        for cid, ent in entities.items():
            if cid == "user" or not isinstance(ent, dict) or ent.get("location_id") != location_id or ent.get("transit") or ent.get("at_door"):
                continue
            name = _name(pack, cid)
            if name:
                participants.append(name)
    clock = state.get("clock") if isinstance(state.get("clock"), dict) else {}
    clean_clock = {key: clock[key] for key in ("mode", "year", "month", "day", "hour", "minute")
                   if key in clock and (isinstance(clock[key], int) and not isinstance(clock[key], bool)
                                        if key != "mode" else clock[key] in ("calendar", "day_counter", "timeless"))}
    visible = []
    history = session.get("history") if isinstance(session.get("history"), list) else []
    for message in history:
        if not isinstance(message, dict) or message.get("in_context") is False or message.get("turn_source") == "command":
            continue
        speaker = message.get("speaker")
        name = _name(pack, speaker) if isinstance(speaker, str) else None
        if name is None:
            continue
        events = message.get("events")
        if isinstance(events, list) and events:
            pieces = [event["text"] for event in events if isinstance(event, dict)
                      and event.get("actor_id") == speaker and _seen(event) and _safe_text(event.get("text"))
                      and event.get("kind") in ("speech", "message", "whisper", "thought", "move")
                      and (event.get("kind") != "thought" or speaker == "user")]
            content = " ".join(pieces)
        else:
            content = message.get("content") if speaker == "user" and _safe_text(message.get("content")) else ""
        if content:
            visible.append({"speaker": name, "content": content})
    bg = state.get("background") if isinstance(state.get("background"), dict) else {}
    observations = [item["text"] for item in (bg.get("log") or []) if isinstance(item, dict)
                    and _seen(item) and _safe_text(item.get("text"))]
    revision = state.get("simulation_revision")
    return {"session_id": session.get("id"), "title": session.get("title") or "",
            "simulation_revision": revision if isinstance(revision, int) and not isinstance(revision, bool) else 0,
            "clock": clean_clock, "location": location, "participants": participants,
            "history": visible, "observations": observations}


def edit(pack, state, changes):
    """Validate all edits before returning a new state and human-readable diff."""
    if (not isinstance(pack, dict) or not isinstance(state, dict) or not isinstance(changes, dict)
            or not changes or set(changes) - _FIELDS or set(changes) == {"actor_id"}):
        raise ValueError("Thay đổi không hợp lệ")
    result = copy.deepcopy(state)
    entities = result.get("entities")
    locations = result.get("locations") or pack.get("locations") or {}
    if not isinstance(entities, dict) or not isinstance(locations, dict):
        raise ValueError("Thiếu nhân vật hoặc địa điểm")
    actor = changes.get("actor_id")
    entity_fields = {"location_id", "mood", "activity", "level"}
    if any(key in changes for key in entity_fields) and (not isinstance(actor, str) or not isinstance(entities.get(actor), dict)):
        raise ValueError("Nhân vật không hợp lệ")
    if actor is not None and (not isinstance(actor, str) or not isinstance(entities.get(actor), dict)):
        raise ValueError("Nhân vật không hợp lệ")
    if ("target_id" in changes) != ("level" in changes):
        raise ValueError("Quan hệ cần người nhận và mức thân thiết")
    if ("fact" in changes) != ("known_by" in changes):
        raise ValueError("Dữ kiện cần phạm vi biết")
    diff = []
    def add(field, before, after):
        if before != after:
            diff.append({"field": field, "before": before, "after": after})

    if "location_id" in changes:
        location = changes["location_id"]
        if not isinstance(location, str) or location not in locations:
            raise ValueError("Địa điểm không hợp lệ")
        ent = entities[actor]
        add("location_id", ent.get("location_id"), location)
        if ent.get("transit"):
            add("transit", "Đang di chuyển", "Đã hủy")
            transit = ent.pop("transit")
            bg = result.get("background")
            if isinstance(bg, dict) and isinstance(bg.get("queue"), list) and isinstance(transit, dict):
                bg["queue"] = [task for task in bg["queue"] if not isinstance(task, dict)
                               or task.get("id") != transit.get("background_task")]
        ent["location_id"] = location
        if ent.pop("at_door", None):
            add("at_door", "Đang ở cửa", "Đã hủy")
        if actor == "user" and isinstance(result.get("background"), dict):
            result["background"]["last_user_location"] = None
    for key in ("mood", "activity"):
        if key in changes:
            value = changes[key]
            if not isinstance(value, str) or (key == "mood" and value not in _MOODS) or (key == "activity" and len(value) > 240):
                raise ValueError("Tâm trạng hoặc hoạt động không hợp lệ")
            add(key, entities[actor].get(key), value)
            entities[actor][key] = value
    if "level" in changes:
        target, level = changes["target_id"], changes["level"]
        if (not isinstance(target, str) or target == actor or target not in entities
                or not isinstance(level, int) or isinstance(level, bool) or not 0 <= level <= 100):
            raise ValueError("Quan hệ không hợp lệ")
        relationships = result.setdefault("relationships", {}).setdefault("edges", {})
        authored = (((pack.get("relationships") or {}).get("edges") or {}).get(actor) or {}).get(target) or {}
        edge = relationships.setdefault(actor, {}).setdefault(target, copy.deepcopy(authored))
        add("level", edge.get("level"), level)
        edge["level"] = level
    if "fact" in changes:
        fact, known = changes["fact"], changes["known_by"]
        if (not isinstance(fact, str) or not fact.strip() or len(fact) > 500 or not isinstance(known, list)
                or not known or any(not isinstance(cid, str) for cid in known)
                or (known != ["all"] and ("all" in known or any(cid not in entities for cid in known)))):
            raise ValueError("Dữ kiện hoặc phạm vi biết không hợp lệ")
        memories = result.setdefault("hard_memory", [])
        if not isinstance(memories, list):
            raise ValueError("Bộ nhớ không hợp lệ")
        ids = {item.get("id") for item in memories if isinstance(item, dict) and isinstance(item.get("id"), str)}
        n = 1
        while f"god_{n}" in ids:
            n += 1
        memories.append({"id": f"god_{n}", "text": fact.strip(), "known_by": list(dict.fromkeys(known)), "source": "god"})
        add("fact", "", fact.strip())
        add("known_by", "", ", ".join(known))
    if "hour" in changes or "minute" in changes:
        old_clock = result.get("clock")
        if not isinstance(old_clock, dict) or agenda._point(agenda._clock(old_clock)) is None:
            raise ValueError("Đồng hồ không hợp lệ")
        new_clock = dict(old_clock)
        for key, high in (("hour", 23), ("minute", 59)):
            if key in changes:
                value = changes[key]
                if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= high:
                    raise ValueError("Giờ hoặc phút không hợp lệ")
                new_clock[key] = value
        add("clock", f"{old_clock['hour']:02d}:{old_clock['minute']:02d}", f"{new_clock['hour']:02d}:{new_clock['minute']:02d}")
        bg = result.get("background")
        if isinstance(bg, dict):
            old_point, new_point = agenda._point(agenda._clock(old_clock)), agenda._point(agenda._clock(new_clock))
            if new_point > old_point and isinstance(bg.get("queue"), list):
                kept = []
                for task in bg["queue"]:
                    due = agenda._point(agenda._clock(task.get("due"))) if isinstance(task, dict) else None
                    if due is not None and type(due) is type(new_point) and due <= new_point:
                        ent = entities.get(task.get("actor_id"))
                        if isinstance(ent, dict) and isinstance(ent.get("transit"), dict) and ent["transit"].get("background_task") == task.get("id"):
                            ent.pop("transit", None)
                    else:
                        kept.append(task)
                add("pending", str(len(bg["queue"])), str(len(kept)))
                bg["queue"] = kept
            bg["last_clock"] = copy.deepcopy(new_clock)
        result["clock"] = new_clock
    return result, diff
