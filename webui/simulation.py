"""Visibility boundaries for the optional event-based group simulation."""

import copy
import math
from pathlib import Path
import re
import sys

import group
import rpformat

ROOT = str(Path(__file__).resolve().parent.parent)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from iso_engine import perception

WORKING_HISTORY_LIMIT = 20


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
    if output_kind(text) == "thought":
        return [speaker] if speaker in (pack.get("characters") or {}) else []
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


def output_kind(text):
    # A quoted secret inside narration of a thought is not spoken aloud.
    return "thought" if perception.is_thought(text) else "speech"


def _visible_entry(entry, viewers):
    known = entry.get("known_by")
    if known is None:
        return entry.get("visibility") != "private" and entry.get("status") != "secret"
    if not isinstance(known, list):
        return False
    return "all" in known or bool(viewers and set(viewers).issubset(set(known)))


def scoped_pack(pack, viewers):
    result = copy.deepcopy(pack)
    for entry in result.get("cast") or []:
        if isinstance(entry, dict) and (len(viewers) != 1 or entry.get("char_id") not in viewers):
            entry.pop("goal", None)
    result["lore"] = [entry for entry in result.get("lore") or [] if _visible_entry(entry, viewers)]
    opening = result.get("opening")
    if isinstance(opening, dict):
        opening["narration"] = ""
    elif opening:
        result["opening"] = ""
    return result


def writer_boundary(pack, state, decision):
    user = (state.get("entities") or {}).get("user") or {}
    locations = state.get("locations") or pack.get("locations") or {}
    channel = state.get("active_channel") or {}
    if channel.get("channel_type", "in_person") == "in_person":
        if user.get("transit"):
            place = "đang di chuyển, chưa tới điểm đích"
        else:
            place = rpformat.location_breadcrumb(locations, user.get("location_id")) or "chưa xác định"
        present = rpformat.co_located_npcs(pack, state)
        names = ", ".join(group.name_of(pack, cid) for cid in present) or "không có NPC nào"
        setting = f"Vị trí hiện tại của người chơi: {place}. NPC có mặt tại đó: {names}."
        restriction = ("Chỉ mô tả người có mặt ở vị trí này; nhắc tên một người không đưa họ tới cảnh. "
                       "Không tự chuyển địa điểm hay cho nhân vật vắng mặt xuất hiện.")
    else:
        participants = channel.get("participants") or []
        names = ", ".join(group.name_of(pack, cid) for cid in participants) or "chưa xác định"
        setting = f"Người tham gia kênh liên lạc: {names}."
        restriction = ("Chỉ cho người thuộc kênh tham gia cuộc trao đổi. Không suy ra họ đang ở cùng địa điểm "
                       "hoặc tự mô tả vị trí, người xung quanh của người khác khi thiếu bằng chứng.")
    speaker = decision.get("speaker")
    speaker_name = group.name_of(pack, speaker)
    return (
        "[RANH GIỚI CẢNH VÀ ĐIỀU NHÂN VẬT BIẾT]\n"
        f"- {setting}\n"
        f"- Góc nhìn lượt này: {speaker_name}. {restriction}\n"
        "- Chỉ khẳng định nhân vật từng có mặt, nghe, thấy hoặc biết một sự việc khi các thông tin "
        "được cung cấp trong lịch sử và ký ức của góc nhìn này chứng minh điều đó. "
        "Một câu hỏi về nơi khác không chứng minh nhân vật đã ở đó hay đã nghe chuyện. "
        "Khi thiếu bằng chứng, nhân vật có thể nói không biết, hỏi lại hoặc thừa nhận không chắc.\n"
        "- Giữ vai, cách tự xưng và cách gọi theo quy tắc xưng hô của nhân vật ở trên."
    )


def scoped_lorebooks(books, viewers):
    result = copy.deepcopy(books)
    for book in result:
        book["entries"] = [entry for entry in book.get("entries") or []
                           if ("known_by" in entry or entry.get("visibility") == "public")
                           and _visible_entry(entry, viewers)]
    return result


def visible_history(history, viewers):
    # Old whole-message witness lists cannot establish event-level visibility.
    return perception.visible_history(history, viewers, trust_legacy_witnesses=False)


def movement_before_speech(pack, state, text, channel_type):
    """Resolve a narrated movement followed by a separate speech action."""
    if channel_type != "in_person":
        return None
    narration = group._location_narration(text, channel_type).strip()
    if narration.endswith("?"):
        return None
    pieces = re.split(
        r"(?i)\s+và\s+(?=(?:(?:tôi|tui|mình|tớ)\s+)?(?:hỏi|nói|chào|gọi|nhắn|thì thầm)\b)",
        narration,
        maxsplit=1,
    )
    if len(pieces) != 2:
        return None
    return group.detect_location_change(pack, state, pieces[0] + ".", channel_type)


def movement_before_plan(pack, state, text, channel_type):
    """Detect an explicit present movement preceding a separate future plan."""
    from iso_engine import agenda
    if channel_type != "in_person" or agenda.is_planning(text):
        return None
    quotes = [match.span() for match in re.finditer(r'“[^”]*”|"[^"]*"|‘[^’]*’|\'[^\']*\'', text)]
    for match in re.finditer(r'[,;]|\b(?:và|rồi|sau đó)\b', text, re.IGNORECASE):
        if any(start <= match.start() < end for start, end in quotes):
            continue
        prefix, suffix = text[:match.start()], text[match.end():]
        if agenda.is_planning(suffix) and not agenda.is_planning(prefix):
            movement = group.detect_location_change(pack, state, prefix.strip() + ".", channel_type)
            if movement:
                return movement
    return None


def viewer_trust(pack, state, viewers):
    """Read only explicit directed trust, with authored fallback for missing values."""
    if not isinstance(viewers, (list, tuple)) or len(viewers) != 1:
        return None
    viewer = viewers[0]
    state_edges = ((state.get("relationships") or {}).get("edges") or {}).get(viewer) or {}
    pack_edges = ((pack.get("relationships") or {}).get("edges") or {}).get(viewer) or {}
    if not isinstance(state_edges, dict) or not isinstance(pack_edges, dict):
        return {}
    result = {}
    for actor in state_edges.keys() | pack_edges.keys():
        saved = state_edges.get(actor) if isinstance(state_edges.get(actor), dict) else {}
        authored = pack_edges.get(actor) if isinstance(pack_edges.get(actor), dict) else {}
        value = saved.get("trust") if "trust" in saved else authored.get("trust")
        if isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value <= 100 and math.isfinite(value):
            result[actor] = value
    return result


def context(pack, state, history, decision, viewers=None, *, recall=False):
    """Return model-visible data without unscoped summaries or private facts."""
    viewers = audience(pack, state, decision) if viewers is None else viewers
    visible = visible_history(history, viewers)
    snapshot = copy.deepcopy(state)
    background_state = snapshot.pop("background", None)
    for cid, entity in (snapshot.get("entities") or {}).items():
        if (len(viewers) != 1 or cid not in viewers) and isinstance(entity, dict):
            entity.pop("reaction_goal", None)
        if isinstance(background_state, dict) and cid != "user" and cid not in viewers and isinstance(entity, dict):
            entity.pop("activity", None)
            if entity.get("transit"):
                entity["transit"] = {"active": True}
    snapshot.pop("_simulation_recall", None)
    snapshot.pop("_simulation_recent_beliefs", None)
    snapshot.pop("_simulation_agenda", None)
    snapshot.pop("_simulation_remote_projection", None)
    snapshot.pop("_simulation_background_log", None)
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
    if (snapshot.get("active_channel") or {}).get("channel_type", "in_person") != "in_person":
        # A remote participant cannot infer either party's physical surroundings.
        snapshot["_simulation_remote_projection"] = True
        snapshot["dia_diem"] = ""
        snapshot["co_mat"] = []
        snapshot["im_lang"] = {}
        snapshot["locations"] = {}
        for entity in (snapshot.get("entities") or {}).values():
            if isinstance(entity, dict):
                entity["location_id"] = None
                entity.pop("transit", None)
                entity.pop("at_door", None)
    if recall:
        entries = (background_state or {}).get("log") if isinstance(background_state, dict) else []
        if isinstance(entries, list) and viewers:
            snapshot["_simulation_background_log"] = [{key: copy.deepcopy(item.get(key)) for key in ("text", "actor_id", "location_id", "clock")}
                for item in entries[-100:]
                if isinstance(item, dict) and isinstance(item.get("text"), str) and item.get("text").strip()
                and isinstance(item.get("witnesses"), list) and set(viewers).issubset(item["witnesses"])][-20:]
        from iso_engine import event_memory, agenda
        query = next((m.get("content", "") for m in reversed(visible)
                      if m.get("speaker") == "user"), "")
        trust = viewer_trust(pack, state, viewers)
        plans, superseded_bases = agenda.writer_context(history, viewers, state.get("clock") or {}, limit=5)
        recalled, recent_beliefs = event_memory.memory_context(
            history, viewers, query, recent=WORKING_HISTORY_LIMIT, trust=trust, recall_limit=5, recent_limit=5,
            superseded_bases=superseded_bases)
        snapshot["_simulation_recall"] = recalled
        snapshot["_simulation_recent_beliefs"] = recent_beliefs
        snapshot["_simulation_agenda"] = plans
        visible = visible[-WORKING_HISTORY_LIMIT:]
    return snapshot, visible


def merge_state(full_state, scoped_after, private_witnesses=None):
    """Retain facts and summaries omitted from the model's state snapshot."""
    result = copy.deepcopy(scoped_after)
    for cid, original in (full_state.get("entities") or {}).items():
        entity = (result.get("entities") or {}).get(cid)
        if isinstance(original, dict) and isinstance(entity, dict):
            if "reaction_goal" in original:
                entity["reaction_goal"] = copy.deepcopy(original["reaction_goal"])
            else:
                entity.pop("reaction_goal", None)
            if isinstance(full_state.get("background"), dict):
                for field in ("activity", "transit"):
                    if field in original:
                        entity[field] = copy.deepcopy(original[field])
                    else:
                        entity.pop(field, None)
    result.pop("_simulation_recall", None)
    result.pop("_simulation_recent_beliefs", None)
    result.pop("_simulation_agenda", None)
    result.pop("_simulation_background_log", None)
    if "background" in full_state:
        result["background"] = copy.deepcopy(full_state["background"])
    else:
        result.pop("background", None)
    if result.pop("_simulation_remote_projection", False):
        result["locations"] = copy.deepcopy(full_state.get("locations") or {})
        for cid, entity in (result.get("entities") or {}).items():
            original = (full_state.get("entities") or {}).get(cid) or {}
            for field in ("location_id", "transit", "at_door"):
                if field in original:
                    entity[field] = copy.deepcopy(original[field])
                else:
                    entity.pop(field, None)
        for field in ("dia_diem", "co_mat", "im_lang"):
            if field in full_state:
                result[field] = copy.deepcopy(full_state[field])
            else:
                result.pop(field, None)
    # A generated reply is testimony. It cannot alter authoritative facts.
    result["hard_memory"] = copy.deepcopy(full_state.get("hard_memory") or [])
    if private_witnesses is not None:
        result["active_channel"] = copy.deepcopy(full_state.get("active_channel") or {})
    for key in ("story_arc", "recent_scenes", "summarized_upto", "tom_tat", "tom_tat_upto"):
        if key in full_state:
            result[key] = copy.deepcopy(full_state[key])
        else:
            result.pop(key, None)
    return result
