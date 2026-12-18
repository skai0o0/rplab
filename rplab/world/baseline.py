"""Six-axis behavioral baseline, daily life events, and natural-language anomaly detection.

Pure Python stdlib only: no I/O, no LLM calls, and no raw numeric scores ever leave
this module into Writer prompts.
"""

from __future__ import annotations

import copy
import datetime
import hashlib
import random
from typing import Any

AXES: tuple[str, ...] = ("talkative", "energy", "warmth", "impulsive", "guarded", "volatile")

_HIGH_CUES: dict[str, tuple[str, ...]] = {
    "talkative": ("hoạt ngôn", "nói nhiều", "lầy", "mồm mép", "tám", "nhiệt tình", "xởi lởi", "vui tính"),
    "energy": ("năng nổ", "tăng động", "nhanh nhẹn", "xông xáo", "năng lượng", "chăm chỉ", "nổi bật"),
    "warmth": ("ấm áp", "quan tâm", "tốt bụng", "chu đáo", "hiền", "dịu dàng", "biết nghĩ", "hay giúp"),
    "impulsive": ("bốc đồng", "thẳng tính", "nóng nảy", "liều", "nói thẳng", "hấp tấp", "bất chấp"),
    "guarded": ("kín tiếng", "ít lộ", "đề phòng", "giữ kẽ", "lạnh lùng", "thận trọng", "giấu cảm xúc", "tự trọng"),
    "volatile": ("nhạy cảm", "dễ xúc động", "thất thường", "hay dỗi", "dễ cáu", "mỏng manh", "nóng tính"),
}

_LOW_CUES: dict[str, tuple[str, ...]] = {
    "talkative": ("ít nói", "trầm tính", "trầm lặng", "lầm lì", "im lặng", "khép kín"),
    "energy": ("uể oải", "lười", "lờ đờ", "chậm rãi", "bình thản", "thờ ơ"),
    "warmth": ("lạnh nhạt", "vô tâm", "khô khan", "cục súc", "khó gần"),
    "impulsive": ("kiềm chế", "điềm đạm", "chín chắn", "cân nhắc", "nguyên tắc", "cầu toàn"),
    "guarded": ("thật thà", "ruột để ngoài da", "dễ đọc", "bộc trực", "vô tư"),
    "volatile": ("vững vàng", "điềm tĩnh", "ổn định", "bình tĩnh", "lì đòn"),
}

LIFE_EVENT_POOL: tuple[dict[str, Any], ...] = (
    {
        "id": "good_news",
        "label": "nhận được tin vui từ gia đình hoặc chuyện riêng",
        "mood": "happy",
        "delta": {"energy": 1, "warmth": 1, "talkative": 1},
        "weight_axes": {"warmth": 1, "energy": 1},
    },
    {
        "id": "praised_work",
        "label": "vừa được khen ngợi về một việc mình làm tốt",
        "mood": "happy",
        "delta": {"energy": 1, "talkative": 1},
        "weight_axes": {"energy": 1},
    },
    {
        "id": "poor_sleep",
        "label": "đêm qua mất ngủ, sáng dậy hơi mệt và hụt sức",
        "mood": "normal",
        "delta": {"energy": -2, "talkative": -1},
        "weight_axes": {"volatile": 1},
    },
    {
        "id": "bad_score",
        "label": "vừa nhận kết quả hoặc phản hồi không như ý",
        "mood": "sad",
        "delta": {"energy": -1, "talkative": -1, "guarded": 1},
        "weight_axes": {"volatile": 1, "guarded": 1},
    },
    {
        "id": "family_worry",
        "label": "đang có chút chuyện gia đình khiến đầu óc phân tâm",
        "mood": "anxious",
        "delta": {"talkative": -1, "warmth": -1, "guarded": 1},
        "weight_axes": {"guarded": 1, "volatile": 1},
    },
    {
        "id": "minor_quarrel",
        "label": "vừa va chạm bực mình với người quen từ trước khi vào cảnh",
        "mood": "angry",
        "delta": {"warmth": -1, "impulsive": 1},
        "weight_axes": {"impulsive": 1, "volatile": 1},
    },
    {
        "id": "secret_crush_fluster",
        "label": "đang bối rối vì một suy nghĩ riêng khó nói thành lời",
        "mood": "flustered",
        "delta": {"talkative": -1, "guarded": 1},
        "weight_axes": {"volatile": 1},
    },
    {
        "id": "unexpected_errand",
        "label": "bị dồn thêm việc lặt vặt ngoài kế hoạch nên hơi vội",
        "mood": "anxious",
        "delta": {"energy": 1, "impulsive": 1, "warmth": -1},
        "weight_axes": {"energy": 1, "impulsive": 1},
    },
    {
        "id": "nostalgic_memory",
        "label": "chợt nhớ lại một chuyện cũ làm lòng chùng xuống",
        "mood": "sad",
        "delta": {"talkative": -1, "energy": -1},
        "weight_axes": {"warmth": 1, "volatile": 1},
    },
    {
        "id": "quiet_relief",
        "label": "vừa giải quyết xong một nỗi lo dai dẳng nên thấy nhẹ nhõm",
        "mood": "happy",
        "delta": {"warmth": 1, "guarded": -1},
        "weight_axes": {"warmth": 1},
    },
)


def _clamp(val: int) -> int:
    return max(1, min(5, int(val)))


def _day_index(clock: dict | None) -> int:
    if not isinstance(clock, dict):
        return 0
    if clock.get("mode", "calendar") == "calendar":
        try:
            dt = datetime.date(
                int(clock.get("year", 2027)),
                int(clock.get("month", 8)),
                int(clock.get("day", 30)),
            )
            return dt.toordinal()
        except (ValueError, TypeError):
            return 0
    try:
        return int(clock.get("day", 1))
    except (TypeError, ValueError):
        return 0


def infer_baseline(char_card: dict | None) -> dict[str, int]:
    """Read authored 1..5 baseline on ``core.baseline`` or deterministically infer from card text."""
    core = (char_card or {}).get("core") or {}
    authored = core.get("baseline")
    if isinstance(authored, dict):
        out = {}
        for ax in AXES:
            v = authored.get(ax)
            out[ax] = _clamp(int(v)) if isinstance(v, (int, float)) and not isinstance(v, bool) else 3
        if any(ax in authored for ax in AXES):
            return out

    voice = (char_card or {}).get("voice") or {}
    pers = core.get("personality")
    pers_txt = ", ".join(str(x) for x in pers) if isinstance(pers, list) else str(pers or "")
    blob = " ".join([
        str(core.get("one_liner") or ""),
        pers_txt,
        str(core.get("values") or ""),
        str(voice.get("tone") or ""),
    ]).casefold()

    scores = dict.fromkeys(AXES, 3)
    for ax in AXES:
        hi = sum(1 for cue in _HIGH_CUES[ax] if cue in blob)
        lo = sum(1 for cue in _LOW_CUES[ax] if cue in blob)
        if hi or lo:
            scores[ax] = _clamp(3 + min(2, hi) - min(2, lo))
    return scores


def ensure_behavior(pack: dict, state: dict, cid: str) -> dict[str, Any]:
    """Ensure ``state['entities'][cid]['behavior']`` exists and return it."""
    ent = (state.setdefault("entities", {})).setdefault(cid, {})
    day = _day_index(state.get("clock"))
    beh = ent.get("behavior")
    card = (pack.get("characters") or {}).get(cid) or {}
    if not isinstance(beh, dict) or not isinstance(beh.get("base"), dict):
        base = infer_baseline(card)
        beh = {
            "base": base,
            "today": copy.deepcopy(base),
            "last_event_day": day,
            "life_events": [],
        }
        ent["behavior"] = beh
        return beh
    for ax in AXES:
        beh["base"].setdefault(ax, 3)
    today = beh.setdefault("today", copy.deepcopy(beh["base"]))
    for ax in AXES:
        today.setdefault(ax, beh["base"][ax])
    beh.setdefault("last_event_day", day)
    beh.setdefault("life_events", [])
    return beh


def roll_daily_events(
    pack: dict,
    state: dict,
    *,
    seed_key: str = "",
) -> list[dict[str, Any]]:
    """Advance daily behavior decay and deterministically roll private life events when day changes."""
    cur_day = _day_index(state.get("clock"))
    if cur_day <= 0:
        return []
    key_base = seed_key or str(pack.get("id") or "world")
    rolled: list[dict[str, Any]] = []

    for entry in pack.get("cast") or []:
        cid = entry.get("char_id") if isinstance(entry, dict) else None
        if not isinstance(cid, str) or not cid:
            continue
        ent = (state.get("entities") or {}).get(cid)
        if not isinstance(ent, dict) or ent.get("status") == "departed" or ent.get("presence_mode") == "departed":
            continue
        beh = ensure_behavior(pack, state, cid)
        last_day = int(beh.get("last_event_day") or cur_day)
        if cur_day <= last_day:
            continue

        base = beh["base"]
        today = beh["today"]
        days_passed = min(5, cur_day - last_day)
        for _ in range(days_passed):
            for ax in AXES:
                diff = today[ax] - base[ax]
                if diff != 0:
                    # ~40% decay toward baseline per day (rounded toward base)
                    step = int(round(diff * 0.6))
                    today[ax] = _clamp(base[ax] + step)

        digest = hashlib.sha256(f"{key_base}:{cur_day}:{cid}".encode("utf-8")).hexdigest()
        rng = random.Random(int(digest[:16], 16))
        prob = 0.25 + (int(base.get("volatile", 3)) - 1) * 0.05  # 0.25 .. 0.45
        if rng.random() < prob:
            weights = []
            for ev in LIFE_EVENT_POOL:
                w = 1.0
                for ax, mul in (ev.get("weight_axes") or {}).items():
                    w += max(0, int(base.get(ax, 3)) - 2) * 0.4 * mul
                weights.append(max(0.2, w))
            chosen = rng.choices(LIFE_EVENT_POOL, weights=weights, k=1)[0]
            for ax, d in (chosen.get("delta") or {}).items():
                if ax in today:
                    today[ax] = _clamp(today[ax] + int(d))
            if chosen.get("mood"):
                ent["mood"] = chosen["mood"]
            rec = {
                "id": chosen["id"],
                "day": cur_day,
                "label": chosen["label"],
                "mood": chosen["mood"],
                "known_by": [cid],
            }
            beh["life_events"].append(rec)
            del beh["life_events"][:-8]
            rolled.append({"actor_id": cid, **rec})

        beh["last_event_day"] = cur_day
    return rolled


def detect_anomalies(pack: dict, state: dict, cid: str) -> list[dict[str, str]]:
    """Compare today's state vs baseline and return natural Vietnamese observations (zero numbers)."""
    ent = ((state or {}).get("entities") or {}).get(cid)
    if not isinstance(ent, dict):
        return []
    beh = ent.get("behavior")
    if not isinstance(beh, dict) or not isinstance(beh.get("base"), dict):
        return []

    base = beh["base"]
    today = beh.get("today") or base
    guarded = int(base.get("guarded", 3))
    threshold = 2 if guarded >= 4 else 1

    out: list[dict[str, str]] = []
    silence = int(ent.get("silence_turns") or 0)
    if int(base.get("talkative", 3)) >= 4 and silence >= 3:
        out.append({"kind": "silence", "text": "im lặng bất thường so với thường ngày"})

    d_talk = int(today.get("talkative", 3)) - int(base.get("talkative", 3))
    d_energy = int(today.get("energy", 3)) - int(base.get("energy", 3))
    d_warmth = int(today.get("warmth", 3)) - int(base.get("warmth", 3))

    if d_talk <= -threshold:
        out.append({"kind": "quiet", "text": "ít nói hẳn so với mọi ngày"})
    elif d_talk >= threshold:
        out.append({"kind": "chatty", "text": "nói nhiều và cởi mở hơn hẳn mọi ngày"})

    if d_energy <= -threshold:
        out.append({"kind": "tired", "text": "trông uể oải, hụt sức hơn thường lệ"})
    elif d_energy >= threshold:
        out.append({"kind": "energetic", "text": "có vẻ phấn chấn và đầy năng lượng hơn bình thường"})

    if d_warmth <= -threshold:
        out.append({"kind": "distant", "text": "có phần xa cách và ít để ý xung quanh hơn mọi khi"})

    mood = str(ent.get("mood") or "normal")
    if not out and mood != "normal":
        mood_map = {
            "anxious": "có vẻ bồn chồn, lo lắng khác thường",
            "angry": "đang giữ vẻ căng thẳng, bực bội",
            "sad": "trông chùng xuống, buồn rầu",
            "flustered": "có vẻ bối rối, mất tự nhiên",
            "happy": "trông vui vẻ khác hẳn mọi khi",
        }
        out.append({"kind": "mood", "text": mood_map.get(mood, "tâm trạng khác thường")})
    return out


def self_note(pack: dict, state: dict, cid: str) -> str:
    """Private inner-state observation for ``cid``'s own POV block (never shown to others, zero numbers)."""
    ent = ((state or {}).get("entities") or {}).get(cid)
    if not isinstance(ent, dict):
        return ""
    beh = ent.get("behavior")
    if not isinstance(beh, dict):
        return ""
    cur_day = _day_index(state.get("clock"))
    events = [
        ev for ev in (beh.get("life_events") or [])
        if isinstance(ev, dict) and (cur_day <= 0 or int(ev.get("day") or 0) == cur_day)
    ]
    notes: list[str] = []
    if events:
        latest = events[-1]
        if latest.get("label"):
            notes.append(f"Chuyện riêng hôm nay (chỉ mình tự biết): {latest['label']}.")
    base = beh.get("base") or {}
    today = beh.get("today") or {}
    if int(today.get("energy", 3)) - int(base.get("energy", 3)) <= -2:
        notes.append("Cơ thể hơi mệt và thiếu sức hơn mọi ngày.")
    elif int(today.get("talkative", 3)) - int(base.get("talkative", 3)) <= -1 and int(base.get("talkative", 3)) >= 4:
        notes.append("Hôm nay không có nhiều hứng mở lời như thường lệ.")
    return " ".join(notes)
