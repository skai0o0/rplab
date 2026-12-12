"""Conservative event and history visibility for the world simulator trial."""

from __future__ import annotations

import copy
import re
from typing import Any


_QUOTED = re.compile(r'''“[^”]*”|"[^"]*"|‘[^’]*’|'[^']*' ''', re.VERBOSE)
_MOVE = re.compile(r'\b(?:đi|bước|chạy|rời|di chuyển)\s+(?:đến|tới|về|sang|ra|vào)\b', re.IGNORECASE)
_WHISPER = re.compile(r'\b(?:thì thầm|nói (?:rất )?nhỏ|nói khẽ|nói thầm|nói riêng|ghé tai|kề tai|rỉ tai)\b', re.IGNORECASE)
_THOUGHT = re.compile(r'\b(?:nghĩ thầm|thầm nghĩ|tự nhủ|trong đầu)\b', re.IGNORECASE)
_SPEECH_AFTER_MOVE = re.compile(
    r'(?:[,;]\s*|\s+(?:và|rồi|sau đó)\s+|\s+)(?=(?:(?:tôi|mình)\s+)?'
    r'(?:chào|nói|gọi|hỏi|thì thầm|ghé tai|kề tai|nhắn|nghĩ|tự nhủ)\b)',
    re.IGNORECASE,
)
# A bare "hẹn" is also part of destinations such as "điểm hẹn". Only
# split it as a new utterance when a clause separator makes that explicit.
_APPOINTMENT_AFTER_MOVE = re.compile(
    r'(?:[,;]\s*|\s+(?:và|rồi|sau đó)\s+)(?=(?:(?:tôi|mình)\s+)?hẹn\b)',
    re.IGNORECASE,
)


def _location(state: dict[str, Any]) -> str | None:
    user = (state.get("entities") or {}).get("user") or {}
    if user.get("transit"):
        return None
    value = user.get("location_id")
    return value if isinstance(value, str) and value else None


def _present(pack: dict[str, Any], state: dict[str, Any], location: str | None) -> list[str]:
    if location is None:
        return []
    entities = state.get("entities") or {}
    result = []
    for member in pack.get("cast") or []:
        cid = member.get("char_id") if isinstance(member, dict) else None
        entity = entities.get(cid) if cid else None
        if (isinstance(entity, dict) and entity.get("location_id") == location
                and not entity.get("at_door") and not entity.get("transit")):
            result.append(cid)
    return list(dict.fromkeys(result))


def _target(pack: dict[str, Any], text: str, allowed: list[str]) -> str | None:
    text = _QUOTED.sub("", text)
    matches = []
    characters = pack.get("characters") or {}
    for cid in characters:
        character = characters.get(cid) or {}
        meta = character.get("meta") or {}
        name = meta.get("name") or ""
        aliases = [cid, name, *name.split()[-1:], *(meta.get("aliases") or [])]
        if any(isinstance(alias, str) and len(alias) >= 2 and
               re.search(r'(?<!\w)' + re.escape(alias) + r'(?!\w)', text, re.IGNORECASE)
               for alias in aliases):
            matches.append(cid)
    return matches[0] if len(matches) == 1 and matches[0] in allowed else None


def _unquoted_move(text: str) -> re.Match[str] | None:
    quoted = [match.span() for match in _QUOTED.finditer(text)]
    return next((match for match in _MOVE.finditer(text)
                 if not any(start <= match.start() < end for start, end in quoted)), None)


def _trim(text: str) -> str:
    return re.sub(r'(?:[,;\s]+(?:rồi|sau đó))\s*$', '', text.strip(), flags=re.IGNORECASE).strip(' ,;')


def is_thought(text: str) -> bool:
    """Recognize a narrated private thought, ignoring words inside quotes."""
    return isinstance(text, str) and bool(_THOUGHT.search(_QUOTED.sub("", text)))


def build_events(pack: dict[str, Any], before: dict[str, Any], after: dict[str, Any],
                 text: str, decision: dict[str, Any]) -> list[dict[str, Any]]:
    """Split a user turn into events using only locations established by the caller."""
    text = str(text or "").strip()
    if not text:
        return []
    start = _location(before)
    in_transit = decision.get("move_status") == "in_transit" or bool(
        (((after.get("entities") or {}).get("user") or {}).get("transit")))
    finish = None if in_transit else _location(after)
    destination = decision.get("user_move_to")
    moved = isinstance(destination, str) and destination not in ("", "stay") and (
        in_transit or (finish is not None and finish != start))
    move_match = _unquoted_move(text) if moved else None
    active_channel = after.get("active_channel") or before.get("active_channel") or {}
    channel = active_channel.get("channel_type", "in_person")
    participants = active_channel.get("participants") or []
    cast_ids = {item.get("char_id") for item in pack.get("cast") or [] if isinstance(item, dict)}
    companions = [cid for cid in decision.get("moving_companions") or [] if cid in cast_ids]
    events: list[dict[str, Any]] = []

    def add(fragment: str, state: dict[str, Any], location: str | None, *, movement: bool = False) -> None:
        fragment = _trim(fragment)
        if not fragment:
            return
        present = companions if in_transit and state is after else _present(pack, state, location)
        action = _QUOTED.sub("", fragment)
        if movement:
            kind = "move"
        elif is_thought(fragment):
            kind = "thought"
        elif channel != "in_person":
            kind = "message"
        elif _WHISPER.search(action):
            kind = "whisper"
        else:
            kind = "speech"
        if kind == "thought":
            witnesses, observers, target = ["user"], [], None
        elif kind == "message":
            witnesses = ["user"] + [cid for cid in participants if cid in cast_ids]
            observers, target = [], _target(pack, fragment, witnesses[1:])
        elif kind == "whisper":
            target = _target(pack, fragment, present)
            witnesses = ["user"] + ([target] if target else [])
            observers = [cid for cid in present if cid != target]
        else:
            witnesses = ["user"] + list(present)
            observers, target = [], _target(pack, fragment, present)
        event = {"kind": kind, "text": fragment, "location_id": location,
                 "clock": copy.deepcopy(state.get("clock") or {}),
                 "witnesses": list(dict.fromkeys(witnesses)), "observers": observers,
                 "actor_id": "user"}
        if target:
            event["target_id"] = target
        if movement:
            event["destination_id"] = destination
        events.append(event)

    if move_match:
        tail = text[move_match.start():]
        boundary = _SPEECH_AFTER_MOVE.search(tail)
        appointment = _APPOINTMENT_AFTER_MOVE.search(tail)
        punctuation = re.search(r'[.!?](?=\s|$)', tail)
        cut = min([m.start() for m in (boundary, appointment, punctuation) if m] or [len(tail)])
        if punctuation and cut == punctuation.start():
            cut += 1
        prefix = text[:move_match.start()]
        if not re.fullmatch(r'\s*\*?(?:tôi|mình|ta|tớ|em|anh|chị)\s*', prefix, re.IGNORECASE):
            add(prefix, before, start)
        # Movement describes the action only. The source fragment can contain
        # speech we could not safely separate, so never broadcast it as text.
        add("Di chuyển", before, start, movement=True)
        remainder = tail[cut:].strip(' ,;')
        remainder = re.sub(r'^(?:và|rồi|sau đó)\s+', '', remainder, flags=re.IGNORECASE)
        add(remainder, after, finish)
    else:
        # An ambiguous boundary must not reveal the whole text to the destination.
        add(text, before, start)
        if moved and events:
            events[0]["witnesses"] = ["user"]
            events[0]["observers"] = []
            events[0].pop("target_id", None)
    return events


def visible_history(history: list[dict[str, Any]], speaker_ids: list[str], *,
                    trust_legacy_witnesses: bool = True) -> list[dict[str, Any]]:
    """Project history to text jointly visible to all requested NPC speakers."""
    speakers = set(speaker_ids or [])
    result = []

    def allowed(item: dict[str, Any], author: str | None) -> bool:
        if not speakers:
            return item.get("visibility") == "public"
        witnesses = item.get("witnesses")
        known = set(witnesses) if isinstance(witnesses, list) and all(isinstance(w, str) for w in witnesses) else set()
        return all(cid == author or cid in known for cid in speakers)

    for message in history or []:
        if not isinstance(message, dict) or message.get("in_context") is False:
            continue
        author = message.get("speaker")
        if not isinstance(author, str):
            continue
        if "events" in message:
            events = message.get("events")
            if not isinstance(events, list):
                continue
            pieces = []
            for event in events:
                if not isinstance(event, dict) or not isinstance(event.get("text"), str):
                    continue
                if (not trust_legacy_witnesses
                        and (event.get("kind") == "thought" or is_thought(event["text"]))):
                    actor = event.get("actor_id") or author
                    if speakers and all(cid == actor for cid in speakers):
                        pieces.append(event["text"])
                    continue
                if allowed(event, event.get("actor_id") or author):
                    pieces.append(event["text"])
                    continue
                # An observer can see the gesture, but cannot hear its content.
                # For a group view, everyone must either hear or see it, and
                # the shared projection is limited to the least detailed view.
                witnesses, observers = event.get("witnesses"), event.get("observers")
                if (speakers and event.get("kind") == "whisper"
                        and isinstance(witnesses, list) and isinstance(observers, list)
                        and all(isinstance(cid, str) for cid in witnesses + observers)
                        and speakers.issubset(set(witnesses) | set(observers))):
                    pieces.append("Có người ghé lại nói nhỏ, không nghe rõ nội dung.")
            content = " ".join(piece for piece in pieces if piece)
        else:
            visibility_item = message
            if not trust_legacy_witnesses:
                visibility_item = {key: value for key, value in message.items() if key != "witnesses"}
            private_thought = not trust_legacy_witnesses and is_thought(message.get("content"))
            content = message.get("content") if (allowed(visibility_item, author)
                       and (not private_thought or bool(speakers) and speakers == {author})) else None
        if isinstance(content, str) and content:
            projected = {"speaker": author, "content": content}
            turn_id = message.get("turn_id")
            if isinstance(turn_id, (str, int)) and not isinstance(turn_id, bool):
                projected["turn_id"] = turn_id
            if isinstance(message.get("channel_type"), str):
                projected["channel_type"] = message["channel_type"]
            if (trust_legacy_witnesses and "events" not in message
                    and isinstance(message.get("witnesses"), list)):
                witnesses = message["witnesses"]
                if all(isinstance(witness, str) for witness in witnesses):
                    projected["witnesses"] = list(witnesses)
            result.append(projected)
    return result
