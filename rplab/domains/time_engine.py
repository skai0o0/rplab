"""Domain 1: Quantitative Time Lapse Parser, Monotonic Duration Resolver, & Spatiotemporal Awareness."""

from __future__ import annotations

import datetime
import re
from typing import Any

from . import pools
from rplab.text.names import QUOTED_RE

_QUOTED_RE = QUOTED_RE
_ITALIC_RE = re.compile(r"\*([^*\n]+)\*")
_FUTURE_WORD_RE = re.compile(
    r"\b(?:hẹn|lát\s+nữa|chút\s+nữa|tí\s+nữa|mai\s+mốt|tuần\s+tới|sẽ|dự\s+định)\b",
    re.I,
)
_FUTURE_UNIT_FOLLOW_RE = re.compile(r"^\s*(?:nữa|tới|sắp)\b", re.I)

# Explicit duration patterns in Vietnamese & English narration
_COMPOSITE_HM_RE = re.compile(
    r"(\d+(?:[.,]\d+)?)\s*(?:tiếng(?:\s+đồng\s+hồ)?|giờ|hours?|hrs?|h)\s*"
    r"(?:(\d+)\s*(?:phút|minutes?|mins?|ph|p)\b|(rưỡi))",
    re.I,
)
_HALF_HOUR_WORDS_RE = re.compile(r"\b(?:nửa\s+(?:tiếng|giờ)|half\s+an?\s+hour)\s*(?:sau|trôi\s+qua|later)?\b", re.I)
_ONE_HALF_WORDS_RE = re.compile(r"\b(?:một\s+)?(?:tiếng|giờ)\s+rưỡi\s*(?:sau|trôi\s+qua|later)?\b", re.I)

_HOURS_ELAPSED_RE = re.compile(
    r"(?:(?:sau|trôi\s+qua|qua|được|mất|hết|khoảng|gần|hơn)\s+)?(\d+(?:[.,]\d+)?)\s*"
    r"(?:tiếng(?:\s+đồng\s+hồ)?|giờ|hours?|hrs?)(?:\s+(sau|trôi\s+qua|nữa|later))?\b",
    re.I,
)
_MINUTES_ELAPSED_RE = re.compile(
    r"(?:(?:sau|trôi\s+qua|qua|được|mất|hết|khoảng|gần|hơn)\s+)?(\d+)\s*"
    r"(?:phút|minutes?|mins?|ph|p)(?:\s+(sau|trôi\s+qua|nữa|later))?\b",
    re.I,
)
_DAYS_ELAPSED_RE = re.compile(
    r"(?:(?:sau|trôi\s+qua|qua|hết)\s+(\d+)\s*ngày|(\d+)\s*ngày\s*(?:sau|trôi\s+qua|later))\b",
    re.I,
)
_CLOCK_TARGET_RE = re.compile(
    r"\b(?:đến|tới|sang|vào\s+lúc|lúc)\s+(\d{1,2})\s*(?:h|giờ|:)\s*(\d{1,2})?\s*(sáng|trưa|chiều|tối|đêm|am|pm)?\b",
    re.I,
)

# Day-part and relative narrative pauses
_NEXT_MORNING_RE = re.compile(r"\b(?:sáng\s+hôm\s+sau|ngày\s+hôm\s+sau|hôm\s+sau|ngủ\s+tới\s+sáng|ngủ\s+qua\s+đêm|the\s+next\s+morning|next\s+day)\b", re.I)
_MIDNIGHT_RE = re.compile(r"\b(?:đến\s+đêm|tới\s+đêm|đêm\s+khuya|nửa\s+đêm|khuya\s+rồi|midnight)\b", re.I)
_EVENING_RE = re.compile(r"\b(?:đến\s+tối|tới\s+tối|tối\s+hôm\s+đó|buổi\s+tối\s+hôm\s+đó|trời\s+tối\s+hẳn|chiều\s+tối|hoàng\s+hôn|chập\s+tối|that\s+evening|nightfall)\b", re.I)
_LATE_AFTERNOON_RE = re.compile(r"\b(?:chiều\s+muộn|cuối\s+chiều|xế\s+chiều|late\s+afternoon)\b", re.I)
_AFTERNOON_RE = re.compile(r"\b(?:đến\s+chiều|tới\s+chiều|buổi\s+chiều\s+hôm\s+đó|this\s+afternoon)\b", re.I)
_NOON_RE = re.compile(r"\b(?:đến\s+trưa|tới\s+trưa|giữa\s+trưa|around\s+noon)\b", re.I)

_MULTI_HOUR_RE = re.compile(r"\b(?:vài\s+(?:tiếng|giờ)\s+sau|mấy\s+(?:tiếng|giờ)\s+sau|cả\s+buổi|hết\s+buổi|suốt\s+buổi|several\s+hours\s+later|hours\s+later)\b", re.I)
_EXTENDED_PAUSE_RE = re.compile(r"\b(?:một\s+hồi\s+lâu|hồi\s+lâu(?:\s+sau)?|khá\s+lâu\s+sau|lâu\s+sau|một\s+hồi\s+sau|quite\s+a\s+while\s+later)\b", re.I)
_FEW_MIN_PAUSE_RE = re.compile(r"\b(?:vài\s+phút\s+sau|ít\s+phút\s+sau|mấy\s+phút\s+sau|a\s+few\s+minutes\s+later)\b", re.I)
_BRIEF_PAUSE_RE = re.compile(r"\b(?:một\s+lát\s+sau|lát\s+sau|một\s+lúc\s+sau|lúc\s+sau|một\s+chốc\s+sau|chốc\s+lát|chốc\s+sau|chút\s+sau|sau\s+đó\s+một\s+lúc|a\s+while\s+later|moments\s+later|shortly\s+after|later)\b", re.I)

# Activity duration hints in unquoted narration
_SLEEP_ACT_RE = re.compile(r"\b(?:ngủ\s+trưa|chợp\s+mắt|ngả\s+lưng\s+ngủ|nằm\s+ngủ)\b", re.I)
_MEAL_ACT_RE = re.compile(r"\b(?:ăn\s+trưa|ăn\s+tối|ăn\s+sáng|ngồi\s+uống\s+cà\s+phê|ngồi\s+quán|dùng\s+bữa)\b", re.I)
_WORK_ACT_RE = re.compile(r"\b(?:cùng\s+làm\s+(?:đồ\s+án|bài|slide)|ngồi\s+(?:học\s+nhóm|làm\s+bài|viết\s+báo\s+cáo|sửa\s+slide)|ôn\s+bài\s+cùng|chơi\s+hết\s+trận)\b", re.I)
_ERRAND_ACT_RE = re.compile(r"\b(?:đi\s+mua\s+nước|ra\s+căn\s+tin\s+mua|đi\s+vệ\s+sinh|in\s+tài\s+liệu|thu\s+dọn\s+đồ|gập\s+laptop|cất\s+đồ)\b", re.I)
_DEEP_TALK_RE = re.compile(r"\b(?:tâm\s+sự|tranh\s+luận|nói\s+chuyện\s+nghiêm\s+túc|giải\s+thích\s+kỹ|bàn\s+kỹ)\b", re.I)

_WEEKDAYS_VI = ("Thứ Hai", "Thứ Ba", "Thứ Tư", "Thứ Năm", "Thứ Sáu", "Thứ Bảy", "Chủ Nhật")


def _extract_narration_text(user_text: str) -> tuple[str, bool]:
    """Return unquoted narration plus any italicized stage directions, and whether text has quotes."""
    raw = str(user_text or "").strip()
    has_quotes = bool(_QUOTED_RE.search(raw))
    outside = _QUOTED_RE.sub(" ", raw).strip()
    parts = [outside] if outside else []
    for m in _ITALIC_RE.finditer(raw):
        it = m.group(1).strip()
        if it and it not in outside:
            parts.append(it)
    return " ".join(parts).strip(), has_quotes


def _is_future_clause(full_text: str, start: int, end: int, has_quotes: bool) -> bool:
    """Guard against treating spoken future plans (`hẹn 2 tiếng nữa`) as elapsed time."""
    if _FUTURE_UNIT_FOLLOW_RE.match(full_text[end:min(len(full_text), end + 16)]):
        return True
    if not has_quotes:
        window_before = full_text[max(0, start - 28):start]
        if _FUTURE_WORD_RE.search(window_before):
            return True
    return False


def _cur_minutes(clock: dict | None) -> int:
    c = clock or {}
    return (int(c.get("hour", 14)) % 24) * 60 + (int(c.get("minute", 0)) % 60)


def parse_narration_time_lapse(user_text: str, current_clock: dict | None) -> dict[str, Any] | None:
    """Parse explicit or relative elapsed time from narration/stage directions in `user_text`."""
    narration, has_quotes = _extract_narration_text(user_text)
    if not narration:
        return None

    # 1. Explicit numeric composite durations (e.g. `1 tiếng 30 phút`, `1h30p`, `2 tiếng rưỡi`)
    m = _COMPOSITE_HM_RE.search(narration)
    if m and not _is_future_clause(narration, m.start(), m.end(), has_quotes):
        hrs = float(m.group(1).replace(",", "."))
        mins_part = int(m.group(2)) if m.group(2) else (30 if m.group(3) else 0)
        total = max(1, min(10080, int(round(hrs * 60)) + mins_part))
        return {"group": "explicit_duration_skip", "minutes": total, "time_continuity": "time_skip", "reason": m.group(0).strip()}

    m = _ONE_HALF_WORDS_RE.search(narration)
    if m and not _is_future_clause(narration, m.start(), m.end(), has_quotes):
        return {"group": "explicit_duration_skip", "minutes": 90, "time_continuity": "time_skip", "reason": m.group(0).strip()}

    m = _HALF_HOUR_WORDS_RE.search(narration)
    if m and not _is_future_clause(narration, m.start(), m.end(), has_quotes):
        return {"group": "extended_pause", "minutes": 30, "time_continuity": "time_skip", "reason": m.group(0).strip()}

    # Explicit days
    m = _DAYS_ELAPSED_RE.search(narration)
    if m and not _is_future_clause(narration, m.start(), m.end(), has_quotes):
        days = int(m.group(1) or m.group(2) or 1)
        total = max(1440, min(10080, days * 1440))
        return {"group": "explicit_duration_skip", "minutes": total, "time_continuity": "time_skip", "reason": m.group(0).strip()}

    # Explicit hours (require elapsed cue prefix/suffix or stage-direction isolation)
    for m in _HOURS_ELAPSED_RE.finditer(narration):
        raw_seg = m.group(0).strip()
        has_cue = bool(m.group(2)) or bool(re.match(r"^(?:sau|trôi\s+qua|qua|được|mất|hết|khoảng|gần|hơn)\b", raw_seg, re.I))
        if not has_cue or (m.group(2) and m.group(2).lower() == "nữa"):
            continue
        if _is_future_clause(narration, m.start(), m.end(), has_quotes):
            continue
        hrs = float(m.group(1).replace(",", "."))
        total = max(1, min(10080, int(round(hrs * 60))))
        return {"group": "explicit_duration_skip", "minutes": total, "time_continuity": "time_skip", "reason": raw_seg}

    # Explicit minutes with elapsed cue
    for m in _MINUTES_ELAPSED_RE.finditer(narration):
        raw_seg = m.group(0).strip()
        has_cue = bool(m.group(2)) or bool(re.match(r"^(?:sau|trôi\s+qua|qua|được|mất|hết|khoảng|gần|hơn)\b", raw_seg, re.I))
        if not has_cue or (m.group(2) and m.group(2).lower() == "nữa"):
            continue
        if _is_future_clause(narration, m.start(), m.end(), has_quotes):
            continue
        total = max(1, min(10080, int(m.group(1))))
        return {"group": "explicit_duration_skip", "minutes": total, "time_continuity": "time_skip", "reason": raw_seg}

    # 2. Explicit target wall-clock time (`đến 17h30`, `tới 8 giờ tối`)
    m = _CLOCK_TARGET_RE.search(narration)
    if m and not _is_future_clause(narration, m.start(), m.end(), has_quotes):
        hr = int(m.group(1))
        mn = int(m.group(2) or 0)
        ampm = (m.group(3) or "").lower()
        if 0 <= hr <= 23 and 0 <= mn <= 59:
            if ampm in ("chiều", "tối", "đêm", "pm") and hr < 12:
                hr += 12
            elif ampm == "sáng" and hr == 12:
                hr = 0
            cur = _cur_minutes(current_clock)
            tgt = hr * 60 + mn
            delta = (tgt - cur) % 1440
            if delta == 0:
                delta = 1440
            return {"group": "explicit_clock_jump", "minutes": delta, "time_continuity": "time_skip", "reason": m.group(0).strip()}

    # 3. Day-part / overnight shifts
    cur = _cur_minutes(current_clock)
    if (m := _NEXT_MORNING_RE.search(narration)):
        delta = max(360, (1440 - cur) + 8 * 60)
        return {"group": "day_part_shift", "minutes": min(960, delta), "time_continuity": "time_skip", "reason": m.group(0).strip()}
    if (m := _MIDNIGHT_RE.search(narration)):
        delta = (23 * 60 - cur) if cur < 22 * 60 + 30 else 60
        return {"group": "day_part_shift", "minutes": max(60, min(960, delta)), "time_continuity": "time_skip", "reason": m.group(0).strip()}
    if (m := _EVENING_RE.search(narration)):
        delta = (19 * 60 + 30 - cur) if cur < 19 * 60 else 60
        return {"group": "day_part_shift", "minutes": max(60, min(960, delta)), "time_continuity": "time_skip", "reason": m.group(0).strip()}
    if (m := _LATE_AFTERNOON_RE.search(narration)):
        delta = (17 * 60 - cur) if cur < 16 * 60 + 45 else 45
        return {"group": "day_part_shift", "minutes": max(45, min(960, delta)), "time_continuity": "time_skip", "reason": m.group(0).strip()}
    if (m := _AFTERNOON_RE.search(narration)):
        tgt = 15 * 60 if cur < 14 * 60 + 30 else 16 * 60 + 30
        delta = max(60, tgt - cur) if cur < tgt else 60
        return {"group": "day_part_shift", "minutes": min(960, delta), "time_continuity": "time_skip", "reason": m.group(0).strip()}
    if (m := _NOON_RE.search(narration)):
        delta = (12 * 60 - cur) if cur < 11 * 60 + 30 else 60
        return {"group": "day_part_shift", "minutes": max(60, min(960, delta)), "time_continuity": "time_skip", "reason": m.group(0).strip()}

    # 4. Relative narrative pauses (`lát sau`, `một lúc sau`, `hồi lâu`, `vài tiếng sau`)
    if (m := _MULTI_HOUR_RE.search(narration)):
        return {"group": "multi_hour_lapse", "minutes": 120, "time_continuity": "time_skip", "reason": m.group(0).strip()}
    if (m := _EXTENDED_PAUSE_RE.search(narration)):
        return {"group": "extended_pause", "minutes": 30, "time_continuity": "time_skip", "reason": m.group(0).strip()}
    if (m := _FEW_MIN_PAUSE_RE.search(narration)):
        return {"group": "brief_pause", "minutes": 5, "time_continuity": "time_skip", "reason": m.group(0).strip()}
    if (m := _BRIEF_PAUSE_RE.search(narration)):
        return {"group": "brief_pause", "minutes": 10, "time_continuity": "time_skip", "reason": m.group(0).strip()}

    return None


def infer_activity_duration(user_text: str, state_id: str) -> tuple[str, int, str]:
    """Infer realistic quantitative duration when no explicit time skip is present."""
    if state_id == "inner_thought":
        return "micro_beat", 0, "độc thoại nội tâm"
    narration, _ = _extract_narration_text(user_text)
    if narration:
        if _SLEEP_ACT_RE.search(narration):
            return "rest_sleep", 45, "nghỉ ngơi / chợp mắt"
        if _MEAL_ACT_RE.search(narration):
            return "meal_break", 30, "ăn uống / cà phê"
        if _WORK_ACT_RE.search(narration):
            return "work_study_block", 45, "học nhóm / làm việc"
        if _ERRAND_ACT_RE.search(narration):
            return "quick_errand", 6, "việc vặt nhanh"
        if _DEEP_TALK_RE.search(narration):
            return "deep_talk", 8, "trò chuyện chuyên sâu"
    if state_id in ("private_whisper", "written_note", "nonverbal_signal", "remote_dm"):
        return "micro_beat", 1, "nhịp trao đổi ngắn"
    mins = 3 if len(str(user_text or "").strip()) >= 120 else 2
    return "dialogue_turn", mins, "trao đổi hội thoại"


def resolve_turn_duration(
    user_text: str,
    current_clock: dict | None,
    proposal: dict[str, Any] | None,
    last_state_id: str,
) -> tuple[str, str, int, str]:
    """Resolve (time_continuity, action_duration_group, duration_minutes, reason) monotonically."""
    parsed = parse_narration_time_lapse(user_text, current_clock)
    if parsed is not None:
        return parsed["time_continuity"], parsed["group"], int(parsed["minutes"]), parsed["reason"]

    if last_state_id == "inner_thought":
        return "simultaneous", "micro_beat", 0, "độc thoại nội tâm"

    prop = proposal if isinstance(proposal, dict) else {}
    prop_tc = prop.get("time_continuity")
    prop_group = prop.get("action_duration_group")
    if isinstance(prop_group, str) and prop_group in pools.ACTION_DURATION_POOL and prop_tc not in ("simultaneous", "future_mention_only"):
        mins = pools.clamp_duration(prop_group, prop.get("duration_minutes"))
        # Monotonic floor for real spoken/action turns so dialogue doesn't freeze the clock at +0m
        if mins <= 0:
            mins = 2 if (prop_group == "dialogue_turn" and len(str(user_text or "").strip()) >= 40) else 1
        return (prop_tc if isinstance(prop_tc, str) and prop_tc in ("sequential", "ongoing_activity", "time_skip") else "sequential"), prop_group, mins, "stage1_duration"

    group_id, mins, reason = infer_activity_duration(user_text, last_state_id)
    tc = "ongoing_activity" if group_id in ("work_study_block", "meal_break", "rest_sleep") else "sequential"
    return tc, group_id, mins, reason


def format_clock_short(clock: dict | None) -> str:
    if not isinstance(clock, dict) or not clock:
        return ""
    return f"{int(clock.get('hour', 0)):02d}:{int(clock.get('minute', 0)):02d}"


def part_of_day_hint(hour: int) -> tuple[str, str]:
    h = int(hour) % 24
    if 5 <= h < 8:
        return "sáng sớm", "nắng nhẹ đầu ngày"
    if 8 <= h < 11:
        return "buổi sáng", "trời sáng rõ"
    if 11 <= h < 13:
        return "buổi trưa", "nắng trưa gắt"
    if 13 <= h < 17:
        return "buổi chiều", "ánh nắng chiều dịu dần" if h >= 16 else "buổi chiều"
    if h == 17:
        return "chiều muộn", "nắng xế sắp tắt"
    if 18 <= h < 22:
        return "buổi tối", "trời đã tối, đèn phòng bật sáng"
    return "đêm khuya", "không gian yên tĩnh về đêm"


def format_clock_rich(clock: dict | None) -> str:
    """Format Vietnamese date, weekday, HH:MM, part-of-day, and environmental cue."""
    c = clock or {}
    hour = int(c.get("hour", 14)) % 24
    minute = int(c.get("minute", 0)) % 60
    part, env_cue = part_of_day_hint(hour)
    if c.get("mode", "calendar") == "calendar":
        try:
            dt = datetime.date(int(c.get("year", 2026)), int(c.get("month", 10)), int(c.get("day", 17)))
            wd = _WEEKDAYS_VI[dt.weekday()]
            return f"{wd}, {dt.day:02d}/{dt.month:02d}/{dt.year} · {hour:02d}:{minute:02d} ({part} — {env_cue})"
        except ValueError:
            pass
    day_num = int(c.get("day", 1))
    return f"Ngày {day_num} · {hour:02d}:{minute:02d} ({part} — {env_cue})"


def location_breadcrumb(locations: dict, loc_id: str | None) -> str:
    """Build full hierarchical breadcrumb `Parent > Sub > Room` safely."""
    if not loc_id or not isinstance(locations, dict):
        return str(loc_id or "chưa rõ")
    parts: list[str] = []
    seen: set[str] = set()
    cur: str | None = loc_id
    while cur and cur not in seen and cur in locations:
        seen.add(cur)
        node = locations.get(cur) or {}
        parts.append(str(node.get("name") or cur))
        cur = node.get("parent")
    if not parts:
        return str(loc_id)
    return " > ".join(reversed(parts))


# ----------------------------------------------------------------------------- Legacy/World Clock Helpers
WEEKDAYS_VI = ("Thứ Hai", "Thứ Ba", "Thứ Tư", "Thứ Năm", "Thứ Sáu", "Thứ Bảy", "Chủ Nhật")
TIME_DELTAS = {
    "instant": 0,
    "dialogue": 1,
    "brief": 5,
    "short": 15,
    "medium": 45,
    "long": 180,
}
TIME_DELTA_LABELS = {
    "instant": "Không trôi thêm thời gian (+0 phút)",
    "dialogue": "Trao đổi ngắn (+1 phút)",
    "brief": "Việc vặt thoáng qua (+5 phút)",
    "short": "Trò chuyện / làm việc ngắn (+15 phút)",
    "medium": "Một tiết / buổi nhỏ / ăn uống (+45 phút)",
    "long": "Nửa buổi / sự kiện dài (+180 phút)",
    "next_morning": "Chuyển sang sáng hôm sau (07:00)",
    "explicit_time": "Người chơi chỉ định một mốc giờ/ngày cụ thể",
}

def time_period_vi(hour):
    if 0 <= hour < 5:
        return "rạng sáng"
    if 5 <= hour < 11:
        return "sáng"
    if 11 <= hour < 13:
        return "trưa"
    if 13 <= hour < 18:
        return "chiều"
    if 18 <= hour < 22:
        return "tối"
    return "đêm"


def format_clock(clock):
    if not isinstance(clock, dict):
        return str(clock or "?")
    mode = clock.get("mode", "calendar")
    hour = int(clock.get("hour", 12))
    minute = int(clock.get("minute", 0))
    period = time_period_vi(hour)
    if mode == "timeless":
        return f"{hour:02d}:{minute:02d} {period}"
    if mode == "day_counter":
        day = int(clock.get("day", 1))
        return f"Ngày {day} · {hour:02d}:{minute:02d} {period}"
    year = int(clock.get("year", 2027))
    month = int(clock.get("month", 8))
    day = int(clock.get("day", 28))
    try:
        dt = datetime.datetime(year, month, day, hour, minute)
        wd = WEEKDAYS_VI[dt.weekday()]
        return f"{wd}, {dt.day:02d}/{dt.month:02d}/{dt.year} · {dt.hour:02d}:{dt.minute:02d} {period}"
    except ValueError:
        return f"{day:02d}/{month:02d}/{year} · {hour:02d}:{minute:02d} {period}"


def apply_time_delta(clock, delta_key, explicit_obj=None, travel_min=0):
    """Cap nhat dong ho deterministic theo buoc nhay huu han hoac explicit_time."""
    c = dict(clock or {})
    mode = c.get("mode", "calendar")
    year = int(c.get("year", 2027))
    month = int(c.get("month", 8))
    day = int(c.get("day", 28))
    hour = int(c.get("hour", 12))
    minute = int(c.get("minute", 30))
    try:
        dt = datetime.datetime(year, month, day, hour, minute)
    except ValueError:
        dt = datetime.datetime(2027, 8, 28, 12, 30)

    if delta_key == "next_morning":
        dt = (dt + datetime.timedelta(days=1)).replace(hour=7, minute=0)
    elif delta_key == "explicit_time" and isinstance(explicit_obj, dict):
        nh = explicit_obj.get("hour")
        nm = explicit_obj.get("minute")
        day_offset = max(0, int(explicit_obj.get("day_offset") or 0))
        allow_rewind = bool(explicit_obj.get("allow_rewind"))
        new_dt = dt + datetime.timedelta(days=day_offset)
        if nh is not None:
            nh = max(0, min(23, int(nh)))
            nm = max(0, min(59, int(nm if nm is not None else 0)))
            cand = new_dt.replace(hour=nh, minute=nm)
            # Monotonic Guard (#17): khong bao gio lui dong ho va khong tu +1 ngay khi day_offset == 0 (tru luc dat moc gio dau canh)
            if not allow_rewind and day_offset == 0 and cand < dt:
                cand_pm = new_dt.replace(hour=nh + 12, minute=nm) if (nh < 12 and dt.hour >= 12) else None
                if cand_pm is not None and cand_pm >= dt:
                    cand = cand_pm
                else:
                    cand = dt
            new_dt = cand
        if explicit_obj.get("year") and explicit_obj.get("month") and explicit_obj.get("day"):
            try:
                cand_date = new_dt.replace(
                    year=int(explicit_obj["year"]),
                    month=int(explicit_obj["month"]),
                    day=int(explicit_obj["day"]),
                )
                if allow_rewind or cand_date >= dt:
                    new_dt = cand_date
            except ValueError:
                pass
        if not allow_rewind and new_dt < dt:
            new_dt = dt
        dt = new_dt
    else:
        mins = TIME_DELTAS.get(delta_key, 0)
        if delta_key == "instant" and travel_min:
            mins = int(travel_min)
        dt = dt + datetime.timedelta(minutes=mins)

    return {
        "mode": mode,
        "year": dt.year,
        "month": dt.month,
        "day": dt.day,
        "hour": dt.hour,
        "minute": dt.minute,
    }


def _clock_to_dt(clock):
    c = clock or {}
    try:
        return datetime.datetime(
            int(c.get("year", 2027)),
            int(c.get("month", 8)),
            int(c.get("day", 28)),
            int(c.get("hour", 12)),
            int(c.get("minute", 30)),
        )
    except ValueError:
        return datetime.datetime(2027, 8, 28, 12, 30)


def clock_diff_minutes(old_clock, new_clock):
    """Chenh lech phut giua hai moc clock."""
    return int((_clock_to_dt(new_clock) - _clock_to_dt(old_clock)).total_seconds() // 60)


def reset_stale_npc_locations(pack, state, old_clock, new_clock, excluded_ids=()):
    """Case #11: Reset vi tri NPC khong di cung user ve start_location/schedule_hint khi qua ngay hoac tua >= 3h."""
    if not isinstance(old_clock, dict) or not isinstance(new_clock, dict):
        return []
    day_changed = (
        old_clock.get("day") != new_clock.get("day")
        or old_clock.get("month") != new_clock.get("month")
        or old_clock.get("year") != new_clock.get("year")
    )
    if not day_changed and clock_diff_minutes(old_clock, new_clock) < 180:
        return []
    hour = int(new_clock.get("hour", 12))
    tod = "morning" if 5 <= hour < 12 else ("afternoon" if 12 <= hour < 18 else ("evening" if 18 <= hour < 22 else "night"))
    locs = state.get("locations") or pack.get("locations") or {}
    ents = state.get("entities") or {}
    excl = set(excluded_ids or ())
    moved = []
    for c in pack.get("cast") or []:
        cid = c.get("char_id")
        if not cid or cid in excl or cid not in ents:
            continue
        ent = ents[cid]
        ent.pop("at_door", None)
        ent.pop("transit", None)
        sched = c.get("schedule_hint")
        target = sched.get(tod) if isinstance(sched, dict) else None
        if not target or target not in locs:
            target = c.get("start_location")
        if target and target in locs and ent.get("location_id") != target:
            ent["location_id"] = target
            ent["silence_turns"] = 0
            moved.append(cid)
    return moved
