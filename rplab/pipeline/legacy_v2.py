"""Legacy V2 director routing, pre-render state updates, summaries, and post-render updates."""

import copy
import json
import re
import time

from rplab.domains import relationships as turn_state
from rplab.domains.constants import (
    ADDRESS_CONF,
    ARRIVE_THRESHOLD,
    CHAIN_THRESHOLD,
    CHANNEL_TYPES,
    CONF_HIGH,
    CONF_LOW,
    DECISIONS_URL,
    DIALOGUE_TIME_DELTAS,
    GROUP,
    MAX_RECENT_SCENES,
    MINOR_NPC,
    MODULE_THRESHOLD,
    MOODS,
    MOVE_STATUSES,
    NARRATOR,
    QUIET_THRESHOLD,
    QUIET_TURNS,
    RECENT_TURNS,
    SAWTOOTH_MAX,
    SAWTOOTH_MIN,
    SCENE_MIN_SWITCH,
    SCENE_SPEAKER,
    SCENE_VIBES,
    SCENE_VIBE_CRITERIA,
    SCENE_VIBE_DIRECTIVES,
    TENSION,
    TENSION_TO_VIBE,
    TURN_TYPES,
    VIBE_TO_TENSION,
    _INTIMATE_VIBE_RE,
    _SENSUAL_VIBE_RE,
)
from rplab.domains.pronouns import (
    cast_by_id,
    focus_target,
    is_pronoun_locked,
    name_of,
    rp_history,
    should_reciprocate,
    speaker_pronoun_context,
    user_name_of,
)
from rplab.domains.relationships import (
    apply_character_updates,
    apply_relationship_shifts,
    relationship_checks,
    validated_memory,
)
from rplab.providers import decisions as _decisions
from rplab.storage import prompts
from rplab import schemas as rpformat
from .compiler import ensure_v2_state, match_keywords, resolve_scene_vibe, state_text, transcript

DecisionProvider = _decisions.DecisionProvider
_decision_answers = _decisions._decision_answers
_decision_number = _decisions._decision_number
has_extract_auth = _decisions.has_extract_auth
_post = _decisions._post
bootstrap_relationships_llm = _decisions.bootstrap_relationships_llm
extract_json = _decisions.extract_json

_ROLE_TITLES_RE = re.compile(
    r"(?i)\b(?:lớp trưởng|lớp phó|bí thư|chủ trọ|hội trưởng|trưởng nhóm|đàn chị|đàn anh|thủ quỹ|bác bảo vệ|cô giáo|thầy giáo)\b"
)
_REMOTE_SIGNAL_RE = re.compile(
    r"(?i)(?:\*[^*]*(?:nhắn|gọi|điện thoại|zalo|mess|inbox|bấm máy)[^*]*\*|"
    r"\b(?:nhắn tin|nhắn riêng|nhắn cho|nhắn vô|nhắn vào|nhắn trong|gửi tin|inbox|ib|zalo|messenger|call|facetime|"
    r"điện thoại|gọi điện|gọi cho|alo|bắt máy|nhấc máy|nghe máy|đầu dây|cuộc gọi)\b)"
)
_VOICE_CALL_RE = re.compile(
    r"(?i)\b(?:điện thoại|gọi điện|gọi cho|alo|bắt máy|nhấc máy|nghe máy|đầu dây|cuộc gọi|loa ngoài|bật loa|facetime)\b"
)
_PLAN_ONLY_TIME_RE = re.compile(
    r"(?i)\b(?:lát|lát nữa|chiều nay|tối nay|mai|ngày mai|tuần sau|bữa nào|hôm nào|mốt|xíu nữa|tí nữa)\b"
)
_IMMEDIATE_MOVE_RE = re.compile(
    r"(?i)\b(?:liền|ngay|bây giờ|lập tức|đứng dậy|xách|lấy xe|lên đường|xuống thôi|đi thôi|đi luôn)\b"
)
_NAR_MOVE_RE = re.compile(r"(?i)\*[^*]*(?:bước|đi|xuống|lên|ra|chạy|vào|ghé|chở)[^*]*\*")
_SCENE_SKIP_OUTSIDE_RE = re.compile(
    r"(?i)\b(?:tua|sau đó|hôm sau|sáng mai|chiều hôm đó|tiếng sau|lát sau|đến giờ|trôi qua|sang ngày|tối hôm đó|nửa tiếng|một tiếng|hai tiếng)\b"
)
_MOVE_ALONE_RE = re.compile(
    r"(?i)\b(?:ngồi đây|ở đây đợi|đợi ở đây|đợi tui|đợi mình|đợi tớ|đợi anh|đợi em|chờ tui|chờ ở đây|đi một mình|xíu quay lại|tí quay lại|lát quay lại|ở lại nhé|ở lại nha|ở nhà nhé|ở nhà nha)\b"
)
_GROUP_ADDR_RE = re.compile(
    r"(?i)\b(?:mấy bà|mấy ông|mấy đứa|mấy người|hai bà|hai ông|ba bà|cả nhóm|mọi người|các bạn|các cậu|tụi bay|chúng mày|mấy chị|mấy anh|cả nhà)\b"
)
_IN_TRANSIT_RE = re.compile(
    r"(?i)(?:vừa đi vừa|trên đường|đang chở|lấy xe chở|chở .{1,25} chạy|bám chắc|ngồi sau xe)"
)
_AT_DOOR_RE = re.compile(
    r"(?i)(?:gõ cửa|tiếng gõ cửa|đứng ngoài cửa|ngoài cửa vọng vào|vọng vào từ ngoài|chưa vào phòng|ngoài hành lang gọi)"
)
_DOOR_OPEN_RE = re.compile(r"(?i)(?:mở cửa|mời vào|bước vào phòng|kéo cửa ra|đẩy cửa vào)")
_DEICTIC_PREV_RE = re.compile(r"(?i)\b(?:bà kia|ông kia|cô kia|anh kia|chị kia|người vừa nói|bà đó|ông đó)\b")
_TIME_MAI_RE = re.compile(r"(?i)\b(?:ngày|sáng|trưa|chiều|tối|đêm|hôm|nay|mốt)\s+mai\b|\bmai\s+mốt\b")
_ARRIVAL_NAR_RE = re.compile(
    r"(?i)(?:\b(?:bước vào|đi vào|chạy vào|lách vào|xông vào|kéo vào|dẫn vào|"
    r"đẩy cửa|mở cửa|gõ cửa|xuất hiện|bắt gặp|chạm mặt|bước tới|đi tới|chạy tới|chạy lại|lại gần|"
    r"ghé qua|ghé vào|ghé tới|vừa tới|vừa đến|đến nơi|tới nơi|có mặt|đứng ngay|ngồi xuống|"
    r"đến nhìn|tới nhìn|đến gặp|tới gặp|đi ngang|quay lại thấy|nhìn thấy|bắt đầu bước)\b|"
    r"(?:lát sau|chút sau|lúc sau|ngay lúc đó|vừa lúc đó)[^.!?]{0,40}\b(?:đến|tới|vào|lại)\b)"
)
_AT_MENTION_RE = re.compile(r"(?<!\w)@([A-Za-zÀ-ỹ0-9_-]+)")
_PRONOUN_NAMES = frozenset({
    "anh", "em", "tôi", "mình", "ta", "bạn", "chị", "cô", "chú", "con", "cháu",
    "ông", "bà", "hắn", "nó", "cậu", "tớ", "mày", "tao", "mẹ", "ba", "bố",
    "cha", "dì", "chàng", "nàng", "họ", "ai", "tui", "thầy", "bác", "người",
})



def _char_mention_names(char):
    """Tong hop cac bien the ten goi, biet danh, 2 tu cuoi, ten rieng va chuc danh cua nhan vat."""
    if not isinstance(char, dict):
        return []
    raw_names = []
    for a in (char.get("aliases") or []):
        if a:
            raw_names.append(str(a).strip())
    full_name = str(char.get("name") or "").strip()
    if full_name:
        raw_names.append(full_name)
        parts = full_name.split()
        if len(parts) >= 2:
            raw_names.append(" ".join(parts[-2:]))
        if len(parts[-1]) >= 2:
            raw_names.append(parts[-1])
    elif raw_names:
        last_tok = raw_names[0].split()[-1]
        if len(last_tok) >= 2:
            raw_names.append(last_tok)
    role_txt = char.get("role_in_world") or ""
    for m in _ROLE_TITLES_RE.findall(role_txt):
        if m:
            raw_names.append(m.strip())
    cid = str(char.get("id") or "").strip()
    if cid:
        raw_names.append(cid)
    out = []
    seen_low = set()
    for n in raw_names:
        low = n.lower()
        if n and low not in seen_low:
            seen_low.add(low)
            out.append(n)
    return out


def _normalize_mention_text(text):
    """Chuyen @Ten_Dem thanh khoang trang giu nguyen do dai de khop duoc ca @Gia_Linh lan Gia Linh."""
    s = str(text or "")
    return _AT_MENTION_RE.sub(lambda m: " " + m.group(1).replace("_", " "), s)


def _resolve_character_mentions(cast, text):
    """Resolve unambiguous names in textual order, preserving character IDs."""
    text = str(text or "")
    names = {}
    for cid, char in cast.items():
        for name in _char_mention_names(char):
            key = name.casefold()
            if key not in _PRONOUN_NAMES:
                names.setdefault(key, set()).add(cid)

    matches, explicit, ambiguous = [], [], set()
    masked = list(text)
    for match in _AT_MENTION_RE.finditer(text):
        raw = match.group(1).casefold()
        ids = {cid for cid in cast if cid.casefold() == raw}
        if not ids:
            ids = names.get(raw.replace("_", " "), set())
        if len(ids) == 1:
            cid = next(iter(ids))
            matches.append((match.start(), cid))
            explicit.append(cid)
        elif ids:
            ambiguous.update(ids)
        masked[match.start():match.end()] = " " * (match.end() - match.start())

    plain = "".join(masked)
    masked_mai = _TIME_MAI_RE.sub(lambda m: " " * len(m.group(0)), plain)
    candidates = []
    for name, ids in names.items():
        source = masked_mai if name == "mai" else plain
        for match in re.finditer(r"(?<!\w)" + re.escape(name) + r"(?!\w)", source, re.I):
            candidates.append((match.start(), match.end(), ids))
    occupied = []
    for start, end, ids in sorted(candidates, key=lambda item: (-(item[1] - item[0]), item[0])):
        if any(start < other_end and end > other_start for other_start, other_end in occupied):
            continue
        occupied.append((start, end))
        if len(ids) == 1:
            matches.append((start, next(iter(ids))))
        else:
            ambiguous.update(ids)
    ordered = list(dict.fromkeys(cid for _, cid in sorted(matches)))
    return ordered, list(dict.fromkeys(explicit)), ambiguous.difference(ordered)


def resolve_addressees(pack, text):
    """Return mentions and direct forms of address as character IDs."""
    cast = cast_by_id(pack)
    text = str(text or "")
    mentioned_ids, explicit, ambiguous = _resolve_character_mentions(cast, text)
    names = sorted({name for char in cast.values() for name in _char_mention_names(char)
                    if name.casefold() not in _PRONOUN_NAMES}, key=len, reverse=True)
    position = len(text) - len(text.lstrip())
    prefix_ids = []
    while position < len(text):
        tag = _AT_MENTION_RE.match(text, position)
        match = tag or next((m for name in names if (m := re.match(re.escape(name) + r"(?!\w)", text[position:], re.I))), None)
        if not match:
            break
        token = match.group(0)
        token_ids, _, token_ambiguous = _resolve_character_mentions(cast, token)
        if token_ambiguous or len(token_ids) != 1:
            break
        prefix_ids.append(token_ids[0])
        position += len(token)
        tail = text[position:]
        if re.match(r"\s*ơi\b", tail, re.I):
            break
        separator = re.match(r"\s*(?:,|\bvà\b)\s*", tail, re.I)
        if not separator:
            prefix_ids = []
            break
        position += separator.end()
        if not any(re.match(re.escape(name) + r"(?!\w)", text[position:], re.I) for name in names) and not _AT_MENTION_RE.match(text, position):
            break
    addressed_set = set(prefix_ids) | set(explicit)
    return {"mentioned": mentioned_ids, "explicit": explicit,
            "ambiguous": sorted(ambiguous), "addressed": [cid for cid in mentioned_ids if cid in addressed_set]}


def requests_everyone_reply(text):
    if not _is_group_address_text(text):
        return False
    return bool(re.search(
        r"(?i)\b(?:mỗi người|từng người|mỗi bạn|từng bạn|lần lượt|ai cũng|tất cả (?:hãy|cùng)|mọi người (?:hãy|cùng))\b"
        r'|^\s*["“]?(?:mọi người|cả nhóm|các bạn|các cậu|cả nhà)\s+(?:nghĩ sao|thấy sao|nghĩ thế nào|thấy thế nào|cho ý kiến)\b',
        text,
    ))


def _search_mention_text(norm_text, token, mask_mai=None):
    target = mask_mai if (token.lower() == "mai" and mask_mai is not None) else norm_text
    return re.search(r"(?<!\w)" + re.escape(token) + r"(?!\w)", target, re.I)


def mentioned(char, text):
    """Khop nguyen tu theo ten / aliases / chuc danh / @tag trong doan van (Case #4)."""
    if not text:
        return False
    norm = _normalize_mention_text(text)
    mask_mai = _TIME_MAI_RE.sub(lambda m: " " * len(m.group(0)), norm)
    return any(_search_mention_text(norm, n, mask_mai) is not None for n in _char_mention_names(char))


def _has_arrival_narration(char, text):
    """True neu phan dan truyen/hanh dong (ngoai ngoac kep) mo ta nhan vat vua toi hoac duoc bat gap."""
    outside = _strip_dialogue_quotes(text)
    if not outside:
        return False
    return mentioned(char, outside) and bool(_ARRIVAL_NAR_RE.search(outside))


def recent_chain_speakers(history):
    """Case #16/#26: Danh sach speaker != 'user' lien tiep o cuoi history sau tin 'user' gan nhat."""
    out = []
    for m in reversed(rp_history(history)):
        sp = m.get("speaker")
        if sp == "user":
            break
        if sp and sp != NARRATOR:
            out.append(sp)
    out.reverse()
    return out


def _has_remote_signal(text):
    return bool(_REMOTE_SIGNAL_RE.search(text or ""))


def detect_comm_medium(text, ch_type="in_person"):
    """Case #13: Phan biet spoken (truc tiep / goi dien) vs texting (nhan tin)."""
    s = text or ""
    is_call = bool(_VOICE_CALL_RE.search(s))
    speakerphone = bool(is_call and re.search(r"(?i)\b(?:loa ngoài|bật loa)\b", s))
    medium = "spoken" if (is_call or ch_type == "in_person") else "texting"
    return {"medium": medium, "is_voice_call": is_call, "speakerphone": speakerphone}


def _is_pure_dialogue_time_mention(text):
    """Case #15: True neu moc gio chi nam trong loi thoai ngoac kep, ben ngoai khong co lenh tua canh."""
    s = str(text or "")
    quotes = re.findall(r'["“]([^"”]+)["”]', s)
    if not quotes:
        return False
    outside = re.sub(r'["“][^"”]*["”]', " ", s)
    if _SCENE_SKIP_OUTSIDE_RE.search(outside):
        return False
    q_txt = " ".join(quotes)
    return bool(re.search(r"(?i)\b(?:\d{1,2}\s*(?:h|giờ|:)\s*\d{0,2}|sáng mai|tối qua|hôm qua|hôm nay|chiều nay|ngày mai)\b", q_txt))


def _is_plan_only_move(text):
    s = str(text or "")
    if _NAR_MOVE_RE.search(s) or _IMMEDIATE_MOVE_RE.search(s):
        return False
    return bool(_PLAN_ONLY_TIME_RE.search(s))


def _user_moves_alone(text):
    return bool(_MOVE_ALONE_RE.search(text or ""))


def _is_group_address_text(text):
    return bool(_GROUP_ADDR_RE.search(text or ""))


def _is_short_passive_turn(text):
    """Case #28: Tin ngan/thu dong/bo ngo de nhan vat tu dan dat tiep."""
    s = str(text or "").strip()
    if not s or "?" in s:
        return False
    words = s.split()
    if len(words) > 8:
        return False
    no_nar = re.sub(r"\*[^*]*\*", " ", s).strip()
    cleaned = re.sub(r"[^\w\sÀ-ỹ]", "", no_nar.lower()).strip()
    return (not cleaned and len(words) <= 8) or cleaned in {
        "ờ", "ừ", "ừm", "à", "vâng", "dạ", "ok", "okay", "uk", "uh", "im lặng", "gật đầu", "cười trừ"
    }


def _is_in_transit_text(text):
    return bool(_IN_TRANSIT_RE.search(text or ""))


def _is_at_door_text(text):
    return bool(_AT_DOOR_RE.search(text or ""))


def _is_door_opened_text(text):
    s = str(text or "")
    outside = re.sub(r'["“][^"”]*["”]', " ", s)
    if re.search(r"(?i)(?:mời vào|bước vào phòng|kéo cửa|đẩy cửa)", outside):
        return True
    if re.search(r"(?i)\bmở cửa\b", outside) and not re.search(r"(?i)(?:kêu|bảo|nhờ|đòi|xin)\s+mở cửa", outside):
        return True
    return bool(re.search(r"(?i)\b(?:mời vào|vào đi|vào phòng đi)\b", s))


def _has_deictic_prev_ref(text):
    return bool(_DEICTIC_PREV_RE.search(text or ""))


_NARRATION_CLOCK_RE = re.compile(
    r"(?i)\b(\d{1,2})(?:\s*(?:h|giờ)\s*(\d{1,2})?(?:\s*(?:phút|p)\b)?|:\s*(\d{2}))"
    r"(?:\s*(rạng sáng|sáng|trưa|chiều|tối|đêm|khuya|am|pm)\b)?"
)
_CLOCK_PERIOD_RULES = (
    (re.compile(r"(?i)\bnửa đêm\b"), 0, 0, (23, 0, 1)),
    (re.compile(r"(?i)\b(?:đêm khuya|khuya muộn|giữa đêm)\b"), 23, 0, (22, 23, 0, 1, 2, 3)),
    (re.compile(r"(?i)\brạng sáng\b"), 4, 30, (3, 4, 5)),
    (re.compile(r"(?i)\bsáng sớm\b"), 6, 30, (5, 6, 7)),
    (re.compile(r"(?i)\bbuổi sáng\b"), 8, 30, (6, 7, 8, 9, 10)),
    (re.compile(r"(?i)\b(?:giữa trưa|buổi trưa)\b"), 12, 0, (11, 12, 13)),
    (re.compile(r"(?i)\b(?:buổi chiều|xế chiều)\b"), 15, 30, (14, 15, 16, 17)),
    (re.compile(r"(?i)\b(?:hoàng hôn|chập tối)\b"), 18, 0, (17, 18, 19)),
    (re.compile(r"(?i)\b(?:buổi tối|tối muộn)\b"), 20, 30, (19, 20, 21, 22)),
)
_PRIVATE_PLACE_RE = re.compile(r"(?i)(?:phòng|nhà riêng|nhà bếp|căn hộ|chung cư|khách sạn|nhà nghỉ|ktx|ký túc)")


def _strip_dialogue_quotes(text):
    return re.sub(r'["“][^"”]*["”]', " ", str(text or "")).strip()


def _detect_narration_clock(text, cur_clock, is_opening=False):
    outside = _strip_dialogue_quotes(text)
    if not outside:
        return None
    cur_h = int((cur_clock or {}).get("hour", 14))
    cur_m = int((cur_clock or {}).get("minute", 0))

    for m in _NARRATION_CLOCK_RE.finditer(outside):
        after = outside[m.end():m.end() + 14].lstrip().lower()
        if re.match(r"^(?:sau|trước|nữa|đồng hồ|liền|qua)\b", after):
            continue
        h = int(m.group(1))
        min_str = m.group(2) if m.group(2) is not None else m.group(3)
        minute = int(min_str) if min_str is not None else 0
        if not (0 <= h <= 23 and 0 <= minute <= 59):
            continue
        period = (m.group(4) or "").lower()
        if period in ("chiều", "tối", "đêm", "khuya", "pm"):
            if 1 <= h <= 11:
                h += 12
            elif h == 12 and period in ("đêm", "khuya"):
                h = 0
        elif period in ("sáng", "rạng sáng", "am"):
            if h == 12:
                h = 0
        if (h, minute) != (cur_h, cur_m):
            return {"hour": h, "minute": minute, "day_offset": 0, "allow_rewind": bool(is_opening)}
        return None

    for rx, h, minute, ok_hours in _CLOCK_PERIOD_RULES:
        if rx.search(outside):
            if is_opening or cur_h not in ok_hours:
                return {"hour": h, "minute": minute, "day_offset": 0, "allow_rewind": bool(is_opening)}
            return None
    return None


_LOCATION_ACTION_RE = re.compile(
    r"(?i)\b(?:đang\s+ở|đi|bước|chạy|ghé|lên|xuống|quay|trở|về|tới|đến|vào|ra|sang|qua)\s+"
    r"(?:(?:đến|tới|vào|sang|qua|xuống|lên|về|ở)\s+)?(?!từ\b)([^*\n.!?,;]{1,100})"
)
_LOCATION_PLACE_RE = re.compile(
    r"(?i)^(?:phòng|nhà|quán|quầy|căn|ký túc xá|ktx|thư viện|căn tin|căng tin|"
    r"giảng đường|lớp học|sân|hành lang|ban công|cổng|công viên|bệnh viện|"
    r"khách sạn|nhà hàng|văn phòng|công ty|siêu thị|rạp|bãi|trạm|ga|trường)\b"
)
_LOCATION_PLAN_RE = re.compile(r"(?i)\b(?:sẽ|định|dự định|muốn|rủ|hẹn|mong|nếu|giả sử|chưa|không|đừng|chớ|hay là|nên|liệu|tự hỏi)\b")


_LOCATION_NON_MOVE_RE = re.compile(
    r"(?i)\b(?:liếc|nhìn|ngó|ngước|chỉ|hướng|quay|nghiêng|ngoảnh|đưa|vẫy)\s+"
    r"(?:(?:nhẹ|nhanh|khẽ|đầu|mắt|mặt|tay|ánh nhìn|ánh mắt|ngón tay)\s+){0,3}(?:về\s+hướng|qua|sang|ra|vào|lên|xuống|về|tới|đến)\b"
)
_LOCATION_ARRIVAL_RE = re.compile(r"(?i)\b(?:đặt chân|tiến|len|lách|băng|rảo bước|đi bộ|di chuyển|đã có mặt)\b")
_LOCATION_USER_ACTOR_RE = re.compile(r"(?i)\b(?:tôi|tui|mình|tớ|ta|tao|chúng tôi|chúng ta)\b")


def _user_can_own_move(cast, prefix, named):
    first_person = list(_LOCATION_USER_ACTOR_RE.finditer(prefix))
    if not first_person:
        return not named
    after_you = prefix[first_person[-1].end():]
    if re.search(r"(?i)\b(?:thấy|trông thấy|bảo|kêu|nhờ|mời)\b", after_you):
        return False
    named_after, _, _ = _resolve_character_mentions(cast, after_you)
    return not named_after or bool(re.match(r"(?i)\s*(?:và|cùng|với)\b", after_you))


def _location_narration(text, channel_type):
    source = str(text or "")
    if channel_type in ("dm_text", "group_text"):
        source = "\n".join(re.findall(r"\*([^*]+)\*", source))
    return _strip_dialogue_quotes(source)


def _location_action_phrases(pack, text, channel_type, *, npc=None, scene=False):
    narration = _location_narration(text, channel_type)
    if not npc:
        narration = re.sub(r"(?i)\[\s*địa điểm\s*:\s*([^\]]+)\]", r" đi tới \1.", narration)
    cast = cast_by_id(pack)
    for clause in re.findall(r"[^.!?;\n*]+[.!?]?", narration):
        if clause.endswith("?") or re.search(r"(?i)\b(?:nhé|nha|nào)\s*[.!]?\s*$", clause):
            continue
        # Replace perception and pointing, not an independent physical motion in the same clause.
        masked = _LOCATION_NON_MOVE_RE.sub(lambda m: " " * len(m[0]), clause)
        for match in _LOCATION_ACTION_RE.finditer(masked):
            prefix = clause[:match.start()]
            local_prefix = re.split(r",|\b(?:rồi|sau đó|nhưng)\b", prefix, flags=re.I)[-1]
            if _LOCATION_PLAN_RE.search(local_prefix) or _PLAN_ONLY_TIME_RE.search(local_prefix):
                continue
            named, _, _ = _resolve_character_mentions(cast, local_prefix)
            first_person = bool(_LOCATION_USER_ACTOR_RE.search(local_prefix))
            if npc and not named and not first_person and not local_prefix.strip():
                named, _, _ = _resolve_character_mentions(cast, prefix)
            if npc:
                # A generated passage may move its own NPC or an explicitly named NPC, not the player.
                if scene or not first_person:
                    if set(named) != {npc}:
                        continue
                elif named and set(named) != {npc}:
                    continue
            elif not _user_can_own_move(cast, local_prefix, named):
                continue
            destination = re.split(r"(?i)\s+(?:rồi|sau đó|để|và sau đó|lúc|vào ngày)\b", match.group(1), maxsplit=1)[0].strip()
            destination = re.split(r"(?i)\s+(?:đến|tới)\s+", destination)[-1].strip()
            if not destination or re.search(r"(?i)\b(?:ngày mai|ngày hôm sau|tuần sau|lát nữa|tối nay|chiều nay)\b", match.group(1)):
                continue
            yield destination, clause


def _match_movement_destination(locations, destination):
    query = set(rpformat._norm_loc_str(destination))
    candidates = {}
    for loc_id, node in locations.items():
        for value in (node.get("name", ""), loc_id):
            tokens = set(rpformat._norm_loc_str(value))
            if query and tokens and (query <= tokens or tokens <= query) and any(len(t) >= 3 or t.isdigit() for t in query):
                score = (query == tokens, len(query & tokens))
                candidates[loc_id] = max(score, candidates.get(loc_id, (False, 0)))
    best = max(candidates.values(), default=None)
    return {cid for cid, score in candidates.items() if score == best}


def detect_location_change(pack, state, text, channel_type="in_person"):
    """Resolve an unambiguous narrated destination, not a mention or a plan."""
    locations = state.get("locations") or pack.get("locations") or {}
    changes = {}
    for destination, narration in _location_action_phrases(pack, text, channel_type):
        matches = _match_movement_destination(locations, destination)
        if len(matches) > 1:
            return None
        target = next(iter(matches), None)
        if not target and _LOCATION_PLACE_RE.match(destination):
            target = "new_place"
        if target:
            key = (target, destination.casefold() if target == "new_place" else "")
            changes[key] = {"user_move_to": target, "move_status": "in_transit" if _is_in_transit_text(narration) else "arrived", "scene_place_hint": destination}
    return next(iter(changes.values())) if len(changes) == 1 else None


def _supports_known_move(pack, state, text, channel_type, target):
    """Strong Decisions can disambiguate phrasing, not create unsupported movements."""
    locations = state.get("locations") or pack.get("locations") or {}
    if target not in locations:
        return False
    phrases = list(_location_action_phrases(pack, text, channel_type))
    matched = [_match_movement_destination(locations, phrase) for phrase, _ in phrases]
    if any(m for m in matched):
        return len(phrases) == 1 and matched[0] == {target}
    narration = _location_narration(text, channel_type)
    cast = cast_by_id(pack)
    for clause in re.findall(r"[^.!?;\n*]+[.!?]?", narration):
        act = _LOCATION_ARRIVAL_RE.search(clause)
        if not act or clause.endswith("?") or _LOCATION_PLAN_RE.search(clause) or _PLAN_ONLY_TIME_RE.search(clause):
            continue
        prefix = clause[:act.start()]
        named, _, _ = _resolve_character_mentions(cast, prefix)
        if not _user_can_own_move(cast, prefix, named):
            continue
        if _match_movement_destination(locations, clause[act.end():]) == {target}:
            return True
    return False



def _detect_vibe_override(text, cur_vibe):
    s = str(text or "")
    if _INTIMATE_VIBE_RE.search(s):
        return "intimate"
    if _SENSUAL_VIBE_RE.search(s) and cur_vibe in (None, "", "relaxed", "lively"):
        return "sensual"
    return cur_vibe if cur_vibe in SCENE_VIBES else "lively"



def _build_decision_trace(phase, st, q, res, thresholds=None, effects=None):
    """Dong goi bang trace Decision cho Turn X-Ray (cau hoi | xac suat | nguong | quyet dinh Python)."""
    a = (res or {}).get("answers") or {}
    thresholds = thresholds or {}
    effects = effects or {}
    rows = []
    for k, meta in (q or {}).items():
        qtype = meta.get("type", "")
        ans = a.get(k) or {}
        if qtype == "choice":
            probs = ans.get("probabilities") or {}
            top = ", ".join(f"{pk}:{float(pv):.2f}" for pk, pv in sorted(probs.items(), key=lambda x: -x[1])[:3])
            ans_str = f"{ans.get('choice')} (conf {float(ans.get('confidence', 0)):.2f})" + (f" [{top}]" if top else "")
        elif qtype == "score":
            ans_str = f"score {float(ans.get('score', 0)):.2f}"
        else:
            ans_str = f"p={float(ans.get('noul', 0)):.2f}"
        rows.append({
            "key": k,
            "type": qtype,
            "question": meta.get("instructions", ""),
            "answer": ans_str,
            "threshold": thresholds.get(k, "—"),
            "effect": effects.get(k, ""),
        })
    return {
        "phase": phase,
        "state": copy.deepcopy(st),
        "rows": rows,
        "model": (res or {}).get("model", ""),
        "secs": (res or {}).get("secs", 0),
        "cost": (res or {}).get("cost", 0),
    }


# ----------------------------------------------------------------------------- Pha 1A & 1B & EX1
def direct(*args, **kwargs):
    """Moved to ``rplab.pipeline.stage2_director.direct``; kept for old imports."""
    from rplab.pipeline.stage2_director import direct as _direct

    return _direct(*args, **kwargs)


def apply_pre_render_updates(api_key, extract_model, pack, state, history, dec):
    """EX1: Cap nhat Clock, Spatial Tree, user + moving_companions / arriving_speaker TRUOC Pha 2."""
    history = rp_history(history)
    new_state = copy.deepcopy(ensure_v2_state(pack, state))
    extra_cost = 0.0
    ch_type = dec.get("channel_type") or "in_person"
    last_is_user = bool(history) and history[-1]["speaker"] == "user"
    last_user = next((m["content"] for m in reversed(history) if m["speaker"] == "user"), "")
    locs = new_state["locations"]
    user_loc = new_state["entities"]["user"]["location_id"]

    old_user_loc = user_loc
    # 1. New place extraction neu user_move_to == "new_place" (+ Case #10 deduplication)
    target_loc = dec.get("user_move_to", "stay")
    if target_loc == "new_place":
        hint = (dec.get("scene_place_hint") or "").strip()
        matched = rpformat.find_matching_location(locs, hint) if hint else None
        if matched:
            target_loc = matched
            dec["user_move_to"] = matched
        else:
            created = False
            if has_extract_auth(api_key, extract_model):
                try:
                    sys_p = prompts.get_text("post_render.new_place_extractor_sys")
                    loc_list = ", ".join(f"{k} ({v['name']})" for k, v in locs.items())
                    obj, c = extract_json(api_key, extract_model, sys_p, f"Bản đồ hiện có: {loc_list}\nVị trí trước đó: {user_loc}\nĐiểm đến được nhắc: {hint}\nTin người chơi: {last_user}")
                    extra_cost += c
                    hint_tokens = set(rpformat._norm_loc_str(hint))
                    name_tokens = set(rpformat._norm_loc_str(obj.get("name", "")))
                    if hint_tokens and name_tokens and not hint_tokens.intersection(name_tokens):
                        raise ValueError("Địa điểm trích xuất không khớp điểm đến")
                    matched2 = rpformat.find_matching_location(locs, obj.get("name", ""), obj.get("id", ""))
                    if matched2:
                        target_loc = matched2
                        dec["user_move_to"] = matched2
                    elif isinstance(obj.get("name"), str) and obj["name"].strip():
                        nid = rpformat.slug(obj.get("id") or obj.get("name") or "dia_diem_moi")
                        base, k = nid, 2
                        while nid in locs:
                            nid, k = f"{base}_{k}", k + 1
                        parent = obj.get("parent") if obj.get("parent") in locs else (locs.get(user_loc, {}).get("parent"))
                        locs[nid] = {
                            "name": (obj.get("name") or "Địa điểm mới").strip(),
                            "parent": parent,
                            "desc": (obj.get("desc") or "").strip(),
                            "tags": list(obj.get("tags") or ["public"]),
                            "travel_min": int(obj.get("travel_min") or 5),
                            "lore_ids": [],
                        }
                        target_loc = nid
                        dec["user_move_to"] = nid
                    created = bool(target_loc != "new_place")
                except Exception:
                    created = False
            if not created:
                if hint:
                    nid = rpformat.slug(hint) or "dia_diem_moi"
                    base, k = nid, 2
                    while nid in locs:
                        nid, k = f"{base}_{k}", k + 1
                    is_priv = bool(_PRIVATE_PLACE_RE.search(hint))
                    locs[nid] = {
                        "name": hint,
                        "parent": locs.get(user_loc, {}).get("parent"),
                        "desc": f"{hint} trong cảnh hiện tại.",
                        "tags": ["indoor", "private_possible"] if is_priv else ["public"],
                        "travel_min": 0,
                        "lore_ids": [],
                    }
                    target_loc = nid
                    dec["user_move_to"] = nid
                else:
                    target_loc = "stay"
                    dec["user_move_to"] = "stay"

    # 2. Di chuyen user + moving_companions (+ Case #8 In-Transit)
    travel_min = 0
    if target_loc not in ("stay", None) and target_loc in locs and target_loc != user_loc:
        if dec.get("move_status") == "in_transit":
            new_state["entities"]["user"]["transit"] = {"from": user_loc, "to": target_loc}
        else:
            new_state["entities"]["user"].pop("transit", None)
        new_state["entities"]["user"]["location_id"] = target_loc
        for cid in dec.get("moving_companions") or []:
            if cid in new_state["entities"]:
                new_state["entities"][cid]["location_id"] = target_loc
                new_state["entities"][cid].pop("at_door", None)
        travel_min = 0 if old_user_loc == "boi_canh_chinh" else int(locs[target_loc].get("travel_min") or 0)
        user_loc = target_loc
    elif dec.get("move_status") != "in_transit":
        new_state["entities"]["user"].pop("transit", None)

    # 3. Dong ho Pre-Render + Case #11 Reset stale NPC khi qua ngay / tua >= 3h
    old_clock = copy.deepcopy(new_state["clock"])
    td = dec.get("user_time_delta", "instant")
    if td == "explicit_time" and isinstance(dec.get("explicit_time_override"), dict):
        new_state["clock"] = rpformat.apply_time_delta(new_state["clock"], "explicit_time", explicit_obj=dec["explicit_time_override"])
    elif td == "explicit_time" and has_extract_auth(api_key, extract_model) and last_user:
        try:
            sys_p = prompts.get_text("post_render.explicit_time_extractor_sys")
            cur_clk = rpformat.format_clock(new_state["clock"])
            obj, c = extract_json(api_key, extract_model, sys_p, f"Hiện tại: {cur_clk}\nTin người chơi: {last_user}", max_tokens=200)
            extra_cost += c
            new_state["clock"] = rpformat.apply_time_delta(new_state["clock"], "explicit_time", explicit_obj=obj)
        except Exception:
            new_state["clock"] = rpformat.apply_time_delta(new_state["clock"], "brief", travel_min=travel_min)
    else:
        new_state["clock"] = rpformat.apply_time_delta(new_state["clock"], td, travel_min=travel_min)

    rpformat.reset_stale_npc_locations(
        pack, new_state, old_clock, new_state["clock"],
        excluded_ids=list(dec.get("moving_companions") or []),
    )

    # 4. Dong bo arriving_speaker & Case #9 Doorway Threshold (at_door)
    sp = dec.get("speaker")
    at_door_now = []
    if ch_type == "in_person":
        door_opened = last_is_user and _is_door_opened_text(last_user)
        door_knock = last_is_user and _is_at_door_text(last_user) and not door_opened
        if door_opened:
            for cid, ent in new_state["entities"].items():
                if cid != "user" and ent.get("at_door") == user_loc:
                    ent.pop("at_door", None)
                    ent["location_id"] = user_loc
                    ent["entered_turn"] = len(history)
        arriving_cids = list(dict.fromkeys(list(dec.get("seen_physical") or []) + ([sp] if sp in new_state["entities"] and sp != "user" else [])))
        for cid in arriving_cids:
            if cid not in new_state["entities"]:
                continue
            ent = new_state["entities"][cid]
            if ent.get("location_id") != user_loc:
                if door_knock:
                    ent["at_door"] = user_loc
                    at_door_now.append(cid)
                else:
                    ent.pop("at_door", None)
                    ent["location_id"] = user_loc
                    ent["entered_turn"] = len(history)
                    if cid == sp:
                        dec["entering"] = True
        for cid, ent in new_state["entities"].items():
            if cid != "user" and ent.get("at_door") == user_loc and cid not in at_door_now:
                at_door_now.append(cid)

    # 5. Chot active_channel (+ Case #13 medium & speakerphone)
    co_npcs = rpformat.co_located_npcs(pack, new_state)
    comm_medium = dec.get("comm_medium") or ("spoken" if ch_type == "in_person" else "texting")
    if ch_type == "in_person":
        participants = ["user"] + list(dict.fromkeys(co_npcs + at_door_now))
    elif ch_type == "dm_text":
        target = sp if sp in pack.get("characters", {}) else dec.get("addressee")
        participants = ["user"] + ([target] if target in pack.get("characters", {}) else [])
        if dec.get("speakerphone"):
            for cid in co_npcs:
                if cid not in participants:
                    participants.append(cid)
    else:  # group_text
        prev_p = [c for c in (new_state.get("active_channel") or {}).get("participants", []) if c in pack.get("characters", {})]
        previous_type = (new_state.get("active_channel") or {}).get("channel_type")
        addressed = resolve_addressees(pack, last_user)["addressed"] if previous_type != "group_text" else []
        if sp in pack.get("characters", {}) and sp not in prev_p:
            prev_p.append(sp)
        if previous_type != "group_text" and dec.get("addressee") in pack.get("characters", {}) and dec["addressee"] not in prev_p:
            prev_p.append(dec["addressee"])
        for mp in addressed:
            if mp not in prev_p:
                prev_p.append(mp)
        participants = ["user"] + prev_p
        if dec.get("speakerphone"):
            for cid in co_npcs:
                if cid not in participants:
                    participants.append(cid)

    new_state["active_channel"] = {
        "channel_type": ch_type,
        "medium": comm_medium,
        "participants": participants,
        "group_id": "group_default" if ch_type == "group_text" else None,
    }
    new_state["owed"] = list(dec.get("owed") or [])
    new_state["requested_replies"] = list(dec.get("requested_replies") or [])

    if dec.get("scene_vibe") in SCENE_VIBES:
        new_state["scene_vibe"] = dec["scene_vibe"]
        new_state["tension"] = VIBE_TO_TENSION.get(dec["scene_vibe"], int(new_state.get("tension", 1)))

    # 6. Khoa xung ho doi xung (Reciprocal Pronoun Locking) — Case #20 bo qua khi noi voi ca nhom
    if not dec.get("is_group_address"):
        pair_key = dec.get("user_pronoun_pair")
        lock_cid = dec.get("pronoun_lock_target")
        if not pair_key and sp in (pack.get("characters") or {}) and not is_pronoun_locked(new_state, sp) and last_user:
            det_pair = rpformat.detect_user_pronoun_pair(last_user, pack, sp)
            if det_pair:
                pair_key, lock_cid = det_pair, sp
        if pair_key and lock_cid in (pack.get("characters") or {}) and not is_pronoun_locked(new_state, lock_cid):
            ug = rpformat.gender_of(pack, "user")
            cg = rpformat.gender_of(pack, lock_cid)
            recip = rpformat.infer_reciprocal(pair_key, ug, cg)
            if recip:
                u_pair, c_pair = recip
                edges = new_state.setdefault("relationships", {}).setdefault("edges", {})
                raw_world_edges = (pack.get("relationships") or {}).get("edges") or {}
                u2c = edges.setdefault("user", {}).get(lock_cid) or rpformat._resolve_sparse_edge(pack, raw_world_edges, "user", lock_cid)
                if u2c.get("lock") != "manual":
                    u2c["default"] = {**(u2c.get("default") or {}), "self": u_pair["self"], "call": u_pair["call"]}
                    u2c["is_fallback"] = False
                    u2c["lock"] = "observed"
                    edges["user"][lock_cid] = u2c
                c2u = edges.setdefault(lock_cid, {}).get("user") or rpformat._resolve_sparse_edge(pack, raw_world_edges, lock_cid, "user")
                authored_c2u = rpformat.has_authored_pronouns(pack, lock_cid, "user")
                if not authored_c2u and c2u.get("is_fallback") and should_reciprocate(pack, new_state, lock_cid) and c2u.get("lock") != "manual":
                    c2u["default"] = {**(c2u.get("default") or {}), "self": c_pair["self"], "call": c_pair["call"]}
                    ov = dict(c2u.get("overrides") or {})
                    ov["private"] = {"self": c_pair["self"], "call": c_pair["call"]}
                    ov["public_formal"] = {"self": c_pair["self"], "call": c_pair["call"]}
                    ov["tense"] = {"self": c_pair["self"], "call": c_pair["call"]}
                    c2u["overrides"] = ov
                    c2u["is_fallback"] = False
                    c2u["lock"] = "observed"
                elif authored_c2u and c2u.get("lock") == "observed":
                    rpformat.restore_authored_pronouns(pack, new_state)
                edges[lock_cid]["user"] = c2u

    return rpformat.sync_legacy_state(pack, new_state), extra_cost




def summary_due(history, state, prev_loc=None, new_loc=None, prev_day=None, new_day=None):
    """Sawtooth trigger: >= 16 luot trong Working Memory, hoac doi canh/ngay moi (>= 4 luot)."""
    history = rp_history(history)
    upto = int(state.get("summarized_upto", state.get("tom_tat_upto", 0)))
    working_len = len(history) - upto
    if working_len >= SAWTOOTH_MAX:
        return True
    scene_switched = (prev_loc and new_loc and prev_loc != new_loc) or (prev_day is not None and new_day is not None and prev_day != new_day)
    return bool(scene_switched and working_len >= SCENE_MIN_SWITCH)


def summary_range(history, state, prev_loc=None, new_loc=None, prev_day=None, new_day=None):
    """Tra ve (upto, end) theo Sawtooth: cat khoi 8 khi >= 16, hoac cat het canh cu khi doi canh."""
    history = rp_history(history)
    upto = int(state.get("summarized_upto", state.get("tom_tat_upto", 0)))
    working_len = len(history) - upto
    if working_len >= SAWTOOTH_MAX:
        return upto, upto + (SAWTOOTH_MAX - SAWTOOTH_MIN)  # cat dung khoi 8 cu nhat -> con lai 8..
    scene_switched = (prev_loc and new_loc and prev_loc != new_loc) or (prev_day is not None and new_day is not None and prev_day != new_day)
    if scene_switched and working_len >= SCENE_MIN_SWITCH:
        return upto, max(upto, len(history) - 1)
    return upto, upto


def summary_messages(pack, state, history, end_override=None):
    """Format cung 4 muc cho Scene Summary (Python tu dien tieu de [Thoi gian | Dia diem | Co mat])."""
    history = rp_history(history)
    upto = int(state.get("summarized_upto", state.get("tom_tat_upto", 0)))
    end = end_override if end_override is not None else max(upto, len(history) - SAWTOOTH_MIN)
    slice_hist = history[upto:end]
    chunk = transcript(slice_hist, pack, n=10 ** 6)
    locs = state.get("locations") or pack.get("locations") or {}
    user_loc = ((state.get("entities") or {}).get("user") or {}).get("location_id") or state.get("dia_diem")
    loc_name = (locs.get(user_loc) or {}).get("name") or user_loc
    clk = rpformat.format_clock(state["clock"]) if isinstance(state.get("clock"), dict) else state.get("thoi_gian", "?")
    present_names = [user_name_of(pack)] + [name_of(pack, c) for c in rpformat.co_located_npcs(pack, state)]
    header = f"[{clk} | {loc_name} | Có mặt: {', '.join(present_names)}]"
    return end, header, [
        {"role": "system", "content": prompts.get_text("post_render.scene_summary_sys")},
        {
            "role": "user",
            "content": prompts.render("post_render.scene_summary_user", header=header, chunk=chunk),
        },
    ]


def arc_merge_messages(old_arc, dropped_scene_text):
    return [
        {"role": "system", "content": prompts.get_text("post_render.arc_merge_sys")},
        {
            "role": "user",
            "content": prompts.render("post_render.arc_merge_user", old_arc=old_arc or "(chưa có)", dropped_scene_text=dropped_scene_text),
        },
    ]


def apply_scene_summary(pack, state, header, body_text, end, arc_text=None):
    """Hop nhat ket qua Scene Summary vao Session State (2 tang: 5 recent_scenes -> story_arc)."""
    new_state = copy.deepcopy(ensure_v2_state(pack, state))
    full_scene = f"{header}\n{body_text.strip()}"
    scenes = list(new_state.get("recent_scenes") or [])
    scenes.append({"header": header, "text": full_scene, "upto": end})
    dropped = None
    if len(scenes) > MAX_RECENT_SCENES:
        dropped = scenes.pop(0)
        if arc_text is not None:
            new_state["story_arc"] = arc_text.strip()
        else:
            prev_arc = (new_state.get("story_arc") or "").strip()
            new_state["story_arc"] = (prev_arc + "\n" + dropped["text"]).strip()[-1500:]
    new_state["recent_scenes"] = scenes
    new_state["summarized_upto"] = max(int(new_state.get("summarized_upto", 0)), int(end))
    return rpformat.sync_legacy_state(pack, new_state), dropped


def _post_npc_moves(pack, state, passage, speaker, actors):
    """Only propose explicit NPC actions with one mapped destination per actor."""
    locations = state.get("locations") or pack.get("locations") or {}
    moves = {}
    for cid in actors:
        found = set()
        for phrase, clause in _location_action_phrases(pack, passage, "in_person", npc=cid, scene=(cid != speaker)):
            # Doorway/transit do not establish arrival; let presence keep its own guards.
            if _is_at_door_text(clause) or _is_in_transit_text(clause):
                continue
            matched = _match_movement_destination(locations, phrase)
            if not matched or len(matched) != 1:
                found.add(None)
            else:
                found.update(matched)
        if len(found) == 1 and None not in found:
            target = next(iter(found))
            if state["entities"][cid].get("location_id") != target:
                moves[cid] = target
    return moves


def _post_dialogue_delta(answer, passage, *, chain=False):
    """Use probability as a modest fallback; do not turn ambiguity into a skip."""
    answer = answer if isinstance(answer, dict) else {}
    raw = answer.get("choice")
    if raw not in DIALOGUE_TIME_DELTAS or not str(passage or "").strip():
        return "instant", "missing_signal"
    conf = _decision_number(answer.get("confidence"), 0, 1) or 0
    probs = answer.get("probabilities")
    probs = {key: p for key, value in probs.items() if key in DIALOGUE_TIME_DELTAS
             and (p := _decision_number(value, 0, 1)) is not None} if isinstance(probs, dict) else {}
    p_choice = probs.get(raw, 0)
    mass = sum(p for key, p in probs.items() if key != "instant")
    substantive = len(re.findall(r"\w+", str(passage))) >= 6 and not _is_short_passive_turn(passage)
    choice, why = "instant", "low_evidence"
    if conf >= 0.55:
        choice, why = raw, "confidence"
    elif substantive and raw in ("brief", "short") and p_choice >= 0.75:
        choice, why = raw, "strong_choice_probability"
    elif substantive and raw != "instant" and (p_choice >= 0.45 or 0.55 <= mass <= 1.01):
        choice, why = "dialogue", "non_instant_probability"
    elif substantive and probs.get("dialogue", 0) > 0 and "instant" in probs and probs["dialogue"] >= probs["instant"]:
        choice, why = "dialogue", "dialogue_floor"
    if chain and choice in ("dialogue", "brief"):
        return "instant", "chain_duplicate"
    return choice, why


def update_state(
    api_key,
    decide_model,
    extract_model,
    pack,
    state,
    history,
    owed=(),
    arriving=(),
    decision_provider=None,
    skip_chain=False,
    turn_source=None,
):
    """Pha 5: He qua Post-Render, Hard Memory (known_by & fact_reveal), Graph & Chain."""
    history = rp_history(history)
    state = ensure_v2_state(pack, state)
    dp = decision_provider or DecisionProvider(api_key, decide_model)
    cast = cast_by_id(pack)
    user = user_name_of(pack)
    ch = state.get("active_channel") or {"channel_type": "in_person", "participants": ["user"] + rpformat.co_located_npcs(pack, state)}
    ch_type = ch.get("channel_type", "in_person")
    ch_participants = list(ch.get("participants") or ["user"])
    channel_npcs = [c for c in ch_participants if c in cast]
    last_speaker = history[-1]["speaker"] if history else None
    is_single_chat = (len(cast) == 1)

    passage = str(history[-1].get("content") or "") if history else ""
    recent = transcript(history[:-1], pack, 2, identify=True)
    latest = transcript(history, pack, 1, identify=True)
    st_text = (f"[TRẠNG THÁI TRƯỚC]\n{state_text(pack, state, identify=True)}"
               f"\n\n[NGỮ CẢNH TRƯỚC ĐÓ — CHỈ THAM KHẢO]\n{recent}"
               f"\n\n[ĐOẠN VỪA CAM KẾT]\n{latest}")

    q = {
        "dialogue_time_delta": {
            "type": "choice",
            "criteria": DIALOGUE_TIME_DELTAS,
            "instructions": prompts.get_text("post_render.dialogue_time_delta"),
        },
        "do_cang": {
            "type": "score",
            "criteria": TENSION,
            "instructions": prompts.get_text("post_render.do_cang"),
        },
        "scene_vibe": {
            "type": "choice",
            "criteria": SCENE_VIBE_CRITERIA,
            "instructions": prompts.get_text("post_render.scene_vibe"),
        },
        "mem_worthy": {
            "type": "noul",
            "instructions": prompts.get_text("post_render.mem_worthy"),
        },
    }

    if ch_type == "in_person" and not is_single_chat:
        for cid, c in cast.items():
            q[f"co_mat__{cid}"] = {
                "type": "noul",
                "instructions": prompts.render(
                    "post_render.co_mat", char_name=f"{c['name']} [id: {cid}]", char_short=c["short"],
                ) + " Không được coi việc không nhắc tên là dấu hiệu đã rời cảnh.",
            }

    actor_ids = channel_npcs if last_speaker == SCENE_SPEAKER else ([last_speaker] if last_speaker in cast else [])
    narrated = _strip_dialogue_quotes(passage)
    on_page, _, _ = _resolve_character_mentions(cast, narrated)
    relevant = channel_npcs if ch_type != "in_person" else list(dict.fromkeys(channel_npcs + rpformat.co_located_npcs(pack, state)))
    state_actors = list(dict.fromkeys(actor_ids + [cid for cid in on_page if cid in relevant]))
    npc_moves = _post_npc_moves(pack, state, passage, last_speaker, state_actors) if ch_type == "in_person" else {}
    locs = state.get("locations") or pack.get("locations") or {}
    for cid, target in npc_moves.items():
        q[f"location_after__{cid}"] = {
            "type": "choice", "criteria": {"unchanged": "Chưa đến / không có hành động thật", target: locs[target].get("name") or target},
            "instructions": (f"Chỉ dựa vào [ĐOẠN VỪA CAM KẾT]: {cast[cid]['name']} [{cid}] "
                             "đã thực sự tới điểm đến này chưa? Không tính dự định, câu hỏi, lời mời, đứng ngoài cửa hay chỉ nhìn về phía đó."),
        }
    for cid in state_actors:
        q[f"appearance_activity__{cid}"] = {
            "type": "noul",
            "instructions": (f"Trong [ĐOẠN VỪA CAM KẾT], {cast[cid]['name']} [{cid}] có thực sự thay/mặc trang phục mới "
                             "hoặc bắt đầu/kết thúc một hoạt động kéo dài không? Không tính lời thoại về dự định, nhắc lại cũ, ánh mắt hay cử chỉ thoáng qua. "
                             "Chỉ tính hành động rõ ràng của chính nhân vật này."),
        }
        q[f"mood__{cid}"] = {
            "type": "choice",
            "criteria": {"unchanged": "Không có bằng chứng tâm trạng thay đổi", **MOODS},
            "instructions": prompts.render("post_render.mood", char_name=f"{cast[cid]['name']} [id: {cid}]")
            + f" Trước lượt: {(state['entities'].get(cid) or {}).get('mood', 'normal')}. Chỉ xét bằng chứng trong câu trả lời mới nhất.",
        }
    relationship_checks = turn_state.relationship_checks(
        pack, state, actor_ids, ch_participants,
        render_prompt=lambda source, target: prompts.render("post_render.rel_shift", char_name=source, user=target),
    )
    q.update({key: question for key, (_, _, question) in relationship_checks.items()})

    # fact_reveal cho cac bi mat / su that chua lo het cho nguoi co mat / trong kenh (Case #14)
    vis_pool = set(ch_participants) | set(rpformat.co_located_npcs(pack, state))
    reveal_candidates = []
    for fact in state.get("hard_memory") or []:
        if fact.get("status") == "superseded":
            continue
        kb = set(fact.get("known_by") or [])
        if "all" in kb:
            continue
        if ("user" in kb or last_speaker in kb) and not vis_pool.issubset(kb):
            reveal_candidates.append(fact)
    for fact in reveal_candidates[:4]:
        q[f"fact_reveal__{fact['id']}"] = {
            "type": "noul",
            "instructions": prompts.render("post_render.fact_reveal", fact_text=fact["text"]),
        }

    # Phan ung day chuyen trong kenh hien tai (Case #26: khong hoi lai nguoi da noi trong cung chain)
    chain_said = recent_chain_speakers(history)
    chain_depth = max(0, len(chain_said) - 1)
    disable_chain = bool(skip_chain or last_speaker == SCENE_SPEAKER)
    if not is_single_chat and not disable_chain:
        for cid in channel_npcs:
            if cid != last_speaker and cid not in chain_said:
                q[f"chen__{cid}"] = {
                    "type": "noul",
                    "instructions": prompts.render(
                        "post_render.chen", char_name=f"{cast[cid]['name']} [id: {cid}]",
                        char_short=cast[cid]["short"], user=user,
                    ),
                }

    res = dp.ask({"noi_dung": st_text}, q)
    a = _decision_answers(q, res.get("answers"))
    res = {**res, "answers": a}
    extra_cost = float(res["cost"] or 0)

    new_state = copy.deepcopy(state)
    user_loc = new_state["entities"]["user"]["location_id"]
    before_present = set(rpformat.co_located_npcs(pack, state))

    # 1. Clock Post-Render (+ Case #16: npc_chain khong cong don thoi gian)
    time_answer = a.get("dialogue_time_delta") or {}
    dt_choice, dt_reason = _post_dialogue_delta(
        time_answer, passage, chain=(len(chain_said) >= 2 if turn_source is None else turn_source == "npc_chain"),
    )
    new_state["clock"] = rpformat.apply_time_delta(new_state["clock"], dt_choice)

    # 2. Explicit mapped arrivals override the coarse presence vote, not player agency.
    location_updates = {}
    for cid, dest in npc_moves.items():
        answer = a.get(f"location_after__{cid}") or {}
        if answer.get("choice") != dest or (_decision_number(answer.get("confidence"), 0, 1) or 0) < 0.55:
            continue
        ent = new_state["entities"][cid]
        ent["location_id"] = dest
        ent.pop("at_door", None)
        ent.pop("transit", None)
        ent["entered_turn"] = len(history)
        location_updates[cid] = dest

    if ch_type == "in_person" and (not is_single_chat or location_updates):
        for cid in cast:
            if cid in location_updates or is_single_chat:
                continue
            answer = a.get(f"co_mat__{cid}") or {}
            if "noul" not in answer:
                continue
            p = float(answer["noul"])
            if cid in before_present:
                # Hysteresis: chi roi canh khi p <= CONF_LOW (0.25)
                if p <= CONF_LOW and cid != last_speaker:
                    # Presence does not establish a destination.
                    new_state["entities"][cid]["location_id"] = None
                    new_state["entities"][cid].pop("at_door", None)
            elif new_state["entities"][cid].get("at_door") == user_loc:
                # Case #9: Van dung ngoai cua, khong keo vao trong phong qua co_mat neu cua chua mo
                continue
            else:
                thresh = ARRIVE_THRESHOLD if cid in arriving else CONF_HIGH
                if p >= thresh:
                    new_state["entities"][cid]["location_id"] = user_loc
                    new_state["entities"][cid]["entered_turn"] = len(history)
        new_present = rpformat.co_located_npcs(pack, new_state)
        at_door_kept = [c for c in ch_participants if c != "user" and new_state["entities"].get(c, {}).get("at_door") == user_loc]
        new_state["active_channel"]["participants"] = ["user"] + list(dict.fromkeys(new_present + at_door_kept))
    else:
        new_present = rpformat.co_located_npcs(pack, new_state)

    # 3. Tension, Scene Vibe, Mood & Silence turns (+ Case #18 guard neu NPC dang happy)
    score_tension = max(0, min(4, int(round(float((a.get("do_cang") or {}).get("score", new_state["tension"]))))))
    sv_ans = a.get("scene_vibe") or {}
    sv_choice = sv_ans.get("choice", "")
    sv_conf = float(sv_ans.get("confidence", 0))
    if sv_choice in SCENE_VIBES and (sv_conf >= 0.50 or not new_state.get("scene_vibe")):
        new_state["scene_vibe"] = sv_choice
    else:
        new_state["scene_vibe"] = resolve_scene_vibe(new_state)[0]

    new_state["tension"] = score_tension
    if new_state["scene_vibe"] != "relaxed":
        new_state["tension"] = max(score_tension, VIBE_TO_TENSION.get(new_state["scene_vibe"], score_tension))

    for cid in state_actors:
        mood_answer = a.get(f"mood__{cid}") or {}
        mood = mood_answer.get("choice")
        if isinstance(mood, str) and mood in MOODS and (_decision_number(mood_answer.get("confidence"), 0, 1) or 0) >= 0.50:
            new_state["entities"][cid]["mood"] = mood
    if last_speaker in cast and new_state["entities"][last_speaker].get("mood") == "happy":
        if new_state["tension"] >= 3:
            new_state["tension"] = 2
        if new_state.get("scene_vibe") == "conflict":
            new_state["scene_vibe"] = "lively"

    for cid in cast:
        ent = new_state["entities"][cid]
        if cid == last_speaker or (last_speaker == SCENE_SPEAKER and cid in ch_participants):
            ent["silence_turns"] = 0
        elif cid in new_state["active_channel"]["participants"] or cid in new_present:
            ent["silence_turns"] = int(ent.get("silence_turns", 0)) + 1

    relationship_shifts = turn_state.apply_relationship_shifts(new_state, relationship_checks, a, 0.65, probability=0.70)

    visual_candidates = [cid for cid in state_actors if
                         (_decision_number((a.get(f"appearance_activity__{cid}") or {}).get("noul"), 0, 1) or 0) >= 0.65]
    character_updates, character_extract_error = {}, None
    if visual_candidates and narrated and has_extract_auth(api_key, extract_model):
        visual_context = {}
        for cid in visual_candidates:
            appearance = (pack["characters"].get(cid) or {}).get("appearance") or {}
            ent = new_state["entities"][cid]
            visual_context[cid] = {"name": cast[cid]["name"], "outfits": appearance.get("outfits") or {},
                                   "current_outfit": ent.get("outfit"), "activity": ent.get("activity")}
        try:
            visual_prompt = (
                'Trả đúng JSON {"updates":[{"id":"...", "outfit":"canonical_id", "outfit_evidence":"...", '
                '"activity":"...", "activity_evidence":"..."}]}. Chỉ xét đoạn kể mới nhất, không suy diễn. '
                'Với mỗi trường đổi, trích nguyên văn cụm từ trong đoạn kể làm bằng chứng có hành động cụ thể. '
                'Chỉ cập nhật outfit nếu thực sự thay/mặc và khớp ID có sẵn. Chỉ cập nhật activity khi hoạt động '
                'kéo dài thực sự bắt đầu hoặc kết thúc; dùng "" nếu kết thúc mà không có hoạt động thay thế. '
                'Bỏ các trường không đổi hoặc không rõ. Không dùng lời thoại, dự định, lời mời hay cử chỉ thoáng qua.'
            )
            visual_obj, c = extract_json(api_key, extract_model, visual_prompt,
                f"[NHÂN VẬT HỢP LỆ]\n{json.dumps(visual_context, ensure_ascii=False)}\n\n[ĐOẠN KỂ MỚI NHẤT]\n{narrated}", max_tokens=420)
            extra_cost += c
            character_updates = turn_state.apply_character_updates(new_state, visual_context, visual_obj, narrated)
        except Exception as err:
            character_extract_error = type(err).__name__

    # 5. fact_reveal -> mo rong known_by (bao gom ca nguoi co mat tai cho khi dua man hinh xem - Case #14)
    revealed_ids = []
    reveal_viewers = list(dict.fromkeys(list(new_state["active_channel"]["participants"]) + list(new_present)))
    for fact in new_state.get("hard_memory") or []:
        fid = fact["id"]
        if f"fact_reveal__{fid}" in a and float(a[f"fact_reveal__{fid}"].get("noul", 0)) >= 0.75:
            kb = list(fact.get("known_by") or [])
            for p in reveal_viewers:
                if p not in kb:
                    kb.append(p)
            fact["known_by"] = kb
            fact["status"] = "revealed"
            revealed_ids.append(fid)

    # 6. mem_worthy -> Extractor JSON -> hard_memory (Case #22 supersedes_ids + Case #23 lie detection)
    mem_p = _decision_number((a.get("mem_worthy") or {}).get("noul"), 0, 1) or 0
    added_fact = None
    extract_err = None
    if mem_p >= 0.60 and passage.strip() and has_extract_auth(api_key, extract_model):
        try:
            sys_p = prompts.get_text("post_render.mem_extractor_sys")
            valid_ids = ", ".join(["user"] + list(cast.keys()))
            # Prior facts are only context, and only if every witness may already know them.
            witnesses = list(dict.fromkeys(ch_participants))
            facts = new_state.get("hard_memory") or []
            visible_facts = [f for f in facts if f.get("status") in ("active", "secret", "revealed")
                             and ("all" in (f.get("known_by") or []) or set(witnesses) <= set(f.get("known_by") or []))][-8:]
            visible_ctx = "\n".join(f"- {f['id']}: {f['text']}" for f in visible_facts)
            sys_p += ("\nChỉ lưu sự kiện trong [ĐOẠN VỪA CAM KẾT]; không chép sự thật cũ, không biến lời khẳng định thành sự thật. "
                      "Trả evidence là trích dẫn nguyên văn có ý nghĩa trong chính đoạn này; không có thì trả {}.")
            obj, c = extract_json(api_key, extract_model, sys_p,
                f"ID thực thể: {valid_ids}\n[NGỮ CẢNH ĐÃ BIẾT]\n{visible_ctx}\n\n[ĐOẠN VỪA CAM KẾT]\n{passage}", max_tokens=340)
            extra_cost += c
            fact = turn_state.validated_memory(obj, passage, facts, set(cast) | {"user"})
            if fact:
                ftext, entities, keywords, supersedes = fact
                fid = f"fact_{len(facts) + 1}_{int(time.time()) % 10000}"
                added_fact = {
                    "id": fid, "time": rpformat.format_clock(new_state["clock"]), "text": ftext,
                    "entities": entities or witnesses, "known_by": witnesses,
                    "keywords": keywords or rpformat._auto_keywords(ftext), "status": "active",
                }
                for f in visible_facts:
                    if f.get("id") in supersedes and f.get("status") == "active":
                        f["status"] = "superseded"
                new_state["hard_memory"].append(added_fact)
        except Exception as err:
            extract_err = str(err)

    # 7. Chain interrupt (Case #26: chong vong lap bong ban, tang nguong theo depth, moi NPC toi da 1 lan/nhip chain)
    ch_npcs_now = [c for c in new_state["active_channel"]["participants"] if c in cast]
    if disable_chain:
        chen, fresh, new_owed, owed_ok, nxt = {}, [], [], [], None
        new_state["owed"] = []
        requested_pending = []
    else:
        chen = {cid: float(a[k]["noul"]) for cid in ch_npcs_now if (k := f"chen__{cid}") in a}
        fresh = [c for c in new_present if c not in before_present and c != last_speaker and c not in chain_said] if ch_type == "in_person" else []
        eligible = {cid for cid in ch_npcs_now if cid != last_speaker and cid not in chain_said}
        requested_pending = [cid for cid in (new_state.get("requested_replies") or []) if cid in eligible]
        new_owed = list(dict.fromkeys(requested_pending + [cid for cid in owed if cid in eligible] + fresh))
        new_state["owed"] = new_owed

        owed_ok = [c for c in new_owed if c not in chain_said]
        if owed_ok:
            nxt = owed_ok[0]
        elif chain_depth >= 2:
            nxt = None
        else:
            base_th = CHAIN_THRESHOLD if chain_depth == 0 else 0.80
            quiet_th = QUIET_THRESHOLD if chain_depth == 0 else 0.65
            need = lambda c: quiet_th if int(new_state["entities"][c].get("silence_turns", 0)) >= QUIET_TURNS else base_th
            ok = [c for c in chen if c not in chain_said and chen[c] >= need(c)]
            nxt = max(ok, key=chen.get) if ok else None
    new_state["requested_replies"] = requested_pending

    new_state = rpformat.sync_legacy_state(pack, new_state)
    th_5 = {
        "scene_vibe": "conf >= 0.50",
        "mem_worthy": ">= 0.60",
    }
    eff_5 = {
        "dialogue_time_delta": f"{time_answer.get('choice', 'missing')} → {dt_choice} ({dt_reason})",
        "do_cang": f"tension={new_state['tension']}",
        "scene_vibe": f"{SCENE_VIBES[new_state['scene_vibe']]} ({new_state['scene_vibe']})",
        "mem_worthy": f"Trích xuất fact: {added_fact['text']}" if added_fact else ("Bỏ qua" if mem_p < 0.60 else (f"Lỗi: {extract_err}" if extract_err else "Không có")),
    }
    for k in q:
        if k.startswith("co_mat__"):
            cid = k.split("__", 1)[1]
            th_5[k] = f"<= {CONF_LOW} rời | >= {ARRIVE_THRESHOLD if cid in arriving else CONF_HIGH} vào"
            eff_5[k] = "Có mặt" if cid in new_present else "Vắng mặt"
        elif k.startswith("location_after__"):
            cid = k.split("__", 1)[1]
            th_5[k] = "conf >= 0.55 + hành động đến địa điểm có sẵn"
            eff_5[k] = location_updates.get(cid, "Không đổi")
        elif k.startswith("appearance_activity__"):
            cid = k.split("__", 1)[1]
            th_5[k] = "noul >= 0.65 + bằng chứng trong đoạn mới"
            eff_5[k] = ", ".join(character_updates.get(cid, {})) or "Không đổi"
        elif k.startswith("mood__"):
            cid = k.split("__", 1)[1]
            th_5[k] = "conf >= 0.50"
            eff_5[k] = MOODS.get(new_state["entities"][cid].get("mood", "normal"), "")
        elif k in relationship_checks:
            th_5[k] = "conf >= 0.65 hoặc p(choice) >= 0.70"
            shift = relationship_shifts.get(k)
            eff_5[k] = f"{shift['choice']} · mức {shift['level']}" if shift else "Không đổi"
        elif k.startswith("fact_reveal__"):
            fid = k.split("__", 1)[1]
            th_5[k] = ">= 0.75"
            eff_5[k] = "Đã lộ cho phòng" if fid in revealed_ids else "Giữ kín"
        elif k.startswith("chen__"):
            cid = k.split("__", 1)[1]
            th_5[k] = f">= {QUIET_THRESHOLD if int(new_state['entities'][cid].get('silence_turns', 0)) >= QUIET_TURNS else CHAIN_THRESHOLD}"
            eff_5[k] = "Chọn chen lời" if cid == nxt else "Im lặng"
    dec_trace_5 = _build_decision_trace("Pha 5 (Cập nhật Trạng thái & Bộ nhớ)", {"noi_dung": st_text}, q, res, th_5, eff_5)
    dec_trace_5["extractor"] = added_fact["text"] if added_fact else None
    detail = {
        "scene_vibe": new_state["scene_vibe"],
        "scene_vibe_label": SCENE_VIBES[new_state["scene_vibe"]],
        "co_mat_p": {c: round(a[f"co_mat__{c}"]["noul"], 2) for c in cast if "noul" in a.get(f"co_mat__{c}", {})},
        "chen_p": {c: round(p, 2) for c, p in chen.items()},
        "next_speaker": nxt,
        "next_requested": nxt in requested_pending,
        "next_why": (
            ("vừa bước vào, chưa nói câu nào" if nxt in fresh else "chưa đáp lời người chơi")
            if owed_ok else (
                "im lặng lâu, muốn chen vào"
                if nxt and int(new_state["entities"][nxt].get("silence_turns", 0)) >= QUIET_TURNS
                else "muốn chen vào"
            )
        ) if nxt else None,
        "owed": [cast[c]["name"] for c in new_owed if c in cast],
        "dialogue_time_delta": dt_choice,
        "dialogue_time_reason": dt_reason,
        "relationship_shifts": list(relationship_shifts.values()),
        "location_updates": location_updates,
        "character_updates": character_updates,
        "character_extract_error": character_extract_error,
        "mem_worthy_p": round(mem_p, 2),
        "added_fact": added_fact["text"] if added_fact else None,
        "revealed_facts": revealed_ids,
        "extract_error": extract_err,
        "decision_trace": dec_trace_5,
    }
    return new_state, {"cost": extra_cost, "secs": res["secs"], **detail}
