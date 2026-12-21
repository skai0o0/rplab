"""What a Continue press goes on with: the thread of the latest exchange, and who speaks next in it.

Pressing "Tiếp diễn" means the player stays silent and watches. The scene goes on with the people of
what just happened: whoever spoke since the player's last line, and whom that line and those messages
named, while they are still there to act. One press plays a beat among them: whoever was just spoken
to answers, else the one who spoke before, else the last speaker goes on with what they are doing (the
task just given, with the person it was about). Then they take turns, up to ``chain_max`` follow-ups,
and the turn is the player's again; the next press starts where that beat stopped. A script step
still waiting plays before any of this (``director.waiting_actor``).

A press used to run as one more chain turn of the player's last line. The engine preferred someone
who had not spoken since that line, so a bystander took the turn; it forced the first background hook;
it counted the chain from that line, so once two had answered every press gave one message; and it
handed the turn on only to someone called by name who had not spoken since that line, so two people
could not go back and forth. Live, 12-14 to 12-21: 56 of 58 presses gave a single message.

Pure functions over the pack, the state and the history; no I/O.
"""

from __future__ import annotations

from typing import Any

from rplab.domains import presence
from rplab.epistemic import continuity
from rplab.pipeline import camera, director
from rplab.text import names

REACH = 6  # at most this many messages back say who is in the thread
NEAR = ("public_room", "private_whisper", "subgroup_aside")  # deliveries heard where they are said
REMOTE = {"remote_dm": "text", "voice_call": "call", "video_call": "call"}
VIA = {**REMOTE, "private_whisper": "aside", "subgroup_aside": "aside"}


def _since_player(history: list[dict] | None) -> tuple[dict | None, list[dict]]:
    """The player's last line and the messages after it, oldest first."""
    after: list[dict] = []
    for m in reversed(history or []):
        if not isinstance(m, dict) or m.get("in_context") is False:
            continue
        if m.get("speaker") == "user":
            return m, after[::-1]
        after.append(m)
    return None, after[::-1]


def _newest(history: list[dict] | None) -> int | None:
    return next((m["turn_id"] for m in reversed(history or []) if isinstance(m, dict) and isinstance(m.get("turn_id"), int)),
                None)


def _events(m: dict) -> list[dict]:
    return [ev for ev in (m.get("events") or []) if isinstance(ev, dict) and ev.get("delivery_state") != "inner_thought"]


def _spoke(pack: dict, m: dict) -> bool:
    """A character's message with something in it (not the narrator, not a silent turn)."""
    return m.get("speaker") in (pack.get("characters") or {}) and bool(str(m.get("content") or "").strip())


def _targets(m: dict, allowed: list[str]) -> list[str]:
    return [t for ev in _events(m) for t in (ev.get("target_ids") or []) if t in allowed and t != m.get("speaker")]


def _named(pack: dict, m: dict | None, allowed: list[str]) -> list[str]:
    """Whom a message was for or mentioned, among ``allowed``: its targets first, then names as they come."""
    if not m:
        return []
    found = _targets(m, allowed) + names.find_names(pack, str(m.get("content") or ""), allowed)
    return [c for c in dict.fromkeys(found) if c != m.get("speaker")]


def _addressed(pack: dict, m: dict, allowed: list[str]) -> list[str]:
    """Whom a message spoke to, among ``allowed``: its targets, then a name called out ("Bình ơi", "*quay
    sang Bình*"). A name only mentioned does not count: "để em giúp Bình" is said to the player."""
    found = _targets(m, allowed) + continuity.resolve_vocative_addressees(pack, str(m.get("content") or ""), allowed)
    return [c for c in dict.fromkeys(found) if c != m.get("speaker")]


def _asked(pack: dict, state: dict, player: dict | None, allowed: list[str]) -> list[str]:
    """Whom the player's last line spoke to, among ``allowed``: its targets and names called out, and
    everyone who heard it when it was said to everyone ("tạm biệt mọi người")."""
    if not player:
        return []
    found = _addressed(pack, player, allowed)
    q = state.get("v3_turn_queue") or {}
    if q.get("collective_all") or q.get("trigger_id") == "collective_all_present":
        found += [c for c in allowed if _heard(player, c)]
    return list(dict.fromkeys(found))


def _unanswered(pack: dict, state: dict, history: list[dict] | None, who: list[str]) -> str | None:
    """Someone in ``who`` the player's last line spoke to, who heard it and has not answered it yet."""
    player, after = _since_player(history)
    answered = {m.get("speaker") for m in after}
    return next((x for x in _asked(pack, state, player, who) if x not in answered and _heard(player, x)), None)


def _heard(m: dict, cid: str) -> bool:
    """``cid`` saw or heard the message (unknown for a message without witnesses: then yes)."""
    seen = {w for ev in _events(m) for w in [*(ev.get("witnesses") or []), *(ev.get("observers") or [])]}
    seen |= set(m.get("witnesses") or []) | set(m.get("observers") or [])
    return not seen or cid in seen


def place(pack: dict, state: dict, history: list[dict] | None) -> str | None:
    """Where the thread is: where the newest character message since the player's line was said."""
    _, after = _since_player(history)
    for m in reversed(after):
        if not _spoke(pack, m):
            continue
        for ev in reversed(_events(m)):
            if ev.get("delivery_state") in NEAR and ev.get("location_id"):
                return ev["location_id"]
        return director._loc_of(state, m["speaker"])
    return None


def members(pack: dict, state: dict, history: list[dict] | None) -> list[str]:
    """The thread's characters who can act now, the most recently involved first.

    Involved: who spoke since the player's last line (at most ``REACH`` messages back), whom those
    messages and the player's line were for or named, and everyone the player's line was said to. Able
    to act: at the thread's place, in the player's conversation, or at the other end of a text or call
    of the thread; not muted, not gone. While the camera is cut to a place (``camera.current``), only
    the people there: the player is looking at that place, not at the exchange before."""
    chars = list(pack.get("characters") or {})
    player, after = _since_player(history)
    recent = after[-REACH:]
    involved: list[str] = []
    for m in reversed(recent):
        if _spoke(pack, m):
            involved.append(m["speaker"])
        involved += _named(pack, m, chars)
    involved += _named(pack, player, chars) + _asked(pack, state, player, chars)
    cut = camera.current(state)
    where = cut or place(pack, state, history) or director._loc_of(state, "user")
    able = set(presence.co_located_npcs(pack, state, where)) if where else set()
    if not cut:
        able |= set(continuity.get_active_frame(pack, state).get("participants") or [])
        able |= {t for m in recent for ev in _events(m) if ev.get("delivery_state") in REMOTE for t in ev.get("target_ids") or []}
    muted = director._muted(state)
    return [c for c in dict.fromkeys(involved)
            if c in able and c in chars and c not in muted and not director._is_departed(state, c)]


def _via(m: dict, actor: str) -> str:
    """The channel to answer a message on: the one it came by, when it reached ``actor`` that way."""
    for ev in reversed(_events(m)):
        if actor in (ev.get("target_ids") or []) and ev.get("delivery_state") in VIA:
            return VIA[ev["delivery_state"]]
    return "in_person"


def _step(pack: dict, state: dict, actor: str, targets: list[str], *, via: str = "in_person",
          carry_on: bool = False) -> dict[str, Any]:
    """An engine step of the beat: answer ``targets``, or (``carry_on``) go on with what one is doing."""
    step: dict[str, Any] = {
        "actor": actor, "location": director._loc_of(state, actor), "via": via, "targets": list(targets),
        "mode": "speak", "action_type": "react" if carry_on or not targets else "reply",
        "then_go": None, "with": [], "engine": "thread",
    }
    if carry_on:
        with_whom = ", ".join(director._name(pack, t) for t in targets)
        step["carry_on"] = True
        step["task_line"] = (
            f"làm tiếp việc đang dở{f' với {with_whom}' if with_whom else ''}: bước tiếp theo của việc đó, "
            "không lặp lại hay kể lại điều vừa làm"
        )
    step["label"] = director.step_label(pack, state, step)
    return step


def _beat(state: dict) -> dict | None:
    beat = (state.get("v3_turn_queue") or {}).get("beat")
    return beat if isinstance(beat, dict) else None


def take(state: dict, history: list[dict] | None, actor: str | None) -> dict[str, Any] | None:
    """The step kept for whoever answers the newest message, when that is ``actor`` (``None``: anyone).
    Taken once: the step plays now."""
    beat = _beat(state)
    nxt = beat.get("next") if beat else None
    if not isinstance(nxt, dict) or nxt.get("answers") != _newest(history) or actor not in (None, nxt.get("actor")):
        return None
    beat.pop("next", None)
    return dict(nxt)


def opener(pack: dict, state: dict, history: list[dict] | None, who: list[str]) -> dict[str, Any] | None:
    """The step that opens a press's beat, or ``None`` when nobody is in the thread.

    Someone the player's last line spoke to who has not answered yet answers it first. Else, where the
    last beat stopped, the one it was passing to answers. Else whoever the newest message spoke to
    answers it, else the one who spoke before; else its speaker goes on with what they are doing, with
    whom that message or the player's line was about."""
    if not who:
        return None
    player, after = _since_player(history)
    x = _unanswered(pack, state, history, who)
    if x:
        return _step(pack, state, x, ["user"], via=_via(player, x))
    kept = take(state, history, None)
    if kept and kept["actor"] in who:
        return kept
    spoken = [m for m in after if _spoke(pack, m) and m["speaker"] in who]
    if not spoken:
        return _step(pack, state, who[0], [c for c in _named(pack, player, who) if c != who[0]][:1], carry_on=True)
    last = spoken[-1]
    a = last["speaker"]
    others = [c for c in who if c != a]
    earlier = [m["speaker"] for m in reversed(spoken) if m["speaker"] != a]
    for b in dict.fromkeys(_addressed(pack, last, others) + earlier):
        if _heard(last, b):
            return _step(pack, state, b, [a], via=_via(last, b))
    partners = [c for c in dict.fromkeys(_named(pack, last, who) + _named(pack, player, who)) if c != a]
    return _step(pack, state, a, partners[:1], carry_on=True)


def replay(state: dict, history: list[dict] | None, step: dict | None) -> None:
    """Regenerating a message of a beat (``step`` = the step it played) plays that step again."""
    if not isinstance(step, dict) or step.get("engine") != "thread" or not step.get("actor"):
        return
    q = state.setdefault("v3_turn_queue", {})
    beat = q.get("beat") if isinstance(q.get("beat"), dict) else {"after": _newest(history) or 0}
    beat["next"] = {**step, "answers": _newest(history)}
    q["beat"] = beat


def begin(state: dict, history: list[dict] | None) -> None:
    """A press starts a beat: its budget counts the messages written from here on."""
    state.setdefault("v3_turn_queue", {})["beat"] = {"after": _newest(history) or 0}


def end(state: dict) -> None:
    """No beat: a press found no thread, or a script step plays."""
    q = state.get("v3_turn_queue")
    if isinstance(q, dict):
        q.pop("beat", None)


def hand_on(pack: dict, state: dict, history: list[dict], speaker: str, *, chain_max: int,
            aimed: list[str] | tuple[str, ...] = ()) -> dict[str, Any]:
    """After a reply in a beat (``history`` ends with it): who answers it next, or why the beat ends.

    Someone the player's last line spoke to who has not answered yet comes first. Else next is whoever
    the reply spoke to, else whom its step was aimed at (``aimed``), else the one who spoke before in
    the thread: two people go back and forth, and a third joins when spoken to. The beat ends after
    ``chain_max`` follow-ups; the next press then starts with that same person."""
    beat = _beat(state) or {}
    reply = history[-1]
    who = members(pack, state, history)
    others = [c for c in who if c != speaker]
    player, since = _since_player(history)
    earlier = [m["speaker"] for m in reversed(since[:-1]) if _spoke(pack, m)]
    x = _unanswered(pack, state, history, others)
    nxt = _step(pack, state, x, ["user"], via=_via(player, x)) if x else None
    for b in [] if nxt else dict.fromkeys([*_addressed(pack, reply, others), *(t for t in aimed if t in others), *earlier]):
        if b in others and _heard(reply, b):
            nxt = _step(pack, state, b, [speaker], via=_via(reply, b))
            break
    beat.pop("next", None)
    if nxt:
        beat["next"] = {**nxt, "answers": reply.get("turn_id")}
    stop = {"next_speaker": None, "next_why": None, "next_requested": False, "pending_responders": [],
            "collective_all": False}
    after = int(beat.get("after") or 0)
    written = [m for m in history if isinstance(m, dict) and isinstance(m.get("turn_id"), int)
               and m["turn_id"] > after and _spoke(pack, m)]
    if len(written) - 1 >= max(0, int(chain_max)):
        return {**stop, "stop_reason": "beat_complete"}
    if not nxt:
        return {**stop, "stop_reason": "thread_done"}
    return {
        **stop, "next_speaker": nxt["actor"], "next_requested": True, "stop_reason": None,
        "next_why": f"nối mạch: {director._name(pack, nxt['actor'])} đáp {director._name(pack, nxt['targets'][0])}",
    }
