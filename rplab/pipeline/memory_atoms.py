"""Background memory atomization job and live-atom loading.

``run_atomize_job`` runs off the hot path (after the reply has streamed and been
committed): it picks recent history messages not yet atomized, sends their witness
units to the Logic LLM in ONE request, validates the result against the atom pool and
stores it in SQLite. It is outside the per-turn 3-call budget by construction (it runs
in its own thread, where no budget context is active).

``load_live_atoms`` returns only atoms whose source message still exists unchanged in
the history the client sent, so edits, regenerations, deletions and timeline branches
can never resurrect a stale memory.
"""

from __future__ import annotations

import json
from typing import Any, Callable

from rplab.epistemic import atoms as atom_lib
from rplab.epistemic import memory
from rplab.storage import db

LOOKBACK_MESSAGES = 8
MAX_MESSAGES_PER_JOB = 4
CONTEXT_MESSAGES = 2


def pending_messages(history: list[dict], processed: set[tuple[Any, str]]) -> list[int]:
    """Indexes (oldest first) of recent messages that still need atomizing."""
    out = []
    start = max(0, len(history or []) - LOOKBACK_MESSAGES)
    for idx in range(start, len(history or [])):
        msg = history[idx]
        if not isinstance(msg, dict) or msg.get("in_context") is False:
            continue
        if (msg.get("turn_id"), atom_lib.source_hash(msg)) in processed:
            continue
        out.append(idx)
    return out[:MAX_MESSAGES_PER_JOB]


def run_atomize_job(
    session_id: str,
    pack: dict,
    state: dict,
    history: list[dict],
    extract_fn: Callable[[str, str], tuple[dict, float]] | None,
    *,
    db_path: str | None = None,
) -> dict:
    """Atomize pending messages of ``history``; always marks them processed (even on 0 atoms).

    On an extractor error nothing is marked, so the next commit retries the same messages.
    """
    if not session_id or extract_fn is None:
        return {"status": "skipped", "atoms": 0}
    processed = db.memory_atom_processed(session_id, db_path=db_path)
    idxs = pending_messages(history, processed)
    if not idxs:
        return {"status": "idle", "atoms": 0}

    fallback_clock = state.get("clock") if isinstance(state.get("clock"), dict) else None
    units: list[dict] = []
    sources: list[tuple[Any, str]] = []
    for idx in idxs:
        msg = history[idx]
        sources.append((msg.get("turn_id"), atom_lib.source_hash(msg)))
        units.extend(atom_lib.message_units(msg, fallback_clock=fallback_clock))
    if not units:
        db.save_memory_atoms(session_id, sources, [], status="empty", db_path=db_path)
        return {"status": "empty", "atoms": 0, "sources": len(sources)}

    ctx_start = max(0, idxs[0] - CONTEXT_MESSAGES)
    context = [m for m in history[ctx_start:idxs[0]] if isinstance(m, dict)]
    # Unfinished plans, promises and lies these witnesses know: the same request may close them.
    witnesses = sorted({w for u in units for w in u["witnesses"]})
    live = atom_lib.filter_valid_atoms(db.load_memory_atoms(session_id, db_path=db_path), history)
    first_turn = min((u["turn_id"] for u in units if isinstance(u.get("turn_id"), int)), default=None)
    threads = [
        t for t in atom_lib.open_threads(live, witnesses, fallback_clock, limit=8)
        if first_turn is None or not isinstance(t.get("turn_id"), int) or t["turn_id"] < first_turn
    ]
    locations = state.get("locations") or pack.get("locations") or {}
    payload = atom_lib.build_atomize_payload(pack, units, context, threads, locations)
    try:
        raw, cost = extract_fn(atom_lib.atomize_system_prompt(), json.dumps(payload, ensure_ascii=False))
    except Exception as exc:  # retried on the next commit
        return {"status": "error", "error": f"{type(exc).__name__}: {str(exc)[:200]}", "atoms": 0}
    atoms = atom_lib.validate_atoms(pack, raw, units, locations) + atom_lib.validate_closures(raw, threads, units)
    written = db.save_memory_atoms(
        session_id, sources, atoms, status="done", cost=float(cost or 0.0), db_path=db_path,
    )
    return {"status": "done", "atoms": written, "sources": len(sources), "cost": float(cost or 0.0)}


def load_live_atoms(session_id: str, history: list[dict], *, db_path: str | None = None) -> list[dict]:
    """Atoms of ``session_id`` whose source messages are still live in ``history``."""
    if not session_id or not history:
        return []
    try:
        stored = db.load_memory_atoms(session_id, db_path=db_path)
    except Exception:
        return []
    return atom_lib.filter_valid_atoms(stored, history)


def sync_appointments(session_id: str, state: dict, history: list[dict], *, db_path: str | None = None) -> int:
    """Bring ``state['agenda']`` in step with the appointments in this session's live atoms.

    Run before the living world moves the clock. When the atoms cannot be read nothing changes:
    a read error must not cancel every appointment."""
    if not session_id:
        return 0
    try:
        stored = db.load_memory_atoms(session_id, db_path=db_path)
    except Exception:
        return 0
    return memory.sync_atom_appointments(state, atom_lib.filter_valid_atoms(stored, history))
