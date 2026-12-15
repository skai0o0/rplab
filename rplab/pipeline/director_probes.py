"""Guiding questions for the director: the engine spots a situation, the director thinks it through.

Before the Logic call the engine reads the state and the player's message for situations that need
thinking from a character's side, not only the player's: someone walking into a scene, a bystander
next to a private moment, an order passed through a go-between, a character being acted upon, a
friend watching it happen. Each one becomes a *probe*: a question with the people's names filled in
(``pools.DIRECTOR_PROBES``) and the facts to answer it from (where everyone is, the frame, the bonds
between the characters, not only toward the player).

The director answers every probe in ``direction.assessment`` (awareness, stance toward each person,
which kind of step it leans to) before it writes the steps. The answers pick the steps; they never
become the character's words. What a character perceives on stage (who is there, what they are doing)
is a fact of the world, so it reaches the writer with that character's step.

Triggers read the state, never the prose, except for names and a few verbs in the player's message.
"""

from __future__ import annotations

import re
from typing import Any

from rplab.domains import pools, presence, spatial
from rplab.epistemic import continuity
from rplab.text import names as name_lib

PRIVATE_IN_PERSON = ("intimate_secluded", "private_whisper", "nonverbal_signal", "written_note")
_RELAY_RE = re.compile(
    r"(?<!\w)(?:liên\s+lạc|gọi(?:\s+(?:cho|điện|cho\s+tôi))?|nhắn(?:\s+(?:cho|tin))?|báo(?:\s+cho)?|bảo|kêu|nhờ|dặn|truyền|"
    r"dẫn|đưa|mang|đem|tìm|chọn|áp\s+giải)(?!\w)",
    re.I,
)
STRONG_BOND = 70
STRONG_FRICTION = 50


def _name(pack: dict, cid: str) -> str:
    if cid == "user":
        return str((pack.get("user") or {}).get("name") or "Người chơi")
    return str((((pack.get("characters") or {}).get(cid) or {}).get("meta") or {}).get("name") or cid)


def _loc(state: dict, cid: str) -> str | None:
    return ((state.get("entities") or {}).get(cid) or {}).get("location_id")


def _place(state: dict, lid: str | None) -> str:
    return str(((state.get("locations") or {}).get(lid) or {}).get("name") or lid or "nơi không rõ")


def _bond(state: dict, a: str, b: str) -> dict | None:
    edge = (((state.get("relationships") or {}).get("edges") or {}).get(a) or {}).get(b)
    if not isinstance(edge, dict):
        return None
    out = {k: int(edge.get(k, 50)) for k in pools.PSYCHOLOGY_AXES}
    if edge.get("tag"):
        out["tag"] = str(edge["tag"])[:140]
    return out


def _frame_label(frame: dict) -> str:
    spec = pools.INTERACTION_STATE_POOL.get(frame.get("state_id")) or {}
    return str(spec.get("label") or frame.get("state_id") or "").lower()


def _fill(template: str, pack: dict, **parts: Any) -> str:
    out = template
    for key, value in parts.items():
        if isinstance(value, (list, tuple)):
            value = ", ".join(_name(pack, c) for c in value)
        out = out.replace("{" + key + "}", str(value))
    return out


def detect(pack: dict, state: dict, user_text: str) -> list[dict]:
    """The probes for this turn, most important first, at most ``DIRECTOR_MAX_PROBES``.

    Each: ``{"id", "kind", "about", "ask", "facts"}``; ``about`` is the character the question is
    about (``None`` for an order relay), ``facts`` what the director answers from.
    """
    chars = pack.get("characters") or {}
    user_loc = _loc(state, "user")
    frame = continuity.get_active_frame(pack, state)
    here = presence.co_located_npcs(pack, state, user_loc)
    in_frame = [c for c in frame.get("participants") or [] if c in chars]
    text = str(user_text or "")
    action_text = name_lib.QUOTED_RE.sub(" ", text)
    named = name_lib.find_names(pack, text, list(chars))
    acted = [c for c in name_lib.find_names(pack, action_text, list(chars)) if c in here or c in in_frame]
    entities = state.get("entities") or {}
    scene = {
        "place": _place(state, user_loc),
        "present": [_name(pack, c) for c in here],
        "frame": _frame_label(frame),
        "frame_with": [_name(pack, c) for c in in_frame],
    }

    def person(cid: str) -> dict:
        ent = entities.get(cid) or {}
        return {
            "name": _name(pack, cid),
            "one_liner": str((((chars.get(cid) or {}).get("core") or {}).get("one_liner")) or "")[:140],
            "mood": ent.get("mood") or "normal",
            "at": _place(state, ent.get("location_id")),
        }

    def bonds(cid: str, others: list[str]) -> dict:
        return {_name(pack, o): b for o in others if o != cid and (b := _bond(state, cid, o))}

    found: list[dict] = []
    probes = pools.DIRECTOR_PROBES

    def add(kind: str, about: str | None, facts: dict, **parts: Any) -> None:
        if any(p["kind"] == kind and p["about"] == about for p in found):
            return
        ask = _fill(probes[kind]["ask"], pack, U=_name(pack, "user"), here=scene["place"],
                    frame=scene["frame"], **parts)
        found.append({"id": f"p{len(found) + 1}", "kind": kind, "about": about, "ask": ask, "facts": facts})

    # Someone on the way here, or named while somewhere else (not on the line with the player).
    for cid in chars:
        ent = entities.get(cid) or {}
        coming = ent.get("presence_mode") == "in_transit" and (ent.get("transit") or {}).get("to") == user_loc
        if not coming and not (cid in named and cid not in here and cid not in in_frame):
            continue
        travel = spatial.travel_time(state.get("locations") or {}, ent.get("location_id"), user_loc)
        add("arrival_into_scene", cid, {
            "who": person(cid), "scene": scene, "travel_min": travel, "on_the_way": coming,
            "bonds": bonds(cid, ["user", *here]),
        }, X=_name(pack, cid), there=("đường tới " + scene["place"]) if coming else _place(state, ent.get("location_id")))

    # A bystander next to a private moment in the same place.
    if frame.get("channel_type", "in_person") == "in_person" and frame.get("state_id") in PRIVATE_IN_PERSON and in_frame:
        for cid in here:
            if cid in in_frame:
                continue
            add("private_frame_with_bystander", cid, {
                "who": person(cid), "scene": scene, "bonds": bonds(cid, ["user", *in_frame]),
            }, X=_name(pack, cid), P=in_frame)

    # An order through a go-between: a character addressed here, with a relay verb in the message.
    go_between = next((c for c in named if c in here or c in in_frame), None)
    if go_between and _RELAY_RE.search(text[(name_lib.alias_position(pack, text, go_between) or 0):]):
        others = [c for c in named if c != go_between]
        add("order_relay", None, {
            "go_between": person(go_between), "named": [person(c) for c in others],
            "bonds": {_name(pack, go_between): bonds(go_between, ["user", *others])},
        }, A=_name(pack, go_between))

    # Characters the player acts on, and those bound to them who watch it.
    for cid in acted:
        add("acted_upon", cid, {"who": person(cid), "bonds": bonds(cid, ["user"])}, X=_name(pack, cid))
    for target in acted:
        for cid in here:
            if cid == target or cid in acted:
                continue
            b = _bond(state, cid, target) or {}
            if b.get("level", 0) >= STRONG_BOND or b.get("friction", 0) >= STRONG_FRICTION:
                add("loyalty_split", cid, {"who": person(cid), "bonds": bonds(cid, ["user", target])},
                    X=_name(pack, cid), P=_name(pack, target))

    found.sort(key=lambda p: probes[p["kind"]]["priority"])
    found = found[: pools.DIRECTOR_MAX_PROBES]
    for i, p in enumerate(found):
        p["id"] = f"p{i + 1}"
    return found


def for_payload(found: list[dict]) -> list[dict]:
    return [{"id": p["id"], "about": p["about"], "ask": p["ask"], "facts": p["facts"]} for p in found]


def parse_assessment(raw: Any, found: list[dict], pack: dict) -> tuple[list[dict], list[str]]:
    """Check ``direction.assessment`` against the probes asked. Returns ``(rows, dropped)``."""
    chars = pack.get("characters") or {}
    asked = {p["id"]: p for p in found}
    rows: list[dict] = []
    dropped: list[str] = []
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            continue
        probe = asked.get(item.get("probe"))
        if not probe:
            dropped.append(f"assessment: probe lạ '{item.get('probe')}'")
            continue
        actor = item.get("actor") if item.get("actor") in chars else probe["about"]
        if actor not in chars:
            dropped.append(f"assessment {probe['id']}: thiếu actor")
            continue
        stance = []
        for s in item.get("stance") or []:
            if isinstance(s, dict) and (s.get("toward") == "user" or s.get("toward") in chars) and s.get("stance") in pools.PROBE_STANCES:
                stance.append({"toward": s["toward"], "stance": s["stance"]})
        leaning = item.get("leaning")
        rows.append({
            "probe": probe["id"], "kind": probe["kind"], "actor": actor,
            "aware": item.get("aware") if item.get("aware") in pools.PROBE_AWARENESS else "unaware",
            "stance": stance,
            "leaning": leaning if leaning in pools.STEP_ACTIONS or leaning == "none" else "none",
        })
    for p in found:
        if not any(r["probe"] == p["id"] for r in rows):
            dropped.append(f"assessment: {p['id']} ({p['kind']}) chưa được trả lời")
    return rows, dropped


_AWARE_TEXT = {"sees": "thấy tận mắt", "hears": "chỉ nghe thấy", "told": "được kể lại"}


def perception(pack: dict, state: dict, found: list[dict], rows: list[dict], step: dict) -> str | None:
    """What the step's actor perceives on stage, for the writer: a fact, never an attitude."""
    actor = step.get("actor")
    for row in rows:
        if row["actor"] != actor or row["aware"] == "unaware":
            continue
        probe = next((p for p in found if p["id"] == row["probe"]), None)
        if not probe:
            continue
        scene = (probe["facts"] or {}).get("scene") or {}
        with_ = ", ".join(scene.get("frame_with") or [])
        user = _name(pack, "user")
        doing = f"; {with_} và {user} đang trong cảnh {scene['frame']}" if with_ and scene.get("frame") else ""
        if row["kind"] == "arrival_into_scene" and step.get("location") == _loc(state, "user"):
            others = [n for n in scene.get("present") or [] if n != _name(pack, actor)]
            return f"Lúc {_name(pack, actor)} tới {scene.get('place')}: ở đó có {', '.join([user, *others])}{doing}."
        if row["kind"] == "private_frame_with_bystander":
            return f"{_name(pack, actor)} {_AWARE_TEXT[row['aware']]} việc đang diễn ra{doing}."
    return None
