"""Visibility boundaries for the optional event-based group simulation."""

import copy
from pathlib import Path
import re
import sys

import group

ROOT = str(Path(__file__).resolve().parent.parent)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from iso_engine import perception


def enabled(state):
    return state.get("simulation_enabled") is True


def audience(pack, state, decision):
    characters = pack.get("characters") or {}
    speaker = decision.get("speaker")
    if speaker in characters:
        return [speaker]
    if speaker == group.SCENE_SPEAKER:
        return [cid for cid in (state.get("active_channel") or {}).get("participants", []) if cid in characters]
    return []


def output_witnesses(pack, state, speaker, text, history):
    participants = (state.get("active_channel") or {}).get("participants") or []
    is_private = bool(re.search(r"\b(?:thì thầm|nói nhỏ|nói khẽ|ghé tai|kề tai)\b", text, re.IGNORECASE))
    if speaker in (pack.get("characters") or {}):
        for message in reversed(history):
            if message.get("speaker") != "user":
                continue
            visible = [event for event in message.get("events") or []
                       if speaker in (event.get("witnesses") or [])]
            if visible:
                is_private = is_private or (visible[-1].get("kind") == "whisper"
                                             and visible[-1].get("target_id") == speaker)
            break
    if is_private:
        return list(dict.fromkeys(["user"] + ([speaker] if speaker in (pack.get("characters") or {}) else [])))
    return list(dict.fromkeys(["user"] + list(participants)))


def _visible_entry(entry, viewers):
    known = entry.get("known_by")
    if known is None:
        return entry.get("visibility") != "private" and entry.get("status") != "secret"
    if not isinstance(known, list):
        return False
    return "all" in known or bool(viewers and set(viewers).issubset(set(known)))


def scoped_pack(pack, viewers):
    result = copy.deepcopy(pack)
    result["lore"] = [entry for entry in result.get("lore") or [] if _visible_entry(entry, viewers)]
    return result


def scoped_lorebooks(books, viewers):
    result = copy.deepcopy(books)
    for book in result:
        book["entries"] = [entry for entry in book.get("entries") or []
                           if ("known_by" in entry or entry.get("visibility") == "public")
                           and _visible_entry(entry, viewers)]
    return result


def visible_history(history, viewers):
    # Old whole-message witness lists cannot establish event-level visibility.
    entries = []
    for message in history:
        if not isinstance(message, dict) or "events" in message:
            entries.append(message)
        else:
            entries.append({key: value for key, value in message.items() if key != "witnesses"})
    return perception.visible_history(entries, viewers)


def context(pack, state, history, decision, viewers=None):
    """Return model-visible data without unscoped summaries or private facts."""
    viewers = audience(pack, state, decision) if viewers is None else viewers
    visible = visible_history(history, viewers)
    snapshot = copy.deepcopy(state)
    snapshot["story_arc"] = ""
    snapshot["recent_scenes"] = []
    snapshot["summarized_upto"] = 0
    snapshot["tom_tat"] = ""
    snapshot["tom_tat_upto"] = 0
    snapshot["hard_memory"] = [
        fact for fact in snapshot.get("hard_memory") or []
        if "all" in (fact.get("known_by") or [])
        or (viewers and set(viewers).issubset(set(fact.get("known_by") or [])))
    ]
    return snapshot, visible


def merge_state(full_state, scoped_before, scoped_after, private_witnesses=None):
    """Retain facts and summaries omitted from the model's state snapshot."""
    result = copy.deepcopy(scoped_after)
    visible_ids = {fact.get("id") for fact in scoped_before.get("hard_memory") or []}
    scoped_facts = {fact.get("id"): copy.deepcopy(fact) for fact in scoped_after.get("hard_memory") or []}
    result["hard_memory"] = [
        scoped_facts.pop(fact.get("id"), copy.deepcopy(fact)) if fact.get("id") in visible_ids else copy.deepcopy(fact)
        for fact in full_state.get("hard_memory") or []
    ] + list(scoped_facts.values())
    if private_witnesses is not None:
        previous = {fact.get("id"): fact for fact in full_state.get("hard_memory") or []}
        for fact in result["hard_memory"]:
            prior_known = (previous.get(fact.get("id")) or {}).get("known_by") or []
            if "all" in prior_known:
                fact["known_by"] = list(prior_known)
            else:
                permitted = set(prior_known) | set(private_witnesses)
                fact["known_by"] = [cid for cid in (fact.get("known_by") or []) if cid in permitted]
        result["active_channel"] = copy.deepcopy(full_state.get("active_channel") or {})
    for key in ("story_arc", "recent_scenes", "summarized_upto", "tom_tat", "tom_tat_upto"):
        if key in full_state:
            result[key] = copy.deepcopy(full_state[key])
        else:
            result.pop(key, None)
    return result
