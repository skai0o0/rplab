"""0-LLM Engine Dry-Run previews for the Creator Studio.

Runs the real RP Lab engine components (``load_world``, ``bootstrap_session``,
``resolve_pronouns``, ``lorebook.activate``, ``compile_context_4zones``) on an
unsaved character card or world draft with zero model calls.
"""

from __future__ import annotations

import copy
from typing import Any

from rplab import schemas as rpformat
from rplab.epistemic import lorebook as lore4
from rplab.pipeline import compiler, orchestrator
from rplab.storage import prompts


def _as_world_pack(kind: str, data: dict, user: dict | None = None) -> tuple[dict, dict, list[str]]:
    u = user or {}
    if kind == "char":
        pack = rpformat.build_single_world_pack(
            data,
            user_name=str(u.get("name") or "Nem"),
            user_gender=str(u.get("gender") or "nam"),
            user_persona=str(u.get("persona") or ""),
        )
        state = copy.deepcopy(pack.get("state") or rpformat.bootstrap_session(pack))
        return pack, state, []
    pack, warnings = rpformat.load_world(data)
    state = copy.deepcopy(pack.get("state") or rpformat.bootstrap_session(pack))
    return pack, state, list(warnings or [])


def _cast_ids(pack: dict) -> list[str]:
    chars = pack.get("characters") or {}
    ids = [c["char_id"] for c in (pack.get("cast") or []) if isinstance(c, dict) and c.get("char_id") in chars]
    for cid in chars:
        if cid not in ids:
            ids.append(cid)
    return ids


def _name(pack: dict, cid: str) -> str:
    if cid == "user":
        return str((pack.get("user") or {}).get("name") or "Người chơi")
    return str((((pack.get("characters") or {}).get(cid) or {}).get("meta") or {}).get("name") or cid)


def _setup_scene_state(
    pack: dict,
    state: dict,
    *,
    location_id: str | None = None,
    channel: str = "in_person",
    vibe: str = "lively",
    situation: str = "normal",
    participants: list[str] | None = None,
) -> tuple[dict, str]:
    st = copy.deepcopy(state)
    locs = st.get("locations") or pack.get("locations") or {}
    loc = location_id if (location_id and location_id in locs) else ((st.get("entities") or {}).get("user") or {}).get("location_id")
    if not loc and locs:
        loc = next(iter(locs))
    cids = _cast_ids(pack)
    parts = list(participants) if participants else ["user", *cids]
    ents = st.setdefault("entities", {})
    if situation == "private" and len(cids) >= 1:
        # Place user and first/selected speaker together, move bystanders away to simulate 1-on-1 privacy.
        keep = set(parts[:2])
        other_loc = next((k for k in locs if k != loc), "__elsewhere__")
        for eid, ent in ents.items():
            if eid in keep:
                ent["location_id"] = loc
            elif eid != "user":
                ent["location_id"] = other_loc
        if loc in locs:
            tags = [t for t in (locs[loc].get("tags") or []) if t != "public"]
            if "private_possible" not in tags:
                tags.append("private_possible")
            locs[loc]["tags"] = tags
    elif situation == "public_formal":
        for eid in parts:
            if eid in ents and loc:
                ents[eid]["location_id"] = loc
        if loc in locs:
            tags = list(locs[loc].get("tags") or [])
            if "public" not in tags:
                tags.append("public")
            locs[loc]["tags"] = tags
    else:
        for eid in parts:
            if eid in ents and loc:
                ents[eid]["location_id"] = loc

    if situation == "tense":
        st["tension"] = 4
        st["scene_vibe"] = "conflict"
    else:
        st["scene_vibe"] = vibe or st.get("scene_vibe") or "lively"
        if vibe == "conflict":
            st["tension"] = max(3, int(st.get("tension", 1)))
    st["scene_vibe_loc"] = loc
    st["active_channel"] = {
        "channel_type": channel or "in_person",
        "participants": parts,
        "group_id": None,
    }
    return st, loc or ""


def preview_pronouns(
    kind: str,
    data: dict,
    *,
    location_id: str | None = None,
    channel: str = "in_person",
    situation: str = "normal",
    user: dict | None = None,
) -> dict[str, Any]:
    """Evaluate real ``resolve_pronouns`` rules for every cast pair under a simulated scene."""
    pack, base_state, warnings = _as_world_pack(kind, data, user=user)
    cids = _cast_ids(pack)
    all_parts = ["user", *cids]
    rows: list[dict[str, Any]] = []

    for src in cids:
        for dst in all_parts:
            if src == dst:
                continue
            parts = [src, dst] if situation == "private" else ([src, dst, *(c for c in all_parts if c not in (src, dst))] if situation == "public_formal" else all_parts)
            st, loc = _setup_scene_state(
                pack, base_state, location_id=location_id, channel=channel,
                situation=situation, participants=parts,
            )
            if situation == "tense" and src in st.get("entities", {}):
                st["entities"][src]["mood"] = "angry"
            pr = rpformat.resolve_pronouns(pack, st, src, parts if situation != "private" else [src, dst], focus_id=dst)
            pair = next((p for p in (pr.get("pairs") or []) if p.get("target_id") == dst), None)
            if not pair:
                continue
            edge = (((st.get("relationships") or {}).get("edges") or {}).get(src) or {}).get(dst) or {}
            ref_3rd = ((edge.get("default") or {}).get("ref_3rd")) or _name(pack, dst).split()[-1]
            rows.append({
                "src": src,
                "src_name": _name(pack, src),
                "dst": dst,
                "dst_name": _name(pack, dst),
                "self": pair["self"],
                "call": pair["call"],
                "ref_3rd": ref_3rd,
                "tier": pair.get("tier") or "default",
                "is_fallback": bool(pair.get("is_fallback")),
                "lock": pair.get("lock"),
                "tag": pair.get("tag") or "",
                "level": int(pair.get("level", 50)),
                "forbidden": pair.get("forbidden") or [],
            })
    return {
        "situation": situation,
        "channel": channel,
        "location_id": location_id or ((base_state.get("entities") or {}).get("user") or {}).get("location_id"),
        "rows": rows,
        "warnings": warnings,
    }


def _lore_skip_reason(entry: dict, *, viewers: list[str], present: set[str], locs: set[str], channel: str, vibe: str, scan_text: str) -> str:
    if not entry.get("enabled", True):
        return "Mục đang tắt"
    known = entry.get("known_by") or ["all"]
    if "all" not in known and not (viewers and set(viewers).issubset(set(known))):
        return f"Người nói ({', '.join(viewers)}) không nằm trong known_by"
    if entry.get("chars") and not set(entry["chars"]).issubset(present):
        return f"Thiếu nhân vật có mặt: {', '.join(entry['chars'])}"
    if entry.get("locs") and not (set(entry["locs"]) & locs):
        return f"Sai địa điểm (cần: {', '.join(entry['locs'])})"
    if entry.get("channel") and entry["channel"] != channel:
        return f"Sai kênh (cần: {entry['channel']})"
    if entry.get("vibe") and vibe not in entry["vibe"]:
        return f"Sai nhịp cảnh (cần: {', '.join(entry['vibe'])})"
    if entry.get("on") == "keyword" or entry.get("on") == "mention":
        keys = entry.get("keys") or []
        if not compiler.match_keywords(keys, scan_text):
            return "Chưa khớp từ khóa trong câu thoại thử"
    return "Không được chọn / vượt ngân sách"


def preview_triggers(
    kind: str,
    data: dict,
    *,
    lorebooks: list[dict] | None = None,
    speaker_id: str | None = None,
    location_id: str | None = None,
    channel: str = "in_person",
    vibe: str = "lively",
    sample_text: str = "",
    user: dict | None = None,
) -> dict[str, Any]:
    """Simulate activation of world lore, character modules/secrets, and vault lorebooks."""
    pack, base_state, warnings = _as_world_pack(kind, data, user=user)
    cids = _cast_ids(pack)
    sp = speaker_id if speaker_id in (pack.get("characters") or {}) else (cids[0] if cids else "user")
    st, loc = _setup_scene_state(pack, base_state, location_id=location_id, channel=channel, vibe=vibe)
    history = [{"turn_id": 1, "speaker": "user", "content": sample_text or "", "channel_type": channel, "witnesses": ["all"]}]
    viewers = [sp] if sp != "user" else ["user"]
    present = set((st.get("active_channel") or {}).get("participants") or []) | set(rpformat.co_located_npcs(pack, st))
    if sp != "user":
        present.add(sp)
    loc_chain = set(lore4.location_chain(st.get("locations") or pack.get("locations") or {}, loc))

    active: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []

    # 1. World lore
    for e in pack.get("lore") or []:
        act = e.get("activation") or "director"
        kb = e.get("known_by") or ["all"]
        visible = "all" in kb or set(viewers).issubset(set(kb))
        tokens = lore4.est_tokens(e.get("content") or "")
        item = {"source": "world_lore", "id": e.get("id"), "title": e.get("title") or e.get("id"), "mode": act, "tokens": tokens}
        if not visible:
            skipped.append({**item, "reason": "Không thuộc known_by của người nói"})
        elif act == "constant":
            active.append({**item, "reason": "Luôn bật (Zone 1)"})
        elif act == "keyword":
            hit = compiler.match_keywords(e.get("keys") or [], sample_text)
            if hit:
                active.append({**item, "reason": f"Khớp từ khóa “{hit}”"})
            else:
                skipped.append({**item, "reason": "Chưa khớp từ khóa"})
        else:
            skipped.append({**item, "reason": f"Do đạo diễn/Decision chọn ({e.get('when') or 'chưa ghi when'})"})

    # 2. Character modules & secrets
    ch = (pack.get("characters") or {}).get(sp) or {}
    for m in ch.get("modules") or []:
        act = m.get("activation") or "keyword"
        tokens = lore4.est_tokens(m.get("content") or "")
        item = {"source": "char_module", "id": m.get("id"), "title": f"{m.get('type') or 'module'}: {m.get('id')}", "mode": act, "tokens": tokens}
        if act == "keyword":
            hit = compiler.match_keywords(m.get("keywords") or [], sample_text)
            if hit:
                active.append({**item, "reason": f"Khớp từ khóa “{hit}”"})
            else:
                skipped.append({**item, "reason": "Chưa khớp từ khóa module"})
        else:
            skipped.append({**item, "reason": f"Chờ Decision bật ({m.get('when') or 'director_critical'})"})

    cast_entry = next((c for c in (pack.get("cast") or []) if c.get("char_id") == sp), {})
    for s in cast_entry.get("secrets") or []:
        kb = s.get("known_by") or [sp]
        tokens = lore4.est_tokens(s.get("text") or "")
        item = {"source": "secret", "id": s.get("id"), "title": f"Bí mật: {s.get('id')}", "mode": "secret", "tokens": tokens}
        if "all" not in kb and sp not in kb:
            skipped.append({**item, "reason": "Nhân vật này không biết bí mật"})
        else:
            hit = compiler.match_keywords(s.get("keywords") or [], sample_text)
            if hit:
                active.append({**item, "reason": f"Người nói biết & khớp “{hit}”"})
            else:
                skipped.append({**item, "reason": f"Chưa chạm ngữ cảnh ({s.get('reveal_when') or 'chưa khớp từ khóa'})"})

    # 3. Vault Lorebooks V4
    books = [b for b in (lorebooks or []) if isinstance(b, dict) and b.get("format") == lore4.FORMAT]
    picked, log_rows, lore_tokens = lore4.activate(
        books, history, viewers=viewers, present=present, locations=loc_chain,
        channel=("texting" if channel != "in_person" else "in_person"), vibe=vibe,
    )
    picked_keys = {(p.get("book"), p.get("id")) for p in picked}
    log_by_title = {(r.get("book"), r.get("entry")): r for r in log_rows}
    for b in books:
        bname = b.get("name") or b.get("id")
        if not b.get("enabled", True):
            for e in b.get("entries") or []:
                skipped.append({
                    "source": f"lorebook:{bname}", "id": e.get("id"), "title": e.get("title") or e.get("id"),
                    "mode": e.get("on"), "tokens": lore4.est_tokens(e.get("content") or ""),
                    "reason": "Lorebook đang tắt",
                })
            continue
        for e in b.get("entries") or []:
            tokens = lore4.est_tokens(e.get("content") or "")
            item = {"source": f"lorebook:{bname}", "id": e.get("id"), "title": e.get("title") or e.get("id"), "mode": e.get("on"), "tokens": tokens}
            lrow = log_by_title.get((bname, e.get("title")))
            if (bname, e.get("id")) in picked_keys:
                active.append({**item, "reason": (lrow or {}).get("status") or "Đã bật"})
            elif lrow and "bỏ qua" in str(lrow.get("status") or ""):
                skipped.append({**item, "reason": lrow["status"]})
            else:
                skipped.append({
                    **item,
                    "reason": _lore_skip_reason(
                        e, viewers=viewers, present=present, locs=loc_chain,
                        channel=("texting" if channel != "in_person" else "in_person"),
                        vibe=vibe, scan_text=sample_text,
                    ),
                })

    return {
        "speaker_id": sp,
        "speaker_name": _name(pack, sp),
        "location_id": loc,
        "channel": channel,
        "vibe": vibe,
        "active": active,
        "skipped": skipped,
        "total_tokens": lore_tokens,
        "budget": lore4.DEFAULT_BUDGET,
        "warnings": warnings,
    }


def preview_zones(
    kind: str,
    data: dict,
    *,
    lorebooks: list[dict] | None = None,
    speaker_id: str | None = None,
    location_id: str | None = None,
    channel: str = "in_person",
    vibe: str = "lively",
    sample_text: str = "",
    writer_style: str = "neutral",
    user: dict | None = None,
) -> dict[str, Any]:
    """Compile real Zone 1..4 Writer messages and measure token sizes per zone."""
    pack, base_state, warnings = _as_world_pack(kind, data, user=user)
    cids = _cast_ids(pack)
    sp = speaker_id if speaker_id in (pack.get("characters") or {}) else (cids[0] if cids else "user")
    st, loc = _setup_scene_state(pack, base_state, location_id=location_id, channel=channel, vibe=vibe)
    history = [{"turn_id": 1, "speaker": "user", "content": sample_text or "(Bắt đầu trò chuyện.)", "channel_type": channel, "witnesses": ["all"]}]
    dec = {
        "speaker": sp,
        "speaker_name": _name(pack, sp),
        "channel_type": channel,
        "scene_vibe": st.get("scene_vibe") or vibe,
        "tension": int(st.get("tension", 1)),
    }
    msgs, lore_entries, lore_tokens = orchestrator.compile_turn(
        pack, st, history, dec, lorebooks or [], {"writer_style": writer_style},
    )
    zinfo = prompts.split_4zones(msgs)
    zones = [
        {"key": "zone1", "label": zinfo["z1"]["label"], "text": zinfo["z1"]["text"], "chars": len(zinfo["z1"]["text"]), "est_tokens": zinfo["z1"]["tokens"]},
        {"key": "zone2", "label": zinfo["z2"]["label"], "text": zinfo["z2"]["text"], "chars": len(zinfo["z2"]["text"]), "est_tokens": zinfo["z2"]["tokens"]},
        {"key": "zone3", "label": zinfo["z3"]["label"], "text": zinfo["z3"]["text"], "chars": len(zinfo["z3"]["text"]), "est_tokens": zinfo["z3"]["tokens"]},
        {"key": "zone4", "label": zinfo["z4"]["label"], "text": zinfo["z4"]["text"], "chars": len(zinfo["z4"]["text"]), "est_tokens": zinfo["z4"]["tokens"]},
    ]
    return {
        "speaker_id": sp,
        "speaker_name": _name(pack, sp),
        "location_id": loc,
        "zones": zones,
        "total_tokens": zinfo["total_tokens"],
        "lore_entries": lore_entries,
        "lore_tokens": lore_tokens,
        "warnings": warnings,
    }


def preview_schedule(data: dict) -> dict[str, Any]:
    """Build slot-by-slot map occupancy across start / morning / afternoon / evening / night."""
    pack, warnings = rpformat.load_world(data)
    locs = pack.get("locations") or {}
    cast = pack.get("cast") or []
    slots = [
        ("start", "Mở đầu"),
        ("morning", "Sáng (7h)"),
        ("afternoon", "Chiều (13h)"),
        ("evening", "Tối (18h)"),
        ("night", "Đêm (22h)"),
    ]
    timeline = []
    for slot_key, label in slots:
        by_loc: dict[str, list[dict[str, str]]] = {lid: [] for lid in locs}
        for c in cast:
            cid = c["char_id"]
            sched = c.get("schedule_hint") or {}
            at = c.get("start_location") if slot_key == "start" else (sched.get(slot_key) or c.get("start_location"))
            if at in by_loc:
                by_loc[at].append({"id": cid, "name": _name(pack, cid), "moved": slot_key != "start" and bool(sched.get(slot_key))})
        timeline.append({
            "slot": slot_key,
            "label": label,
            "places": [
                {"id": lid, "name": (node.get("name") or lid), "parent": node.get("parent"), "people": by_loc.get(lid, [])}
                for lid, node in locs.items()
            ],
        })
    return {"timeline": timeline, "warnings": warnings}
