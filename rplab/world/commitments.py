"""Commitments: what a character was asked to do (or what the player promised), until it is done.

A request in the player's message ("Vy ơi, lát đếm lại số ghế giúp mình nha") used to live only as a
line of chat. Logic then saw only the last four messages, so two lines later the director no longer
knew about it; the Writer had it somewhere in the middle of the transcript, never as something still owed; and
asked "xong chưa?", the character made up a result. Now the request is a fact of the world, kept in
``state["commitments"]`` with a status that only the engine moves:

- created from the player's turn by Logic (op ``new``), grounded in the player's own words;
- ``accepted`` / ``refused`` from the owner's answer, quoted back by Logic;
- ``done`` when the director plays a ``work_on`` step for it (the character does it on screen), when
  the player says it is done, or when the owner's own message shows it being done (quoted);
- ``cancelled`` when the player takes it back; ``expired`` after ``OPEN_HOURS`` of game time.

Every Writer call of someone who knows about it sees the list near the end of the prompt, and Logic
sees the open ones whatever its history window. Item shape::

    {id, owner, requester, task, status, quote, turn_id, clock, due_clock, witnesses,
     closed_turn?, closed_by?}

``owner`` must do ``task`` for ``requester``; one of them is the player. Pure functions, no I/O.
"""

from __future__ import annotations

import copy
import re
import unicodedata
from typing import Any

from rplab.domains.living_world import clock_minutes, minutes_to_clock
from rplab.text.names import QUOTED_RE

OPEN = ("open", "accepted")
UPDATE_STATUSES = ("accepted", "refused", "done", "cancelled")
TASK_MAX = 120
MAX_OPEN = 8
OPEN_HOURS = 24
LATE_HOURS = 12           # a dated task stays open this long past its hour, then expires
DONE_SHOWN_TURNS = 20     # a finished task stays in the Writer's list this long, so its result holds
WRITER_MAX = 5
MIN_QUOTE_WORDS = 2
ANSWER_MESSAGES = 2       # the owner's first replies after a request, shown to Logic until it is answered
ANSWER_CHARS = 500

_STRIP = " *\"“”'‘’.,!?…:;-–—()[]"


def _norm(text: Any) -> str:
    s = unicodedata.normalize("NFC", str(text or "")).casefold()
    s = re.sub(r"[*\"“”‘’]", " ", s)
    return " ".join(s.split()).strip(_STRIP)


def _quote_in(quote: str, text: Any) -> bool:
    q = _norm(quote)
    return len(q.split()) >= MIN_QUOTE_WORDS and q in _norm(text)


def _chars(pack: dict) -> dict:
    return pack.get("characters") or {}


def _name(pack: dict, cid: str | None) -> str:
    if cid == "user":
        return str((pack.get("user") or {}).get("name") or "Người chơi")
    return str(((_chars(pack).get(cid) or {}).get("meta") or {}).get("name") or cid or "?")


def _hhmm(clock: dict | None) -> str:
    if not isinstance(clock, dict) or clock.get("hour") is None:
        return ""
    return f"{int(clock.get('hour') or 0):02d}:{int(clock.get('minute') or 0):02d}"


def items(state: dict) -> list[dict]:
    return [c for c in (state.get("commitments") or []) if isinstance(c, dict) and c.get("id")]


def open_items(state: dict) -> list[dict]:
    return [c for c in items(state) if c.get("status") in OPEN]


def get(state: dict, cid: Any) -> dict | None:
    return next((c for c in items(state) if c["id"] == cid), None)


def _next_id(state: dict) -> str:
    nums = [int(m.group(1)) for c in items(state) if (m := re.fullmatch(r"c(\d+)", str(c["id"])))]
    return f"c{max(nums, default=0) + 1}"


def knows(item: dict, viewer: str) -> bool:
    return viewer in (item.get("witnesses") or [])


def _close(item: dict, status: str, *, turn_id: Any, by: str) -> dict:
    item["status"] = status
    item["closed_turn"] = turn_id
    item["closed_by"] = by
    return {"id": item["id"], "status": status, "by": by}


# --------------------------------------------------------------------------- Logic


def owner_answer(item: dict, history: list[dict]) -> str:
    """What the owner said right after the request, speech only. Logic's history clips each message,
    which can cut a reply before the "ok, lát tui làm" at its end, and a summary drops the words."""
    if item.get("owner") == "user" or item.get("status") != "open":
        return ""
    said = []
    for m in history or []:
        if (isinstance(m, dict) and m.get("speaker") == item["owner"] and _after(m.get("turn_id"), item.get("turn_id"))
                and not m.get("generating")):
            text = str(m.get("content") or "")
            speech = [q.strip("\"“”‘’'").strip() for q in QUOTED_RE.findall(text)]
            said.append(" / ".join(s for s in speech if s) or " ".join(text.split()))
            if len(said) >= ANSWER_MESSAGES:
                break
    text = " || ".join(said)
    return text[:ANSWER_CHARS].rstrip() + ("…" if len(text) > ANSWER_CHARS else "")


def logic_payload(
    state: dict,
    history: list[dict] | None = None,
    *,
    present_ids: list[str] | set[str] | None = None,
) -> list[dict]:
    """Open commitments the player knows of (or owed by a present NPC), for Logic and the director."""
    pset = set(present_ids or ())
    out = []
    for c in open_items(state):
        if not knows(c, "user") and not (pset and c.get("owner") in pset and knows(c, c["owner"])):
            continue
        said = owner_answer(c, history or [])
        out.append({
            "id": c["id"], "owner": c["owner"], "for": c["requester"], "task": c["task"], "status": c["status"],
            "since": _hhmm(c.get("clock")), **({"due": _hhmm(c["due_clock"])} if c.get("due_clock") else {}),
            **({"owner_said": said} if said else {}),
        })
    return out


def _witnesses_for(quote: str, events: list[dict]) -> list[str]:
    """Who heard the request: the witnesses of the events that carry the quoted words."""
    hit = [ev for ev in events or [] if isinstance(ev, dict) and _quote_in(quote, ev.get("text"))]
    pool = hit or [ev for ev in (events or [])[-1:] if isinstance(ev, dict)]
    return list(dict.fromkeys(w for ev in pool for w in (ev.get("witnesses") or []) if isinstance(w, str)))


def _new(state: dict, pack: dict, op: dict, *, user_text: str, events: list[dict], turn_id: Any,
         clock: dict | None, dropped: list[str]) -> dict | None:
    chars = _chars(pack)
    raw_owner = op.get("owner")
    owner = raw_owner if isinstance(raw_owner, str) else ""
    raw_req = op.get("for")
    requester = raw_req if isinstance(raw_req, str) and raw_req else ("user" if owner and owner != "user" else "")
    task = " ".join(str(op.get("task") or "").split())[:TASK_MAX].strip(_STRIP)
    quote = str(op.get("evidence_quote") or "").strip()
    if owner != "user" and owner not in chars:
        dropped.append(f"việc mới: người làm lạ '{raw_owner}'")
        return None
    if (requester != "user" and requester not in chars) or requester == owner:
        dropped.append(f"việc mới: người nhờ không hợp lệ '{raw_req if raw_req is not None else requester}'")
        return None
    if len(task) < 4:
        dropped.append("việc mới: không ghi việc gì")
        return None
    if not _quote_in(quote, user_text):
        dropped.append(f"việc mới cho {owner}: không có lời nhờ trong tin người chơi")
        return None
    norm_task = _norm(task)
    for c in open_items(state):
        if c["owner"] == owner and (norm_task in _norm(c["task"]) or _norm(c["task"]) in norm_task):
            dropped.append(f"việc mới cho {owner}: trùng {c['id']}")
            return None
    witnesses = _witnesses_for(quote, events)
    if owner != "user" and owner not in witnesses:
        dropped.append(f"việc mới cho {owner}: {owner} không nghe được lời nhờ")
        return None
    if "user" in (owner, requester) and "user" not in witnesses:
        witnesses = ["user", *witnesses]
    due = None
    hours = op.get("due_hours")
    if isinstance(hours, (int, float)) and not isinstance(hours, bool) and 0 < float(hours) <= 720:
        now = clock_minutes(clock)
        if now is not None:
            due = minutes_to_clock(now + int(round(float(hours) * 60)), clock)
    item = {
        "id": _next_id(state), "owner": owner, "requester": requester, "task": task, "status": "open",
        "quote": quote[:200], "turn_id": turn_id, "clock": copy.deepcopy(clock or {}), "due_clock": due,
        "witnesses": list(dict.fromkeys(witnesses)),
    }
    state.setdefault("commitments", []).append(item)
    return item


def add_npc_commitment(
    state: dict,
    pack: dict,
    *,
    owner: str,
    requester: str,
    task: str,
    witnesses: list[str],
    turn_id: Any = 0,
    clock: dict | None = None,
    due_clock: dict | None = None,
) -> dict | None:
    """Create a witnessed commitment between two characters (or with 'user')."""
    chars = _chars(pack)
    if (owner != "user" and owner not in chars) or (requester != "user" and requester not in chars) or owner == requester:
        return None
    clean_task = " ".join(str(task or "").split())[:TASK_MAX].strip(_STRIP)
    if len(clean_task) < 4:
        return None
    norm_task = _norm(clean_task)
    for c in open_items(state):
        if c["owner"] == owner and (norm_task in _norm(c["task"]) or _norm(c["task"]) in norm_task):
            return None
    wits = list(dict.fromkeys([w for w in witnesses if isinstance(w, str) and w] + [owner, requester]))
    item = {
        "id": _next_id(state),
        "owner": owner,
        "requester": requester,
        "task": clean_task,
        "status": "open",
        "quote": "",
        "turn_id": turn_id,
        "clock": copy.deepcopy(clock or state.get("clock") or {}),
        "due_clock": copy.deepcopy(due_clock) if isinstance(due_clock, dict) else None,
        "witnesses": wits,
    }
    state.setdefault("commitments", []).append(item)
    return item


def _update(state: dict, op: dict, *, user_text: str, history: list[dict], turn_id: Any,
            dropped: list[str]) -> dict | None:
    raw_cid = op.get("id")
    item = get(state, raw_cid) if isinstance(raw_cid, str) else None
    raw_status = op.get("status")
    status = raw_status if isinstance(raw_status, str) else ""
    if not item or item.get("status") not in OPEN:
        dropped.append(f"cập nhật việc: '{raw_cid}' không còn mở")
        return None
    if status not in UPDATE_STATUSES or (status == "accepted" and item["status"] != "open"):
        dropped.append(f"cập nhật {item['id']}: trạng thái '{raw_status}' không hợp lệ")
        return None
    quote = str(op.get("evidence_quote") or "").strip()
    by_player = _quote_in(quote, user_text)
    by_owner = item["owner"] != "user" and any(
        m.get("speaker") == item["owner"] and _after(m.get("turn_id"), item.get("turn_id")) and _quote_in(quote, m.get("content"))
        for m in history or [] if isinstance(m, dict)
    )
    ok = {
        "cancelled": by_player,
        "accepted": by_owner or (item["owner"] == "user" and by_player),
        "refused": by_owner or (item["owner"] == "user" and by_player),
        "done": by_player or by_owner,
    }[status]
    if not ok:
        dropped.append(f"cập nhật {item['id']} → {status}: không có lời làm bằng chứng")
        return None
    if status == "accepted":
        item["status"] = "accepted"
        return {"id": item["id"], "status": "accepted", "by": "logic"}
    return _close(item, status, turn_id=turn_id, by="player" if by_player else "logic")


def _after(a: Any, b: Any) -> bool:
    return isinstance(a, int) and (not isinstance(b, int) or a > b)


def apply_logic(state: dict, pack: dict, raw: Any, *, user_text: str, events: list[dict], history: list[dict],
                turn_id: Any, clock: dict | None) -> dict:
    """Apply Logic's ``commitments`` ops for the player's turn. Returns ``{changes, dropped}`` for X-Ray."""
    changes: list[dict] = []
    dropped: list[str] = []
    for op in raw if isinstance(raw, list) else []:
        if not isinstance(op, dict):
            continue
        kind = op.get("op")
        if kind == "new":
            item = _new(state, pack, op, user_text=user_text, events=events, turn_id=turn_id, clock=clock, dropped=dropped)
            if item:
                changes.append({"id": item["id"], "status": "open", "owner": item["owner"], "task": item["task"]})
        elif kind == "update":
            ch = _update(state, op, user_text=user_text, history=history, turn_id=turn_id, dropped=dropped)
            if ch:
                changes.append(ch)
        else:
            dropped.append(f"việc: op lạ '{kind}'")
    changes += expire(state, clock, turn_id=turn_id)
    return {"changes": changes, "dropped": dropped}


def expire(state: dict, clock: dict | None, *, turn_id: Any = None) -> list[dict]:
    """Close what has been open too long (game time), and keep at most ``MAX_OPEN`` open."""
    now = clock_minutes(clock)
    out = []
    for c in open_items(state):
        due = clock_minutes(c.get("due_clock"))
        since = clock_minutes(c.get("clock"))
        if now is None:
            break
        late = due is not None and now - due > LATE_HOURS * 60
        stale = due is None and since is not None and now - since > OPEN_HOURS * 60
        if late or stale:
            out.append(_close(c, "expired", turn_id=turn_id, by="engine"))
    still = open_items(state)
    for c in still[: max(0, len(still) - MAX_OPEN)]:
        out.append(_close(c, "expired", turn_id=turn_id, by="engine"))
    return out


# --------------------------------------------------------------------------- director


def work_target(state: dict, cid: Any, actor: str) -> dict | None:
    """The commitment a ``work_on`` step of ``actor`` may play: open and owned by ``actor``."""
    item = get(state, cid)
    if item and item.get("status") in OPEN and item.get("owner") == actor and knows(item, actor):
        return item
    return None


def on_step_commit(state: dict, step: dict | None, speaker: str, *, turn_id: Any, text: str) -> list[dict]:
    """After a director step is written: a ``work_on`` step closes its commitment (the character did it
    on screen); a ``relay_order`` step passes the commitments the actor knows of to the people it reaches."""
    if not step or step.get("actor") != speaker or not str(text or "").strip():
        return []
    out = []
    if step.get("action_type") == "work_on":
        item = work_target(state, step.get("commitment"), speaker)
        if item:
            out.append(_close(item, "done", turn_id=turn_id, by="director"))
    elif step.get("action_type") == "relay_order":
        for c in open_items(state):
            if knows(c, speaker) and c["owner"] in (step.get("targets") or []) and not knows(c, c["owner"]):
                c["witnesses"].append(c["owner"])
                out.append({"id": c["id"], "status": c["status"], "by": "relay", "told": c["owner"]})
    return out


# --------------------------------------------------------------------------- writer


def _line(pack: dict, c: dict) -> str:
    owner, req = _name(pack, c["owner"]), _name(pack, c["requester"])
    when = ", ".join(x for x in (f"lượt #{c['turn_id']}" if c.get("turn_id") is not None else "", _hhmm(c.get("clock"))) if x)
    if c["status"] == "done":
        return f"- ĐÃ XONG (lượt #{c.get('closed_turn')}): {owner} {c['task']} cho {req}."
    verb = "hứa với" if c["owner"] == "user" else "nhận lời"
    if c["status"] == "open":
        head = f"{req} nhờ {owner}" if c["owner"] != "user" else f"{owner} hứa với {req}"
        tail = "CHƯA LÀM"
    else:
        head, tail = f"{owner} {verb} {req}", "CHƯA LÀM"
    due = f", hẹn {_hhmm(c['due_clock'])}" if c.get("due_clock") else ""
    return f"- {head} ({when}{due}): {c['task']}. {tail}."


def writer_block(pack: dict, state: dict, speaker: str | None, *, current_turn: int | None = None) -> str:
    """Zone 4 block for ``speaker``: the commitments they know of, their own first."""
    if speaker not in _chars(pack):
        return ""
    shown = []
    for c in items(state):
        if not knows(c, speaker):
            continue
        if c.get("status") == "done":
            closed = c.get("closed_turn")
            if not (isinstance(closed, int) and isinstance(current_turn, int) and current_turn - closed <= DONE_SHOWN_TURNS):
                continue
        elif c.get("status") not in OPEN:
            continue
        shown.append(c)
    if not shown:
        return ""
    shown.sort(key=lambda c: (speaker not in (c["owner"], c["requester"]), c.get("status") == "done"))
    lines = [f"[VIỆC ĐANG NỢ — {_name(pack, speaker)} biết; engine theo dõi, chỉ engine ghi việc đã xong]"]
    lines += [_line(pack, c) for c in shown[:WRITER_MAX]]
    if any(c["status"] in OPEN for c in shown):
        lines.append(
            "Nhân vật nhớ rõ những việc này (không giả vờ quên, không chối là chưa được nhờ). Việc CHƯA LÀM là chưa xảy ra: "
            "không nói hay tả như đã làm xong, không bịa kết quả. Khi được hỏi tới, trả lời đúng là chưa làm, hoặc bắt tay "
            "làm ngay trong nhịp này nếu hoàn cảnh cho phép. Nhận lời, từ chối hay ra điều kiện là do nhân vật tự quyết."
        )
    if any(c["status"] == "done" for c in shown):
        lines.append("Việc ĐÃ XONG thì giữ đúng kết quả đã có trong hội thoại.")
    return "\n".join(lines)


def public_meta(state: dict, applied: dict | None) -> dict | None:
    """What X-Ray shows for the turn: the changes, what was dropped, and what is still open."""
    applied = applied or {}
    open_now = [{k: c.get(k) for k in ("id", "owner", "requester", "task", "status")} for c in open_items(state)]
    if not (applied.get("changes") or applied.get("dropped") or open_now):
        return None
    return {"changes": applied.get("changes") or [], "dropped": applied.get("dropped") or [], "open": open_now}
