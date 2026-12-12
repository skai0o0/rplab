"""Retrieve scoped evidence from a simulation's existing event history.

An utterance is evidence of what was said, not proof that its content is true.
The caller supplies one session and branch, and owns persistence.
"""

from __future__ import annotations

import math
import re
import unicodedata
from bisect import bisect_right

from .perception import is_thought, visible_history

_STOP_WORDS = frozenset(
    "a ai anh ay ban bay biet cho chi co cua da dang day di duoc em gi ha hay "
    "khong khi la lam luc minh mot nay nao nhe nhi nhu nhung oi roi sao se "
    "toi truoc va vay voi vua".split()
)
_WORDS = re.compile(r"[^\W_]+", re.UNICODE)
_QUOTES = re.compile(r'“([^”]*)”|"([^"]*)"|‘([^’]*)’|\'([^\']*)\'')
_CLAIM = re.compile(r"^([\w]+(?:\s+[\w]+){0,5})\s+là\s+([^.!?;,:“”\"‘’']{1,100})[.!]?\s*$", re.IGNORECASE)
_CORRECTION = re.compile(r"^đính\s+chính\s*:\s*(.+)$", re.IGNORECASE)
_NEGATED = re.compile(r"\b(?:không|chưa|chẳng|chả|đừng|khỏi|chớ)\b", re.IGNORECASE)
_KINDS = {"speech", "whisper", "message"}
_EXCLUDED_SPEAKERS = {"user", "nguoi_dan_truyen", "toan_canh", "narrator", "scene"}
_CLOCK_KEYS = ("mode", "year", "month", "day", "hour", "minute")


def _tokens(text):
    normalized = unicodedata.normalize("NFKD", text[:4096].casefold().replace("đ", "d"))
    normalized = "".join(c for c in normalized if not unicodedata.combining(c))
    return {word for word in _WORDS.findall(normalized)[:256]
            if len(word) >= 2 and word not in _STOP_WORDS}


def _quoted(text):
    return [next(group for group in match.groups() if group is not None).strip()
            for match in _QUOTES.finditer(text)]


def _negated_context(text):
    """Reject inferred claims from an utterance whose narration negates it."""
    return bool(_NEGATED.search(_QUOTES.sub("", text)))


def _claim(text):
    match = _CLAIM.fullmatch(text.strip())
    if not match:
        return None
    subject, value = match.group(1).strip(), match.group(2).strip()
    # Questions and negation are not positive assertions or corrections.
    if any(word in _tokens(subject + " " + value) for word in ("chua", "chang", "phai")):
        return None
    if re.search(r"\b(?:không|chưa|chẳng|phải)\b", subject + " " + value, re.IGNORECASE):
        return None
    return (" ".join(subject.casefold().split()), value.casefold())


def _direct_claim(text):
    if _negated_context(text):
        return None
    quotes = _quoted(text)
    if len(quotes) > 1:
        return None
    pieces = quotes if quotes else [text.strip()]
    found = [_claim(piece) for piece in pieces]
    found = [claim for claim in found if claim]
    return found[0] if len(found) == 1 else None


def _correction_claim(text):
    if _negated_context(text):
        return None
    quotes = _quoted(text)
    if len(quotes) > 1 or "?" in text:
        return None
    if quotes:
        context = _QUOTES.sub("", text)
        if re.search(r"\b(?:không|chưa|chẳng|chả|đừng|đâu|liệu|có|hỏi|muốn|định|thử)\b",
                     context, re.IGNORECASE):
            return None
    pieces = quotes if quotes else [text.strip()]
    found = []
    for piece in pieces:
        match = _CORRECTION.fullmatch(piece)
        claim = _claim(match.group(1)) if match else None
        if claim:
            found.append(claim)
    return found[0] if len(found) == 1 else None


def _clock(event):
    result = {}
    clock = event.get("clock")
    if isinstance(clock, dict):
        for key in _CLOCK_KEYS:
            value = clock.get(key)
            if key == "mode" and value in ("calendar", "relative"):
                result[key] = value
            elif key != "mode" and isinstance(value, int) and not isinstance(value, bool):
                result[key] = value
    return result


def _valid_id(value):
    return ((isinstance(value, int) and not isinstance(value, bool) and value >= 0)
            or (isinstance(value, str) and bool(value.strip()) and len(value) <= 128))


def _records(history):
    """Build a bounded timeline, validating relay sources before recipients."""
    records, heard = [], {}
    start = max(0, len(history) - 10000)
    for index in range(start, len(history)):
        message = history[index]
        if not isinstance(message, dict) or message.get("in_context") is False:
            continue
        speaker, turn_id, events = message.get("speaker"), message.get("turn_id"), message.get("events")
        if not isinstance(speaker, str) or not _valid_id(turn_id) or not isinstance(events, list):
            continue
        for event_index, event in enumerate(events[:100]):
            if not isinstance(event, dict) or event.get("actor_id") != speaker:
                continue
            kind, text, witnesses = event.get("kind"), event.get("text"), event.get("witnesses")
            if (not isinstance(kind, str) or kind not in _KINDS
                    or not isinstance(text, str) or not text or len(text) > 4096 or is_thought(text)
                    or not isinstance(witnesses, list) or len(witnesses) > 100
                    or not all(isinstance(w, str) and w for w in witnesses)):
                continue
            source_type, claim, basis = "direct", _direct_claim(text), (index, event_index)
            correction = _correction_claim(text) if speaker == "user" else None
            if correction:
                source_type, claim = "correction", correction
            if speaker != "user":
                if speaker in _EXCLUDED_SPEAKERS:
                    continue
                if _negated_context(text):
                    continue
                quotes = _quoted(text)
                matches = [(quote, heard[(speaker, quote)]) for quote in quotes
                           if (speaker, quote) in heard] if len(quotes) == 1 else []
                # Do not combine quotations or surrounding Writer inventions.
                if len(matches) != 1:
                    continue
                text, source = matches[0]
                # Only the matched excerpt can establish its topic. Another
                # quotation in the same user event is not part of this relay.
                source_type, claim, basis = "relay", (_correction_claim(text) or _claim(text)), source["order"]
            record = {"turn_id": turn_id, "event_index": event_index, "actor_id": speaker,
                      "kind": kind, "text": text, "clock": _clock(event),
                      "witnesses": list(witnesses), "source_type": source_type,
                      "confidence": "reported" if source_type == "relay" else "heard"}
            item = {"record": record, "claim": claim, "order": (index, event_index), "basis": basis}
            records.append(item)
            if speaker == "user":
                if _negated_context(text):
                    continue
                quotes = _quoted(text)
                if len(quotes) > 1:
                    continue
                quotes = quotes or [text.strip()]
                for witness in witnesses:
                    if witness != "user":
                        for quote in quotes:
                            if quote:
                                heard[(witness, quote)] = item
    return records


def _visible(item, viewers):
    return viewers.issubset(set(item["record"]["witnesses"]))


def _project(records, viewers):
    # Build one ordered correction index per subject for any viewer. A group
    # must avoid older evidence if even one member knows a correction.
    corrections = {}
    for item in records:
        if (item["record"]["source_type"] == "correction" and item["claim"]
                and viewers.intersection(item["record"]["witnesses"])):
            corrections.setdefault(item["claim"][0], []).append(item)
    correction_index = {}
    for subject, entries in corrections.items():
        last_value = entries[-1]["claim"][1]
        last_different = next((i for i in range(len(entries) - 1, -1, -1)
                               if entries[i]["claim"][1] != last_value), -1)
        correction_index[subject] = ([entry["order"] for entry in entries], last_value, last_different)
    projected = []
    prior_by_subject = {}
    for item in records:
        if not _visible(item, viewers):
            continue
        record = dict(item["record"])
        # The narrator of a verified relay already has the original event.
        if (len(viewers) == 1 and record["source_type"] == "relay"
                and record["actor_id"] in viewers):
            continue
        record["witnesses"] = list(record["witnesses"])
        record["clock"] = dict(record["clock"])
        claim = item["claim"]
        superseded = False
        if claim and claim[0] in correction_index:
            orders, last_value, last_different = correction_index[claim[0]]
            start = bisect_right(orders, item["basis"])
            superseded = start < len(orders) and (last_value != claim[1] or last_different >= start)
        record["status"] = "superseded" if superseded else "active"
        if record["source_type"] == "correction" and claim:
            prior = prior_by_subject.get(claim[0])
            if prior and prior["claim"][1] != claim[1]:
                source = prior["record"]
                record["supersedes"] = {"turn_id": source["turn_id"], "event_index": source["event_index"]}
        if claim and record["source_type"] in ("direct", "correction"):
            prior_by_subject[claim[0]] = item
        projected.append((item["order"], record))
    return projected


def _rank(items, query, limit):
    if not query:
        return [record for _, record in sorted(items, key=lambda item: item[0], reverse=True)[:min(limit, 20)]]
    terms = _tokens(query)
    if not terms:
        return []
    matches = [(terms & _tokens(record["text"]), order, record) for order, record in items]
    matches = [item for item in matches if item[0]]
    frequencies = {term: sum(term in item[0] for item in matches) for term in terms}
    count = len(matches)
    ranked = [(sum(1 + math.log((count + 1) / (frequencies[term] + 1)) for term in matched), order, record)
              for matched, order, record in matches]
    ranked.sort(key=lambda item: (item[0], item[1]), reverse=True)
    if ranked:
        ranked = [item for item in ranked if item[0] > ranked[0][0] / 2]
    return [item[2] for item in ranked[:min(limit, 20)]]


def _valid_limit(limit):
    return isinstance(limit, int) and not isinstance(limit, bool) and limit > 0


def inspect_memories(history, viewer, query="", *, limit=20):
    """Return accessible evidence, including superseded entries, for one NPC."""
    if (not isinstance(history, list) or not isinstance(viewer, str) or not viewer
            or not isinstance(query, str) or not _valid_limit(limit)):
        return []
    return _rank(_project(_records(history), {viewer}), query, limit)


def recall(history, viewers, query, *, recent=20, limit=5):
    """Return older active evidence accessible to all viewers, ranked locally."""
    if (not isinstance(history, list) or not isinstance(viewers, (list, tuple))
            or not viewers or not all(isinstance(v, str) and v for v in viewers)
            or not isinstance(query, str) or not _tokens(query)
            or not isinstance(recent, int) or isinstance(recent, bool) or recent < 0
            or not _valid_limit(limit)):
        return []
    viewers_set = set(viewers)
    projected = _project(_records(history), viewers_set)
    recent_indices = set()
    if recent:
        for index in range(len(history) - 1, max(-1, len(history) - 10001), -1):
            if visible_history([history[index]], list(viewers_set), trust_legacy_witnesses=False):
                recent_indices.add(index)
                if len(recent_indices) >= recent:
                    break
    candidates = [(order, record) for order, record in projected
                  if record["status"] == "active" and order[0] not in recent_indices]
    return _rank(candidates, query, limit)
