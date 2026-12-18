"""Deterministic Living World scheduler with witnessed departure & arrival events."""

from __future__ import annotations

import copy
import datetime

from . import presence, spatial
from rplab.world import baseline, laws

# A cast entry's ``schedule_hint`` {slot: location_id} moves the character at these hours.
_SLOTS: tuple[tuple[int, str], ...] = (
    (7, "morning"),
    (13, "afternoon"),
    (18, "evening"),
    (22, "night"),
)
SCHEDULE_SLOTS: tuple[str, ...] = tuple(slot for _, slot in _SLOTS)
_MAX_LOG = 500
_MAX_SEEN = 5000


def clock_minutes(clock: dict | None) -> int | None:
    if not isinstance(clock, dict):
        return None
    mode = clock.get("mode", "calendar")
    try:
        if mode == "calendar":
            dt = datetime.datetime(
                int(clock.get("year", 2026)),
                int(clock.get("month", 10)),
                int(clock.get("day", 17)),
                int(clock.get("hour", 14)),
                int(clock.get("minute", 0)),
            )
            return dt.toordinal() * 1440 + dt.hour * 60 + dt.minute
        return int(clock.get("day", 1)) * 1440 + int(clock.get("hour", 12)) * 60 + int(clock.get("minute", 0))
    except (ValueError, TypeError):
        return None


def minutes_to_clock(minutes: int, template: dict | None) -> dict:
    day, rem = divmod(int(minutes), 1440)
    tpl = copy.deepcopy(template or {"mode": "calendar"})
    if tpl.get("mode", "calendar") == "calendar":
        date = datetime.date.fromordinal(day)
        tpl.update(year=date.year, month=date.month, day=date.day)
    else:
        tpl["day"] = day
    tpl.update(hour=rem // 60, minute=rem % 60)
    return tpl


def ensure_living_world(state: dict) -> dict:
    lw = state.get("living_world")
    if not isinstance(lw, dict):
        lw = {}
        state["living_world"] = lw
    lw.setdefault("enabled", False)
    lw.setdefault("queue", [])
    lw.setdefault("log", [])
    lw.setdefault("seen", [])
    lw.setdefault("last_clock", copy.deepcopy(state.get("clock") or {}))
    return lw


def _enqueue(lw: dict, task: dict) -> bool:
    tid = task.get("id")
    if not tid or tid in lw["seen"]:
        return False
    lw["queue"].append(task)
    lw["seen"].append(tid)
    del lw["seen"][:-_MAX_SEEN]
    return True


def enqueue_npc_move(
    pack: dict,
    state: dict,
    actor_id: str,
    destination_id: str,
    *,
    depart_clock: dict | None = None,
    reason: str = "",
    activity: str = "",
) -> dict | None:
    """Schedule an off-screen NPC move computing arrival minute from the spatial graph."""
    lw = ensure_living_world(state)
    locations = state.get("locations") or pack.get("locations") or {}
    ent = (state.get("entities") or {}).get(actor_id)
    if actor_id == "user" or not isinstance(ent, dict) or destination_id not in locations:
        return None
    depart_clk = copy.deepcopy(depart_clock or state.get("clock") or {})
    dep_min = clock_minutes(depart_clk)
    if dep_min is None:
        return None
    cur_loc = ent.get("location_id")
    travel = spatial.travel_time(locations, cur_loc, destination_id)
    travel = 2 if travel is None else max(1, travel)
    arrive_min = dep_min + travel
    task = {
        "id": f"manual:{actor_id}:{destination_id}:{arrive_min}",
        "actor_id": actor_id,
        "destination_id": destination_id,
        "arrive_min": arrive_min,
        "due_clock": minutes_to_clock(arrive_min, depart_clk),
        "reason": reason,
        "activity": activity,
        "source": "manual",
    }
    if _enqueue(lw, task):
        return task
    return None


def _import_schedules(pack: dict, state: dict, old_min: int, new_min: int, lw: dict) -> None:
    locations = state.get("locations") or pack.get("locations") or {}
    tpl = state.get("clock") or {}
    for day in range(old_min // 1440, new_min // 1440 + 1):
        for hour, slot in _SLOTS:
            at_min = day * 1440 + hour * 60
            if not (old_min < at_min <= new_min):
                continue
            for entry in pack.get("cast") or []:
                if not isinstance(entry, dict) or not isinstance(entry.get("char_id"), str):
                    continue
                cid = entry["char_id"]
                sched = entry.get("schedule_hint")
                dest = sched.get(slot) if isinstance(sched, dict) else None
                if not isinstance(dest, str) or dest not in locations:
                    continue
                _enqueue(lw, {
                    "id": f"schedule:{cid}:{day}:{slot}",
                    "actor_id": cid,
                    "destination_id": dest,
                    "arrive_min": at_min,
                    "due_clock": minutes_to_clock(at_min, tpl),
                    "reason": f"lịch sinh hoạt buổi {slot}",
                    "activity": f"Sinh hoạt ({slot})",
                    "source": "schedule",
                })


def _import_agenda_appointments(pack: dict, state: dict, old_min: int, new_min: int, lw: dict) -> None:
    locations = state.get("locations") or pack.get("locations") or {}
    for idx, item in enumerate(state.get("agenda") or []):
        if not isinstance(item, dict) or item.get("status") not in ("planned", "scheduled", "rescheduled"):
            continue
        dest = item.get("place_id")
        due_min = clock_minutes(item.get("due_clock"))
        if not dest or dest not in locations or due_min is None:
            continue
        if due_min > new_min or due_min < old_min - 60:
            continue
        for cid in item.get("with_actors") or []:
            if cid in (state.get("entities") or {}):
                _enqueue(lw, {
                    "id": f"agenda:{idx}:{cid}:{due_min}",
                    "actor_id": cid,
                    "destination_id": dest,
                    "arrive_min": due_min,
                    "due_clock": copy.deepcopy(item["due_clock"]),
                    "reason": f"đến điểm hẹn: {item.get('text', '')[:60]}",
                    "activity": "Đến điểm hẹn",
                    "source": "agenda",
                })


def tick(pack: dict, state: dict, *, new_clock: dict | None = None) -> list[dict]:
    """Process due scheduled/queued events chronologically up to `new_clock`.

    Idempotent & path-independent: jumping +180m produces the exact same final
    locations and witnessed events as 12 incremental +15m ticks.
    """
    lw = ensure_living_world(state)
    if new_clock is not None:
        state["clock"] = copy.deepcopy(new_clock)
    target_clock = state.get("clock") or {}
    new_min = clock_minutes(target_clock)
    old_min = clock_minutes(lw.get("last_clock"))
    if old_min is None:
        old_min = new_min
    if new_min is None or old_min is None or new_min < old_min:
        return []
    if new_min // 1440 > old_min // 1440:
        baseline.roll_daily_events(pack, state)
    if not lw.get("enabled"):
        if new_min > old_min:
            from . import location_tracker

            location_tracker.advance_in_transit_entities(pack, state, new_min - old_min, clock=target_clock)
        lw["last_clock"] = copy.deepcopy(target_clock)
        return []

    generated: list[dict] = []
    if new_min > old_min:
        from . import location_tracker

        generated.extend(
            location_tracker.advance_in_transit_entities(pack, state, new_min - old_min, clock=target_clock)
        )

    _import_schedules(pack, state, old_min, new_min, lw)
    _import_agenda_appointments(pack, state, old_min, new_min, lw)

    due_tasks = [t for t in lw["queue"] if int(t.get("arrive_min", 10**12)) <= new_min]
    due_tasks.sort(key=lambda t: (int(t.get("arrive_min", 0)), str(t.get("id", ""))))
    due_ids = {t["id"] for t in due_tasks}
    lw["queue"] = [t for t in lw["queue"] if t.get("id") not in due_ids]

    for task in due_tasks:
        cid = task.get("actor_id")
        dest = task.get("destination_id")
        ev_clock = task.get("due_clock") or target_clock
        ent_c = (state.get("entities") or {}).get(cid) if cid else None
        if isinstance(ent_c, dict) and (ent_c.get("status") == "departed" or ent_c.get("presence_mode") == "departed"):
            continue
        if cid and dest:
            res_law = laws.check_location_access(pack, state, cid, dest, clock=ev_clock)
            if res_law["blocked_by"]:
                continue
            for rule in res_law["violations"]:
                w_here = presence.present_entities_at(pack, state, dest)
                laws.record_violation(
                    state,
                    actor_id=cid,
                    rule=rule,
                    kind=rule["kind"],
                    location_id=dest,
                    clock=ev_clock,
                    witnesses=[cid, *w_here],
                    detail=f"lịch đi tới {dest}",
                )
        if task.get("activity") and cid in (state.get("entities") or {}):
            state["entities"][cid]["activity"] = task["activity"]
        events = presence.apply_npc_move(
            pack,
            state,
            cid,
            dest,
            clock=ev_clock,
            reason=str(task.get("reason") or ""),
        )
        for ev in events:
            lw["log"].append(ev)
            generated.append(ev)

    del lw["log"][:-_MAX_LOG]
    lw["last_clock"] = copy.deepcopy(target_clock)
    return generated
