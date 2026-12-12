"""Spatial graph (parent tree + adjacent edges + sub-zones + runtime dynamic expansion)."""

from __future__ import annotations

import copy
import heapq
import re
import unicodedata

from .pools import BARRIER_POOL, DEFAULT_SUBZONES

_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f-\x9f<>]")


def _clean_text(value: object, limit: int = 240) -> str:
    if not isinstance(value, str):
        return ""
    cleaned = " ".join(_CONTROL_RE.sub(" ", value).split()).strip()
    return cleaned[:limit]


def slugify_location(name: str) -> str:
    """Convert a Vietnamese/English place name into a clean ASCII snake_case ID."""
    text = unicodedata.normalize("NFKD", str(name or "").casefold().replace("đ", "d"))
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = re.sub(r"[^a-z0-9]+", "_", text).strip("_")
    return text[:48] or "dia_diem_moi"


def normalize_subzone(label: object) -> str:
    """Normalize a built-in or dynamic in-room sub-zone identifier."""
    cleaned = _clean_text(label, limit=60)
    if not cleaned:
        return "main_area"
    lowered = cleaned.casefold()
    aliases = {
        "main": "main_area",
        "ban chung": "main_area",
        "bàn chung": "main_area",
        "goc": "corner",
        "góc": "corner",
        "góc phòng": "corner",
        "cua": "doorway",
        "cửa": "doorway",
        "nguong cua": "doorway",
        "ngưỡng cửa": "doorway",
        "ban cong": "window_balcony",
        "ban công": "window_balcony",
        "cửa sổ": "window_balcony",
    }
    if lowered in DEFAULT_SUBZONES:
        return lowered
    if lowered in aliases:
        return aliases[lowered]
    return cleaned


def _parse_adjacent_entry(entry: object) -> tuple[str, int, str] | None:
    if isinstance(entry, str) and entry.strip():
        return entry.strip(), 1, "door_ajar"
    if isinstance(entry, dict):
        target = entry.get("to") or entry.get("id")
        if not isinstance(target, str) or not target.strip():
            return None
        mins = entry.get("travel_min", 1)
        if isinstance(mins, bool) or not isinstance(mins, (int, float)):
            mins = 1
        mins = max(0, min(180, int(round(mins))))
        barrier = entry.get("barrier") if entry.get("barrier") in BARRIER_POOL else "door_ajar"
        return target.strip(), mins, barrier
    return None


def normalize_locations(pack: dict | None, state: dict | None = None) -> dict[str, dict]:
    """Return a clean normalized locations graph merging pack and state overrides."""
    raw = (state or {}).get("locations") or (pack or {}).get("locations") or {}
    out: dict[str, dict] = {}
    for lid, node in raw.items():
        if not isinstance(lid, str) or not lid.strip() or not isinstance(node, dict):
            continue
        travel = node.get("travel_min", 0)
        if isinstance(travel, bool) or not isinstance(travel, (int, float)):
            travel = 0
        adjacent_norm = []
        for adj in node.get("adjacent") or []:
            parsed = _parse_adjacent_entry(adj)
            if parsed and parsed[0] != lid:
                adjacent_norm.append({"to": parsed[0], "travel_min": parsed[1], "barrier": parsed[2]})
        out[lid] = {
            "name": _clean_text(node.get("name") or lid, 120) or lid,
            "parent": node.get("parent") if isinstance(node.get("parent"), str) and node.get("parent") in raw else None,
            "desc": _clean_text(node.get("desc") or "", 400),
            "tags": [str(t) for t in (node.get("tags") or []) if isinstance(t, str) and t.strip()],
            "travel_min": max(0, min(180, int(round(travel)))),
            "lore_ids": [str(x) for x in (node.get("lore_ids") or []) if isinstance(x, str)],
            "adjacent": adjacent_norm,
            "dynamic": bool(node.get("dynamic")),
        }
    return out


def _build_graph(locations: dict[str, dict]) -> dict[str, list[tuple[str, int]]]:
    graph: dict[str, list[tuple[str, int]]] = {lid: [] for lid in locations}
    for lid, node in locations.items():
        parent = node.get("parent")
        if parent and parent in locations and parent != lid:
            w = max(1, int(node.get("travel_min") or 1))
            graph[lid].append((parent, w))
            graph[parent].append((lid, w))
        for adj in node.get("adjacent") or []:
            target = adj.get("to") if isinstance(adj, dict) else None
            if target and target in locations and target != lid:
                w = max(0, int(adj.get("travel_min") if adj.get("travel_min") is not None else 1))
                graph[lid].append((target, w))
                graph[target].append((lid, w))
    return graph


def travel_time(locations: dict[str, dict], loc_a: str | None, loc_b: str | None) -> int | None:
    """Compute shortest travel time (minutes) across parent tree and adjacent edges."""
    if not loc_a or not loc_b or loc_a not in locations or loc_b not in locations:
        return None
    if loc_a == loc_b:
        return 0
    norm = normalize_locations(None, {"locations": locations})
    graph = _build_graph(norm)
    dist = {loc_a: 0}
    pq: list[tuple[int, str]] = [(0, loc_a)]
    while pq:
        cost, cur = heapq.heappop(pq)
        if cur == loc_b:
            return cost
        if cost > dist.get(cur, 10**9):
            continue
        for nxt, weight in graph.get(cur, ()):
            ncost = cost + weight
            if ncost < dist.get(nxt, 10**9):
                dist[nxt] = ncost
                heapq.heappush(pq, (ncost, nxt))
    return None


def _ancestors(locations: dict[str, dict], lid: str | None) -> list[str]:
    chain: list[str] = []
    seen: set[str] = set()
    cur = lid
    while cur and cur in locations and cur not in seen:
        seen.add(cur)
        chain.append(cur)
        cur = locations[cur].get("parent")
    return chain


def proximity(locations: dict[str, dict], loc_a: str | None, loc_b: str | None) -> str:
    """Classify spatial relationship between two locations."""
    if not loc_a or not loc_b or loc_a not in locations or loc_b not in locations:
        return "unknown"
    if loc_a == loc_b:
        return "same_node"
    norm = normalize_locations(None, {"locations": locations})
    for adj in norm[loc_a].get("adjacent") or []:
        if adj.get("to") == loc_b:
            return "adjacent"
    for adj in norm[loc_b].get("adjacent") or []:
        if adj.get("to") == loc_a:
            return "adjacent"
    pa, pb = norm[loc_a].get("parent"), norm[loc_b].get("parent")
    if pa and pa == pb:
        return "sibling_same_parent"
    anc_a = set(_ancestors(norm, loc_a))
    anc_b = set(_ancestors(norm, loc_b))
    if anc_a & anc_b:
        return "same_branch"
    return "distant"


def barrier_between(locations: dict[str, dict], loc_a: str | None, loc_b: str | None) -> dict:
    """Resolve the acoustic/visual barrier between two locations (or within the same node)."""
    norm = normalize_locations(None, {"locations": locations})
    if loc_a == loc_b and loc_a in norm:
        tags = set(norm[loc_a].get("tags") or [])
        if "indoor" in tags or "private_possible" in tags:
            return dict(BARRIER_POOL["shared_room"])
        return dict(BARRIER_POOL["open_air"])
    if loc_a in norm and loc_b in norm:
        for src, dst in ((loc_a, loc_b), (loc_b, loc_a)):
            for adj in norm[src].get("adjacent") or []:
                if adj.get("to") == dst and adj.get("barrier") in BARRIER_POOL:
                    return dict(BARRIER_POOL[adj["barrier"]])
        tags_a = set(norm[loc_a].get("tags") or [])
        tags_b = set(norm[loc_b].get("tags") or [])
        if "soundproof" in tags_a or "soundproof" in tags_b:
            return dict(BARRIER_POOL["soundproof_locked"])
        if proximity(norm, loc_a, loc_b) == "sibling_same_parent" and ("indoor" in tags_a or "indoor" in tags_b):
            return dict(BARRIER_POOL["closed_curtain_glass"])
    return dict(BARRIER_POOL["soundproof_locked"])


def validate_and_create_location(
    state: dict,
    proposal: dict,
    *,
    fallback_parent: str | None = None,
) -> tuple[str | None, dict | None, str | None]:
    """Validate and register a new runtime location node on state['locations'].

    Returns (new_loc_id, created_node_dict, error_reason). Mutates state['locations']
    only when validation succeeds.
    """
    if not isinstance(state, dict) or not isinstance(proposal, dict):
        return None, None, "invalid_input"
    name = _clean_text(proposal.get("name"), 100)
    if not name or len(name) < 2:
        return None, None, "missing_name"

    locations = state.setdefault("locations", {})
    if not isinstance(locations, dict):
        return None, None, "invalid_locations_map"

    parent = proposal.get("parent") if isinstance(proposal.get("parent"), str) else None
    if parent and parent not in locations:
        return None, None, "unknown_parent"

    raw_adj = proposal.get("adjacent_to")
    adj_list: list[str] = []
    if isinstance(raw_adj, str) and raw_adj.strip():
        adj_list = [raw_adj.strip()]
    elif isinstance(raw_adj, list):
        adj_list = [x.strip() for x in raw_adj if isinstance(x, str) and x.strip()]
    adj_list = [aid for aid in dict.fromkeys(adj_list) if aid in locations]
    if raw_adj and not adj_list:
        return None, None, "unknown_adjacent_anchor"

    if not parent and not adj_list:
        if fallback_parent and fallback_parent in locations:
            parent = fallback_parent
        else:
            return None, None, "missing_spatial_anchor"

    requested_id = proposal.get("id")
    base_id = slugify_location(requested_id if isinstance(requested_id, str) and requested_id.strip() else name)
    new_id = base_id
    suffix = 2
    while new_id in locations:
        new_id = f"{base_id}_{suffix}"
        suffix += 1

    raw_travel = proposal.get("travel_min", 2)
    if isinstance(raw_travel, bool) or not isinstance(raw_travel, (int, float)):
        raw_travel = 2
    travel_min = max(1, min(180, int(round(raw_travel))))

    tags = [t.strip() for t in (proposal.get("tags") or []) if isinstance(t, str) and t.strip()][:8]
    if not tags:
        tags = ["indoor"]
    desc = _clean_text(proposal.get("desc") or f"Khu vực mở rộng: {name}.", 300)
    barrier = proposal.get("barrier") if proposal.get("barrier") in BARRIER_POOL else "door_ajar"

    node = {
        "name": name,
        "parent": parent or (locations[adj_list[0]].get("parent") if adj_list else None),
        "desc": desc,
        "tags": tags,
        "travel_min": travel_min,
        "lore_ids": [],
        "adjacent": [{"to": aid, "travel_min": 1, "barrier": barrier} for aid in adj_list],
        "dynamic": True,
    }
    locations[new_id] = copy.deepcopy(node)
    for aid in adj_list:
        anchor = locations[aid]
        existing = list(anchor.get("adjacent") or [])
        existing.append({"to": new_id, "travel_min": 1, "barrier": barrier})
        anchor["adjacent"] = existing
    return new_id, locations[new_id], None
