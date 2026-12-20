"""Spatial graph (parent tree + adjacent edges + sub-zones + runtime dynamic expansion)."""

from __future__ import annotations

import copy
import heapq
from difflib import SequenceMatcher
import re
import unicodedata

from .pools import BARRIER_POOL, DEFAULT_SUBZONES, barrier_id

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
        barrier = barrier_id(entry.get("barrier")) or "door_ajar"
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
        routes_norm = []
        for rt in node.get("routes") or []:
            if isinstance(rt, dict) and isinstance(rt.get("to"), str) and rt["to"] != lid:
                w = rt.get("travel_min", 5)
                w = 5 if isinstance(w, bool) or not isinstance(w, (int, float)) else max(1, min(180, int(round(w))))
                routes_norm.append({"to": rt["to"], "travel_min": w})
        out[lid] = {
            "name": _clean_text(node.get("name") or lid, 120) or lid,
            "parent": node.get("parent") if isinstance(node.get("parent"), str) and node.get("parent") in raw else None,
            "desc": _clean_text(node.get("desc") or "", 400),
            "tags": [str(t) for t in (node.get("tags") or []) if isinstance(t, str) and t.strip()],
            "travel_min": max(0, min(180, int(round(travel)))),
            "lore_ids": [str(x) for x in (node.get("lore_ids") or []) if isinstance(x, str)],
            "adjacent": adjacent_norm,
            "routes": routes_norm,
            "dynamic": bool(node.get("dynamic")),
            **({"scale": node["scale"]} if isinstance(node.get("scale"), str) else {}),
            **naming_fields(node),
        }
    return out


def naming_fields(node: dict) -> dict[str, Any]:
    """The optional fields that say what a place is called and whose it is (see ``places``), cleaned."""
    out: dict[str, Any] = {}
    for field in ("aliases", "owners"):
        values = node.get(field)
        kept = [_clean_text(v, 80) for v in values if isinstance(v, str) and v.strip()] if isinstance(values, list) else []
        if kept:
            out[field] = list(dict.fromkeys(kept))[:12]
    if isinstance(node.get("level"), int) and not isinstance(node["level"], bool):
        out["level"] = node["level"]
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
        # Travel-only links (a place across town is reachable, but it is not "adjacent")
        for rt in node.get("routes") or []:
            target = rt.get("to") if isinstance(rt, dict) else None
            if target and target in locations and target != lid:
                w = max(1, int(rt.get("travel_min") or 1))
                graph[lid].append((target, w))
                graph[target].append((lid, w))
    return graph


def neighbours(locations: dict[str, dict], lid: str | None) -> list[str]:
    """Places that share a door or a wall with ``lid``, whichever of the two declares the link."""
    out = [a.get("to") for a in (locations.get(lid or "") or {}).get("adjacent") or [] if isinstance(a, dict)]
    out += [o for o, node in locations.items() if any(isinstance(a, dict) and a.get("to") == lid for a in node.get("adjacent") or [])]
    return [o for o in dict.fromkeys(out) if o in locations and o != lid]


def travel_times(locations: dict[str, dict], origin: str | None) -> dict[str, int]:
    """Shortest minutes from ``origin`` to every place it reaches, over the whole network."""
    if not origin or origin not in locations:
        return {}
    graph = _build_graph(normalize_locations(None, {"locations": locations}))
    dist = {origin: 0}
    pq: list[tuple[int, str]] = [(0, origin)]
    while pq:
        cost, cur = heapq.heappop(pq)
        if cost > dist.get(cur, 10**9):
            continue
        for nxt, weight in graph.get(cur, ()):
            ncost = cost + weight
            if ncost < dist.get(nxt, 10**9):
                dist[nxt] = ncost
                heapq.heappush(pq, (ncost, nxt))
    return dist


def travel_time(locations: dict[str, dict], loc_a: str | None, loc_b: str | None) -> int | None:
    """Shortest minutes between two places, or ``None`` when nothing links them."""
    return travel_times(locations, loc_a).get(loc_b) if loc_b else None


def ancestors(locations: dict[str, dict], lid: str | None) -> list[str]:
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
    anc_a = set(ancestors(norm, loc_a))
    anc_b = set(ancestors(norm, loc_b))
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

    route_list: list[dict] = []
    raw_routes = proposal.get("routes")
    for rt in (raw_routes if isinstance(raw_routes, list) else []):
        if isinstance(rt, dict) and isinstance(rt.get("to"), str) and rt.get("to") in locations:
            w = rt.get("travel_min", 5)
            w = 5 if isinstance(w, bool) or not isinstance(w, (int, float)) else max(1, min(180, int(round(w))))
            route_list.append({"to": rt["to"], "travel_min": w})

    if not parent and not adj_list and not route_list:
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
    raw_barrier = proposal.get("barrier")
    barrier = raw_barrier if isinstance(raw_barrier, str) and raw_barrier in BARRIER_POOL else "door_ajar"

    node = {
        "name": name,
        "parent": parent or (locations[adj_list[0]].get("parent") if adj_list else None),
        "desc": desc,
        "tags": tags,
        "travel_min": travel_min,
        "lore_ids": [],
        "adjacent": [{"to": aid, "travel_min": 1, "barrier": barrier} for aid in adj_list],
        "routes": route_list,
        "dynamic": True,
    }
    if isinstance(proposal.get("scale"), str):
        node["scale"] = proposal["scale"]
    locations[new_id] = copy.deepcopy(node)
    for aid in adj_list:
        anchor = locations[aid]
        existing = list(anchor.get("adjacent") or [])
        existing.append({"to": new_id, "travel_min": 1, "barrier": barrier})
        anchor["adjacent"] = existing
    return new_id, locations[new_id], None


# ----------------------------------------------------------------------------- Dynamic place placement
# Where a newly mentioned place sits relative to the actor's current location, and how far it is.
PLACE_SCALE_POOL: dict[str, dict] = {
    "sub_area": {"label": "Khu nhỏ bên trong nơi hiện tại (quầy, góc, nhà vệ sinh của quán, ban công của phòng)",
                 "min": 1, "max": 2, "default": 1, "tags": ["indoor"]},
    "next_door": {"label": "Sát vách / thông cửa với nơi hiện tại (phòng bên cạnh, hành lang ngay ngoài cửa)",
                  "min": 1, "max": 2, "default": 1, "tags": ["indoor"]},
    "same_building": {"label": "Cùng tòa nhà / khuôn viên nhưng khác khu (tầng khác, sảnh, nhà xe, căn tin)",
                      "min": 2, "max": 6, "default": 3, "tags": ["indoor", "public"]},
    "nearby": {"label": "Gần đây, đi bộ vài phút (quán đầu ngõ, tiệm đối diện trường, bờ hồ gần đó)",
               "min": 4, "max": 15, "default": 8, "tags": ["public"]},
    "city": {"label": "Nơi khác trong thành phố, phải đi xe (rạp phim trung tâm, nhà bạn ở quận khác)",
             "min": 15, "max": 60, "default": 30, "tags": ["public"]},
    "far": {"label": "Xa, đi đường dài / liên tỉnh (về quê, sân bay, thành phố khác)",
            "min": 60, "max": 180, "default": 120, "tags": ["public"]},
}
DEFAULT_PLACE_SCALE = "nearby"


def create_dynamic_place(
    state: dict,
    name: str,
    *,
    origin: str | None,
    scale: str | None = None,
    parent: str | None = None,
    travel_min: object = None,
    tags: list[str] | None = None,
) -> tuple[str | None, dict | None, str | None]:
    """Create a runtime place anchored on the tree according to its scale.

    - sub_area      -> child of the origin
    - next_door     -> sibling of the origin with a door (adjacent edge)
    - same_building -> sibling under the origin's parent (or a short route when the origin is a root)
    - nearby/city/far -> outside the origin's whole branch: a travel route to its root, never "adjacent"
    An explicit, known ``parent`` (from the Logic LLM) always wins over the scale anchor.
    """
    locations = state.setdefault("locations", {})
    scale = scale if scale in PLACE_SCALE_POOL else DEFAULT_PLACE_SCALE
    spec = PLACE_SCALE_POOL[scale]
    raw = travel_min if isinstance(travel_min, (int, float)) and not isinstance(travel_min, bool) else spec["default"]
    minutes = max(spec["min"], min(spec["max"], int(round(raw))))
    origin = origin if origin in locations else None
    origin_parent = (locations.get(origin) or {}).get("parent") if origin else None
    origin_parent = origin_parent if origin_parent in locations else None
    proposal: dict = {"name": name, "travel_min": minutes, "tags": tags or list(spec["tags"]), "scale": scale}

    if parent and parent in locations:
        proposal["parent"] = parent
    elif not origin:
        return None, None, "missing_spatial_anchor"
    elif scale == "sub_area":
        proposal["parent"] = origin
    elif scale == "next_door":
        proposal["adjacent_to"] = origin
        proposal["barrier"] = "door_ajar"
    elif scale == "same_building":
        if origin_parent:
            proposal["parent"] = origin_parent
        else:
            proposal["routes"] = [{"to": origin, "travel_min": minutes}]
    else:
        root = ancestors(locations, origin)[-1]
        proposal["routes"] = [{"to": root, "travel_min": minutes}]
    return validate_and_create_location(state, proposal)


# ----------------------------------------------------------------------------- World-v2 Spatial Tree Helpers
def _slug_loc(text):
    s = unicodedata.normalize('NFKD', str(text or '')).encode('ascii', 'ignore').decode('ascii').lower()
    s = re.sub(r'[^a-z0-9]+', '_', s).strip('_')
    return s or 'id'


def location_breadcrumb(locations, loc_id):
    """Sinh breadcrumb tu node hien tai len root (co chong vong lap)."""
    if not loc_id or loc_id not in (locations or {}):
        return str(loc_id or "?")
    names, seen = [], set()
    cur = loc_id
    while cur and cur in locations and cur not in seen:
        seen.add(cur)
        node = locations[cur]
        names.append(node.get("name") or cur)
        cur = node.get("parent")
    return " > ".join(names)


def location_tags(locations, loc_id):
    """Tra ve tags cua node hien tai (khong de tag 'public' cua hanh lang lan sang phong rieng)."""
    if not loc_id or loc_id not in (locations or {}):
        return []
    node = locations[loc_id]
    own = list(node.get("tags") or [])
    if own:
        return own
    # Fallback len cha neu node con khong khai bao tag nao
    cur = node.get("parent")
    seen = {loc_id}
    while cur and cur in locations and cur not in seen:
        seen.add(cur)
        ptags = list(locations[cur].get("tags") or [])
        if ptags:
            return ptags
        cur = locations[cur].get("parent")
    return []


def inherited_lore_ids(locations, loc_id):
    """Ke thua lore_ids tu node hien tai len cac node cha."""
    lids, seen = [], set()
    cur = loc_id
    while cur and cur in (locations or {}) and cur not in seen:
        seen.add(cur)
        for lid in (locations[cur].get("lore_ids") or []):
            if lid not in lids:
                lids.append(lid)
        cur = locations[cur].get("parent")
    return lids


def candidate_locations(locations, current_loc_id, limit=8):
    """Loc toi da 5-8 node ung vien cuc bo quanh current_loc_id cho Pha 1A."""
    if not locations:
        return {"stay": "Ở nguyên vị trí hiện tại", "new_place": "Địa điểm mới phát sinh ngoài bản đồ"}
    cur = locations.get(current_loc_id) or {}
    cur_name = cur.get("name") or current_loc_id
    out = {"stay": f"Ở nguyên tại {cur_name}" if cur_name else "Ở nguyên vị trí hiện tại"}
    added = []
    parent_id = cur.get("parent")
    # 1. Node cha
    if parent_id and parent_id in locations:
        added.append(parent_id)
    # 2. Node con truc tiep
    for lid, node in locations.items():
        if node.get("parent") == current_loc_id and lid != current_loc_id and lid not in added:
            added.append(lid)
    # 3. Node anh em cung cha
    for lid, node in locations.items():
        if node.get("parent") == parent_id and lid != current_loc_id and lid not in added:
            added.append(lid)
    # 4. Cac node con cua root / cac dia diem khac de du ngu canh chuyen canh
    for lid in locations:
        if lid != current_loc_id and lid not in added:
            added.append(lid)
    for lid in added[: max(1, limit - 2)]:
        node = locations[lid]
        bc = location_breadcrumb(locations, lid)
        desc = (node.get("desc") or "")[:70]
        out[lid] = f"{bc}" + (f": {desc}" if desc else "")
    out["new_place"] = "Một địa điểm mới chưa có trong bản đồ hiện tại"
    return out


_LOC_FILLER = {
    "di", "xuong", "len", "ra", "vao", "toi", "den", "sang", "qua", "ve", "lai", "chay",
    "o", "tai", "trong", "ngoai", "phia", "ben", "gan", "khu", "co", "so", "truong", "cua",
    "cai", "cho", "moi", "nay", "kia", "do", "day",
}
_LOC_PHRASE_SYNONYMS = (
    (r"\b(?:can\s*tin|cang\s*tin|canteen|nha\s*an)\b", "cantin"),
    (r"\b(?:thu\s*vien)\b", "thuvien"),
    (r"\b(?:ky\s*tuc\s*xa|ktx)\b", "kytucxa"),
    (r"\b(?:phong\s*tro)\b", "phongtro"),
    (r"\b(?:cong\s*sau)\b", "congsau"),
    (r"\b(?:cong\s*truoc|cong\s*chinh)\b", "congchinh"),
    (r"\b(?:san\s*thuong)\b", "santhuong"),
    (r"\b(?:hanh\s*lang)\b", "hanhlang"),
)


def _norm_loc_str(s):
    plain = "".join(
        ch for ch in unicodedata.normalize("NFD", str(s or "").lower().replace("đ", "d"))
        if unicodedata.category(ch) != "Mn"
    )
    plain = re.sub(r"[^a-z0-9]+", " ", plain).strip()
    for pat, rep in _LOC_PHRASE_SYNONYMS:
        plain = re.sub(pat, rep, plain)
    toks = [t for t in plain.split() if t and t not in _LOC_FILLER]
    return toks


def find_matching_location(locations, query_name, query_id=""):
    """Case #10: Tim node dia diem co san trong toan bo locations de tranh tao node rac trung ten."""
    if not locations or (not query_name and not query_id):
        return None
    qid_norm = _slug_loc(query_id) if str(query_id or "").strip() else ""
    q_toks = _norm_loc_str(f"{query_name or ''} {query_id or ''}")
    if qid_norm and qid_norm in locations:
        return qid_norm
    q_clean = " ".join(q_toks)
    if not q_clean:
        return None

    best_lid, best_score = None, 0.0
    for lid, node in locations.items():
        if qid_norm and _slug_loc(lid) == qid_norm:
            return lid
        n_name = (node.get("name") if isinstance(node, dict) else str(node)) or lid
        n_toks = _norm_loc_str(n_name)
        id_toks = _norm_loc_str(lid)
        n_all = list(dict.fromkeys(n_toks + id_toks))
        n_clean = " ".join(n_toks) or lid.lower()
        if q_clean == n_clean:
            return lid
        q_set, n_set = set(q_toks), set(n_toks)
        inter_name = q_set & n_set
        inter_any = q_set & set(n_all)
        ratio = SequenceMatcher(None, q_clean, n_clean).ratio()
        containment = len(inter_name) / max(1, len(n_set)) if n_set else 0.0
        strong_hit = any(len(t) >= 5 for t in inter_any)
        # Neu khop 1 danh tu dia diem dac trung (>=5 ky tu, vd 'cantin') va khong xung dot tu rieng
        conflict_tokens = (n_set - q_set - {"b", "c"}) if len(n_set) > 1 else set()
        if q_set == n_set and q_set:
            score = 0.99
        elif strong_hit and len(inter_any) == len(n_set):
            score = 0.95
        elif strong_hit and not any(len(t) >= 2 for t in conflict_tokens):
            score = 0.85
        elif containment >= 0.75:
            score = 0.82
        else:
            score = ratio
        if score > best_score:
            best_lid, best_score = lid, score
    return best_lid if best_score >= 0.78 else None
