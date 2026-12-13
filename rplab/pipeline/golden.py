"""Golden scenes: fixed player scripts whose engine invariants must never regress.

Each line of a scene can expect:
- ``user_location`` / ``user_location_name``: where the player ends up;
- ``clock_advance_min``: the clock moved at least this many minutes;
- ``hearers``: exactly which NPCs heard the player's line;
- ``addressed``: these NPCs are treated as spoken to (not bystanders);
- ``addressed_all_hearers``: everyone who heard is treated as spoken to;
- ``not_in_view``: {npc: text} that NPC's witness-scoped history must not contain.

The same checks run offline in tests (deterministic engine, canned replies) and live in
``rplab.pipeline.scene_runner`` (real Logic, Decision and Writer models).
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

from rplab.domains.presence import ensure_v3_state
from rplab.epistemic import scenes as scene_clock
from rplab.epistemic.projection import project_history
from rplab.pipeline.compiler import ensure_v2_state

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_GOLDEN = ROOT / "samples" / "golden_scenes.json"

# Participant roles that mean "the player spoke to this NPC", as opposed to a bystander.
ADDRESSED_ROLES = frozenset({
    "direct_addressee", "scene_co_actor", "action_target", "collective_member", "intended_audience",
})


def load_golden(path: str | Path = DEFAULT_GOLDEN) -> tuple[dict, list[dict]]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    pack = json.loads((ROOT / data["world"]).read_text(encoding="utf-8"))
    return pack, list(data.get("scenes") or [])


def initial_state(pack: dict, scene: dict, *, three_request_mode: bool = True) -> dict:
    """Fresh simulation state prepared like the server does, with the scene's start positions."""
    state = ensure_v2_state(pack, {})  # bootstrap from the world card (clock, cast positions…)
    state["simulation_enabled"] = True
    state["three_request_mode"] = three_request_mode
    state = ensure_v3_state(pack, state)
    for actor, loc in (scene.get("start") or {}).items():
        ent = (state.get("entities") or {}).get(actor)
        if isinstance(ent, dict) and loc in (state.get("locations") or {}):
            ent["location_id"] = loc
            ent["presence_mode"] = "present"
    return state


def _last_user_entry(history: list[dict]) -> dict:
    return next((m for m in reversed(history) if m.get("speaker") == "user"), {})


def addressed_ids(decision: dict) -> set[str]:
    roles = ((decision.get("v3_meta") or {}).get("participant_roles")) or []
    return {r["id"] for r in roles if isinstance(r, dict) and r.get("role") in ADDRESSED_ROLES}


def check_line(
    pack: dict,
    expect: dict,
    *,
    state_before: dict,
    state_after: dict,
    history: list[dict],
    decision: dict | None,
) -> list[str]:
    """Return human-readable failures (empty when every expectation holds)."""
    fails: list[str] = []
    ents = state_after.get("entities") or {}
    locs = state_after.get("locations") or {}
    user_loc = (ents.get("user") or {}).get("location_id")
    if "user_location" in expect and user_loc != expect["user_location"]:
        fails.append(f"vị trí người chơi: {user_loc} (cần {expect['user_location']})")
    if "user_location_name" in expect:
        name = (locs.get(user_loc) or {}).get("name")
        if str(name or "").casefold() != str(expect["user_location_name"]).casefold():
            fails.append(f"tên nơi người chơi đứng: {name!r} (cần {expect['user_location_name']!r})")
    if "clock_advance_min" in expect:
        moved = scene_clock.clock_diff_minutes(state_before.get("clock") or {}, state_after.get("clock") or {})
        if moved is None or moved < expect["clock_advance_min"]:
            fails.append(f"đồng hồ chỉ chạy {moved} phút (cần ≥ {expect['clock_advance_min']})")
    user_entry = _last_user_entry(history)
    heard = {w for w in (user_entry.get("witnesses") or []) if w != "user"}
    if "hearers" in expect and heard != set(expect["hearers"]):
        fails.append(f"người nghe: {sorted(heard)} (cần {sorted(expect['hearers'])})")
    if decision is not None:
        addressed = addressed_ids(decision)
        if "addressed" in expect and not set(expect["addressed"]) <= addressed:
            fails.append(f"được gọi: {sorted(addressed)} (cần có {sorted(expect['addressed'])})")
        if "addressed" in expect:
            extra = addressed - set(expect["addressed"])
            if extra:
                fails.append(f"bị coi là được gọi dù không: {sorted(extra)}")
        if expect.get("addressed_all_hearers") and not heard <= addressed:
            fails.append(f"gọi cả nhóm nhưng chỉ {sorted(addressed)} được tính (nghe: {sorted(heard)})")
    for cid, text in (expect.get("not_in_view") or {}).items():
        view = "\n".join(m.get("content") or "" for m in project_history(history, [cid], perspective="witness"))
        if text in view:
            fails.append(f"lộ ký ức: {cid} biết '{text}'")
    return fails


def snapshot(state: dict) -> dict:
    return copy.deepcopy(state)


def scene_line_count(scenes: list[dict]) -> int:
    return sum(len(s.get("lines") or []) for s in scenes)


def summarize(results: list[dict[str, Any]]) -> dict:
    total = sum(len(r["lines"]) for r in results)
    failed = [(r["id"], i + 1, f) for r in results for i, ln in enumerate(r["lines"]) for f in ln["failures"]]
    return {"lines": total, "failed_checks": len(failed), "failures": [f"{sid}#{n}: {msg}" for sid, n, msg in failed]}
