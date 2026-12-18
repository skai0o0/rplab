"""Pure world laws engine: roles, location access, curfews, channel bans, and violations.

Zero I/O and zero LLM calls. All schemas are optional and backward-compatible with
existing world-v2 packs that define neither ``world_laws`` nor ``social_role``.
"""

from __future__ import annotations

import copy
import re
import unicodedata
from typing import Any

PHONE_STATES = (
    "remote_dm",
    "remote_group",
    "voice_call",
    "video_call",
    "speakerphone_call",
)
VALID_KINDS = ("location_access", "curfew", "channel_ban")
VALID_ENFORCEMENTS = ("block", "violation")
VIA_TO_DELIVERY = {
    "call": "voice_call",
    "text": "remote_dm",
    "in_person": "public_room",
    "aside": "subgroup_aside",
}

_MAX_VIOLATIONS = 40


def _slug_id(text: str, fallback: str = "rule") -> str:
    plain = "".join(
        ch for ch in unicodedata.normalize("NFD", str(text or "").lower().replace("đ", "d"))
        if unicodedata.category(ch) != "Mn"
    )
    out = re.sub(r"[^a-z0-9_]+", "_", plain).strip("_")
    return out[:48] or fallback


def _str_list(val: Any) -> list[str]:
    if isinstance(val, str):
        items = [x.strip() for x in val.split(",") if x.strip()]
    elif isinstance(val, (list, tuple, set)):
        items = [str(x).strip() for x in val if isinstance(x, (str, int, float)) and str(x).strip()]
    else:
        items = []
    return list(dict.fromkeys(items))


def norm_role_list(val: Any) -> list[str]:
    """Normalize a single role string, comma-separated roles, or list into deduplicated lowercase IDs."""
    if isinstance(val, str):
        raw_items = [x.strip().lower() for x in val.split(",") if x.strip()]
    elif isinstance(val, (list, tuple, set)):
        raw_items = [str(x).strip().lower() for x in val if isinstance(x, (str, int, float)) and str(x).strip()]
    else:
        raw_items = []
    return list(dict.fromkeys(raw_items))


def _norm_hours(val: Any) -> list[int] | None:
    if not isinstance(val, (list, tuple)) or len(val) != 2:
        return None
    start, end = val[0], val[1]
    if isinstance(start, bool) or isinstance(end, bool):
        return None
    try:
        h1, h2 = int(start), int(end)
    except (TypeError, ValueError):
        return None
    if not (0 <= h1 <= 24 and 0 <= h2 <= 24):
        return None
    return [h1, h2]


def _norm_channels(val: Any) -> list[str]:
    out: list[str] = []
    for item in _str_list(val):
        low = item.lower()
        if low == "phone":
            for ps in PHONE_STATES:
                if ps not in out:
                    out.append(ps)
        elif item not in out:
            out.append(item)
    return out


def normalize_world_laws(raw: Any) -> dict[str, Any]:
    """Normalize ``rules.world_laws`` into ``{"roles": {...}, "access_rules": [...]}``."""
    if not isinstance(raw, dict):
        return {"roles": {}, "access_rules": []}

    roles_out: dict[str, dict[str, Any]] = {}
    raw_roles = raw.get("roles")
    if isinstance(raw_roles, dict):
        for r_key, r_val in raw_roles.items():
            rid = str(r_key or "").strip().lower()
            if not rid or not isinstance(r_val, dict):
                continue
            try:
                auth = int(r_val.get("authority") or 0) if not isinstance(r_val.get("authority"), bool) else 0
            except (TypeError, ValueError):
                auth = 0
            roles_out[rid] = {
                "label": str(r_val.get("label") or rid).strip() or rid,
                "authority": auth,
                "enforces": norm_role_list(r_val.get("enforces")),
            }

    rules_out: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    raw_rules = raw.get("access_rules")
    if isinstance(raw_rules, list):
        for idx, item in enumerate(raw_rules):
            if not isinstance(item, dict):
                continue
            label = str(item.get("label") or item.get("id") or f"Luật {idx + 1}").strip()
            base_id = _slug_id(str(item.get("id") or label), f"rule_{idx + 1}")
            rid = base_id
            suffix = 2
            while rid in seen_ids:
                rid = f"{base_id}_{suffix}"
                suffix += 1
            seen_ids.add(rid)

            kind = str(item.get("kind") or "location_access").strip()
            if kind not in VALID_KINDS:
                kind = "location_access"
            enforcement = str(item.get("enforcement") or "block").strip()
            if enforcement not in VALID_ENFORCEMENTS:
                enforcement = "block"

            rules_out.append({
                "id": rid,
                "kind": kind,
                "label": label,
                "locations": _str_list(item.get("locations")),
                "channels": _norm_channels(item.get("channels")),
                "allow_roles": norm_role_list(item.get("allow_roles")),
                "deny_roles": norm_role_list(item.get("deny_roles")),
                "hours": _norm_hours(item.get("hours")),
                "enforcement": enforcement,
                "enforcers": norm_role_list(item.get("enforcers")),
            })
    return {"roles": roles_out, "access_rules": rules_out}


def get_world_laws(pack: dict | None) -> dict[str, Any]:
    """Read and normalize ``pack['rules']['world_laws']``."""
    raw = ((pack or {}).get("rules") or {}).get("world_laws")
    return normalize_world_laws(raw)


def actor_roles(pack: dict | None, state: dict | None, actor_id: str | None) -> list[str]:
    """Resolve normalized role IDs for ``actor_id`` ('user' or cast char_id)."""
    if not actor_id:
        return []
    ent = ((state or {}).get("entities") or {}).get(actor_id)
    if isinstance(ent, dict) and isinstance(ent.get("social_roles"), list) and ent.get("social_roles"):
        return norm_role_list(ent["social_roles"])
    if actor_id == "user":
        return norm_role_list(((pack or {}).get("user") or {}).get("social_role"))
    for entry in (pack or {}).get("cast") or []:
        if isinstance(entry, dict) and entry.get("char_id") == actor_id:
            return norm_role_list(entry.get("social_role"))
    return []


def is_hour_active(clock: dict | None, hours: list[int] | tuple[int, int] | None) -> bool:
    """Return True if ``clock`` hour falls inside ``[start, end)`` (wrapping midnight if start > end)."""
    if not hours:
        return True
    if not isinstance(clock, dict):
        return True
    raw_hour = clock.get("hour")
    if raw_hour is None or isinstance(raw_hour, bool):
        return True
    try:
        hour = int(raw_hour) % 24
        start = int(hours[0]) % 24
        end = int(hours[1]) % 24
    except (TypeError, ValueError, IndexError):
        return True
    if start == end:
        return True
    if start < end:
        return start <= hour < end
    return hour >= start or hour < end


def location_matches(locations: dict | None, loc_id: str | None, rule_locs: list[str] | None) -> bool:
    """Return True if ``rule_locs`` is empty or matches ``loc_id`` or any parent ancestor."""
    if not rule_locs:
        return True
    if not loc_id or not isinstance(loc_id, str):
        return False
    targets = set(rule_locs)
    locs = locations if isinstance(locations, dict) else {}
    cur: str | None = loc_id
    seen: set[str] = set()
    while cur and cur not in seen:
        if cur in targets:
            return True
        seen.add(cur)
        node = locs.get(cur)
        parent = node.get("parent") if isinstance(node, dict) else None
        cur = parent if isinstance(parent, str) and parent else None
    return False


def _applies_to_actor(roles: list[str], rule: dict[str, Any]) -> bool:
    role_set = set(roles)
    if role_set & set(rule.get("allow_roles") or ()):
        return False
    deny = set(rule.get("deny_roles") or ())
    if deny:
        return bool(role_set & deny)
    return True


def check_location_access(
    pack: dict | None,
    state: dict | None,
    actor_id: str,
    dest_loc: str | None,
    *,
    clock: dict | None = None,
) -> dict[str, Any]:
    """Check ``location_access`` and ``curfew`` rules for ``actor_id`` entering/at ``dest_loc``."""
    laws = get_world_laws(pack)
    rules = laws["access_rules"]
    if not rules or not dest_loc:
        return {"allowed": True, "blocked_by": None, "violations": []}
    eff_clock = clock if isinstance(clock, dict) else ((state or {}).get("clock") or {})
    locs = (state or {}).get("locations") or (pack or {}).get("locations") or {}
    roles = actor_roles(pack, state, actor_id)

    violations: list[dict[str, Any]] = []
    for rule in rules:
        if rule["kind"] not in ("location_access", "curfew"):
            continue
        if not is_hour_active(eff_clock, rule.get("hours")):
            continue
        if not location_matches(locs, dest_loc, rule.get("locations")):
            continue
        if not _applies_to_actor(roles, rule):
            continue
        if rule["enforcement"] == "block":
            return {"allowed": False, "blocked_by": rule, "violations": []}
        violations.append(rule)
    return {"allowed": True, "blocked_by": None, "violations": violations}


def via_to_delivery(via: str | None) -> str:
    """Map a director step ``via`` value to its delivery_state."""
    return VIA_TO_DELIVERY.get(str(via or ""), "public_room")


def check_channel_access(
    pack: dict | None,
    state: dict | None,
    actor_id: str,
    delivery_state: str | None,
    loc_id: str | None = None,
    *,
    clock: dict | None = None,
) -> dict[str, Any]:
    """Check ``channel_ban`` rules for ``actor_id`` using ``delivery_state`` at ``loc_id``."""
    laws = get_world_laws(pack)
    rules = laws["access_rules"]
    if not rules or not delivery_state:
        return {"allowed": True, "blocked_by": None, "violations": []}
    eff_clock = clock if isinstance(clock, dict) else ((state or {}).get("clock") or {})
    locs = (state or {}).get("locations") or (pack or {}).get("locations") or {}
    eff_loc = loc_id or (((state or {}).get("entities") or {}).get(actor_id) or {}).get("location_id")
    roles = actor_roles(pack, state, actor_id)

    violations: list[dict[str, Any]] = []
    for rule in rules:
        if rule["kind"] != "channel_ban":
            continue
        if delivery_state not in (rule.get("channels") or ()):
            continue
        if not is_hour_active(eff_clock, rule.get("hours")):
            continue
        if not location_matches(locs, eff_loc, rule.get("locations")):
            continue
        if not _applies_to_actor(roles, rule):
            continue
        if rule["enforcement"] == "block":
            return {"allowed": False, "blocked_by": rule, "violations": []}
        violations.append(rule)
    return {"allowed": True, "blocked_by": None, "violations": violations}


def enforcer_ids(pack: dict | None, state: dict | None, rule: dict[str, Any]) -> list[str]:
    """Return cast char_ids responsible for enforcing ``rule``."""
    target_roles = set(rule.get("enforcers") or rule.get("allow_roles") or ())
    if not target_roles:
        return []
    out: list[str] = []
    for entry in (pack or {}).get("cast") or []:
        cid = entry.get("char_id") if isinstance(entry, dict) else None
        if not isinstance(cid, str) or not cid:
            continue
        if set(actor_roles(pack, state, cid)) & target_roles:
            out.append(cid)
    return out


def open_violations(state: dict | None) -> list[dict[str, Any]]:
    """Return open law violation records from ``state['law_violations']``."""
    raw = (state or {}).get("law_violations") or []
    return [v for v in raw if isinstance(v, dict) and v.get("status", "open") == "open"]


def record_violation(
    state: dict,
    *,
    actor_id: str,
    rule: dict[str, Any],
    kind: str,
    location_id: str | None,
    clock: dict | None = None,
    witnesses: list[str] | None = None,
    detail: str = "",
) -> dict[str, Any]:
    """Append an open violation to ``state['law_violations']`` unless an identical open one already exists."""
    log = state.setdefault("law_violations", [])
    rule_id = str(rule.get("id") or "")
    for existing in log:
        if (
            isinstance(existing, dict)
            and existing.get("status", "open") == "open"
            and existing.get("actor_id") == actor_id
            and existing.get("rule_id") == rule_id
            and existing.get("location_id") == location_id
        ):
            return existing

    nums = [
        int(m.group(1))
        for item in log
        if isinstance(item, dict) and (m := re.fullmatch(r"v(\d+)", str(item.get("id") or "")))
    ]
    vid = f"v{max(nums, default=0) + 1}"
    entry = {
        "id": vid,
        "rule_id": rule_id,
        "label": str(rule.get("label") or rule_id),
        "actor_id": actor_id,
        "kind": kind,
        "location_id": location_id,
        "clock": copy.deepcopy(clock if isinstance(clock, dict) else (state.get("clock") or {})),
        "enforcers": list(rule.get("enforcers") or rule.get("allow_roles") or []),
        "witnesses": list(dict.fromkeys([w for w in (witnesses or [actor_id]) if isinstance(w, str) and w])),
        "detail": str(detail or "")[:200],
        "status": "open",
    }
    log.append(entry)
    if len(log) > _MAX_VIOLATIONS:
        del log[:-_MAX_VIOLATIONS]
    return entry


def audit_positions(
    pack: dict | None,
    state: dict | None,
    *,
    clock: dict | None = None,
) -> list[dict[str, Any]]:
    """Audit all non-transit entities ('user' and cast) against location/curfew rules."""
    if not isinstance(state, dict):
        return []
    laws = get_world_laws(pack)
    if not laws["access_rules"]:
        return []
    entities = state.get("entities") or {}
    cast_ids = [
        c["char_id"] for c in ((pack or {}).get("cast") or [])
        if isinstance(c, dict) and isinstance(c.get("char_id"), str)
    ]
    candidates = ["user", *dict.fromkeys(cast_ids)]
    hits: list[dict[str, Any]] = []
    for eid in candidates:
        ent = entities.get(eid)
        if not isinstance(ent, dict):
            continue
        if ent.get("presence_mode") == "in_transit" or ent.get("transit"):
            continue
        loc_id = ent.get("location_id")
        if not loc_id:
            continue
        res = check_location_access(pack, state, eid, loc_id, clock=clock)
        if res["blocked_by"]:
            hits.append({
                "actor_id": eid,
                "location_id": loc_id,
                "rule": res["blocked_by"],
                "enforcement": "block",
            })
        for rule in res["violations"]:
            hits.append({
                "actor_id": eid,
                "location_id": loc_id,
                "rule": rule,
                "enforcement": "violation",
            })
    return hits


def _format_rule_line(rule: dict[str, Any]) -> str:
    parts = [f"[{rule['kind']}/{rule['enforcement']}] {rule['label']}"]
    if rule.get("locations"):
        parts.append("nơi: " + ", ".join(rule["locations"][:4]))
    if rule.get("channels"):
        parts.append("kênh: " + ", ".join(rule["channels"][:3]))
    if rule.get("hours"):
        h1, h2 = rule["hours"]
        parts.append(f"giờ: {h1:02d}h–{h2:02d}h")
    if rule.get("allow_roles"):
        parts.append("miễn trừ: " + ", ".join(rule["allow_roles"]))
    if rule.get("deny_roles"):
        parts.append("áp dụng cho: " + ", ".join(rule["deny_roles"]))
    if rule.get("enforcers"):
        parts.append("xử lý: " + ", ".join(rule["enforcers"]))
    return " · ".join(parts)


def summary_for_logic(pack: dict | None, state: dict | None, *, max_chars: int = 900) -> dict[str, Any]:
    """Build compact ``world_order`` dict for Logic/Director/Offscreen. Returns ``{}`` if empty."""
    raw_rules = ((pack or {}).get("rules") or {}).get("world_rules") or []
    laws = get_world_laws(pack)
    eff_clock = (state or {}).get("clock") or {}
    budget = max(120, int(max_chars))
    used = 0

    world_rules_out: list[str] = []
    for r in raw_rules:
        txt = " ".join(str(r or "").split()).strip()
        if not txt:
            continue
        clipped = txt[:160].rstrip()
        if used + len(clipped) > budget and (world_rules_out or used > 0):
            break
        world_rules_out.append(clipped)
        used += len(clipped)

    active_laws_out: list[str] = []
    for rule in laws["access_rules"]:
        if not is_hour_active(eff_clock, rule.get("hours")):
            continue
        line = _format_rule_line(rule)[:180]
        if used + len(line) > budget and (world_rules_out or active_laws_out):
            break
        active_laws_out.append(line)
        used += len(line)

    open_viols_out: list[dict[str, Any]] = []
    for v in open_violations(state)[-5:]:
        item = {
            "id": v.get("id"),
            "rule_id": v.get("rule_id"),
            "label": v.get("label"),
            "actor_id": v.get("actor_id"),
            "location_id": v.get("location_id"),
            "enforcers": list(v.get("enforcers") or []),
        }
        cost = len(str(item["label"] or "")) + 40
        if used + cost > budget and (world_rules_out or active_laws_out or open_viols_out):
            break
        open_viols_out.append(item)
        used += cost

    if not world_rules_out and not active_laws_out and not open_viols_out:
        return {}
    out: dict[str, Any] = {}
    if world_rules_out:
        out["world_rules"] = world_rules_out
    if active_laws_out:
        out["active_laws"] = active_laws_out
    if open_viols_out:
        out["open_violations"] = open_viols_out
    return out
