"""Director / God Mode slash commands typed in the chat box.

One parser for every command that changes the world, so the chat box is the single entry point
(the God Mode dialog and the old director bar keep working; they call the same endpoints).

Server-side commands (``parse_director_command`` -> action dict):

- ``/skip 2 tiếng`` | ``/skip tối nay`` | ``/skip sáng mai`` | ``/skip 90``  time skip; NPCs follow their schedules
- ``/move @Vy căn tin``                         move a character (or ``@user``) to a known place
- ``/mood @Vy angry``                            set mood (normal, happy, anxious, angry, sad, flustered)
- ``/rel @Vy [@Khánh] level=70 trust=40 friction=20``  relationship of Vy toward Khánh (default: the player)
- ``/fact <nội dung> @Vy @Hân``                  a memory only the tagged characters know
- ``/mute @Vy`` / ``/unmute @Vy``                Vy stays silent (still hears) until unmuted
- ``/goto căn tin`` | ``/goto @Vy`` | ``/goto``   cut the scene to a place or to someone; empty = back to the player
- ``/checkpoint [nhãn]``                         save a point to rewind or branch from

Client-side commands (handled in the page, listed here for /help): ``/say @Vy <hướng>`` (Vy speaks
next, steered by the note), ``/event <biến cố>`` (inject an event where the camera is).
"""

from __future__ import annotations

import re

from rplab.domains import pools
from rplab.domains.location_tracker import resolve_location_mention
from rplab.domains.time_engine import parse_narration_time_lapse
from rplab.pipeline import camera, commands

MAX_SKIP_MIN = 1440

SERVER_COMMANDS: dict[str, str] = {
    "/skip": "Tua thời gian (NPC tự đi theo lịch): /skip 2 tiếng · /skip tối nay · /skip 90",
    "/move": "Kéo nhân vật sang nơi khác: /move @Vy căn tin",
    "/mood": "Đổi tâm trạng: /mood @Vy angry (normal, happy, anxious, angry, sad, flustered)",
    "/rel": "Sửa quan hệ: /rel @Vy [@Khánh] level=70 trust=40 friction=20",
    "/fact": "Thêm ký ức chỉ người được gắn biết: /fact <nội dung> @Vy @Hân",
    "/mute": "Bắt NPC im lặng (vẫn nghe): /mute @Vy",
    "/unmute": "Cho NPC nói lại: /unmute @Vy",
    "/goto": "Chuyển camera sang nơi khác (cảnh người chơi không thấy): /goto thư viện · /goto @Vy · /goto (về chỗ bạn)",
    "/checkpoint": "Lưu điểm để tua lại/rẽ nhánh: /checkpoint [nhãn]",
}
CLIENT_COMMANDS: dict[str, str] = {
    "/say": "Chỉ định NPC nói tiếp theo hướng: /say @Vy trêu Nem chuyện hôm qua",
    "/event": "Bơm biến cố vào nơi camera đang đứng: /event Mất điện cả tầng",
}
_MENTION_RE = re.compile(r"@([^\s,]+)")
_AXIS_RE = re.compile(r"\b(level|trust|friction|thân|tin|căng)\s*[=:]\s*(\d{1,3})\b", re.I)
_AXIS_ALIASES = {"thân": "level", "tin": "trust", "căng": "friction"}
_BARE_MINUTES_RE = re.compile(r"^\s*(\d{1,4})\s*(?:p|phút|m|min)?\s*$", re.I)
_HOURS_RE = re.compile(r"^\s*(\d{1,2})\s*(?:h|giờ|tiếng)\s*$", re.I)


def is_server_command(text: str) -> bool:
    head = str(text or "").strip().split(None, 1)[0].lower() if str(text or "").strip() else ""
    return head in SERVER_COMMANDS


def _mentions(pack: dict, text: str) -> list[str]:
    out: list[str] = []
    for m in _MENTION_RE.finditer(text):
        tok = m.group(1)
        if tok.lower() in ("user", "nem", "tôi", "minh", "mình"):
            out.append("user")
            continue
        cid = commands.resolve_mention(pack, tok)
        if not cid:
            raise ValueError(f"Không tìm thấy nhân vật '@{tok}'.")
        out.append(cid)
    return list(dict.fromkeys(out))


def _strip_mentions(text: str) -> str:
    return re.sub(r"\s+", " ", _MENTION_RE.sub(" ", text)).strip()


_DAY_PARTS = {"sáng": (7, 30), "trưa": (12, 0), "chiều": (15, 0), "tối": (19, 0), "đêm": (22, 0), "khuya": (23, 0)}
_DAY_PART_RE = re.compile(r"^\s*(sáng|trưa|chiều|tối|đêm|khuya)\s*(nay|mai|hôm\s+sau)?\s*$", re.I)


def _day_part_minutes(arg: str, clock: dict | None) -> int | None:
    """'tối nay' -> minutes until 19:00 today; 'sáng mai' -> until 07:30 tomorrow."""
    m = _DAY_PART_RE.match(arg)
    if not m or not isinstance(clock, dict):
        return None
    hour, minute = _DAY_PARTS[m.group(1).lower()]
    now = int(clock.get("hour", 0)) * 60 + int(clock.get("minute", 0))
    target = hour * 60 + minute
    next_day = bool(m.group(2)) and m.group(2).lower() != "nay"
    delta = target - now + (1440 if next_day else 0)
    if delta <= 0:
        if m.group(2) and m.group(2).lower() == "nay":
            raise ValueError(f"Đã qua {m.group(1)} nay rồi. Dùng '/skip {m.group(1)} mai' hoặc số phút.")
        delta += 1440
    return delta


def _skip_minutes(arg: str, clock: dict | None) -> int:
    if (dp := _day_part_minutes(arg, clock)) is not None:
        mins = dp
    elif m := _BARE_MINUTES_RE.match(arg):
        mins = int(m.group(1))
    elif m := _HOURS_RE.match(arg):
        mins = int(m.group(1)) * 60
    else:
        lapse = parse_narration_time_lapse(arg, clock) or parse_narration_time_lapse(f"*{arg}*", clock)
        if not lapse or not lapse.get("minutes"):
            raise ValueError(f"Không hiểu khoảng thời gian '{arg}'. Ví dụ: /skip 2 tiếng, /skip tối nay, /skip 90.")
        mins = int(lapse["minutes"])
    if not (1 <= mins <= MAX_SKIP_MIN):
        raise ValueError("Chỉ tua được từ 1 phút tới 24 giờ mỗi lần.")
    return mins


def parse_director_command(text: str, pack: dict, state: dict) -> dict:
    """Return an action dict; raise ValueError with a message for the player on bad input."""
    raw = str(text or "").strip()
    head, _, arg = raw.partition(" ")
    cmd, arg = head.lower(), arg.strip()
    if cmd not in SERVER_COMMANDS:
        raise ValueError(f"Lệnh đạo diễn không hỗ trợ: {head}")

    if cmd == "/skip":
        if not arg:
            raise ValueError("Cần khoảng thời gian: /skip 2 tiếng")
        mins = _skip_minutes(arg, state.get("clock"))
        return {"action": "skip", "minutes": mins, "summary": f"Tua {mins} phút"}

    if cmd == "/checkpoint":
        return {"action": "checkpoint", "label": arg[:80] or None, "summary": f"Lưu điểm {arg[:80]}".strip()}

    if cmd == "/goto":
        locations = state.get("locations") or pack.get("locations") or {}
        if not arg:
            return {"action": "camera", "location_id": None, "summary": "Camera theo bạn."}
        lid = arg if arg in locations else camera.find_target(pack, state, arg.replace("@", ""))
        if not lid:
            raise ValueError(f"Không tìm thấy địa điểm hay nhân vật '{arg}'.")
        return {"action": "camera", "location_id": lid,
                "summary": f"Camera: {(locations.get(lid) or {}).get('name') or lid}. Lượt tới diễn ở đó."}

    ids = _mentions(pack, arg)
    rest = _strip_mentions(arg)

    if cmd in ("/mute", "/unmute"):
        npcs = [c for c in ids if c != "user"]
        if not npcs:
            raise ValueError(f"Cần gắn nhân vật: {cmd} @Vy")
        return {"action": cmd[1:], "ids": npcs, "summary": f"{'Im lặng' if cmd == '/mute' else 'Cho nói lại'}: {', '.join(npcs)}"}

    if cmd == "/move":
        if len(ids) != 1 or not rest:
            raise ValueError("Cú pháp: /move @Vy căn tin")
        locations = state.get("locations") or pack.get("locations") or {}
        lid = rest if rest in locations else resolve_location_mention(locations, rest)
        if not lid:
            raise ValueError(f"Không tìm thấy địa điểm '{rest}'.")
        return {"action": "god_edit", "changes": {"actor_id": ids[0], "location_id": lid},
                "summary": f"{ids[0]} → {(locations.get(lid) or {}).get('name') or lid}"}

    if cmd == "/mood":
        mood = rest.lower()
        if len(ids) != 1 or ids[0] == "user" or mood not in pools.MOOD_POOL:
            raise ValueError(f"Cú pháp: /mood @Vy <{'|'.join(pools.MOOD_POOL)}>")
        return {"action": "god_edit", "changes": {"actor_id": ids[0], "mood": mood}, "summary": f"{ids[0]}: {mood}"}

    if cmd == "/rel":
        if not ids or ids[0] == "user":
            raise ValueError("Cú pháp: /rel @Vy [@Khánh] level=70 trust=40 friction=20")
        axes = {_AXIS_ALIASES.get(k.lower(), k.lower()): int(v) for k, v in _AXIS_RE.findall(arg)}
        if not axes:
            raise ValueError("Cần ít nhất một trục: level=…, trust=…, friction=… (0–100)")
        if any(not (0 <= v <= 100) for v in axes.values()):
            raise ValueError("Giá trị quan hệ phải trong 0–100.")
        dst = ids[1] if len(ids) > 1 else "user"
        return {"action": "god_edit", "changes": {"rel_src": ids[0], "rel_dst": dst, **axes},
                "summary": f"{ids[0]} → {dst}: " + ", ".join(f"{k}={v}" for k, v in axes.items())}

    # /fact
    fact = _AXIS_RE.sub(" ", rest).strip()
    if not fact or not ids:
        raise ValueError("Cú pháp: /fact <nội dung> @Vy @Hân (người được gắn mới biết)")
    return {"action": "god_edit", "changes": {"fact": fact, "known_by": ids}, "summary": f"Ký ức mới cho {', '.join(ids)}"}


def apply_mute(state: dict, ids: list[str], mute: bool) -> dict:
    muted = [c for c in (state.get("director_muted") or []) if isinstance(c, str)]
    if mute:
        muted = list(dict.fromkeys(muted + ids))
    else:
        muted = [c for c in muted if c not in ids]
    state["director_muted"] = muted
    return state


def help_lines() -> list[str]:
    return [f"- `{k}` — {v}" for k, v in {**SERVER_COMMANDS, **CLIENT_COMMANDS}.items()]
