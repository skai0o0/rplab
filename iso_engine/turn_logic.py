"""Conservative validation of optional model-proposed user event splits."""

from __future__ import annotations

import copy
import re

from . import perception

PROMPT = (
    'Tách câu độc lập theo đúng thứ tự. Trả JSON {"events":[{"text":"...",'
    '"kind":"speech|message|whisper|thought","target_id":null}]}. '
    'Chép nguyên văn từng đoạn kèm dấu cuối, không đổi chữ hoặc tách trong trích dẫn. '
    'Chỉ đánh dấu nói nhỏ, suy nghĩ hoặc người nhận khi câu có bằng chứng rõ ràng.'
)
_MAX_TEXT = 4096
_MAX_PARTS = 20


def _parts(text):
    if not isinstance(text, str) or len(text) > _MAX_TEXT:
        return []
    opening = {'“': '”', '‘': '’', '"': '"', "'": "'"}
    quote, start, result = None, 0, []
    for index, char in enumerate(text):
        if quote:
            if char == quote:
                quote = None
        elif char in opening:
            quote = opening[char]
        elif char in '.!?;\n':
            piece = text[start:index + 1].strip()
            if piece:
                result.append(piece)
            start = index + 1
            if len(result) > _MAX_PARTS:
                return []
    if quote:
        return []
    tail = text[start:].strip()
    if tail:
        result.append(tail)
    return result if len(result) <= _MAX_PARTS else []


def needs_logic(text):
    return len(_parts(text)) >= 2


def refine(pack, events, proposal):
    """Validate a full ordered split without inventing event metadata."""
    if (not isinstance(pack, dict) or not isinstance(events, list) or len(events) != 1
            or not isinstance(events[0], dict) or not isinstance(proposal, dict)):
        return events
    source = events[0]
    kind = source.get("kind")
    if kind not in ("speech", "message") or source.get("actor_id") != "user":
        return events
    witnesses = source.get("witnesses")
    if not isinstance(witnesses, list) or not all(isinstance(cid, str) for cid in witnesses) or "user" not in witnesses:
        return events
    parts, proposed = _parts(source.get("text")), proposal.get("events")
    if len(parts) < 2 or not isinstance(proposed, list) or len(parts) != len(proposed):
        return events
    output = []
    for text, item in zip(parts, proposed):
        if not isinstance(item, dict) or item.get("text") != text:
            return events
        if perception._unquoted_move(text):
            return events
        new_kind = item.get("kind")
        if new_kind not in (kind, "whisper", "thought"):
            return events
        unquoted = perception._QUOTED.sub("", text)
        is_private = bool(perception._WHISPER.search(unquoted))
        is_thought = perception.is_thought(text)
        if (is_private and new_kind != "whisper") or (is_thought and new_kind != "thought"):
            return events
        if new_kind == "whisper" and (kind != "speech" or not is_private):
            return events
        if new_kind == "thought" and not is_thought:
            return events
        target = perception._target(pack, text, witnesses)
        claimed = item.get("target_id")
        if claimed is not None and (not isinstance(claimed, str) or claimed != target):
            return events
        if new_kind == "whisper" and not target:
            return events
        event = copy.deepcopy(source)
        event["text"], event["kind"] = text, new_kind
        event.pop("target_id", None)
        if target and new_kind != "thought":
            event["target_id"] = target
        if new_kind == "whisper":
            event["witnesses"] = [cid for cid in witnesses if cid in ("user", target)]
        elif new_kind == "thought":
            event["witnesses"] = ["user"]
        output.append(event)
    return output


def local_summary(history, viewers, *, recent=20):
    """Summarize only counts of older commonly witnessed public events."""
    if (not isinstance(history, list) or not isinstance(viewers, (list, tuple)) or not viewers
            or not all(isinstance(cid, str) and cid for cid in viewers)
            or not isinstance(recent, int) or isinstance(recent, bool) or recent < 0):
        return ""
    old = history[:-recent] if recent else history
    counts = {"speech": 0, "message": 0, "move": 0}
    viewers_set = set(viewers)
    for message in old[-10000:]:
        if not isinstance(message, dict) or message.get("in_context") is False:
            continue
        if not isinstance(message.get("events"), list):
            continue
        for event in message["events"]:
            if not isinstance(event, dict) or event.get("kind") not in ("speech", "message", "move"):
                continue
            text = event.get("text")
            if not isinstance(text, str) or re.search(r"\b(?:đính chính|hủy hẹn|huỷ hẹn|dời hẹn)\b", text, re.I):
                continue
            witnesses = event.get("witnesses")
            if (isinstance(witnesses, list) and all(isinstance(cid, str) for cid in witnesses)
                    and viewers_set.issubset(witnesses)):
                counts[event["kind"]] += 1
    labels = {"speech": "lời nói", "message": "tin nhắn", "move": "lần di chuyển"}
    parts = [f"{counts[kind]} {labels[kind]}" for kind in counts if counts[kind]]
    return "Trước đó ghi nhận " + ", ".join(parts) + " chung." if parts else ""
