"""Domain 7: Responder Role Classification, Scoring, Exposure Detection, and Turn Handoff."""

from __future__ import annotations

import copy
import re
from typing import Any

from rplab.domains import pools, presence
from rplab.epistemic import continuity
from rplab.text.names import QUOTED_RE
from rplab.text import names
from rplab.text import vi_lexicon as lex

_QUOTED_RE = QUOTED_RE
_OBSERVATION_RE = re.compile(
    r"\b(?:nhìn\s+(?:sang|về\s+phía|thấy|chằm\s+chằm)|liếc\s+(?:sang|nhìn)|"
    r"để\s+ý\s+thấy|quan\s+sát|thấy\s+[\w\s]{1,25}\bđang)\b",
    re.I,
)
_INTERACTION_RE = re.compile(
    r"\b(?:đang\s+(?:đưa|nói|trò\s+chuyện|bàn|cãi|nhìn|chỉ|giúp|rót|chuyền|cười|ngồi|đứng)|"
    r"đưa\s+[\w\s]{1,20}\s+cho|chuyền\s+[\w\s]{1,20}\s+cho|cùng\s+với)\b",
    re.I,
)
_DISRUPTION_RE = re.compile(
    r"\b(?:đổ\s+nước|làm\s+rơi|vỡ\s+cốc|hét\s+lên|quát\s+lớn|đập\s+bàn|"
    r"đứng\s+bật\s+dậy|xông\s+vào|sững\s+người|giật\s+mình)\b",
    re.I,
)
_PERFORMANCE_AUDIENCE_RE = re.compile(
    r"\b(?:làm\s+trò|làm\s+mặt|diễn|giả\s+vờ|trêu|chọc|nhử|khiêu\s+khích|"
    r"cho\s+[\w\s]{1,25}\s+(?:coi|xem|thấy|nghe|biết|tức|ghen)|"
    r"trước\s+mặt\s+[\w\s]{1,25})\b",
    re.I,
)
_AUDIENCE_TARGET_CLAUSES_RE = re.compile(
    r"(?:(?:để\s+)?(?:cho|trước\s+mặt)\s+([^.!?\n]{1,40}?)\s+(?:coi|xem|thấy|nghe|biết|tức|ghen|chú\s*ý)"
    r"|\b(?:trêu|chọc|nhử|chọc\s+tức)\s+([^.!?\n]{1,30}))",
    re.I,
)
_GROUP_CUE_RE = re.compile(r"\b(?:mọi\s+người|cả\s+nhóm|cả\s+phòng|các\s+bạn|các\s+cậu|cả\s+nhà|ai\s+trong)\b", re.I)

_NPC_THOUGHT_RE = re.compile(r"\b(?:nghĩ\s+thầm|thầm\s+nghĩ|tự\s+nhủ|trong\s+đầu)\b", re.I)
_NPC_WHISPER_RE = re.compile(
    r"\b(?:thì\s+thầm|nói\s+(?:rất\s+)?nhỏ|nói\s+khẽ|nói\s+thầm|nói\s+riêng|ghé\s+tai|kề\s+tai|rỉ\s+tai|lí\s+nhí)\b",
    re.I,
)
_NPC_DM_ACT_RE = re.compile(
    r"\b(?:nhắn\s+(?:tin|riêng|lại|trả\s+lời|cho|zalo|mess(?:enger)?|ib)|"
    r"gửi(?:\s+một\s+loạt)?\s+tin(?:\s+nhắn)?(?:\s+(?:riêng|cho|lại))?|"
    r"trả\s+lời\s+tin(?:\s+nhắn)?|rep(?:ly)?\s+(?:tin(?:\s+nhắn)?|ib|mess)|"
    r"gõ(?:\s+nhanh)?\s+(?:lên|trên)\s+màn\s+hình(?:\s+điện\s+thoại)?|"
    r"lướt(?:\s+nhanh)?\s+trên\s+màn\s+hình\s+điện\s+thoại|"
    r"bấm\s+(?:máy|điện\s+thoại)\s+(?:nhắn|gửi|rep)|chat\s+riêng)\b",
    re.I,
)
_NPC_GROUP_TEXT_ACT_RE = re.compile(
    r"\b(?:nhắn(?:\s+tin)?\s+(?:vào|lên|trong|trên)\s+(?:nhóm|group)|"
    r"gửi(?:\s+tin(?:\s+nhắn)?)?\s+(?:vào|lên|trong)\s+(?:nhóm|group)|chat\s+nhóm)\b",
    re.I,
)
_NPC_PRIVATE_ACT_RE = re.compile(
    r"\b(?:thì\s+thầm|nói\s+(?:rất\s+)?nhỏ|nói\s+khẽ|nói\s+thầm|nói\s+riêng|ghé\s+tai|kề\s+tai|rỉ\s+tai|lí\s+nhí|"
    r"nhắn\s+lại|nhắn\s+tin|nhắn\s+riêng|gửi(?:\s+một\s+loạt)?\s+tin(?:\s+nhắn)?|trả\s+lời\s+tin|"
    r"gõ(?:\s+nhanh)?\s+(?:lên|trên)?\s*màn\s+hình|lướt(?:\s+nhanh)?\s+trên\s+màn\s+hình|gõ\s+điện\s+thoại|"
    r"bấm\s+(?:máy|điện\s+thoại)\s+(?:nhắn|gửi|rep))\b",
    re.I,
)
_NPC_PUBLIC_ACT_RE = re.compile(
    r"\b(?:đứng\s+dậy|đứng\s+lên|bước\s+ra(?:\s+giữa)?|"
    r"vẫy\s+tay|giơ\s+tay|làm\s+trò|làm\s+mặt|múa|nhảy|phá\s+lên\s+cười|cười\s+(?:lớn|vang|to)|"
    r"vỗ\s+tay|gọi\s+lớn|nói\s+(?:to|lớn|vọng)|hỏi\s+(?:to|lớn|vọng)|hét\s+(?:lên|to)|"
    r"ngẩng\s+(?:đầu\s+)?lên|nhìn\s+sang\b|quay\s+(?:sang|ra)\s+(?:nhìn|nói|bảo|hỏi)|"
    r"cất\s+điện\s+thoại|bỏ\s+(?:chiếc\s+)?điện\s+thoại\s+xuống|đặt\s+(?:chiếc\s+)?(?:điện\s+thoại|máy|nó)\s+xuống(?:\s+bàn)?|"
    r"cúp\s+máy|tắt\s+máy|chìa\s+mặt)\b",
    re.I,
)
_RAW_CHANNEL_TAG_LINE_RE = re.compile(
    r"^\s*[\(\[]\s*(dm_text|group_text|private_whisper|voice_call|video_call|speakerphone_call)\s*[\)\]]\s*(.*)$",
    re.I,
)
_TAG_TO_STATE = {
    "dm_text": "remote_dm",
    "group_text": "remote_group",
    "private_whisper": "private_whisper",
    **{state: state for state in continuity.CALL_STATES},
}
_PAST_OR_RECALL_CALL_RE = re.compile(
    r"\b(?:nhớ\s+(?:lại|về)|kể\s+(?:lại|chuyện)|nghĩ\s+(?:đến|về|lại)|nhắc\s+(?:đến|tới)|"
    r"hôm\s+qua|lúc\s+sáng|lúc\s+nãy|vừa\s+nãy|hồi\s+nãy|cuộc\s+gọi\s+(?:nhỡ|cũ|lúc\s+sáng))\b",
    re.I,
)
_ACTIVE_CALL_START_RE = re.compile(
    r"\b(?:bấm\s+gọi|gọi\s+video|video\s+call|facetime|bật\s+cam\s+gọi|nhấc\s+máy|bắt\s+máy|nghe\s+máy|"
    r"bật\s+loa\s+ngoài|mở\s+loa\s+ngoài|để\s+loa\s+ngoài|tắt\s+loa\s+ngoài|tắt\s+(?:cam|camera)|"
    r"chuyển\s+sang\s+gọi\s+thoại|call\s+cho|gọi\s+(?:điện(?:\s+thoại)?|thoại)\s+(?:cho|tới|đến))\b",
    re.I,
)


def _name(pack: dict, cid: str | None) -> str:
    if not cid:
        return ""
    if cid == "user":
        return str((pack.get("user") or {}).get("name") or "Người chơi")
    return str((((pack.get("characters") or {}).get(cid) or {}).get("meta") or {}).get("name") or cid)


def _strip_quotes(text: str) -> str:
    return _QUOTED_RE.sub(" ", str(text or ""))


def _find_audience_targets(
    pack: dict,
    text: str,
    candidate_ids: list[str],
    *,
    exclude: set[str],
) -> list[str]:
    """Extract co-located NPCs explicitly named as indirect audience (e.g. `cho Hiển coi`)."""
    pool = [cid for cid in candidate_ids if cid not in exclude]
    if not pool:
        return []
    hits: list[str] = []
    for match in _AUDIENCE_TARGET_CLAUSES_RE.finditer(str(text or "")):
        segment = (match.group(1) or match.group(2) or "").strip()
        if segment:
            hits.extend(names.find_names(pack, segment, pool))
    if not hits and _PERFORMANCE_AUDIENCE_RE.search(_strip_quotes(text)):
        hits.extend(names.find_names(pack, _strip_quotes(text), pool))
    return list(dict.fromkeys(hits))


def infer_participant_roles(
    pack: dict,
    state: dict,
    user_text: str,
    events: list[dict],
    active_frame: dict,
    vocatives: list[str] | None = None,
    *,
    proposed_trigger: str | None = None,
    proposed_roles: list[dict] | None = None,
    arrived: list[str] | None = None,
) -> tuple[str, list[dict]]:
    """Classify participants into RESPONDER_ROLE_POOL roles and pick RESPONDER_TRIGGER_POOL trigger.

    ``arrived``: NPCs who came to the player's place during this turn. A sentence like
    "Ánh cũng tới" names Ánh in the third person, but she is now in the scene and must be
    able to answer, so a witness who arrived is never left as a passive role.
    """
    trigger, roles = _infer_participant_roles(
        pack, state, user_text, events, active_frame, vocatives,
        proposed_trigger=proposed_trigger, proposed_roles=proposed_roles,
    )
    witnesses = {
        cid for ev in (events or []) if ev.get("delivery_state") != "inner_thought"
        for cid in (ev.get("witnesses") or [])
    }
    for cid in dict.fromkeys(arrived or []):
        if cid not in witnesses or cid not in (pack.get("characters") or {}):
            continue
        row = next((r for r in roles if r["id"] == cid), None)
        if row is None:
            roles.append({"id": cid, "role": "scene_co_actor", "priority": len(roles) + 1, "reason": "vừa tới nơi trong lượt này"})
        elif row["role"] in ("mentioned_only", "intended_audience", "bystander_witness"):
            row["role"] = "scene_co_actor"
            row["reason"] = "vừa tới nơi trong lượt này"
    return trigger, roles


def _infer_participant_roles(
    pack: dict,
    state: dict,
    user_text: str,
    events: list[dict],
    active_frame: dict,
    vocatives: list[str] | None = None,
    *,
    proposed_trigger: str | None = None,
    proposed_roles: list[dict] | None = None,
) -> tuple[str, list[dict]]:
    chars = pack.get("characters") or {}
    present = presence.co_located_npcs(pack, state)
    unquoted = _strip_quotes(user_text)

    beat1_witnesses = list(dict.fromkeys(
        cid
        for ev in (events or [])
        if ev.get("delivery_state") != "inner_thought"
        for cid in (ev.get("witnesses") or [])
        if cid in chars
    ))
    witness_set = set(beat1_witnesses)
    explicit_targets = list(dict.fromkeys(
        cid
        for ev in (events or [])
        for cid in (ev.get("target_ids") or ([ev["target_id"]] if ev.get("target_id") else []))
        if cid in witness_set
    ))
    last_ev = events[-1] if events else {"delivery_state": active_frame.get("state_id", "public_room")}
    dstate = last_ev.get("delivery_state") or "public_room"
    voc_list = [cid for cid in (vocatives or []) if cid in witness_set]
    collective_addr = (dstate in ("public_room", "remote_group")) and continuity.has_collective_address(user_text)

    # Use valid Stage 1 Logic LLM roles when provided and structurally sound
    if proposed_trigger in pools.RESPONDER_TRIGGER_POOL and proposed_roles:
        normalized_roles: list[dict] = []
        seen: set[str] = set()
        for row in proposed_roles:
            if not isinstance(row, dict):
                continue
            cid = row.get("id")
            role = row.get("role")
            if cid not in chars or cid in seen or role not in pools.RESPONDER_ROLE_POOL:
                continue
            if cid not in witness_set and pools.RESPONDER_ROLE_POOL[role].get("beat1_allowed"):
                role = "intended_audience" if cid in present else "mentioned_only"
            seen.add(cid)
            normalized_roles.append({
                "id": cid,
                "role": role,
                "priority": int(row.get("priority", len(normalized_roles) + 1) or (len(normalized_roles) + 1)),
                "reason": str(row.get("reason") or "stage1_logic"),
            })
        if collective_addr:
            for row in normalized_roles:
                if row["id"] in witness_set and row["role"] == "bystander_witness":
                    row["role"] = "collective_member"
                    row["reason"] = "được gọi chung trong 'mọi người / cả nhóm'"
        for cid in beat1_witnesses:
            if cid not in seen:
                normalized_roles.append({
                    "id": cid,
                    "role": "collective_member" if collective_addr else "bystander_witness",
                    "priority": len(normalized_roles) + 1,
                    "reason": "được gọi chung trong 'mọi người / cả nhóm'" if collective_addr else "witness_default",
                })
        if normalized_roles:
            effective_trigger = "collective_all_present" if collective_addr else proposed_trigger
            return effective_trigger, normalized_roles

    # Structural & linguistic inference (works cleanly with or without Logic LLM)
    role_entries: list[dict] = []
    assigned: set[str] = set()

    def _add(cid: str, role: str, reason: str) -> None:
        if cid in chars and cid not in assigned:
            assigned.add(cid)
            role_entries.append({
                "id": cid,
                "role": role,
                "priority": len(role_entries) + 1,
                "reason": reason,
            })

    private_states = ("remote_dm", "private_whisper", "written_note", "nonverbal_signal", "voice_call", "video_call")
    audience_npcs = _find_audience_targets(pack, user_text, present, exclude=witness_set) if dstate in private_states else []

    if dstate in private_states and audience_npcs:
        trigger_id = "private_directive_to_public_act"
        for cid in (explicit_targets or beat1_witnesses):
            _add(cid, "direct_addressee", f"nhận chỉ dẫn kín qua {dstate}")
        for cid in audience_npcs:
            _add(cid, "intended_audience", "khán giả mục tiêu chờ NPC #1 diễn công khai")
    elif dstate == "public_room" and _OBSERVATION_RE.search(unquoted):
        mentioned_witnesses = names.find_names(pack, unquoted, beat1_witnesses)
        dyad_pool = list(dict.fromkeys([*explicit_targets, *mentioned_witnesses]))
        if len(dyad_pool) >= 2 and (_INTERACTION_RE.search(unquoted) or len(mentioned_witnesses) >= 2):
            trigger_id = "observed_dyad_interaction"
            for cid in dyad_pool:
                _add(cid, "scene_co_actor", "đồng chủ thể đang tương tác được user quan sát")
        elif len(dyad_pool) == 1:
            trigger_id = "direct_address_single"
            _add(dyad_pool[0], "scene_co_actor", "nhân vật trong tiêu điểm quan sát")
        else:
            trigger_id = "open_group_prompt"
    elif dstate in private_states or dstate == "intimate_secluded":
        trigger_id = "sticky_private_turn"
        for cid in (explicit_targets or beat1_witnesses):
            role = "direct_addressee" if cid in explicit_targets else "frame_partner"
            _add(cid, role, f"đối tác trong khung kín ({dstate})")
    elif dstate == "public_room" and _DISRUPTION_RE.search(unquoted):
        trigger_id = "social_disruption_or_shock"
        for cid in (explicit_targets or names.find_names(pack, unquoted, beat1_witnesses)):
            _add(cid, "action_target", "chịu tác động trực tiếp từ sự cố công khai")
    elif collective_addr and beat1_witnesses:
        trigger_id = "collective_all_present"
        for cid in (explicit_targets or voc_list):
            _add(cid, "direct_addressee", "được nhắc tên riêng trong lượt gọi cả nhóm")
        for cid in beat1_witnesses:
            _add(cid, "collective_member", "được gọi chung trong 'mọi người / cả nhóm'")
    elif len(explicit_targets) >= 2 or len(voc_list) >= 2:
        trigger_id = "direct_address_multi"
        for cid in (explicit_targets or voc_list):
            _add(cid, "direct_addressee", "được gọi/hỏi trực tiếp cùng lúc")
    elif len(explicit_targets) == 1 or len(voc_list) == 1:
        trigger_id = "direct_address_single"
        for cid in (explicit_targets or voc_list):
            _add(cid, "direct_addressee", "được gọi/nhắn trực tiếp")
    else:
        trigger_id = "open_group_prompt"

    # Override trigger if Stage 1 Logic LLM chose another valid trigger matching the witness set
    if proposed_trigger in pools.RESPONDER_TRIGGER_POOL and not audience_npcs and not collective_addr:
        trigger_id = proposed_trigger

    for cid in beat1_witnesses:
        if collective_addr:
            _add(cid, "collective_member", "được gọi chung trong 'mọi người / cả nhóm'")
        else:
            _add(cid, "bystander_witness", "chứng kiến công khai trong phòng/kênh")

    # Any present NPC explicitly mentioned in text outside Beat 1 witnesses who isn't intended_audience
    for cid in names.find_names(pack, user_text, list(chars.keys())):
        _add(cid, "mentioned_only", "chỉ nhắc tên hoặc ngoài phạm vi tiếp nhận")

    return trigger_id, role_entries


def parse_directed_probs(pack: dict, speaker_probs: dict | None) -> dict[str, float]:
    """Parse group.direct() speaker_probs (`Name [cid]` or `cid`) back into `{cid: prob}`."""
    if not isinstance(speaker_probs, dict) or not speaker_probs:
        return {}
    chars = pack.get("characters") or {}
    by_name = {
        str((c.get("meta") or {}).get("name") or cid).strip().casefold(): cid
        for cid, c in chars.items()
    }
    parsed: dict[str, float] = {}
    for raw_k, raw_v in speaker_probs.items():
        try:
            prob = float(raw_v)
        except (TypeError, ValueError):
            continue
        k = str(raw_k or "").strip()
        cid = None
        if k in chars:
            cid = k
        else:
            m = re.search(r"\[([a-zA-Z0-9_.-]+)\]\s*$", k)
            if m and m.group(1) in chars:
                cid = m.group(1)
            elif k.casefold() in by_name:
                cid = by_name[k.casefold()]
        if cid:
            parsed[cid] = max(parsed.get(cid, 0.0), prob)
    return parsed


def _left_behind(pack: dict, st: dict, events: list[dict], active_frame: dict) -> set[str]:
    """Characters the player stopped talking to within one message (hung up, put the phone away).

    They heard the earlier part and remember it, but the channel they heard it on is closed by the
    end of the message, so they cannot answer now: the reply belongs to the people still in touch.
    """
    spoken = [ev for ev in events or [] if ev.get("delivery_state") != "inner_thought"]
    if len(spoken) < 2:
        return set()
    final_state = spoken[-1].get("delivery_state")
    user_loc = ((st.get("entities") or {}).get("user") or {}).get("location_id")
    reachable = (
        set(active_frame.get("participants") or [])
        | set(spoken[-1].get("witnesses") or [])
        | set(presence.co_located_npcs(pack, st, user_loc))
    )
    earlier = {
        cid for ev in spoken[:-1] if ev.get("delivery_state") != final_state
        for cid in (ev.get("witnesses") or [])
    }
    return earlier - reachable


def select_responders(
    pack: dict,
    state: dict,
    history: list[dict],
    stage1_result: dict,
    *,
    directed_speaker: str | None = None,
    directed_probs: dict[str, float] | None = None,
    suggested_actions: dict[str, str] | None = None,
    force: str | None = None,
    chain_max: int = 2,
    source: str = "user",
    momentum: list[str] | None = None,
) -> dict[str, Any]:
    """Select Beat 1 responder and build a validated Beat 2+ handoff queue / deferred audience."""
    st = presence.ensure_v3_state(pack, state)
    events = stage1_result.get("events") or []
    active_frame = stage1_result.get("active_frame") or continuity.get_active_frame(pack, st)
    chars = pack.get("characters") or {}

    eligible = list(dict.fromkeys(
        cid
        for ev in events
        if ev.get("delivery_state") != "inner_thought"
        for cid in (ev.get("witnesses") or [])
        if cid in chars
    ))
    if source == "user":
        left = _left_behind(pack, st, events, active_frame)
        eligible = [c for c in eligible if c not in left or c == force]
    # Director /mute: muted NPCs still hear (they stay witnesses) but never take the turn.
    muted = {c for c in (st.get("director_muted") or []) if isinstance(c, str)}
    if muted:
        eligible = [c for c in eligible if c not in muted or c == force]
    if not eligible:
        return {
            "speaker": None,
            "action": "silent",
            "reason": "no_witnesses",
            "is_group_question": False,
            "trigger_id": "sticky_private_turn",
            "participant_roles": [],
            "queue": [],
            "deferred_audience": [],
            "candidates_debug": [],
        }

    last_user_text = next((str(ev.get("text") or "") for ev in events if ev.get("actor_id") == "user"), "")
    if not last_user_text:
        last_user_text = next((str(m.get("content") or "") for m in reversed(history or []) if m.get("speaker") == "user"), "")

    vocatives = stage1_result.get("vocatives")
    if vocatives is None:
        vocatives = continuity.resolve_vocative_addressees(pack, last_user_text, eligible)

    trigger_id, participant_roles = infer_participant_roles(
        pack,
        st,
        last_user_text,
        events,
        active_frame,
        vocatives,
        proposed_trigger=stage1_result.get("responder_trigger"),
        proposed_roles=stage1_result.get("participant_roles"),
        arrived=stage1_result.get("arrived"),
    )
    trigger_spec = pools.RESPONDER_TRIGGER_POOL.get(trigger_id) or pools.RESPONDER_TRIGGER_POOL["open_group_prompt"]
    role_by_cid = {row["id"]: row for row in participant_roles}

    if force and force in eligible:
        forced_debug = [
            {
                "id": row["id"],
                "name": _name(pack, row["id"]),
                "role": row["role"],
                "score": 999.0 if row["id"] == force else 0.0,
                "decision_prob": round(float((directed_probs or {}).get(row["id"], 0.0)), 3),
                "status": "selected" if row["id"] == force else ("deferred_audience" if row["role"] == "intended_audience" else "skipped"),
                "reason": "forced" if row["id"] == force else row["reason"],
            }
            for row in participant_roles
        ]
        deferred = [r for r in participant_roles if r["role"] == "intended_audience"]
        return {
            "speaker": force,
            "action": "reply",
            "reason": "forced",
            "is_group_question": False,
            "eligible": eligible,
            "trigger_id": trigger_id,
            "participant_roles": participant_roles,
            "queue": [],
            "deferred_audience": deferred,
            "candidates_debug": forced_debug,
        }

    prior_npc = next((m.get("speaker") for m in reversed(history or []) if m.get("speaker") in chars), None)
    prior_was_1on1 = False
    if prior_npc and history:
        for m in reversed(history):
            if m.get("speaker") == prior_npc:
                w = [cid for cid in (m.get("witnesses") or []) if cid in chars]
                if not w and isinstance(m.get("events"), list):
                    w = [cid for ev in m["events"] for cid in (ev.get("witnesses") or []) if cid in chars]
                prior_was_1on1 = (w == [prior_npc])
                break

    frame_state = active_frame.get("state_id", "public_room")
    frame_npcs = [cid for cid in (active_frame.get("participants") or []) if cid in eligible]
    explicit_targets = [
        r["id"] for r in participant_roles
        if r["role"] in ("direct_addressee", "scene_co_actor", "action_target") and r["id"] in eligible
    ]
    is_public_question = (
        frame_state == "public_room"
        and trigger_id == "open_group_prompt"
        and any("?" in str(ev.get("text") or "") for ev in events if ev.get("delivery_state") == "public_room")
        and not (stage1_result.get("continuity_action") == "continue" and prior_was_1on1)
    )

    entities = st.get("entities") or {}
    edges = ((st.get("relationships") or {}).get("edges") or {})
    probs = directed_probs or {}
    scored: list[tuple[float, int, str, str, str]] = []
    score_map: dict[str, tuple[float, str, str, float]] = {}

    for idx, cid in enumerate(eligible):
        rinfo = role_by_cid.get(cid) or {"role": "bystander_witness", "priority": idx + 1, "reason": "eligible"}
        role = rinfo["role"]
        rspec = pools.RESPONDER_ROLE_POOL.get(role) or pools.RESPONDER_ROLE_POOL["bystander_witness"]
        if not rspec.get("beat1_allowed"):
            continue

        score = float(rspec["base_weight"])
        # Preserve textual / interaction priority lightly inside equal roles
        score -= float(max(0, int(rinfo.get("priority", idx + 1)) - 1)) * 0.5
        reason = role

        if stage1_result.get("continuity_action") == "continue" and cid in frame_npcs and len(frame_npcs) <= 2:
            if role in ("frame_partner", "direct_addressee", "bystander_witness"):
                score += 50.0 if role == "bystander_witness" else 20.0
                if role == "bystander_witness":
                    reason = "frame_continuity"

        if cid == prior_npc and prior_was_1on1 and not is_public_question:
            score += 20.0
            if reason == "bystander_witness":
                reason = "prior_1on1"

        dprob = float(probs.get(cid, 0.0) or 0.0)
        if probs:
            score += dprob * 25.0
        elif cid == directed_speaker:
            score += 18.0
            dprob = 1.0
        if cid == directed_speaker and reason == "bystander_witness":
            reason = "decision"

        ent = entities.get(cid) or {}
        goal = ent.get("reaction_goal", "auto")
        if goal == "observe" and role != "direct_addressee":
            score -= 4.0
        elif goal == "avoid" and role != "direct_addressee":
            score -= 6.0
        elif goal == "engage":
            score += 4.0
        elif goal in ("protect", "verify"):
            score += 2.0

        silence = int(ent.get("silence_turns") or 0)
        score += min(2.0, max(0.0, silence * 0.5))

        rel_user = (edges.get(cid) or {}).get("user") or {}
        score += (float(rel_user.get("level", 50)) - 50.0) * 0.01

        scored.append((score, -idx, cid, reason, role))
        score_map[cid] = (score, role, rinfo.get("reason") or reason, dprob)

    if not scored:
        return {
            "speaker": None,
            "action": "silent",
            "reason": "no_beat1_eligible",
            "is_group_question": False,
            "trigger_id": trigger_id,
            "participant_roles": participant_roles,
            "queue": [],
            "deferred_audience": [r for r in participant_roles if r["role"] == "intended_audience"],
            "candidates_debug": [],
        }

    scored.sort(key=lambda row: (-row[0], -row[1]))
    best_score, _, winner, reason, winner_role = scored[0]
    action = "reply"
    if isinstance(suggested_actions, dict) and suggested_actions.get(winner) in ("reply", "ask", "silent"):
        action = suggested_actions[winner]
    if is_public_question and action == "silent":
        action = "ask"
    # Silence must not freeze an NPC who is mid-action: when the player only watches, the NPC
    # whose own beat came right before keeps going (walks on, does what it agreed to).
    if action == "silent" and momentum:
        carry = next((row for row in scored if row[2] in momentum), None)
        if carry is not None:
            best_score, _, winner, _, winner_role = carry
            reason = "momentum"
            carry_act = (suggested_actions or {}).get(winner)
            action = carry_act if carry_act in ("reply", "ask") else "reply"

    # Build Beat 2+ follow-up queue & deferred audience list (respecting chain_max)
    queue: list[dict] = []
    deferred_audience: list[dict] = [
        copy.deepcopy(r) for r in participant_roles if r["role"] == "intended_audience"
    ]
    queued_cids: set[str] = set()
    max_followups = max(0, int(chain_max))

    if source == "user" and trigger_spec.get("allows_chain") and max_followups > 0:
        if trigger_spec.get("override_chain_cap"):
            cap = min(7, max(0, len(scored) - 1))
        else:
            primary_roles_count = sum(
                1 for r in participant_roles if r["role"] in ("direct_addressee", "scene_co_actor", "action_target")
            )
            max_total = max(int(trigger_spec.get("max_responders", 1)), primary_roles_count)
            cap = min(max_followups, max(0, max_total - 1))

        for sc, _, cid, _, role in scored:
            if cid == winner:
                continue
            if len(queue) >= cap:
                break
            rspec = pools.RESPONDER_ROLE_POOL.get(role) or pools.RESPONDER_ROLE_POOL["bystander_witness"]
            if not rspec.get("chain_allowed") or rspec.get("requires_public_exposure"):
                continue
            dprob = score_map[cid][3]
            if role in ("scene_co_actor", "direct_addressee", "action_target", "collective_member"):
                queue.append({
                    "id": cid,
                    "role": role,
                    "score": round(sc, 3),
                    "reason": f"{trigger_id}: {role} nối tiếp sau {_name(pack, winner)}",
                })
                queued_cids.add(cid)
            elif role == "bystander_witness" and trigger_id in ("open_group_prompt", "social_disruption_or_shock"):
                # Bystanders join only on open/disruption triggers when Decision confidence clears threshold
                if probs and dprob >= float(rspec["decision_threshold"]):
                    queue.append({
                        "id": cid,
                        "role": role,
                        "score": round(sc, 3),
                        "reason": f"{trigger_id}: phản ứng phụ ({dprob:.2f})",
                    })
                    queued_cids.add(cid)

    candidates_debug: list[dict] = []
    for row in participant_roles:
        cid = row["id"]
        role = row["role"]
        sc_info = score_map.get(cid)
        if cid == winner:
            status = "selected"
        elif cid in queued_cids:
            status = "queued"
        elif role == "intended_audience":
            status = "deferred_audience"
        elif role == "mentioned_only" or cid not in eligible:
            status = "blocked"
        else:
            status = "skipped"
        candidates_debug.append({
            "id": cid,
            "name": _name(pack, cid),
            "role": role,
            "score": round(sc_info[0], 2) if sc_info else 0.0,
            "decision_prob": round(sc_info[3], 3) if sc_info else 0.0,
            "status": status,
            "reason": row.get("reason") or "",
        })

    return {
        "speaker": winner,
        "action": action,
        "reason": reason,
        "score": round(best_score, 3),
        "is_group_question": is_public_question,
        "eligible": eligible,
        "trigger_id": trigger_id,
        "collective_all": (trigger_id == "collective_all_present"),
        "participant_roles": participant_roles,
        "queue": queue,
        "deferred_audience": deferred_audience,
        "candidates_debug": candidates_debug,
    }


def strip_npc_raw_channel_tags(text: str) -> str:
    """Remove accidental literal `(dm_text)` / `[dm_text]` / `(group_text)` markers emitted by models."""
    lines: list[str] = []
    for ln in str(text or "").splitlines():
        m = _RAW_CHANNEL_TAG_LINE_RE.match(ln)
        if m:
            rest = m.group(2).strip()
            if rest:
                lines.append(rest)
            continue
        lines.append(ln)
    cleaned = "\n".join(lines).strip()
    return re.sub(r"\n{3,}", "\n\n", cleaned)


def _private_addressees(
    pack: dict,
    text: str,
    cue_re: re.Pattern,
    pool: list[str],
    *fallbacks: list[str],
) -> list[str]:
    """Who an NPC's whisper, call or text goes to. A person the line itself names wins; then, in order,
    ``fallbacks`` (the beat's own targets, the conversation already going on); then someone named just
    before the cue; the player only when nothing else says who it is."""
    ids, explicit = continuity.resolve_private_addressees(pack, text, pool, cue_re)
    if explicit:
        return ids
    for cand in (*fallbacks, ids):
        cand = [c for c in cand if c in pool]
        if cand:
            return cand
    return ["user"] if "user" in pool else []


def _split_npc_reply_blocks(text: str) -> list[dict]:
    """Split an NPC reply into ordered paragraph/blockquote/tagged blocks while stripping raw tags."""
    blocks: list[dict] = []
    cur_lines: list[str] = []
    cur_tag: str | None = None
    cur_bq = False

    def _flush() -> None:
        nonlocal cur_lines, cur_tag, cur_bq
        body = "\n".join(cur_lines).strip()
        if body:
            blocks.append({
                "text": body,
                "tag_state": cur_tag,
                "is_blockquote": cur_bq,
            })
        cur_lines = []
        cur_tag = None
        cur_bq = False

    for ln in str(text or "").splitlines():
        if not ln.strip():
            _flush()
            continue
        m_tag = _RAW_CHANNEL_TAG_LINE_RE.match(ln)
        if m_tag:
            _flush()
            cur_tag = _TAG_TO_STATE.get(m_tag.group(1).lower())
            rest = m_tag.group(2).strip()
            if rest:
                cur_bq = rest.lstrip().startswith(">")
                cur_lines.append(rest)
            continue
        is_bq = ln.lstrip().startswith(">")
        if cur_lines and is_bq != cur_bq:
            # Split immediately when transitioning into or out of a `>` phone blockquote
            preserved_tag = cur_tag if not is_bq else None
            _flush()
            cur_tag = preserved_tag
        cur_bq = is_bq
        cur_lines.append(ln)
    _flush()
    return blocks


def segment_npc_reply_delivery(
    pack: dict,
    state: dict,
    speaker_id: str,
    text: str,
    active_frame: dict,
    *,
    addressees: list[str] | tuple[str, ...] = (),
) -> list[dict[str, Any]]:
    """Segment an NPC reply into 1+ isolated delivery events (`remote_dm`, `public_room`, `private_whisper`, ...).

    ``active_frame`` is the player's frame: it holds only for the people in it. ``addressees`` = who
    the beat is for, when the engine already knows (a director step's targets)."""
    st = presence.ensure_v3_state(pack, state)
    present = presence.co_located_npcs(pack, st)
    frame_state = active_frame.get("state_id", "public_room")
    if frame_state not in pools.INTERACTION_STATE_POOL:
        frame_state = "public_room"
    private_frames = (
        "private_whisper", "subgroup_aside", "remote_dm", "written_note", "nonverbal_signal", "voice_call", "video_call",
    )
    # Who a private word of this speaker can reach: the people beside them for a whisper, anyone for a call or a text.
    speaker_loc = ((st.get("entities") or {}).get(speaker_id) or {}).get("location_id")
    beside = [c for c in presence.present_entities_at(pack, st, speaker_loc) if c != speaker_id]
    reachable = ["user", *(c for c in (pack.get("characters") or {}) if c != speaker_id)]
    hinted = [c for c in dict.fromkeys(addressees or ()) if c != speaker_id]

    # The speaker's own conversation: their side scene with other characters, else the player's frame
    # if they are part of it. Someone outside a private frame speaks to the room, not into the frame.
    frame_parts = list(active_frame.get("participants") or [])
    frame_spec = pools.INTERACTION_STATE_POOL[frame_state]
    mates = presence.side_scene_partners(st, speaker_id)
    if hinted and not set(hinted) <= set(mates):
        mates = []  # the beat turns them to someone outside their side scene
    if mates:
        cur_state = "private_whisper" if len(mates) == 1 else "subgroup_aside"
        cur_targets = list(mates)
    elif (
        frame_parts
        and speaker_id not in frame_parts
        and frame_spec["reception_scope"] in (
            "targeted_only", "targeted_multi", "channel_dm", "call_remote_only", "channel_participants",
        )
    ):
        cur_state, cur_targets = "public_room", []
    else:
        cur_state = frame_state
        cur_targets = [cid for cid in frame_parts if cid != speaker_id]
        if cur_state != "public_room" and "user" not in cur_targets:
            cur_targets = ["user"] + cur_targets
    # Turning to the room only makes sense where the speaker stands with others: in the player's room,
    # or in their own side scene elsewhere.
    in_room = speaker_id in present or bool(mates)

    blocks = _split_npc_reply_blocks(text)
    # Someone texting from another place may also say something aloud to whoever is beside them: with the
    # texts on their own phone lines, a quoted line in the same reply is speech, not a message.
    may_speak_aloud = not in_room and any(b["is_blockquote"] for b in blocks) and any(c != "user" for c in beside)
    if not blocks:
        clean = strip_npc_raw_channel_tags(text) or str(text or "").strip()
        return [{"delivery_state": cur_state, "target_ids": list(cur_targets) if cur_state != "public_room" else [], "text": clean}]

    segments: list[dict[str, Any]] = []
    for blk in blocks:
        blk_txt = blk["text"]
        tag_state = blk["tag_state"]
        is_bq = blk["is_blockquote"]
        unquoted = _strip_quotes(blk_txt)
        has_quotes = bool(_QUOTED_RE.search(blk_txt))
        has_dm_act = bool(_NPC_DM_ACT_RE.search(unquoted))
        has_group_act = bool(_NPC_GROUP_TEXT_ACT_RE.search(unquoted))
        has_whisper = bool(_NPC_WHISPER_RE.search(unquoted))
        has_public_act = bool(_NPC_PUBLIC_ACT_RE.search(unquoted))
        has_thought = bool(_NPC_THOUGHT_RE.search(unquoted)) and not has_quotes and not has_public_act

        has_speech_cue = has_quotes or bool(re.search(r"\b(?:nói|hỏi|đáp|gọi|quay\s+sang)\b|\bbảo\s+(?:với|rằng)\b", unquoted, re.I))
        # Calling someone outside the conversation by name turns the speaker to the room; calling the
        # person they are already talking to does not.
        outsiders = [c for c in beside if c != "user" and c not in cur_targets]
        vocs_other_present = (
            bool(continuity.resolve_vocative_addressees(pack, blk_txt, outsiders))
            if (outsiders and has_speech_cue)
            else False
        )

        call_cue = next(
            (c for c in continuity.detect_explicit_state_cues(pack, blk_txt)[0] if c in continuity.CALL_STATES),
            None,
        )
        can_switch_call = (
            bool(call_cue)
            and not tag_state
            and not is_bq
            and not (has_dm_act or has_group_act or lex.HANGUP_RE.search(unquoted))
            and not _PAST_OR_RECALL_CALL_RE.search(unquoted)
            and (cur_state in continuity.CALL_STATES or bool(_ACTIVE_CALL_START_RE.search(unquoted)))
        )

        if may_speak_aloud and not is_bq and not tag_state and _QUOTED_RE.search(names.strip_narration(blk_txt)):
            # Heard where the speaker is; the conversation on the phone goes on.
            seg_state, seg_targets = "public_room", []
        elif tag_state in continuity.CALL_STATES or can_switch_call:
            on_call = list(cur_targets) if cur_state in continuity.CALL_STATES else []
            seg_state = cur_state = tag_state if tag_state in continuity.CALL_STATES else call_cue
            seg_targets = _private_addressees(pack, blk_txt, continuity.CALL_CUE_RE, reachable, hinted, on_call)[:1]
            cur_targets = list(seg_targets)
        elif tag_state == "remote_group" or has_group_act:
            seg_state = "remote_group"
            seg_targets = ["user"]
            cur_state = "remote_group"
            cur_targets = list(seg_targets)
        elif tag_state == "remote_dm" or has_dm_act or (is_bq and cur_state in ("remote_dm", "remote_group", "public_room")):
            seg_state = "remote_group" if (is_bq and cur_state == "remote_group" and not has_dm_act and tag_state != "remote_dm") else "remote_dm"
            if is_bq and not tag_state and cur_state == seg_state and cur_targets:
                seg_targets = list(cur_targets)
            else:
                in_dm = list(cur_targets) if cur_state == "remote_dm" else []
                seg_targets = _private_addressees(pack, blk_txt, continuity.DM_CUE_RE, reachable, hinted, in_dm)[:1]
            cur_state = seg_state
            cur_targets = list(seg_targets)
        elif tag_state == "private_whisper" or (has_whisper and not has_public_act):
            in_private = list(cur_targets) if cur_state in ("private_whisper", "subgroup_aside") else []
            seg_targets = _private_addressees(pack, blk_txt, _NPC_WHISPER_RE, beside, hinted, in_private)
            seg_state = cur_state = "subgroup_aside" if len(seg_targets) >= 2 else "private_whisper"
            cur_targets = list(seg_targets)
        elif has_thought:
            seg_state = "inner_thought"
            seg_targets = []
        elif cur_state in continuity.CALL_STATES:
            # A gesture, raised voice or quoted name does not disconnect an active call.
            seg_state = cur_state
            seg_targets = list(cur_targets)
            quote = _QUOTED_RE.search(blk_txt)
            if quote and in_room and continuity.room_exit(blk_txt[:quote.start()], cur_state):
                seg_state = cur_state = "public_room"
                seg_targets = cur_targets = []
        elif cur_state in private_frames:
            if in_room and (
                has_public_act
                or continuity.room_exit(unquoted, cur_state)
                or (vocs_other_present and not _NPC_PRIVATE_ACT_RE.search(unquoted))
            ):
                seg_state = "public_room"
                seg_targets = []
                cur_state = "public_room"
                cur_targets = []
            else:
                seg_state = cur_state
                seg_targets = list(cur_targets)
        elif cur_state in ("remote_group", "intimate_secluded", "door_barrier"):
            if in_room and cur_state == "remote_group" and (has_public_act or continuity.room_exit(unquoted, cur_state)):
                seg_state = "public_room"
                seg_targets = []
                cur_state = "public_room"
                cur_targets = []
            else:
                seg_state = cur_state
                seg_targets = list(cur_targets)
        else:
            seg_state = "public_room"
            seg_targets = []

        if (
            segments
            and segments[-1]["delivery_state"] == seg_state
            and segments[-1]["target_ids"] == seg_targets
        ):
            segments[-1]["text"] = segments[-1]["text"] + "\n\n" + blk_txt
        else:
            segments.append({
                "delivery_state": seg_state,
                "target_ids": list(seg_targets),
                "text": blk_txt,
            })

    return segments


def detect_npc_reply_delivery(
    pack: dict,
    state: dict,
    speaker_id: str,
    text: str,
    active_frame: dict,
) -> tuple[str, list[str]]:
    """Determine final/dominant delivery_state + targets for an NPC's reply."""
    segs = segment_npc_reply_delivery(pack, state, speaker_id, text, active_frame)
    non_thought = [s for s in segs if s["delivery_state"] != "inner_thought"]
    chosen = non_thought[-1] if non_thought else segs[-1]
    return chosen["delivery_state"], list(chosen["target_ids"])


def evaluate_post_reply_handoff(
    pack: dict,
    state: dict,
    history_with_reply: list[dict],
    decision: dict,
    reply_events: list[dict],
    *,
    chain_max: int = 2,
) -> dict[str, Any]:
    """Evaluate zero-LLM post-reply turn handoff (intended_audience exposure, dyad queue, pass-ball)."""
    chars = pack.get("characters") or {}
    present = set(presence.co_located_npcs(pack, state))
    speaker_id = decision.get("speaker")
    q_state = state.setdefault("v3_turn_queue", {"pending_responders": [], "deferred_audience": [], "trigger_id": None})

    # Count consecutive NPC turns since the last User turn (including just-committed reply)
    chain_speakers: list[str] = []
    for msg in reversed(history_with_reply or []):
        if not isinstance(msg, dict) or msg.get("in_context") is False:
            continue
        sp = msg.get("speaker")
        if sp == "user":
            break
        if sp in chars:
            chain_speakers.append(sp)
    if speaker_id in chars and (not chain_speakers or chain_speakers[0] != speaker_id):
        chain_speakers.insert(0, speaker_id)

    already_spoken = set(chain_speakers)
    followups_done = max(0, len(chain_speakers) - 1)
    max_followups = max(0, int(chain_max))
    is_collective = bool(q_state.get("collective_all") or q_state.get("trigger_id") == "collective_all_present")
    pending_raw = [p for p in (q_state.get("pending_responders") or []) if isinstance(p, dict) and p.get("id") in chars]

    if max_followups <= 0:
        q_state["pending_responders"] = []
        q_state["deferred_audience"] = []
        return {
            "next_speaker": None,
            "next_why": None,
            "next_requested": False,
            "stop_reason": "chain_disabled",
            "pending_responders": [],
            "collective_all": False,
        }

    effective_limit = min(7, max(max_followups, len(pending_raw) + followups_done)) if is_collective else max_followups
    if followups_done >= effective_limit:
        q_state["pending_responders"] = []
        q_state["deferred_audience"] = []
        return {
            "next_speaker": None,
            "next_why": None,
            "next_requested": False,
            "stop_reason": "chain_limit_reached",
            "pending_responders": [],
            "collective_all": False,
        }

    # 1. Deferred intended_audience -> promote ONLY if reply produced a visible/audible public event they witnessed
    deferred = [r for r in (q_state.get("deferred_audience") or []) if isinstance(r, dict) and r.get("id") in chars]
    public_witnesses: set[str] = set()
    for ev in reply_events or []:
        if ev.get("delivery_state") in ("public_room", "speakerphone_call", "door_barrier"):
            public_witnesses.update(w for w in (ev.get("witnesses") or []) if w in chars)

    if deferred:
        promoted_idx = None
        for idx, item in enumerate(deferred):
            cid = item["id"]
            if cid in already_spoken or cid not in present:
                continue
            if cid in public_witnesses:
                promoted_idx = idx
                break
        if promoted_idx is not None:
            chosen = deferred.pop(promoted_idx)
            q_state["deferred_audience"] = deferred
            rem = [p["id"] for p in (q_state.get("pending_responders") or []) if isinstance(p, dict) and p.get("id")]
            return {
                "next_speaker": chosen["id"],
                "next_why": f"intended_audience → exposed_reactor (chứng kiến hành động công khai từ {_name(pack, speaker_id)})",
                "next_requested": True,
                "stop_reason": None,
                "pending_responders": rem,
            }
        # NPC #1 kept reply private or refused -> audience stays blind -> stop cleanly!
        q_state["deferred_audience"] = []
        if not q_state.get("pending_responders"):
            return {
                "next_speaker": None,
                "next_why": None,
                "next_requested": False,
                "stop_reason": "no_public_exposure",
                "pending_responders": [],
            }

    # 2. Queued co-responders (observed_dyad_interaction, direct_address_multi, open/disruption)
    pending = [p for p in (q_state.get("pending_responders") or []) if isinstance(p, dict) and p.get("id") in chars]
    while pending:
        nxt = pending.pop(0)
        cid = nxt["id"]
        if cid in already_spoken:
            continue
        # Ensure NPC can actually act on this turn (in room or in channel participants)
        ch_parts = set((state.get("active_channel") or {}).get("participants") or [])
        if cid not in present and cid not in ch_parts:
            continue
        q_state["pending_responders"] = pending
        return {
            "next_speaker": cid,
            "next_why": str(nxt.get("reason") or "nối tiếp đồng chủ thể"),
            "next_requested": True,
            "stop_reason": None,
            "pending_responders": [p["id"] for p in pending],
            "collective_all": is_collective,
        }
    q_state["pending_responders"] = []

    # 3. NPC passes the ball (`npc_passes_ball`) on public/group replies (even after exiting a sticky private frame)
    has_public_reply = any(
        ev.get("delivery_state") in ("public_room", "subgroup_aside", "remote_group")
        for ev in (reply_events or [])
    )
    scene_loc = q_state.get("scene_location_id") or ((state.get("entities") or {}).get("user") or {}).get("location_id")
    if q_state.get("trigger_id") != "sticky_private_turn" or has_public_reply:
        for ev in reply_events or []:
            if ev.get("delivery_state") not in ("public_room", "subgroup_aside", "remote_group"):
                continue
            # Only where the camera is: a character answering from somewhere else (a remote caller turning
            # to a friend beside her) must not pull the story to that place.
            if ev.get("location_id") and ev["location_id"] != scene_loc:
                continue
            pool = [w for w in (ev.get("witnesses") or []) if w in chars and w != speaker_id and w not in already_spoken]
            if not pool:
                continue
            called = continuity.resolve_vocative_addressees(pack, ev.get("text") or "", pool)
            if called:
                return {
                    "next_speaker": called[0],
                    "next_why": f"npc_passes_ball: {_name(pack, speaker_id)} vừa quay sang/gọi {_name(pack, called[0])}",
                    "next_requested": False,
                    "stop_reason": None,
                    "pending_responders": [],
                }

    return {
        "next_speaker": None,
        "next_why": None,
        "next_requested": False,
        "stop_reason": "queue_complete",
        "pending_responders": [],
        "collective_all": False,
    }
