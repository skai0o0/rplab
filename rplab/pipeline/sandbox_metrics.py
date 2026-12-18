"""How much of a played session happens between characters rather than around the player.

Reads saved sessions only (the database is opened read-only) and counts, from each message's events
and the director's record in ``v3_meta``:

- who each character's message was for: the player, another character, or the room at large;
- the director's steps: aimed at another character, and started by someone the player did not address;
- bond changes, toward the player or toward another character;
- private exchanges between characters (whispers, calls, texts the player is not part of);
- the player's 1-5 ratings, per kind of message.

Usage:
    python -m rplab.pipeline.sandbox_metrics                      # every session in RPLAB_DB / data/rplab.db
    python -m rplab.pipeline.sandbox_metrics --db /path/rplab.db --since 2026-12-15 --json

Standard library only, so it also runs on a server from a pipe:
    ssh vietrp-server 'python3 - --db /opt/rplab/data/rplab.db' < rplab/pipeline/sandbox_metrics.py
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import sqlite3
import sys
from pathlib import Path
from typing import Any

PRIVATE_STATES = ("private_whisper", "subgroup_aside", "remote_dm", "voice_call", "video_call", "written_note", "nonverbal_signal")
KINDS = ("player", "npc", "room", "unknown")


def _content_sig(content: str) -> str:
    """The fingerprint ``rplab.storage.db.content_sig`` keeps with a rating (a rating counts while the text is unchanged)."""
    return hashlib.sha1(str(content or "").strip().encode("utf-8")).hexdigest()[:16]


def _audience(msg: dict) -> str:
    """Who a character's message was for: 'player', 'npc' (other characters only), 'room', or
    'unknown' for messages from before the engine recorded it.

    The director's step says it best; then the targets of the message's own events (a whisper, a
    call); then whom the engine aimed the reply at (``reaction_toward``)."""
    if not (msg.get("v3_meta") or msg.get("events") or msg.get("director")):
        return "unknown"
    beat = (msg.get("v3_meta") or {}).get("director_beat") or {}
    targets: list[str] = list(beat.get("targets") or [])
    if not targets:
        for ev in msg.get("events") or []:
            if isinstance(ev, dict) and ev.get("delivery_state") != "inner_thought":
                targets += [t for t in ev.get("target_ids") or [] if t != ev.get("actor_id")]
    if not targets:
        toward = (msg.get("director") or {}).get("reaction_toward")
        targets = [toward] if isinstance(toward, str) and toward and toward != msg.get("speaker") else []
    if "user" in targets:
        return "player"
    return "npc" if targets else "room"


def session_metrics(pack: dict, history: list[dict], ratings: dict | None = None) -> dict[str, Any]:
    """Counts for one session. ``pack`` gives the character ids; ``history`` is the saved message list;
    ``ratings`` is {turn_id: (content_sig, level)} from the ``message_reactions`` table."""
    chars = set((pack or {}).get("characters") or {})
    out: dict[str, Any] = {
        "player_turns": 0, "npc_messages": 0, "directed_turns": 0,
        "audience": dict.fromkeys(KINDS, 0),
        "steps": 0, "steps_to_npc": 0, "steps_self_started": 0,
        "bonds_to_player": 0, "bonds_to_npc": 0,
        "private_npc_npc": 0,
        "hooks_offered": 0, "hooks_used": 0,
        "law_blocks": 0, "law_violations": 0,
        "autonomous_turns": 0,
        "ratings": {k: [] for k in KINDS},
    }
    addressed: set[str] = set()
    for msg in history or []:
        if not isinstance(msg, dict) or msg.get("in_context") is False:
            continue
        speaker = msg.get("speaker")
        if speaker == "user":
            out["player_turns"] += 1
            addressed = {
                t for ev in msg.get("events") or [] if isinstance(ev, dict)
                for t in (ev.get("target_ids") or [])
            }
            continue
        if speaker not in chars or not str(msg.get("content") or "").strip():
            continue
        out["npc_messages"] += 1
        kind = _audience(msg)
        out["audience"][kind] += 1
        sig, level = (ratings or {}).get(msg.get("turn_id"), (None, msg.get("reaction")))
        if level in (1, 2, 3, 4, 5) and (sig is None or sig == _content_sig(msg.get("content"))):
            out["ratings"][kind].append(int(level))
        for ev in msg.get("events") or []:
            if (
                isinstance(ev, dict) and ev.get("delivery_state") in PRIVATE_STATES
                and "user" not in (ev.get("witnesses") or [])
            ):
                out["private_npc_npc"] += 1
                break

        v3m = msg.get("v3_meta") or {}
        if v3m.get("stage1_source") == "autonomous_hook":
            out["autonomous_turns"] += 1
        out["hooks_offered"] += len(v3m.get("hooks") or [])
        out["law_blocks"] += len(v3m.get("law_blocks") or [])
        out["law_violations"] += len(v3m.get("law_violations") or [])
        direction = v3m.get("direction")
        if not isinstance(direction, dict):
            continue
        out["directed_turns"] += 1
        for step in direction.get("steps") or []:
            if not isinstance(step, dict):
                continue
            out["steps"] += 1
            if step.get("hook"):
                out["hooks_used"] += 1
            targets = list(step.get("targets") or [])
            if targets and "user" not in targets:
                out["steps_to_npc"] += 1
            if step.get("action_type") != "reply" and step.get("actor") not in addressed:
                out["steps_self_started"] += 1
        for applied in direction.get("applied") or []:
            if isinstance(applied, dict) and applied.get("kind") == "bond":
                out["bonds_to_player" if applied.get("toward") == "user" else "bonds_to_npc"] += 1
    return out


def merge(rows: list[dict]) -> dict[str, Any]:
    total: dict[str, Any] = {}
    for row in rows:
        for key, val in row.items():
            if isinstance(val, dict):
                bucket = total.setdefault(key, {})
                for k, v in val.items():
                    bucket[k] = bucket.get(k, [] if isinstance(v, list) else 0) + v
            elif isinstance(val, (int, float)):
                total[key] = total.get(key, 0) + val
    return total


def summary(m: dict[str, Any]) -> dict[str, Any]:
    """The rates worth comparing between builds."""
    aud = m.get("audience") or {}
    msgs = sum(aud.values()) or 0
    known = msgs - aud.get("unknown", 0)
    steps = m.get("steps") or 0
    bonds = (m.get("bonds_to_player") or 0) + (m.get("bonds_to_npc") or 0)
    pct = lambda a, b: round(100.0 * a / b, 1) if b else None  # noqa: E731
    avg = lambda xs: round(sum(xs) / len(xs), 2) if xs else None  # noqa: E731
    return {
        "player_turns": m.get("player_turns", 0),
        "npc_messages": msgs,
        "directed_turns": m.get("directed_turns", 0),
        "msg_unknown": aud.get("unknown", 0),
        "msg_to_npc_pct": pct(aud.get("npc", 0), known),
        "msg_to_player_pct": pct(aud.get("player", 0), known),
        "msg_to_room_pct": pct(aud.get("room", 0), known),
        "steps": steps,
        "steps_to_npc_pct": pct(m.get("steps_to_npc", 0), steps),
        "steps_self_started_pct": pct(m.get("steps_self_started", 0), steps),
        "bonds": bonds,
        "bonds_to_npc_pct": pct(m.get("bonds_to_npc", 0), bonds),
        "private_npc_npc": m.get("private_npc_npc", 0),
        "hooks_offered": m.get("hooks_offered", 0),
        "hooks_used": m.get("hooks_used", 0),
        "hook_use_pct": pct(m.get("hooks_used", 0), m.get("hooks_offered", 0)),
        "law_blocks": m.get("law_blocks", 0),
        "law_violations": m.get("law_violations", 0),
        "autonomous_turns": m.get("autonomous_turns", 0),
        "rating_avg": {k: avg(v) for k, v in (m.get("ratings") or {}).items()},
        "rating_n": {k: len(v) for k, v in (m.get("ratings") or {}).items()},
    }


def load_sessions(db_path: str, since: float | None = None, skipped: list | None = None) -> list[tuple[str, dict, list, dict]]:
    """(id, pack, history, ratings) for each readable session."""
    con = sqlite3.connect(f"file:{Path(db_path).as_posix()}?mode=ro", uri=True)
    try:
        q = "select id, pack_json, history_json, updated_at from sessions"
        rows = con.execute(q + (" where updated_at >= ?" if since else ""), (since,) if since else ()).fetchall()
        ratings: dict[str, dict] = {}
        has_reactions = con.execute(
            "select 1 from sqlite_master where type='table' and name='message_reactions'"
        ).fetchone()
        for sid, turn_id, sig, level in con.execute(
            "select session_id, turn_id, content_sig, level from message_reactions"
        ).fetchall() if has_reactions else ():
            ratings.setdefault(sid, {})[int(turn_id)] = (sig, int(level))
    finally:
        con.close()
    out = []
    for sid, pack_json, history_json, _ in rows:
        try:
            pack, history = json.loads(pack_json or "{}"), json.loads(history_json or "[]")
        except ValueError:
            if skipped is not None:
                skipped.append(sid)
            continue
        if isinstance(pack, dict) and isinstance(history, list) and history:
            out.append((sid, pack, history, ratings.get(sid) or {}))
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    here = globals().get("__file__")  # absent when the script comes through a pipe
    root = Path(here).resolve().parent.parent.parent if here else Path.cwd()
    ap.add_argument("--db", default=os.environ.get("RPLAB_DB") or str(root / "data" / "rplab.db"))
    ap.add_argument("--since", default="", help="YYYY-MM-DD: only sessions updated from this day")
    ap.add_argument("--min-turns", type=int, default=3, help="skip sessions with fewer player turns")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    since = dt.datetime.strptime(args.since, "%Y-%m-%d").timestamp() if args.since else None

    per, skipped = [], []
    for sid, pack, history, ratings in load_sessions(args.db, since, skipped):
        m = session_metrics(pack, history, ratings)
        if m["player_turns"] >= args.min_turns:
            per.append((sid, m))
    total = summary(merge([m for _, m in per]))
    # Sessions played with the director on: the ones that say how the current build behaves.
    directed = summary(merge([m for _, m in per if m["directed_turns"]]))
    if args.json:
        print(json.dumps({"sessions": {sid: summary(m) for sid, m in per}, "total": total,
                          "director_sessions": directed, "unreadable": skipped}, ensure_ascii=False, indent=1))
        return 0
    print(f"{len(per)} sessions (>= {args.min_turns} player turns) in {args.db}"
          + (f"; {len(skipped)} unreadable: {', '.join(skipped)}" if skipped else ""))
    for sid, m in per:
        s = summary(m)
        print(f"  {sid}: turns={s['player_turns']} npc_msgs={s['npc_messages']} directed={s['directed_turns']} "
              f"to_npc={s['msg_to_npc_pct']}% steps_to_npc={s['steps_to_npc_pct']}% self_started={s['steps_self_started_pct']}% "
              f"bonds_to_npc={s['bonds_to_npc_pct']}% private_npc_npc={s['private_npc_npc']}")
    print("total:", json.dumps(total, ensure_ascii=False))
    print("director sessions:", json.dumps(directed, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
