"""The session state: its version, the upgrade of old saves, and the normal form a turn works on.

Every place that reads a state from storage (sessions, turn snapshots, timeline checkpoints) passes it
through ``migrate_state``, so code past the store only ever sees the current shape. The upgrade is lazy:
nothing rewrites saved rows in bulk; a state is stored in the new shape the next time it is saved.
"""

from __future__ import annotations

import copy

from rplab import schemas as rpformat

STATE_VERSION = 1

# V2 copies of facts that live elsewhere: where the player is (entities.user.location_id), the time
# (clock), who is present (derived from entities), tension, silences (entities.*.silence_turns), owed
# replies (owed) and the old summary fields (scene_capsules / arc_summaries / summarized_upto).
MIRRORED_KEYS = (
    "dia_diem", "thoi_gian", "co_mat", "do_cang", "im_lang", "cho_tra_loi", "tom_tat", "tom_tat_upto",
    "summary_sync",
)
# Flags every session now has on: one engine, simulation always on, no request budget mode.
RETIRED_FLAGS = ("simulation_enabled", "engine_version", "three_request_mode")


def _structured(state: dict) -> bool:
    return isinstance(state.get("clock"), dict) and isinstance(state.get("entities"), dict)


def migrate_state(state):
    """Bring a saved state to STATE_VERSION. Needs no world, so the store runs it on every read.

    A very old state with no clock or entities keeps its V1 fields: only ``normalize_state``, which has the
    world, can turn them into entities and a clock.
    """
    if not isinstance(state, dict):
        return state
    if state.get("state_version") == STATE_VERSION and not any(
        k in state for k in RETIRED_FLAGS + (MIRRORED_KEYS if _structured(state) else ())
    ):
        return state
    s = dict(state)
    if _structured(s):
        for key in MIRRORED_KEYS:
            s.pop(key, None)
    for key in RETIRED_FLAGS:
        s.pop(key, None)
    s.setdefault("simulation_revision", 0)
    s["state_version"] = STATE_VERSION
    return s


def new_state(pack: dict) -> dict:
    """The opening state of a world, as its card sets it up."""
    return migrate_state(rpformat.bootstrap_session(pack))


def _from_v1(pack: dict, old: dict) -> dict:
    """A state saved by the first client: place, time and presence as text fields."""
    boot = rpformat.bootstrap_session(pack)
    if old.get("dia_diem") and old["dia_diem"] in boot["locations"]:
        boot["entities"]["user"]["location_id"] = old["dia_diem"]
    if isinstance(old.get("co_mat"), list):
        user_location = boot["entities"]["user"]["location_id"]
        for cid in boot["entities"]:
            if cid != "user":
                if cid in old["co_mat"]:
                    boot["entities"][cid]["location_id"] = user_location
                elif boot["entities"][cid]["location_id"] == user_location:
                    boot["entities"][cid]["location_id"] = None
    if isinstance(old.get("thoi_gian"), str) and old["thoi_gian"].strip():
        boot["clock"].update(rpformat._parse_v1_clock(old["thoi_gian"])["start"])
    if "do_cang" in old:
        boot["tension"] = int(old["do_cang"])
    if old.get("tom_tat"):
        boot["story_arc"] = old["tom_tat"]
        boot["summarized_upto"] = int(old.get("tom_tat_upto", 0))
    for key, expected_type in (("relationships", dict), ("active_channel", dict), ("hard_memory", list)):
        if isinstance(old.get(key), expected_type):
            boot[key] = copy.deepcopy(old[key])
    if boot["active_channel"].get("channel_type") == "in_person":
        boot["active_channel"]["participants"] = ["user"] + rpformat.co_located_npcs(pack, boot)
    return boot


def normalize_state(pack: dict, state: dict) -> dict:
    """The state a turn works on: an old save upgraded, every cast member placed, every pair related."""
    state = state if isinstance(state, dict) else {}
    if _structured(state):
        if any(not isinstance(state.get(k), dict) for k in ("locations", "active_channel")):
            boot = rpformat.bootstrap_session(pack)
            state = {**boot, **state}
            for key in ("locations", "active_channel"):
                if not isinstance(state[key], dict):
                    state[key] = boot[key]
    else:
        state = _from_v1(pack, state)
    rpformat.restore_authored_pronouns(pack, state)
    return migrate_state(rpformat.fill_session(pack, state))
