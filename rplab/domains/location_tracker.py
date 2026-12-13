"""Domain 2B: Character Location Question Pool & Chat-Driven Movement Tracker (User + NPCs)."""

from __future__ import annotations

import copy
import re
from typing import Any, Callable

from . import living_world, pools, presence, spatial
from rplab.epistemic import continuity
from rplab.epistemic.embeddings import normalize_vi_en
from rplab.pipeline import request_budget as rb

_QUOTED_RE = re.compile(r'“[^”]*”|"[^"]*"|‘[^’]*’|\'[^\']*\'')
_ITALIC_RE = re.compile(r"\*([^*\n]+)\*")

_NEGATED_OR_PLAN_RE = re.compile(
    r"\b(?:chưa|không|chẳng|đừng|khỏi|định|sẽ|nếu|dự\s+định|muốn|sắp|tính|suýt|ngừng|dừng\s+lại|ngồi\s+lại|ở\s+lại|"
    r"khao\s+khát|mong(?:\s+muốn)?|nóng\s+lòng|sốt\s+ruột|chờ(?:\s+đợi)?|ước(?:\s+gì)?|hy\s+vọng|"
    r"nghĩ\s+(?:đến|tới)\s+(?:việc|chuyện)|hẹn|rủ|đề\s+nghị)\s+"
    r"(?:(?:được|sẽ|phải|có\s+thể|nhanh(?:\s+chóng)?|sớm|mau(?:\s+chóng)?|ngay(?:\s+lập\s+tức)?|tự|cùng)\s+){0,3}"
    r"(?:đi|về|rời|bước|sang|qua|ra|vào|tới|đến|bỏ\s+đi)\b",
    re.I,
)
_FIRST_PERSON_RE = re.compile(r"\b(?:tôi|mình|tao|tớ|anh|em|chúng\s+tôi|tụi\s+mình|hai\s+đứa\s+mình)\b", re.I)

_DOORWAY_RE = re.compile(
    r"\b(?:gõ\s+cửa|đứng\s+(?:chờ\s+)?ngoài\s+cửa|thập\s+thò\s+ngoài\s+cửa|đứng\s+ngay\s+cửa|áp\s+tai\s+vào\s+cửa)\b",
    re.I,
)
_TRANSIT_ONLY_RE = re.compile(
    r"\b(?:trên\s+đường\s+(?:đi\s+)?(?:ra|về|tới|đến|sang|qua|lên|xuống|vào)|bắt\s+đầu\s+cuốc\s+bộ\s+về|"
    r"đang\s+(?:đi\s+bộ|đạp\s+xe|lái\s+xe|chạy\s+xe|ngồi\s+(?:xe|tàu|taxi|grab))\s+(?:tới|đến|về|sang))\b",
    re.I,
)
# Explicit movement verb followed by a destination phrase
_MOVE_DEST_RE = re.compile(
    r"\b(?:bước\s+(?:ra|vào|sang|tới|đến|xuống|lên)|"
    r"đi\s+(?:bộ\s+)?(?:ra|vào|sang|qua|tới|đến|xuống|lên|về)|"
    r"chạy\s+(?:ra|vào|sang|qua|tới|đến|xuống|lên|về)|"
    r"kéo\s+[\w\s]{1,20}?\s+(?:ra|vào|sang|qua|về)|"
    r"dắt\s+[\w\s]{1,20}?\s+(?:ra|vào|sang|qua|về)|"
    r"đẩy\s+cửa\s+(?:bước\s+)?vào|mở\s+cửa\s+bước\s+(?:vào|ra)|"
    r"rời\s+(?:khỏi\s+)?[\w\s]{0,20}?\s*(?:để\s+)?(?:đi\s+|bước\s+)?(?:sang|qua|về|tới|ra|xuống|lên)|"
    r"ghé\s+(?:qua|vào|về)|di\s+chuyển\s+(?:sang|tới|về|ra|vào)|về\s+tới|đến\s+nơi|"
    r"quay\s+(?:trở\s+)?(?:lại|về|vào|ra|lên|xuống)|trở\s+(?:lại|về|vào|ra|lên|xuống)|"
    r"trên\s+đường\s+(?:đi\s+)?(?:ra|về|tới|đến|sang|qua|lên|xuống|vào)|"
    r"(?:bắt|đón|gọi|lên)\s+(?:xe\s+buýt|xe\s+ôm|xe|taxi|grab|tàu|máy\s+bay)(?:\s+[\wÀ-ỹ]+){0,2}?\s+(?:ra|về|tới|đến|sang|qua|lên|xuống|vào)|"
    r"(?:đạp|lái|chạy|phóng)\s+xe\s+(?:ra|về|tới|đến|sang|qua|lên|xuống|vào))\s+"
    r"([^,.;!?\n*]{2,55})",
    re.I,
)
_BARE_MOVE_RE = re.compile(
    r"^(?:(?:liền|bèn|vội(?:\s+vàng)?|lại|rồi|cũng|đã|vừa|mới|lập\s+tức|lặng\s+lẽ|từ\s+từ)\s+){0,2}"
    r"(về|lên|xuống|vào|ra|sang|qua|tới|đến)\s+([^,.;!?\n*]{2,55})",
    re.I,
)
_SUBJECT_PRONOUN_RE = re.compile(
    r"^(?:(?:còn|riêng|lúc\s+này|sau\s+đó)\s+)?(?:tôi|mình|tao|tớ|tui|anh|em|chị|cô|cậu|nó|họ|chúng\s+tôi|tụi\s+mình|"
    r"cả\s+(?:đám|nhóm|hội|bọn)|mọi\s+người|hai\s+đứa(?:\s+mình)?)\b\s*",
    re.I,
)
_ONGOING_LOC_RE = re.compile(
    r"\bđang\s+(?:đi|đứng|ngồi|chờ|đợi|ở)\s+(?:ở|tại|trên|dưới|ngoài|trong)\s+([^,.;!?\n*]{2,45})",
    re.I,
)
_COLLECTIVE_GROUP_RE = re.compile(
    r"\b(?:cả\s+(?:đám|nhóm|hội|bọn|phòng)|mọi\s+người|tất\s+cả|tụi\s+mình|chúng\s+tôi|mấy\s+đứa)\b",
    re.I,
)
# Unspecified room departure (leaving current room / hallway / going home without a mapped room name)
_DEPART_ROOM_RE = re.compile(
    r"\b(?:mở\s+cửa\s+(?:bước|đi)\s+ra(?:\s+ngoài)?|"
    r"(?:bước|đi)\s+ra\s+ngoài\b|"
    r"(?:đã\s+)?ra\s+khỏi\s+(?:cổng|phòng|thư\s+viện|quán|trường|hành\s+lang|ban\s+công|sảnh|sân|lớp|nhà\s+xe|khu\s+vực|căn\s+tin|nơi\s+này)|"
    r"rời\s+khỏi\s+(?:phòng|bàn|chỗ|thư\s+viện|quán|đây|cổng|hành\s+lang|ban\s+công|sảnh|sân|lớp|nhà\s+xe|khu\s+vực|căn\s+tin|nơi\s+này)|"
    r"rời\s+(?:phòng|đi)\b|\bbỏ\s+đi\b|\bra\s+về\b|đi\s+khỏi\s+(?:phòng|đây|quán|lớp)\b|"
    r"(?:quay\s+lưng|quay\s+người|xoay\s+người)\s+(?:bước|đi|bỏ)\s+(?:ra\s+ngoài|đi\s+khỏi|đi\s+ra|đi\s+thẳng|đi\s+về\s+hướng\s+ngược\s+lại)|"
    r"(?:lủi\s+thủi|lặng\s+lẽ|vội\s+vã)\s+(?:bỏ\s+đi|rời\s+đi|đi\s+mất)|"
    r"bước\s+ra\s+khỏi\s+(?:phòng|cửa|hành\s+lang|sảnh)|"
    r"(?:cả\s+(?:đám|nhóm|hội|bọn|phòng)|mọi\s+người|tất\s+cả|tụi\s+mình|chúng\s+tôi|mấy\s+đứa)\s+(?:cùng\s+(?:nhau\s+)?)?(?:thu\s+dọn[^.!?\n]{0,30}?)?(?:ra\s+về|đi\s+về|về\s+nhà|rời\s+đi|rời\s+phòng|giải\s+tán|tan\s+họp)|"
    r"(?:đeo\s+(?:balo|túi)|xách\s+(?:cặp|túi|đồ)|thu\s+dọn\s+xong)[^.!?\n]{0,40}?\b(?:ra\s+về|về\s+trước|rời\s+đi|bước\s+ra))\b",
    re.I,
)
_ABSTRACT_OR_MENTAL_DEPART_RE = re.compile(
    r"(?:\b(?:gạt|vứt|xóa|loại|cắt|lược)\s+bỏ\s+đi\b|"
    r"\bbỏ\s+đi\s+(?:một|những|các|đoạn|phần|câu|chữ|chi\s+tiết|suy\s+nghĩ|ý\s+định)\b|"
    r"\b(?:cảm\s+giác|nỗi|sự|ý\s+nghĩ|suy\s+nghĩ|cơn|áp\s+lực|mệt\s+mỏi|căng\s+thẳng)[^.!?\n]{0,30}\brời\s+đi\b|"
    r"\b(?:nghĩ|tưởng|tính|bàn|nói|nhắc)\b[^.!?\n]{0,35}\b(?:ra\s+về|rời\s+đi|bỏ\s+đi)\b)",
    re.I,
)
_EXPLICIT_USER_EXIT_RE = re.compile(
    r"\b(?:mở\s+cửa\s+(?:bước|đi)\s+ra(?:\s+ngoài)?|(?:bước|đi)\s+ra\s+ngoài|"
    r"(?:đã\s+)?ra\s+khỏi\s+(?:cổng|phòng|thư\s+viện|quán|trường|hành\s+lang|ban\s+công|sảnh|sân|lớp|nhà\s+xe|khu\s+vực|căn\s+tin|nơi\s+này)|"
    r"rời\s+(?:khỏi\s+)?(?:phòng|thư\s+viện|quán|đây|cổng|hành\s+lang|ban\s+công|sảnh|sân|lớp|nhà\s+xe|khu\s+vực|căn\s+tin|nơi\s+này)|"
    r"bước\s+ra\s+khỏi\s+(?:phòng|cửa|hành\s+lang|sảnh))\b",
    re.I,
)
# Dynamic new place noun heads permitted for automatic spatial expansion from chat
_NEW_PLACE_HEAD_RE = re.compile(
    r"^((?:phòng\s+trọ|nhà\s+trọ|khu\s+trọ|trọ|ký\s+túc\s+xá|ktx|căn\s+tin|quán\s+[\wÀ-ỹ]+|"
    r"nhà\s+xe|thang\s+máy|sảnh(?:\s+[\wÀ-ỹ0-9]+)?|bãi\s+(?:đỗ|giữ|gửi)\s+xe|cổng(?:\s+[\wÀ-ỹ0-9]+)?|"
    r"lớp(?:\s+[\wÀ-ỹ0-9]+)?|nhà\s+vệ\s+sinh|toilet(?:\s+(?:nam|nữ))?|wc|nhà\s+tắm|tiệm\s+[\wÀ-ỹ]+|công\s+viên|sân\s+bóng|"
    r"cầu\s+thang(?:\s+bộ)?|hành\s+lang|ban\s+công|sân\s+thượng|sân\s+trường|"
    r"cổng\s+trường|thư\s+viện|phòng\s+[\wÀ-ỹ0-9]+|nhà\s+(?:của\s+|riêng\s+)?[\wÀ-ỹ]+|"
    r"cửa\s+hàng[\wÀ-ỹ\s]*|siêu\s+thị[\wÀ-ỹ\s]*|"
    r"bờ\s+(?:hồ|sông|biển|kè)|bãi\s+(?:biển|cỏ|đất|cát)|hồ(?:\s+bơi)?|bể\s+bơi|sông|biển|đồi|núi|rừng|vườn(?:\s+hoa)?|"
    r"chợ(?:\s+đêm)?|rạp(?:\s+(?:phim|chiếu\s+phim|hát))?|nhà\s+(?:sách|hàng|nghỉ|thuốc|thờ|văn\s+hóa|thi\s+đấu|ga)|"
    r"bệnh\s+viện|phòng\s+khám|trạm\s+(?:y\s+tế|xe\s+buýt|xăng)|cây\s+xăng|ga(?:\s+tàu)?|bến\s+(?:xe|tàu|phà|cảng)|sân\s+bay|"
    r"khách\s+sạn|homestay|căn\s+hộ|chung\s+cư|biệt\s+thự|văn\s+phòng|công\s+ty|xưởng|nhà\s+máy|"
    r"trường(?:\s+[\wÀ-ỹ0-9]+)?|giảng\s+đường|hội\s+trường|phòng\s+thí\s+nghiệm|ký\s+túc|"
    r"trung\s+tâm(?:\s+[\wÀ-ỹ]+)?|bảo\s+tàng|chùa|đền|miếu|nhà\s+thờ|sân\s+vận\s+động|phòng\s+(?:gym|tập)|"
    r"karaoke|bar|pub|club|vũ\s+trường|tiệm|"
    r"phố(?:\s+[\wÀ-ỹ]+)?|con\s+phố|ngõ|hẻm|ngã\s+(?:tư|ba)|vỉa\s+hè|quảng\s+trường|cầu(?:\s+[\wÀ-ỹ]+)?|"
    r"quê(?:\s+nhà)?|làng(?:\s+[\wÀ-ỹ]+)?|thị\s+trấn|thành\s+phố|tỉnh)(?![\wÀ-ỹ])"
    r"(?:\s+(?:của\s+)?[\wÀ-ỹ0-9]+){0,4})",
    re.I,
)
_OBSERVE_OTHER_MOVE_RE = re.compile(
    r"\b(?:nhìn\s+theo(?:\s+(?:bóng|dáng|bước\s+chân))?|trông\s+theo|đưa\s+mắt\s+theo|"
    r"nhìn\s+thấy|thấy|ngắm|để\s+ý\s+thấy|chứng\s+kiến)\s+([^,.;!?\n*]{1,65})",
    re.I,
)
_COMPANION_CUE_RE = re.compile(
    r"\b(?:cùng\s+(?:với\s+)?|đi\s+cùng\s+|khoác\s+tay\s+|nắm\s+tay\s+|kéo\s+|dắt\s+|với\s+|và\s+)",
    re.I,
)
_STEP_SPLIT_RE = re.compile(
    r"\s*(?:,\s*|\b(?:rồi|sau\s+đó|xong|đoạn|tiếp\s+tục)\s+|"
    r"(?=\b(?:đi\s+(?:bộ\s+)?(?:ra|vào|sang|qua|tới|đến|xuống|lên|về)|"
    r"chạy\s+(?:ra|vào|sang|qua|tới|đến|xuống|lên|về)|"
    r"di\s+chuyển\s+(?:sang|tới|về|ra|vào)|ghé\s+(?:qua|vào|về))\b))",
    re.I,
)
_GENERIC_STOP_PLACES = frozenset({
    "ngoai", "ben ngoai", "trong", "ben trong", "day", "do", "kia", "nay",
    "cho cu", "ban", "ghe", "cua", "goc", "goc phong",
})


TRANSIT_TURN_MIN = 2

_LOC_PHASE_POOL: dict[str, str] = {
    "arrived": "Đã thực sự đi tới và có mặt tại điểm đến mới ngay trong lượt này",
    "in_transit": "Đang trên đường di chuyển tới điểm đến (chưa tới nơi)",
    "at_door": "Đang đứng ngay ngoài cửa / gõ cửa, chưa bước hẳn vào trong",
    "left_unspecified": "Đã rời khỏi vị trí hiện tại / ra về nhưng không rõ đi đâu cụ thể",
}

_MOTION_SIGNAL_RE = re.compile(
    r"\b(?:đi(?:\s+(?:bộ|ra|vào|sang|qua|tới|đến|xuống|lên|về|cùng|theo|khỏi))?|"
    r"bước(?:\s+(?:ra|vào|sang|qua|tới|đến|xuống|lên|khỏi))?|"
    r"chạy(?:\s+(?:ra|vào|sang|qua|tới|đến|xuống|lên|về|theo))?|"
    r"rời(?:\s+(?:khỏi|đi|phòng|nhà|bàn|chỗ|cổng|trường|hành\s+lang))?|"
    r"ra\s+(?:khỏi|về|ngoài|xe|nhà\s+xe|cổng|sân|ban\s+công|hành\s+lang|căn\s+tin)|"
    r"vào\s+(?:phòng|lớp|nhà|trọ|cửa|thang\s+máy|nhà\s+vệ\s+sinh|toilet|wc)|"
    r"quay\s+(?:lưng|người|lại|về|trở\s+lại)|trở\s+(?:lại|về)|xoay\s+người|trên\s+đường\s+(?:đi|ra|về|tới|đến|sang)|"
    r"(?:bắt|đón|gọi)\s+(?:xe|taxi|grab)|(?:đạp|lái|phóng)\s+xe|"
    r"mở\s+cửa|đẩy\s+cửa|gõ\s+cửa|đứng\s+ngoài|"
    r"về\s+(?:nhà|trọ|phòng|ktx|ký\s+túc\s+xá)|ghé\s+(?:qua|vào|về)|"
    r"lên\s+(?:tầng|lầu|xe|phòng)|xuống\s+(?:tầng|lầu|sân|căn\s+tin|nhà\s+xe)|"
    r"bỏ\s+đi|kéo\s+[\w\s]{1,20}?\s+(?:ra|vào|sang|qua|về)|"
    r"dắt\s+(?:xe|[\w\s]{1,20}?\s+(?:ra|vào|sang|qua|về)))\b",
    re.I,
)


def _char_name(pack: dict, cid: str) -> str:
    if cid == "user":
        return str((pack.get("user") or {}).get("name") or "Người chơi")
    return str((((pack.get("characters") or {}).get(cid) or {}).get("meta") or {}).get("name") or cid)


def _extract_narration(text: str) -> str:
    raw = str(text or "").strip()
    outside = _QUOTED_RE.sub(" ", raw).strip()
    parts = [outside] if outside else []
    for m in _ITALIC_RE.finditer(raw):
        it = m.group(1).strip()
        if it and it not in outside:
            parts.append(it)
    return " ".join(parts).strip()


def _split_actor_clauses(pack: dict, sentence: str) -> list[str]:
    """Split a sentence on commas/semicolons only where a new actor subject starts."""
    parts = [p.strip() for p in re.split(r"[,;]+", sentence) if p and p.strip()]
    if len(parts) <= 1:
        return [sentence]
    subject_tokens: list[str] = [
        r"tôi", r"mình", r"tao", r"tớ", r"anh", r"em", r"chúng\s+tôi", r"tụi\s+mình", r"hai\s+đứa\s+mình",
    ]
    user_obj = pack.get("user") or {}
    uname = str(user_obj.get("name") or "").strip()
    if uname:
        subject_tokens.append(re.escape(uname))
    for ual in user_obj.get("aliases") or []:
        if str(ual or "").strip():
            subject_tokens.append(re.escape(str(ual).strip()))
    for cid in (pack.get("characters") or {}):
        for al in continuity._char_aliases(pack, cid):
            if str(al or "").strip():
                subject_tokens.append(re.escape(str(al).strip()))
    subj_re = re.compile(
        r"^(?:(?:còn|riêng|trong\s+khi|lúc\s+này|cùng\s+lúc\s+đó)\s+)?"
        r"(?:" + "|".join(dict.fromkeys(subject_tokens)) + r")\b",
        re.I,
    )
    out = [parts[0]]
    for seg in parts[1:]:
        if len(out[-1].split()) >= 2 and subj_re.match(seg):
            out.append(seg)
        else:
            out[-1] = out[-1] + ", " + seg
    return out


_COMPLETED_EXIT = re.compile(
    r"^(?:tôi|mình|tớ|tao|anh|em|chị|tui)\s+(?:"
    r"(?:đã|vừa(?:\s+mới)?)\s+(?:rời\s+(?:đi|phòng|khỏi\s+(?:phòng|đây|quán|lớp))|ra\s+khỏi\s+(?:phòng|quán|lớp)|ra\s+về)"
    r"|(?:rời\s+(?:đi|phòng|khỏi\s+(?:phòng|đây|quán|lớp))|ra\s+khỏi\s+phòng|về\s+nhà)\s+rồi)"
    r"(?:\s+(?:rồi|đấy|nha|nhé|ạ|đó|nè))*[.!…]*$",
    re.I,
)


def reports_completed_exit(text: str) -> bool:
    """Only accept a standalone, completed first-person exit report, never a plan or question."""
    text = str(text or "").strip()
    lines = [m.group()[1:-1].strip() for m in _QUOTED_RE.finditer(text)]
    if not lines:
        lines = [text.lstrip("> ").strip()]
    return any(_COMPLETED_EXIT.fullmatch(line) for line in lines)


def has_motion_signal(text: str) -> bool:
    """Fast local pre-filter: True only when unquoted narration mentions movement/doorway cues."""
    narration = _extract_narration(text)
    return bool(narration and _MOTION_SIGNAL_RE.search(narration))


def _mentions_user(pack: dict, text: str) -> bool:
    if _FIRST_PERSON_RE.search(text):
        return True
    user_obj = (pack or {}).get("user") or {}
    cands = [str(user_obj.get("name") or "").strip()] + [
        str(al or "").strip() for al in (user_obj.get("aliases") or [])
    ]
    for tok in cands:
        if len(tok) >= 2 and re.search(r"(?<!\w)" + re.escape(tok) + r"(?!\w)", text, re.I):
            return True
    return False


def _first_alias_pos(pack: dict, text: str, cid: str) -> int | None:
    best: int | None = None
    for al in continuity._char_aliases(pack, cid):
        mm = re.search(r"(?<!\w)" + re.escape(al) + r"(?!\w)", text, re.I)
        if mm and (best is None or mm.start() < best):
            best = mm.start()
    return best


def resolve_location_candidates(
    pack: dict,
    state: dict,
    text: str,
    *,
    actor_id: str = "user",
    context_stage: str = "stage1",
) -> list[str]:
    """Select relevant actors to inspect (including absent/off-screen NPCs named in narration)."""
    chars = pack.get("characters") or {}
    narration = _extract_narration(text) or str(text or "")
    mentioned = continuity._find_names(pack, narration, list(chars.keys()))
    if context_stage == "post_reply" and actor_id in chars:
        candidates = [actor_id]
        actor_loc = ((state.get("entities") or {}).get(actor_id) or {}).get("location_id")
        co_sp = set(presence.co_located_npcs(pack, state, actor_loc))
        has_other_move_cue = bool(
            _OBSERVE_OTHER_MOVE_RE.search(narration)
            or _COMPANION_CUE_RE.search(narration)
            or _DEPART_ROOM_RE.search(narration)
            or _MOVE_DEST_RE.search(narration)
        )
        for cid in mentioned:
            if cid == actor_id or cid in candidates:
                continue
            if cid in co_sp or has_other_move_cue:
                candidates.append(cid)
                if len(candidates) >= 4:
                    break
        return candidates

    candidates = ["user"]
    for cid in mentioned:
        if cid not in candidates:
            candidates.append(cid)
    if narration and (
        _COMPANION_CUE_RE.search(narration)
        or _COLLECTIVE_GROUP_RE.search(narration)
        or re.search(r"\b(?:hai\s+đứa)\b", narration, re.I)
    ):
        for cid in presence.co_located_npcs(pack, state):
            if cid not in candidates:
                candidates.append(cid)
    return candidates


def shortlist_destinations(
    pack: dict,
    state: dict,
    text: str,
    actor_id: str,
    *,
    max_known: int = 6,
) -> dict[str, str]:
    """Build a compact 5-8 option destination shortlist for Decision accuracy."""
    locations = state.get("locations") or pack.get("locations") or {}
    entities = state.get("entities") or {}
    cur_lid = (entities.get(actor_id) or {}).get("location_id")
    user_lid = (entities.get("user") or {}).get("location_id")

    dest_criteria: dict[str, str] = {
        "__unchanged__": "Giữ nguyên vị trí hiện tại (không đổi phòng).",
    }
    picked: list[str] = []

    def _add(lid: str | None) -> None:
        if (
            isinstance(lid, str)
            and lid in locations
            and lid != cur_lid
            and lid != "ben_ngoai_khu_vuc"
            and lid not in picked
            and len(picked) < max_known
        ):
            picked.append(lid)

    narration = _extract_narration(text) or str(text or "")
    if narration:
        norm_nar = normalize_vi_en(narration)
        nar_tokens = set(norm_nar.split())
        direct = resolve_location_mention(locations, narration)
        _add(direct)
        scored: list[tuple[int, str]] = []
        for lid, node in locations.items():
            if lid == cur_lid or lid == "ben_ngoai_khu_vuc":
                continue
            n_norm = normalize_vi_en(node.get("name") or lid)
            ntoks = [t for t in n_norm.split() if len(t) >= 2 and t not in ("khu", "tang", "toa", "nhom")]
            overlap = sum(1 for t in ntoks if t in nar_tokens)
            if overlap > 0:
                scored.append((overlap, lid))
        scored.sort(reverse=True)
        for _, lid in scored:
            _add(lid)

    cur_node = locations.get(cur_lid) if isinstance(cur_lid, str) else None
    if isinstance(cur_node, dict):
        for edge in cur_node.get("adjacent") or []:
            tgt = edge.get("to") if isinstance(edge, dict) else edge
            _add(tgt)
        cur_parent = cur_node.get("parent")
        if cur_parent:
            for lid, node in locations.items():
                if node.get("parent") == cur_parent:
                    _add(lid)

    if actor_id != "user":
        _add(user_lid)
    for lid in locations:
        if len(picked) >= max_known:
            break
        _add(lid)

    for lid in picked:
        node = locations.get(lid) or {}
        dest_criteria[lid] = f"{node.get('name') or lid} [id: {lid}]"
    dest_criteria["__new_place__"] = "Địa điểm mới phát sinh ngoài danh sách trên và nhân vật đã đi tới."
    dest_criteria["__away__"] = "Đã rời khỏi khu vực / ra về (không rõ phòng cụ thể)."
    return dest_criteria


def build_location_pool_questions(
    pack: dict,
    state: dict,
    text: str = "",
    candidate_actors: list[str] | None = None,
    *,
    context_stage: str = "post_reply",
) -> dict[str, dict]:
    """3-Tier Location Pool: (1) Binary moved gate -> (2) Phase -> (3) Shortlisted destinations."""
    locations = state.get("locations") or pack.get("locations") or {}
    entities = state.get("entities") or {}
    chars = pack.get("characters") or {}

    if candidate_actors is None:
        candidate_actors = resolve_location_candidates(
            pack, state, text, actor_id="user", context_stage=context_stage,
        )

    questions: dict[str, dict] = {}
    for actor_id in dict.fromkeys(candidate_actors):
        if actor_id != "user" and actor_id not in chars:
            continue
        aname = _char_name(pack, actor_id)
        cur_lid = (entities.get(actor_id) or {}).get("location_id")
        cur_name = ((locations.get(cur_lid) or {}).get("name") or cur_lid or "chưa rõ")
        dest_criteria = shortlist_destinations(pack, state, text, actor_id)

        questions[f"loc_moved__{actor_id}"] = {
            "type": "noul",
            "instructions": (
                f"Vị trí hiện tại của {aname} ({actor_id}): '{cur_name}'. "
                f"Đến KẾT THÚC đoạn văn này, {aname} có THỰC SỰ bước đi/rời khỏi '{cur_name}' "
                "bằng hành động vật lý trong lời kể không? "
                "Trả FALSE nếu chỉ là suy nghĩ/mong muốn/khao khát trong đầu, lời nói/rủ rê trong ngoặc kép, "
                "hoặc chỉ đổi tư thế tại chỗ."
            ),
        }
        questions[f"loc_phase__{actor_id}"] = {
            "type": "choice",
            "criteria": dict(_LOC_PHASE_POOL),
            "instructions": (
                f"Nếu {aname} vừa thực sự di chuyển trong lời kể, trạng thái kết thúc lượt là gì?"
            ),
        }
        questions[f"loc_destination__{actor_id}"] = {
            "type": "choice",
            "criteria": dest_criteria,
            "instructions": (
                f"Nếu {aname} vừa đi tới nơi khác trong lượt này, điểm đến là đâu?"
            ),
        }
    return questions


def build_character_location_questions(
    pack: dict,
    state: dict,
    candidate_actors: list[str] | None = None,
    *,
    context_stage: str = "stage1",
    text: str = "",
) -> dict[str, dict]:
    """Legacy wrapper for 7-way + candidate destination pool (use build_location_pool_questions for 3-tier)."""
    locations = state.get("locations") or pack.get("locations") or {}
    entities = state.get("entities") or {}
    chars = pack.get("characters") or {}

    if candidate_actors is None:
        candidate_actors = resolve_location_candidates(
            pack, state, text, actor_id="user", context_stage=context_stage,
        )

    transition_criteria = {
        tid: f"{spec['label']}: {spec['description']}"
        for tid, spec in pools.SPATIAL_TRANSITION_POOL.items()
    }
    dest_criteria: dict[str, str] = {
        "__unchanged__": "Giữ nguyên tại địa điểm hiện tại (chưa bước đi thật).",
    }
    for lid, node in list(locations.items())[:24]:
        dest_criteria[lid] = f"{node.get('name') or lid} [id: {lid}]"
    dest_criteria["__new_place__"] = "Địa điểm mới vừa phát sinh và nhân vật đã thực sự đi tới."
    dest_criteria["__away__"] = "Đã rời khỏi phòng / ra về ngoài khu vực hiện tại."

    questions: dict[str, dict] = {}
    for actor_id in dict.fromkeys(candidate_actors):
        if actor_id != "user" and actor_id not in chars:
            continue
        aname = _char_name(pack, actor_id)
        cur_lid = (entities.get(actor_id) or {}).get("location_id")
        cur_name = ((locations.get(cur_lid) or {}).get("name") or cur_lid or "chưa rõ")
        questions[f"loc_transition__{actor_id}"] = {
            "type": "choice",
            "criteria": dict(transition_criteria),
            "instructions": (
                f"Vị trí hiện tại của {aname} ({actor_id}): '{cur_name}' ({cur_lid}). "
                "Dựa trên HÀNH ĐỘNG THỰC TẾ vừa diễn ra trong lượt này, nhân vật có đổi vị trí không? "
                "Quy tắc cứng: Nếu mới chỉ hỏi, rủ rê, hẹn tương lai ('có ghé trọ không?', 'về thôi mọi người!') "
                "mà chưa thực sự bước đi thì BẮT BUỘC chọn 'stay_here'."
            ),
        }
        questions[f"loc_destination__{actor_id}"] = {
            "type": "choice",
            "criteria": dict(dest_criteria),
            "instructions": f"Nếu {aname} ({actor_id}) thực sự vừa di chuyển, điểm đến mới là đâu?",
        }
    return questions


def resolve_location_mention(locations: dict[str, dict], phrase: str) -> str | None:
    """Match a Vietnamese/English place phrase to an existing location_id in `locations`."""
    if not phrase or not isinstance(locations, dict):
        return None
    norm_phrase = normalize_vi_en(phrase)
    if not norm_phrase or norm_phrase in _GENERIC_STOP_PLACES:
        return None

    # 1. Exact ID or full normalized name match
    best_lid: str | None = None
    best_len = 0
    for lid, node in locations.items():
        name_norm = normalize_vi_en(node.get("name") or lid)
        lid_norm = lid.replace("_", " ").casefold()
        for cand in (name_norm, lid_norm):
            if cand and re.search(r"(?<!\w)" + re.escape(cand) + r"(?!\w)", norm_phrase):
                if len(cand) > best_len:
                    best_lid = lid
                    best_len = len(cand)
    if best_lid:
        return best_lid

    # 2. Distinctive multi-token prefix/core match (e.g. 'can tin' -> 'Can Tin Khu B', 'phong 302' -> 'Phong Hoc Nhom 302')
    phrase_tokens = set(norm_phrase.split())
    scored: list[tuple[int, int, str]] = []
    for lid, node in locations.items():
        name_norm = normalize_vi_en(node.get("name") or lid)
        ntoks = [t for t in name_norm.split() if len(t) >= 2 and t not in ("khu", "tang", "toa", "nhom")]
        if not ntoks:
            continue
        overlap = [t for t in ntoks if t in phrase_tokens]
        # Require either >=2 matching meaningful tokens or a specific room number
        has_number = any(t.isdigit() for t in overlap)
        if len(overlap) >= 2 or (has_number and len(overlap) >= 1 and "phong" in phrase_tokens):
            scored.append((len(overlap), -len(ntoks), lid))
    if scored:
        scored.sort(reverse=True)
        return scored[0][2]
    return None


def _extract_new_place_name(phrase: str) -> str | None:
    cleaned = re.sub(r"^(?:khỏi\s+[\wÀ-ỹ\s]{1,20}?\s+(?:để\s+)?(?:đi\s+|về\s+|sang\s+|tới\s+))", "", phrase.strip(), flags=re.I)
    cleaned = re.sub(r"^(?:bên\s+ngoài\s+|phía\s+|chỗ\s+)", "", cleaned.strip(), flags=re.I)
    m = _NEW_PLACE_HEAD_RE.match(cleaned)
    if not m:
        return None
    candidate = m.group(1).strip(" ,.;:!?-*")
    # Trim trailing action verbs (`để nghỉ`, `ăn tối`, `mua nước`, `nghe điện thoại`)
    candidate = re.split(
        r"\s+(?:để|mua|ăn|uống|ngủ|nghỉ|làm|học|nghe|gặp|chờ|đợi|nói\s+chuyện|trò\s+chuyện|ngồi|đứng|nằm|hóng|chơi|xem|"
        r"dạo|tìm|lấy|gửi|đón|rút|nạp|in|photo|ngắm|tắm|thay|cất|đi|về|với|cùng|lần\s+nữa|một\s+(?:lúc|chút|lát|vòng)|"
        r"chút|luôn|ngay|liền|sớm|rồi|nhé|nha|thôi|đây|đó|kia|này|tối\s+nay|hôm\s+nay|trước|ở|tại)\b",
        candidate,
        maxsplit=1,
        flags=re.I,
    )[0].strip()
    norm = normalize_vi_en(candidate)
    if len(norm) < 4 or norm in _GENERIC_STOP_PLACES:
        return None
    # Capitalize every word for display, keeping words the narration already capitalized
    candidate = " ".join(w if w[:1].isupper() else w[:1].upper() + w[1:] for w in candidate.split())
    return candidate[:80]


_SUB_AREA_CUE_RE = re.compile(
    r"\b(?:của|trong|bên\s+trong|phía\s+sau|sau)\s+(?:quán|phòng|tiệm|nhà|lớp|cửa\s+hàng|siêu\s+thị|rạp|chỗ\s+này|đây)"
    r"(?:\s+(?:này|đó|kia))?\b",
    re.I,
)
_OWNER_SUFFIX_RE = re.compile(
    r"\s+(?:của|trong|bên\s+trong)\s+(?:quán|phòng|tiệm|nhà|lớp|cửa\s+hàng|siêu\s+thị|rạp|chỗ\s+này|đây)(?:\s+(?:này|đó|kia))?$",
    re.I,
)
_SELF_OWNER_RE = re.compile(r"\s+của\s+(?:mình|tôi|tao|tớ|tui|em|anh)$", re.I)
_NEXT_DOOR_HEAD_RE = re.compile(r"^(?:hành\s+lang|ban\s+công|phòng\s+(?:bên\s+cạnh|kế\s+bên|bên|kế)|nhà\s+bên\s+cạnh)\b", re.I)
_SAME_BUILDING_HEAD_RE = re.compile(
    r"^(?:sảnh|thang\s+máy|cầu\s+thang|nhà\s+xe|bãi\s+(?:đỗ|giữ|gửi)\s+xe|sân\s+thượng|tầng|lầu|căn\s+tin|thư\s+viện|"
    r"lớp|phòng\s+[\wÀ-ỹ0-9]+|nhà\s+vệ\s+sinh|toilet|wc|sân\s+trường|cổng|giảng\s+đường|hội\s+trường|ký\s+túc|ktx)\b",
    re.I,
)
_FAR_CUE_RE = re.compile(r"\b(?:về\s+quê|quê(?:\s+nhà)?|sân\s+bay|bến\s+xe|ga\s+tàu|liên\s+tỉnh|tỉnh|thành\s+phố\s+khác|nước\s+ngoài)\b", re.I)
_CITY_CUE_RE = re.compile(
    r"\b(?:bắt|đón|gọi|lên)\s+(?:xe|taxi|grab)|xe\s+buýt|taxi|grab|(?:lái|phóng)\s+xe|"
    r"trung\s+tâm(?:\s+thành\s+phố)?|quận\s+[\wÀ-ỹ0-9]+|bên\s+kia\s+thành\s+phố|trên\s+phố\b",
    re.I,
)


def infer_place_scale(name: str, context: str = "") -> str:
    """Deterministic scale guess for a new place from its name and the movement sentence."""
    nm = str(name or "").strip()
    ctx = f"{context or ''} {nm}"
    if _SUB_AREA_CUE_RE.search(nm) or _SUB_AREA_CUE_RE.search(context or ""):
        return "sub_area"
    if _FAR_CUE_RE.search(ctx):
        return "far"
    if _CITY_CUE_RE.search(ctx):
        return "city"
    if _NEXT_DOOR_HEAD_RE.search(nm):
        return "next_door"
    if _SAME_BUILDING_HEAD_RE.search(nm):
        return "same_building"
    return spatial.DEFAULT_PLACE_SCALE


def _clean_place_name(raw_name: str, *, actor_name: str = "") -> str:
    """Drop generic owners (`của quán`) and resolve self-owners (`của mình` -> `của Nem`)."""
    name = " ".join(str(raw_name or "").split())
    name = _OWNER_SUFFIX_RE.sub("", name).strip() or name
    if actor_name and _SELF_OWNER_RE.search(name):
        name = _SELF_OWNER_RE.sub(f" của {actor_name}", name)
    return name[:80]


def _llm_place_spec(item: dict, name: str, evidence: str) -> dict:
    """New-place spec from a Logic LLM item; unknown hints fall back to the deterministic scale guess."""
    scale = str(item.get("new_location_scale") or item.get("scale") or "").strip().lower()
    spec: dict = {
        "name": name,
        "scale": scale if scale in spatial.PLACE_SCALE_POOL else infer_place_scale(name, evidence),
    }
    parent = item.get("new_location_parent_id") or item.get("parent_id")
    if isinstance(parent, str) and parent.strip():
        spec["parent"] = parent.strip()
    travel = item.get("travel_min")
    if isinstance(travel, (int, float)) and not isinstance(travel, bool):
        spec["travel_min"] = travel
    return spec


def _name_from_narration(raw_id: str, narration: str) -> str | None:
    """Recover a properly accented name for an LLM-invented id from the narration it came from."""
    id_words = normalize_vi_en(str(raw_id or "").replace("_", " ")).split()
    if len(id_words) < 2:
        return None
    for sent in re.split(r"[.!\n]+", narration or ""):
        for _verb, phrase in _destination_phrases({}, sent):
            cand = _extract_new_place_name(phrase)
            if cand and normalize_vi_en(cand).split()[:2] == id_words[:2]:
                return cand
    return None


def _name_from_id(raw_id: str) -> str:
    words = [w for w in re.split(r"[_\-\s]+", str(raw_id or "")) if w]
    return " ".join(w[:1].upper() + w[1:] for w in words)[:80]


def _destination_phrases(pack: dict, text: str):
    """Yield (verb_text, destination_phrase) pairs: explicit movement verbs, then bare verbs after the subject."""
    for m in _MOVE_DEST_RE.finditer(text):
        yield m.group(0)[: m.start(1) - m.start(0)].strip(), m.group(1).strip()
    body = text.strip().lstrip("*_>-–—…\"'“‘ ").strip()
    subj = _SUBJECT_PRONOUN_RE.match(body)
    if subj:
        body = body[subj.end():]
    else:
        for cid in ["user", *(pack.get("characters") or {})]:
            aliases = (
                [str((pack.get("user") or {}).get("name") or "")] + list((pack.get("user") or {}).get("aliases") or [])
                if cid == "user" else continuity._char_aliases(pack, cid)
            )
            hit = next((al for al in aliases if al and re.match(re.escape(al) + r"(?!\w)\s*", body, re.I)), None)
            if hit:
                body = body[len(hit):].lstrip()
                break
    m_bare = _BARE_MOVE_RE.match(body)
    if m_bare:
        yield m_bare.group(1), m_bare.group(2).strip()


def _resolve_fallback_exit_location(state: dict, origin_loc: str | None) -> tuple[str | None, dict | None]:
    """Find an adjacent corridor/parent exit, or create a clean 'Bên Ngoài / Trên Đường Về' node."""
    locations = state.setdefault("locations", {})
    node = locations.get(origin_loc) or {}
    # Prefer an adjacent corridor/hallway/exterior if one exists
    for edge in node.get("adjacent") or []:
        tgt = edge.get("to") if isinstance(edge, dict) else edge
        if isinstance(tgt, str) and tgt in locations:
            tname = normalize_vi_en((locations[tgt] or {}).get("name") or tgt)
            if any(k in tname for k in ("hanh lang", "san", "cong", "ngoai", "cau thang")):
                return tgt, None
    if "ben_ngoai_khu_vuc" in locations:
        return "ben_ngoai_khu_vuc", None
    root_parent = node.get("parent") if node.get("parent") in locations else origin_loc
    new_id, created, _ = spatial.validate_and_create_location(
        state,
        {
            "id": "ben_ngoai_khu_vuc",
            "name": "Bên Ngoài / Trên Đường Về",
            "parent": root_parent,
            "adjacent_to": origin_loc if origin_loc in locations else None,
            "travel_min": 3,
            "tags": ["public", "outdoor"],
        },
        fallback_parent=origin_loc,
    )
    return new_id, created


def _extract_new_place_from_text(narration: str) -> str | None:
    """Scan narration movement clauses to extract a clean dynamic place name when AI selects __new_place__."""
    if not narration:
        return None
    for sent in re.split(r"[.!\n]+", narration):
        for _verb, phrase in _destination_phrases({}, sent):
            cand = _extract_new_place_name(phrase)
            if cand:
                return cand
    for m_on in _ONGOING_LOC_RE.finditer(narration):
        cand = _extract_new_place_name(m_on.group(1).strip())
        if cand:
            return cand
    return None


def _is_valid_evidence_quote(quote: str, narration: str) -> bool:
    if not quote or not narration:
        return False
    nq = normalize_vi_en(quote.strip(" \"'“”‘’*"))
    nn = normalize_vi_en(narration)
    if len(nq) < 4 or nq not in nn:
        return False
    return not bool(_NEGATED_OR_PLAN_RE.search(quote))


def extract_chat_movements(
    pack: dict,
    state: dict,
    text: str,
    *,
    actor_id: str,
    llm_proposal: dict[str, Any] | None = None,
    confirmed_stay: set[str] | None = None,
    skip_deterministic_for: set[str] | None = None,
) -> list[dict]:
    """Extract validated movement operations for User & NPCs (AI-first priority, deterministic fallback)."""
    locations = state.get("locations") or pack.get("locations") or {}
    entities = state.get("entities") or {}
    chars = pack.get("characters") or {}
    narration_full = _extract_narration(text)
    stay_set = set(confirmed_stay or ())
    skip_det = set(skip_deterministic_for or ()) | stay_set
    moves: list[dict] = []
    seen_actors: dict[str, int] = {}

    def _record(
        aid: str,
        transition: str,
        to_loc: str | None = None,
        *,
        new_place_spec: dict | None = None,
        sub_zone: str | None = None,
        reason: str = "",
        source: str = "deterministic",
    ) -> None:
        if aid != "user" and aid not in chars:
            return
        if aid in stay_set:
            return
        if transition not in pools.SPATIAL_TRANSITION_POOL or transition == "stay_here":
            return
        cur_loc = (entities.get(aid) or {}).get("location_id")
        if transition == "arrive_known" and (not to_loc or to_loc == cur_loc):
            return
        clean_reason = presence.sanitize_move_reason(reason)
        entry = {
            "actor_id": aid,
            "transition": transition,
            "to_location_id": to_loc,
            "new_location": new_place_spec,
            "sub_zone": sub_zone,
            "reason": clean_reason[:120],
            "source": source,
        }
        if aid in seen_actors:
            prev_idx = seen_actors[aid]
            prev = moves[prev_idx]
            prev_trans = prev.get("transition")
            prev_source = prev.get("source") or "deterministic"
            is_deterministic = source == "deterministic"
            prev_to_node = locations.get(prev.get("to_location_id")) or {}
            prev_is_root_container = bool(prev.get("to_location_id")) and prev_to_node.get("parent") is None
            if prev_trans == "depart_unspecified" and transition in ("arrive_known", "arrive_new_place", "depart_in_transit"):
                moves[prev_idx] = entry
            elif is_deterministic and transition in ("arrive_known", "arrive_new_place") and (
                prev_source == "stage1_move_to"
                or (prev_source == "stage1_entity_move" and (
                    prev_trans in ("depart_unspecified", "depart_in_transit")
                    or prev_is_root_container
                    or prev.get("to_location_id") != to_loc
                ))
                or (prev_source == "stage1_location_update" and prev_is_root_container and to_loc in locations)
            ):
                moves[prev_idx] = entry
            return
        seen_actors[aid] = len(moves)
        moves.append(entry)

    # 1. Unified Stage 1 `location_updates` (AI-first with narration evidence_quote validation) + legacy fields
    prop = llm_proposal if isinstance(llm_proposal, dict) else {}
    if actor_id == "user":
        phase_to_trans = {
            "arrived": "arrive_known",
            "in_transit": "depart_in_transit",
            "at_door": "at_doorway",
            "at_doorway": "at_doorway",
            "left_unspecified": "depart_unspecified",
            "depart_unspecified": "depart_unspecified",
            "shift_subzone": "shift_subzone",
        }
        for lu in prop.get("location_updates") or []:
            if not isinstance(lu, dict):
                continue
            aid = lu.get("actor_id")
            if aid != "user" and aid not in chars:
                continue
            ev_quote = str(lu.get("evidence_quote") or "").strip()
            if ev_quote and not _is_valid_evidence_quote(ev_quote, narration_full):
                continue
            phase = str(lu.get("phase") or lu.get("transition") or "").strip().lower()
            if not phase or phase == "stay_here":
                continue
            trans = phase_to_trans.get(phase, phase)
            dest = lu.get("to_location_id")
            new_name = str(lu.get("new_location_name") or "").strip()
            new_loc = _llm_place_spec(lu, new_name, ev_quote) if new_name else None
            if trans in ("arrive_known", "depart_in_transit") and isinstance(dest, str) and dest not in locations:
                matched = resolve_location_mention(locations, dest)
                if matched:
                    dest = matched
                elif trans == "depart_in_transit" and not new_name:
                    continue
                else:
                    name = new_name or _name_from_narration(dest, ev_quote or narration_full) or _name_from_id(dest)
                    new_loc = _llm_place_spec(lu, name, ev_quote)
                    dest = None
                    if trans == "arrive_known":
                        trans = "arrive_new_place"
            elif trans == "arrive_known" and not dest and new_loc:
                trans = "arrive_new_place"
            if trans == "depart_in_transit" and not dest and not new_loc:
                continue
            _record(
                aid,
                trans,
                dest if isinstance(dest, str) else None,
                new_place_spec=new_loc,
                sub_zone=lu.get("sub_zone"),
                reason=ev_quote[:120],
                source="stage1_location_update",
            )
            skip_det.add(aid)

        prop_move = prop.get("move_to")
        if isinstance(prop_move, str) and prop_move and prop_move != "stay" and "user" not in seen_actors:
            if prop_move in locations:
                _record("user", "arrive_known", prop_move, source="stage1_move_to")
                user_loc = (entities.get("user") or {}).get("location_id")
                co_now = set(presence.co_located_npcs(pack, state, user_loc))
                for comp in prop.get("moving_companions") or []:
                    if isinstance(comp, str) and comp in co_now and comp not in seen_actors:
                        _record(comp, "arrive_known", prop_move, reason="đi cùng người chơi", source="stage1_move_to")
        for em in prop.get("entity_moves") or []:
            if not isinstance(em, dict):
                continue
            aid = em.get("actor_id")
            if aid in seen_actors:
                continue
            trans = em.get("transition") or "arrive_known"
            dest = em.get("to_location_id")
            new_loc = em.get("new_location") if isinstance(em.get("new_location"), dict) else None
            if isinstance(em.get("new_location_name"), str) and em["new_location_name"].strip() and not new_loc:
                new_loc = {"name": em["new_location_name"].strip()}
            if trans in ("arrive_known", "depart_in_transit") and isinstance(dest, str) and dest not in locations:
                matched = resolve_location_mention(locations, dest)
                if matched:
                    dest = matched
                elif trans == "depart_in_transit" and not (new_loc or {}).get("name"):
                    continue
                else:
                    new_name = (new_loc or {}).get("name") or _extract_new_place_name(dest.replace("_", " ")) or _name_from_id(dest)
                    new_loc = _llm_place_spec(em, new_name, "")
                    dest = None
                    if trans == "arrive_known":
                        trans = "arrive_new_place"
            _record(aid, trans, dest if isinstance(dest, str) else None, new_place_spec=new_loc, sub_zone=em.get("sub_zone"), source="stage1_entity_move")

    # 2. Deterministic narration analysis (runs for actors NOT yet handled by AI-first updates/decision)
    narration = narration_full
    if not narration:
        return moves

    user_name = _char_name(pack, "user")
    user_loc = (entities.get("user") or {}).get("location_id")

    for sent in re.split(r"[.!\n]+", narration):
        sent = sent.strip()
        if not sent:
            continue
        for clause in _split_actor_clauses(pack, sent):
            clause = clause.strip()
            if not clause or "?" in clause or _NEGATED_OR_PLAN_RE.search(clause):
                continue

            mentioned_npcs = continuity._find_names(pack, clause, list(chars.keys()))
            has_first_person = bool(_FIRST_PERSON_RE.search(clause)) or bool(
                user_name and re.search(r"(?<!\w)" + re.escape(user_name) + r"(?!\w)", clause, re.I)
            )

            # Determine primary mover(s) for this clause
            clause_actors: list[str] = []
            is_collective_clause = bool(_COLLECTIVE_GROUP_RE.search(clause))
            if actor_id == "user":
                # Check if clause starts with an NPC subject doing the action alone (e.g. "Hiển đẩy cửa bước vào phòng")
                first_npc_pos = None
                if mentioned_npcs:
                    for al in continuity._char_aliases(pack, mentioned_npcs[0]):
                        mm = re.search(r"(?<!\w)" + re.escape(al) + r"(?!\w)", clause, re.I)
                        if mm:
                            first_npc_pos = mm.start()
                            break
                if mentioned_npcs and not has_first_person and not is_collective_clause and (first_npc_pos is not None and first_npc_pos < 24):
                    clause_actors = list(mentioned_npcs)
                else:
                    clause_actors = ["user"]
                    if mentioned_npcs and (_COMPANION_CUE_RE.search(clause) or is_collective_clause):
                        for cid in mentioned_npcs:
                            if cid not in clause_actors:
                                clause_actors.append(cid)
                    if is_collective_clause:
                        for cid in presence.co_located_npcs(pack, state, user_loc):
                            if cid not in clause_actors:
                                clause_actors.append(cid)
            else:
                # NPC reply turn: check third-party observed departure/movement before blaming the speaker
                speaker_loc = (entities.get(actor_id) or {}).get("location_id")
                co_sp = set(presence.co_located_npcs(pack, state, speaker_loc))
                m_obs = _OBSERVE_OTHER_MOVE_RE.search(clause)
                handled_other_actor = False
                if m_obs:
                    obs_tail = clause[m_obs.start(1):]
                    obs_has_motion = bool(
                        _DEPART_ROOM_RE.search(obs_tail)
                        or _MOVE_DEST_RE.search(obs_tail)
                        or _DOORWAY_RE.search(obs_tail)
                    )
                    pre_has_motion = bool(
                        _DEPART_ROOM_RE.search(clause[:m_obs.start()])
                        or _MOVE_DEST_RE.search(clause[:m_obs.start()])
                    )
                    if obs_has_motion and not pre_has_motion:
                        other_npcs = [
                            c for c in continuity._find_names(pack, m_obs.group(1), list(chars.keys()))
                            if c != actor_id
                        ]
                        if not other_npcs:
                            other_npcs = [
                                c for c in continuity._find_names(pack, obs_tail, list(chars.keys()))
                                if c != actor_id
                            ]
                        if other_npcs:
                            clause_actors = other_npcs
                            handled_other_actor = True
                        elif _mentions_user(pack, obs_tail):
                            clause_actors = []
                            handled_other_actor = True
                if not handled_other_actor:
                    other_mentioned = [c for c in mentioned_npcs if c != actor_id]
                    first_other_pos = _first_alias_pos(pack, clause, other_mentioned[0]) if other_mentioned else None
                    actor_pos = _first_alias_pos(pack, clause, actor_id)
                    if (
                        other_mentioned
                        and first_other_pos is not None
                        and first_other_pos < 24
                        and (actor_pos is None or first_other_pos < actor_pos)
                        and not _COMPANION_CUE_RE.search(clause)
                    ):
                        clause_actors = other_mentioned
                    else:
                        clause_actors = [actor_id]
                        if mentioned_npcs and _COMPANION_CUE_RE.search(clause):
                            for cid in mentioned_npcs:
                                if cid != actor_id and cid in co_sp and cid not in clause_actors:
                                    clause_actors.append(cid)

            # A. Doorway check (`gõ cửa / đứng ngoài cửa`)
            if _DOORWAY_RE.search(clause):
                door_loc = resolve_location_mention(locations, clause) or user_loc
                if door_loc:
                    for aid in clause_actors:
                        if aid != "user":
                            _record(aid, "at_doorway", door_loc, reason="đứng ngoài cửa")
                    continue

            # B. Explicit destination move (`bước vào ...`, `đi về ...`, `ra căn tin ...`)
            # Evaluate sequential sub-steps in order so `[step out door] -> [walk to destination]` resolves to the final destination.
            chosen_dest_move: tuple[str, str | None, dict | None, str] | None = None
            is_transit = bool(_TRANSIT_ONLY_RE.search(clause))
            sub_steps = [s.strip() for s in _STEP_SPLIT_RE.split(clause) if s and s.strip()] or [clause]
            for step_text in sub_steps:
                for verb_text, dest_phrase in _destination_phrases(pack, step_text):
                    if not dest_phrase or re.match(r"^khỏi\b", dest_phrase, re.I):
                        continue
                    known_lid = resolve_location_mention(locations, dest_phrase)
                    head_name = _extract_new_place_name(dest_phrase)
                    if known_lid and head_name and resolve_location_mention(locations, head_name) != known_lid:
                        # The match came from trailing words ("nhà sách X ở trung tâm" vs "Căn tin trung tâm"),
                        # not from the place the phrase is actually about.
                        known_lid = None
                    if not known_lid and re.search(
                        r"\b(?:vào\s+phòng|vào\s+lại\s+phòng|tới\s+chỗ)\b",
                        verb_text + " " + dest_phrase,
                        re.I,
                    ):
                        if any((entities.get(a) or {}).get("location_id") != user_loc for a in clause_actors):
                            known_lid = user_loc
                    if known_lid:
                        # Skip if every actor in this clause is already at `known_lid`
                        if all((entities.get(a) or {}).get("location_id") == known_lid for a in clause_actors):
                            continue
                        trans = "depart_in_transit" if is_transit else "arrive_known"
                        chosen_dest_move = (trans, known_lid, None, f"{verb_text} {dest_phrase}".strip()[:80])
                        continue

                    new_place_name = _extract_new_place_name(dest_phrase)
                    if new_place_name:
                        spec = {"name": new_place_name, "scale": infer_place_scale(new_place_name, clause)}
                        trans = "depart_in_transit" if is_transit else "arrive_new_place"
                        chosen_dest_move = (trans, None, spec, f"{verb_text} {dest_phrase}".strip()[:80])

            if chosen_dest_move is not None:
                trans, known_lid, base_spec, reason_str = chosen_dest_move
                for aid in clause_actors:
                    if aid in skip_det:
                        continue
                    spec = dict(base_spec) if base_spec is not None else None
                    _record(aid, trans, known_lid, new_place_spec=spec, reason=reason_str)
                # Ensure companions moving with user unify cleanly with user's resolved move
                if "user" in clause_actors and len(clause_actors) > 1 and "user" in seen_actors:
                    u_entry = moves[seen_actors["user"]]
                    for comp in clause_actors:
                        if comp != "user" and comp not in skip_det:
                            _record(
                                comp,
                                u_entry["transition"],
                                u_entry.get("to_location_id"),
                                new_place_spec=u_entry.get("new_location"),
                                sub_zone=u_entry.get("sub_zone"),
                                reason=u_entry.get("reason") or reason_str,
                            )
                continue

            # B2. Ongoing/static location phrase (`đang đi trên hành lang trường`, `đang đứng ở căn tin`)
            m_ongoing = _ONGOING_LOC_RE.search(clause)
            if m_ongoing:
                on_phrase = m_ongoing.group(1).strip()
                known_on = resolve_location_mention(locations, on_phrase)
                if known_on:
                    for aid in clause_actors:
                        if aid not in skip_det and (entities.get(aid) or {}).get("location_id") != known_on:
                            _record(aid, "arrive_known", known_on, reason=m_ongoing.group(0).strip()[:80])
                    continue

            # C. Unspecified departure (`mở cửa bước ra ngoài`, `rời khỏi phòng`, `xách cặp ra về`, `cả đám ra về`)
            if _DEPART_ROOM_RE.search(clause) and not _ABSTRACT_OR_MENTAL_DEPART_RE.search(clause):
                for aid in clause_actors:
                    if aid in skip_det:
                        continue
                    if aid != "user" or is_collective_clause or _EXPLICIT_USER_EXIT_RE.search(clause):
                        _record(aid, "depart_unspecified", None, reason="rời khỏi cảnh")

    return moves


def apply_tracked_movements(
    pack: dict,
    state: dict,
    moves: list[dict],
    *,
    clock: dict | None = None,
) -> tuple[int, list[dict], list[dict]]:
    """Apply validated moves to `state`, dynamically creating places and emitting witnessed events."""
    if not moves:
        return 0, [], []

    locations = state.setdefault("locations", spatial.normalize_locations(pack, state))
    entities = state.setdefault("entities", {})
    now_clock = copy.deepcopy(clock or state.get("clock") or {})
    lw = living_world.ensure_living_world(state)

    max_travel = 0
    applied: list[dict] = []
    emitted_events: list[dict] = []
    created_cache: dict[str, str] = {}

    for item in moves:
        aid = item.get("actor_id")
        trans = item.get("transition")
        if not aid or aid not in entities or trans not in pools.SPATIAL_TRANSITION_POOL:
            continue
        ent = entities[aid]
        old_loc = ent.get("location_id")
        dest_id = item.get("to_location_id")
        created_node_info = None

        if trans == "shift_subzone":
            new_sz = spatial.normalize_subzone(item.get("sub_zone") or "main_area")
            if new_sz != ent.get("sub_zone"):
                ent["sub_zone"] = new_sz
                applied.append({"actor_id": aid, "transition": trans, "from": old_loc, "to": old_loc, "sub_zone": new_sz})
            continue

        if trans == "arrive_new_place" or (
            trans == "depart_in_transit" and not dest_id and isinstance(item.get("new_location"), dict)
        ):
            spec = item.get("new_location") if isinstance(item.get("new_location"), dict) else {}
            raw_name = _clean_place_name(str(spec.get("name") or "").strip(), actor_name=_char_name(pack, aid))
            if not raw_name:
                continue
            cache_key = normalize_vi_en(raw_name)
            if cache_key in created_cache:
                dest_id = created_cache[cache_key]
            else:
                existing = resolve_location_mention(locations, raw_name)
                if existing:
                    dest_id = existing
                else:
                    scale = spec.get("scale")
                    if scale not in spatial.PLACE_SCALE_POOL:
                        scale = infer_place_scale(raw_name, str(item.get("reason") or ""))
                    new_id, node, _ = spatial.create_dynamic_place(
                        state,
                        raw_name,
                        origin=spec.get("adjacent_to") or old_loc,
                        scale=scale,
                        parent=spec.get("parent"),
                        travel_min=spec.get("travel_min"),
                        tags=spec.get("tags"),
                    )
                    if not new_id:
                        continue
                    dest_id = new_id
                    created_cache[cache_key] = new_id
                    created_node_info = {"id": new_id, "node": node}
                    locations = state["locations"]

        elif trans == "depart_unspecified":
            dest_id, created = _resolve_fallback_exit_location(state, old_loc)
            if created:
                created_node_info = {"id": dest_id, "node": created}
            locations = state["locations"]

        if not dest_id or dest_id not in locations:
            continue
        if dest_id == old_loc and trans not in ("at_doorway",):
            continue

        t_min = spatial.travel_time(locations, old_loc, dest_id) if old_loc else 2
        t_min = 3 if t_min is None else max(1, t_min)
        # Someone merely "on the way" spends only the turn's first minutes travelling; the rest of the
        # trip stays in `transit.remaining_min` and completes as the clock advances in later turns.
        max_travel = max(max_travel, min(t_min, TRANSIT_TURN_MIN) if trans == "depart_in_transit" else t_min)

        if aid == "user":
            if trans == "depart_in_transit":
                ent["presence_mode"] = "in_transit"
                ent["transit"] = {"from": old_loc, "to": dest_id, "remaining_min": t_min}
            else:
                ent["location_id"] = dest_id
                ent["sub_zone"] = spatial.normalize_subzone(item.get("sub_zone") or "main_area")
                ent["presence_mode"] = "present"
                ent.pop("transit", None)
                ent.pop("at_door", None)
        else:
            if trans == "depart_in_transit":
                ent["presence_mode"] = "in_transit"
                ent["transit"] = {"from": old_loc, "to": dest_id, "remaining_min": t_min}
                evs = []
            else:
                evs = presence.apply_npc_move(
                    pack,
                    state,
                    aid,
                    dest_id,
                    clock=now_clock,
                    reason=str(item.get("reason") or ""),
                    sub_zone=str(item.get("sub_zone") or "main_area"),
                    into_door=(trans == "at_doorway"),
                )
                if trans == "depart_unspecified" and not ent.get("activity"):
                    ent["activity"] = "vừa rời đi"
                elif trans in ("arrive_known", "arrive_new_place") and ent.get("activity") == "vừa rời đi":
                    ent["activity"] = ""
            for ev in evs:
                emitted_events.append(ev)
                lw.setdefault("log", []).append(ev)
            if len(lw.get("log") or []) > 60:
                lw["log"] = lw["log"][-60:]

        ent["last_move"] = {
            "from": old_loc,
            "to": dest_id,
            "transition": trans,
            "clock": copy.deepcopy(now_clock),
            "reason": presence.sanitize_move_reason(item.get("reason")),
        }
        rec = {
            "actor_id": aid,
            "actor_name": _char_name(pack, aid),
            "transition": trans,
            "from": old_loc,
            "from_name": ((locations.get(old_loc) or {}).get("name") or old_loc or ""),
            "to": dest_id,
            "to_name": ((locations.get(dest_id) or {}).get("name") or dest_id),
            "travel_min": t_min,
            **({"created_location": created_node_info} if created_node_info else {}),
        }
        applied.append(rec)

    if applied:
        # Refresh active channel & interaction_frame participants for user's current room
        user_ent = entities.get("user") or {}
        u_loc = user_ent.get("location_id")
        ch = state.setdefault("active_channel", {"channel_type": "in_person", "participants": ["user"]})
        present_with_user = presence.co_located_npcs(pack, state, u_loc)
        if ch.get("channel_type", "in_person") == "in_person":
            ch["participants"] = ["user"] + present_with_user
        user_moved = any(r["actor_id"] == "user" for r in applied)
        frame = state.get("interaction_frame") or {}
        if user_moved:
            state["interaction_frame"] = {
                "state_id": continuity.default_state_for_channel(ch.get("channel_type", "in_person")),
                "participants": ["user"] + present_with_user,
                "sub_zone": user_ent.get("sub_zone", "main_area"),
                "location_id": u_loc,
                "channel_type": ch.get("channel_type", "in_person"),
                "barrier_id": None,
                "sticky": False,
            }
        elif frame.get("channel_type", "in_person") == "in_person":
            if frame.get("state_id") == "public_room":
                frame["participants"] = ["user"] + present_with_user
            else:
                valid_sticky = [c for c in (frame.get("participants") or []) if c != "user" and c in present_with_user]
                if not valid_sticky:
                    state["interaction_frame"] = {
                        "state_id": "public_room",
                        "participants": ["user"] + present_with_user,
                        "sub_zone": user_ent.get("sub_zone", "main_area"),
                        "location_id": u_loc,
                        "channel_type": "in_person",
                        "barrier_id": None,
                        "sticky": False,
                    }
                else:
                    frame["participants"] = ["user"] + valid_sticky

    return max_travel, applied, emitted_events


def advance_in_transit_entities(
    pack: dict,
    state: dict,
    elapsed_minutes: int,
    *,
    clock: dict | None = None,
) -> list[dict]:
    """Decrement remaining travel minutes for `in_transit` entities and complete arrivals when <= 0."""
    mins = max(0, int(elapsed_minutes or 0))
    if mins <= 0:
        return []
    locations = state.get("locations") or pack.get("locations") or {}
    entities = state.get("entities") or {}
    lw = living_world.ensure_living_world(state)
    now_clock = copy.deepcopy(clock or state.get("clock") or {})
    emitted: list[dict] = []
    any_arrived = False

    for aid, ent in list(entities.items()):
        if not isinstance(ent, dict) or ent.get("presence_mode") != "in_transit":
            continue
        tr = ent.get("transit")
        if not isinstance(tr, dict):
            continue
        rem = int(tr.get("remaining_min") or 0) - mins
        if rem > 0:
            tr["remaining_min"] = rem
            continue
        dest = tr.get("to")
        if not isinstance(dest, str) or dest not in locations:
            ent.pop("transit", None)
            ent["presence_mode"] = "present"
            continue
        any_arrived = True
        if aid == "user":
            ent["location_id"] = dest
            ent["sub_zone"] = "main_area"
            ent["presence_mode"] = "present"
            ent.pop("transit", None)
            ent.pop("at_door", None)
        else:
            evs = presence.apply_npc_move(pack, state, aid, dest, clock=now_clock)
            for ev in evs:
                emitted.append(ev)
                lw.setdefault("log", []).append(ev)
    if len(lw.get("log") or []) > 60:
        lw["log"] = lw["log"][-60:]
    if any_arrived:
        u_loc = (entities.get("user") or {}).get("location_id")
        ch = state.setdefault("active_channel", {"channel_type": "in_person", "participants": ["user"]})
        if ch.get("channel_type", "in_person") == "in_person":
            ch["participants"] = ["user"] + presence.co_located_npcs(pack, state, u_loc)
    return emitted


def evaluate_location_with_decision(
    decision_fn: Callable[[dict, dict], dict] | None,
    pack: dict,
    state: dict,
    text: str,
    candidate_actors: list[str] | None = None,
    *,
    context_stage: str = "post_reply",
    use_3tier: bool = True,
) -> tuple[list[dict], float, dict[str, Any]]:
    """Evaluate location transitions via Decision Sensor (`sensor` budget role), returning (moves, cost, meta)."""
    meta: dict[str, Any] = {
        "evaluated_actors": set(),
        "confirmed_stay": set(),
        "error": None,
        "used_3tier": use_3tier,
        "probs": {},
    }
    if decision_fn is None:
        meta["error"] = "no_decision_fn"
        return [], 0.0, meta
    if candidate_actors is None:
        candidate_actors = resolve_location_candidates(
            pack, state, text, actor_id="user", context_stage=context_stage,
        )
    if not candidate_actors:
        return [], 0.0, meta

    questions = (
        build_location_pool_questions(pack, state, text, candidate_actors, context_stage=context_stage)
        if use_3tier
        else build_character_location_questions(pack, state, candidate_actors, context_stage=context_stage, text=text)
    )
    if not questions:
        return [], 0.0, meta

    locations = state.get("locations") or pack.get("locations") or {}
    entities = state.get("entities") or {}
    user_loc = (entities.get("user") or {}).get("location_id")
    narration = _extract_narration(text)
    st_payload = {
        "narration_only": narration,
        "turn_text": str(text or ""),
        "actor_positions": {
            aid: {
                "name": _char_name(pack, aid),
                "location_id": (entities.get(aid) or {}).get("location_id"),
                "location_name": ((locations.get((entities.get(aid) or {}).get("location_id")) or {}).get("name")),
            }
            for aid in candidate_actors
        },
        "known_locations": ", ".join(f"{lid}: {n.get('name')}" for lid, n in list(locations.items())[:24]),
    }
    try:
        with rb.role("sensor"):
            res = decision_fn(st_payload, questions)
    except rb.BudgetExceeded:
        raise
    except Exception as exc:
        meta["error"] = str(exc) or type(exc).__name__
        return [], 0.0, meta

    ans = (res or {}).get("answers") or {}
    cost = float((res or {}).get("cost") or 0.0)
    moves: list[dict] = []

    for aid in candidate_actors:
        m_key = f"loc_moved__{aid}"
        p_key = f"loc_phase__{aid}"
        d_key = f"loc_destination__{aid}"
        t_key = f"loc_transition__{aid}"

        if m_key in ans:
            meta["evaluated_actors"].add(aid)
            moved_p = float((ans.get(m_key) or {}).get("noul", 0.0) or 0.0)
            meta["probs"][aid] = round(moved_p, 3)
            if moved_p < 0.65:
                meta["confirmed_stay"].add(aid)
                continue

            phase = (ans.get(p_key) or {}).get("choice") or "arrived"
            dest = (ans.get(d_key) or {}).get("choice")
            d_conf = float((ans.get(d_key) or {}).get("confidence", 0.0) or 0.0)
            cur_loc = (entities.get(aid) or {}).get("location_id")

            if phase == "left_unspecified" or dest == "__away__":
                if aid != "user":
                    moves.append({
                        "actor_id": aid,
                        "transition": "depart_unspecified",
                        "to_location_id": None,
                        "reason": "di chuyển theo sensor",
                        "source": "decision_location_pool",
                    })
                continue

            if phase == "at_door":
                door_target = dest if (isinstance(dest, str) and dest in locations) else user_loc
                if door_target and aid != "user":
                    moves.append({
                        "actor_id": aid,
                        "transition": "at_doorway",
                        "to_location_id": door_target,
                        "reason": "đứng ngoài cửa",
                        "source": "decision_location_pool",
                    })
                continue

            if phase == "in_transit":
                if isinstance(dest, str) and dest in locations and dest != cur_loc:
                    moves.append({
                        "actor_id": aid,
                        "transition": "depart_in_transit",
                        "to_location_id": dest,
                        "reason": "đang trên đường đi",
                        "source": "decision_location_pool",
                    })
                else:
                    new_name = _extract_new_place_from_text(narration)
                    moves.append({
                        "actor_id": aid,
                        "transition": "depart_in_transit" if new_name else "depart_unspecified",
                        "to_location_id": None,
                        **({"new_location": {"name": new_name, "scale": infer_place_scale(new_name, narration), "adjacent_to": cur_loc}} if new_name else {}),
                        "reason": "đang di chuyển",
                        "source": "decision_location_pool",
                    })
                continue

            # phase == "arrived"
            if isinstance(dest, str) and dest in locations and dest != cur_loc and d_conf >= 0.45:
                moves.append({
                    "actor_id": aid,
                    "transition": "arrive_known",
                    "to_location_id": dest,
                    "reason": "đã tới địa điểm mới",
                    "source": "decision_location_pool",
                })
            elif dest == "__new_place__" or (dest == "__unchanged__" and phase == "arrived"):
                new_name = _extract_new_place_from_text(narration)
                if new_name:
                    moves.append({
                        "actor_id": aid,
                        "transition": "arrive_new_place",
                        "to_location_id": None,
                        "new_location": {"name": new_name, "scale": infer_place_scale(new_name, narration), "adjacent_to": cur_loc},
                        "reason": new_name,
                        "source": "decision_location_pool",
                    })
                elif aid != "user":
                    moves.append({
                        "actor_id": aid,
                        "transition": "depart_unspecified",
                        "to_location_id": None,
                        "reason": "rời khỏi chỗ hiện tại",
                        "source": "decision_location_pool",
                    })
            continue

        # Legacy 7-way fallback support
        t_ans = ans.get(t_key) or {}
        d_ans = ans.get(d_key) or {}
        trans = t_ans.get("choice")
        t_conf = float(t_ans.get("confidence", 0.0) or 0.0)
        dest = d_ans.get("choice")
        d_conf = float(d_ans.get("confidence", 0.0) or 0.0)
        if not t_ans:
            continue
        meta["evaluated_actors"].add(aid)
        if trans not in pools.SPATIAL_TRANSITION_POOL or trans == "stay_here" or t_conf < 0.60:
            meta["confirmed_stay"].add(aid)
            continue
        if trans == "depart_unspecified" or dest == "__away__":
            moves.append({"actor_id": aid, "transition": "depart_unspecified", "to_location_id": None, "reason": "rời khỏi chỗ hiện tại", "source": "decision_location_pool"})
        elif dest in locations and d_conf >= 0.55:
            moves.append({"actor_id": aid, "transition": trans, "to_location_id": dest, "reason": "đã tới địa điểm mới", "source": "decision_location_pool"})

    if not ans:
        meta["error"] = "empty_decision_answers"
    return moves, cost, meta


def run_decision_location_check(
    decision_fn: Callable[[dict, dict], dict] | None,
    pack: dict,
    state: dict,
    text: str,
    candidate_actors: list[str],
    *,
    context_stage: str = "post_reply",
) -> tuple[list[dict], float]:
    """Evaluate Character Location Question Pool via Decision API."""
    moves, cost, _ = evaluate_location_with_decision(
        decision_fn, pack, state, text, candidate_actors, context_stage=context_stage,
    )
    return moves, cost
