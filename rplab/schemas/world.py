"""World Pack (world-v2 / rplab-world-1), Session State bootstrap, and legacy compatibility."""

import copy
import datetime
import json
import os
import re

from rplab.domains.pronouns import (
    DEFAULT_PRONOUN_DEFAULTS,
    _infer_dialect,
    _parse_pronoun_pair,
    _resolve_sparse_edge,
    adapt_call,
    co_located_npcs,
    gender_of,
    infer_reciprocal,
    norm_gender,
    resolve_pronouns,
)
from rplab.domains.living_world import SCHEDULE_SLOTS
from rplab.domains.spatial import location_breadcrumb, location_tags
from rplab.domains.time_engine import WEEKDAYS_VI
from rplab.world import laws
from .cards import (
    FormatError,
    _auto_keywords,
    _split_list,
    ccv3_to_char,
    char_to_internal,
    extract_v1_char_world_data,
    fill_placeholders,
    slug,
    upgrade_char_v1_to_v2,
)

def _guess_location_tags(loc_id, text):
    s = f"{loc_id} {text}".lower()
    tags = []
    if any(k in s for k in ("phòng", "phong_", "ktx", "nhà", "nha_", "thư viện", "thu_vien", "giảng đường", "giang_duong", "căn tin", "can_tin", "quán", "quan_", "hội trường", "hoi_truong")):
        tags.append("indoor")
    if any(k in s for k in ("phòng 3", "phong_3", "phòng riêng", "phòng trọ", "xóm trọ", "riêng tư", "kín đáo", "ký túc", "ktx", "góc", "hồ sen", "ho_sen", "tầng 4", "tang_4", "boarding")):
        tags.append("private_possible")
    if "private_possible" not in tags and any(k in s for k in ("căn tin", "can_tin", "giảng đường", "giang_duong", "cổng", "cong_", "sân", "san_", "hành lang", "hanh_lang", "thư viện", "thu_vien", "hội trường", "hoi_truong", "trạm", "tram_")):
        tags.append("public")
    return list(dict.fromkeys(tags))


def _parse_v1_clock(time_str):
    """Co gang doc gio/phut/thu tu chuoi thoi gian v1 (vd: '12 giờ 30 trưa thứ Hai')."""
    s = (time_str or "").lower()
    hour, minute = 12, 0
    m = re.search(r"(\d{1,2})\s*(?:giờ|g|h|:)\s*(\d{1,2})?", s)
    if m:
        hour = int(m.group(1))
        minute = int(m.group(2) or 0)
        if ("chiều" in s or "tối" in s or "đêm" in s) and 1 <= hour < 12:
            hour += 12
        elif "trưa" in s and 1 <= hour <= 4:
            hour += 12
    # 2027-08-30 la Thu Hai
    day = 30
    for idx, wd in enumerate(WEEKDAYS_VI):
        if wd.lower() in s:
            # 2027-08-30 is Monday (idx 0)
            day = 30 + idx
            break
    dt = datetime.datetime(2027, 8, 30, hour % 24, minute % 60) + datetime.timedelta(days=day - 30)
    return {
        "mode": "calendar",
        "start": {"year": dt.year, "month": dt.month, "day": dt.day, "hour": dt.hour, "minute": dt.minute},
    }


def _resolve_char_from_disk(char_id, search_dirs=()):
    for d in search_dirs:
        if not d:
            continue
        p = os.path.join(d, f"{char_id}.json")
        if os.path.exists(p):
            try:
                with open(p, encoding="utf-8-sig") as char_file:
                    return json.load(char_file)
            except Exception:
                pass
    return None


def _norm_location_node(loc_id, val):
    if isinstance(val, dict):
        desc = (val.get("desc") or val.get("description") or "").strip()
        if not val.get("desc"):
            extra = []
            if val.get("zone"):
                extra.append(f"Vị trí: {val['zone']}")
            if val.get("vibe"):
                extra.append(f"Không khí: {val['vibe']}")
            if val.get("typical_activities"):
                acts = val["typical_activities"]
                extra.append("Hoạt động: " + ("; ".join(acts) if isinstance(acts, list) else str(acts)))
            if val.get("peak_hours"):
                extra.append(f"Giờ cao điểm: {val['peak_hours']}")
            if extra:
                desc = (desc + ("\n" if desc else "") + " · ".join(extra)).strip()
        tags = list(val.get("tags") or [])
        if not tags:
            tags = _guess_location_tags(loc_id, f"{val.get('name', '')} {desc}")
        return {
            "name": (val.get("name") or loc_id).strip(),
            "parent": val.get("parent"),
            "desc": desc,
            "tags": tags,
            "travel_min": int(val.get("travel_min") or 0),
            "lore_ids": list(val.get("lore_ids") or []),
            # Phong sat vach / tuyen duong xa: spatial.normalize_locations kiem tra chi tiet
            **({"adjacent": list(val["adjacent"])} if isinstance(val.get("adjacent"), list) else {}),
            **({"routes": list(val["routes"])} if isinstance(val.get("routes"), list) else {}),
            **({"scale": val["scale"]} if isinstance(val.get("scale"), str) else {}),
        }
    s = str(val or "").strip()
    if ":" in s:
        name, desc = s.split(":", 1)
    else:
        name, desc = s or loc_id, ""
    return {
        "name": name.strip(),
        "parent": None,
        "desc": desc.strip(),
        "tags": _guess_location_tags(loc_id, s),
        "travel_min": 5,
        "lore_ids": [],
    }


def upgrade_world_v1_to_v2(obj, search_dirs=()):
    """Nang cap rplab-world-1 hoac rplab-group-1 -> world-v2."""
    fmt = obj.get("format")
    if fmt == "world-v2":
        return copy.deepcopy(obj)
    if fmt == "rplab-group-1":
        locations = {k: _norm_location_node(k, v) for k, v in (obj.get("locations") or {}).items()}
        st = obj.get("state") or {}
        characters, cast, edges = {}, [], {}
        for c in obj.get("cast") or []:
            cid = c["id"]
            f = c.get("fields") or {}
            tone = f.get("cach_noi", "")
            char_v2 = {
                "format": "char-v2",
                "id": cid,
                "meta": {"name": c["name"], "aliases": c.get("aliases") or [c["name"].split()[-1]], "age": c.get("age") or 20, "gender": "không rõ", "fictional": True},
                "core": {"one_liner": c.get("short", c["name"])[:140], "personality": _split_list(f.get("tinh_cach", c.get("short", ""))), "values": "", "boundaries": []},
                "voice": {
                    "dialect": _infer_dialect(tone),
                    "tone": tone,
                    "pronoun_defaults": copy.deepcopy(DEFAULT_PRONOUN_DEFAULTS),
                    "modes": {
                        "in_person": {"style": "Văn nói trực tiếp, lồng cử chỉ vào văn xuôi.", "tics": [], "samples": []},
                        "texting": {"style": "Tin nhắn ngắn tách dòng.", "samples": []},
                    },
                },
                "appearance": {"summary": f.get("ngoai_hinh", ""), "outfits": {"default": "Trang phục thường ngày"}},
                "modules": ([{"id": "mod_qua_khu", "type": "backstory", "activation": "keyword", "when": "Khi nhắc quá khứ.", "keywords": _auto_keywords(f["qua_khu"]), "content": f["qua_khu"]}] if f.get("qua_khu") else []),
            }
            characters[cid] = char_v2
            secrets = []
            if f.get("bi_mat"):
                secrets.append({"id": f"sec_{cid}_01", "text": f["bi_mat"], "known_by": [cid], "reveal_when": "khi bị hỏi thẳng hoặc tình huống ép buộc", "keywords": _auto_keywords(f["bi_mat"])})
            cast.append({
                "char_id": cid,
                "role_in_world": c.get("short", ""),
                "start_location": st.get("dia_diem") if cid in (st.get("co_mat") or []) else next(iter(locations), ""),
                "start_outfit": "default",
                "goal": "",
                "secrets": secrets,
            })
            if f.get("quan_he"):
                edges.setdefault(cid, {})
                char_v2["modules"].append({
                    "id": "mod_quan_he",
                    "type": "backstory",
                    "activation": "constant",
                    "when": "Quan hệ nhân vật trong thế giới.",
                    "keywords": [],
                    "content": str(f["quan_he"]).strip(),
                })
        return {
            "format": "world-v2",
            "id": slug(obj.get("name", "world")),
            "meta": {"name": obj.get("name", "Thế giới"), "genre": "Đời thường"},
            "rules": {"writing_style": obj.get("system", ""), "world_rules": []},
            "user": {"id": "user", "name": obj.get("user", "User"), "aliases": [], "persona": obj.get("user_persona", "")},
            "clock": _parse_v1_clock(st.get("thoi_gian", "")),
            "locations": locations,
            "lore": [{"id": e.get("id") or slug(e.get("title", "lore")), "title": e.get("title", ""), "activation": "director", "keys": [], "when": "", "content": e.get("content", "")} for e in obj.get("lorebook") or []],
            "characters": characters,
            "cast": cast,
            "relationships": {"auto_bootstrap": True, "edges": edges},
            "initial_facts": [],
            "opening": {"user_start_location": st.get("dia_diem") or next(iter(locations), ""), "tension": int(st.get("do_cang", 1)), "channel_type": "in_person", "narration": obj.get("opening", "")},
        }

    if fmt != "rplab-world-1":
        raise FormatError("File không phải world-v2, rplab-world-1 hoặc rplab-group-1")

    locations = {k: _norm_location_node(k, v) for k, v in (obj.get("dia_diem") or {}).items()}
    mo = obj.get("mo_dau") or {}
    st = mo.get("trang_thai") or {}
    start_loc = st.get("dia_diem") or next(iter(locations), "")
    co_mat = list(st.get("co_mat") or [])
    characters, cast, edges = {}, [], {}
    other_locs = [k for k in locations if k != start_loc]

    for idx, c in enumerate(obj.get("nhan_vat") or []):
        if isinstance(c, str):
            resolved = _resolve_char_from_disk(c, search_dirs)
            if not resolved:
                raise FormatError(f"Nhân vật '{c}' chỉ được tham chiếu theo id: hãy nhúng nội dung nhân vật vào world hoặc nạp file nhân vật riêng.")
            c = resolved
        v2_char = upgrade_char_v1_to_v2(c)
        cid = v2_char["id"]
        characters[cid] = v2_char
        wdata = extract_v1_char_world_data(c)
        c_loc = start_loc if cid in co_mat else (other_locs[idx % len(other_locs)] if other_locs else start_loc)
        cast.append({
            "char_id": cid,
            "role_in_world": v2_char["core"]["one_liner"],
            "start_location": c_loc,
            "start_outfit": "default",
            "goal": wdata["goal"],
            "secrets": wdata["secrets"],
        })
        # Chuyen xung_ho + quan_he tu v1 -> relationships.edges
        xh = wdata["xung_ho"]
        qh = wdata["quan_he"]
        all_targets = set(xh.keys()) | set(qh.keys())
        for raw_t in all_targets:
            if raw_t == "mac_dinh":
                continue
            tid = "user" if raw_t == "nguoi_choi" else raw_t
            pair = _parse_pronoun_pair(xh.get(raw_t) or xh.get("mac_dinh", "tui - ông/bà"))
            tag = (qh.get(raw_t) or "quen biết").strip()
            lvl = 75 if any(k in tag.lower() for k in ("thân", "người yêu", "chung phòng")) else 55
            edges.setdefault(cid, {})[tid] = {
                "tag": tag[:80],
                "level": lvl,
                "default": {**pair, "ref_3rd": tid},
                "overrides": {
                    "tense": {"self": "tôi", "call": pair["call"]},
                },
            }

    pc = obj.get("nguoi_choi") or {}
    return {
        "format": "world-v2",
        "id": slug(obj.get("ten", "world")),
        "meta": {"name": obj.get("ten", "Thế giới"), "genre": "Đời thường"},
        "rules": {"writing_style": obj.get("luat", ""), "world_rules": []},
        "user": {
            "id": "user",
            "name": pc.get("ten", "User"),
            "aliases": list(pc.get("goi") or []),
            **({"gender": norm_gender(pc.get("gioi_tinh"))} if pc.get("gioi_tinh") else {}),
            "persona": (pc.get("mo_ta") or "").strip(),
        },
        "clock": _parse_v1_clock(st.get("thoi_gian", "")),
        "locations": locations,
        "lore": [
            {
                "id": e.get("id") or slug(e.get("tieu_de", "lore")),
                "title": e.get("tieu_de", ""),
                "activation": "director",
                "keys": [],
                "when": "",
                "content": e.get("noi_dung", ""),
            }
            for e in (obj.get("lore") or [])
        ],
        "characters": characters,
        "cast": cast,
        "relationships": {"auto_bootstrap": True, "edges": edges},
        "initial_facts": [],
        "opening": {
            "user_start_location": start_loc,
            "tension": int(st.get("do_cang", 1)),
            "channel_type": "in_person",
            "narration": mo.get("loi_dan", ""),
        },
    }


def _safe_int(val, default):
    if val is None or isinstance(val, bool):
        return default
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


def _normalize_world_v2(w, search_dirs=()):
    """Chuan hoa 1 world-v2 hoan chinh -> pack noi bo."""
    warn = []
    raw_locs = w.get("locations")
    if raw_locs is not None and not isinstance(raw_locs, dict):
        raise FormatError("locations phải là object map {id: {...}}")
    raw_cast = w.get("cast")
    if raw_cast is not None and not isinstance(raw_cast, list):
        raise FormatError("cast phải là mảng danh sách nhân vật")

    # Ho tro nhieu cach cung cap character card trong world-v2:
    # 1) w["characters"] (dict hoac list)  2) cast[].char  3) file tren dia
    chars_raw = {}
    raw_map = w.get("characters")
    if isinstance(raw_map, dict):
        for k, v in raw_map.items():
            if isinstance(v, dict):
                chars_raw[v.get("id") or k] = v
    elif isinstance(raw_map, list):
        for v in raw_map:
            if isinstance(v, dict) and v.get("id"):
                chars_raw[v["id"]] = v

    characters = {}
    cast_out = []
    for entry in (raw_cast or []):
        if not isinstance(entry, dict):
            raise FormatError("Mỗi phần tử trong cast phải là object JSON")
        cid = entry.get("char_id")
        if not cid:
            raise FormatError("Mục cast thiếu char_id")
        c_obj = entry.get("char") or entry.get("character") or chars_raw.get(cid) or _resolve_char_from_disk(cid, search_dirs)
        if not c_obj or not isinstance(c_obj, dict):
            raise FormatError(f"Không tìm thấy dữ liệu nhân vật cho char_id '{cid}'")
        v2_c = upgrade_char_v1_to_v2(c_obj)
        characters[cid] = v2_c
        if v2_c["meta"].get("age") is None:
            warn.append(f"{v2_c['meta']['name']}: chưa ghi tuổi.")
        secrets_out = []
        raw_secrets = entry.get("secrets") if isinstance(entry.get("secrets"), list) else []
        for i, s in enumerate(raw_secrets):
            if isinstance(s, str):
                stxt = s.strip()
                if stxt:
                    secrets_out.append({
                        "id": f"sec_{cid}_{i + 1:02d}",
                        "text": stxt,
                        "known_by": [cid],
                        "reveal_when": "",
                        "keywords": _auto_keywords(stxt),
                    })
            elif isinstance(s, dict) and str(s.get("text") or "").strip():
                stxt = str(s.get("text") or "").strip()
                rwhen = str(s.get("reveal_when") or "").strip()
                kb = s.get("known_by")
                secrets_out.append({
                    "id": s.get("id") or f"sec_{cid}_{i + 1:02d}",
                    "text": stxt,
                    "known_by": list(kb) if isinstance(kb, list) and kb else [cid],
                    "reveal_when": rwhen,
                    "keywords": list(s.get("keywords") or _auto_keywords(stxt, rwhen)),
                })
        cast_entry = {
            "char_id": cid,
            "role_in_world": str(entry.get("role_in_world") or v2_c["core"]["one_liner"] or "").strip(),
            "start_location": entry.get("start_location") or "",
            "start_outfit": entry.get("start_outfit") or "default",
            "goal": str(entry.get("goal") or "").strip(),
            "secrets": secrets_out,
        }
        if entry.get("reciprocate") is not None:
            cast_entry["reciprocate"] = entry.get("reciprocate")
        if isinstance(entry.get("schedule_hint"), dict):
            cast_entry["schedule_hint"] = dict(entry["schedule_hint"])
        if laws.norm_role_list(entry.get("social_role")):
            cast_entry["social_role"] = entry["social_role"].strip() if isinstance(entry.get("social_role"), str) else laws.norm_role_list(entry.get("social_role"))
        cast_out.append(cast_entry)

    # Chuan hoa locations
    locations = {lid: _norm_location_node(lid, lval) for lid, lval in (raw_locs or {}).items()}
    first_loc = next(iter(locations), "")
    for c in cast_out:
        if not c["start_location"] or c["start_location"] not in locations:
            c["start_location"] = first_loc
        if "schedule_hint" in c:
            sched = {}
            for slot, loc in c["schedule_hint"].items():
                if slot in SCHEDULE_SLOTS and loc in locations:
                    sched[slot] = loc
                else:
                    warn.append(f"{c['char_id']}: bỏ lịch sinh hoạt '{slot}' → '{loc}' (buổi hoặc địa điểm không có).")
            if sched:
                c["schedule_hint"] = sched
            else:
                del c["schedule_hint"]

    # Chuan hoa clock
    clk = w.get("clock") if isinstance(w.get("clock"), dict) else {}
    st_clk = clk.get("start") if isinstance(clk.get("start"), dict) else {}
    clock = {
        "mode": clk.get("mode", "calendar"),
        "start": {
            "year": _safe_int(st_clk.get("year"), 2027),
            "month": _safe_int(st_clk.get("month"), 8),
            "day": _safe_int(st_clk.get("day"), 28),
            "hour": _safe_int(st_clk.get("hour"), 12),
            "minute": _safe_int(st_clk.get("minute"), 30),
        },
    }

    # Chuan hoa lore (cuu truong hop file dat nham 'modules' / 'keywords' o cap world)
    raw_lore = list(w.get("lore") or []) if isinstance(w.get("lore"), list) else []
    if not raw_lore and isinstance(w.get("modules"), list):
        raw_lore = list(w.get("modules") or [])
        if raw_lore:
            warn.append("File dùng 'modules' ở cấp world thay vì 'lore'; đã tự động chuyển sang 'lore'.")
    lore = []
    for e in raw_lore:
        if not isinstance(e, dict):
            continue
        keys = list(e.get("keys") or e.get("keywords") or []) if isinstance(e.get("keys") or e.get("keywords"), list) else []
        title = str(e.get("title") or e.get("when") or e.get("id") or "").strip()
        lore.append({
            "id": e.get("id") or slug(title or "lore"),
            "title": title,
            "activation": e.get("activation") or ("constant" if e.get("constant") else "keyword" if keys else "director"),
            "keys": keys,
            "when": str(e.get("when") or "").strip(),
            "content": str(e.get("content") or "").strip(),
            **({"entities": list(e["entities"])} if isinstance(e.get("entities"), list) else {}),
            **({"known_by": list(e["known_by"])} if isinstance(e.get("known_by"), list) else {}),
            **({"status": e["status"]} if isinstance(e.get("status"), str) else {}),
        })
    core_w = w.get("core") if isinstance(w.get("core"), dict) else {}
    core_bits = []
    if core_w.get("one_liner"):
        core_bits.append(str(core_w["one_liner"]).strip())
    if core_w.get("atmosphere"):
        core_bits.append("Không khí: " + str(core_w["atmosphere"]).strip())
    if core_w.get("core_pillars"):
        pillars = core_w["core_pillars"]
        core_bits.append("Trụ cột: " + ("; ".join(pillars) if isinstance(pillars, list) else str(pillars)))
    if core_w.get("social_dynamics"):
        sd = core_w["social_dynamics"]
        core_bits.append("Xã hội: " + ("; ".join(sd) if isinstance(sd, list) else str(sd)))
    if core_bits and not any(e.get("id") == "lore_world_core" for e in lore):
        lore.insert(0, {
            "id": "lore_world_core",
            "title": "Bối cảnh tổng quan thế giới",
            "activation": "constant",
            "keys": [],
            "when": "",
            "content": "\n".join(core_bits),
        })

    user_raw = w.get("user") if isinstance(w.get("user"), dict) else {}
    user_obj = {
        "id": "user",
        "name": str(user_raw.get("name") or "User").strip(),
        "aliases": list(user_raw.get("aliases") or []) if isinstance(user_raw.get("aliases"), list) else [],
        "gender": norm_gender(user_raw.get("gender")),
        "persona": str(user_raw.get("persona") or "").strip(),
    }
    if laws.norm_role_list(user_raw.get("social_role")):
        user_obj["social_role"] = user_raw["social_role"].strip() if isinstance(user_raw.get("social_role"), str) else laws.norm_role_list(user_raw.get("social_role"))

    op_raw = w.get("opening") if isinstance(w.get("opening"), dict) else {}
    opening = {
        "user_start_location": op_raw.get("user_start_location") if op_raw.get("user_start_location") in locations else first_loc,
        "tension": _safe_int(op_raw.get("tension"), 1),
        "channel_type": op_raw.get("channel_type") or "in_person",
        "narration": str(op_raw.get("narration") or "").strip(),
    }

    rel_raw = w.get("relationships") if isinstance(w.get("relationships"), dict) else {}
    raw_edges = rel_raw.get("edges") if isinstance(rel_raw.get("edges"), dict) else {}
    edges = copy.deepcopy(raw_edges)
    # Dien lai ref_3rd neu bi trung id
    name_map = {
        "user": user_obj["name"],
        **{
            cid: (str(((characters[cid].get("meta") or {}).get("name") or cid)).split() or [cid])[-1]
            for cid in characters
        },
    }
    for src_id, targets in list(edges.items()):
        if not isinstance(targets, dict):
            edges.pop(src_id, None)
            continue
        for tgt_id, edge in list(targets.items()):
            if not isinstance(edge, dict):
                targets.pop(tgt_id, None)
                continue
            if not isinstance(edge.get("default"), dict):
                edge["default"] = {"self": "tui", "call": name_map.get(tgt_id, tgt_id)}
            d = edge["default"]
            if not d.get("ref_3rd") or d.get("ref_3rd") == tgt_id:
                d["ref_3rd"] = name_map.get(tgt_id, tgt_id)

    rules = w.get("rules") if isinstance(w.get("rules"), dict) else {}
    norm_laws = laws.normalize_world_laws(rules.get("world_laws"))
    rules_out = {
        "writing_style": str(rules.get("writing_style") or "").strip(),
        "world_rules": list(rules.get("world_rules") or core_w.get("world_rules") or []),
    }
    if norm_laws["roles"] or norm_laws["access_rules"]:
        rules_out["world_laws"] = norm_laws
    meta = w.get("meta") if isinstance(w.get("meta"), dict) else {}
    raw_facts = w.get("initial_facts") if isinstance(w.get("initial_facts"), list) else []
    pack = {
        "format": "world-v2",
        "id": w.get("id") or slug(meta.get("name", "world")),
        "meta": {"name": str(meta.get("name") or "Thế giới").strip(), "genre": str(meta.get("genre") or "").strip()},
        "rules": rules_out,
        "user": user_obj,
        "clock": clock,
        "locations": locations,
        "lore": lore,
        "characters": characters,
        "cast": cast_out,
        "relationships": {
            "auto_bootstrap": bool(rel_raw.get("auto_bootstrap", True)),
            "edges": edges,
        },
        "initial_facts": [
            {
                "id": f.get("id") or f"fact_init_{i + 1}",
                "time": f.get("time") or "trước mở đầu",
                "text": str(f.get("text") or "").strip(),
                "entities": list(f.get("entities") or []) if isinstance(f.get("entities"), list) else [],
                "known_by": list(f["known_by"]) if isinstance(f.get("known_by"), list) else ["all"],
                "keywords": list(f.get("keywords") or _auto_keywords(f.get("text"))),
                "status": f.get("status") or "active",
            }
            for i, f in enumerate(raw_facts) if isinstance(f, dict) and str(f.get("text") or "").strip()
        ],
        "opening": opening,
    }
    # Tao state khoi tao kem vao pack["state"] de UI cu/moi dung ngay
    pack["state"] = bootstrap_session(pack)
    return pack, warn


def load_world(obj, search_dirs=None):
    """Nap world-v2, rplab-world-1 hoac rplab-group-1 -> (pack chuan v2, warnings[])."""
    if search_dirs is None:
        here = os.path.dirname(os.path.abspath(__file__))
        search_dirs = [os.path.join(here, "..", "..", "samples", "chars")]
    fmt = obj.get("format")
    warn = []
    if fmt == "rplab-group-1":
        warn.append("Gói định dạng cũ rplab-group-1; đã tự động nâng cấp sang world-v2.")
        v2 = upgrade_world_v1_to_v2(obj, search_dirs)
    elif fmt == "rplab-world-1":
        v2 = upgrade_world_v1_to_v2(obj, search_dirs)
    elif fmt == "world-v2":
        v2 = obj
    else:
        raise FormatError("File không phải world-v2, rplab-world-1 hoặc rplab-group-1")
    pack, w2 = _normalize_world_v2(v2, search_dirs)
    return pack, warn + w2



def bootstrap_session(pack):
    """Turn 0 Bootstrap: nhan ban World Card -> Session State dong."""
    clk_start = (pack.get("clock") or {}).get("start") or {}
    clock = {
        "mode": (pack.get("clock") or {}).get("mode", "calendar"),
        "year": int(clk_start.get("year", 2027)),
        "month": int(clk_start.get("month", 8)),
        "day": int(st_val) if (st_val := clk_start.get("day", 28)) is not None else 28,
        "hour": int(clk_start.get("hour", 12)),
        "minute": int(clk_start.get("minute", 30)),
    }
    locations = copy.deepcopy(pack.get("locations") or {})
    op = pack.get("opening") or {}
    user_loc = op.get("user_start_location") or next(iter(locations), "")
    entities = {
        "user": {
            "location_id": user_loc,
            "mood": "normal",
            "outfit": "default",
            "activity": "",
            "silence_turns": 0,
            "entered_turn": 0,
        }
    }
    if u_roles := laws.norm_role_list((pack.get("user") or {}).get("social_role")):
        entities["user"]["social_roles"] = u_roles
    for c in pack.get("cast") or []:
        cid = c["char_id"]
        entities[cid] = {
            "location_id": c.get("start_location") or user_loc,
            "mood": "normal",
            "outfit": c.get("start_outfit") or "default",
            "activity": "",
            "silence_turns": 0,
            "entered_turn": 0,
        }
        if c_roles := laws.norm_role_list(c.get("social_role")):
            entities[cid]["social_roles"] = c_roles

    co_located = [c["char_id"] for c in (pack.get("cast") or []) if entities[c["char_id"]]["location_id"] == user_loc]
    ch_type = op.get("channel_type") or "in_person"
    active_channel = {
        "channel_type": ch_type,
        "participants": ["user"] + co_located,
        "group_id": None,
    }

    all_ids = ["user"] + [c["char_id"] for c in (pack.get("cast") or [])]
    raw_edges = (pack.get("relationships") or {}).get("edges") or {}
    full_edges = {}
    for s_id in all_ids:
        full_edges[s_id] = {}
        for t_id in all_ids:
            if s_id == t_id:
                continue
            full_edges[s_id][t_id] = _resolve_sparse_edge(pack, raw_edges, s_id, t_id)

    hard_memory = []
    for f in pack.get("initial_facts") or []:
        hard_memory.append(copy.deepcopy(f))
    for c in pack.get("cast") or []:
        cid = c["char_id"]
        for s in c.get("secrets") or []:
            hard_memory.append({
                "id": s["id"],
                "time": "trước mở đầu",
                "text": s["text"],
                "entities": [cid],
                "known_by": list(s.get("known_by") or [cid]),
                "reveal_when": s.get("reveal_when", ""),
                "keywords": list(s.get("keywords") or []),
                "status": "secret",
            })

    state = {
        "clock": clock,
        "locations": locations,
        "entities": entities,
        "active_channel": active_channel,
        "tension": int(op.get("tension", 1)),
        "scene_vibe": op.get("scene_vibe") or {0: "relaxed", 1: "lively", 2: "awkward", 3: "dramatic", 4: "conflict"}.get(int(op.get("tension", 1)), "lively"),
        "relationships": {"edges": full_edges},
        "hard_memory": hard_memory,
        "recent_scenes": [],
        "story_arc": "",
        "summarized_upto": 0,
        "owed": [],
    }
    return fill_session(pack, state)


def fill_session(pack, state):
    """Every cast member has an entity and every pair a relationship edge (new cast members included)."""
    s = dict(state)
    entities = dict(s.get("entities") or {})
    locs = s.get("locations") or pack.get("locations") or {}
    user_loc = (entities.get("user") or {}).get("location_id") or next(iter(locs or {"?": {}}))
    cast_ids = []
    fallback_other = next((k for k in locs if k != user_loc), user_loc)
    for c in pack.get("cast") or []:
        cid = c.get("char_id") or c.get("id")
        if not cid:
            continue
        cast_ids.append(cid)
        if cid not in entities:
            sloc = c.get("start_location")
            if not sloc or (locs and sloc not in locs):
                sloc = fallback_other or user_loc
            entities[cid] = {
                "location_id": sloc,
                "mood": "normal",
                "outfit": c.get("start_outfit") or "default",
                "activity": "",
                "silence_turns": 0,
                "entered_turn": 0,
            }
        if isinstance(entities.get(cid), dict) and not entities[cid].get("social_roles"):
            if c_roles := laws.norm_role_list(c.get("social_role")):
                entities[cid]["social_roles"] = c_roles
    if isinstance(entities.get("user"), dict) and not entities["user"].get("social_roles"):
        if u_roles := laws.norm_role_list((pack.get("user") or {}).get("social_role")):
            entities["user"]["social_roles"] = u_roles
    s["entities"] = entities
    rel = copy.deepcopy(s.get("relationships") or {})
    if not isinstance(rel, dict):
        rel = {}
    if not isinstance(rel.get("edges"), dict):
        rel["edges"] = {}
    s["relationships"] = rel
    if isinstance(rel.get("edges"), dict):
        chars_map = pack.get("characters") or {}
        all_ids = ["user"] + [cid for cid in cast_ids if cid in chars_map]
        raw_edges = (pack.get("relationships") or {}).get("edges") or {}
        edges = rel["edges"]
        for s_id in all_ids:
            row = edges.setdefault(s_id, {})
            for t_id in all_ids:
                if s_id == t_id:
                    continue
                if t_id not in row:
                    row[t_id] = _resolve_sparse_edge(pack, raw_edges, s_id, t_id)
                elif t_id in (raw_edges.get(s_id) or {}) and row[t_id] == _resolve_sparse_edge(pack, {}, s_id, t_id):
                    row[t_id] = _resolve_sparse_edge(pack, raw_edges, s_id, t_id)
    return s



def minors_present(pack, state):
    chars = pack.get("characters") or {}
    present = co_located_npcs(pack, state)
    out = []
    for cid in present:
        c = chars.get(cid)
        if not c:
            continue
        age = (c.get("meta") or {}).get("age")
        if isinstance(age, int) and age < 18:
            out.append(c["meta"]["name"])
    return out



def build_single_world_pack(
    card_obj,
    user_name="Nem",
    user_gender="nam",
    user_persona="",
    custom_style="",
    greeting_idx=0,
    include_card_lore=True,
):
    """Dong goi 1 nhan vat (char-v2, rplab-char-1, SillyTavern card hoac None) thanh world-v2 1-1."""
    user_name = (user_name or "Nem").strip() or "Nem"
    ug = norm_gender(user_gender or "nam")
    if ug == "khong_ro":
        ug = "nam"

    greetings = []
    scenario_txt = ""
    world_lore = []

    if not card_obj:
        char_v2 = {
            "format": "char-v2",
            "id": "assistant",
            "meta": {"name": "Nhân vật", "aliases": ["Nhân vật"], "age": 22, "gender": "nữ", "fictional": True},
            "core": {
                "one_liner": "Nhân vật đồng hành trò chuyện 1-1 tự nhiên cùng {{user}}.",
                "personality": ["Tự nhiên, linh hoạt, phản ứng bám sát ngữ cảnh"],
                "values": "",
                "boundaries": [],
            },
            "voice": {
                "dialect": "Trung tính",
                "tone": "Tự nhiên, gần gũi.",
                "pronoun_defaults": copy.deepcopy(DEFAULT_PRONOUN_DEFAULTS),
                "modes": {
                    "in_person": {"style": "Đối thoại trực tiếp tự nhiên.", "tics": [], "samples": []},
                    "texting": {"style": "Nhắn tin ngắn gọn tự nhiên.", "tics": [], "samples": []},
                },
            },
            "appearance": {"summary": "", "outfits": {"default": "Trang phục thường ngày"}},
            "modules": [],
        }
    elif card_obj.get("format") in ("char-v2", "rplab-char-1"):
        char_v2 = char_to_internal(card_obj)["v2"]
        raw_gr = card_obj.get("greetings")
        if isinstance(raw_gr, list):
            greetings = [str(g) for g in raw_gr if str(g).strip()]
        fm = card_obj.get("first_mes") or (card_obj.get("mo_dau") or {}).get("loi_dan") or ""
        if str(fm).strip() and str(fm) not in greetings:
            greetings.insert(0, str(fm))
        if not greetings:
            ip_samples = ((char_v2.get("voice") or {}).get("modes") or {}).get("in_person", {}).get("samples") or []
            if ip_samples and str(ip_samples[0]).strip():
                greetings = [str(ip_samples[0]).strip()]
        scenario_txt = (card_obj.get("mo_dau") or {}).get("boi_canh") or card_obj.get("scenario") or ""
    else:
        char_v1, mo_dau = ccv3_to_char(card_obj, user_name=user_name)
        char_v2 = char_to_internal(char_v1)["v2"]
        d = card_obj.get("data") or card_obj
        cname_raw = char_v2["meta"]["name"]
        desc = fill_placeholders((d.get("description") or "").strip(), user_name=user_name, char_name=cname_raw)
        pers = fill_placeholders((d.get("personality") or "").strip(), user_name=user_name, char_name=cname_raw)
        sheet_parts = [p for p in (desc, pers) if p]
        if sheet_parts:
            char_v2["core"]["character_sheet"] = "\n\n".join(sheet_parts)[:4000]
        raw_alts = list(d.get("alternate_greetings") or [])
        greetings = [str(g) for g in ([d.get("first_mes") or ""] + raw_alts) if str(g).strip()]
        scenario_txt = fill_placeholders((d.get("scenario") or "").strip(), user_name=user_name, char_name=cname_raw)

        cb = d.get("character_book") or {}
        raw_entries = cb.get("entries")
        book_list = list(raw_entries.values()) if isinstance(raw_entries, dict) else list(raw_entries or [])
        book_prefixes = set()
        for j, e in enumerate(book_list):
            content_raw = (e.get("content") or "").strip()
            if content_raw:
                book_prefixes.add(fill_placeholders(content_raw, user_name=user_name, char_name=cname_raw)[:120])
            if not (e.get("enabled", True) and not e.get("disable", False)) or not content_raw:
                continue
            if include_card_lore:
                raw_k = e.get("keys") if e.get("keys") is not None else e.get("key")
                if isinstance(raw_k, list):
                    keys = [str(k).strip() for k in raw_k if str(k).strip()]
                else:
                    keys = [k.strip() for k in str(raw_k or "").split(",") if k.strip()]
                is_const = bool(e.get("constant") and not keys)
                world_lore.append({
                    "id": f"card_lore_{j}",
                    "title": (e.get("comment") or e.get("name") or (keys[0] if keys else f"Lore #{j + 1}")).strip(),
                    "activation": "constant" if is_const else ("keyword" if keys else "director"),
                    "keys": keys,
                    "when": "",
                    "content": content_raw,
                })
        if book_prefixes:
            char_v2["modules"] = [
                m for m in (char_v2.get("modules") or [])
                if (m.get("content") or "").strip()[:120] not in book_prefixes
            ]

    cid = char_v2["id"]
    cname = char_v2["meta"]["name"]
    c_gender = norm_gender(char_v2["meta"].get("gender"))

    g_idx = int(greeting_idx) if greeting_idx is not None else 0
    if 0 <= g_idx < len(greetings):
        opening_nar = fill_placeholders(greetings[g_idx], user_name=user_name, char_name=cname)
    else:
        opening_nar = ""

    style_txt = fill_placeholders((custom_style or "").strip(), user_name=user_name, char_name=cname)
    if not style_txt:
        style_txt = (
            "Truyện tương tác 1-1 tự nhiên bằng tiếng Việt; lời thoại trực tiếp đặt trong ngoặc kép \"...\", "
            "hành động và cảm xúc lồng vào văn xuôi tự nhiên."
        )

    pd = (char_v2.get("voice") or {}).get("pronoun_defaults") or {}
    c_pair = dict(pd.get("close_peer") or {"self": "tui", "call": "ông/bà"})
    c_self = c_pair.get("self", "tui")
    c_call_raw = c_pair.get("call", "ông/bà")
    c_call = adapt_call(c_call_raw, ug, user_name)

    cs_l, cc_l = c_self.lower(), c_call.lower()
    pair_key = None
    if cs_l == "tao" or cc_l == "mày":
        pair_key = "tao_may"
    elif cs_l == "em" and cc_l in ("anh", "chị"):
        pair_key = "anh_chi_em"
    elif cs_l in ("anh", "chị") and cc_l == "em":
        pair_key = "em_anh_chi"
    elif cs_l in ("mình", "tớ") and cc_l == "cậu":
        pair_key = "minh_cau"
    elif cs_l == "tôi" and cc_l in ("cậu", "bạn"):
        pair_key = "toi_cau_ban"
    elif cs_l == "tui" and cc_l in ("ông", "bà", "ông/bà"):
        pair_key = "tui_ong_ba"

    rec = infer_reciprocal(pair_key, ug, c_gender) if pair_key else None
    u_pair = dict(rec[0]) if rec else {"self": "tui", "call": "bà" if c_gender == "nu" else "ông"}
    u_pair["ref_3rd"] = cname.split()[-1]

    c_ov = {}
    if pd.get("acquaintance"):
        acq = pd["acquaintance"]
        c_ov["public_formal"] = {"self": acq.get("self", c_self), "call": adapt_call(acq.get("call", c_call_raw), ug, user_name)}
    if pd.get("angry"):
        ang = pd["angry"]
        c_ov["tense"] = {"self": ang.get("self", "tôi"), "call": adapt_call(ang.get("call", c_call_raw), ug, user_name)}

    scen_filled = fill_placeholders(scenario_txt, user_name=user_name, char_name=cname).strip()
    world_dict = {
        "format": "world-v2",
        "id": f"single_{cid}",
        "meta": {"name": cname, "genre": "Chat đơn 1-1"},
        "rules": {
            "writing_style": style_txt,
            "world_rules": [
                "Trò chuyện 1-1 nhập vai chân thực, tôn trọng cá tính, giọng nói và xưng hô của nhân vật.",
                "Không tự ý nhảy thời gian, chuyển địa điểm hoặc viết thay hành động/lời nói của người chơi.",
            ],
        },
        "user": {
            "id": "user",
            "name": user_name,
            "aliases": [user_name],
            "gender": ug,
            "persona": fill_placeholders((user_persona or "").strip(), user_name=user_name, char_name=cname),
        },
        "clock": {"mode": "calendar", "start": {"year": 2027, "month": 9, "day": 15, "hour": 14, "minute": 0}},
        "locations": {
            "boi_canh_chinh": {
                "name": "Không gian hiện tại",
                "parent": None,
                "desc": scen_filled or f"Không gian trò chuyện trực tiếp giữa {user_name} và {cname}.",
                "tags": ["indoor", "private_possible"],
                "travel_min": 0,
                "lore_ids": [],
            },
            "phong_rieng": {
                "name": "Phòng riêng",
                "parent": "boi_canh_chinh",
                "desc": "Không gian riêng tư, kín đáo của hai người.",
                "tags": ["indoor", "private_possible"],
                "travel_min": 2,
                "lore_ids": [],
            },
            "ben_ngoai": {
                "name": "Bên ngoài / Đường phố",
                "parent": "boi_canh_chinh",
                "desc": "Không gian mở bên ngoài.",
                "tags": ["public"],
                "travel_min": 5,
                "lore_ids": [],
            },
            "quan_nuoc": {
                "name": "Quán cà phê / Quán ăn",
                "parent": "boi_canh_chinh",
                "desc": "Quán nước công cộng.",
                "tags": ["indoor", "public"],
                "travel_min": 5,
                "lore_ids": [],
            },
        },
        "lore": world_lore,
        "characters": {cid: char_v2},
        "cast": [
            {
                "char_id": cid,
                "role_in_world": char_v2["core"].get("one_liner") or cname,
                "start_location": "boi_canh_chinh",
                "start_outfit": "default",
                "goal": "",
            }
        ],
        "relationships": {
            "auto_bootstrap": False,
            "edges": {
                cid: {
                    "user": {
                        "tag": "bạn trò chuyện 1-1",
                        "level": 65,
                        "default": {"self": c_self, "call": c_call, "ref_3rd": user_name},
                        "overrides": c_ov,
                    }
                },
                "user": {
                    cid: {
                        "tag": "đối phương",
                        "level": 65,
                        "default": u_pair,
                        "overrides": {},
                    }
                },
            },
        },
        "initial_facts": [],
        "opening": {
            "user_start_location": "boi_canh_chinh",
            "tension": 1,
            "channel_type": "in_person",
            "narration": opening_nar,
        },
    }
    pack, _ = load_world(world_dict)
    pack["single_meta"] = {
        "char_id": cid,
        "greetings": greetings,
        "greeting_idx": g_idx,
        "card_lore_count": len(world_lore),
    }
    return pack
