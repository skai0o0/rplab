"""Project personal plans and appointments from saved player events.

These are statements, not automatic movement or meetings. The caller supplies
history from one session and branch and remains responsible for persistence.
"""

from __future__ import annotations

import copy
import datetime
import json
import re

from .perception import is_thought

_QUOTES = re.compile(r'“([^”]*)”|"([^"]*)"|‘([^’]*)’|\'([^\']*)\'')
_INTENT_WORD = r"(?:(?<!ổn )(?<!cố )(?<!quy )định|dự định|sẽ|lên kế hoạch)"
_HEN = r"(?<!điểm )(?<!chỗ )hẹn"
_APPOINTMENT_WORD = rf"(?:{_HEN}|gặp nhau)"
_PLAN = re.compile(rf"\b(?:{_HEN}|{_INTENT_WORD}|ngày mai|mai gặp|mai đi)\b", re.IGNORECASE)
_ACTION = re.compile(r"\b(?:tôi|tui|mình|tớ|ta|em|anh|chị)\s+(?:đi|bước|chạy|rời|di chuyển)\s+(?:đến|tới|về|sang|ra|vào)\b", re.IGNORECASE)
_COMMIT = re.compile(rf"\b(?:{_HEN}|{_INTENT_WORD})\b", re.IGNORECASE)
# A capitalized Mai can be a person's name. Accept it as a temporal adverb
# only when it begins a sentence and is followed by a future action.
_FUTURE = re.compile(r"\b(?:(?i:ngày mai|hôm nay)|mai)\b|(?<!\w)Mai(?=\s+(?i:(?:(?:tôi|tui|mình|tớ|ta|em|anh|chị)\s+)?(?:gặp|đi))\b)")
_TOMORROW = re.compile(r"\b(?:(?i:ngày mai)|mai)\b|(?<!\w)Mai(?=\s+(?i:(?:(?:tôi|tui|mình|tớ|ta|em|anh|chị)\s+)?(?:gặp|đi))\b)")
_UNSAFE = re.compile(r"\b(?:không|chưa|chẳng|chả|đừng|khỏi|hỏi|liệu|nếu|giả sử|miễn là|trừ khi|có thể|biết đâu|có lẽ|hay là|hoặc|đâu|nào)\b", re.IGNORECASE)
_CANCEL = re.compile(r"\b(?:hủy|huỷ)\s+(?:cuộc\s+)?hẹn\b", re.IGNORECASE)
_RESCHEDULE = re.compile(r"\b(?:dời|đổi|hoãn|chuyển)\s+(?:cuộc\s+)?hẹn\b", re.IGNORECASE)
_INTENT = re.compile(rf"\b{_INTENT_WORD}\b", re.IGNORECASE)
_APPOINTMENT = re.compile(rf"\b{_APPOINTMENT_WORD}\b", re.IGNORECASE)
_TIME = re.compile(r"\b(?:lúc\s+|sang\s+)?(\d{1,2})(?:\s*:\s*(\d{1,2})|\s*(?:giờ|h)(?:\s+(\d{1,2}))?)\b", re.IGNORECASE)
_PLACE = re.compile(r"\b(?:ở|tại|đến|tới)\s+(.+?)(?=\s+(?:lúc|sang|ngày|mai|hôm nay|vào lúc|rồi|và|nhé|nha|nhỉ)\b|[.!?,;:]|$)", re.IGNORECASE)
_KINDS = {"speech", "whisper", "message"}
_CANCEL_FULL = re.compile(r"\s*(?:tôi\s+)?(?:hủy|huỷ)\s+(?:cuộc\s+)?hẹn(?:\s+(?:ở|tại)\s+[^.!?,;:]+)?[.!]?\s*", re.IGNORECASE)
_RESCHEDULE_FULL = re.compile(
    r"\s*(?:tôi\s+)?(?:dời|đổi|hoãn|chuyển)\s+(?:cuộc\s+)?hẹn"
    r"(?:\s+(?:ở|tại)\s+[^.!?,;:]+?)?\s+sang\s+\d{1,2}(?::\d{1,2}|\s*(?:giờ|h)(?:\s+\d{1,2})?)"
    r"(?:\s+(?:chiều|tối|đêm))?\s+(?:ngày mai|mai|hôm nay)[.!]?\s*", re.IGNORECASE)


def is_planning(text):
    """Detect plans for routing while allowing a preceding real movement."""
    if not isinstance(text, str):
        return False
    action = _ACTION.search(text)
    tomorrow = _TOMORROW.search(text)
    future_before = bool(action and tomorrow and tomorrow.start() < action.start())
    if not _PLAN.search(text) and not future_before:
        return False
    if action:
        if future_before:
            return True
        commit = _COMMIT.search(text)
        if commit and action.start() < commit.start():
            segment = text[action.start():commit.start()]
            if not _FUTURE.search(segment):
                return False
    return True


def _valid_id(value):
    return ((isinstance(value, int) and not isinstance(value, bool) and value >= 0)
            or (isinstance(value, str) and bool(value.strip()) and len(value) <= 128))


def _clock(value):
    if not isinstance(value, dict):
        return {}
    mode = value.get("mode", "calendar")
    if mode not in ("calendar", "day_counter", "timeless"):
        return {}
    result = {"mode": mode}
    keys = ("year", "month", "day", "hour", "minute") if mode == "calendar" else ("day", "hour", "minute")
    for key in keys:
        number = value.get(key)
        if isinstance(number, int) and not isinstance(number, bool):
            result[key] = number
    return result


def _point(clock):
    if not isinstance(clock, dict):
        return None
    try:
        mode = clock.get("mode", "calendar")
        if mode == "calendar":
            return datetime.datetime(clock["year"], clock["month"], clock["day"], clock["hour"], clock["minute"])
        if mode == "day_counter":
            day, hour, minute = clock["day"], clock["hour"], clock["minute"]
            if any(isinstance(x, bool) or not isinstance(x, int) for x in (day, hour, minute)):
                return None
            if day < 1 or not 0 <= hour <= 23 or not 0 <= minute <= 59:
                return None
            return (day, hour, minute)
    except (ValueError, TypeError, KeyError, OverflowError):
        pass
    return None


def _due(text, created):
    future = list(_FUTURE.finditer(text))
    times = list(_TIME.finditer(text))
    if len(future) != 1 or len(times) != 1:
        return None
    match = times[0]
    hour, minute = int(match.group(1)), int(match.group(2) or match.group(3) or 0)
    suffix = text[match.end():match.end() + 12].lower()
    if re.match(r"\s*(?:chiều|tối|đêm)\b", suffix) and 1 <= hour <= 11:
        hour += 12
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    base = _point(created)
    if base is None:
        return None
    offset = 0 if future[0].group().casefold() == "hôm nay" else 1
    if isinstance(base, datetime.datetime):
        try:
            date = base + datetime.timedelta(days=offset)
            date = date.replace(hour=hour, minute=minute)
        except (ValueError, OverflowError):
            return None
        return {"mode": "calendar", "year": date.year, "month": date.month, "day": date.day,
                "hour": date.hour, "minute": date.minute}
    return {"mode": "day_counter", "day": base[0] + offset, "hour": hour, "minute": minute}


def _place(text):
    matches = list(_PLACE.finditer(text))
    if len(matches) != 1:
        return None
    place = " ".join(matches[0].group(1).casefold().split()).strip()
    if not place or len(place) > 120 or re.search(r"\b(?:đâu|nào|nếu|hay)\b", place):
        return None
    return place


def _parse(text):
    if not isinstance(text, str) or not text or len(text) > 4096 or is_thought(text):
        return None
    matches = list(_QUOTES.finditer(text))
    if len(matches) > 1 or "?" in text or _UNSAFE.search(text):
        return None
    spoken = next((group for group in matches[0].groups() if group is not None), "") if matches else text
    times = list(_TIME.finditer(spoken))
    if len(times) > 1 or len(list(_FUTURE.finditer(spoken))) > 1:
        return None
    if times:
        time = times[0]
        if int(time.group(1)) > 23 or int(time.group(2) or time.group(3) or 0) > 59:
            return None
    movement, appointment = _ACTION.search(spoken), _APPOINTMENT.search(spoken)
    if movement and appointment and movement.start() < appointment.start():
        spoken = spoken[appointment.start():]
    location = _place(spoken)
    if _INTENT.search(spoken):
        return "intention", location, spoken
    if _CANCEL.search(spoken):
        if not _CANCEL_FULL.fullmatch(spoken) or _TIME.search(spoken) or _FUTURE.search(spoken):
            return None
        if re.search(r"\b(?:ở|tại|đến|tới)\b", spoken, re.IGNORECASE) and location is None:
            return None
        return "cancel", location, spoken
    if _RESCHEDULE.search(spoken):
        if not _RESCHEDULE_FULL.fullmatch(spoken):
            return None
        if re.search(r"\b(?:ở|tại|đến|tới)\b", spoken, re.IGNORECASE) and location is None:
            return None
        return "reschedule", location, spoken
    if _APPOINTMENT.search(spoken):
        # A plain present-tense encounter is not a future appointment.
        if not re.search(r"(?<!điểm )(?<!chỗ )\bhẹn\b", spoken, re.IGNORECASE) and not _FUTURE.search(spoken):
            return None
        return "appointment", location, spoken
    if _FUTURE.search(spoken) and _ACTION.search(spoken):
        return "intention", location, spoken
    return None


def _records(history):
    for index in range(max(0, len(history) - 10000), len(history)):
        message = history[index]
        if (not isinstance(message, dict) or message.get("in_context") is False
                or message.get("speaker") != "user" or not _valid_id(message.get("turn_id"))
                or not isinstance(message.get("events"), list)):
            continue
        for event_index, event in enumerate(message["events"][:100]):
            if (not isinstance(event, dict) or event.get("actor_id") != "user"
                    or not isinstance(event.get("kind"), str) or event["kind"] not in _KINDS):
                continue
            witnesses = event.get("witnesses")
            if (not isinstance(witnesses, list) or len(witnesses) > 100
                    or not all(isinstance(w, str) and w for w in witnesses)):
                continue
            parsed = _parse(event.get("text"))
            if parsed:
                yield {"turn_id": message["turn_id"], "event_index": event_index, "_basis": (index, event_index),
                       "text": event["text"], "created": _clock(event.get("clock")),
                       "witnesses": set(witnesses), "parsed": parsed}


def _personal(records, viewer, now):
    items = []
    for source in records:
        if viewer not in source["witnesses"]:
            continue
        action, place, spoken = source["parsed"]
        due = _due(spoken, source["created"])
        if action in ("cancel", "reschedule"):
            candidates = []
            when = _point(source["created"])
            for item in items:
                deadline = _point(item["due"])
                still_pending = not (when is not None and deadline is not None
                                     and type(when) is type(deadline) and deadline < when)
                if (item["kind"] == "appointment" and item["status"] in ("scheduled", "planned")
                        and still_pending and (place is None or place == item["_place"])):
                    candidates.append(item)
            if len(candidates) != 1 or (action == "reschedule" and due is None):
                continue
            previous = candidates[0]
            previous["status"] = "cancelled" if action == "cancel" else "rescheduled"
            item = {"turn_id": source["turn_id"], "event_index": source["event_index"],
                    "kind": "appointment", "text": source["text"], "created": copy.deepcopy(source["created"]),
                    "due": due if action == "reschedule" else None,
                    "status": "scheduled" if action == "reschedule" else "cancelled",
                    "replaces": {"turn_id": previous["turn_id"], "event_index": previous["event_index"]},
                    "_place": previous["_place"]}
        else:
            item = {"turn_id": source["turn_id"], "event_index": source["event_index"],
                    "kind": action, "text": source["text"], "created": copy.deepcopy(source["created"]),
                    "due": due, "status": "scheduled" if due and action == "appointment" else "planned",
                    "_place": place}
        item["_basis"] = source["_basis"]
        item["_action"] = action
        items.append(item)
    current = _point(_clock(now))
    for item in items:
        deadline = _point(item["due"])
        if (item["status"] in ("scheduled", "planned") and current is not None and deadline is not None
                and type(current) is type(deadline)):
            if current == deadline:
                item["status"] = "due"
            elif current > deadline:
                item["status"] = "past"
        item.pop("_place")
    return items


def _shared(history, viewers, clock, limit):
    if (not isinstance(history, list) or not isinstance(viewers, (list, tuple)) or not viewers
            or not all(isinstance(viewer, str) and viewer for viewer in viewers)
            or not isinstance(limit, int) or isinstance(limit, bool) or limit <= 0):
        return None
    records = list(_records(history))
    unique = list(dict.fromkeys(viewers))
    projections = [_personal(records, viewer, clock) for viewer in unique]
    superseded = {item["_basis"] for personal in projections for item in personal
                  if item["status"] in ("cancelled", "rescheduled") and item["_action"] != "cancel"}
    for personal in projections:
        for item in personal:
            item.pop("_basis")
            item.pop("_action")
    shared = projections[0]
    for personal in projections[1:]:
        known = {json.dumps(item, ensure_ascii=False, sort_keys=True) for item in personal}
        shared = [item for item in shared if json.dumps(item, ensure_ascii=False, sort_keys=True) in known]
    return shared, superseded


def project(history, viewers, clock, *, limit=20):
    """Return agenda items and changes jointly known to the requested viewers."""
    result = _shared(history, viewers, clock, limit)
    return list(reversed(result[0]))[:min(limit, 100)] if result is not None else []


def project_for_writer(history, viewers, clock, *, limit=5):
    """Return jointly known pending plans, ordered by urgency before limiting."""
    return writer_context(history, viewers, clock, limit=limit)[0]


def writer_context(history, viewers, clock, *, limit=5):
    """Return pending shared plans and superseded event positions in one pass."""
    result = _shared(history, viewers, clock, limit)
    if result is None:
        return [], set()
    shared, superseded = result
    current = _point(_clock(clock))
    eligible = []
    for index, item in enumerate(shared):
        if item["status"] not in ("due", "scheduled", "planned"):
            continue
        deadline = _point(item["due"])
        if item["status"] == "due":
            key = (0, 0, -index)
        elif deadline is not None and current is not None and type(deadline) is type(current):
            key = (1, deadline, -index)
        else:
            key = (2, 0, -index)
        eligible.append((key, item))
    eligible.sort(key=lambda pair: pair[0])
    return [item for _, item in eligible[:min(limit, 100)]], superseded


def superseded_bases(history, viewers):
    """Return original event positions superseded for any requested viewer."""
    return writer_context(history, list(viewers), None)[1]
