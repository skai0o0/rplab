"""Deterministic, opt-in background activity for a simulation session."""

from __future__ import annotations

import copy
import datetime

from . import agenda, perception

_MAX_QUEUE = 512
_MAX_LOG = 2000
_MAX_SEEN = 10000
_SLOTS = ((5, "morning"), (12, "afternoon"), (18, "evening"), (22, "night"))


def _minute(clock):
    point = agenda._point(agenda._clock(clock))
    if isinstance(point, datetime.datetime):
        return point.toordinal() * 1440 + point.hour * 60 + point.minute
    if isinstance(point, tuple):
        return point[0] * 1440 + point[1] * 60 + point[2]
    return None


def _clock(minute, template):
    day, within = divmod(minute, 1440)
    result = copy.deepcopy(template)
    if result.get("mode", "calendar") == "calendar":
        date = datetime.date.fromordinal(day)
        result.update(year=date.year, month=date.month, day=date.day)
    else:
        result["day"] = day
    result.update(hour=within // 60, minute=within % 60)
    return result


def _members(pack, state):
    entities = state.get("entities") or {}
    return {entry["char_id"] for entry in pack.get("cast") or []
            if isinstance(entry, dict) and isinstance(entry.get("char_id"), str)
            and entry["char_id"] != "user" and isinstance(entities.get(entry["char_id"]), dict)}


def _places(pack, state):
    return state.get("locations") or pack.get("locations") or {}


def _witnesses(state, location, *, include_user=True):
    return sorted(cid for cid, entity in (state.get("entities") or {}).items()
                  if isinstance(cid, str) and isinstance(entity, dict)
                  and (cid != "user" or include_user)
                  and entity.get("location_id") == location and not entity.get("transit")
                  and not entity.get("at_door"))


def _log(bg, task, kind, minute, state, text, *, witnesses=None):
    location = task["location_id"]
    bg["log"].append({"id": task["id"] + ":" + kind, "kind": kind,
                      "clock": _clock(minute, state["clock"]), "actor_id": task["actor_id"],
                      "source_task_id": task["id"],
                      "location_id": location, "text": text,
                      "witnesses": witnesses if witnesses is not None else _witnesses(state, location)})
    del bg["log"][:-_MAX_LOG]


def _enqueue(bg, task):
    if task["id"] in bg["seen"] or len(bg["queue"]) >= _MAX_QUEUE:
        return False
    bg["queue"].append(task)
    bg["seen"].append(task["id"])
    del bg["seen"][:-_MAX_SEEN]
    return True


def _resolve_place(locations, text):
    if not text:
        return None
    key = " ".join(text.casefold().split())
    hits = [lid for lid, spec in locations.items() if isinstance(lid, str) and isinstance(spec, dict)
            and (lid.casefold() == key or str(spec.get("name") or "").casefold() == key)]
    return hits[0] if len(hits) == 1 else None


def _import_agenda(pack, state, history, old, bg):
    records = list(agenda._records(history))
    locations = _places(pack, state)
    active = set()
    for cid in sorted(_members(pack, state)):
        plans = agenda._personal(records, cid, None)
        by_id = {(item["turn_id"], item["event_index"]): item for item in plans}
        for item in plans:
            if item.get("kind") != "appointment" or item.get("status") not in ("scheduled", "planned"):
                continue
            due = _minute(item.get("due"))
            if due is None or due < old:
                continue
            parsed = agenda._parse(item.get("text"))
            location = _resolve_place(locations, parsed[1] if parsed else None)
            source = item
            visited = set()
            while source.get("replaces"):
                previous = source["replaces"]
                key = (previous.get("turn_id"), previous.get("event_index"))
                if key in visited or key not in by_id:
                    break
                visited.add(key)
                source = by_id[key]
            target = perception._target(pack, source["text"], [cid])
            if not location or target != cid:
                continue
            identifier = f"agenda:{cid}:{item['turn_id']}:{item['event_index']}"
            active.add(identifier)
            travel = locations[location].get("travel_min", 0)
            travel = travel if isinstance(travel, int) and not isinstance(travel, bool) and 0 <= travel <= 1440 else 0
            created = _minute(item.get("created"))
            departure = max(old, due - travel, created if created is not None else old)
            _enqueue(bg, {"id": identifier, "actor_id": cid, "location_id": location,
                          "due": _clock(departure, state["clock"]), "appointment_due": item["due"],
                          "activity": "Đến điểm hẹn", "share": "", "phase": "depart", "source": "agenda"})
    bg["queue"][:] = [task for task in bg["queue"] if task.get("source") != "agenda"
                       or task.get("phase") != "depart" or task["id"] in active]


def _import_schedule(pack, state, old, new, bg):
    locations = _places(pack, state)
    members = _members(pack, state)
    for day in range(old // 1440, new // 1440 + 1):
        for hour, slot in _SLOTS:
            at = day * 1440 + hour * 60
            if not old < at <= new:
                continue
            for entry in pack.get("cast") or []:
                if not isinstance(entry, dict) or entry.get("char_id") not in members:
                    continue
                schedule = entry.get("schedule_hint")
                location = schedule.get(slot) if isinstance(schedule, dict) else None
                if not isinstance(location, str) or location not in locations:
                    continue
                cid = entry["char_id"]
                _enqueue(bg, {"id": f"schedule:{cid}:{day}:{slot}", "actor_id": cid,
                              "location_id": location, "due": _clock(at, state["clock"]),
                              "activity": "Theo lịch sinh hoạt", "share": "", "phase": "depart", "source": "schedule"})


def process(pack, state, history, old_clock):
    """Process due events once as the story clock advances, mutating state."""
    bg = state.get("background") if isinstance(state, dict) else None
    if not isinstance(bg, dict):
        return state
    old = _minute(bg.get("last_clock"))
    new = _minute(state.get("clock"))
    if (isinstance(bg.get("last_clock"), dict) and isinstance(state.get("clock"), dict)
            and bg["last_clock"].get("mode", "calendar") != state["clock"].get("mode", "calendar")):
        return state
    if old is None:
        old = _minute(old_clock)
    if old is None or new is None or new < old:
        return state
    _import_agenda(pack, state, history, old, bg)
    _import_schedule(pack, state, old, new, bg)
    entities, locations = state.get("entities") or {}, _places(pack, state)
    user = entities.get("user") if isinstance(entities.get("user"), dict) else {}
    user_location = None if user.get("transit") else user.get("location_id")
    user_stayed = "last_user_location" in bg and user_location is not None and bg["last_user_location"] == user_location
    while True:
        due = [task for task in bg["queue"] if _minute(task.get("due")) is not None and _minute(task["due"]) <= new]
        if not due:
            break
        moment = min(_minute(task["due"]) for task in due)
        batch = sorted((task for task in due if _minute(task["due"]) == moment),
                       key=lambda task: (task["phase"] != "arrive", task["id"]))
        finished = []
        for task in batch:
            bg["queue"].remove(task)
            entity = entities.get(task["actor_id"])
            location = task["location_id"]
            if not isinstance(entity, dict) or location not in locations:
                continue
            if task["phase"] == "arrive":
                transit = entity.get("transit")
                if not isinstance(transit, dict) or transit.get("background_task") != task["id"]:
                    continue
                entity.pop("transit", None)
                entity["location_id"] = location
                entity["activity"] = task["activity"]
                finished.append(task)
            elif entity.get("transit") or entity.get("at_door"):
                _log(bg, task, "conflict", moment, state, "Không thể bắt đầu vì đang di chuyển hoặc có việc khác.", witnesses=[task["actor_id"]])
            else:
                origin = entity.get("location_id")
                travel = locations[location].get("travel_min", 0) if origin != location else 0
                travel = travel if isinstance(travel, int) and not isinstance(travel, bool) and 0 <= travel <= 1440 else 0
                if not travel:
                    entity["location_id"] = location
                    entity["activity"] = task["activity"]
                    finished.append(task)
                    continue
                entity["transit"] = {"from": origin, "to": location, "background_task": task["id"],
                                     "started": _clock(moment, state["clock"]), "arrives": _clock(moment + travel, state["clock"])}
                task["phase"] = "arrive"
                task["due"] = _clock(moment + travel, state["clock"])
                bg["queue"].append(task)
        for task in finished:
            witnesses = sorted(set(_witnesses(state, task["location_id"], include_user=user_stayed)) | {task["actor_id"]})
            late = _minute(task.get("appointment_due"))
            _log(bg, task, "arrival", moment, state, "Đến địa điểm." if late is None or moment <= late else "Đến điểm hẹn muộn.", witnesses=witnesses)
            if len(witnesses) > 1:
                _log(bg, task, "meeting", moment, state, "Có người gặp nhau tại địa điểm.", witnesses=witnesses)
            if task.get("share") and len(witnesses) > 1:
                _log(bg, task, "share", moment, state, task["share"], witnesses=witnesses)
    bg["last_clock"] = copy.deepcopy(state["clock"])
    bg["last_user_location"] = user_location
    return state


def command(pack, state, history, request):
    """Apply a schedule, advance or cancellation to a copied simulation state."""
    if not isinstance(pack, dict) or not isinstance(state, dict) or not isinstance(history, list) or not isinstance(request, dict):
        raise ValueError("Dữ liệu mô phỏng không hợp lệ")
    now = _minute(state.get("clock"))
    action = request.get("action")
    if now is None or action not in ("schedule", "advance", "cancel"):
        raise ValueError("Đồng hồ hoặc lệnh không hợp lệ")
    result = copy.deepcopy(state)
    bg = result.setdefault("background", {"queue": [], "log": [], "seen": [], "next_id": 1,
                                           "last_clock": copy.deepcopy(state["clock"]),
                                           "last_user_location": None if (state.get("entities", {}).get("user") or {}).get("transit")
                                           else (state.get("entities", {}).get("user") or {}).get("location_id")})
    if action in ("schedule", "advance"):
        minutes = request.get("minutes")
        if not isinstance(minutes, int) or isinstance(minutes, bool) or not 1 <= minutes <= 1440:
            raise ValueError("Số phút phải từ 1 đến 1440")
    if action == "advance":
        result["clock"] = _clock(now + minutes, state["clock"])
        process(pack, result, history, state["clock"])
    elif action == "schedule":
        actor, location = request.get("actor_id"), request.get("location_id")
        activity, share = request.get("activity"), request.get("share", "")
        if (not isinstance(actor, str) or actor not in _members(pack, result)
                or not isinstance(location, str) or location not in _places(pack, result)
                or not isinstance(activity, str) or not activity.strip() or len(activity) > 240
                or not isinstance(share, str) or len(share) > 240):
            raise ValueError("Nhân vật, địa điểm hoặc nội dung kế hoạch không hợp lệ")
        task = {"id": f"task:{bg['next_id']}", "actor_id": actor, "location_id": location,
                "due": _clock(now + minutes, state["clock"]), "activity": activity.strip(),
                "share": share.strip(), "phase": "depart", "source": "manual"}
        if not _enqueue(bg, task):
            raise ValueError("Hàng đợi đã đầy")
        bg["next_id"] += 1
    else:
        task = next((item for item in bg["queue"] if item.get("id") == request.get("task_id") and item.get("phase") == "depart"), None)
        if task is None:
            raise ValueError("Không tìm thấy kế hoạch có thể hủy")
        bg["queue"].remove(task)
    return result
