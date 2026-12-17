"""Player-line parsing shared by Stage 2: addressees, movement, channel and clock cues, decision traces."""

import copy
import re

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
from .compiler import match_keywords, resolve_scene_vibe, state_text, transcript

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
