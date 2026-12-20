"""Where the scene of the player's message takes place: around the player, or cut to another place.

The player steers the camera in plain words ("Cắt cảnh sang căn tin", "Dưới sân, Bình đang…",
"quay lại chỗ tôi"). Wording that plainly sets the scene elsewhere decides; otherwise Logic names one place
in its ``camera`` field and the engine checks it. Only then does the engine work out who witnesses the
message and who may answer. Naming someone who is elsewhere never
moves the camera by itself: "tôi dọn bàn của Hiển" happens at the player's desk, not where Hiển is.

A cut holds until the player comes back: ``state["camera"]`` is ``{"location_id", "by"}`` while the
scene is away from the player and absent otherwise, so saved states, undo and redo carry it along.
"""

from __future__ import annotations

import re
from typing import Any

from rplab.domains import presence, spatial
from rplab.domains.location_tracker import known_destination, split_actor_clauses
from rplab.domains.places import resolve_location_mention
from rplab.epistemic import segments as msg_segments
from rplab.text import names
from rplab.text import vi_lexicon as lex

PLAYER = "player"  # read_narration: the sentence happens around the player
_SENTENCE_RE = re.compile(r"[^.!?…\n]+[.!?…]*")
_JOIN_RE = re.compile(r"^\s*(?:,|và|với|cùng|cùng\s+với|lẫn)\s*", re.I)


def _loc_of(state: dict, who: str) -> str | None:
    return ((state.get("entities") or {}).get(who) or {}).get("location_id")


def current(state: dict) -> str | None:
    """The place the scene was cut to, or ``None`` while it is with the player."""
    cam = state.get("camera")
    lid = cam.get("location_id") if isinstance(cam, dict) else None
    if not isinstance(lid, str) or lid not in (state.get("locations") or {}) or lid == _loc_of(state, "user"):
        return None
    return lid


def point(state: dict, location_id: str | None, by: str = "command") -> str | None:
    """Put the camera at ``location_id``; the player's own place (or ``None``) brings it back."""
    if location_id and location_id in (state.get("locations") or {}) and location_id != _loc_of(state, "user"):
        state["camera"] = {"location_id": location_id, "by": by}
        return location_id
    state.pop("camera", None)
    return None


def look_at(state: dict, location_id: str | None) -> str | None:
    """The player asks for a place outright (``/goto``): the next turns, "continue" included, play there."""
    cut = point(state, location_id)
    state.setdefault("v3_turn_queue", {})["scene_location_id"] = cut or _loc_of(state, "user")
    return cut


def find_target(pack: dict, state: dict, phrase: str) -> str | None:
    """The place a phrase points at: a person's place ("chỗ Hiển") or a place by name."""
    return known_destination(pack, state, phrase, actor="user")


def _subjects(pack: dict, body: str) -> list[str]:
    """Characters the sentence opens with: "Hiển với Bình đang…" -> both, "Ánh kể chuyện Hiển" -> Ánh."""
    rest, out = body, []
    while True:
        hit = None
        for cid in pack.get("characters") or {}:
            for alias in names.char_aliases(pack, cid):
                m = re.match(re.escape(alias) + r"(?!\w)", rest, re.I)
                if m and (hit is None or m.end() > hit[1]):
                    hit = (cid, m.end())
        if not hit:
            return out
        if hit[0] not in out:
            out.append(hit[0])
        rest = rest[hit[1]:]
        join = _JOIN_RE.match(rest)
        if not join:
            return out
        rest = lex.CAMERA_OPENER_RE.sub("", rest[join.end():])


def _command(pack: dict, state: dict, sentence: str) -> str | None:
    """An explicit cut: "cắt cảnh sang căn tin", "cho xem Hiển đang làm gì", "quay lại chỗ tôi"."""
    start = sentence.strip(" \t*_-–—>,")
    m = lex.CAMERA_COMMAND_RE.search(sentence) or lex.CAMERA_ASK_RE.match(start) or (
        lex.CAMERA_RETURN_RE.match(start) if current(state) else None
    )
    if not m:
        return None
    if lex.CAMERA_HOME_RE.search(m.group(0)):
        return PLAYER
    target = find_target(pack, state, m.group(1))
    return PLAYER if target and target == _loc_of(state, "user") else target


def _narrow(state: dict, place: str, others: list[str | None]) -> str:
    """"Bên ký túc xá, Tuấn…" names the building; the scene is in the room there that Tuấn is in."""
    return next((lid for lid in others if lid and lid != place and place in spatial.ancestors(state["locations"], lid)), place)


def _read_clause(pack: dict, state: dict, clause: str, sentence: str, with_player: set[str]) -> tuple[str | None, bool]:
    """Where one clause happens, and whether its wording leaves no doubt."""
    here = _loc_of(state, "user")
    body = lex.CAMERA_OPENER_RE.sub("", clause.strip(" \t*_-–—>"))
    place = None
    locative = lex.CAMERA_LOCATIVE_RE.match(body)
    if locative:
        place = resolve_location_mention(state.get("locations") or {}, locative.group(1), pack=pack)
        body = lex.CAMERA_OPENER_RE.sub("", body[locative.end():].lstrip(" ,:;"))
    if lex.PLAYER_SUBJECT_RE.match(body):
        return PLAYER, True
    actors = _subjects(pack, body)
    if place:
        place = _narrow(state, place, [_loc_of(state, a) for a in actors])
        return (PLAYER if place == here else place), True
    if not actors:
        return None, False
    if any(_loc_of(state, a) == here for a in actors):
        return PLAYER, True
    at = next((lid for a in actors if (lid := _loc_of(state, a))), None)
    # A sentence that also involves the player (a text, a call) stays with the player. Someone who walks out of
    # the player's scene is seen leaving it, unless they walk into a scene with somebody else there.
    if lex.PLAYER_PRONOUN_RE.search(clause):
        return None, False
    others = names.find_names(pack, sentence, [c for c in pack.get("characters") or {} if c not in actors])
    if set(actors) <= with_player and not any(_loc_of(state, c) == at for c in others):
        return None, False
    return at, not (lex.ABSENCE_VIEW_RE.search(clause) or lex.REMOTE_CUE_RE.search(sentence))


def _read_sentence(pack: dict, state: dict, sentence: str, with_player: set[str]) -> tuple[str | None, bool]:
    """One sentence. A place named in any clause ("tôi ngủ, trong khi đó ở căn tin…") is a cut; someone absent
    only is when nothing in the sentence happens around the player."""
    if sentence.rstrip().endswith("?"):
        return None, False
    ordered = _command(pack, state, sentence)
    if ordered:
        return ordered, True
    halves = re.split(r"\bthì\b", sentence, maxsplit=1, flags=re.I) if lex.MEANWHILE_RE.match(sentence) else [sentence]
    clauses = [c for half in halves for c in split_actor_clauses(pack, half)]
    read = [(c, *_read_clause(pack, state, c, sentence, with_player)) for c in clauses]
    at_player = any(where == PLAYER for _, where, _ in read)
    for clause, where, sure in read:
        if where and where != PLAYER and (sure or not at_player):
            # "Vy cười ngoài bãi, tôi cũng cười": with the player in the same sentence only a named place is certain.
            where = _narrow(state, where, [other for _, other, _ in read if other != PLAYER])
            return where, sure and (not at_player or _opens_with_place(clause))
    return (PLAYER, True) if at_player else (None, False)


def _opens_with_place(clause: str) -> bool:
    return bool(lex.CAMERA_LOCATIVE_RE.match(lex.CAMERA_OPENER_RE.sub("", clause.strip(" \t*_-–—>"))))


def _read(pack: dict, state: dict, text: str, with_player: set[str] | None) -> tuple[str | None, bool]:
    narration = names.strip_quotes(text)
    if not narration.strip(" *_\n\t.,:;!?…-–—"):
        return (PLAYER, True) if str(text or "").strip() else (None, False)  # spoken words only: the player is talking
    verdict: tuple[str | None, bool] = (None, False)
    for m in _SENTENCE_RE.finditer(narration.replace("*", "\n")):
        read = _read_sentence(pack, state, m.group(0), with_player or set())
        verdict = read if read[0] else verdict
    return verdict


def read_narration(pack: dict, state: dict, text: str, *, with_player: set[str] | None = None) -> str | None:
    """The place the narration puts the scene at, ``PLAYER``, or ``None`` when the wording does not say.

    ``with_player``: who stood next to the player before this message's movements."""
    return _read(pack, state, text, with_player)[0]


def ordered_cut(pack: dict, state: dict, text: str) -> str | None:
    """The explicit cut in the narration, if any: the player's order stands whatever Logic read."""
    found = [_command(pack, state, m.group(0)) for m in _SENTENCE_RE.finditer(names.strip_quotes(text).replace("*", "\n"))]
    return next((f for f in reversed(found) if f), None)


def _grounded(pack: dict, state: dict, text: str, location_id: str) -> bool:
    """A place Logic cut to must be in the player's words: the place itself, or someone who is there."""
    narration = names.strip_quotes(text)
    if resolve_location_mention(state.get("locations") or {}, narration, pack=pack) == location_id:
        return True
    there = presence.co_located_npcs(pack, state, location_id)
    if names.find_names(pack, narration, there):
        return True
    words = {w for w in re.findall(r"\w+", str((state["locations"][location_id] or {}).get("name") or "").casefold()) if len(w) >= 3}
    return len(words & set(re.findall(r"\w+", narration.casefold()))) >= 2


def decide(
    pack: dict, state: dict, text: str, *,
    explicit: str | None = None, logic: Any = None, user_from: str | None = None, with_player: set[str] | None = None,
    in_room: bool = True,
) -> dict[str, Any]:
    """Pick the scene of this message and keep it in ``state["camera"]``.

    Order: an explicit place (API), an explicit cut in the text, wording that plainly plays elsewhere, Logic's
    reading, the rest of the wording, and otherwise the scene stays where it was. A message that is only a text, a call or a thought
    (``in_room`` false) is the player's own. Returns ``{"location_id", "by", "cut"}``; ``cut`` is true
    when the scene is away from the player. Call it after the message's movements are applied;
    ``user_from`` is the place the player left in this message."""
    locations = state.get("locations") or {}
    here = _loc_of(state, "user")
    before = current(state)

    def done(place: str | None, by: str) -> dict[str, Any]:
        cut = point(state, None if place in (None, PLAYER) else place, by)
        return {"location_id": cut or here, "by": by, "cut": bool(cut)}

    if explicit in locations:
        return done(explicit, "command")
    ordered = ordered_cut(pack, state, text)
    if ordered:
        return done(ordered, "narration")
    read, sure = _read(pack, state, text, with_player)
    if sure and read != PLAYER:
        return done(read, "narration")
    if not in_room:
        return done(PLAYER, "channel")
    if isinstance(logic, str) and logic.strip():
        place = logic.strip()
        place = _loc_of(state, place) if place in (pack.get("characters") or {}) or place == "user" else place
        if place == here and (read == PLAYER or not before or _grounded(pack, state, text, here)):
            return done(PLAYER, "logic")
        if place in locations and place != user_from and (place == before or _grounded(pack, state, text, place)):
            return done(place, "logic")
    if read:
        return done(read, "narration")
    if user_from:
        return done(PLAYER, "moved")
    return done(before, "kept")


def split_events(pack: dict, state: dict, events: list[dict], *, with_player: set[str] | None = None) -> list[dict]:
    """When a message starts around the player and then cuts away, its first part stays with the player.

    "*Tôi gục xuống bàn.* *Trong lúc đó, ở căn tin…*" read as one room event would hand the first
    sentence to the people in the canteen. Only leading parts that clearly are the player's are split."""
    out: list[dict] = []
    for ev in events:
        text = str(ev.get("text") or "")
        segs = msg_segments.split(text) if ev.get("delivery_state") == "public_room" else []
        own = 0
        for seg in segs:
            if read_narration(pack, state, seg["text"], with_player=with_player) != PLAYER:
                break
            own += 1
        if 0 < own < len(segs):
            cut_at = segs[own]["start"]
            out.append({**ev, "text": text[:cut_at].strip(), "at_player": True})
            out.append({**ev, "text": text[cut_at:].strip()})
        else:
            out.append({**ev, **({"at_player": True} if segs and own == len(segs) and len(events) > 1 else {})})
    return out
