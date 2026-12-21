"""Scene summaries (who witnessed what), clock utilities and the memory lifecycle.

What a character remembers of a long session is the verbatim end of the conversation plus these
summaries, so nothing may fall between the two. Each run over the unsummarized turns writes one capsule
per conversation in it: a place, or a chat thread, with the people who were in on it. A chat going on
while a room talks is two capsules, not one per message. Old capsules are shortened into the arc of the
same witnesses, piece by piece: the beginning of the story and its newest part stay, the middle fades.
"""

from __future__ import annotations

import copy
import datetime
import re
from typing import Any, Callable

from rplab.domains import pools
from rplab.text.clip import clip_sentences

MAX_SCENE_CAPSULES = 16  # over this many, the oldest go into the arcs…
KEEP_SCENE_CAPSULES = 10  # …down to this many, several at once: every fold changes the prompt's start
SCENE_MESSAGES = 10  # one capsule covers at most this many messages
SUMMARY_CHARS = 400
ARC_PIECE_CHARS = 160  # one old scene inside an arc
ARC_CHARS = 1600
ARC_OPENING_PIECES = 2  # the start of the story never fades
MOVED_ON_MINUTES = 30
UNSUMMARIZED_MAX = 16  # the verbatim conversation in the prompt always reaches back at least this far

_EPHEMERAL_CLAIM_RE = re.compile(
    r"(?:nói\s+tạm\s+biệt|sẽ\s+thực\s+hiện|đang\s+nhờ|vừa\s+hỏi|đang\s+đi|"
    r"trạng\s+thái|tâm\s+trạng|vị\s+trí|đang\s+ở|đang\s+làm|hiện\s+tại|"
    r"định\s+làm|đang\s+mua|tạm\s+biệt|chuẩn\s+bị|vừa\s+xuống|chạy\s+đi)",
    re.I,
)
_FAR_FUTURE_AGENDA_RE = re.compile(
    r"\b(?:tối\s+nay|đêm\s+nay|ngày\s+mai|hôm\s+sau|tuần\s+sau|cuối\s+tuần|"
    r"thứ\s+[2-7]|chủ\s+nhật|sáng\s+mai|chiều\s+mai|tháng\s+sau)\b",
    re.I,
)
_TRANSIENT_INIT_RE = re.compile(
    r"(?:vừa\s+xuống|đang\s+mua|đang\s+trên\s+đường|chưa\s+tới|chuẩn\s+bị\s+tới|"
    r"vừa\s+đi|chạy\s+xuống|đang\s+đi\s+lên|mua\s+nước)",
    re.I,
)


def delivery_label(state_id: str | None) -> str:
    return {
        "inner_thought": "Ý nghĩ riêng",
        "remote_dm": "Nhắn riêng",
        "remote_group": "Nhóm chat",
        "voice_call": "Gọi thoại",
        "video_call": "Gọi video",
        "speakerphone_call": "Loa ngoài",
        "private_whisper": "Thì thầm",
        "written_note": "Mẩu giấy",
    }.get(state_id or "", "")


def _is_remote(msg: dict) -> bool:
    spec = pools.INTERACTION_STATE_POOL.get(msg.get("delivery_state") or "public_room") or {}
    return spec.get("channel", "in_person") != "in_person"


def _char_name(pack: dict, cid: str | None) -> str:
    if not cid or cid == "nguoi_dan_truyen":
        return "Người dẫn chuyện"
    if cid == "user":
        return str((pack.get("user") or {}).get("name") or "Người chơi")
    return str((((pack.get("characters") or {}).get(cid) or {}).get("meta") or {}).get("name") or cid)


def clock_to_minutes(clock: dict | None) -> int | None:
    """Convert a calendar or day_counter clock dict into comparable integer minutes."""
    if not isinstance(clock, dict):
        return None
    mode = clock.get("mode", "calendar")
    if mode == "calendar":
        try:
            dt = datetime.datetime(
                int(clock.get("year", 2026)),
                int(clock.get("month", 10)),
                int(clock.get("day", 17)),
                int(clock.get("hour", 14)),
                int(clock.get("minute", 0)),
            )
            return int(dt.timestamp() // 60)
        except (ValueError, TypeError, OverflowError):
            pass
    try:
        day = int(clock.get("day", 1))
        hour = int(clock.get("hour", 0))
        minute = int(clock.get("minute", 0))
        return day * 1440 + hour * 60 + minute
    except (ValueError, TypeError):
        return None


def clock_diff_minutes(earlier: dict | None, later: dict | None) -> int | None:
    """Return signed difference (later - earlier) in minutes, or None if unavailable."""
    m1 = clock_to_minutes(earlier)
    m2 = clock_to_minutes(later)
    if m1 is None or m2 is None:
        return None
    return m2 - m1


def format_clock_hhmm(clock: dict | None) -> str:
    if not isinstance(clock, dict):
        return ""
    try:
        return f"{int(clock.get('hour', 0)):02d}:{int(clock.get('minute', 0)):02d}"
    except (ValueError, TypeError):
        return ""


def format_relative_age(past_clock: dict | None, now_clock: dict | None) -> str:
    """Format human-readable Vietnamese age between two clocks."""
    diff = clock_diff_minutes(past_clock, now_clock)
    if diff is None or diff <= 1:
        return "vừa xong"
    if diff < 60:
        return f"cách đây {diff} phút"
    hours = diff // 60
    if hours < 24:
        rem = diff % 60
        return f"cách đây {hours} giờ" + (f" {rem} phút" if rem >= 10 else "")
    days = hours // 24
    return "hôm trước" if days == 1 else f"cách đây {days} ngày"


def _turn_num(val: Any, fallback: int = 0) -> int:
    if isinstance(val, int) and not isinstance(val, bool):
        return val
    try:
        return int(val)
    except (ValueError, TypeError):
        return fallback


def expire_stale_memory(
    pack: dict,
    state: dict,
    *,
    current_turn: int = 0,
    closed_scene: bool = False,
) -> dict[str, int]:
    """Supersede duplicate/stale claims, expire transient agenda & stale turn-0 init facts."""
    now_clock = state.get("clock") if isinstance(state.get("clock"), dict) else {}
    superseded_claims = 0
    expired_claims = 0
    expired_agenda = 0
    superseded_init_facts = 0

    # 1. Claims lifecycle: keep latest per (subject, predicate), expire stale ephemeral claims
    summarized_upto = max(0, int(state.get("summarized_upto") or 0))
    claims = state.get("claims")
    if isinstance(claims, list):
        latest_idx: dict[tuple, int] = {}
        for idx, cl in enumerate(claims):
            if not isinstance(cl, dict) or cl.get("status") in ("expired", "superseded"):
                continue
            # A private update must not erase another witness's prior belief.
            key = (
                str(cl.get("subject") or "").casefold(),
                str(cl.get("predicate") or "").casefold(),
                cl.get("source_actor"),
                tuple(sorted(set(cl.get("witnesses") or []))),
            )
            if key in latest_idx:
                prev_idx = latest_idx[key]
                claims[prev_idx]["status"] = "superseded"
                superseded_claims += 1
            latest_idx[key] = idx

        for cl in claims:
            if not isinstance(cl, dict) or cl.get("status") in ("expired", "superseded"):
                continue
            if cl.get("permanent") is True:
                continue
            tid = _turn_num(cl.get("turn_id"), 0)
            turn_age = max(0, current_turn - tid) if current_turn > 0 and tid > 0 else 0
            elapsed = clock_diff_minutes(cl.get("clock"), now_clock)
            pv = f"{cl.get('predicate') or ''} {cl.get('value') or ''}"
            is_ephemeral = bool(_EPHEMERAL_CLAIM_RE.search(pv)) or cl.get("permanent") is False
            in_closed_portion = (
                (summarized_upto > 0 and tid > 0 and tid <= summarized_upto)
                or (closed_scene and summarized_upto == 0 and turn_age >= 6)
            )
            if is_ephemeral and (
                in_closed_portion
                or (elapsed is not None and elapsed >= 45)
                or turn_age >= 15
            ):
                cl["status"] = "expired"
                expired_claims += 1

    # 2. Agenda lifecycle: preserve future/scheduled plans, expire completed/stale short-term plans
    agenda = state.get("agenda")
    if isinstance(agenda, list):
        for item in agenda:
            if not isinstance(item, dict) or item.get("status") not in ("planned", "scheduled", "rescheduled"):
                continue
            due_clock = item.get("due_clock")
            if isinstance(due_clock, dict):
                rem = clock_diff_minutes(now_clock, due_clock)
                if rem is not None and rem > 0:
                    continue
            text = str(item.get("text") or "")
            if not due_clock and _FAR_FUTURE_AGENDA_RE.search(text):
                continue
            tid = _turn_num(item.get("turn_id"), 0)
            turn_age = max(0, current_turn - tid) if current_turn > 0 and tid > 0 else 0
            elapsed = clock_diff_minutes(item.get("created_clock"), now_clock)
            in_closed_portion = (
                (summarized_upto > 0 and tid > 0 and tid <= summarized_upto)
                or (closed_scene and summarized_upto == 0 and turn_age >= 6)
            )
            if in_closed_portion or (elapsed is not None and elapsed >= 45) or turn_age >= 15:
                item["status"] = "expired"
                expired_agenda += 1

    # 3. Turn-0 init transient facts (NEVER touch secrets)
    hard_mem = state.get("hard_memory")
    entities = state.get("entities") or {}
    user_loc = (entities.get("user") or {}).get("location_id")
    since_open = clock_diff_minutes(opening_clock(pack), now_clock)
    if isinstance(hard_mem, list):
        for fact in hard_mem:
            if not isinstance(fact, dict) or fact.get("status") != "active":
                continue
            fid = str(fact.get("id") or "")
            ftime = str(fact.get("time") or "").strip().lower()
            is_init = fid.startswith(("init_", "fact_init_")) or ftime in ("trước mở đầu", "lúc mở đầu", "mở đầu")
            if not is_init:
                continue
            txt = str(fact.get("text") or "")
            if not _TRANSIENT_INIT_RE.search(txt):
                continue
            fact_ents = [e for e in (fact.get("entities") or []) if isinstance(e, str) and e != "user"]
            co_located = bool(fact_ents) and all(
                (entities.get(e) or {}).get("location_id") == user_loc for e in fact_ents
            )
            if current_turn >= 10 or (since_open is not None and since_open >= 30) or co_located:
                fact["status"] = "superseded"
                superseded_init_facts += 1

    return {
        "superseded_claims": superseded_claims,
        "expired_claims": expired_claims,
        "expired_agenda": expired_agenda,
        "superseded_init_facts": superseded_init_facts,
    }


def scene_boundary_due(
    pack: dict,
    state: dict,
    history: list[dict],
    *,
    prev_state: dict | None = None,
) -> tuple[bool, str, int]:
    """Return (is_due, reason, suggested_end_index) for V3 scene consolidation."""
    rp_hist = [
        m for m in (history or [])
        if isinstance(m, dict) and m.get("in_context") is not False and m.get("speaker") != "command"
    ]
    total = len(rp_hist)
    upto = max(0, int(state.get("summarized_upto") or 0))
    unsumm = total - upto
    if unsumm <= 0:
        return False, "", upto

    if isinstance(prev_state, dict):
        old_loc = ((prev_state.get("entities") or {}).get("user") or {}).get("location_id")
        new_loc = ((state.get("entities") or {}).get("user") or {}).get("location_id")
        if old_loc and new_loc and old_loc != new_loc and unsumm >= 4:
            return True, "location_change", max(upto, total - 2)
        diff = clock_diff_minutes(prev_state.get("clock"), state.get("clock"))
        old_day = (prev_state.get("clock") or {}).get("day")
        new_day = (state.get("clock") or {}).get("day")
        if ((diff is not None and diff >= 30) or (old_day != new_day)) and unsumm >= 4:
            return True, "time_jump", max(upto, total - 2)

    if unsumm >= UNSUMMARIZED_MAX:
        return True, "turn_window", max(upto, total - 6)
    return False, "", upto


def turn_clock(msg: dict, fallback_clock: dict | None) -> dict | None:
    for ev in (msg.get("events") or []):
        if isinstance(ev, dict) and isinstance(ev.get("clock"), dict):
            return copy.deepcopy(ev["clock"])
    vm_clock = ((msg.get("v3_meta") or {}).get("clock_after")) if isinstance(msg.get("v3_meta"), dict) else None
    if isinstance(vm_clock, dict):
        return copy.deepcopy(vm_clock)
    return copy.deepcopy(fallback_clock) if isinstance(fallback_clock, dict) else None


def _turn_location(msg: dict, fallback_loc: str | None) -> str | None:
    for ev in (msg.get("events") or []):
        if isinstance(ev, dict) and ev.get("location_id"):
            return str(ev["location_id"])
    frame = ((msg.get("v3_meta") or {}).get("active_frame")) if isinstance(msg.get("v3_meta"), dict) else None
    if isinstance(frame, dict) and frame.get("location_id"):
        return str(frame["location_id"])
    return fallback_loc


def opening_clock(pack: dict) -> dict | None:
    """The clock the story opened at."""
    clock = pack.get("clock") if isinstance(pack.get("clock"), dict) else None
    if clock and isinstance(clock.get("start"), dict):
        return {"mode": clock.get("mode", "calendar"), **clock["start"]}
    return clock


def since_opening(pack: dict, state: dict, cid: str) -> str:
    """How long ago the story opened, once it has moved on from there for ``cid``; else "".

    A world describes its opening as if it were now ("đang đứng ở hành lang", "vừa xong đồ án"). Half an
    hour or a change of place later that is the past, and a writer told it as present acts it out again.
    """
    now = state.get("clock")
    passed = clock_diff_minutes(opening_clock(pack), now)
    cast = next((c for c in pack.get("cast") or [] if isinstance(c, dict) and c.get("char_id") == cid), {})
    opening = pack.get("opening") if isinstance(pack.get("opening"), dict) else {}
    began = cast.get("start_location") or opening.get("user_start_location")
    here = ((state.get("entities") or {}).get(cid) or {}).get("location_id")
    if (passed or 0) < MOVED_ON_MINUTES and (not began or not here or began == here):
        return ""
    return format_relative_age(opening_clock(pack), now) if passed else "trước đó"


def _clean_snippet(txt: str, max_len: int = 100) -> str:
    s = " ".join(str(txt or "").replace("*", "").split())
    if len(s) <= max_len:
        return s
    return s[: max_len - 1].rstrip() + "…"


def capsule_line(cap: dict, limit: int | None = None) -> str:
    """A capsule as one line: when and where, then what happened."""
    span = "–".join(x for x in dict.fromkeys((cap.get("time_start"), cap.get("time_end"))) if x)
    head = " · ".join(x for x in (span, cap.get("location_name")) if x)
    text = str(cap.get("summary") or "").strip()
    return (f"[{head}] " if head else "") + (clip_sentences(text, limit) if limit else text)


def old_story(state: dict, before: Any, *, budget: int, viewer: str | None = None) -> tuple[list[str], list[str]]:
    """What came before turn ``before``, oldest first: ``(arc pieces, scene summaries)`` as lines.

    ``viewer``: only what they witnessed (for a state that is not scoped yet, like Logic's);
    ``None``: the state is already scoped to the reader. Over ``budget`` characters the middle fades,
    never the beginning of the story or its newest scenes."""
    def seen(item: dict) -> bool:
        w = item.get("witnesses") or []
        return viewer is None or "all" in w or viewer in w

    def told(item: dict) -> bool:
        return not (isinstance(item.get("start_turn"), int) and isinstance(before, int)) or item["start_turn"] < before

    order = lambda x: x.get("start_turn") if isinstance(x.get("start_turn"), int) else 0  # noqa: E731
    arcs = [p for a in state.get("arc_summaries") or [] if isinstance(a, dict) and seen(a) for p in arc_pieces(a)]
    caps = [c for c in state.get("scene_capsules") or []
            if isinstance(c, dict) and seen(c) and str(c.get("summary") or "").strip()]
    rows = [(0, p["text"].strip()) for p in sorted(filter(told, arcs), key=order)]
    rows += [(1, capsule_line(c)) for c in sorted(filter(told, caps), key=order)]
    while len(rows) > ARC_OPENING_PIECES + 1 and sum(len(text) for _, text in rows) > budget:
        del rows[ARC_OPENING_PIECES]
    return [t for k, t in rows if k == 0], [t for k, t in rows if k == 1]


def arc_pieces(arc: dict) -> list[dict]:
    """The scenes inside an arc, oldest first. An arc saved before they were kept apart is one piece."""
    if arc.get("pieces"):
        return [p for p in arc["pieces"] if isinstance(p, dict) and p.get("text")]
    text = str(arc.get("summary") or "").strip()
    return [{"start_turn": arc.get("start_turn"), "end_turn": arc.get("end_turn"), "text": text}] if text else []


def _fold_capsule_into_arc(pack: dict, state: dict, old_cap: dict) -> None:
    arcs = state.setdefault("arc_summaries", [])
    key_w = sorted(set(old_cap.get("witnesses") or ["user"]))
    arc = next((a for a in arcs if isinstance(a, dict) and sorted(set(a.get("witnesses") or [])) == key_w), None)
    if arc is None:
        arc = {"arc_id": f"arc_{len(arcs) + 1}", "witnesses": key_w, "start_turn": old_cap.get("start_turn")}
        arcs.append(arc)
    pieces = [*arc_pieces(arc), {
        "start_turn": old_cap.get("start_turn"), "end_turn": old_cap.get("end_turn"),
        "text": capsule_line(old_cap, ARC_PIECE_CHARS),
    }]
    while len(pieces) > ARC_OPENING_PIECES + 1 and sum(len(p["text"]) for p in pieces) > ARC_CHARS:
        del pieces[ARC_OPENING_PIECES]
    arc.update(pieces=pieces, end_turn=old_cap.get("end_turn"), summary="; ".join(p["text"] for p in pieces))


def consolidate_scene_deterministic(
    pack: dict,
    state: dict,
    history: list[dict],
    *,
    end_index: int | None = None,
    reason: str = "auto",
) -> dict[str, Any]:
    """Deterministically group unsummarized turns into witness-isolated Scene Capsules."""
    rp_hist = [
        m for m in (history or [])
        if isinstance(m, dict) and m.get("in_context") is not False and m.get("speaker") != "command"
    ]
    upto = max(0, int(state.get("summarized_upto") or 0))
    end = len(rp_hist) if end_index is None else max(0, min(len(rp_hist), int(end_index)))
    state.setdefault("scene_capsules", [])
    state.setdefault("arc_summaries", [])

    if end <= upto:
        lc = expire_stale_memory(pack, state, current_turn=len(rp_hist), closed_scene=(reason == "manual_close_scene"))
        return {"added_capsules": [], "summarized_upto": upto, "reason": reason, "lifecycle": lc}

    locations = state.get("locations") or pack.get("locations") or {}
    fallback_loc = ((state.get("entities") or {}).get("user") or {}).get("location_id")
    fallback_clock = state.get("clock")

    segments: list[list[tuple[int, dict]]] = []
    open_seg: dict[tuple[str, ...], list[tuple[int, dict]]] = {}

    def scene_rows():
        # A bubble may contain both speech and a DM. Never summarize its union of witnesses.
        for idx in range(upto, end):
            msg = rp_hist[idx]
            if not msg.get("events"):
                if msg.get("delivery_state") != "inner_thought":
                    yield idx, msg
                continue
            for ev in msg["events"]:
                if (
                    not isinstance(ev, dict)
                    or not ev.get("witnesses")
                    or not ev.get("text")
                    or ev.get("kind") == "thought"
                    or ev.get("delivery_state") == "inner_thought"
                ):
                    continue
                yield idx, {
                    "speaker": ev.get("actor_id") or msg.get("speaker"),
                    "turn_id": msg.get("turn_id"),
                    "content": ev["text"],
                    "events": [ev],
                    "witnesses": ev["witnesses"],
                    "delivery_state": ev.get("delivery_state"),
                }

    for idx, msg in scene_rows():
        w_raw = msg.get("witnesses")
        if isinstance(w_raw, list) and w_raw:
            w_list = [w for w in w_raw if isinstance(w, str) and w]
        else:
            sp = msg.get("speaker")
            w_list = list(dict.fromkeys(["user"] + ([sp] if isinstance(sp, str) and sp not in ("user", "nguoi_dan_truyen") else [])))
        # One conversation: a place, or a chat thread (its people are in different places), and who is in on it.
        w_key = (
            delivery_label(msg.get("delivery_state")),
            "" if _is_remote(msg) else str(_turn_location(msg, fallback_loc)),
            *sorted(set(w_list or ["user"])),
        )
        if len(open_seg.get(w_key) or ()) in (0, SCENE_MESSAGES):
            open_seg[w_key] = []
            segments.append(open_seg[w_key])
        open_seg[w_key].append((idx, {**msg, "witnesses": w_list}))

    new_capsules: list[dict] = []
    for seg in segments:
        witnesses = sorted(set(
            w
            for _, m in seg
            for w in (m.get("witnesses") if isinstance(m.get("witnesses"), list) and m.get("witnesses") else ["user"])
            if isinstance(w, str) and w
        )) or ["user"]
        first_idx, first_m = seg[0]
        last_idx, last_m = seg[-1]
        t_start = _turn_num(first_m.get("turn_id"), first_idx + 1)
        t_end = _turn_num(last_m.get("turn_id"), last_idx + 1)
        c_start = turn_clock(first_m, fallback_clock)
        c_end = turn_clock(last_m, fallback_clock)
        remote = _is_remote(first_m)
        loc_id = None if remote else _turn_location(last_m, fallback_loc) or _turn_location(first_m, fallback_loc)
        loc_name = "" if remote else str((locations.get(loc_id) or {}).get("name") or loc_id or "không rõ")

        beats: list[str] = []
        for _, m in seg:
            content = str(m.get("content") or "").strip()
            if not content:
                continue
            sp_name = _char_name(pack, m.get("speaker"))
            beats.append(f"{sp_name}: {_clean_snippet(content, 85)}")

        if len(beats) <= 3:
            key_beats = list(beats)
        else:
            key_beats = [beats[0], beats[len(beats) // 2], beats[-1]]
        medium = delivery_label(first_m.get("delivery_state"))
        summary = " | ".join(key_beats)
        if medium:
            summary = f"[{medium}] {summary}"
        if len(summary) > 260:
            summary = summary[:257].rstrip() + "…"

        capsule = {
            "scene_id": f"sc_{t_start}_{t_end}_{len(state['scene_capsules']) + len(new_capsules) + 1}",
            "delivery_state": first_m.get("delivery_state"),
            "start_turn": t_start,
            "end_turn": t_end,
            "time_start": format_clock_hhmm(c_start),
            "time_end": format_clock_hhmm(c_end),
            "location_id": loc_id,
            "location_name": loc_name,
            "witnesses": witnesses,
            "summary": summary or f"Diễn biến ở lượt #{t_start}–#{t_end}.",
            "key_beats": key_beats,
            "closed_at_clock": copy.deepcopy(c_end or state.get("clock") or {}),
        }
        state["scene_capsules"].append(capsule)
        new_capsules.append(capsule)

    if len(state["scene_capsules"]) > MAX_SCENE_CAPSULES:
        while len(state["scene_capsules"]) > KEEP_SCENE_CAPSULES:
            _fold_capsule_into_arc(pack, state, state["scene_capsules"].pop(0))

    state["summarized_upto"] = end
    lc = expire_stale_memory(pack, state, current_turn=len(rp_hist), closed_scene=True)
    return {
        "added_capsules": new_capsules,
        "summarized_upto": end,
        "reason": reason,
        "lifecycle": lc,
        "_segments": segments,
    }


def consolidate_scene_with_llm(
    pack: dict,
    state: dict,
    history: list[dict],
    *,
    extract_fn: Callable[[str, str], tuple[dict, float]] | None = None,
    end_index: int | None = None,
    reason: str = "auto",
) -> dict[str, Any]:
    """Consolidate unsummarized turns with optional LLM summary polish per witness segment."""
    res = consolidate_scene_deterministic(pack, state, history, end_index=end_index, reason=reason)
    added = res.get("added_capsules") or []
    segments = res.pop("_segments", [])
    total_cost = 0.0

    if extract_fn is not None and added and len(added) == len(segments):
        sys_p = (
            "Tóm tắt một cảnh nhập vai để nhân vật còn nhớ về sau. Viết 1–3 câu quá khứ, khách quan, tối đa "
            f"{SUMMARY_CHARS} ký tự: ai làm gì, nói gì đáng nhớ (lời hứa, lời nói dối, quyết định, điều mới biết, "
            "thay đổi trong quan hệ), cảnh dừng ở đâu. Gọi mọi người bằng tên, không dùng 'tôi'. Kèm tối đa 3 gạch "
            "đầu dòng ngắn gọn. CHỈ dùng dữ kiện trong các lượt được cung cấp, không thêm chi tiết từ bên ngoài. "
            'Trả đúng JSON 1 dòng: {"summary":"...","key_beats":["..."]}.'
        )
        player = _char_name(pack, "user")
        for cap, seg in zip(added, segments):
            # A short single message is its own summary.
            if len(seg) < 2 and len(str(seg[0][1].get("content") or "")) <= ARC_PIECE_CHARS:
                continue
            lines = []
            for idx, m in seg:
                tid = _turn_num(m.get("turn_id"), idx + 1)
                who = _char_name(pack, m.get("speaker"))
                lines.append(f"#{tid} {who}: {clip_sentences(m.get('content'), 600)}")
            where = delivery_label(cap.get("delivery_state")) or cap["location_name"]
            user_p = (
                f"[ĐỊA ĐIỂM: {where} | {cap['time_start']}–{cap['time_end']}]\n"
                f"('tôi' trong lượt của {player} là {player})\n" + "\n".join(lines)
            )
            try:
                obj, cost = extract_fn(sys_p, user_p)
                total_cost += float(cost or 0.0)
                if isinstance(obj, dict):
                    s = str(obj.get("summary") or "").strip()
                    if s:
                        medium = delivery_label(cap.get("delivery_state"))
                        cap["summary"] = clip_sentences(f"[{medium}] {s}" if medium else s, SUMMARY_CHARS)
                    kb = obj.get("key_beats")
                    if isinstance(kb, list):
                        cleaned_kb = [str(x).strip()[:120] for x in kb if str(x).strip()][:3]
                        if cleaned_kb:
                            cap["key_beats"] = cleaned_kb
            except Exception:
                continue

    res["cost"] = round(total_cost, 7)
    return res
