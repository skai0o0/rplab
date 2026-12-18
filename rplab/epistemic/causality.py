"""Causality checks run before a turn is committed (V4 Phase 3).

The engine already guarantees one ``location_id`` per entity and witness-scoped memory; these
checks catch states that slipped through (bad edits, stale ids, clocks moving backwards) and
report them in ``v3_meta["causality"]`` so they show up in X-Ray instead of silently skewing RP.
"""

from __future__ import annotations

from rplab.epistemic import scenes
from rplab.world import laws


def check_state(pack: dict, state: dict, *, clock_before: dict | None = None) -> list[dict]:
    """Return a list of ``{"rule", "detail"}`` violations (empty when the state is consistent)."""
    issues: list[dict] = []
    chars = pack.get("characters") or {}
    locations = state.get("locations") or pack.get("locations") or {}
    entities = state.get("entities") or {}

    # One place at a time: every entity points at a real place, or is clearly travelling.
    for eid, ent in entities.items():
        if not isinstance(ent, dict):
            continue
        transit = ent.get("transit") if isinstance(ent.get("transit"), dict) else None
        loc = ent.get("location_id")
        if transit:
            dest = transit.get("to")
            if dest and dest not in locations:
                issues.append({"rule": "transit_to_unknown_place", "detail": f"{eid} → {dest}"})
        elif loc and loc not in locations:
            issues.append({"rule": "unknown_location", "detail": f"{eid} @ {loc}"})
        elif not loc and eid in chars and ent.get("status") != "departed" and ent.get("presence_mode") not in ("occupied_away", "in_transit", "departed"):
            issues.append({"rule": "nowhere", "detail": eid})

    # Time only moves forward within a turn.
    diff = scenes.clock_diff_minutes(clock_before, state.get("clock")) if clock_before else None
    if diff is not None and diff < 0:
        issues.append({"rule": "clock_went_back", "detail": f"{diff} phút"})

    # Memories must belong to real people and must not come from the future.
    valid_ids = set(chars) | {"user", "all"}
    now = state.get("clock")
    for fact in state.get("hard_memory") or []:
        if not isinstance(fact, dict):
            continue
        unknown = [k for k in fact.get("known_by") or [] if k not in valid_ids]
        if unknown:
            issues.append({"rule": "memory_unknown_holder", "detail": f"{fact.get('id')}: {', '.join(unknown)}"})
        if fact.get("clock") and now and (scenes.clock_diff_minutes(fact["clock"], now) or 0) < 0:
            issues.append({"rule": "memory_from_future", "detail": str(fact.get("id"))})

    for hit in laws.audit_positions(pack, state):
        if hit["enforcement"] == "block":
            issues.append({
                "rule": "law_location_blocked",
                "detail": f"{hit['actor_id']} @ {hit['location_id']} ({hit['rule']['label']})",
            })
    return issues
