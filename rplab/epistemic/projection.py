"""Dual-stage viewpoint projection (User vs Witness) and continuity-aware responder selection."""

from __future__ import annotations

import copy
import re

from rplab.domains import pools, presence
from rplab.domains.constants import NARRATOR
from rplab.pipeline import stage2_responder as responder
from . import continuity
from rplab.text.names import QUOTED_RE
from rplab.text import names
from rplab.text import vi_lexicon as lex

_NPC_WHISPER_RE = re.compile(r"\b(?:thì thầm|nói (?:rất )?nhỏ|nói khẽ|nói thầm|nói riêng|ghé tai|kề tai|rỉ tai|lí nhí)\b", re.I)
_NPC_THOUGHT_RE = re.compile(r"\b(?:nghĩ thầm|thầm nghĩ|tự nhủ|trong đầu)\b", re.I)
_QUOTED_RE = QUOTED_RE


# Clauses of a texting character's narration that stay with them: the message itself (typing, reading,
# the screen), anything done in secret, and what goes on inside their head.
_ABOUT_MESSAGE_RE = re.compile(
    r"\b(?:tin\s+nhắn|dòng\s+(?:tin|chữ)|nhắn|gõ|màn\s+hình|bàn\s+phím|đáp\s+trả|trả\s+lời|phản\s+hồi|gửi|đọc|"
    r"tấm\s+(?:hình|ảnh)|chat|rep|thông\s+báo)\b", re.I)
_IN_SECRET_RE = re.compile(
    r"\b(?:lén|kín\s+đáo|giấu|vụng\s+trộm|bí\s+mật|tránh\s+(?:tầm\s+mắt|ánh\s+mắt)|để\s+ý|phát\s+hiện|nhận\s+ra)\b", re.I)
_INNER_RE = re.compile(r"\b(?:nghĩ|thầm|trong\s+(?:lòng|đầu|bụng)|cảm\s+(?:giác|thấy|nhận)|thấy|nhớ)\b", re.I)
_REASON_RE = re.compile(r"\s+(?:vì|do|bởi|để|như\s+thể|như\s+đang|như\s+muốn)\s+", re.I)
_QUOTE_MARK_RE = re.compile(r"[\"“”]")


def seen_from_beside(pack: dict, text: str, others: list[str]) -> str:
    """What people standing beside someone on the phone see them do: the plain physical clauses of the
    narration. Never the message, who it goes to (``others``), a reason, a thought or a quoted word."""
    aliases = [a for pid in others for a in names.person_aliases(pack, pid)]
    other_end = re.compile(r"(?<!\w)(?:" + "|".join(map(re.escape, aliases)) + r")(?!\w)", re.I) if aliases else None
    out: list[str] = []
    for line in str(text or "").splitlines():
        if line.lstrip().startswith(">"):
            continue
        for part in names.NARRATED_RE.findall(line):
            for sentence in re.split(r"(?<=[.!?…])\s+", part.strip("* ")):
                if _IN_SECRET_RE.search(sentence):
                    continue
                clauses = []
                for clause in re.split(r"[,;:]", sentence):
                    clause = _REASON_RE.split(clause.strip(" .!?…"), maxsplit=1)[0].strip()
                    if clause and not (
                        _QUOTE_MARK_RE.search(clause) or _ABOUT_MESSAGE_RE.search(clause) or _INNER_RE.search(clause)
                        or (other_end and other_end.search(clause))
                    ):
                        clauses.append(clause)
                if clauses:
                    out.append(", ".join(clauses))
    return ". ".join(s[:1].upper() + s[1:] for s in out)


def describe_texting(pack: dict, ev: dict) -> dict:
    """Give a character's phone message its ``observer_view``: what those beside them see meanwhile."""
    if (
        ev.get("delivery_state") in ("remote_dm", "remote_group") and ev.get("observers")
        and ev.get("actor_id") in (pack.get("characters") or {}) and "observer_view" not in ev
    ):
        others = [w for w in ev.get("witnesses") or [] if isinstance(w, str) and w != ev["actor_id"]]
        ev["observer_view"] = seen_from_beside(pack, ev.get("text"), others)
    return ev


def sanitize_legacy_history_witnesses(pack: dict, state: dict, history: list[dict]) -> bool:
    """Retroactively narrow witnesses on untagged V2 turns (whispers / DMs) to prevent secret leaks."""
    if not isinstance(history, list) or not history:
        return False
    chars = (pack or {}).get("characters") or {}
    all_cids = list(chars.keys())
    if not all_cids:
        return False

    changed = False
    sticky_whisper_partner: str | None = None

    for msg in history:
        if not isinstance(msg, dict) or msg.get("in_context") is False:
            continue
        speaker = msg.get("speaker")
        content = str(msg.get("content") or "")
        events = msg.get("events")
        dstate = msg.get("delivery_state")

        if dstate is not None or (isinstance(events, list) and events):
            for ev in events if isinstance(events, list) else []:
                if isinstance(ev, dict):
                    describe_texting(pack, ev)  # messages saved before observer_view existed
            # Sync sticky state across already-tagged turns and move on
            if dstate == "private_whisper":
                w_npcs = [w for w in (msg.get("witnesses") or []) if w in chars]
                sticky_whisper_partner = w_npcs[0] if len(w_npcs) == 1 else None
            elif dstate == "public_room":
                sticky_whisper_partner = None
            continue

        # Legacy untagged turn (`delivery_state is None` and no `events`)
        is_dm = ("[dm_text]" in content) or (msg.get("channel_type") == "dm_text")
        if is_dm:
            sticky_whisper_partner = None
            partner = speaker if speaker in chars else continuity.resolve_dm_recipient(pack, content, all_cids)
            if not partner:
                w_cids = [w for w in (msg.get("witnesses") or []) if w in chars]
                if len(w_cids) == 1:
                    partner = w_cids[0]
                else:
                    found = names.find_names(pack, names.strip_quotes(content), all_cids)
                    partner = found[0] if found else None
            if partner:
                msg["delivery_state"] = "remote_dm"
                msg["channel_type"] = "dm_text"
                msg["witnesses"] = ["user", partner]
                msg["observers"] = []
                changed = True
            continue

        unquoted = names.strip_quotes(content)
        if speaker == "user":
            if lex.WHISPER_RE.search(unquoted):
                vocs = continuity.resolve_vocative_addressees(pack, content, all_cids)
                names_unq = names.find_names(pack, unquoted, all_cids)
                targets = vocs or names_unq
                if targets:
                    t_id = targets[0]
                    sticky_whisper_partner = t_id
                    prev_wit = [w for w in (msg.get("witnesses") or []) if w in chars and w != t_id]
                    msg["delivery_state"] = "private_whisper"
                    msg["witnesses"] = ["user", t_id]
                    msg["observers"] = prev_wit
                    changed = True
                    continue
            if sticky_whisper_partner:
                other_vocs = [c for c in continuity.resolve_vocative_addressees(pack, content, all_cids) if c != sticky_whisper_partner]
                other_unq = [c for c in names.find_names(pack, unquoted, all_cids) if c != sticky_whisper_partner]
                exits = (
                    bool(lex.PUBLIC_EXIT_RE.search(unquoted))
                    or continuity.has_collective_address(content)
                    or bool(other_vocs)
                    or bool(other_unq)
                )
                if exits:
                    sticky_whisper_partner = None
                else:
                    prev_wit = [w for w in (msg.get("witnesses") or []) if w in chars and w != sticky_whisper_partner]
                    msg["delivery_state"] = "private_whisper"
                    msg["witnesses"] = ["user", sticky_whisper_partner]
                    msg["observers"] = prev_wit
                    changed = True
                    continue
        elif speaker in chars:
            if sticky_whisper_partner == speaker and not lex.PUBLIC_EXIT_RE.search(unquoted):
                prev_wit = [w for w in (msg.get("witnesses") or []) if w in chars and w != speaker]
                msg["delivery_state"] = "private_whisper"
                msg["witnesses"] = ["user", speaker]
                msg["observers"] = prev_wit
                changed = True
            else:
                sticky_whisper_partner = None

    return changed


_GESTURE_RE = re.compile(r"\*([^*\n]+)\*")


def _seen_gesture(ev: dict, dstate: str) -> str:
    """What someone nearby sees of a private exchange. On the phone: ``observer_view``, filtered when the
    message was saved. For states whose secrecy is about words (a whisper, a note): the actor's first
    gesture, short, never anything inside quotes."""
    if ev.get("observer_view"):
        return f"(Thấy: {ev['observer_view']}.)"
    if not (pools.INTERACTION_STATE_POOL.get(dstate) or {}).get("observers_see_actions"):
        return ""
    m = _GESTURE_RE.search(str(ev.get("text") or ""))
    if not m:
        return ""
    first = re.split(r"(?<=[.!?…])\s|[,;:]", m.group(1).strip(), maxsplit=1)[0].strip(" .")
    words = first.split()
    if not words or len(words) > 14 or any(q in first for q in ('"', "“", "”")):
        return ""
    return f"(Thấy: {first}.)"


def project_history(
    history: list[dict],
    viewers: list[str] | tuple[str, ...],
    *,
    perspective: str = "witness",
) -> list[dict]:
    """Project conversation history strictly to what `viewers` are authorized to know.

    - perspective="user": returns user-visible turns (for Stage 1 Logic/Continuity) annotated
      with delivery_state metadata and zero hidden NPC thoughts/secrets.
    - perspective="witness": returns ONLY events jointly witnessed by every viewer in `viewers`,
      replacing hidden events with neutral observer cues where applicable (0% secret leak).

    An entry made of cues alone carries ``glimpse``: something happened in front of the viewers but none
    of it was said to them, so it is never the message to answer. The same cue from the same person is
    written once, not once per text they send.
    """
    viewer_set = {v for v in (viewers or []) if isinstance(v, str) and v}
    projected: list[dict] = []
    last_cue: dict[str, str] = {}

    for msg in history or []:
        if not isinstance(msg, dict) or msg.get("in_context") is False:
            continue
        author = msg.get("speaker")
        if not isinstance(author, str) or not author:
            continue

        events = msg.get("events")
        if perspective == "user":
            if isinstance(events, list) and events:
                pieces = []
                for ev in events:
                    if not isinstance(ev, dict) or not isinstance(ev.get("text"), str):
                        continue
                    actor = ev.get("actor_id") or author
                    dstate = ev.get("delivery_state") or ev.get("kind") or "public_room"
                    witnesses = ev.get("witnesses") or []
                    if actor != "user" and (dstate == "inner_thought" or ev.get("kind") == "thought"):
                        continue
                    if actor != "user" and "user" not in witnesses:
                        continue
                    if dstate in ("private_whisper", "subgroup_aside", "written_note", "screen_share"):
                        targets = [w for w in witnesses if w != "user" and w != actor]
                        tag = f"[{dstate}: {','.join(targets)}]" if targets else f"[{dstate}]"
                        pieces.append(f"{tag} {ev['text']}")
                    else:
                        pieces.append(ev["text"])
                content = " ".join(pieces).strip()
            else:
                content = str(msg.get("content") or "").strip() if author == "user" or "user" in (msg.get("witnesses") or ["user"]) else ""
            if content:
                projected.append(_player_meta(msg, {"speaker": author, "content": content, "turn_id": msg.get("turn_id")}))
            continue

        # Witness perspective (Stage 2 & Writer)
        if not viewer_set:
            continue
        visible_parts: list[tuple[str, str]] = []
        scene: dict = {}
        heard = False
        if isinstance(events, list) and events:
            pieces = []
            for ev in events:
                if not isinstance(ev, dict) or not isinstance(ev.get("text"), str):
                    continue
                actor = ev.get("actor_id") or author
                dstate = ev.get("delivery_state") or ""
                if dstate == "inner_thought" or ev.get("kind") == "thought":
                    if viewer_set == {actor}:
                        pieces.append(ev["text"])
                        visible_parts.append(("inner_thought", ev["text"]))
                    continue
                witnesses = ev.get("witnesses") or []
                observers = ev.get("observers") or []
                if all(v == actor or v in witnesses for v in viewer_set):
                    heard = True
                    last_cue.pop(actor, None)
                    pieces.append(ev["text"])
                    visible_parts.append((dstate, ev["text"]))
                    # A phone message never tells where its sender is.
                    if not scene and ev.get("location_id") and not _is_remote(dstate):
                        scene = {"location_id": ev["location_id"], "clock": ev.get("clock")}
                elif viewer_set.issubset(set(witnesses) | set(observers)):
                    stock = ev.get("observer_cue") or (pools.INTERACTION_STATE_POOL.get(dstate) or {}).get("observer_cue")
                    seen = _seen_gesture(ev, dstate)
                    cue = " ".join(x for x in (None if last_cue.get(actor) == stock else stock, seen) if x)
                    last_cue[actor] = stock
                    if cue:
                        pieces.append(cue)
                        visible_parts.append(("", cue))
            content = " ".join(pieces).strip()
        else:
            witnesses = msg.get("witnesses")
            heard = isinstance(witnesses, list) and viewer_set.issubset(set(witnesses))
            content = str(msg.get("content") or "").strip() if heard else ""

        if content:
            entry = {"speaker": author, "content": content}
            if not heard and all(state != "inner_thought" for state, _ in visible_parts):
                entry["glimpse"] = True
            if visible_parts:
                entry["visible_parts"] = visible_parts
            elif msg.get("channel_type"):
                entry["channel_type"] = msg["channel_type"]
            if msg.get("turn_id") is not None:
                entry["turn_id"] = msg.get("turn_id")
            if scene:
                entry["scene"] = scene
            projected.append(_player_meta(msg, entry))

    return projected


def last_heard(history: list[dict], viewer: str) -> dict | None:
    """The newest message from someone else that reached ``viewer`` itself, not only a glimpse of it."""
    for msg in reversed(history or []):
        if isinstance(msg, dict) and msg.get("speaker") not in (None, viewer):
            seen = project_history([msg], [viewer], perspective="witness")
            if seen and not seen[0].get("glimpse"):
                return msg
    return None


def unanswered_line(history: list[dict]) -> dict | None:
    """The player's newest message, when it says something and no character has put in a word since:
    a gesture is a reaction, the question is still open."""
    for msg in reversed(history or []):
        if not isinstance(msg, dict) or msg.get("glimpse") or msg.get("speaker") == NARRATOR:
            continue
        words = names.has_words(msg.get("content"))
        if msg.get("speaker") == "user":
            return msg if words else None
        if words:
            return None
    return None


def _is_remote(delivery_state: str) -> bool:
    return (pools.INTERACTION_STATE_POOL.get(delivery_state) or {}).get("channel", "in_person") != "in_person"


def _player_meta(msg: dict, entry: dict) -> dict:
    """Carry the player's own signals on a visible message: the message they quoted, their 1-5 rating."""
    if isinstance(msg.get("reply_to"), dict):
        entry["reply_to"] = msg["reply_to"]
    if msg.get("reaction") in (1, 2, 3, 4, 5):
        entry["reaction"] = msg["reaction"]
    return entry


def build_npc_reply_events(
    pack: dict,
    state: dict,
    speaker_id: str,
    text: str,
    active_frame: dict | None = None,
    *,
    clock: dict | None = None,
    addressees: list[str] | tuple[str, ...] = (),
) -> list[dict]:
    """Create 1+ properly scoped NPC events preserving per-segment delivery_state, witnesses, and observers.

    ``addressees`` = who the beat is for when the engine already knows (a director step's targets)."""
    st = presence.ensure_v3_state(pack, state)
    frame = active_frame or continuity.get_active_frame(pack, st)
    segments = responder.segment_npc_reply_delivery(pack, st, speaker_id, text, frame, addressees=addressees)
    ent = (st.get("entities") or {}).get(speaker_id) or {}
    clk = copy.deepcopy(clock or st.get("clock") or {})
    events: list[dict] = []
    for seg in segments:
        dstate = seg["delivery_state"]
        targets = list(seg.get("target_ids") or [])
        witnesses, observers, cue = continuity.compute_reception(
            pack, st, dstate, speaker_id, targets, barrier_id=frame.get("barrier_id"),
        )
        spec = pools.INTERACTION_STATE_POOL.get(dstate) or pools.INTERACTION_STATE_POOL["public_room"]
        events.append(describe_texting(pack, {
            "actor_id": speaker_id,
            "kind": spec["legacy_kind"],
            "delivery_state": dstate,
            "text": str(seg.get("text") or "").strip(),
            "location_id": ent.get("location_id"),
            "sub_zone": ent.get("sub_zone", "main_area"),
            "clock": copy.deepcopy(clk),
            "witnesses": witnesses,
            "observers": observers,
            **({"observer_cue": cue} if cue else {}),
            **({"target_id": targets[0]} if len(targets) == 1 else {}),
            **({"target_ids": targets} if targets else {}),
        }))
    return events


def build_npc_reply_event(
    pack: dict,
    state: dict,
    speaker_id: str,
    text: str,
    active_frame: dict | None = None,
    *,
    clock: dict | None = None,
) -> dict:
    """Create a properly scoped single/dominant NPC event preserving delivery_state, witnesses, and observers."""
    events = build_npc_reply_events(pack, state, speaker_id, text, active_frame, clock=clock)
    non_thought = [e for e in events if e.get("delivery_state") != "inner_thought"]
    return non_thought[-1] if non_thought else events[-1]


def select_responder(
    pack: dict,
    state: dict,
    history: list[dict],
    stage1_result: dict,
    *,
    directed_speaker: str | None = None,
    directed_probs: dict[str, float] | None = None,
    suggested_actions: dict[str, str] | None = None,
    force: str | None = None,
    chain_max: int = 2,
    source: str = "user",
    momentum: list[str] | None = None,
) -> dict:
    """Select Stage 2 responder and follow-up handoff queue strictly among valid role candidates."""
    return responder.select_responders(
        pack,
        state,
        history,
        stage1_result,
        directed_speaker=directed_speaker,
        directed_probs=directed_probs,
        suggested_actions=suggested_actions,
        force=force,
        chain_max=chain_max,
        source=source,
        momentum=momentum,
    )
