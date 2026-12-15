"""Phases 3 and 4 shared by streaming turns and A/B replay."""

import difflib
import re

from rplab.storage import prompts
from rplab import schemas as rpformat
from rplab.domains import pronoun_slip
from . import group, judge, request_budget as rb, translator


class BudgetWriterError(ValueError):
    def __init__(self, kind, message):
        super().__init__(message)
        self.kind = kind


def render_budget_turn(pack, state, dec, o, gen, msgs, stream_map, emit):
    """Run one Writer request with no automatic retries or secondary models."""
    options, _, route = resolve_initial_options(o, dec, state)
    text, reasoning, usage, request, notices = "", "", {}, None, []
    fn = _stream_for(options, o, gen, stream_map)
    with rb.role("writer"):
        for event in fn(msgs, options):
            kind = event.get("type")
            if kind == "content":
                if event.get("text"):
                    rb.first_token()
                text += event.get("text", "")
                emit(event)
            elif kind == "reasoning":
                reasoning += event.get("text", "")
                emit(event)
            elif kind == "usage":
                usage = event
                rb.record_usage(event)
            elif kind == "request":
                request = event.get("body")
                emit(event)
            elif kind == "notice":
                notices.append(event.get("text", ""))
                emit(event)
    if any("Bị cắt" in notice for notice in notices):
        raise BudgetWriterError("invalid_output", "Model trả kết quả bị cắt.")
    blocked, why = is_writer_blocked(text, notices)
    if blocked:
        kind = "invalid_output" if why == "empty_response" else "refusal"
        raise BudgetWriterError(kind, "Model từ chối nội dung." if kind == "refusal" else "Model không trả về nội dung.")
    return {
        "text": text.strip(), "draft": "", "reasoning": reasoning, "usage": usage,
        "cost": 0, "pass1": request, "pass2": None, "judge": None, "rejudge": None,
        "translation": None, "writer_route": route,
    }


_WRITER_BLOCK_NOTICE_RE = re.compile(
    r"(?:bị chặn|PROHIBITED_CONTENT|SAFETY|RECITATION|BLOCKLIST|IMAGE_SAFETY|SPII|content_filter|kết thúc stream rỗng)",
    re.I,
)

_WRITER_REFUSAL_START_RE = re.compile(
    r"^(?:"
    r"i\s*(?:'m\s+sorry|apologize)[,.!]?\s*(?:but\s+)?i\s*(?:can(?:not|'t)|am\s+unable\s+to)|"
    r"i\s*(?:can(?:not|'t)|am\s+unable\s+to)\s+(?:assist|help|comply|fulfill|generate|create|write|continue|complete|provide|process)|"
    r"as\s+an\s+ai\b|"
    r"sorry,?\s*(?:but\s+)?i\s*(?:can(?:not|'t)|am\s+unable)|"
    r"(?:xin\s+lỗi|rất\s+tiếc)[,.!]?\s*(?:nhưng\s+)?(?:tôi|mình)\s*(?:không\s+thể|khó\s+có\s+thể)|"
    r"tôi\s+không\s+thể\s+(?:viết|tạo|tiếp\s+tục|mô\s+tả|đáp\s+ứng|hỗ\s+trợ|thực\s+hiện|xử\s+lý|cung\s+cấp)"
    r")\b",
    re.I,
)

_WRITER_REFUSAL_BODY_RE = re.compile(
    r"(?:nội\s+dung\s+(?:nhạy\s+cảm|tình\s+dục|18\+|nsfw|khiêu\s+dâm|vi\s+phạm)|"
    r"chính\s+sách\s+(?:an\s+toàn|nội\s+dung)|"
    r"(?:content|safety|usage)\s+polic(?:y|ies)|"
    r"explicit\s+sexual|sexually\s+explicit|cannot\s+fulfill|can't\s+fulfill|"
    r"yêu\s+cầu\s+này|nội\s+dung\s+này|cảnh\s+này)",
    re.I,
)


def build_writer_fallback_options(o):
    """Build complete fallback writer options, or None if unconfigured / identical to primary."""
    o = o or {}
    fb_model = (o.get("fallback_model") or "").strip()
    if not fb_model:
        return None
    fb_prov = (o.get("fallback_provider") or "openrouter").strip().lower()
    fb_base = (o.get("fallback_base_url") or "").strip()
    p_key = (o.get("provider") or "openrouter", (o.get("model") or "").strip(), (o.get("base_url") or "").strip())
    f_key = (fb_prov, fb_model, fb_base)
    if p_key == f_key:
        return None
    fb_reasoning = o.get("fallback_reasoning")
    if fb_reasoning in (None, ""):
        fb_reasoning = o.get("reasoning", "off")
    return {
        **o,
        "provider": fb_prov,
        "model": fb_model,
        "base_url": fb_base,
        "api_key": o.get("fallback_api_key") or "",
        "or_providers": o.get("fallback_or_providers") or "",
        "or_quant": o.get("fallback_or_quant") or "",
        "or_fallbacks": True,
        "reasoning": fb_reasoning,
        "safety": "BLOCK_NONE",
    }


def resolve_initial_options(o, dec=None, state=None):
    """Determine initial route (primary vs manual fallback vs intimate scene auto-route)."""
    o = o or {}
    fb_opts = build_writer_fallback_options(o)
    meta = {
        "used": "primary",
        "auto": False,
        "reason": "",
        "primary_provider": o.get("provider") or "",
        "primary_model": o.get("model") or "",
        "active_provider": o.get("provider") or "",
        "active_model": o.get("model") or "",
    }
    if not fb_opts:
        return o, None, meta
    if o.get("writer_route_mode") == "fallback":
        meta.update({
            "used": "fallback",
            "auto": False,
            "reason": "chuyển tay",
            "active_provider": fb_opts["provider"],
            "active_model": fb_opts["model"],
        })
        return fb_opts, fb_opts, meta
    vibe = (dec or {}).get("scene_vibe") or (state or {}).get("scene_vibe")
    frame_state_id = (
        ((dec or {}).get("v3_meta") or {}).get("active_frame")
        or (state or {}).get("interaction_frame")
        or {}
    ).get("state_id")
    if o.get("fallback_on_intimate") and (vibe == "intimate" or frame_state_id == "intimate_secluded"):
        meta.update({
            "used": "fallback",
            "auto": True,
            "reason": "nhịp cảnh intimate",
            "active_provider": fb_opts["provider"],
            "active_model": fb_opts["model"],
        })
        return fb_opts, fb_opts, meta
    return o, fb_opts, meta


def is_writer_blocked(text, notices=None, err=""):
    """Detect provider errors, safety blocks, empty streams, or assistant meta-refusals."""
    if err:
        return True, str(err)
    for n in notices or []:
        ns = str(n or "")
        if _WRITER_BLOCK_NOTICE_RE.search(ns):
            return True, ns
    s = (text or "").strip()
    if not s:
        return True, "empty_response"
    if len(s) < 700 and not s.startswith(("*", '"', "“", "—")):
        if _WRITER_REFUSAL_START_RE.match(s):
            has_rp_markup = bool(re.search(r'["“”*]', s))
            if not has_rp_markup or _WRITER_REFUSAL_BODY_RE.search(s):
                return True, f"refusal: {s[:120]}"
    return False, ""


def _stream_for(opts, primary_opts, default_gen, stream_map):
    if (
        opts is primary_opts
        or (
            opts.get("provider") == primary_opts.get("provider")
            and opts.get("model") == primary_opts.get("model")
            and (opts.get("base_url") or "") == (primary_opts.get("base_url") or "")
        )
    ):
        return default_gen
    return stream_map["gemini"] if opts.get("provider") in ("google", "vertex", "agy_byom") else stream_map["openai"]


def _resolve_turn_pronouns(pack, state, history, speaker_id, ch_parts, dec=None):
    if speaker_id == group.NARRATOR:
        return {}, None
    if speaker_id == group.SCENE_SPEAKER:
        chars = pack.get("characters") or {}
        scene_cids = [c for c in (ch_parts or []) if c in chars]
        if not scene_cids:
            scene_cids = [c for c in rpformat.co_located_npcs(pack, state) if c in chars]
        lines = []
        for cid in scene_cids[:6]:
            pr_c = rpformat.resolve_pronouns(pack, state, cid, ch_parts, focus_id=group.focus_target(history, cid))
            c_lines = pr_c.get("lines") or []
            if c_lines:
                lines.append(f"* {group.name_of(pack, cid)}:")
                lines.extend(f"  {l}" for l in c_lines)
        return {"lines": lines, "focus_rule_text": "", "focus_pair": None}, None
    eff_parts, focus_id = group.speaker_pronoun_context(pack, state, history, speaker_id, ch_parts, dec=dec)
    pr = rpformat.resolve_pronouns(pack, state, speaker_id, eff_parts, focus_id=focus_id)
    pr["_eff_parts"] = eff_parts
    return pr, focus_id


def _gate_inputs(pack, state, history, dec, turn_source):
    """Chuan bi du lieu chung cho Pha 4 Gate (gom skip Case #28 va blind_turns Case #24)."""
    is_narr = dec["speaker"] == group.NARRATOR
    is_scene_all = dec["speaker"] == group.SCENE_SPEAKER
    ch_parts = (state.get("active_channel") or {}).get("participants") or []
    is_chain = (turn_source == "npc_chain")
    is_continue = (not history or history[-1]["speaker"] != "user") and not is_chain
    last_user_msg = next((m["content"] for m in reversed(history) if m["speaker"] == "user"), "")
    if is_chain and history and history[-1]["speaker"] != "user":
        prev_npc_name = group.name_of(pack, history[-1]["speaker"])
        user_msg = (last_user_msg or "(chưa có)") + f"\n(Sau đó {prev_npc_name} vừa nói/làm: {history[-1]['content']})"
    elif is_continue:
        user_msg = "(người chơi không nói gì, muốn câu chuyện tự tiếp diễn)"
    else:
        user_msg = history[-1]["content"]
    op_nar = (pack.get("opening") or {}).get("narration", "") if isinstance(pack.get("opening"), dict) else (pack.get("opening") or "")
    if is_scene_all:
        prev = next((m["content"] for m in reversed(history) if m["speaker"] != "user"), op_nar)
    else:
        prev = next((m["content"] for m in reversed(history) if m["speaker"] == dec["speaker"]), op_nar)
    skip = (
        ["tra_loi_dung", "mo_dien_bien_moi"] if (is_continue or is_chain)
        else (["mo_dien_bien_moi"] if (dec.get("turn_type") == "chuyen_canh" or dec.get("user_pass_ball")) else [])
    )
    if is_scene_all:
        for k_sk in ("viet_thoai_nv_khac", "sai_xung_ho", "metagaming_leak"):
            if k_sk not in skip:
                skip.append(k_sk)
    other_chars_text = "" if is_scene_all else ", ".join(group.name_of(pack, c) for c in ch_parts if c not in ("user", dec["speaker"]))
    blind_turns_text = "" if (is_narr or is_scene_all) else ", ".join(
        f"#{m.get('turn_id', i + 1)}"
        for i, m in enumerate(history[-5:])
        if isinstance(m.get("witnesses"), list) and dec["speaker"] not in m["witnesses"] and m.get("speaker") != dec["speaker"]
    )
    return user_msg, prev, skip, other_chars_text, blind_turns_text


def render_turn(key, pack, state, history, dec, turn_source, o, gen,
                msgs, active_lore, use_trans, stream_map, emit):
    """Run the writer, optional translation and quality gate for one turn."""
    user_display = group.user_name_of(pack)
    extra_cost = 0.0
    usage, text = {}, ""
    draft_text, draft_reasoning, final_reasoning = "", "", ""
    req_pass1, req_pass2 = None, None
    jr_out, jr2_out = None, None
    trans_meta = None
    notices = []

    def _note(ev):
        if ev.get("type") == "notice" and ev.get("text"):
            t = str(ev["text"]).strip()
            if t and t not in notices:
                notices.append(t)

    active_opts, fb_opts, route_meta = resolve_initial_options(o, dec, state)
    auto_fb = bool(o.get("fallback_enabled", True)) and fb_opts is not None
    if route_meta["used"] == "fallback":
        emit({"type": "writer_route", **route_meta})

    def _call_writer(call_msgs, call_opts, *, stream_as="content", emit_direct_non_content=False):
        """Stream one writer pass and fall back transparently on error or refusal when configured."""
        nonlocal active_opts, route_meta

        def _run_single(cur_opts):
            out_txt, out_reason, out_usage, out_req, out_notices, cut_flag = "", "", {}, None, [], False
            fn = _stream_for(cur_opts, o, gen, stream_map)
            for ev in fn(call_msgs, cur_opts):
                _note(ev)
                et = ev.get("type")
                if et == "notice" and ev.get("text"):
                    out_notices.append(str(ev["text"]).strip())
                    if "Bị cắt" in ev["text"]:
                        cut_flag = True
                if et == "content":
                    out_txt += ev["text"]
                    if stream_as == "draft":
                        emit({"type": "draft", "text": ev["text"]})
                    elif stream_as == "content":
                        emit(ev)
                elif et == "reasoning":
                    out_reason += ev["text"]
                    if stream_as != "silent" or emit_direct_non_content:
                        emit(ev)
                elif et == "usage":
                    out_usage = ev
                elif et == "request":
                    out_req = ev.get("body")
                    if emit_direct_non_content or stream_as == "draft":
                        emit(ev)
                elif emit_direct_non_content and et != "content":
                    emit(ev)
            return out_txt, out_reason, out_usage, out_req, out_notices, cut_flag

        # Per-call overrides (a longer budget, reasoning off for a pronoun fix) apply on top of whichever
        # route is active, so they survive a switch to the fallback model.
        ovr = {k: call_opts[k] for k in ("max_tokens",) if k in call_opts}
        if "reasoning" in call_opts and call_opts["reasoning"] != active_opts.get("reasoning"):
            ovr["reasoning"] = call_opts["reasoning"]
        cur = {**active_opts, **ovr}
        can_fb = auto_fb and fb_opts is not None and active_opts is o
        err_msg = ""
        out_txt, out_reason, out_usage, out_req, out_notices, cut_flag = "", "", {}, None, [], False
        try:
            out_txt, out_reason, out_usage, out_req, out_notices, cut_flag = _run_single(cur)
        except Exception as exc:
            if not can_fb:
                raise
            err_msg = str(exc)

        if can_fb:
            blocked, block_reason = is_writer_blocked(out_txt, out_notices, err_msg)
            if blocked:
                p_label = o.get("model") or o.get("provider") or "primary"
                f_label = fb_opts.get("model") or fb_opts.get("provider") or "fallback"
                emit({"type": "notice", "text": f"Model chính ({p_label}) bị chặn/lỗi ({block_reason}) → tự chuyển sang dự phòng ({f_label})."})
                if stream_as in ("content", "draft") or emit_direct_non_content:
                    emit({"type": "reset_content"})
                active_opts = fb_opts
                route_meta = {
                    **route_meta,
                    "used": "fallback",
                    "auto": True,
                    "reason": block_reason,
                    "active_provider": fb_opts["provider"],
                    "active_model": fb_opts["model"],
                }
                emit({"type": "writer_route", **route_meta})
                fb_call = {**fb_opts, **ovr}
                return _run_single(fb_call)

        return out_txt, out_reason, out_usage, out_req, out_notices, cut_flag

    def _fix_pronouns(src_text, slip_info):
        """Swap wrong pronouns in src_text with one small request: the reply + pair rules, no scene, no reasoning.

        Returns (text, request body); src_text comes back unchanged when there is no rule to restore or
        the answer does not look like the same reply with a few words swapped.
        """
        nonlocal usage
        fix_msgs = judge.pronoun_fix_messages(
            src_text, dec["speaker_name"], slip=slip_info, focus_pair=focus_pair, pronoun_rule_text=pronoun_rule_text,
        )
        if not fix_msgs:
            return src_text, None
        u1 = usage
        fixed, _, ev2, req_fix, _, _ = _call_writer(
            fix_msgs, {"reasoning": "off"}, stream_as="silent", emit_direct_non_content=False,
        )
        if ev2:
            usage = {
                **ev2,
                **{k: (ev2.get(k) or 0) + (u1.get(k) or 0) for k in ("prompt_tokens", "completion_tokens", "reasoning_tokens", "cost")},
            }
        fixed = re.sub(r"^\s*<<<\s*|\s*>>>\s*$", "", fixed or "").strip()
        if not pronoun_slip.only_pronouns_changed(src_text, fixed):
            emit({"type": "notice", "text": "Bản sửa xưng hô đổi cả chữ khác ngoài đại từ → giữ bản gốc."})
            return src_text, req_fix
        return fixed, req_fix

    ch_parts = (state.get("active_channel") or {}).get("participants") or []
    is_narr = dec["speaker"] == group.NARRATOR
    is_scene_all = dec["speaker"] == group.SCENE_SPEAKER
    pr_info, focus_id = _resolve_turn_pronouns(pack, state, history, dec["speaker"], ch_parts, dec)
    eff_ch_parts = pr_info.get("_eff_parts") or ch_parts
    pronoun_rule_text = pr_info.get("focus_rule_text", "")
    focus_pair = pr_info.get("focus_pair")

    def _translate(raw_src, stream_to_content=False, extra_fix_note=""):
        nonlocal extra_cost, trans_meta
        if not (raw_src or "").strip():
            return ""
        pv = translator.pivot_of(o)
        lbl = (
            "Pha 3b: Đang viết văn từ dàn ý (OUTLINE → VI)..."
            if pv == "outline"
            else f"Pha 3b: Đang biên dịch ({pv.upper()} → VI)..."
        )
        emit({"type": "phase", "phase": "3b", "label": lbl})
        vi_text, tmeta = translator.run_translate(
            raw_src, pack, state, history, dec, pr_info, o, stream_map,
            on_chunk=(lambda ch: emit({"type": "content", "text": ch})) if stream_to_content else None,
            extra_fix_note=extra_fix_note,
            on_reset=(lambda: emit({"type": "reset_content"})) if stream_to_content else None,
            active_lore=active_lore,
        )
        extra_cost += tmeta.get("cost") or 0
        trans_meta = tmeta
        emit({"type": "translation", **{k: v for k, v in tmeta.items() if k != "request_body"}})
        return vi_text

    emit({"type": "phase", "phase": "3", "label": "Pha 3: Đang viết..."})
    raw_draft = ""
    if o.get("gate"):
        draft, draft_reasoning, usage, req_pass1, _, cut = _call_writer(
            msgs, active_opts, stream_as="draft",
        )
        raw_draft = draft
        if use_trans and raw_draft.strip():
            draft = _translate(raw_draft, stream_to_content=False)
        draft_text = draft
        user_msg, prev, skip, other_chars_text, blind_turns_text = _gate_inputs(pack, state, history, dec, turn_source)
        jthresh = float(o.get("judge_threshold", 0.6))

        emit({"type": "phase", "phase": "4", "label": "Pha 4: Đang rà soát cổng chấm..."})
        slip = judge.detect_pronoun_slip(draft, pack, state, dec["speaker"], eff_ch_parts, focus_id) if (not is_narr and not is_scene_all) else None
        jr = judge.judge(
            key, o.get("judge_model") or judge.JUDGE_MODELS[0], prev, user_msg, draft,
            dec["speaker_name"], user_display, jthresh, skip=skip,
            other_chars_text=other_chars_text, pronoun_rule_text=pronoun_rule_text, is_narrator=is_narr,
            blind_turns_text=blind_turns_text,
        )
        jr["labels"] = {k: v["label"] for k, v in judge.CRITERIA.items()} | {"bi_cat": "bị cắt cụt"}
        if slip and "sai_xung_ho" not in (jr.get("failed") or []):
            jr["passed"] = False
            jr["failed"] = list(jr.get("failed", [])) + ["sai_xung_ho"]
            jr.setdefault("probs", {})["sai_xung_ho"] = 1.0
            jr["regex_pronoun_slip"] = slip["slipped"]
            if jr.get("decision_trace"):
                jr["decision_trace"]["rows"].append({
                    "key": "regex_pronoun_slip", "type": "regex",
                    "question": "Hậu kiểm Regex 0ms trên lời thoại ngoặc kép",
                    "answer": f"Phát hiện từ cấm: {slip['slipped']}", "threshold": "0ms",
                    "effect": "Ép sửa xưng hô (sai_xung_ho)",
                })
        if cut:
            jr["passed"] = False
            jr["failed"] = list(jr.get("failed", [])) + ["bi_cat"]
            jr["score"] = 0
        jr_out = jr
        emit({"type": "judge", **{k: v for k, v in jr.items() if k != "decision_trace"}})
        extra_cost += jr.get("cost") or 0
        if (jr.get("passed") and not cut) or not draft.strip():
            text = draft
            final_reasoning = draft_reasoning
            emit({"type": "content", "text": draft})
        else:
            failed = [k for k in jr.get("failed", []) if k in judge.CRITERIA]
            if use_trans and failed == ["sai_xung_ho"] and not cut and raw_draft.strip():
                emit({"type": "phase", "phase": "4b", "label": "Pha 4: Đang sửa lại xưng hô ở bước biên dịch..."})
                fix_note = pronoun_rule_text or ""
                if slip:
                    fix_note += f"\nTừ cấm vừa bị trượt: '{slip['slipped']}' — tuyệt đối không dùng."
                text = _translate(raw_draft, stream_to_content=True, extra_fix_note=fix_note)
                final_reasoning = draft_reasoning
            elif failed == ["sai_xung_ho"] and not cut and not use_trans:
                emit({"type": "phase", "phase": "4b", "label": "Pha 4: Đang sửa xưng hô..."})
                text, req_pass2 = _fix_pronouns(draft, slip)
                final_reasoning = draft_reasoning
                emit({"type": "content", "text": text})
            else:
                emit({"type": "phase", "phase": "4b", "label": "Pha 4: Đang viết lại sửa lỗi..."})
                fix = judge.fix_instruction(
                    draft, failed, jr.get("probs", {}), dec["speaker_name"], user_display,
                    other_chars_text=other_chars_text, pronoun_rule_text=pronoun_rule_text, focus_pair=focus_pair,
                    blind_turns_text=blind_turns_text,
                )
                u1 = usage
                rw_out, rw_reasoning, ev2, req_pass2, _, _ = _call_writer(
                    msgs + [{"role": "system", "content": fix}],
                    {**active_opts, "max_tokens": int(active_opts.get("max_tokens", 1500)) * 2},
                    stream_as="silent" if use_trans else "content",
                    emit_direct_non_content=True,
                )
                if use_trans:
                    rw_raw = rw_out
                else:
                    text = rw_out
                if ev2:
                    usage = {
                        **ev2,
                        **{k: (ev2.get(k) or 0) + (u1.get(k) or 0) for k in ("prompt_tokens", "completion_tokens", "reasoning_tokens", "cost")},
                    }
                final_reasoning = rw_reasoning or draft_reasoning
                if use_trans and rw_raw.strip():
                    text = _translate(rw_raw, stream_to_content=True)
            if text.strip():
                jr2 = judge.judge(
                    key, o.get("judge_model") or judge.JUDGE_MODELS[0], prev, user_msg, text,
                    dec["speaker_name"], user_display, jthresh, skip=skip,
                    other_chars_text=other_chars_text, pronoun_rule_text=pronoun_rule_text, is_narrator=is_narr,
                    blind_turns_text=blind_turns_text,
                )
                jr2_out = jr2
                extra_cost += jr2.get("cost") or 0
                keep_draft = not jr2.get("error") and jr2.get("score", 0) < jr.get("score", 0)
                emit({
                    "type": "rejudge", "score_draft": jr.get("score"), "score_final": jr2.get("score"),
                    "passed": jr2.get("passed"), "failed": jr2.get("failed"), "kept": "draft" if keep_draft else "final",
                })
                if keep_draft:
                    text = draft
                    final_reasoning = draft_reasoning
                    emit({"type": "reset_content"})
                    emit({"type": "content", "text": draft})
    else:
        if use_trans:
            raw_draft, final_reasoning, usage, req_pass1, _, _ = _call_writer(
                msgs, active_opts, stream_as="draft", emit_direct_non_content=True,
            )
            draft_text = raw_draft
            if raw_draft.strip():
                text = _translate(raw_draft, stream_to_content=True)
        else:
            text, final_reasoning, usage, req_pass1, _, _ = _call_writer(
                msgs, active_opts, stream_as="content", emit_direct_non_content=True,
            )
        slip = judge.detect_pronoun_slip(text, pack, state, dec["speaker"], eff_ch_parts, focus_id) if (not is_narr and not is_scene_all and text.strip()) else None
        if slip:
            emit({"type": "notice", "text": f"Phát hiện trượt đại từ '{slip['slipped']}' → đang sửa xưng hô..."})
            emit({"type": "reset_content"})
            if use_trans and raw_draft.strip():
                fix_note = (pronoun_rule_text or "") + f"\nTừ cấm vừa bị trượt: '{slip['slipped']}' — tuyệt đối không dùng."
                text = _translate(raw_draft, stream_to_content=True, extra_fix_note=fix_note)
            else:
                fixed, req_pass2 = _fix_pronouns(text, slip)
                emit({"type": "content", "text": fixed})
                text = fixed

    # Chong lap
    prev_ai = next((m["content"] for m in reversed(history) if m["speaker"] != "user"), "")
    if prev_ai and difflib.SequenceMatcher(None, prev_ai[:1500], text.strip()[:1500]).ratio() > 0.6:
        emit({"type": "notice", "text": "Bản vừa viết lặp lại gần nguyên văn tin trước → viết lại."})
        emit({"type": "reset_content"})
        u1 = usage
        anti = {
            "role": "system",
            "content": prompts.get_text("judge.anti_repeat"),
        }
        rw_anti, rw_reason_anti, ev_anti, req_pass2, _, _ = _call_writer(
            msgs + [anti],
            active_opts,
            stream_as="silent" if use_trans else "content",
            emit_direct_non_content=True,
        )
        final_reasoning += rw_reason_anti
        if ev_anti:
            usage = {
                **ev_anti,
                **{k: (ev_anti.get(k) or 0) + (u1.get(k) or 0) for k in ("prompt_tokens", "completion_tokens", "reasoning_tokens", "cost")},
            }
        if use_trans:
            text = _translate(rw_anti, stream_to_content=True) if rw_anti.strip() else ""
        else:
            text = rw_anti

    if not text.strip():
        diag = list(notices)
        tok_bits = [
            f"{k}={usage[k]}" for k in ("prompt_tokens", "reasoning_tokens", "completion_tokens")
            if usage.get(k) is not None
        ]
        if tok_bits:
            diag.append(", ".join(tok_bits))
        elif final_reasoning.strip():
            diag.append(f"đã nghĩ {len(final_reasoning)} ký tự nhưng chưa xuất nội dung")
        suffix = f" [{' | '.join(diag)}]" if diag else ""
        raise ValueError(f"Model không trả về nội dung cho lượt này.{suffix}")

    return {
        "text": text.strip(), "draft": draft_text, "reasoning": final_reasoning,
        "usage": usage, "cost": extra_cost, "pass1": req_pass1, "pass2": req_pass2,
        "judge": jr_out, "rejudge": jr2_out, "translation": trans_meta,
        "writer_route": route_meta,
    }
