"""Off-screen life: every hour of story time, everyone away from the player gets on with their day.

Without it a character the player left stands where the story last put her (Mai frozen on the rocks
after seeing the player with Thư) until the director touches her again. Once per ``PULSE_MIN`` of
story time ONE Logic-model call (in the background, after a reply) answers for every absent
character: what she is doing now, whether it carries on what she was doing, and where she is.
The engine applies it at the next turn: activity in ``state["offscreen"]["doing"]``, moves through
the location tracker. Nobody walks into the player's scene this way (arrivals stay the director's).
"""

from __future__ import annotations

import copy
import json
import re
from typing import Any, Callable

from rplab.domains import living_world, location_tracker, presence, time_engine
from rplab.epistemic import projection
from rplab.world import laws

PULSE_MIN = 60
DOING_MAX = 160
RECENT = 2
_MAX_OFFSCREEN_MEMORIES = 20

SYSTEM_PROMPT = (
    "Bạn mô phỏng đời sống NGOÀI MÀN HÌNH của một thế giới nhập vai: những nhân vật không ở cạnh người chơi vẫn sống tiếp.\n"
    "Payload: clock (bây giờ), elapsed_min (thời gian đã trôi kể từ lần trước), player_location, "
    "allow_entry_actors (nếu có: danh sách DUY NHẤT các nhân vật có lý do hợp lệ được phép đi tới player_location ở nhịp này, tối đa 1 người), "
    "locations [{id,name}], world_order (nếu có: luật thế giới, luật đang hiệu lực, vi phạm đang mở), "
    "characters [{id, name, one_liner, goal?, roles?, mood, location_id, doing_before, bonds {tên: quan hệ}, recent: điều họ vừa chứng kiến}].\n"
    "Với MỖI nhân vật trong characters, cho biết lúc này họ đang làm gì, theo tính cách, mục tiêu riêng (goal), vai vế, luật thế giới, giờ giấc, tâm trạng và chuyện họ vừa chứng kiến "
    "(vừa thấy chuyện gây sốc thì có hệ quả: kể với bạn thân, bỏ đi chỗ khác, ngồi một mình...; nếu có nơi bị khóa/cấm theo luật thì không tự đi vào). "
    "KHÔNG cho nhân vật đi tới player_location trừ khi id nằm trong allow_entry_actors (và tối đa 1 người). "
    "continues=true nếu vẫn đang tiếp tục việc doing_before; false nếu đổi việc. Có thể đổi chỗ: location_id là một id trong locations "
    "(giữ nguyên nếu không đi đâu). Hai người có thể làm chung một việc ở cùng chỗ.\n"
    "doing: 1 câu ngắn (tối đa 20 từ), ngôi thứ ba, thì hiện tại, tả việc đang làm (không tả suy nghĩ dài, không thoại).\n"
    "Nếu có 2+ nhân vật vắng mặt làm chung việc hoặc tương tác đáng nhớ ở cùng nơi ngoài màn hình, có thể thêm mảng tùy chọn "
    "together: [{\"actors\":[\"id1\",\"id2\"],\"location_id\":\"...\",\"event\":\"1 câu ngắn sự việc\",\"bond_dir\":\"up\"|\"down\"|\"none\"}].\n"
    'Trả về JSON: {"updates":[{"id":"...","doing":"...","continues":true,"location_id":"..."}],"together":[]}'
)


def _minutes(clock: dict | None) -> int | None:
    from rplab.domains.living_world import clock_minutes

    return clock_minutes(clock)


def _name(pack: dict, cid: str) -> str:
    if cid == "user":
        return str((pack.get("user") or {}).get("name") or "Người chơi")
    return str((((pack.get("characters") or {}).get(cid) or {}).get("meta") or {}).get("name") or cid)


def absent(pack: dict, state: dict) -> list[str]:
    """Characters not with the player, not departed, and not on the road (the travel engine has those)."""
    here = set(presence.co_located_npcs(pack, state))
    ents = state.get("entities") or {}
    return [
        cid for cid in (pack.get("characters") or {})
        if cid not in here
        and (ents.get(cid) or {}).get("status") != "departed"
        and (ents.get(cid) or {}).get("presence_mode") != "departed"
        and not (ents.get(cid) or {}).get("transit")
        and (ents.get(cid) or {}).get("location_id")
    ]


def entry_candidates(pack: dict, state: dict) -> list[str]:
    """Absent NPCs with an engine-verified reason to enter the player's current location."""
    ents = state.get("entities") or {}
    user_loc = (ents.get("user") or {}).get("location_id")
    if not user_loc:
        return []
    away = absent(pack, state)
    if not away:
        return []
    here = presence.co_located_npcs(pack, state, user_loc)
    edges = ((state.get("relationships") or {}).get("edges") or {})
    cast_map = {c.get("char_id"): c for c in (pack.get("cast") or []) if isinstance(c, dict)}
    now_min = _minutes(state.get("clock"))
    day = now_min // 1440 if now_min is not None else None

    reasons: set[str] = set()
    # 1. Open violation at user_loc where an absent NPC is an enforcer
    for v in laws.open_violations(state):
        if v.get("location_id") == user_loc:
            for enf in laws.enforcer_ids(pack, state, {"enforcers": v.get("enforcers") or []}):
                if enf in away:
                    reasons.add(enf)

    # 2. Scheduled destination or agenda appointment at user_loc
    for t in ((state.get("living_world") or {}).get("queue") or []):
        if isinstance(t, dict) and t.get("destination_id") == user_loc and t.get("actor_id") in away:
            reasons.add(t["actor_id"])
    for item in state.get("agenda") or []:
        if isinstance(item, dict) and item.get("status") in ("planned", "scheduled", "rescheduled") and item.get("place_id") == user_loc:
            for cid in item.get("with_actors") or []:
                if cid in away:
                    reasons.add(cid)
    if day is not None and now_min is not None:
        for cid in away:
            sched = (cast_map.get(cid) or {}).get("schedule_hint") or {}
            if isinstance(sched, dict):
                for hour, slot in living_world._SLOTS:
                    if sched.get(slot) == user_loc and 0 <= (day * 1440 + hour * 60) - now_min <= 45:
                        reasons.add(cid)

    # 3. Close bond with someone anomalous at user_loc
    anomalous_here = [
        h for h in here
        if ((ents.get(h) or {}).get("mood") not in (None, "", "normal"))
        or int((ents.get(h) or {}).get("silence_turns") or 0) >= 4
    ]
    for cid in away:
        for tgt in anomalous_here:
            if int(((edges.get(cid) or {}).get(tgt) or {}).get("level", 50)) >= 75:
                reasons.add(cid)

    return [
        cid for cid in away
        if cid in reasons and not laws.check_location_access(pack, state, cid, user_loc)["blocked_by"]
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
    cast_map = {c.get("char_id"): c for c in (pack.get("cast") or []) if isinstance(c, dict)}
    chars = []
    for cid in absent(pack, state):
        card = (pack.get("characters") or {}).get(cid) or {}
        goal = str((cast_map.get(cid) or {}).get("goal") or "").strip()[:120]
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
        roles = laws.actor_roles(pack, state, cid)
        chars.append({
            "id": cid,
            "name": _name(pack, cid),
            "one_liner": str(((card.get("core") or {}).get("one_liner")) or "")[:160],
            **({"goal": goal} if goal else {}),
            **({"roles": roles} if roles else {}),
            "mood": (ents.get(cid) or {}).get("mood") or "normal",
            "location_id": (ents.get(cid) or {}).get("location_id"),
            "doing_before": ((off.get("doing") or {}).get(cid) or {}).get("text") or "",
            "bonds": dict(list(bonds.items())[:6]),
            "recent": recent,
        })
    user_loc = (ents.get("user") or {}).get("location_id")
    world_order = laws.summary_for_logic(pack, state)
    allow_entry = entry_candidates(pack, state)
    payload = {
        "clock": time_engine.format_clock_rich(state.get("clock")),
        "elapsed_min": (now - last) if (now is not None and last is not None) else None,
        "player_location": {"id": user_loc, "name": str((locs.get(user_loc) or {}).get("name") or user_loc or "")},
        **({"allow_entry_actors": allow_entry} if allow_entry else {}),
        "locations": [{"id": lid, "name": str((node or {}).get("name") or lid)} for lid, node in locs.items()],
        **({"world_order": world_order} if world_order else {}),
        "characters": chars,
    }
    return SYSTEM_PROMPT, json.dumps(payload, ensure_ascii=False)


def run(pack: dict, state: dict, history: list[dict], extract_fn: Callable[[str, str], tuple[Any, float]]) -> dict:
    """The one call. Returns ``{"updates", "together", "clock", "cost"}`` for ``apply`` (no state is touched here)."""
    system, user = build_request(pack, state, history)
    raw, cost = extract_fn(system, user)
    updates = raw.get("updates") if isinstance(raw, dict) else None
    together = raw.get("together") if isinstance(raw, dict) else None
    return {
        "updates": updates if isinstance(updates, list) else [],
        "together": together if isinstance(together, list) else [],
        "clock": state.get("clock"),
        "cost": cost,
    }


def _apply_together(pack: dict, state: dict, items: list[Any], away: set[str], user_loc: str | None) -> None:
    if not items:
        return
    locs = state.get("locations") or pack.get("locations") or {}
    edges = ((state.setdefault("relationships", {})).setdefault("edges", {}))
    off = state.setdefault("offscreen", {})
    mems = off.setdefault("memories", [])
    hm = state.setdefault("hard_memory", [])
    clk = copy.deepcopy(state.get("clock") or {})

    for item in items[:3]:
        if not isinstance(item, dict):
            continue
        actors = [a for a in dict.fromkeys(item.get("actors") or []) if isinstance(a, str) and a in away]
        loc_id = item.get("location_id")
        ev_text = " ".join(str(item.get("event") or "").split())[:180]
        if len(actors) < 2 or not ev_text or not isinstance(loc_id, str) or loc_id not in locs or loc_id == user_loc:
            continue
        bdir = str(item.get("bond_dir") or "none").lower()
        if bdir in ("up", "down"):
            for a in actors:
                for b in actors:
                    if a == b:
                        continue
                    edge = (edges.get(a) or {}).get(b)
                    if not isinstance(edge, dict):
                        continue
                    if bdir == "up":
                        edge["level"] = max(0, min(100, int(edge.get("level", 50)) + 3))
                    else:
                        edge["friction"] = max(0, min(100, int(edge.get("friction", 0)) + 4))
                        edge["level"] = max(0, min(100, int(edge.get("level", 50)) - 2))
        nums = [
            int(m.group(1))
            for x in mems if isinstance(x, dict) and (m := re.fullmatch(r"off_(\d+)", str(x.get("id") or "")))
        ]
        mid = f"off_{max(nums, default=0) + 1}"
        mems.append({
            "id": mid,
            "actors": actors,
            "location_id": loc_id,
            "text": ev_text,
            "witnesses": list(actors),
            "clock": clk,
        })
        if len(mems) > _MAX_OFFSCREEN_MEMORIES:
            del mems[:-_MAX_OFFSCREEN_MEMORIES]
        hm.append({
            "id": f"fact_{mid}",
            "time": time_engine.format_clock_short(clk) or "ngoài màn hình",
            "text": ev_text,
            "entities": list(actors),
            "known_by": list(actors),
            "keywords": [],
            "status": "active",
            "source": "offscreen",
            "clock": clk,
        })


def apply(pack: dict, state: dict, result: dict) -> list[dict]:
    """Apply a pulse to the current state. Someone who has since come to the player is left alone."""
    ents = state.get("entities") or {}
    locs = state.get("locations") or pack.get("locations") or {}
    user_loc = (ents.get("user") or {}).get("location_id")
    away = set(absent(pack, state))
    allowed_entry = set(entry_candidates(pack, state))
    entered_player_scene = False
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
        entering_user = (to == user_loc and to != here)
        if entering_user:
            if cid not in allowed_entry or entered_player_scene:
                continue  # only 1 engine-verified entry per pulse
            entered_player_scene = True
        moved = to in locs and to != here and (not entering_user or cid in allowed_entry)
        if moved:
            res_law = laws.check_location_access(pack, state, cid, to)
            if res_law["blocked_by"]:
                moved = False
            else:
                for rule in res_law["violations"]:
                    w_here = presence.present_entities_at(pack, state, to)
                    laws.record_violation(
                        state,
                        actor_id=cid,
                        rule=rule,
                        kind=rule["kind"],
                        location_id=to,
                        clock=state.get("clock"),
                        witnesses=[cid, *w_here],
                        detail=f"offscreen đi tới {to}",
                    )
        doing[cid] = {"text": text, "location_id": to if moved else here, "clock": result.get("clock"),
                      "continues": bool(u.get("continues"))}
        if moved:
            moves.append({"actor_id": cid, "to_location_id": to, "transition": "arrive_known",
                          "reason": "", "source": "offscreen"})
        applied.append({"id": cid, "doing": text, "moved_to": to if moved else None})
    if moves:
        location_tracker.apply_tracked_movements(pack, state, moves, clock=state.get("clock"))
    _apply_together(pack, state, result.get("together") or [], away, user_loc)
    off["last_clock"] = result.get("clock") or state.get("clock")
    return applied


def doing_of(state: dict, cid: str) -> str:
    return (((state.get("offscreen") or {}).get("doing") or {}).get(cid) or {}).get("text") or ""
