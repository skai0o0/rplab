"""Manual location repair: a cheap LLM reads the recent chat and says where everyone is now.

This is the player's "fix the map" button, not part of a turn. It only corrects ``location_id``:
no travel time, no movement events, nobody witnesses anything.
"""
from __future__ import annotations

import copy
import re

from rplab.domains import location_tracker, presence

MODEL = "deepseek/deepseek-v4.1-flash-1017"
HISTORY_MESSAGES = 16
MESSAGE_CHARS = 700

SYSTEM = (
    "Bạn là bộ theo dõi vị trí cho một truyện nhập vai. Đọc danh sách địa điểm, vị trí đang ghi cho từng người "
    "và đoạn chat gần nhất, rồi cho biết lúc kết thúc đoạn chat mỗi người đang thật sự ở đâu.\n"
    "- Chỉ dùng id có trong danh sách địa điểm và danh sách người.\n"
    "- Chỉ liệt kê người có vị trí đang ghi SAI so với đoạn chat. Ai đúng rồi hoặc không chắc thì bỏ qua.\n"
    "- Chọn địa điểm cụ thể nhất mà đoạn chat cho thấy (phòng thay vì cả toà nhà).\n"
    "- Người đang trên đường đi thì chọn nơi họ đã tới gần nhất; chưa tới đâu thì bỏ qua.\n"
    '- Trả về: {"moves":[{"id":"<id người>","location":"<id địa điểm>","evidence":"<trích ngắn từ chat>"}]}'
)


def _name(pack: dict, cid: str) -> str:
    return location_tracker._char_name(pack, cid)


def build_prompt(pack: dict, state: dict, history: list[dict]) -> str:
    locations = state.get("locations") or {}
    entities = state.get("entities") or {}
    loc_lines = [
        f"- {lid}: {' > '.join(presence._breadcrumb(locations, lid))}"
        for lid in locations
    ]
    who_lines = []
    for cid, ent in entities.items():
        if cid != "user" and cid not in (pack.get("characters") or {}):
            continue
        lid = ent.get("location_id")
        where = " > ".join(presence._breadcrumb(locations, lid)) if lid else "chưa rõ"
        moving = ent.get("transit") or {}
        if ent.get("presence_mode") == "in_transit" and moving.get("to"):
            where += f" (đang đi tới {moving['to']})"
        who_lines.append(f"- {cid} = {_name(pack, cid)}{' (người chơi)' if cid == 'user' else ''}: {lid or '-'} | {where}")
    chat = []
    for m in [m for m in history if isinstance(m, dict) and str(m.get("content") or "").strip()][-HISTORY_MESSAGES:]:
        text = re.sub(r"\s+", " ", str(m["content"])).strip()[:MESSAGE_CHARS]
        chat.append(f"[{_name(pack, m.get('speaker') or 'user')}] {text}")
    return (
        "ĐỊA ĐIỂM:\n" + "\n".join(loc_lines)
        + "\n\nVỊ TRÍ ĐANG GHI:\n" + "\n".join(who_lines)
        + "\n\nĐOẠN CHAT GẦN NHẤT (cũ → mới):\n" + "\n".join(chat)
    )


def validate(pack: dict, state: dict, parsed) -> list[dict]:
    """Keep only moves to a known place for a known person that actually change something."""
    locations = state.get("locations") or {}
    entities = state.get("entities") or {}
    out, seen = [], set()
    for item in (parsed or {}).get("moves") or [] if isinstance(parsed, dict) else []:
        if not isinstance(item, dict):
            continue
        cid, lid = item.get("id"), item.get("location")
        if cid in seen or cid not in entities or lid not in locations:
            continue
        if cid != "user" and cid not in (pack.get("characters") or {}):
            continue
        ent = entities[cid]
        if ent.get("location_id") == lid and ent.get("presence_mode") != "in_transit":
            continue
        seen.add(cid)
        out.append({"id": cid, "location": lid, "evidence": str(item.get("evidence") or "")[:200]})
    return out


def apply(pack: dict, state: dict, moves: list[dict]) -> tuple[dict, list[dict]]:
    """Return a copy of ``state`` with everyone put where ``moves`` says, and what changed."""
    new = copy.deepcopy(state)
    locations = new.get("locations") or {}
    changed = []
    for mv in moves:
        ent = new["entities"][mv["id"]]
        before = ent.get("location_id")
        ent["location_id"] = mv["location"]
        ent["sub_zone"] = "main_area"
        ent["presence_mode"] = "present"
        ent.pop("transit", None)
        ent.pop("at_door", None)
        changed.append({
            "id": mv["id"], "name": _name(pack, mv["id"]),
            "from": before, "from_name": " > ".join(presence._breadcrumb(locations, before)) if before else "chưa rõ",
            "to": mv["location"], "to_name": " > ".join(presence._breadcrumb(locations, mv["location"])),
            "evidence": mv["evidence"],
        })
    return new, changed


def relocate(pack: dict, state: dict, history: list[dict], ask) -> tuple[dict, list[dict], float]:
    """``ask(system, user) -> (parsed_json, cost)``; returns the repaired state, the changes and the cost."""
    parsed, cost = ask(SYSTEM, build_prompt(pack, state, history))
    new, changed = apply(pack, state, validate(pack, state, parsed))
    return new, changed, float(cost or 0.0)
