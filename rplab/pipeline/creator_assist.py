"""Engine-aware AI Co-Pilot and ephemeral Sandbox test turns for Creator Studio.

Every model call runs under ``spend.purpose("creator")`` and resolves keys via
``rplab.providers.endpoints``. Nothing here writes to the ``sessions`` table.
"""

from __future__ import annotations

import copy
import json
import queue
import threading
from typing import Any, Callable, Iterator

from rplab import schemas as rpformat
from rplab.epistemic import lorebook as lore4
from rplab.pipeline import orchestrator, pronoun_fix, writer as turn_writer
from rplab.providers import decisions, endpoints, llm, spend
from rplab.schemas import verify
from rplab.storage import db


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
    chunks: list[str] = []
    cost = 0.0
    for ev in fn(msgs, w_opts):
        if ev.get("type") == "content":
            chunks.append(ev.get("text") or "")
        elif ev.get("type") == "usage" and ev.get("cost") is not None:
            cost = float(ev["cost"] or 0.0)
    parsed = decisions._parse_or_repair_json("".join(chunks) or "{}")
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
                "acquaintance": {"self": "mình", "call": "bạn"},
                "elder_formal": {"self": "em", "call": "anh/chị"},
                "angry": {"self": "tôi", "call": "ông/bà"},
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
) -> dict[str, Any]:
    """Generate a ``char-v2`` card from a short brief, then auto-verify and repair once if needed."""
    with spend.purpose("creator"):
        sys_p = CREATOR_RULES + "\n\nSchema char-v2 chuẩn:\n" + _char_schema_hint()
        user_p = (
            f"Hãy tạo một nhân vật char-v2 hoàn chỉnh bằng tiếng Việt từ mô tả sau:\n{brief.strip()}\n"
            + (f"- Vùng miền ưu tiên: {dialect}\n" if dialect else "")
            + (f"- Tuổi gợi ý: {age_hint}\n" if age_hint else "")
            + (f"- Mức nội dung: {'18+ / lãng mạn người lớn (tuổi >= 20)' if nsfw else 'Đời thường'}\n")
        )
        raw, cost = _call_json_llm(options, sys_p, user_p, prefer=prefer_model, max_tokens=3600)
        card = raw.get("char") if isinstance(raw.get("char"), dict) else raw
        if not isinstance(card, dict):
            card = {}
        card["format"] = "char-v2"
        if isinstance(card.get("meta"), dict):
            card["meta"].pop("avatar", None)
        report = verify.verify_char(card)
        repaired = False
        if _needs_repair(report):
            repaired = True
            fix_p = (
                "Bản nháp char-v2 vừa tạo còn các lỗi/cảnh báo sau:\n"
                + json.dumps(report["issues"], ensure_ascii=False, indent=2)
                + "\n\nHãy sửa bản JSON bên dưới để hết sạch lỗi và cảnh báo giọng nói, giữ nguyên ý tưởng nhân vật. "
                "Trả về nguyên object char-v2 JSON:\n"
                + json.dumps(card, ensure_ascii=False)
            )
            raw2, c2 = _call_json_llm(options, sys_p, fix_p, prefer=prefer_model, max_tokens=3600)
            cost += c2
            cand = raw2.get("char") if isinstance(raw2.get("char"), dict) else raw2
            if isinstance(cand, dict) and cand.get("meta"):
                cand["format"] = "char-v2"
                cand["meta"].pop("avatar", None)
                card = cand
                report = verify.verify_char(card)
        return {"char": card, "report": report, "repaired": repaired, "cost": round(cost, 7)}


def draft_world(
    brief: str,
    options: dict,
    *,
    existing_chars: list[dict] | None = None,
    char_count: int = 3,
    nsfw: bool = False,
    prefer_model: str = "logic",
) -> dict[str, Any]:
    """Generate a ``world-v2`` draft (reusing provided library characters if any) + verify & repair."""
    with spend.purpose("creator"):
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
        sys_p = (
            CREATOR_RULES
            + "\n\nTrả về một object world-v2 hoàn chỉnh gồm: format='world-v2', id, meta {name, genre}, "
            "rules {writing_style, world_rules}, user {id:'user', name, aliases, gender, persona}, "
            "clock {mode:'calendar', start:{year,month,day,hour,minute}}, locations (5-10 nơi, đúng 1 node parent:null), "
            "lore (2-5 mục), characters (map char-v2), cast (role_in_world, start_location, start_outfit:'default', goal, schedule_hint, secrets), "
            "relationships {auto_bootstrap:true, edges}, initial_facts, opening {user_start_location, tension, channel_type, narration}."
        )
        user_p = (
            f"Hãy dựng thế giới world-v2 tiếng Việt từ ý tưởng:\n{brief.strip()}\n"
            f"- Tổng số nhân vật dự kiến: {max(1, int(char_count))}\n"
            f"- Mức nội dung: {'18+ / lãng mạn người lớn' if nsfw else 'Đời thường'}\n"
            + existing_desc
        )
        raw, cost = _call_json_llm(options, sys_p, user_p, prefer=prefer_model, max_tokens=5500)
        world = raw.get("world") if isinstance(raw.get("world"), dict) else raw
        if not isinstance(world, dict):
            world = {}
        world["format"] = "world-v2"
        if preserved:
            chars = world.setdefault("characters", {})
            for cid, cobj in preserved.items():
                chars[cid] = copy.deepcopy(cobj)
        report = verify.verify_world(world)
        repaired = False
        if _needs_repair(report):
            repaired = True
            fix_p = (
                "Thế giới world-v2 vừa tạo còn lỗi/cảnh báo sau:\n"
                + json.dumps(report["issues"], ensure_ascii=False, indent=2)
                + "\n\nHãy sửa bản JSON bên dưới cho sạch lỗi và cảnh báo, giữ nguyên các id nhân vật có sẵn:\n"
                + json.dumps(world, ensure_ascii=False)
            )
            raw2, c2 = _call_json_llm(options, sys_p, fix_p, prefer=prefer_model, max_tokens=5500)
            cost += c2
            cand = raw2.get("world") if isinstance(raw2.get("world"), dict) else raw2
            if isinstance(cand, dict) and cand.get("locations"):
                cand["format"] = "world-v2"
                if preserved:
                    chars = cand.setdefault("characters", {})
                    for cid, cobj in preserved.items():
                        chars[cid] = copy.deepcopy(cobj)
                world = cand
                report = verify.verify_world(world)
        return {"world": world, "report": report, "repaired": repaired, "cost": round(cost, 7)}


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
            patched = res.get("data") if isinstance(res.get("data"), dict) else res
            if kind == "char" and isinstance(patched, dict):
                patched["format"] = "char-v2"
                rep = verify.verify_char(patched)
            elif kind == "world" and isinstance(patched, dict):
                patched["format"] = "world-v2"
                rep = verify.verify_world(patched)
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
            card = res.get("char") if isinstance(res.get("char"), dict) else res
            if isinstance(card, dict):
                card["format"] = "char-v2"
                if (data.get("meta") or {}).get("avatar"):
                    card.setdefault("meta", {})["avatar"] = data["meta"]["avatar"]
                if data.get("greetings") and not card.get("greetings"):
                    card["greetings"] = data["greetings"]
                rep = verify.verify_char(card)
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
