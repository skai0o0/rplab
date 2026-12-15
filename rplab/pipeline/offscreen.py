"""Off-screen life: every hour of story time, everyone away from the player gets on with their day.

Without it a character the player left stands where the story last put her (Mai frozen on the rocks
after seeing the player with Thư) until the director touches her again. Once per ``PULSE_MIN`` of
story time ONE Logic-model call (in the background, after a reply) answers for every absent
character: what she is doing now, whether it carries on what she was doing, and where she is.
The engine applies it at the next turn: activity in ``state["offscreen"]["doing"]``, moves through
the location tracker. Nobody walks into the player's scene this way (arrivals stay the director's).
"""

from __future__ import annotations

import json
from typing import Any, Callable

from rplab.domains import location_tracker, presence, time_engine
from rplab.epistemic import projection

PULSE_MIN = 60
DOING_MAX = 160
RECENT = 2

SYSTEM_PROMPT = (
    "Bạn mô phỏng đời sống NGOÀI MÀN HÌNH của một thế giới nhập vai: những nhân vật không ở cạnh người chơi vẫn sống tiếp.\n"
    "Payload: clock (bây giờ), elapsed_min (thời gian đã trôi kể từ lần trước), player_location (KHÔNG được cho ai tới đây), "
    "locations [{id,name}], characters [{id, name, one_liner, mood, location_id, doing_before, bonds {tên: quan hệ}, recent: điều họ vừa chứng kiến}].\n"
    "Với MỖI nhân vật trong characters, cho biết lúc này họ đang làm gì, theo tính cách, giờ giấc, tâm trạng và chuyện họ vừa chứng kiến "
    "(vừa thấy chuyện gây sốc thì có hệ quả: kể với bạn thân, bỏ đi chỗ khác, ngồi một mình...). "
    "continues=true nếu vẫn đang tiếp tục việc doing_before; false nếu đổi việc. Có thể đổi chỗ: location_id là một id trong locations "
    "(giữ nguyên nếu không đi đâu). Hai người có thể làm chung một việc ở cùng chỗ.\n"
    "doing: 1 câu ngắn (tối đa 20 từ), ngôi thứ ba, thì hiện tại, tả việc đang làm (không tả suy nghĩ dài, không thoại).\n"
    'Trả về JSON: {"updates":[{"id":"...","doing":"...","continues":true,"location_id":"..."}]}'
)


def _minutes(clock: dict | None) -> int | None:
    from rplab.domains.living_world import _clock_minutes

    return _clock_minutes(clock)


def _name(pack: dict, cid: str) -> str:
    if cid == "user":
        return str((pack.get("user") or {}).get("name") or "Người chơi")
    return str((((pack.get("characters") or {}).get(cid) or {}).get("meta") or {}).get("name") or cid)


def absent(pack: dict, state: dict) -> list[str]:
    """Characters not with the player and not on the road (the travel engine has those)."""
    here = set(presence.co_located_npcs(pack, state))
    ents = state.get("entities") or {}
    return [
        cid for cid in (pack.get("characters") or {})
        if cid not in here and not (ents.get(cid) or {}).get("transit")
        and (ents.get(cid) or {}).get("location_id")
    ]


def due(pack: dict, state: dict) -> bool:
    """An hour of story time since the last pulse (a world that never had one is due at once)."""
    if not absent(pack, state):
        return False
    now = _minutes(state.get("clock"))
    last = _minutes(((state.get("offscreen") or {}).get("last_clock")))
    if now is None:
        return False
    return last is None or now - last >= PULSE_MIN


def build_request(pack: dict, state: dict, history: list[dict]) -> tuple[str, str]:
    ents = state.get("entities") or {}
    locs = state.get("locations") or pack.get("locations") or {}
    edges = ((state.get("relationships") or {}).get("edges") or {})
    off = state.get("offscreen") or {}
    now = _minutes(state.get("clock"))
    last = _minutes(off.get("last_clock"))
    chars = []
    for cid in absent(pack, state):
        card = (pack.get("characters") or {}).get(cid) or {}
        recent = [
            " ".join(str(m.get("content") or "").split())[:240]
            for m in projection.project_history(list(history or [])[-12:], [cid], perspective="witness")
            if m.get("content")
        ][-RECENT:]
        bonds = {
            _name(pack, other): str(e.get("tag") or "")[:80]
            for other, e in (edges.get(cid) or {}).items()
            if isinstance(e, dict) and e.get("tag") and (other == "user" or other in (pack.get("characters") or {}))
        }
        chars.append({
            "id": cid,
            "name": _name(pack, cid),
            "one_liner": str(((card.get("core") or {}).get("one_liner")) or "")[:160],
            "mood": (ents.get(cid) or {}).get("mood") or "normal",
            "location_id": (ents.get(cid) or {}).get("location_id"),
            "doing_before": ((off.get("doing") or {}).get(cid) or {}).get("text") or "",
            "bonds": dict(list(bonds.items())[:6]),
            "recent": recent,
        })
    user_loc = (ents.get("user") or {}).get("location_id")
    payload = {
        "clock": time_engine.format_clock_rich(state.get("clock")),
        "elapsed_min": (now - last) if (now is not None and last is not None) else None,
        "player_location": {"id": user_loc, "name": str((locs.get(user_loc) or {}).get("name") or user_loc or "")},
        "locations": [{"id": lid, "name": str((node or {}).get("name") or lid)} for lid, node in locs.items()],
        "characters": chars,
    }
    return SYSTEM_PROMPT, json.dumps(payload, ensure_ascii=False)


def run(pack: dict, state: dict, history: list[dict], extract_fn: Callable[[str, str], tuple[Any, float]]) -> dict:
    """The one call. Returns ``{"updates", "clock", "cost"}`` for ``apply`` (no state is touched here)."""
    system, user = build_request(pack, state, history)
    raw, cost = extract_fn(system, user)
    updates = raw.get("updates") if isinstance(raw, dict) else None
    return {"updates": updates if isinstance(updates, list) else [], "clock": state.get("clock"), "cost": cost}


def apply(pack: dict, state: dict, result: dict) -> list[dict]:
    """Apply a pulse to the current state. Someone who has since come to the player is left alone."""
    ents = state.get("entities") or {}
    locs = state.get("locations") or pack.get("locations") or {}
    user_loc = (ents.get("user") or {}).get("location_id")
    away = set(absent(pack, state))
    off = state.setdefault("offscreen", {})
    doing = off.setdefault("doing", {})
    for cid in list(doing):
        if cid not in away:
            doing.pop(cid)  # with the player now: what she does is in the chat
    applied, moves = [], []
    for u in result.get("updates") or []:
        cid = u.get("id") if isinstance(u, dict) else None
        text = " ".join(str((u or {}).get("doing") or "").split())[:DOING_MAX] if cid else ""
        if cid not in away or not text:
            continue
        to = u.get("location_id")
        here = (ents.get(cid) or {}).get("location_id")
        if to == user_loc and to != here:
            continue  # walking into the player's scene is the director's call; the text would be wrong
        moved = to in locs and to != here and to != user_loc
        doing[cid] = {"text": text, "location_id": to if moved else here, "clock": result.get("clock"),
                      "continues": bool(u.get("continues"))}
        if moved:
            moves.append({"actor_id": cid, "to_location_id": to, "transition": "arrive_known",
                          "reason": "", "source": "offscreen"})
        applied.append({"id": cid, "doing": text, "moved_to": to if moved else None})
    if moves:
        location_tracker.apply_tracked_movements(pack, state, moves, clock=state.get("clock"))
    off["last_clock"] = result.get("clock") or state.get("clock")
    return applied


def doing_of(state: dict, cid: str) -> str:
    return (((state.get("offscreen") or {}).get("doing") or {}).get(cid) or {}).get("text") or ""
