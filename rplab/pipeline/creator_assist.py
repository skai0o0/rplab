"""Engine-aware AI Co-Pilot and ephemeral Sandbox test turns for Creator Studio.

Every model call runs under ``spend.purpose("creator")`` and resolves keys via
``rplab.providers.endpoints``. Nothing here writes to the ``sessions`` table.
"""

from __future__ import annotations

import copy
import json
import logging
import queue
import re
import threading
from typing import Any, Callable, Iterator

from rplab import schemas as rpformat
from rplab.domains import spatial
from rplab.domains.pools import barrier_id
from rplab.domains.pronouns import DEFAULT_PRONOUN_DEFAULTS
from rplab.epistemic import lorebook as lore4
from rplab.pipeline import orchestrator, pronoun_fix, writer as turn_writer
from rplab.providers import decisions, endpoints, llm, spend
from rplab.schemas import verify
from rplab.storage import db

logger = logging.getLogger(__name__)


CREATOR_RULES = """Bạn là trợ lý soạn nội dung cho RP Lab V4 (nhập vai tiếng Việt).
Nguyên tắc bắt buộc (Writer bắt chước THEO NGHĨA ĐEN mọi chữ bạn viết):
1. Giọng nói nằm trong chữ, không nằm trong nhãn: nếu dialect là Nam Bộ, câu mẫu phải dùng từ Nam Bộ thật (tui, ông/bà, hông, nè, nha, á, dữ thần...); tuyệt đối KHÔNG dùng tớ/cậu/nhé/đấy trong mẫu Nam Bộ (và ngược lại với Bắc Bộ).
2. Không mô tả âm thanh chữ viết không thể hiện được (cấm dùng các từ: "phát âm", "tròn chữ", "ngữ điệu", "giọng mũi").
3. tics là câu cửa miệng trọn vẹn, tối đa 3 câu, KHÔNG có "..." hay "…" ở đầu hoặc cuối.
4. Cả 3 câu samples in_person cộng lại chỉ được có tối đa 1 dấu "..." / "…" (không mở đầu câu bằng "…"). 3 câu phải là 3 tình huống khác nhau: thường ngày, khi vui/trêu, khi bực/ngại.
5. Ít mà chắc: địa điểm 5–15 nơi có đúng 1 gốc (parent: null) và các nơi con trỏ parent về gốc; mỗi phòng KHÔNG gắn cả "public" lẫn "private_possible"; module 0–3 (≤ 300 ký tự/module); lore 2–6 mục; initial_facts < 25 từ; goal là 1 câu ngắn (< 25 từ).
6. Độ dài & bắt buộc: meta.fictional = true, meta.age là số nguyên, core.one_liner ≤ 140 ký tự, rules.writing_style ≤ 500 ký tự. Viết mô tả ở ngôi thứ ba như sự thật, không viết kiểu ra lệnh ("Hãy đóng vai...").
7. Không tự điền meta.avatar. Chỉ trả về JSON hợp lệ đúng cấu trúc yêu cầu."""


def _stream_for_provider(provider: str | None) -> Callable[..., Iterator[dict]]:
    return llm.stream_gemini if llm.is_gemini_provider(provider) else llm.stream_openai


def _writer_streams() -> dict[str, Callable[..., Iterator[dict]]]:
    return {"openai": llm.stream_openai, "gemini": llm.stream_gemini}


def _call_json_llm(
    options: dict,
    sys_prompt: str,
    user_prompt: str,
    *,
    prefer: str = "logic",
    max_tokens: int = 3500,
) -> tuple[dict, float]:
    o = dict(options or {})
    or_key = endpoints.provider_key("openrouter")
    logic_ep = endpoints.logic_endpoint(o)
    use_logic = prefer == "logic" and decisions.has_extract_auth(or_key, logic_ep)
    if use_logic:
        reasoning = str(o.get("extract_reasoning") or "medium").strip().lower()
        return decisions.extract_json(
            or_key, logic_ep, sys_prompt, user_prompt,
            max_tokens=max(int(max_tokens), 2400), reasoning=reasoning,
        )

    w_opts = {
        **o,
        "provider": o.get("provider") or "openrouter",
        "reasoning": "off" if o.get("reasoning") in (None, "", "off") else "low",
        "max_tokens": max(int(max_tokens), 2600),
    }
    if not llm.is_gemini_provider(w_opts["provider"]) and w_opts["provider"] != "venice":
        w_opts["json_mode"] = True
    fn = _stream_for_provider(w_opts["provider"])
    msgs = [{"role": "system", "content": sys_prompt}, {"role": "user", "content": user_prompt}]

    def _run_stream(opts: dict) -> tuple[str, float]:
        chunks: list[str] = []
        cost = 0.0
        for ev in fn(msgs, opts):
            if ev.get("type") == "content":
                chunks.append(ev.get("text") or "")
            elif ev.get("type") == "usage" and ev.get("cost") is not None:
                cost = float(ev["cost"] or 0.0)
        return "".join(chunks), cost

    try:
        raw_text, cost = _run_stream(w_opts)
    except RuntimeError as err:
        low = str(err).lower()
        if w_opts.get("json_mode") and (
            "structured_output_failed" in low
            or "json_validate_failed" in low
            or "did not return valid json" in low
        ):
            no_json_opts = {**w_opts, "json_mode": False}
            raw_text, cost = _run_stream(no_json_opts)
        else:
            raise
    parsed = decisions._parse_or_repair_json(raw_text or "{}")
    return (parsed if isinstance(parsed, dict) else {}), cost


def _char_schema_hint() -> str:
    return json.dumps({
        "format": "char-v2",
        "id": "ten_nhan_vat",
        "meta": {"name": "Họ Tên", "aliases": ["Tên", "biệt danh"], "age": 22, "gender": "nữ", "fictional": True},
        "core": {"one_liner": "<=140 chars", "personality": ["nét 1", "nét 2"], "values": "...", "boundaries": ["..."]},
        "voice": {
            "dialect": "Nam Bộ | Bắc Bộ | Trung Bộ | Trung tính",
            "tone": "Mô tả nhịp câu, không dùng từ phát âm/ngữ điệu",
            "pronoun_defaults": {
                "close_peer": {"self": "tui", "call": "ông/bà"},
                "elder_formal": {"self": "em", "call": "anh/chị"},
            },
            "modes": {
                "in_person": {"style": "...", "tics": ["Câu 1", "Câu 2"], "samples": ["\"Câu 1\"", "\"Câu 2\"", "\"Câu 3\""]},
                "texting": {"style": "...", "samples": ["tin 1", "tin 2", "tin 3"]},
            },
        },
        "appearance": {"summary": "...", "outfits": {"default": "..."}},
        "modules": [{"id": "mod_1", "type": "habit", "activation": "keyword", "when": "...", "keywords": ["..."], "content": "<=300 chars"}],
        "greetings": ["Lời mở đầu 1-1 có *hành động* và \"thoại\"."],
        "scenario": "Bối cảnh mở đầu 1-1 ngắn gọn.",
    }, ensure_ascii=False)


def _world_schema_hint() -> str:
    return json.dumps({
        "format": "world-v2",
        "id": "ten_the_gioi",
        "meta": {"name": "Tên thế giới", "genre": "Đời thường"},
        "rules": {"writing_style": "<=500 chars", "world_rules": ["Quy tắc ngắn"]},
        "user": {"id": "user", "name": "Nem", "aliases": ["Nem"], "gender": "nam", "persona": ""},
        "clock": {"mode": "calendar", "start": {"year": 2027, "month": 9, "day": 15, "hour": 9, "minute": 0}},
        "locations": {
            "khu_chinh": {"name": "Khu chính (gốc)", "parent": None, "desc": "Mô tả", "tags": ["outdoor", "public"], "travel_min": 0, "lore_ids": []},
            "phong_rieng": {"name": "Phòng riêng", "parent": "khu_chinh", "desc": "Mô tả", "tags": ["indoor", "private_possible"], "travel_min": 2, "lore_ids": [],
                            "aliases": ["tên người chơi hay gọi"], "owners": ["nhan_vat_1"],
                            "adjacent": [{"to": "khu_chinh", "travel_min": 1, "barrier": "door_ajar"}]},
        },
        "lore": [
            {"id": "lore_1", "title": "Tiêu đề", "activation": "keyword", "keys": ["từ khóa"], "when": "", "content": "Nội dung"}
        ],
        "characters": {
            "nhan_vat_1": {
                "format": "char-v2",
                "id": "nhan_vat_1",
                "meta": {"name": "Họ Tên", "aliases": ["Tên"], "age": 22, "gender": "nữ", "fictional": True},
                "core": {"one_liner": "<=140 chars", "personality": ["nét 1", "nét 2"], "values": "...", "boundaries": []},
                "voice": {
                    "dialect": "Nam Bộ | Bắc Bộ | Trung Bộ | Trung tính",
                    "tone": "Nhịp câu ngắn gọn, tự nhiên",
                    "pronoun_defaults": {
                        "close_peer": {"self": "tui", "call": "ông/bà"},
                        "elder_formal": {"self": "em", "call": "anh/chị"},
                    },
                    "modes": {
                        "in_person": {"style": "Văn nói trực tiếp.", "tics": ["Câu cửa miệng"], "samples": ["\"Câu 1\"", "\"Câu 2\"", "\"Câu 3\""]},
                        "texting": {"style": "Tin nhắn ngắn.", "samples": ["tin 1", "tin 2", "tin 3"]},
                    },
                },
                "appearance": {"summary": "...", "outfits": {"default": "Trang phục thường ngày"}},
                "modules": [],
            }
        },
        "cast": [
            {
                "char_id": "nhan_vat_1",
                "role_in_world": "Vai trò",
                "start_location": "khu_chinh",
                "start_outfit": "default",
                "goal": "Một câu ngắn (<25 từ)",
                "schedule_hint": {"morning": "khu_chinh", "afternoon": "khu_chinh", "evening": "phong_rieng", "night": "phong_rieng"},
                "secrets": [{"id": "sec_1", "text": "Bí mật", "known_by": ["nhan_vat_1"], "reveal_when": "khi bị hỏi thẳng"}],
            }
        ],
        "relationships": {
            "auto_bootstrap": True,
            "edges": {
                "nhan_vat_1": {"user": {"tag": "bạn quen", "level": 60, "default": {"self": "tui", "call": "ông", "ref_3rd": "Nem"}}}
            },
        },
        "initial_facts": [{"id": "fact_1", "time": "trước mở đầu", "text": "Sự kiện ngắn <25 từ", "entities": ["nhan_vat_1"], "known_by": ["all"]}],
        "opening": {"user_start_location": "khu_chinh", "tension": 1, "channel_type": "in_person", "narration": "Lời dẫn mở đầu."},
    }, ensure_ascii=False)


def _safe_int(val: Any, default: int) -> int:
    if val is None or isinstance(val, bool):
        return default
    try:
        return int(float(val))
    except (TypeError, ValueError):
        return default


def _uniq_id(base: str, taken: set[str], fallback: str = "item") -> str:
    stem = rpformat.slug(base or fallback)
    cand = stem
    idx = 2
    while cand in taken:
        cand = f"{stem}_{idx}"
        idx += 1
    taken.add(cand)
    return cand


def _coerce_char_draft(raw: Any, fallback_id: str = "") -> dict[str, Any]:
    """Coerce common LLM JSON variations into a consistent ``char-v2`` shape."""
    if isinstance(raw, dict) and isinstance(raw.get("char"), dict):
        src = raw["char"]
    elif isinstance(raw, dict):
        src = raw
    else:
        src = {}
    card = copy.deepcopy(src)
    meta = dict(card.get("meta")) if isinstance(card.get("meta"), dict) else {}
    name = str(meta.get("name") or card.get("name") or card.get("ten") or fallback_id or "Nhân vật mới").strip()
    meta["name"] = name
    aliases = meta.get("aliases")
    if isinstance(aliases, str):
        aliases = [x.strip() for x in re.split(r"[,;\n]+", aliases) if x.strip()]
    elif not isinstance(aliases, list):
        aliases = [name.split()[-1]] if name else []
    else:
        aliases = [str(x).strip() for x in aliases if str(x).strip()]
    meta["aliases"] = aliases
    age = meta.get("age")
    if isinstance(age, str) and age.strip().isdigit():
        meta["age"] = int(age.strip())
    elif isinstance(age, float):
        meta["age"] = int(age)
    meta["gender"] = str(meta.get("gender") or "nữ").strip()
    meta["fictional"] = True
    meta.pop("avatar", None)

    core = dict(card.get("core")) if isinstance(card.get("core"), dict) else {}
    core["one_liner"] = str(core.get("one_liner") or name).strip()
    pers = core.get("personality")
    if isinstance(pers, str):
        pers = [x.strip(" -•\t") for x in re.split(r"[;\n,]+", pers) if x.strip(" -•\t")]
    elif isinstance(pers, list):
        pers = [str(x).strip() for x in pers if str(x).strip()]
    else:
        pers = []
    if not pers:
        pers = ["Tự nhiên, linh hoạt"]
    core["personality"] = pers
    core["values"] = str(core.get("values") or "").strip()
    bounds = core.get("boundaries")
    core["boundaries"] = [str(x).strip() for x in bounds if str(x).strip()] if isinstance(bounds, list) else []

    voice = dict(card.get("voice")) if isinstance(card.get("voice"), dict) else {}
    voice["dialect"] = str(voice.get("dialect") or "Trung tính").strip()
    voice["tone"] = str(voice.get("tone") or "").strip()
    raw_pd = voice.get("pronoun_defaults") if isinstance(voice.get("pronoun_defaults"), dict) else {}
    pd = copy.deepcopy(DEFAULT_PRONOUN_DEFAULTS)
    for k in pd:
        v = raw_pd.get(k)
        if isinstance(v, dict):
            pd[k] = {"self": str(v.get("self") or "tui"), "call": str(v.get("call") or "ông/bà")}
    voice["pronoun_defaults"] = pd

    raw_modes = voice.get("modes") if isinstance(voice.get("modes"), dict) else {}
    ip_raw = raw_modes.get("in_person") if isinstance(raw_modes.get("in_person"), dict) else {}
    tx_raw = raw_modes.get("texting") if isinstance(raw_modes.get("texting"), dict) else {}
    ip_tics = ip_raw.get("tics") if isinstance(ip_raw.get("tics"), list) else []
    ip_samples = ip_raw.get("samples") if isinstance(ip_raw.get("samples"), list) else []
    tx_samples = tx_raw.get("samples") if isinstance(tx_raw.get("samples"), list) else []
    voice["modes"] = {
        "in_person": {
            "style": str(ip_raw.get("style") or "Văn nói trực tiếp, lồng cử chỉ vào văn xuôi.").strip(),
            "tics": [str(x).strip() for x in ip_tics if str(x).strip()],
            "samples": [str(x).strip() for x in ip_samples if str(x).strip()],
        },
        "texting": {
            "style": str(tx_raw.get("style") or "Tin nhắn ngắn tách dòng.").strip(),
            "samples": [str(x).strip() for x in tx_samples if str(x).strip()],
        },
    }

    app = dict(card.get("appearance")) if isinstance(card.get("appearance"), dict) else {}
    app["summary"] = str(app.get("summary") or "").strip()
    outfits = app.get("outfits") if isinstance(app.get("outfits"), dict) else {}
    if not outfits.get("default"):
        outfits = {**outfits, "default": "Trang phục thường ngày"}
    app["outfits"] = outfits

    raw_mods = card.get("modules") if isinstance(card.get("modules"), list) else []
    mods_out = []
    used_mids: set[str] = set()
    for idx, m in enumerate(raw_mods):
        if isinstance(m, str) and m.strip():
            mid = _uniq_id(f"mod_{idx + 1}", used_mids, "mod")
            mods_out.append({"id": mid, "type": "backstory", "activation": "constant", "when": "", "keywords": [], "content": m.strip()})
        elif isinstance(m, dict):
            mid = _uniq_id(str(m.get("id") or f"mod_{idx + 1}"), used_mids, "mod")
            kws = m.get("keywords")
            kw_list = [str(x).strip() for x in kws if str(x).strip()] if isinstance(kws, list) else []
            act = str(m.get("activation") or ("keyword" if kw_list else "constant")).strip()
            if act == "keyword" and not kw_list:
                act = "constant"
            mods_out.append({
                "id": mid,
                "type": str(m.get("type") or "backstory").strip(),
                "activation": act,
                "when": str(m.get("when") or "").strip(),
                "keywords": kw_list,
                "content": str(m.get("content") or "").strip(),
            })

    cid = rpformat.slug(str(card.get("id") or fallback_id or name or "nv"))
    out: dict[str, Any] = {
        **card,
        "format": "char-v2",
        "id": cid,
        "meta": meta,
        "core": core,
        "voice": voice,
        "appearance": app,
        "modules": mods_out,
    }
    if isinstance(card.get("greetings"), list):
        out["greetings"] = [str(g).strip() for g in card["greetings"] if str(g).strip()]
    if card.get("scenario") is not None:
        out["scenario"] = str(card.get("scenario") or "").strip()
    return out


def _coerce_world_draft(raw: Any, preserved: dict[str, dict] | None = None) -> dict[str, Any]:
    """Coerce common LLM JSON shape glitches into a normalized ``world-v2`` draft."""
    if isinstance(raw, dict) and isinstance(raw.get("world"), dict):
        src = raw["world"]
    elif isinstance(raw, dict):
        src = raw
    else:
        src = {}
    world = copy.deepcopy(src)
    preserved = preserved or {}

    meta = dict(world.get("meta")) if isinstance(world.get("meta"), dict) else {}
    wname = str(meta.get("name") or world.get("name") or world.get("title") or "Thế giới mới").strip()
    meta["name"] = wname
    meta["genre"] = str(meta.get("genre") or "Đời thường").strip()

    rules = dict(world.get("rules")) if isinstance(world.get("rules"), dict) else {}
    wr = rules.get("world_rules")
    rules_list = [str(x).strip() for x in wr if str(x).strip()] if isinstance(wr, list) else ([str(wr).strip()] if isinstance(wr, str) and wr.strip() else [])
    rules = {"writing_style": str(rules.get("writing_style") or "").strip(), "world_rules": rules_list}

    u_raw = world.get("user") if isinstance(world.get("user"), dict) else {}
    u_aliases = u_raw.get("aliases")
    user_obj = {
        "id": "user",
        "name": str(u_raw.get("name") or "Nem").strip(),
        "aliases": [str(x).strip() for x in u_aliases if str(x).strip()] if isinstance(u_aliases, list) else [],
        "gender": str(u_raw.get("gender") or "nam").strip(),
        "persona": str(u_raw.get("persona") or "").strip(),
    }

    clk = world.get("clock") if isinstance(world.get("clock"), dict) else {}
    st_clk = clk.get("start") if isinstance(clk.get("start"), dict) else {}
    clock = {
        "mode": str(clk.get("mode") or "calendar"),
        "start": {
            "year": _safe_int(st_clk.get("year"), 2027),
            "month": max(1, min(12, _safe_int(st_clk.get("month"), 9))),
            "day": max(1, min(31, _safe_int(st_clk.get("day"), 15))),
            "hour": _safe_int(st_clk.get("hour"), 9) % 24,
            "minute": _safe_int(st_clk.get("minute"), 0) % 60,
        },
    }

    # Coerce locations (dict or list) and keep id remapping for downstream references
    raw_locs = world.get("locations")
    loc_entries: list[tuple[str, Any]] = []
    if isinstance(raw_locs, dict):
        loc_entries = list(raw_locs.items())
    elif isinstance(raw_locs, list):
        for idx, item in enumerate(raw_locs):
            if isinstance(item, dict):
                raw_lid = str(item.get("id") or item.get("slug") or item.get("name") or f"dia_diem_{idx + 1}")
                loc_entries.append((raw_lid, item))
            elif isinstance(item, str) and item.strip():
                loc_entries.append((item.strip(), {"name": item.strip()}))

    locs_out: dict[str, dict[str, Any]] = {}
    loc_remap: dict[str, str] = {}
    used_lids: set[str] = set()
    for idx, (raw_lid, node) in enumerate(loc_entries):
        nd = dict(node) if isinstance(node, dict) else {"name": str(node or raw_lid), "desc": ""}
        cid = _uniq_id(str(nd.get("id") or raw_lid or nd.get("name") or f"noi_{idx + 1}"), used_lids, "noi")
        loc_remap[str(raw_lid)] = cid
        if nd.get("id"):
            loc_remap[str(nd["id"])] = cid
        locs_out[cid] = {
            "name": str(nd.get("name") or cid).strip(),
            "parent": nd.get("parent"),
            "desc": str(nd.get("desc") or nd.get("description") or "").strip(),
            "tags": [str(t).strip() for t in (nd.get("tags") or []) if str(t).strip()] if isinstance(nd.get("tags"), list) else [],
            "travel_min": max(0, _safe_int(nd.get("travel_min"), 0)),
            "lore_ids": [str(x).strip() for x in (nd.get("lore_ids") or []) if str(x).strip()] if isinstance(nd.get("lore_ids"), list) else [],
            **({"adjacent": nd["adjacent"]} if isinstance(nd.get("adjacent"), list) else {}),
            **({"routes": nd["routes"]} if isinstance(nd.get("routes"), list) else {}),
            **spatial.naming_fields(nd),
        }

    # Remap parent / adjacent / routes and enforce exactly 1 acyclic root
    for lid, nd in locs_out.items():
        par = nd.get("parent")
        if par is not None:
            mapped = loc_remap.get(str(par), str(par))
            nd["parent"] = mapped if (mapped in locs_out and mapped != lid) else None
    if locs_out:
        roots = [k for k, v in locs_out.items() if not v.get("parent")]
        if not roots:
            first_k = next(iter(locs_out))
            locs_out[first_k]["parent"] = None
            roots = [first_k]
        main_root = roots[0]
        for extra_root in roots[1:]:
            locs_out[extra_root]["parent"] = main_root
        # Break any cycle among non-root nodes
        for lid, nd in locs_out.items():
            seen: set[str] = {lid}
            cur = nd.get("parent")
            while isinstance(cur, str) and cur in locs_out:
                if cur in seen:
                    nd["parent"] = main_root if lid != main_root else None
                    break
                seen.add(cur)
                cur = locs_out[cur].get("parent")
        for lid, nd in locs_out.items():
            if "adjacent" in nd:
                adj_clean = []
                for e in nd["adjacent"]:
                    if isinstance(e, dict):
                        to = loc_remap.get(str(e.get("to") or ""), str(e.get("to") or ""))
                        if to in locs_out and to != lid:
                            bar = barrier_id(str(e.get("barrier") or "").strip())
                            adj_clean.append({"to": to, **({"barrier": bar} if bar else {})})
                    elif isinstance(e, str):
                        to = loc_remap.get(e, e)
                        if to in locs_out and to != lid:
                            adj_clean.append({"to": to})
                nd["adjacent"] = adj_clean
            if "routes" in nd:
                rt_clean = []
                for e in nd["routes"]:
                    if isinstance(e, dict):
                        to = loc_remap.get(str(e.get("to") or ""), str(e.get("to") or ""))
                        if to in locs_out and to != lid:
                            rt_clean.append({**e, "to": to})
                    elif isinstance(e, str):
                        to = loc_remap.get(e, e)
                        if to in locs_out and to != lid:
                            rt_clean.append(to)
                nd["routes"] = rt_clean

    # Coerce lore
    raw_lore = world.get("lore")
    lore_items: list[Any] = []
    if isinstance(raw_lore, list):
        lore_items = raw_lore
    elif isinstance(raw_lore, dict):
        lore_items = [{"id": k, **(v if isinstance(v, dict) else {"content": str(v)})} for k, v in raw_lore.items()]
    lore_out: list[dict[str, Any]] = []
    used_lore_ids: set[str] = set()
    lore_remap: dict[str, str] = {}
    for idx, e in enumerate(lore_items):
        if isinstance(e, str) and e.strip():
            eid = _uniq_id(f"lore_{idx + 1}", used_lore_ids, "lore")
            lore_out.append({
                "id": eid,
                "title": f"Mục {idx + 1}",
                "activation": "director",
                "keys": [],
                "when": "Khi tình huống nhắc tới bối cảnh liên quan.",
                "content": e.strip(),
            })
        elif isinstance(e, dict):
            raw_eid = str(e.get("id") or e.get("title") or f"lore_{idx + 1}")
            eid = _uniq_id(raw_eid, used_lore_ids, "lore")
            lore_remap[raw_eid] = eid
            keys_raw = e.get("keys") if isinstance(e.get("keys"), list) else (e.get("keywords") if isinstance(e.get("keywords"), list) else [])
            keys = [str(k).strip() for k in keys_raw if str(k).strip()]
            act = str(e.get("activation") or ("constant" if e.get("constant") else "keyword" if keys else "director")).strip()
            if act == "keyword" and not keys:
                act = "director"
            lore_out.append({
                "id": eid,
                "title": str(e.get("title") or eid).strip(),
                "activation": act,
                "keys": keys,
                "when": str(e.get("when") or ("Khi nhắc tới chủ đề liên quan." if act == "director" else "")).strip(),
                "content": str(e.get("content") or "").strip(),
            })
    valid_lore_ids = {e["id"] for e in lore_out}
    for nd in locs_out.values():
        nd["lore_ids"] = [lore_remap.get(x, x) for x in nd.get("lore_ids", []) if lore_remap.get(x, x) in valid_lore_ids]

    # Collect characters (dict, list, embedded in cast, and preserved)
    raw_chars = world.get("characters")
    raw_cast = world.get("cast")
    cast_entries: list[tuple[str, Any]] = []
    if isinstance(raw_cast, list):
        for idx, item in enumerate(raw_cast):
            if isinstance(item, dict):
                raw_cid = str(item.get("char_id") or item.get("id") or f"nv_{idx + 1}")
                cast_entries.append((raw_cid, item))
    elif isinstance(raw_cast, dict):
        for raw_cid, item in raw_cast.items():
            if isinstance(item, dict):
                cast_entries.append((str(item.get("char_id") or raw_cid), item))

    char_sources: list[tuple[str, dict]] = []
    if isinstance(raw_chars, dict):
        for raw_cid, cobj in raw_chars.items():
            if isinstance(cobj, dict):
                char_sources.append((str(raw_cid), cobj))
    elif isinstance(raw_chars, list):
        for idx, cobj in enumerate(raw_chars):
            if isinstance(cobj, dict):
                raw_cid = str(cobj.get("id") or ((cobj.get("meta") or {}).get("name") if isinstance(cobj.get("meta"), dict) else "") or f"nv_{idx + 1}")
                char_sources.append((raw_cid, cobj))
    for raw_cid, entry in cast_entries:
        emb = entry.get("char") or entry.get("character")
        if isinstance(emb, dict):
            char_sources.append((raw_cid, emb))

    chars_out: dict[str, dict[str, Any]] = {}
    char_remap: dict[str, str] = {}
    used_cids: set[str] = set()
    # Reserve preserved IDs first so preserved characters keep their exact IDs
    for pid, pobj in preserved.items():
        used_cids.add(pid)
        char_remap[pid] = pid
        chars_out[pid] = copy.deepcopy(pobj)

    for raw_cid, cobj in char_sources:
        if raw_cid in preserved or str(cobj.get("id") or "") in preserved:
            pid = raw_cid if raw_cid in preserved else str(cobj.get("id"))
            char_remap[raw_cid] = pid
            continue
        coerced_c = _coerce_char_draft(cobj, fallback_id=raw_cid)
        cid = _uniq_id(coerced_c["id"], used_cids, "nv")
        coerced_c["id"] = cid
        char_remap[raw_cid] = cid
        if cobj.get("id"):
            char_remap[str(cobj["id"])] = cid
        chars_out[cid] = coerced_c

    # Coerce cast
    first_loc = next(iter(locs_out), "")
    cast_out: list[dict[str, Any]] = []
    seen_cast_cids: set[str] = set()
    for raw_cid, entry in cast_entries:
        cid = char_remap.get(raw_cid)
        if not cid or cid not in chars_out or cid in seen_cast_cids:
            continue
        seen_cast_cids.add(cid)
        sl_raw = str(entry.get("start_location") or "").strip()
        sl = loc_remap.get(sl_raw, sl_raw)
        if sl not in locs_out:
            sl = first_loc
        sched_out = {}
        if isinstance(entry.get("schedule_hint"), dict):
            for slot, loc in entry["schedule_hint"].items():
                if slot in ("morning", "afternoon", "evening", "night") and isinstance(loc, str):
                    mloc = loc_remap.get(loc, loc)
                    if mloc in locs_out:
                        sched_out[slot] = mloc
        secrets_out = []
        raw_sec = entry.get("secrets")
        sec_list = raw_sec if isinstance(raw_sec, list) else ([raw_sec] if isinstance(raw_sec, str) and raw_sec.strip() else [])
        for s_idx, s in enumerate(sec_list):
            if isinstance(s, str) and s.strip():
                secrets_out.append({
                    "id": f"sec_{cid}_{s_idx + 1:02d}",
                    "text": s.strip(),
                    "known_by": [cid],
                    "reveal_when": "khi bị hỏi thẳng hoặc tình huống ép buộc",
                })
            elif isinstance(s, dict) and str(s.get("text") or "").strip():
                kb_raw = s.get("known_by") if isinstance(s.get("known_by"), list) else []
                kb = [char_remap.get(str(k), str(k)) for k in kb_raw if str(k) == "user" or char_remap.get(str(k), str(k)) in chars_out]
                if not kb:
                    kb = [cid]
                secrets_out.append({
                    "id": rpformat.slug(str(s.get("id") or f"sec_{cid}_{s_idx + 1:02d}")),
                    "text": str(s.get("text") or "").strip(),
                    "known_by": kb,
                    "reveal_when": str(s.get("reveal_when") or "khi bị hỏi thẳng hoặc tình huống ép buộc").strip(),
                })
        cast_out.append({
            "char_id": cid,
            "role_in_world": str(entry.get("role_in_world") or chars_out[cid]["core"].get("one_liner") or "").strip(),
            "start_location": sl,
            "start_outfit": str(entry.get("start_outfit") or "default").strip(),
            "goal": str(entry.get("goal") or "").strip(),
            **({"schedule_hint": sched_out} if sched_out else {}),
            "secrets": secrets_out,
        })

    for cid, ch in chars_out.items():
        if cid not in seen_cast_cids:
            seen_cast_cids.add(cid)
            cast_out.append({
                "char_id": cid,
                "role_in_world": str((ch.get("core") or {}).get("one_liner") or "").strip(),
                "start_location": first_loc,
                "start_outfit": "default",
                "goal": "",
                "secrets": [],
            })

    # Coerce relationships.edges (nested dict or edge list)
    allowed_people = set(chars_out) | {"user"}
    for nd in locs_out.values():
        named = [char_remap.get(o, o) for o in nd.pop("owners", [])]
        if kept := [o for o in named if o in allowed_people]:
            nd["owners"] = kept
    rel_raw = world.get("relationships") if isinstance(world.get("relationships"), dict) else {}
    edges_in = rel_raw.get("edges")
    edges_out: dict[str, dict[str, dict[str, Any]]] = {}

    def _put_edge(src_raw: str, dst_raw: str, e_val: Any) -> None:
        src_id = "user" if src_raw == "user" else char_remap.get(src_raw, src_raw)
        dst_id = "user" if dst_raw == "user" else char_remap.get(dst_raw, dst_raw)
        if src_id not in allowed_people or dst_id not in allowed_people or src_id == dst_id:
            return
        dst_name = user_obj["name"] if dst_id == "user" else (str(((chars_out[dst_id].get("meta") or {}).get("name") or dst_id)).split() or [dst_id])[-1]
        if isinstance(e_val, str):
            ed: dict[str, Any] = {
                "tag": e_val.strip()[:120],
                "level": 55,
                "default": {"self": "tui", "call": dst_name, "ref_3rd": dst_name},
            }
        elif isinstance(e_val, dict):
            ed = copy.deepcopy(e_val)
            d = dict(ed.get("default")) if isinstance(ed.get("default"), dict) else {}
            d.setdefault("self", "tui")
            d.setdefault("call", dst_name)
            if not d.get("ref_3rd"):
                d["ref_3rd"] = dst_name
            ed["default"] = d
            if "level" in ed:
                ed["level"] = max(0, min(100, _safe_int(ed.get("level"), 55)))
            if "tag" in ed:
                ed["tag"] = str(ed.get("tag") or "").strip()
        else:
            return
        edges_out.setdefault(src_id, {})[dst_id] = ed

    if isinstance(edges_in, dict):
        for a, row in edges_in.items():
            if isinstance(row, dict):
                for b, eval_obj in row.items():
                    _put_edge(str(a), str(b), eval_obj)
    elif isinstance(edges_in, list):
        for item in edges_in:
            if isinstance(item, dict):
                s = str(item.get("from") or item.get("src") or item.get("source") or "")
                t = str(item.get("to") or item.get("dst") or item.get("target") or "")
                if s and t:
                    _put_edge(s, t, item)

    # Coerce initial_facts
    raw_facts = world.get("initial_facts")
    facts_in = raw_facts if isinstance(raw_facts, list) else []
    facts_out: list[dict[str, Any]] = []
    for idx, f in enumerate(facts_in):
        if isinstance(f, str) and f.strip():
            facts_out.append({
                "id": f"fact_{idx + 1}",
                "time": "trước mở đầu",
                "text": f.strip(),
                "entities": [],
                "known_by": ["all"],
            })
        elif isinstance(f, dict) and str(f.get("text") or "").strip():
            ents_raw = f.get("entities") if isinstance(f.get("entities"), list) else []
            ents = [e if e == "user" else char_remap.get(str(e), str(e)) for e in ents_raw if e == "user" or char_remap.get(str(e), str(e)) in chars_out]
            kb_raw = f.get("known_by") if isinstance(f.get("known_by"), list) else ["all"]
            kb = [k if k in ("all", "user") else char_remap.get(str(k), str(k)) for k in kb_raw if k in ("all", "user") or char_remap.get(str(k), str(k)) in chars_out]
            if not kb:
                kb = ["all"]
            facts_out.append({
                "id": rpformat.slug(str(f.get("id") or f"fact_{idx + 1}")),
                "time": str(f.get("time") or "trước mở đầu").strip(),
                "text": str(f.get("text") or "").strip(),
                "entities": ents,
                "known_by": kb,
            })

    # Coerce opening
    op_raw = world.get("opening") if isinstance(world.get("opening"), dict) else {}
    u_loc_raw = str(op_raw.get("user_start_location") or "").strip()
    u_loc = loc_remap.get(u_loc_raw, u_loc_raw)
    if u_loc not in locs_out:
        u_loc = first_loc
    ch_type = str(op_raw.get("channel_type") or "in_person").strip()
    if ch_type not in verify.CHANNELS:
        ch_type = "in_person"
    opening = {
        "user_start_location": u_loc,
        "tension": max(0, min(4, _safe_int(op_raw.get("tension"), 1))),
        "channel_type": ch_type,
        "narration": str(op_raw.get("narration") or "").strip(),
    }

    wid = rpformat.slug(str(world.get("id") or wname or "the_gioi"))
    return {
        "format": "world-v2",
        "id": wid,
        "meta": meta,
        "rules": rules,
        "user": user_obj,
        "clock": clock,
        "locations": locs_out,
        "lore": lore_out,
        "characters": chars_out,
        "cast": cast_out,
        "relationships": {"auto_bootstrap": bool(rel_raw.get("auto_bootstrap", True)), "edges": edges_out},
        "initial_facts": facts_out,
        "opening": opening,
    }


def _apply_mechanical_fixes(kind: str, data: dict[str, Any], report: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """Apply deterministic ``verify`` quick-fixes before deciding if an LLM repair pass is needed."""
    cur = data
    rep = report
    seen_fixes: set[tuple[str, str, str, str]] = set()
    for _ in range(12):
        fix_issue = next((it for it in (rep.get("issues") or []) if isinstance(it, dict) and isinstance(it.get("fix"), dict)), None)
        if not fix_issue:
            break
        fix = fix_issue["fix"]
        sig = (str(fix.get("op") or ""), str(fix.get("at") or ""), str(fix.get("location_id") or fix.get("index") or ""), f"{fix.get('src')}:{fix.get('dst')}")
        if sig in seen_fixes:
            break
        seen_fixes.add(sig)
        cur = verify.apply_quick_fix(kind, cur, fix)
        rep = verify.verify_char(cur) if kind == "char" else verify.verify_world(cur)
    return cur, rep


def _needs_repair(report: dict) -> bool:
    if not report.get("ok"):
        return True
    return any(
        it.get("code") in ("voice_tic_ellipsis", "voice_sample_ellipsis_count", "voice_sample_leading_ellipsis",
                           "voice_sound_description", "dialect_clash", "char_one_liner_len")
        for it in (report.get("issues") or [])
    )


def draft_char(
    brief: str,
    options: dict,
    *,
    dialect: str = "",
    age_hint: str = "",
    nsfw: bool = False,
    prefer_model: str = "logic",
    emit: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Generate a ``char-v2`` card from a short brief, then auto-verify and repair once if needed."""
    with spend.purpose("creator"):
        if emit:
            emit({"type": "phase", "label": "AI đang phác thảo hồ sơ nhân vật…"})
        sys_p = CREATOR_RULES + "\n\nSchema char-v2 chuẩn:\n" + _char_schema_hint()
        user_p = (
            f"Hãy tạo một nhân vật char-v2 hoàn chỉnh bằng tiếng Việt từ mô tả sau:\n{brief.strip()}\n"
            + (f"- Vùng miền ưu tiên: {dialect}\n" if dialect else "")
            + (f"- Tuổi gợi ý: {age_hint}\n" if age_hint else "")
            + (f"- Mức nội dung: {'18+ / lãng mạn người lớn (tuổi >= 20)' if nsfw else 'Đời thường'}\n")
        )
        raw, cost = _call_json_llm(options, sys_p, user_p, prefer=prefer_model, max_tokens=3600)
        card = _coerce_char_draft(raw)
        report = verify.verify_char(card)
        card, report = _apply_mechanical_fixes("char", card, report)
        repaired = False
        repair_error = ""
        if _needs_repair(report):
            if emit:
                emit({"type": "phase", "label": "Đang nhờ AI tự sửa theo Engine Verify…"})
            fix_p = (
                "Bản nháp char-v2 vừa tạo còn các lỗi/cảnh báo sau:\n"
                + json.dumps(report["issues"], ensure_ascii=False, indent=2)
                + "\n\nHãy sửa bản JSON bên dưới để hết sạch lỗi và cảnh báo giọng nói, giữ nguyên ý tưởng nhân vật. "
                "Trả về nguyên object char-v2 JSON:\n"
                + json.dumps(card, ensure_ascii=False)
            )
            try:
                raw2, c2 = _call_json_llm(options, sys_p, fix_p, prefer=prefer_model, max_tokens=3600)
                cost += c2
                cand = _coerce_char_draft(raw2, fallback_id=card.get("id") or "")
                if cand.get("meta"):
                    cand_rep = verify.verify_char(cand)
                    cand, cand_rep = _apply_mechanical_fixes("char", cand, cand_rep)
                    if len(cand_rep["errors"]) <= len(report["errors"]):
                        card = cand
                        report = cand_rep
                        repaired = True
            except Exception as exc:  # noqa: BLE001
                logger.warning("draft_char repair pass failed (keeping initial draft): %s", exc)
                repair_error = str(exc)
        out: dict[str, Any] = {"char": card, "report": report, "repaired": repaired, "cost": round(cost, 7)}
        if repair_error:
            out["repair_error"] = repair_error
        return out


def draft_world(
    brief: str,
    options: dict,
    *,
    existing_chars: list[dict] | None = None,
    char_count: int = 3,
    nsfw: bool = False,
    prefer_model: str = "logic",
    emit: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Generate a ``world-v2`` draft (reusing provided library characters if any) + verify & repair."""
    with spend.purpose("creator"):
        if emit:
            emit({"type": "phase", "label": "AI đang dựng thế giới & các địa điểm…"})
        preserved = {c["id"]: copy.deepcopy(c) for c in (existing_chars or []) if isinstance(c, dict) and c.get("id")}
        existing_desc = ""
        if preserved:
            lines = [
                f"- id='{cid}': {c.get('meta', {}).get('name', cid)} ({c.get('voice', {}).get('dialect', '')}) — {c.get('core', {}).get('one_liner', '')}"
                for cid, c in preserved.items()
            ]
            existing_desc = (
                "\nDùng ĐÚNG các nhân vật có sẵn dưới đây (giữ nguyên id, KHÔNG viết lại chi tiết trong characters cho các id này nếu muốn để trống hoặc chép ngắn, chỉ phân vai trong cast và đặt relationships):\n"
                + "\n".join(lines)
                + "\n"
            )
        sys_p = CREATOR_RULES + "\n\nSchema world-v2 chuẩn:\n" + _world_schema_hint()
        user_p = (
            f"Hãy dựng thế giới world-v2 tiếng Việt từ ý tưởng:\n{brief.strip()}\n"
            f"- Tổng số nhân vật dự kiến: {max(1, int(char_count))}\n"
            f"- Mức nội dung: {'18+ / lãng mạn người lớn (tuổi >= 20)' if nsfw else 'Đời thường'}\n"
            + existing_desc
        )
        raw, cost = _call_json_llm(options, sys_p, user_p, prefer=prefer_model, max_tokens=5500)
        world = _coerce_world_draft(raw, preserved)
        report = verify.verify_world(world)
        world, report = _apply_mechanical_fixes("world", world, report)
        repaired = False
        repair_error = ""
        if _needs_repair(report):
            if emit:
                emit({"type": "phase", "label": "Đang nhờ AI tự sửa theo Engine Verify…"})
            fix_p = (
                "Thế giới world-v2 vừa tạo còn lỗi/cảnh báo sau:\n"
                + json.dumps(report["issues"], ensure_ascii=False, indent=2)
                + "\n\nHãy sửa bản JSON bên dưới cho sạch lỗi và cảnh báo, giữ nguyên các id nhân vật có sẵn:\n"
                + json.dumps(world, ensure_ascii=False)
            )
            try:
                raw2, c2 = _call_json_llm(options, sys_p, fix_p, prefer=prefer_model, max_tokens=5500)
                cost += c2
                cand = _coerce_world_draft(raw2, preserved)
                if cand.get("locations"):
                    cand_rep = verify.verify_world(cand)
                    cand, cand_rep = _apply_mechanical_fixes("world", cand, cand_rep)
                    if len(cand_rep["errors"]) <= len(report["errors"]):
                        world = cand
                        report = cand_rep
                        repaired = True
            except Exception as exc:  # noqa: BLE001
                logger.warning("draft_world repair pass failed (keeping initial draft): %s", exc)
                repair_error = str(exc)
        out: dict[str, Any] = {"world": world, "report": report, "repaired": repaired, "cost": round(cost, 7)}
        if repair_error:
            out["repair_error"] = repair_error
        return out


def assist_field(
    action: str,
    kind: str,
    data: dict,
    options: dict,
    *,
    payload: dict | None = None,
) -> dict[str, Any]:
    """Targeted AI co-pilot actions returning a patch/diff for user review."""
    p = payload or {}
    with spend.purpose("creator"):
        if action == "voice_samples":
            ch = data if kind == "char" else ((data.get("characters") or {}).get(p.get("char_id") or "") or {})
            dialect = (ch.get("voice") or {}).get("dialect") or "Trung tính"
            sys_p = (
                CREATOR_RULES
                + "\nChỉ trả về JSON: {\"tics\": [\"...\"], \"in_person_samples\": [\"...\", \"...\", \"...\"], \"texting_samples\": [\"...\", \"...\", \"...\"]}."
            )
            user_p = (
                f"Viết 2-3 câu cửa miệng (tics), 3 câu thoại trực tiếp (thường ngày / vui-trêu / bực-ngại) và 3 mẫu tin nhắn "
                f"cho nhân vật sau (giọng {dialect}, đúng xưng hô):\n"
                + json.dumps({"meta": ch.get("meta"), "core": ch.get("core"), "voice": ch.get("voice")}, ensure_ascii=False)
            )
            res, cost = _call_json_llm(options, sys_p, user_p, prefer=p.get("prefer_model") or "writer", max_tokens=1600)
            patch = {
                "tics": list(res.get("tics") or [])[:3],
                "in_person_samples": list(res.get("in_person_samples") or [])[:3],
                "texting_samples": list(res.get("texting_samples") or [])[:3],
            }
            return {"action": action, "patch": patch, "cost": round(cost, 7)}

        if action == "fix_issues":
            issues = p.get("issues") or []
            sys_p = (
                CREATOR_RULES
                + "\nChỉ sửa đúng những trường liên quan tới danh sách lỗi/cảnh báo được gửi. "
                "Trả về JSON: {\"summary\": \"Mô tả ngắn đã sửa gì\", \"data\": <toàn bộ object đã sửa>}."
            )
            prefer = p.get("prefer_model") or ("writer" if any("voice" in str(i.get("code")) or "dialect" in str(i.get("code")) for i in issues) else "logic")
            user_p = (
                f"Loại tài nguyên: {kind}\nLỗi/cảnh báo cần sửa:\n"
                + json.dumps(issues, ensure_ascii=False, indent=2)
                + "\n\nDữ liệu hiện tại:\n"
                + json.dumps(data, ensure_ascii=False)
            )
            res, cost = _call_json_llm(options, sys_p, user_p, prefer=prefer, max_tokens=5000)
            raw_patched = res.get("data") if isinstance(res.get("data"), dict) else res
            if kind == "char" and isinstance(raw_patched, dict):
                patched = _coerce_char_draft(raw_patched, fallback_id=str(data.get("id") or ""))
                rep = verify.verify_char(patched)
                patched, rep = _apply_mechanical_fixes("char", patched, rep)
            elif kind == "world" and isinstance(raw_patched, dict):
                patched = _coerce_world_draft(raw_patched)
                rep = verify.verify_world(patched)
                patched, rep = _apply_mechanical_fixes("world", patched, rep)
            else:
                rep = {"ok": False, "errors": ["AI không trả về dữ liệu hợp lệ."], "warnings": [], "issues": []}
                patched = data
            return {"action": action, "summary": res.get("summary") or "Đã đề xuất bản sửa.", "data": patched, "report": rep, "cost": round(cost, 7)}

        if action == "convert_st_card":
            sys_p = (
                CREATOR_RULES
                + "\nHãy rút gọn hồ sơ SillyTavern dài dòng thành một card char-v2 tiếng Việt gọn, sắc nét, "
                "bỏ character_sheet rườm rà, tách chi tiết bối cảnh quan trọng thành 1-3 module (<=300 ký tự/module), "
                "viết 3 câu mẫu đúng chất giọng. Trả về JSON char-v2."
            )
            user_p = "Dữ liệu card hiện tại:\n" + json.dumps(data, ensure_ascii=False)
            res, cost = _call_json_llm(options, sys_p, user_p, prefer=p.get("prefer_model") or "logic", max_tokens=3600)
            raw_card = res.get("char") if isinstance(res.get("char"), dict) else res
            if isinstance(raw_card, dict):
                card = _coerce_char_draft(raw_card, fallback_id=str(data.get("id") or ""))
                if (data.get("meta") or {}).get("avatar"):
                    card.setdefault("meta", {})["avatar"] = data["meta"]["avatar"]
                if data.get("greetings") and not card.get("greetings"):
                    card["greetings"] = data["greetings"]
                rep = verify.verify_char(card)
                card, rep = _apply_mechanical_fixes("char", card, rep)
            else:
                card = data
                rep = verify.verify_char(card)
            return {"action": action, "char": card, "report": rep, "cost": round(cost, 7)}

        if action == "suggest_schedule" and kind == "world":
            locs = {lid: (n or {}).get("name") or lid for lid, n in (data.get("locations") or {}).items()}
            cast_brief = [
                {
                    "char_id": c.get("char_id"),
                    "name": (((data.get("characters") or {}).get(c.get("char_id")) or {}).get("meta") or {}).get("name"),
                    "role": c.get("role_in_world"),
                    "goal": c.get("goal"),
                }
                for c in (data.get("cast") or [])
            ]
            sys_p = (
                "Gợi ý vị trí bắt đầu và lịch sinh hoạt 4 buổi (morning, afternoon, evening, night) hợp lý cho từng nhân vật. "
                "Chỉ dùng đúng id địa điểm trong danh sách đã cho. "
                "Trả về JSON: {\"cast\": {\"<char_id>\": {\"start_location\": \"...\", \"schedule_hint\": {\"morning\": \"...\", ...}}}}."
            )
            user_p = f"Địa điểm:\n{json.dumps(locs, ensure_ascii=False)}\n\nNhân vật:\n{json.dumps(cast_brief, ensure_ascii=False)}"
            res, cost = _call_json_llm(options, sys_p, user_p, prefer=p.get("prefer_model") or "logic", max_tokens=2000)
            mapping = res.get("cast") if isinstance(res.get("cast"), dict) else res
            clean = {}
            for cid, item in (mapping or {}).items():
                if not isinstance(item, dict):
                    continue
                sl = item.get("start_location") if item.get("start_location") in locs else ""
                sched = {
                    slot: loc for slot, loc in (item.get("schedule_hint") or {}).items()
                    if slot in ("morning", "afternoon", "evening", "night") and loc in locs
                }
                clean[cid] = {"start_location": sl, "schedule_hint": sched}
            return {"action": action, "cast": clean, "cost": round(cost, 7)}

        if action == "suggest_relations" and kind == "world":
            pack, _ = rpformat.load_world(data)
            state = copy.deepcopy(pack.get("state") or rpformat.bootstrap_session(pack))
            or_key = endpoints.provider_key("openrouter")
            logic_ep = endpoints.logic_endpoint(options)
            new_state, cost = decisions.bootstrap_relationships_llm(or_key, logic_ep, pack, state, force_refresh=True)
            return {
                "action": action,
                "edges": ((new_state.get("relationships") or {}).get("edges") or {}),
                "cost": round(float(cost or 0.0), 7),
            }

        raise ValueError(f"Hành động AI chưa hỗ trợ: {action}")


def run_sandbox_turn(
    kind: str,
    data: dict,
    *,
    history: list[dict],
    user_msg: str,
    speaker_id: str | None = None,
    location_id: str | None = None,
    channel: str = "in_person",
    vibe: str = "lively",
    run_logic: bool = False,
    lorebooks: list[dict] | None = None,
    options: dict | None = None,
    emit: Callable[[dict[str, Any]], None],
) -> dict[str, Any]:
    """Run an ephemeral 1-turn test on unsaved draft data without touching DB ``sessions``."""
    with spend.purpose("creator"):
        o = llm.effective_writer_options({"provider": "openrouter", **dict(options or {})})
        if not o.get("provider"):
            o["provider"] = "openrouter"
        if kind == "char":
            pack = rpformat.build_single_world_pack(data, user_name="Nem", user_gender="nam")
        else:
            pack, _ = rpformat.load_world(data)
        state = copy.deepcopy(pack.get("state") or rpformat.bootstrap_session(pack))
        cids = [c["char_id"] for c in (pack.get("cast") or []) if c.get("char_id") in (pack.get("characters") or {})]
        if not cids:
            raise ValueError("Chưa có nhân vật nào để thử thoại.")
        sp = speaker_id if speaker_id in (pack.get("characters") or {}) else cids[0]

        locs = state.get("locations") or pack.get("locations") or {}
        loc = location_id if (location_id and location_id in locs) else ((state.get("entities") or {}).get("user") or {}).get("location_id")
        if loc:
            (state.setdefault("entities", {}).setdefault("user", {}))["location_id"] = loc
            (state["entities"].setdefault(sp, {}))["location_id"] = loc
        state["scene_vibe"] = vibe or "lively"
        state["scene_vibe_loc"] = loc
        if vibe == "conflict":
            state["tension"] = max(3, int(state.get("tension", 1)))
        state["active_channel"] = {"channel_type": channel or "in_person", "participants": ["user", sp], "group_id": None}

        hist = [dict(m) for m in (history or []) if isinstance(m, dict)]
        if user_msg.strip():
            next_tid = max([int(m.get("turn_id") or 0) for m in hist] + [0]) + 1
            hist.append({
                "turn_id": next_tid,
                "speaker": "user",
                "content": user_msg.strip(),
                "channel_type": channel or "in_person",
                "witnesses": ["user", sp],
            })

        cname = (((pack.get("characters") or {}).get(sp) or {}).get("meta") or {}).get("name") or sp
        logic_summary: dict[str, Any] | None = None
        if run_logic and kind == "world":
            emit({"type": "phase", "label": "Đang chạy Logic kiểm tra ngữ cảnh..."})
            or_key = endpoints.provider_key("openrouter")
            dmodel, lmodel = decisions.decision_models(o)
            dec_opts = {**o, "use_director": False, "director_script": False, "chain_max": 0, "use_appraisal": False, "offscreen_life": False}
            dec, next_state, _ = orchestrator.route_turn(
                or_key, dmodel, lmodel, pack, state, hist,
                source="user", channel_override=channel or "auto", force=sp,
                new_user_turn=bool(user_msg.strip()), options=dec_opts, session_id="",
                db_path=db.DB_PATH,
                direct_fn=lambda *_a: {},
            )
            state = next_state
            dec["speaker"] = sp
            dec["speaker_name"] = cname
            logic_summary = ((dec.get("v3_meta") or {}).get("logic_raw")) or (dec.get("v3_meta") or {})
        else:
            dec = {
                "speaker": sp,
                "speaker_name": cname,
                "channel_type": channel or "in_person",
                "scene_vibe": state["scene_vibe"],
                "tension": int(state.get("tension", 1)),
            }

        emit({"type": "phase", "label": f"Đang biên dịch 4 Zone cho {dec['speaker_name']}..."})
        msgs, lore_log, lore_tokens = orchestrator.compile_turn(
            pack, state, hist, dec, lorebooks or [], o, session_id="", embedder=None,
        )
        emit({"type": "lore", "entries": lore_log, "tokens": lore_tokens})

        gen = _stream_for_provider(o.get("provider"))
        rendered = turn_writer.render_turn(
            pack, state, hist, dec, o, gen, msgs, _writer_streams(), emit,
        )

        text = rendered["text"]
        ch_parts = (state.get("active_channel") or {}).get("participants") or ["user", sp]
        slip = pronoun_fix.detect_pronoun_slip(text, pack, state, sp, ch_parts, "user")
        done_ev = {
            "type": "done",
            "speaker": sp,
            "speaker_name": dec["speaker_name"],
            "content": text,
            "reasoning": rendered.get("reasoning") or "",
            "pronoun_check": {"ok": slip is None, "slip": slip},
            "lore_entries": lore_log,
            "lore_tokens": lore_tokens,
            "logic_summary": logic_summary,
            "usage": rendered.get("usage") or {},
        }
        emit(done_ev)
        return done_ev


def stream_sandbox_turn(
    kind: str,
    data: dict,
    *,
    history: list[dict],
    user_msg: str,
    speaker_id: str | None = None,
    location_id: str | None = None,
    channel: str = "in_person",
    vibe: str = "lively",
    run_logic: bool = False,
    lorebooks: list[dict] | None = None,
    options: dict | None = None,
) -> Iterator[dict[str, Any]]:
    """Streaming iterator wrapper over :func:`run_sandbox_turn`."""
    q: queue.Queue = queue.Queue()
    sentinel = object()
    err_box: list[BaseException] = []

    def _work() -> None:
        try:
            run_sandbox_turn(
                kind, data, history=history, user_msg=user_msg, speaker_id=speaker_id,
                location_id=location_id, channel=channel, vibe=vibe, run_logic=run_logic,
                lorebooks=lorebooks, options=options, emit=q.put,
            )
        except BaseException as exc:  # noqa: BLE001
            err_box.append(exc)
        finally:
            q.put(sentinel)

    import contextvars
    threading.Thread(target=contextvars.copy_context().run, args=(_work,), daemon=True).start()
    while True:
        item = q.get()
        if item is sentinel:
            break
        yield item
    if err_box:
        raise err_box[0]
