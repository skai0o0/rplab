"""Dual-stage viewpoint projection (User vs Witness) and continuity-aware responder selection."""

from __future__ import annotations

import copy
import re

from . import continuity, pools, presence, responder

_NPC_WHISPER_RE = re.compile(r"\b(?:thì thầm|nói (?:rất )?nhỏ|nói khẽ|nói thầm|nói riêng|ghé tai|kề tai|rỉ tai|lí nhí)\b", re.I)
_NPC_THOUGHT_RE = re.compile(r"\b(?:nghĩ thầm|thầm nghĩ|tự nhủ|trong đầu)\b", re.I)
_QUOTED_RE = re.compile(r'“[^”]*”|"[^"]*"|‘[^’]*’|\'[^\']*\'')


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
    """
    viewer_set = {v for v in (viewers or []) if isinstance(v, str) and v}
    projected: list[dict] = []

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
                projected.append({"speaker": author, "content": content, "turn_id": msg.get("turn_id")})
            continue

        # Witness perspective (Stage 2 & Writer)
        if not viewer_set:
            continue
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
                    continue
                witnesses = ev.get("witnesses") or []
                observers = ev.get("observers") or []
                if all(v == actor or v in witnesses for v in viewer_set):
                    pieces.append(ev["text"])
                elif viewer_set.issubset(set(witnesses) | set(observers)):
                    cue = ev.get("observer_cue") or (pools.INTERACTION_STATE_POOL.get(dstate) or {}).get("observer_cue")
                    if cue:
                        pieces.append(cue)
            content = " ".join(pieces).strip()
        else:
            witnesses = msg.get("witnesses")
            if isinstance(witnesses, list) and viewer_set.issubset(set(witnesses)):
                content = str(msg.get("content") or "").strip()
            else:
                content = ""

        if content:
            entry = {"speaker": author, "content": content}
            if msg.get("turn_id") is not None:
                entry["turn_id"] = msg.get("turn_id")
            projected.append(entry)

    return projected


def build_npc_reply_event(
    pack: dict,
    state: dict,
    speaker_id: str,
    text: str,
    active_frame: dict | None = None,
    *,
    clock: dict | None = None,
) -> dict:
    """Create a properly scoped NPC event preserving delivery_state, witnesses, and observers."""
    st = presence.ensure_v3_state(pack, state)
    frame = active_frame or continuity.get_active_frame(pack, st)
    dstate, targets = responder.detect_npc_reply_delivery(pack, st, speaker_id, text, frame)

    witnesses, observers, cue = continuity.compute_reception(
        pack, st, dstate, speaker_id, targets, barrier_id=frame.get("barrier_id"),
    )
    spec = pools.INTERACTION_STATE_POOL.get(dstate) or pools.INTERACTION_STATE_POOL["public_room"]
    ent = (st.get("entities") or {}).get(speaker_id) or {}
    return {
        "actor_id": speaker_id,
        "kind": spec["legacy_kind"],
        "delivery_state": dstate,
        "text": str(text or "").strip(),
        "location_id": ent.get("location_id"),
        "sub_zone": ent.get("sub_zone", "main_area"),
        "clock": copy.deepcopy(clock or st.get("clock") or {}),
        "witnesses": witnesses,
        "observers": observers,
        **({"observer_cue": cue} if cue else {}),
        **({"target_id": "user"} if dstate in ("private_whisper", "remote_dm", "voice_call") else {}),
    }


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
    )
