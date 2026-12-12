"""Recall permitted player events with local keyword matching.

Results are evidence of what was said, not verified facts about the world.
The caller owns session and branch selection and supplies only that history.
"""

from __future__ import annotations

import math
import re
import unicodedata

from .perception import visible_history


_STOP_WORDS = frozenset(
    "a ai anh ay ban bay biet cho chi co cua da dang day di duoc em gi ha hay "
    "khong khi la lam luc minh mot nay nao nhe nhi nhu nhung oi roi sao se "
    "toi truoc va vay voi vua".split()
)
_WORDS = re.compile(r"[^\W_]+", re.UNICODE)
_KINDS = {"speech", "whisper", "message"}
_CLOCK_KEYS = ("mode", "year", "month", "day", "hour", "minute")


def _tokens(text: str) -> set[str]:
    normalized = unicodedata.normalize("NFKD", text[:4096].casefold().replace("đ", "d"))
    normalized = "".join(c for c in normalized if not unicodedata.combining(c))
    return {word for word in _WORDS.findall(normalized)[:256]
            if len(word) >= 2 and word not in _STOP_WORDS}


def recall(history, viewers, query, *, recent=20, limit=5):
    """Return relevant older player utterances visible to every viewer.

    Only explicit witnesses may retrieve content. Recent counts projected
    messages, including observation-only messages. Invalid input fails closed.
    """
    if (not isinstance(history, list) or not isinstance(viewers, (list, tuple))
            or not viewers or not all(isinstance(v, str) and v for v in viewers)
            or not isinstance(query, str) or not isinstance(recent, int) or isinstance(recent, bool)
            or recent < 0 or not isinstance(limit, int) or isinstance(limit, bool) or limit <= 0):
        return []
    terms = _tokens(query)
    if not terms:
        return []
    viewers_set = set(viewers)
    candidates = []
    visible_count = 0
    # Bound scanning and result size without changing or persisting the source.
    for index in range(len(history) - 1, max(-1, len(history) - 10001), -1):
        message = history[index]
        if not isinstance(message, dict) or message.get("in_context") is False:
            continue
        if visible_history([message], list(viewers_set), trust_legacy_witnesses=False):
            visible_count += 1
            if visible_count <= recent:
                continue
        else:
            continue
        turn_id = message.get("turn_id")
        valid_id = ((isinstance(turn_id, int) and not isinstance(turn_id, bool) and turn_id >= 0)
                    or (isinstance(turn_id, str) and bool(turn_id.strip()) and len(turn_id) <= 128))
        events = message.get("events")
        if message.get("speaker") != "user" or not valid_id or not isinstance(events, list):
            continue
        for event_index, event in enumerate(events[:100]):
            if (not isinstance(event, dict) or event.get("actor_id") != "user"
                    or not isinstance(event.get("kind"), str) or event["kind"] not in _KINDS):
                continue
            text = event.get("text")
            witnesses = event.get("witnesses")
            if (not isinstance(text, str) or not text or len(text) > 4096
                    or not isinstance(witnesses, list) or len(witnesses) > 100
                    or not all(isinstance(w, str) and w for w in witnesses)
                    or not viewers_set.issubset(set(witnesses))):
                continue
            matched = terms & _tokens(text)
            if not matched:
                continue
            source_clock = event.get("clock")
            clock = {}
            if isinstance(source_clock, dict):
                for key in _CLOCK_KEYS:
                    value = source_clock.get(key)
                    if key == "mode" and value in ("calendar", "relative"):
                        clock[key] = value
                    elif key != "mode" and isinstance(value, int) and not isinstance(value, bool):
                        clock[key] = value
            result = {"turn_id": turn_id, "event_index": event_index, "actor_id": "user",
                      "kind": event["kind"], "text": text, "clock": clock,
                      "witnesses": list(witnesses)}
            candidates.append((matched, index, event_index, result))
    # Weight uncommon query terms more strongly so frequent names do not
    # dominate a specific topic. Count only events the viewers can access.
    frequencies = {term: sum(term in candidate[0] for candidate in candidates) for term in terms}
    count = len(candidates)
    candidates = [
        (sum(1 + math.log((count + 1) / (frequencies[term] + 1)) for term in matched),
         index, event_index, result)
        for matched, index, event_index, result in candidates
    ]
    candidates.sort(key=lambda item: item[:3], reverse=True)
    # Drop substantially weaker matches when a clearly stronger match exists.
    if candidates:
        candidates = [candidate for candidate in candidates if candidate[0] > candidates[0][0] / 2]
    return [candidate[3] for candidate in candidates[:min(limit, 20)]]
