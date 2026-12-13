"""Active Interaction Frame, Continuity Question Pool, Vocative Resolver, and Physical Validator."""

from __future__ import annotations

import copy
import re
from typing import Any

from rplab.domains import pools, presence, spatial, time_engine
from .embeddings import HybridRetriever, OpenRouterEmbedder

_QUOTED_RE = re.compile(r'“[^”]*”|"[^"]*"|‘[^’]*’|\'[^\']*\'')
_THOUGHT_RE = re.compile(r"\b(?:nghĩ thầm|thầm nghĩ|tự nhủ|trong đầu)\b", re.I)
_WHISPER_RE = re.compile(r"\b(?:thì thầm|nói (?:rất )?nhỏ|nói khẽ|nói thầm|nói riêng|ghé tai|kề tai|rỉ tai)\b", re.I)
_NOTE_RE = re.compile(
    r"\b(?:mẩu\s+giấy|tờ\s+giấy|viết\s+(?:lên|vào|ra)\s+(?:sổ|giấy)|ghi\s+(?:vào|lên|ra)\s+(?:giấy|sổ)|"
    r"đẩy\s+(?:mẩu\s+)?giấy|chuyền\s+(?:mẩu\s+)?giấy|nhét\s+(?:mẩu\s+)?giấy|đưa\s+(?:mẩu\s+)?giấy|ghi\s+chú)\b",
    re.I,
)
_SIGNAL_RE = re.compile(
    r"\b(?:nháy\s+mắt|đá\s+mắt|hất\s+hàm|nhướn\s+mày|ra\s+hiệu|ra\s+dấu|bấu\s+nhẹ|"
    r"huých\s+tay|hích\s+vai|đá\s+chân\s+dưới\s+bàn|(?:khẽ\s+)?chạm(?:\s+nhẹ)?[^.!?\n]{0,18}dưới\s+bàn)\b",
    re.I,
)
_SCREEN_RE = re.compile(
    r"\b(?:đưa\s+màn\s+hình|chìa\s+điện\s+thoại|giơ\s+điện\s+thoại|"
    r"cho\s+[^.!?\n]{0,25}\s+xem\s+(?:màn\s+hình|điện\s+thoại|tin\s+nhắn)|"
    r"nghiêng\s+điện\s+thoại|quay\s+laptop|xoay\s+màn\s+hình)\b",
    re.I,
)
_SPEAKERPHONE_RE = re.compile(r"\b(?:bật\s+loa\s+ngoài|mở\s+loa\s+ngoài|để\s+loa\s+ngoài|loa\s+ngoài)\b", re.I)
_VIDEO_CALL_RE = re.compile(r"\b(?:gọi\s+video|video\s+call|facetime|bật\s+cam\s+gọi|gọi\s+có\s+hình)\b", re.I)
_VOICE_CALL_RE = re.compile(r"\b(?:gọi\s+điện(?:\s+thoại)?|gọi\s+thoại|bấm\s+gọi|nhấc\s+máy|bắt\s+máy|nghe\s+máy|call\s+cho|alo)\b", re.I)
_EAVESDROP_RE = re.compile(r"\b(?:nghe\s+lén|áp\s+tai\s+vào\s+cửa|đứng\s+nép\s+nghe|nghe\s+trộm)\b", re.I)
_INTIMATE_RE = re.compile(r"\b(?:chốt\s+cửa|kéo\s+rèm|khóa\s+cửa|kéo\s+vào\s+góc\s+khuất|hôn\s+sâu|đè\s+xuống)\b", re.I)
_DOOR_RE = re.compile(r"\b(?:gõ\s+cửa|qua\s+cửa|ngoài\s+cửa|cánh\s+cửa|vọng\s+qua\s+cửa)\b", re.I)
_PUBLIC_EXIT_RE = re.compile(
    r"\b(?:quay\s+lại\s+bàn|quay\s+ra\s+nói|quay\s+sang\s+nói(?:\s+to)?|nhìn\s+lên\s+nói|"
    r"nói\s+to|nói\s+lớn|hỏi\s+lớn|hỏi\s+cả|gọi\s+cả|cất\s+điện\s+thoại|đặt\s+điện\s+thoại\s+xuống|"
    r"bỏ\s+điện\s+thoại\s+xuống|úp\s+điện\s+thoại|tắt\s+màn\s+hình|khóa\s+máy|ngừng\s+nhắn|"
    r"ngẩng\s+lên|cúp\s+máy|tắt\s+máy|ngắt\s+cuộc\s+gọi|mở\s+cửa\s+ra)\b",
    re.I,
)
_GROUP_TEXT_RE = re.compile(
    r"\b(?:nhắn(?:\s+tin)?\s+(?:vào|lên|trong|trên)\s+(?:nhóm|group)|nhắn\s+(?:nhóm|group)|"
    r"gửi(?:\s+tin(?:\s+nhắn)?)?\s+(?:vào|lên|trong)\s+(?:nhóm|group)|"
    r"chat\s+nhóm|(?:trong|vào|trên)\s+(?:nhóm|group)\s+chat)\b",
    re.I,
)
_DM_RE = re.compile(
    r"\b(?:nhắn\s+riêng|nhắn\s+tin(?:\s+(?:riêng|cho|với|bảo|hỏi|nói|lại|qua|sang))?|"
    r"nhắn\s+(?:cho|với|zalo|mess(?:enger)?|qua\s+(?:điện\s+thoại|zalo|mess(?:enger)?|tin\s+nhắn)|vào\s+máy)|"
    r"gửi\s+tin(?:\s+nhắn)?(?:\s+riêng)?|chat\s+riêng|gửi\s+(?:ib|mess)|inbox|"
    r"nt\s+(?:cho|riêng|với)|(?:mở|bấm|cầm)\s+điện\s+thoại\s+(?:nhắn|gửi\s+tin|rep)|"
    r"(?:rep(?:ly)?|trả\s+lời)\s+tin(?:\s+nhắn)?)\b",
    re.I,
)
_DM_PREFIX_RE = re.compile(
    r"\b(?:nhắn(?:\s+tin)?(?:\s+riêng)?(?:\s+(?:zalo|mess(?:enger)?|qua\s+(?:zalo|mess(?:enger)?|điện\s+thoại)))?|"
    r"gửi\s+tin(?:\s+nhắn)?(?:\s+riêng)?|chat\s+riêng|nt|ib|inbox|rep(?:ly)?)\s+"
    r"(?:(?:cho|riêng|với|lại|tới|đến|qua|sang|bảo|hỏi)\s+){0,2}"
    r"(?:(?:bà|ông|anh|chị|em|bạn|cậu|thằng|con)\s+)?@?",
    re.I,
)
_AUDIENCE_PHRASE_RE = re.compile(
    r"(?:để\s+)?(?:cho|trước\s+mặt)\s+[^.!?\n]{1,40}?\b(?:coi|xem|thấy|nghe|biết|tức|ghen|chú\s*ý)\b",
    re.I,
)
_GROUP_ADDR_RE = re.compile(
    r"\b(?:mọi người|cả nhóm|cả phòng|các bạn|các cậu|cả nhà|tất cả|mấy đứa|mấy ông|mấy bà|anh em|các em|everyone|everybody|all of you)\b",
    re.I,
)
_GROUP_3P_BEFORE_RE = re.compile(r"(?:trước\s+mặt|đừng\s+để|giữa|bởi|như)\s+$", re.I)
_GROUP_3P_AFTER_RE = re.compile(r"^\s+(?:trong\s+lớp|ngoài\s+kia|ở\s+ngoài|đồn|nói\s+rằng|biết\s+rằng)\b", re.I)
_MULTI_SUBGROUP_RE = re.compile(r"\b(?:hai đứa|ba đứa|mấy đứa|kéo nhau)\b", re.I)
_SUBGROUP_CUES_RE = re.compile(r"\b(?:kéo ra góc|ra ban công|hai đứa|ba đứa|mấy đứa)\b", re.I)

_CONTINUITY_CHOICES: dict[str, str] = {
    "continue": "Tiếp diễn trạng thái tương tác hiện tại (giữ nguyên frame và đối tượng).",
    "exit_to_default": "Thoát trạng thái hiện tại, quay về kênh/trạng thái mặc định của phòng.",
    "switch_state": "Chuyển sang một trạng thái tương tác mới trong tập ứng viên.",
    "split_events": "Một lượt có nhiều đoạn thuộc các trạng thái hoặc đối tượng khác nhau.",
}

_TIME_CONTINUITY_CHOICES: dict[str, str] = {
    "simultaneous": "Diễn ra tức thời / song song (+0 phút).",
    "sequential": "Diễn ra kế tiếp ngay sau lượt trước (+thời lượng hành động trong [min, max]).",
    "ongoing_activity": "Tiếp tục hoạt động đang làm dở ở lượt trước.",
    "time_skip": "Người chơi chủ động tua cảnh tới mốc giờ/buổi mới.",
    "future_mention_only": "Mốc giờ chỉ là lời hẹn/kể tương lai — không tua đồng hồ hiện tại.",
}

_SPATIAL_CONTINUITY_CHOICES: dict[str, str] = {
    "stay_same_spot": "Đứng yên tại vị trí và sub-zone hiện tại.",
    "move_subzone": "Đổi góc/vùng đứng trong cùng phòng (vd ra góc phòng, lại bàn chung).",
    "approach_door": "Tiến tới ngưỡng cửa hoặc tương tác qua cửa.",
    "depart_in_transit": "Bắt đầu di chuyển sang nơi khác (chưa tới đích).",
    "continue_transit": "Đang đi tiếp trên đường.",
    "arrive": "Đã bước tới địa điểm mới.",
    "create_place": "Mở rộng hoặc rẽ sang địa điểm mới liên kết với địa điểm hiện tại.",
}


def _strip_quotes(text: str) -> str:
    return _QUOTED_RE.sub(" ", str(text or ""))


def _char_aliases(pack: dict, cid: str) -> list[str]:
    char = (pack.get("characters") or {}).get(cid) or {}
    meta = char.get("meta") or {}
    name = str(meta.get("name") or "").strip()
    parts = [p for p in name.split() if len(p) >= 2]
    aliases = [cid, name]
    if parts:
        aliases.append(parts[-1])
    for al in meta.get("aliases") or []:
        if isinstance(al, str) and len(al.strip()) >= 2:
            aliases.append(al.strip())
    return list(dict.fromkeys(a for a in aliases if a))


def _find_names(pack: dict, text: str, allowed_ids: list[str] | set[str]) -> list[str]:
    """Return unique character IDs matched in `text` ordered by first appearance."""
    hits: list[tuple[int, str]] = []
    allowed = list(allowed_ids)
    for cid in allowed:
        best_pos: int | None = None
        for alias in _char_aliases(pack, cid):
            m = re.search(r"(?<!\w)" + re.escape(alias) + r"(?!\w)", text, re.I)
            if m and (best_pos is None or m.start() < best_pos):
                best_pos = m.start()
        if best_pos is not None:
            hits.append((best_pos, cid))
    hits.sort(key=lambda item: item[0])
    return list(dict.fromkeys(cid for _, cid in hits))


def resolve_vocative_addressees(
    pack: dict,
    text: str,
    allowed_ids: list[str] | set[str],
) -> list[str]:
    """Identify directly addressed NPCs both outside narration and inside opening quotes.

    Examples:
      - '"Bình ơi, vậy ai thích bà Ngân nhỉ?"' -> ['nguyen_thanh_binh'] (ignores 3rd-person Ngân)
      - 'Bình ơi, vậy ai thích bà Ngân nhỉ?'   -> ['nguyen_thanh_binh']
      - '*thì thầm với Bình* "Bà Ngân kìa"'   -> ['nguyen_thanh_binh']
      - '"Ủa vậy ai thích bà Ngân? Hiển á?"'  -> [] (both are 3rd-person mentions)
    """
    raw = str(text or "").strip()
    if not raw:
        return []
    allowed = [cid for cid in allowed_ids if cid != "user"]
    if not allowed:
        return []

    # 1. Explicit @mentions anywhere
    explicit: list[str] = []
    for m in re.finditer(r"@([^\s,.;:!?\"“”'’]+)", raw):
        matched = _find_names(pack, m.group(1), allowed)
        explicit.extend(matched)

    # 2. Direct target references in unquoted narration (skip when plain unquoted speech already has a vocative)
    has_quotes = bool(_QUOTED_RE.search(raw))
    unquoted = _strip_quotes(raw).strip()

    # 3. Leading vocative at the start of text OR inside each quoted dialogue span
    #    e.g. '"Bình ơi, ..."' or '"Ê Bình, ..."' or 'Bình ơi, ...'
    vocative_hits: list[str] = []
    raw_spans = [raw]
    for qm in _QUOTED_RE.finditer(raw):
        inner = qm.group(0)[1:-1].strip()
        if inner:
            raw_spans.append(inner)
    spans: list[str] = []
    for sp in raw_spans:
        spans.append(sp)
        for seg in re.split(r"[.!?\n]+", sp):
            seg = seg.strip()
            if seg and seg != sp:
                spans.append(seg)
    for span in spans:
        # Strip leading quotes/punctuation/filler particles ("Ê ", "Này ", "Ủa ")
        cleaned = re.sub(r'^[\s"“\'‘*—-]+', "", span)
        cleaned = re.sub(r'^(?:ê|này|nè|ơi|ủa)\b[\s,]*', "", cleaned, flags=re.I)
        for cid in allowed:
            for alias in sorted(_char_aliases(pack, cid), key=len, reverse=True):
                pat = (
                    r"^" + re.escape(alias)
                    + r"(?:\s+ơi\b|\s*[,:;!]|\s+(?:này|nè|à|ạ|nhé|nha)\b(?:\s*[,:;!?])?|\s+có\b)"
                )
                greet_pat = (
                    r"\b(?:chào|tạm\s+biệt|bai|bye)\s+" + re.escape(alias) + r"(?!\w)"
                )
                if re.match(pat, cleaned, re.I) or re.search(greet_pat, cleaned, re.I):
                    vocative_hits.append(cid)
                    break

    narration_hits = _find_names(pack, unquoted, allowed) if (unquoted and (has_quotes or not vocative_hits)) else []
    if not has_quotes and not vocative_hits and "?" in raw:
        # Unquoted question with only non-vocative names is treated as 3rd-person mention unless narration verb present
        if not re.search(r"\b(?:nói với|hỏi|quay sang|nhìn|gọi|thì thầm)\b", raw, re.I):
            narration_hits = []

    ordered = list(dict.fromkeys([*explicit, *vocative_hits, *narration_hits]))
    return ordered


def resolve_dm_recipient(pack: dict, text: str, allowed_ids: list[str] | set[str] | None = None) -> str | None:
    """Resolve the direct DM recipient immediately following a texting verb (`nhắn Ngân ...`)."""
    unquoted = _strip_quotes(text)
    pool = list(allowed_ids) if allowed_ids is not None else list((pack.get("characters") or {}).keys())
    for m in _DM_PREFIX_RE.finditer(unquoted):
        tail = unquoted[m.end():]
        best_cid: str | None = None
        best_len = 0
        for cid in pool:
            for alias in _char_aliases(pack, cid):
                mm = re.match(re.escape(alias) + r"(?!\w)", tail, re.I)
                if mm and len(mm.group(0)) > best_len:
                    best_cid = cid
                    best_len = len(mm.group(0))
        if best_cid:
            return best_cid
    return None


def strip_audience_phrases(text: str) -> str:
    """Remove indirect audience clauses (`để cho <B> coi`) when isolating Beat 1 addressee."""
    return _AUDIENCE_PHRASE_RE.sub(" ", str(text or ""))


def has_collective_address(text: str) -> bool:
    """Return True when text addresses everyone present ('mọi người', 'cả nhóm', ...) rather than 3rd-person gossip."""
    raw = str(text or "")
    for m in _GROUP_ADDR_RE.finditer(raw):
        before = raw[max(0, m.start() - 20):m.start()]
        after = raw[m.end():min(len(raw), m.end() + 28)]
        if _GROUP_3P_BEFORE_RE.search(before) or _GROUP_3P_AFTER_RE.match(after):
            continue
        return True
    return False


def default_state_for_channel(channel_type: str) -> str:
    if channel_type == "dm_text":
        return "remote_dm"
    if channel_type == "group_text":
        return "remote_group"
    return "public_room"


def resolve_effective_delivery(state: dict, frame: dict | None = None) -> dict[str, str]:
    """Derive canonical state_id, channel_type, medium, and Writer mode_key."""
    st = state or {}
    ch = st.get("active_channel") or {}
    ch_type = ch.get("channel_type") if ch.get("channel_type") in ("in_person", "dm_text", "group_text") else "in_person"
    fr = frame if isinstance(frame, dict) else (st.get("interaction_frame") or {})
    state_id = fr.get("state_id")
    if state_id not in pools.INTERACTION_STATE_POOL:
        state_id = default_state_for_channel(ch_type)
    spec = pools.INTERACTION_STATE_POOL[state_id]

    medium = spec.get("medium") or ("texting" if spec.get("channel") in ("dm_text", "group_text") else "spoken")
    eff_channel = spec.get("channel")
    if eff_channel == "any":
        eff_channel = ch_type
    if eff_channel not in ("in_person", "dm_text", "group_text"):
        eff_channel = ch_type
    mode_key = "texting" if (medium == "texting" or (eff_channel != "in_person" and ch.get("medium") == "texting" and state_id not in ("voice_call", "video_call", "speakerphone_call"))) else "in_person"
    return {
        "state_id": state_id,
        "channel_type": eff_channel,
        "medium": medium,
        "mode_key": mode_key,
    }


def detect_explicit_state_cues(
    pack: dict,
    text: str,
    *,
    present: list[str] | set[str] | None = None,
) -> tuple[list[str], str | None]:
    """Scan unquoted narration for explicit interaction state cues and optional DM recipient."""
    raw = str(text or "")
    unquoted = _strip_quotes(raw)
    all_chars = list(((pack or {}).get("characters") or {}).keys())
    dm_recipient = resolve_dm_recipient(pack, raw, all_chars) if all_chars else None

    cues: list[str] = []
    if _THOUGHT_RE.search(unquoted):
        cues.append("inner_thought")
    if _GROUP_TEXT_RE.search(unquoted):
        cues.append("remote_group")
    if _DM_RE.search(unquoted) or dm_recipient is not None:
        cues.append("remote_dm")
    if _NOTE_RE.search(unquoted):
        cues.append("written_note")
    if _SIGNAL_RE.search(unquoted):
        cues.append("nonverbal_signal")
    if _EAVESDROP_RE.search(unquoted):
        cues.append("eavesdrop_listen")
    if _SCREEN_RE.search(unquoted):
        cues.append("screen_share")
    if _SPEAKERPHONE_RE.search(unquoted):
        cues.append("speakerphone_call")
    if _VIDEO_CALL_RE.search(unquoted):
        cues.append("video_call")
    if _VOICE_CALL_RE.search(unquoted):
        cues.append("voice_call")
    if _INTIMATE_RE.search(unquoted):
        cues.append("intimate_secluded")
    if _DOOR_RE.search(unquoted):
        cues.append("door_barrier")
    if _WHISPER_RE.search(unquoted):
        pool_ids = list(present) if present is not None else all_chars
        voc_text = strip_audience_phrases(raw)
        vocs = resolve_vocative_addressees(pack, voc_text, pool_ids) if pool_ids else []
        if len(vocs) >= 2 or _MULTI_SUBGROUP_RE.search(unquoted):
            cues.append("subgroup_aside")
        else:
            cues.append("private_whisper")
    elif _SUBGROUP_CUES_RE.search(unquoted):
        cues.append("subgroup_aside")
    return list(dict.fromkeys(cues)), dm_recipient


def get_active_frame(pack: dict, state: dict) -> dict:
    """Return the validated active interaction frame, auto-resetting if physical conditions broke."""
    st = presence.ensure_v3_state(pack, state)
    entities = st.get("entities") or {}
    user_ent = entities.get("user") or {}
    user_loc = user_ent.get("location_id")
    ch = st.get("active_channel") or {}
    ch_type = ch.get("channel_type", "in_person")
    present = presence.co_located_npcs(pack, st, user_loc)

    frame = copy.deepcopy(st.get("interaction_frame") or {})
    state_id = frame.get("state_id")
    if state_id not in pools.INTERACTION_STATE_POOL:
        state_id = default_state_for_channel(ch_type)
    spec = pools.INTERACTION_STATE_POOL[state_id]

    # Non-sticky states never carry over by themselves
    if not spec.get("sticky"):
        state_id = default_state_for_channel(ch_type)
        spec = pools.INTERACTION_STATE_POOL[state_id]

    _PHONE_STATES = ("remote_dm", "remote_group", "voice_call", "video_call", "speakerphone_call")
    # Reset in-person frames if user moved to a different location or entered transit
    if spec["channel"] == "in_person":
        if ch_type != "in_person" or user_ent.get("presence_mode") == "in_transit":
            state_id = default_state_for_channel(ch_type)
        elif frame.get("location_id") and frame.get("location_id") != user_loc:
            state_id = default_state_for_channel(ch_type)
    elif state_id in _PHONE_STATES and ch_type == "in_person":
        # Phone/DM overlay while physically in a room stays valid if it has explicit participant(s)
        pass
    elif spec["channel"] != ch_type and spec["channel"] != "any":
        state_id = default_state_for_channel(ch_type)

    spec = pools.INTERACTION_STATE_POOL[state_id]
    raw_parts = [cid for cid in (frame.get("participants") or []) if cid == "user" or cid in (pack.get("characters") or {})]
    if spec["channel"] == "in_person":
        if spec["reception_scope"] in ("targeted_only", "targeted_multi"):
            valid_npcs = [cid for cid in raw_parts if cid != "user" and cid in present]
            if not valid_npcs:
                state_id = "public_room"
                spec = pools.INTERACTION_STATE_POOL[state_id]
                participants = ["user"] + present
            else:
                participants = ["user"] + valid_npcs
        elif spec["reception_scope"] == "door_filtered":
            at_door = presence.at_door_npcs(pack, st, user_loc)
            valid_npcs = [cid for cid in raw_parts if cid != "user" and (cid in present or cid in at_door)]
            participants = ["user"] + valid_npcs if valid_npcs else ["user"] + present
        else:
            participants = ["user"] + present
    else:
        all_chars = pack.get("characters") or {}
        channel_npcs = [cid for cid in (ch.get("participants") or []) if cid in all_chars]
        valid_pool = all_chars if (state_id in _PHONE_STATES and ch_type == "in_person") else set(channel_npcs)
        valid_npcs = [cid for cid in raw_parts if cid != "user" and cid in valid_pool] or channel_npcs
        participants = ["user"] + (valid_npcs[:1] if spec["channel"] == "dm_text" else valid_npcs)

    return {
        "state_id": state_id,
        "participants": list(dict.fromkeys(participants)),
        "sub_zone": spatial.normalize_subzone(frame.get("sub_zone") or user_ent.get("sub_zone")),
        "location_id": user_loc,
        "channel_type": ch_type,
        "barrier_id": frame.get("barrier_id"),
        "sticky": bool(spec.get("sticky")),
    }


def compute_reception(
    pack: dict,
    state: dict,
    state_id: str,
    actor_id: str,
    target_ids: list[str] | tuple[str, ...] = (),
    *,
    eavesdroppers: list[str] | tuple[str, ...] = (),
    barrier_id: str | None = None,
) -> tuple[list[str], list[str], str | None]:
    """Compute (witnesses, observers, observer_cue) uniformly from INTERACTION_STATE_POOL."""
    spec = pools.INTERACTION_STATE_POOL.get(state_id) or pools.INTERACTION_STATE_POOL["public_room"]
    entities = state.get("entities") or {}
    actor_ent = entities.get(actor_id) or {}
    loc_id = actor_ent.get("location_id") or (entities.get("user") or {}).get("location_id")
    present_npcs = presence.co_located_npcs(pack, state, loc_id)
    present_all = (["user"] if (entities.get("user") or {}).get("location_id") == loc_id and not (entities.get("user") or {}).get("transit") else []) + present_npcs
    ch_npcs = [cid for cid in ((state.get("active_channel") or {}).get("participants") or []) if cid in (pack.get("characters") or {})]
    targets = [cid for cid in dict.fromkeys(target_ids or ()) if cid in (pack.get("characters") or {}) or cid == "user"]

    scope = spec["reception_scope"]
    cue = spec.get("observer_cue")

    if scope == "actor_only":
        return [actor_id], [], None

    if scope == "all_present":
        witnesses = list(dict.fromkeys([actor_id] + present_all))
        return witnesses, [], None

    if scope in ("targeted_only", "targeted_multi"):
        pool = [cid for cid in present_all if cid != actor_id]
        chosen = [cid for cid in targets if cid in pool]
        if scope == "targeted_only":
            chosen = chosen[:1]
        if actor_id != "user" and "user" in present_all and "user" not in chosen:
            chosen = ["user"] + chosen
        witnesses = list(dict.fromkeys([actor_id] + chosen))
        observers = [cid for cid in present_all if cid not in witnesses]
        return witnesses, observers, (cue if observers else None)

    if scope in ("channel_dm", "call_remote_only"):
        remote = [cid for cid in targets if cid != actor_id] or [cid for cid in ch_npcs if cid != actor_id]
        remote = remote[:1]
        if actor_id != "user" and "user" not in remote:
            remote = ["user"]
        witnesses = list(dict.fromkeys([actor_id] + (remote if isinstance(remote, list) else [remote])))
        observers = [cid for cid in present_all if cid not in witnesses]
        return witnesses, observers, (cue if observers else None)

    if scope == "channel_participants":
        active_ch_type = (state.get("active_channel") or {}).get("channel_type")
        group_pool = ch_npcs if (active_ch_type == "group_text" and ch_npcs) else (
            targets or [cid for cid in (pack.get("characters") or {}) if cid != actor_id]
        )
        witnesses = list(dict.fromkeys([actor_id, "user"] + group_pool))
        observers = [cid for cid in present_all if cid not in witnesses]
        return witnesses, observers, (cue if observers else None)

    if scope == "call_plus_present":
        remote = [cid for cid in targets if cid != actor_id] or [cid for cid in ch_npcs if cid != actor_id]
        witnesses = list(dict.fromkeys([actor_id, "user"] + remote[:1] + present_all))
        return witnesses, [], None

    if scope == "door_filtered":
        at_door = presence.at_door_npcs(pack, state, loc_id)
        barrier_spec = pools.BARRIER_POOL.get(barrier_id or "door_ajar") or pools.BARRIER_POOL["door_ajar"]
        inside = list(dict.fromkeys([actor_id] + present_all))
        if barrier_spec["acoustic_pass"] == "clear":
            witnesses = list(dict.fromkeys(inside + at_door))
            return witnesses, [], None
        if barrier_spec["acoustic_pass"] == "muffled":
            return inside, [cid for cid in at_door if cid not in inside], (cue if at_door else None)
        return inside, [], None

    if scope == "eavesdrop_unannounced":
        at_door = presence.at_door_npcs(pack, state, loc_id)
        listeners = [cid for cid in eavesdroppers if cid in (pack.get("characters") or {}) or cid == "user"]
        if not listeners:
            listeners = at_door
        witnesses = list(dict.fromkeys([actor_id] + present_all + listeners))
        return witnesses, [], None

    return list(dict.fromkeys([actor_id] + present_all)), [], None


def build_continuity_questions(
    pack: dict,
    state: dict,
    user_text: str,
    *,
    candidate_states: list[dict],
    candidate_durations: list[dict],
) -> dict[str, dict]:
    """Build the standardized Continuity Question Pool for Stage 1 (Logic LLM / Decision API)."""
    frame = get_active_frame(pack, state)
    state_criteria = {
        spec["id"]: f"{spec['label']}: {spec['description']}"
        for spec in candidate_states
        if spec.get("id") in pools.INTERACTION_STATE_POOL
    }
    duration_criteria = {
        spec["id"]: f"{spec['label']}: {spec['description']}"
        for spec in candidate_durations
        if spec.get("id") in pools.ACTION_DURATION_POOL
    }
    chars = pack.get("characters") or {}
    present = presence.co_located_npcs(pack, state)
    target_criteria: dict[str, str] = {
        cid: f"{((chars.get(cid) or {}).get('meta') or {}).get('name', cid)} (đang có mặt)"
        for cid in present
    }
    for cid in frame.get("participants") or []:
        if cid != "user" and cid not in target_criteria and cid in chars:
            target_criteria[cid] = f"{((chars.get(cid) or {}).get('meta') or {}).get('name', cid)} (trong frame hiện tại)"
    target_criteria["__group__"] = "Cả nhóm / mọi người trong phạm vi hiện tại."
    target_criteria["__none__"] = "Độc thoại nội tâm hoặc không nhắm vào nhân vật chính nào."

    active_label = pools.INTERACTION_STATE_POOL[frame["state_id"]]["label"]
    part_names = ", ".join(
        ((chars.get(c) or {}).get("meta") or {}).get("name", c)
        for c in frame["participants"] if c != "user"
    ) or "cả phòng"

    return {
        "interaction_continuity": {
            "type": "choice",
            "criteria": dict(_CONTINUITY_CHOICES),
            "instructions": (
                f"Trạng thái hiện tại là '{active_label}' ({frame['state_id']}) với [{part_names}]. "
                "Lượt mới của người chơi có tiếp diễn trạng thái này, thoát về công khai, đổi sang trạng thái khác, hay tách nhiều đoạn?"
            ),
        },
        "interaction_state_next": {
            "type": "choice",
            "criteria": state_criteria,
            "instructions": "Chọn trạng thái tương tác phù hợp nhất cho lượt này từ các ứng viên đã lọc.",
        },
        "target_continuity": {
            "type": "choice",
            "criteria": target_criteria,
            "instructions": "Người chơi đang tiếp tục nói/tương tác với ai trong lượt này?",
        },
        "time_continuity": {
            "type": "choice",
            "criteria": dict(_TIME_CONTINUITY_CHOICES),
            "instructions": "Xác định cách thời gian trôi trong lượt này (tức thời, kế tiếp, đang làm dở, tua cảnh, hay chỉ nhắc tương lai).",
        },
        "action_duration_group": {
            "type": "choice",
            "criteria": duration_criteria,
            "instructions": "Chọn nhóm định lượng thời gian hành động phù hợp nhất.",
        },
        "spatial_continuity": {
            "type": "choice",
            "criteria": dict(_SPATIAL_CONTINUITY_CHOICES),
            "instructions": "Kiểm tra tiếp diễn vị trí/không gian hiện tại của người chơi.",
        },
        **_lazy_location_questions(pack, state, user_text),
    }


def _lazy_location_questions(pack: dict, state: dict, user_text: str) -> dict[str, dict]:
    from rplab.domains import location_tracker

    actors = location_tracker.resolve_location_candidates(pack, state, user_text, actor_id="user", context_stage="stage1")
    return location_tracker.build_location_pool_questions(pack, state, user_text, actors, context_stage="stage1")


def _detect_rule_state(
    text: str,
    ch_type: str,
    active_frame: dict,
    vocatives: list[str],
    group_addr: bool,
    *,
    dm_recipient: str | None = None,
) -> tuple[str, str]:
    """Return (state_id, continuity_action) using structured cues + sticky preservation."""
    unquoted = _strip_quotes(text)
    if _THOUGHT_RE.search(unquoted):
        return "inner_thought", "switch_state"
    if _GROUP_TEXT_RE.search(unquoted):
        return "remote_group", "switch_state"
    if _DM_RE.search(unquoted) or dm_recipient is not None:
        return "remote_dm", "switch_state"
    if _NOTE_RE.search(unquoted):
        return "written_note", "switch_state"
    if _SIGNAL_RE.search(unquoted):
        return "nonverbal_signal", "switch_state"
    if _EAVESDROP_RE.search(unquoted):
        return "eavesdrop_listen", "switch_state"
    if _SCREEN_RE.search(unquoted):
        return "screen_share", "switch_state"
    if _SPEAKERPHONE_RE.search(unquoted):
        return "speakerphone_call", "switch_state"
    if _VIDEO_CALL_RE.search(unquoted):
        return "video_call", "switch_state"
    if _VOICE_CALL_RE.search(unquoted):
        return "voice_call", "switch_state"
    if _INTIMATE_RE.search(unquoted):
        return "intimate_secluded", "switch_state"
    if _DOOR_RE.search(unquoted):
        return "door_barrier", "switch_state"
    if _WHISPER_RE.search(unquoted):
        clean_voc = vocatives
        if len(vocatives) >= 2:
            no_aud = strip_audience_phrases(unquoted)
            # Only treat as subgroup if multiple names remain outside audience phrases
            if len([v for v in vocatives]) >= 2 and no_aud != unquoted:
                clean_voc = vocatives[:1]
        if len(clean_voc) >= 2 or _MULTI_SUBGROUP_RE.search(unquoted):
            return "subgroup_aside", "switch_state"
        return "private_whisper", "switch_state"
    if _SUBGROUP_CUES_RE.search(unquoted):
        return "subgroup_aside", "switch_state"

    active_id = active_frame["state_id"]
    active_spec = pools.INTERACTION_STATE_POOL[active_id]
    active_npcs = [cid for cid in active_frame.get("participants") or [] if cid != "user"]

    # Explicit exit cues or addressing the whole group or calling someone outside sticky 1-on-1 frame
    if active_spec.get("sticky"):
        if _PUBLIC_EXIT_RE.search(unquoted):
            return "public_room", "exit_to_default"
        if group_addr and active_id != "remote_group":
            return "public_room", "exit_to_default"
        if active_spec["reception_scope"] in ("targeted_only", "channel_dm", "call_remote_only") and vocatives:
            if not any(cid in active_npcs for cid in vocatives):
                return "public_room", "exit_to_default"
        return active_id, "continue"

    return default_state_for_channel(ch_type), "continue"


def validate_stage1_proposal(
    pack: dict,
    state: dict,
    user_text: str,
    proposal: dict[str, Any],
) -> dict[str, Any]:
    """Engine Physical Boundary Validator for Stage 1 output (both LLM and deterministic)."""
    st = presence.ensure_v3_state(pack, state)
    active_frame = get_active_frame(pack, st)
    ch_type = active_frame["channel_type"]
    user_ent = (st.get("entities") or {}).get("user") or {}
    user_loc = user_ent.get("location_id")
    present = presence.co_located_npcs(pack, st, user_loc)
    all_chars = list((pack.get("characters") or {}).keys())
    ch_npcs = [cid for cid in ((st.get("active_channel") or {}).get("participants") or []) if cid in (pack.get("characters") or {})]
    allowed_targets = present if ch_type == "in_person" else ch_npcs

    # 1. Optional dynamic location creation (checked strictly against spatial anchors)
    created_location = None
    if isinstance(proposal.get("new_location"), dict):
        new_id, node, err = spatial.validate_and_create_location(
            st, proposal["new_location"], fallback_parent=user_loc,
        )
        if new_id and node:
            created_location = {"id": new_id, "node": node}

    # 2. Sub-zone update (normalized)
    sub_zone = spatial.normalize_subzone(proposal.get("sub_zone") or active_frame.get("sub_zone") or user_ent.get("sub_zone"))
    user_ent["sub_zone"] = sub_zone

    # 3. Validate events list (preserve text fidelity; reject hallucinated targets/witnesses)
    raw_events = proposal.get("events")
    if not isinstance(raw_events, list) or not raw_events:
        raw_events = [{
            "text": user_text,
            "delivery_state": proposal.get("delivery_state") or active_frame["state_id"],
            "target_ids": proposal.get("target_ids") or [],
        }]

    cue_states, dm_recipient = detect_explicit_state_cues(pack, user_text, present=present)
    has_exit_cue = bool(_PUBLIC_EXIT_RE.search(_strip_quotes(user_text)))

    validated_events: list[dict] = []
    # Check full text coverage if split into multiple events
    for item in raw_events:
        if not isinstance(item, dict):
            continue
        ev_text = str(item.get("text") or "").strip()
        if not ev_text or ev_text not in user_text:
            ev_text = user_text.strip()
        state_id = item.get("delivery_state")
        if state_id not in pools.INTERACTION_STATE_POOL:
            state_id = default_state_for_channel(ch_type)

        # Explicit-cue guardrail: prevent Logic LLM from dropping clear texting/call/note/signal cues to public_room
        if len(raw_events) == 1 and state_id == "public_room" and cue_states and not has_exit_cue:
            state_id = cue_states[0]

        spec = pools.INTERACTION_STATE_POOL[state_id]

        # Enforce channel compatibility
        if ch_type == "in_person" and spec["channel"] in ("dm_text", "group_text") and state_id not in (
            "remote_dm", "remote_group", "voice_call", "speakerphone_call", "video_call"
        ):
            state_id = "public_room"
            spec = pools.INTERACTION_STATE_POOL[state_id]

        raw_targets = item.get("target_ids")
        if not isinstance(raw_targets, list):
            single = item.get("target_id")
            raw_targets = [single] if isinstance(single, str) else []
        if state_id == "remote_dm" and dm_recipient and dm_recipient not in raw_targets:
            raw_targets = [dm_recipient] + [t for t in raw_targets if t != dm_recipient]
        valid_pool = allowed_targets if spec["channel"] == "in_person" else all_chars
        targets = [cid for cid in dict.fromkeys(raw_targets) if cid in valid_pool]

        if state_id in ("remote_dm", "voice_call", "video_call", "speakerphone_call") and not targets:
            rec = dm_recipient or resolve_dm_recipient(pack, user_text, all_chars)
            if not rec:
                found_remote = _find_names(pack, _strip_quotes(user_text), all_chars)
                rec = found_remote[0] if found_remote else None
            if rec:
                targets = [rec]

        # If staying in sticky targeted frame without specifying targets, keep frame's NPC participants
        if not targets and spec.get("sticky") and spec["reception_scope"] in ("targeted_only", "targeted_multi", "channel_dm", "call_remote_only"):
            frame_npcs = [cid for cid in active_frame.get("participants") or [] if cid in valid_pool]
            targets = frame_npcs

        # If a targeted-only whisper/note/signal has no physically reachable target -> narrow to actor_only
        if spec["reception_scope"] == "targeted_only" and not targets:
            witnesses, observers, cue = ["user"], [cid for cid in present], spec.get("observer_cue")
        else:
            witnesses, observers, cue = compute_reception(
                pack, st, state_id, "user", targets,
                eavesdroppers=item.get("eavesdroppers") or (),
                barrier_id=item.get("barrier_id") or active_frame.get("barrier_id"),
            )

        ev = {
            "actor_id": "user",
            "kind": spec["legacy_kind"],
            "delivery_state": state_id,
            "text": ev_text,
            "location_id": user_loc,
            "sub_zone": sub_zone,
            "clock": copy.deepcopy(st.get("clock") or {}),
            "witnesses": witnesses,
            "observers": observers,
            **({"observer_cue": cue} if cue else {}),
            **({"target_id": targets[0]} if len(targets) == 1 else {}),
            **({"target_ids": targets} if targets else {}),
        }
        validated_events.append(ev)

    # 4. Update active interaction_frame while preserving base frame for non-sticky overlays, and sync active_channel
    last_ev = validated_events[-1]
    last_state_id = last_ev["delivery_state"]
    last_spec = pools.INTERACTION_STATE_POOL[last_state_id]
    if last_spec.get("preserves_base_frame"):
        next_frame = copy.deepcopy(active_frame)
    elif last_spec.get("sticky"):
        next_frame = {
            "state_id": last_state_id,
            "participants": list(dict.fromkeys(["user"] + (last_ev.get("target_ids") or [cid for cid in last_ev["witnesses"] if cid != "user"]))),
            "sub_zone": sub_zone,
            "location_id": user_loc,
            "channel_type": ch_type,
            "barrier_id": proposal.get("barrier_id") or active_frame.get("barrier_id"),
            "sticky": True,
        }
    else:
        next_frame = {
            "state_id": "public_room",
            "participants": list(dict.fromkeys(["user"] + present)),
            "sub_zone": sub_zone,
            "location_id": user_loc,
            "channel_type": "in_person",
            "barrier_id": None,
            "sticky": False,
        }
    eff = resolve_effective_delivery(st, next_frame)
    next_frame["channel_type"] = eff["channel_type"]
    if eff["channel_type"] == "in_person":
        ch_parts = list(dict.fromkeys(["user"] + present))
    elif next_frame["state_id"] == "remote_group":
        grp_npcs = [cid for cid in (last_ev.get("witnesses") or []) if cid in all_chars] or all_chars
        ch_parts = list(dict.fromkeys(["user"] + grp_npcs))
    else:
        rem_npcs = [cid for cid in (last_ev.get("target_ids") or [cid for cid in last_ev["witnesses"] if cid != "user"]) if cid in all_chars][:1]
        if not rem_npcs:
            rem_npcs = [cid for cid in next_frame.get("participants", []) if cid in all_chars][:1]
        ch_parts = ["user"] + rem_npcs
    st["interaction_frame"] = next_frame
    st["active_channel"] = {
        "channel_type": eff["channel_type"],
        "medium": eff["medium"],
        "participants": ch_parts,
    }

    # 5. Quantitative Time Lapse & Monotonic Duration Resolution
    time_cont, dur_group, duration_minutes, time_reason = time_engine.resolve_turn_duration(
        user_text, st.get("clock"), proposal, last_state_id,
    )

    # 6. Validate responder_trigger and participant_roles against Beat 1 witnesses
    chars = pack.get("characters") or {}
    beat1_witnesses = {
        w
        for ev in validated_events
        if ev.get("delivery_state") != "inner_thought"
        for w in (ev.get("witnesses") or [])
        if w in chars
    }
    raw_trigger = proposal.get("responder_trigger")
    validated_trigger = raw_trigger if raw_trigger in pools.RESPONDER_TRIGGER_POOL else None

    validated_roles: list[dict] = []
    seen_role_cids: set[str] = set()
    for item in proposal.get("participant_roles") or []:
        if not isinstance(item, dict):
            continue
        cid = item.get("id")
        role = item.get("role")
        if cid not in chars or cid in seen_role_cids:
            continue
        if role not in pools.RESPONDER_ROLE_POOL:
            role = "bystander_witness" if cid in beat1_witnesses else "mentioned_only"
        if cid not in beat1_witnesses:
            role_spec = pools.RESPONDER_ROLE_POOL[role]
            if role_spec.get("beat1_allowed"):
                if cid in present and (validated_trigger == "private_directive_to_public_act" or item.get("intended_audience")):
                    role = "intended_audience"
                else:
                    role = "mentioned_only"
        seen_role_cids.add(cid)
        try:
            prio = int(item.get("priority", len(validated_roles) + 1))
        except (TypeError, ValueError):
            prio = len(validated_roles) + 1
        validated_roles.append({
            "id": cid,
            "role": role,
            "priority": prio,
            "reason": str(item.get("reason") or "")[:120],
        })

    # 7. Ground any proposed claims or plans strictly to substrings of user_text
    claims: list[dict] = []
    for cl in proposal.get("claims") or []:
        if not isinstance(cl, dict):
            continue
        quote = str(cl.get("evidence_quote") or "").strip()
        if not quote or quote not in user_text:
            continue
        parent_ev = next((e for e in validated_events if quote in e["text"]), last_ev)
        claims.append({
            "subject": str(cl.get("subject") or "").strip()[:80],
            "predicate": str(cl.get("predicate") or "").strip()[:60],
            "value": str(cl.get("value") or "").strip()[:160],
            "evidence_quote": quote,
            "actor_id": "user",
            "witnesses": list(parent_ev["witnesses"]),
        })

    return {
        "state": st,
        "events": validated_events,
        "active_frame": next_frame,
        "continuity_action": proposal.get("continuity_action") or "continue",
        "time_continuity": time_cont,
        "action_duration_group": dur_group,
        "duration_minutes": duration_minutes,
        "time_reason": time_reason,
        "created_location": created_location,
        "claims": claims,
        "responder_trigger": validated_trigger,
        "participant_roles": validated_roles,
    }


def deterministic_stage1(
    pack: dict,
    state: dict,
    history: list[dict],
    user_text: str,
    *,
    embedder: OpenRouterEmbedder | None = None,
    query_vec: list[float] | None = None,
) -> dict[str, Any]:
    """Deterministic Stage 1 resolver using State Pools, Continuity Rules, and Hybrid RAG."""
    st = presence.ensure_v3_state(pack, state)
    active_frame = get_active_frame(pack, st)
    ch_type = active_frame["channel_type"]
    user_loc = ((st.get("entities") or {}).get("user") or {}).get("location_id")
    present = presence.co_located_npcs(pack, st, user_loc)
    ch_npcs = [cid for cid in ((st.get("active_channel") or {}).get("participants") or []) if cid in (pack.get("characters") or {})]
    allowed = present if ch_type == "in_person" else ch_npcs

    if query_vec is None and embedder is not None:
        query_vec = HybridRetriever.embed_query(user_text, embedder)
    cand_states = HybridRetriever.retrieve_states(
        user_text, active_frame["state_id"], ch_type, top_k=5, embedder=embedder, query_vec=query_vec,
    )
    cand_durations = HybridRetriever.retrieve_durations(
        user_text, top_k=4, embedder=embedder, query_vec=query_vec,
    )
    questions = build_continuity_questions(
        pack, st, user_text, candidate_states=cand_states, candidate_durations=cand_durations,
    )

    all_chars = list((pack.get("characters") or {}).keys())
    dm_recipient = resolve_dm_recipient(pack, user_text, all_chars)
    voc_text = strip_audience_phrases(user_text) if (dm_recipient or _WHISPER_RE.search(_strip_quotes(user_text))) else user_text
    vocatives = resolve_vocative_addressees(pack, voc_text, allowed)
    unquoted = _strip_quotes(user_text)
    group_addr = has_collective_address(user_text)
    next_state_id, cont_action = _detect_rule_state(
        user_text, ch_type, active_frame, vocatives, group_addr, dm_recipient=dm_recipient,
    )

    sub_zone = active_frame.get("sub_zone", "main_area")
    if re.search(r"\b(?:đứng ở góc|ra góc|góc phòng)\b", unquoted, re.I):
        sub_zone = "corner"
    elif _PUBLIC_EXIT_RE.search(unquoted):
        sub_zone = "main_area"

    if next_state_id == "remote_dm":
        if dm_recipient:
            target_ids = [dm_recipient]
        elif vocatives:
            target_ids = vocatives[:1]
        elif cont_action == "continue":
            target_ids = [cid for cid in active_frame.get("participants") or [] if cid != "user"][:1]
        else:
            target_ids = [cid for cid in ch_npcs][:1]
    elif next_state_id == "subgroup_aside":
        target_ids = vocatives or [cid for cid in active_frame.get("participants") or [] if cid != "user"]
    elif pools.INTERACTION_STATE_POOL[next_state_id]["reception_scope"] in ("targeted_only", "targeted_multi", "channel_dm", "call_remote_only"):
        if vocatives:
            target_ids = vocatives
        elif cont_action == "continue":
            target_ids = [cid for cid in active_frame.get("participants") or [] if cid != "user"]
        else:
            target_ids = []
    else:
        target_ids = vocatives

    proposal = {
        "continuity_action": cont_action,
        "delivery_state": next_state_id,
        "target_ids": target_ids,
        "sub_zone": sub_zone,
        "events": [{"text": user_text.strip(), "delivery_state": next_state_id, "target_ids": target_ids}],
    }
    validated = validate_stage1_proposal(pack, st, user_text, proposal)
    validated["candidate_states"] = [s["id"] for s in cand_states]
    validated["candidate_durations"] = [d["id"] for d in cand_durations]
    validated["continuity_questions"] = questions
    validated["vocatives"] = vocatives
    return validated
