"""Deterministic story hooks engine (0 LLM calls, zero I/O).

Generates witness-scoped, cooldown-gated narrative hooks from world state,
open violations, behavioral anomalies, directed bonds, gossip, open threads,
character goals, and upcoming schedules.
"""

from __future__ import annotations

import copy
from typing import Any

from rplab.domains import living_world, presence
from rplab.epistemic import atoms as atom_lib, scenes
from rplab.world import laws

MAX_HOOKS = 3
COOLDOWN_TURNS = 4
SILENCE_THRESHOLD = 4
CONCERN_LEVEL = 70
TENSION_FRICTION = 60
SCHEDULE_LOOKAHEAD_MIN = 30


def _name(pack: dict, cid: str | None) -> str:
    if cid == "user":
        return str((pack.get("user") or {}).get("name") or "Người chơi")
    return str((((pack.get("characters") or {}).get(cid) or {}).get("meta") or {}).get("name") or cid or "")


def _loc_name(pack: dict, state: dict, loc_id: str | None) -> str:
    locs = (state or {}).get("locations") or (pack or {}).get("locations") or {}
    return str((locs.get(loc_id) or {}).get("name") or loc_id or "")


def _is_active_npc(state: dict, cid: str) -> bool:
    ent = ((state or {}).get("entities") or {}).get(cid)
    if not isinstance(ent, dict):
        return False
    if ent.get("status") == "departed" or ent.get("presence_mode") == "departed":
        return False
    muted = set(state.get("director_muted") or ())
    return cid not in muted


def _active_present(pack: dict, state: dict, scene_loc: str | None) -> list[str]:
    return [c for c in presence.co_located_npcs(pack, state, scene_loc) if _is_active_npc(state, c)]


def _anomalies_for(pack: dict, state: dict, cid: str) -> list[dict[str, Any]]:
    try:
        from rplab.world import baseline  # optional until/when GĐ5 module is loaded

        hits = baseline.detect_anomalies(pack, state, cid)
        if hits:
            return hits
    except ImportError:
        pass
    ent = ((state or {}).get("entities") or {}).get(cid) or {}
    out: list[dict[str, Any]] = []
    mood = str(ent.get("mood") or "normal")
    if mood != "normal":
        mood_map = {
            "anxious": "có vẻ bồn chồn, lo lắng khác thường",
            "angry": "đang giữ vẻ căng thẳng, bực bội",
            "sad": "trông chùng xuống, buồn rầu",
            "flustered": "có vẻ bối rối, mất tự nhiên",
            "happy": "trông vui vẻ khác hẳn mọi khi",
        }
        out.append({"kind": "mood", "text": mood_map.get(mood, "tâm trạng khác thường")})
    if int(ent.get("silence_turns") or 0) >= SILENCE_THRESHOLD:
        out.append({"kind": "silence", "text": "im lặng từ nãy giờ"})
    return out


def _warmth_bonus(state: dict, actor_id: str) -> float:
    ent = ((state or {}).get("entities") or {}).get(actor_id) or {}
    beh = ent.get("behavior") if isinstance(ent.get("behavior"), dict) else {}
    today = beh.get("today") if isinstance(beh.get("today"), dict) else {}
    warmth = today.get("warmth")
    if isinstance(warmth, (int, float)):
        return max(0.0, float(warmth) - 3.0) * 3.0
    return 0.0


def _collect_law_hooks(pack: dict, state: dict, scene_loc: str | None, present: list[str]) -> list[dict[str, Any]]:
    hooks: list[dict[str, Any]] = []
    present_set = set(present)
    for v in laws.open_violations(state):
        enforcers = laws.enforcer_ids(pack, state, {"enforcers": v.get("enforcers") or []})
        v_loc = v.get("location_id")
        v_wits = set(v.get("witnesses") or ())
        for enf in enforcers:
            if not _is_active_npc(state, enf) or enf == v.get("actor_id"):
                continue
            enf_loc = ((state.get("entities") or {}).get(enf) or {}).get("location_id")
            if enf_loc != v_loc and enf not in v_wits:
                continue
            target_id = str(v.get("actor_id") or "")
            if not target_id:
                continue
            via = "in_person" if enf_loc == v_loc else "call"
            hooks.append({
                "key": f"law:{v.get('rule_id')}:{enf}:{target_id}",
                "kind": "law_violation",
                "actor": enf,
                "toward": [target_id],
                "via_hint": via,
                "location": enf_loc or scene_loc,
                "fact": f"{_name(pack, target_id)} đang vi phạm luật '{v.get('label')}' tại {_loc_name(pack, state, v_loc)}",
                "score": 95.0,
                "source_ids": [str(v.get("id") or "")],
            })

    world_laws = laws.get_world_laws(pack)
    roles_def = world_laws.get("roles") or {}
    clock = state.get("clock") or {}
    locs = state.get("locations") or pack.get("locations") or {}
    if roles_def and scene_loc:
        active_here = [
            r for r in world_laws["access_rules"]
            if r["kind"] in ("curfew", "location_access")
            and laws.is_hour_active(clock, r.get("hours"))
            and laws.location_matches(locs, scene_loc, r.get("locations"))
        ]
        for rule in active_here:
            for enf in laws.enforcer_ids(pack, state, rule):
                if enf not in present_set:
                    continue
                r_meta = next(
                    (roles_def.get(r) for r in laws.actor_roles(pack, state, enf) if r in roles_def),
                    None,
                )
                if r_meta and int(r_meta.get("authority") or 0) <= 0 and not r_meta.get("enforces"):
                    continue
                peers = [c for c in present if c != enf]
                toward = [peers[0]] if peers else (["user"] if ((state.get("entities") or {}).get("user") or {}).get("location_id") == scene_loc else [])
                hooks.append({
                    "key": f"duty:{rule['id']}:{enf}:{scene_loc}",
                    "kind": "duty",
                    "actor": enf,
                    "toward": toward,
                    "via_hint": "in_person",
                    "location": scene_loc,
                    "fact": f"{_name(pack, enf)} đang trực giữ trật tự theo '{rule['label']}' tại {_loc_name(pack, state, scene_loc)}",
                    "score": 45.0,
                    "source_ids": [rule["id"]],
                })
    return hooks


def _collect_anomaly_hooks(pack: dict, state: dict, scene_loc: str | None, present: list[str]) -> list[dict[str, Any]]:
    hooks: list[dict[str, Any]] = []
    edges = ((state.get("relationships") or {}).get("edges") or {})
    for target in present:
        anoms = _anomalies_for(pack, state, target)
        if not anoms:
            continue
        obs_text = anoms[0]["text"]
        hooks.append({
            "key": f"off_baseline:{target}:{anoms[0]['kind']}",
            "kind": "off_baseline",
            "actor": target,
            "toward": [c for c in present if c != target][:1],
            "via_hint": "in_person",
            "location": scene_loc,
            "fact": f"{_name(pack, target)} hôm nay {obs_text}",
            "score": 48.0,
            "source_ids": [target],
        })
        for actor in present:
            if actor == target:
                continue
            edge = (edges.get(actor) or {}).get(target) or {}
            level = int(edge.get("level", 50))
            friction = int(edge.get("friction", 0))
            if level >= CONCERN_LEVEL and friction < 50:
                score = 70.0 + (level - CONCERN_LEVEL) * 0.3 + _warmth_bonus(state, actor)
                hooks.append({
                    "key": f"concern:{actor}:{target}",
                    "kind": "concern",
                    "actor": actor,
                    "toward": [target],
                    "via_hint": "in_person",
                    "location": scene_loc,
                    "fact": f"{_name(pack, actor)} để ý thấy {_name(pack, target)} {obs_text}",
                    "score": round(score, 2),
                    "source_ids": [target],
                })
    return hooks


def _collect_tension_hooks(pack: dict, state: dict, scene_loc: str | None, present: list[str]) -> list[dict[str, Any]]:
    hooks: list[dict[str, Any]] = []
    edges = ((state.get("relationships") or {}).get("edges") or {})
    for a in present:
        for b in present:
            if a == b:
                continue
            edge = (edges.get(a) or {}).get(b) or {}
            friction = int(edge.get("friction", 0))
            if friction >= TENSION_FRICTION:
                tag = str(edge.get("tag") or "").strip()
                reason = f" ({tag})" if tag else ""
                hooks.append({
                    "key": f"tension:{a}:{b}",
                    "kind": "tension",
                    "actor": a,
                    "toward": [b],
                    "via_hint": "in_person",
                    "location": scene_loc,
                    "fact": f"{_name(pack, a)} đang có va chạm căng thẳng với {_name(pack, b)}{reason} ở cùng chỗ",
                    "score": round(65.0 + friction * 0.25, 2),
                    "source_ids": [a, b],
                })
    return hooks


def _collect_gossip_hooks(
    pack: dict, state: dict, scene_loc: str | None, present: list[str], atoms: list[dict] | None,
) -> list[dict[str, Any]]:
    hooks: list[dict[str, Any]] = []
    edges = ((state.get("relationships") or {}).get("edges") or {})
    sources: list[dict[str, Any]] = []
    for a in atoms or []:
        if isinstance(a, dict) and a.get("summary") and isinstance(a.get("witnesses"), list):
            sources.append({
                "id": str(a.get("atom_id") or a.get("turn_id") or ""),
                "subject": a.get("actor"),
                "text": str(a.get("summary") or "").strip(),
                "witnesses": list(a.get("witnesses") or []),
            })
    for m in ((state.get("offscreen") or {}).get("memories") or []):
        if isinstance(m, dict) and m.get("text") and isinstance(m.get("witnesses"), list):
            actors = [x for x in (m.get("actors") or []) if isinstance(x, str)]
            sources.append({
                "id": str(m.get("id") or "off"),
                "subject": actors[0] if actors else None,
                "text": str(m.get("text") or "").strip(),
                "witnesses": list(m.get("witnesses") or []),
            })

    for item in reversed(sources[-12:]):
        wits = set(item["witnesses"])
        subj = item.get("subject")
        for actor in present:
            if actor not in wits or actor == subj:
                continue
            for target in present:
                if target == actor or target == subj or target in wits:
                    continue
                edge = (edges.get(actor) or {}).get(target) or {}
                if int(edge.get("level", 50)) < 68:
                    continue
                hooks.append({
                    "key": f"gossip:{actor}:{target}:{item['id']}",
                    "kind": "gossip",
                    "actor": actor,
                    "toward": [target],
                    "via_hint": "aside",
                    "location": scene_loc,
                    "fact": f"{_name(pack, actor)} từng chứng kiến chuyện '{item['text'][:100]}' mà {_name(pack, target)} chưa biết",
                    "score": 62.0,
                    "source_ids": [item["id"]],
                })
    return hooks


def _collect_open_thread_hooks(
    pack: dict, state: dict, scene_loc: str | None, present: list[str], atoms: list[dict] | None, current_turn: int,
) -> list[dict[str, Any]]:
    hooks: list[dict[str, Any]] = []
    now_clock = state.get("clock") if isinstance(state.get("clock"), dict) else None
    user_here = ((state.get("entities") or {}).get("user") or {}).get("location_id") == scene_loc
    for actor in present:
        threads = atom_lib.open_threads(atoms or [], [actor], now_clock, current_turn=current_turn, limit=2)
        for th in threads:
            wits = [w for w in (th.get("witnesses") or []) if w != actor and (w in present or (w == "user" and user_here))]
            if not wits:
                continue
            wits.sort(key=lambda w: (w == "user", w))
            target = wits[0]
            hooks.append({
                "key": f"thread:{actor}:{atom_lib.thread_key(th)}",
                "kind": "open_thread",
                "actor": actor,
                "toward": [target],
                "via_hint": "in_person",
                "location": scene_loc,
                "fact": f"{_name(pack, actor)} và {_name(pack, target)} vẫn còn chuyện chưa chốt: {str(th.get('summary') or '')[:100]}",
                "score": 58.0,
                "source_ids": [str(th.get("atom_id") or "")],
            })
    return hooks


def _collect_goal_hooks(pack: dict, state: dict, scene_loc: str | None, present: list[str]) -> list[dict[str, Any]]:
    hooks: list[dict[str, Any]] = []
    chars = pack.get("characters") or {}
    loc_nm = _loc_name(pack, state, scene_loc).casefold()
    cast_map = {c.get("char_id"): c for c in (pack.get("cast") or []) if isinstance(c, dict)}
    for actor in present:
        goal = str((cast_map.get(actor) or {}).get("goal") or "").strip()
        if not goal:
            continue
        goal_low = goal.casefold()
        matched_target: str | None = None
        for other in present:
            if other == actor:
                continue
            meta = (chars.get(other) or {}).get("meta") or {}
            terms = [str(meta.get("name") or ""), *(meta.get("aliases") or [])]
            last_w = str(meta.get("name") or "").split()[-1:]
            if any(t and t.casefold() in goal_low for t in terms + last_w):
                matched_target = other
                break
        if matched_target is None and (not loc_nm or loc_nm not in goal_low):
            continue
        peers = [matched_target] if matched_target else [c for c in present if c != actor][:1]
        hooks.append({
            "key": f"goal:{actor}:{matched_target or scene_loc}",
            "kind": "goal",
            "actor": actor,
            "toward": peers,
            "via_hint": "in_person",
            "location": scene_loc,
            "fact": f"{_name(pack, actor)} đang bận tâm mục tiêu riêng: {goal[:110]}",
            "score": 52.0,
            "source_ids": [actor],
        })
    return hooks


def _collect_schedule_hooks(pack: dict, state: dict, scene_loc: str | None, present: list[str]) -> list[dict[str, Any]]:
    hooks: list[dict[str, Any]] = []
    now_min = living_world.clock_minutes(state.get("clock"))
    if now_min is None:
        return hooks
    day = now_min // 1440
    cast_map = {c.get("char_id"): c for c in (pack.get("cast") or []) if isinstance(c, dict)}
    locs = state.get("locations") or pack.get("locations") or {}

    for actor in present:
        sched = (cast_map.get(actor) or {}).get("schedule_hint") or {}
        found_dest: str | None = None
        found_label = ""
        if isinstance(sched, dict):
            for hour, slot in living_world._SLOTS:
                at_min = day * 1440 + hour * 60
                if 0 < at_min - now_min <= SCHEDULE_LOOKAHEAD_MIN:
                    dest = sched.get(slot)
                    if isinstance(dest, str) and dest in locs and dest != scene_loc:
                        if not laws.check_location_access(pack, state, actor, dest)["blocked_by"]:
                            found_dest = dest
                            found_label = f"sắp đến giờ sinh hoạt ({slot}) ở {_loc_name(pack, state, dest)}"
                            break
        if not found_dest:
            for item in state.get("agenda") or []:
                if not isinstance(item, dict) or item.get("status") not in ("planned", "scheduled", "rescheduled"):
                    continue
                if actor not in (item.get("with_actors") or []):
                    continue
                dest = item.get("place_id")
                due_min = living_world.clock_minutes(item.get("due_clock"))
                if isinstance(dest, str) and dest in locs and dest != scene_loc and due_min is not None:
                    if 0 <= due_min - now_min <= SCHEDULE_LOOKAHEAD_MIN:
                        if not laws.check_location_access(pack, state, actor, dest)["blocked_by"]:
                            found_dest = dest
                            found_label = f"sắp có hẹn tới {_loc_name(pack, state, dest)}"
                            break
        if found_dest:
            others = [c for c in present if c != actor][:1]
            if not others and ((state.get("entities") or {}).get("user") or {}).get("location_id") == scene_loc:
                others = ["user"]
            hooks.append({
                "key": f"schedule:{actor}:{day}:{found_dest}",
                "kind": "schedule",
                "actor": actor,
                "toward": others,
                "via_hint": "in_person",
                "location": scene_loc,
                "then_go": found_dest,
                "fact": f"{_name(pack, actor)} {found_label}",
                "score": 75.0,
                "source_ids": [found_dest],
            })
    return hooks


def generate_hooks(
    pack: dict,
    state: dict,
    history: list[dict] | None = None,
    *,
    scene_loc: str | None = None,
    atoms: list[dict] | None = None,
    current_turn: int = 0,
    limit: int = MAX_HOOKS,
) -> list[dict[str, Any]]:
    """Return top ``limit`` ranked deterministic hooks valid for ``scene_loc``."""
    loc = scene_loc or ((state.get("entities") or {}).get("user") or {}).get("location_id")
    present = _active_present(pack, state, loc)
    cooldowns = state.get("hook_cooldowns") if isinstance(state.get("hook_cooldowns"), dict) else {}

    raw: list[dict[str, Any]] = []
    raw.extend(_collect_law_hooks(pack, state, loc, present))
    if present:
        raw.extend(_collect_schedule_hooks(pack, state, loc, present))
        raw.extend(_collect_anomaly_hooks(pack, state, loc, present))
        raw.extend(_collect_tension_hooks(pack, state, loc, present))
        raw.extend(_collect_gossip_hooks(pack, state, loc, present, atoms))
        raw.extend(_collect_open_thread_hooks(pack, state, loc, present, atoms, current_turn))
        raw.extend(_collect_goal_hooks(pack, state, loc, present))

    filtered: list[dict[str, Any]] = []
    seen_actor_kind: set[tuple[str, str]] = set()
    raw.sort(key=lambda h: (-float(h.get("score") or 0.0), str(h.get("actor") or ""), str(h.get("kind") or "")))
    for h in raw:
        key = str(h.get("key") or "")
        last = cooldowns.get(key)
        if isinstance(last, (int, float)) and current_turn - int(last) < COOLDOWN_TURNS:
            continue
        pair = (str(h["actor"]), str(h["kind"]))
        if pair in seen_actor_kind:
            continue
        seen_actor_kind.add(pair)
        filtered.append(h)
        if len(filtered) >= max(0, int(limit)):
            break

    out: list[dict[str, Any]] = []
    for idx, h in enumerate(filtered, 1):
        out.append({**h, "id": f"h{idx}"})
    return out


def mark_used(state: dict, hook_key: str | None, current_turn: int) -> None:
    """Record hook usage turn for cooldown gating and prune stale entries."""
    if not hook_key or not isinstance(state, dict):
        return
    cds = state.setdefault("hook_cooldowns", {})
    if not isinstance(cds, dict):
        cds = {}
        state["hook_cooldowns"] = cds
    cds[str(hook_key)] = int(current_turn)
    stale = [k for k, t in cds.items() if not isinstance(t, (int, float)) or int(current_turn) - int(t) > 20]
    for k in stale:
        cds.pop(k, None)


def payload_view(hooks: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """Compact hook list sent inside the Logic/Director payload."""
    return [
        {
            "id": h["id"],
            "kind": h["kind"],
            "actor": h["actor"],
            "toward": list(h.get("toward") or []),
            "via_hint": h.get("via_hint") or "in_person",
            "fact": h["fact"],
        }
        for h in (hooks or [])
        if isinstance(h, dict) and h.get("id") and h.get("actor")
    ]


def step_from_hook(pack: dict, state: dict, hook: dict[str, Any]) -> dict[str, Any]:
    """Deterministically turn a hook into a single Director Step (for autonomous Continue)."""
    actor = str(hook["actor"])
    loc = hook.get("location") or ((state.get("entities") or {}).get(actor) or {}).get("location_id")
    via = hook.get("via_hint") or "in_person"
    if via not in ("in_person", "aside", "call", "text"):
        via = "in_person"
    targets = [t for t in (hook.get("toward") or []) if t != actor]
    if via in ("aside", "call", "text") and not targets:
        via = "in_person"
    then_go = hook.get("then_go")
    action = "depart" if hook.get("kind") == "schedule" and then_go else "react"
    return {
        "actor": actor,
        "location": loc,
        "via": via,
        "targets": targets,
        "mode": "speak",
        "action_type": action,
        "then_go": then_go,
        "with": [],
        "hook": hook.get("id"),
        "hook_fact": hook.get("fact"),
        "hook_key": hook.get("key"),
        "engine": "autonomous_hook",
    }
