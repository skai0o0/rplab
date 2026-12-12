"""Choose a scoped, deterministic NPC reaction for simulation turns."""

from __future__ import annotations

import math
import re

from .perception import is_thought

_GOALS = {"auto", "protect", "verify", "engage", "observe"}
_MOODS = {"normal", "happy", "anxious", "angry", "sad"}
_AUTHORED = {
    "protect": re.compile(r"\b(?:giữ bí mật|giấu kín|bảo vệ bí mật|không tiết lộ)\b", re.I),
    "verify": re.compile(r"\b(?:kiểm chứng|xác minh|tìm hiểu sự thật)\b", re.I),
    "engage": re.compile(r"\b(?:chủ động trò chuyện|bắt chuyện|kết bạn)\b", re.I),
    "observe": re.compile(r"\b(?:im lặng quan sát|chỉ quan sát|đứng ngoài quan sát)\b", re.I),
}
_NEGATED_GOAL = re.compile(r"\b(?:không|chẳng|chưa|đừng|tránh)\s+(?:còn\s+|muốn\s+|hề\s+)?$", re.I)
_SILENT_TURN = re.compile(r"^\s*(?:tôi|tui|mình|tớ|em|anh|chị)\s+im lặng[.!\s]*$", re.I)
_URGENT = re.compile(r"\b(?:cháy nhà|nhà cháy|cháy rồi|hỏa hoạn|cứu với|cấp cứu|bất tỉnh|ngất xỉu|gọi cứu thương|động đất)\b", re.I)
_NEGATED_URGENT = re.compile(r"\b(?:không|chẳng|chưa|hết|dập tắt)\b", re.I)
_QUOTE = re.compile(r'“[^”]*”|"[^"]*"|‘[^’]*’|\'[^\']*\'')
_UNMARKED_QUESTION = re.compile(r'^(?:mọi người|cả nhà|các bạn)\s+(?:nghĩ|thấy)\s+(?:sao|thế nào)\s*[.!…]*$|^có ai\s+biết\b.+\bkhông\s*[.!…]*$', re.I)


def _public_question(event):
    """Recognize a question spoken by the player, including directly quoted dialogue."""
    if event.get("kind") != "speech":
        return False
    text = event.get("text", "").strip()
    if re.search(r"\b(?:tự hỏi|nghĩ thầm|thầm nghĩ|tự nhủ|trong đầu)\b", _QUOTE.sub("", text), re.I):
        return False
    if "?" in _QUOTE.sub("", text):
        return True
    unwrapped = text.strip("* ")
    if _QUOTE.fullmatch(unwrapped):
        return "?" in unwrapped or bool(_UNMARKED_QUESTION.search(unwrapped[1:-1].strip()))
    match = _QUOTE.search(unwrapped)
    if match and re.match(r"^(?:tôi|tui|mình|tớ|em|anh|chị)\s+hỏi\b", unwrapped, re.I):
        quoted = match.group()[1:-1].strip()
        return "?" in quoted or bool(_UNMARKED_QUESTION.search(quoted))
    return bool(_UNMARKED_QUESTION.search(unwrapped))


def _group_questions(message, eligible):
    if (not isinstance(message, dict) or message.get("speaker") != "user"
            or message.get("in_context") is False or not isinstance(eligible, (list, tuple, set))):
        return []
    listeners = {cid for cid in eligible if isinstance(cid, str) and cid and cid != "user"}
    if not listeners or not isinstance(message.get("events"), list):
        return []
    found = []
    for event in message["events"]:
        if (not isinstance(event, dict) or event.get("actor_id") != "user"
                or not isinstance(event.get("text"), str) or is_thought(event["text"])
                or not _public_question(event)):
            continue
        witnesses = event.get("witnesses")
        if not isinstance(witnesses, list) or not all(isinstance(cid, str) for cid in witnesses) or not listeners.intersection(witnesses):
            continue
        target = event.get("target_id")
        addressed = event.get("is_addressed")
        if addressed is True or (addressed is not False and isinstance(target, str) and target in listeners):
            continue
        found.append(event)
    return found


def is_group_question(message, eligible):
    """Return whether a real group question was heard by an eligible NPC."""
    return bool(_group_questions(message, eligible))


def _goal(entry, entity):
    override = entity.get("reaction_goal")
    if isinstance(override, str) and override in _GOALS and override != "auto":
        return override
    text = entry.get("goal")
    if not isinstance(text, str):
        return "auto"
    matches = []
    for name, pattern in _AUTHORED.items():
        match = pattern.search(text)
        if match and not _NEGATED_GOAL.search(text[max(0, match.start() - 30):match.start()]):
            matches.append(name)
    return matches[0] if len(matches) == 1 else "auto"


def _edge(pack, state, source, target):
    def get_edge(container):
        rel = container.get("relationships") or {}
        edges = rel.get("edges") if isinstance(rel, dict) else {}
        by_source = edges.get(source) if isinstance(edges, dict) else {}
        value = by_source.get(target) if isinstance(by_source, dict) else {}
        return value if isinstance(value, dict) else {}
    authored, saved = get_edge(pack), get_edge(state)
    def number(name, default):
        value = saved.get(name, authored.get(name, default))
        return value if (isinstance(value, (int, float)) and not isinstance(value, bool)
                         and math.isfinite(value) and 0 <= value <= 100) else default
    return number("trust", 50), number("level", 50)


def _heard_events(message, cid):
    if not isinstance(message, dict) or message.get("in_context") is False:
        return []
    events = message.get("events") if isinstance(message, dict) else None
    if not isinstance(events, list):
        return []
    heard = []
    for event in events:
        if not isinstance(event, dict) or event.get("kind") not in ("speech", "whisper", "message"):
            continue
        witnesses = event.get("witnesses")
        text = event.get("text")
        if (event.get("actor_id") == message.get("speaker")
                and isinstance(witnesses, list) and all(isinstance(x, str) for x in witnesses)
                and cid in witnesses and isinstance(text, str) and not is_thought(text)):
            heard.append(event)
    return heard


def choose(pack, state, history, available, *, target=None, force=None, suggested=None,
           suggested_action=None, new_user_turn=True, co_present=None):
    """Choose using only eligible NPCs and events each NPC actually heard.

    A None result leaves routing to the existing simulation pipeline.
    """
    if not isinstance(pack, dict) or not isinstance(state, dict) or not isinstance(history, list):
        return None
    if not isinstance(available, (list, tuple)):
        return None
    cast = {entry.get("char_id"): entry for entry in (pack.get("cast") or [])
            if isinstance(entry, dict) and isinstance(entry.get("char_id"), str)}
    entities = state.get("entities") if isinstance(state.get("entities"), dict) else {}
    candidates = [cid for cid in dict.fromkeys(cid for cid in available if isinstance(cid, str)) if cid in cast
                  and isinstance(entities.get(cid), dict)]
    present = {cid for cid in co_present if isinstance(cid, str) and cid in cast} if isinstance(co_present, (list, tuple, set)) else set(candidates)
    if not candidates:
        return None
    latest = history[-1] if history and isinstance(history[-1], dict) else {}
    if new_user_turn:
        if latest.get("speaker") != "user" or not isinstance(latest.get("events"), list):
            return None
        candidates = [cid for cid in candidates if _heard_events(latest, cid)]
        if not candidates:
            return None
    group_events = (_group_questions(latest, candidates)
                    if new_user_turn and target is None and force is None else [])
    if group_events:
        candidates = [cid for cid in candidates if any(cid in event["witnesses"] for event in group_events)]
    goals = {cid: _goal(cast[cid], entities[cid]) for cid in candidates}
    urgency = {cid: bool(new_user_turn and any(
        _URGENT.search(event["text"]) and not _NEGATED_URGENT.search(event["text"])
        for event in _heard_events(latest, cid))) for cid in candidates}
    explicit = force if force in candidates else target if target in candidates else None
    owed = state.get("owed") if isinstance(state.get("owed"), list) else []
    owed = [cid for cid in owed if cid in candidates]
    valid_suggestion = (isinstance(suggested_action, dict) and suggested in candidates
                        and suggested_action.get(suggested) in ("reply", "ask", "silent"))
    public_question = {cid: bool(new_user_turn and any(_public_question(event)
                       for event in _heard_events(latest, cid))) for cid in candidates}
    question_suggestions = (isinstance(suggested_action, dict)
                            and any(public_question[cid] and suggested_action.get(cid) in ("reply", "ask", "silent")
                                    for cid in candidates))
    if (not explicit and not owed and not valid_suggestion and not group_events
            and not question_suggestions and not any(urgency.values())
            and all(goal == "auto" for goal in goals.values())):
        return None
    previous = latest.get("speaker") if latest.get("speaker") in candidates else None
    prior = history[-2] if len(history) > 1 and isinstance(history[-2], dict) else {}
    prior_speaker = prior.get("speaker") if prior.get("speaker") in candidates else None
    previous_in_channel = latest.get("speaker") if latest.get("speaker") in present else None
    prior_in_channel = prior.get("speaker") if prior.get("speaker") in present else None
    previous_shared = previous and all(cid == previous or _heard_events(latest, cid) for cid in candidates)
    prior_shared = prior_speaker and all(cid == prior_speaker or _heard_events(prior, cid) for cid in candidates)
    quiet = state.get("im_lang") if isinstance(state.get("im_lang"), dict) else {}
    scored = []
    for index, cid in enumerate(candidates):
        heard = _heard_events(latest, cid)
        question = any("?" in event["text"] for event in heard)
        user_silent = new_user_turn and any(_SILENT_TURN.fullmatch(event["text"]) for event in heard)
        toward = "user"
        if not new_user_turn and previous_in_channel and previous_in_channel != cid and heard:
            toward = previous_in_channel
        elif user_silent and prior_in_channel and prior_in_channel != cid and _heard_events(prior, cid):
            toward = prior_in_channel
        trust, level = _edge(pack, state, cid, toward)
        goal = goals[cid]
        mood = entities[cid].get("mood")
        mood = mood if isinstance(mood, str) and mood in _MOODS else "normal"
        if goal == "observe" and cid != force:
            action = "silent"
        elif goal == "verify" and (not new_user_turn or trust < 75 or mood in ("angry", "anxious")):
            action = "ask"
        elif goal == "engage" and level < 25 and trust < 40:
            action = "ask"
        else:
            action = "reply"
        if (goal == "auto" and cid != force
                and isinstance(suggested_action, dict)
                and suggested_action.get(cid) in ("reply", "ask", "silent")):
            action = suggested_action[cid]
        score = {"auto": 0, "protect": 2, "verify": 3, "engage": 4, "observe": -3}[goal]
        if group_events and action != "silent":
            score += 100
        score += 100 if cid == explicit else 0
        score += 30 if cid in owed else 0
        score += 12 if urgency[cid] and goal != "observe" else 0
        score += 2 if cid == suggested else 0
        if (public_question[cid] and goal == "auto" and isinstance(suggested_action, dict)
                and suggested_action.get(cid) in ("reply", "ask")):
            score += 6
        score += 2 if question else 0
        q = quiet.get(cid, 0)
        if isinstance(q, (int, float)) and not isinstance(q, bool) and math.isfinite(q):
            score += min(3, max(0, q))
        if cid == previous and previous_shared and len(candidates) > 1 and not explicit:
            score -= 10
        if (user_silent and cid == prior_speaker and prior_shared and len(candidates) > 1
                and cid not in owed and not explicit):
            score -= 10
        if mood in ("angry", "anxious") and goal == "protect":
            score += 1
        if trust < 40 and goal == "verify":
            score += 1
        reason = ("forced" if cid == force and explicit == cid else "addressed" if cid == explicit
                  else "owed" if cid in owed else "urgent" if urgency[cid] and goal != "observe" else "goal")
        result = {"speaker": cid, "action": action, "reason": reason,
                  "goal": goal, "toward": toward, "mood": mood, "trust": trust, "level": level}
        scored.append((score, -index, result))
    result = max(scored, key=lambda item: item[:2])[2]
    if group_events and result["action"] == "silent":
        result["action"] = "ask"
        result["cue"] = "group_answer"
    cid = result["speaker"]
    latest_heard = _heard_events(latest, cid)
    user_silent = new_user_turn and any(_SILENT_TURN.fullmatch(event["text"]) for event in latest_heard)
    question_events = _heard_events(prior, cid) if user_silent and prior_in_channel else latest_heard
    public_question = result["goal"] == "protect" and any(
        "?" in event["text"] and event.get("kind") == "speech"
        and any(other != cid and other != "user" for other in event["witnesses"])
        for event in question_events)
    if public_question:
        facts = state.get("hard_memory") if isinstance(state.get("hard_memory"), list) else []
        private_fact = any(
            isinstance(fact, dict) and isinstance(fact.get("known_by"), list)
            and cid in fact["known_by"] and "all" not in fact["known_by"]
            and any(other not in fact["known_by"] for other in present if other != cid)
            for fact in facts)
        private_heard = not private_fact and any(
            event.get("kind") in ("whisper", "message")
            and any(other not in event["witnesses"] for other in present if other != cid)
            for message in history[-10000:] if isinstance(message, dict) and message.get("in_context") is not False
            for event in _heard_events(message, cid))
        if private_fact or private_heard:
            result["cue"] = "protect_private"
    return result
