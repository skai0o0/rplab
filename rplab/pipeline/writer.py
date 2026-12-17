"""Phase 3: the Writer call of a turn, with its fallback route, pronoun fix and repeat check."""

import difflib
import re

from rplab.storage import prompts
from rplab import schemas as rpformat
from rplab.domains import pronoun_slip
from . import group, pronoun_fix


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


def render_turn(pack, state, history, dec, o, gen, msgs, stream_map, emit):
    """Run the Writer for one turn: stream the reply, fix a pronoun slip, rewrite a near-repeat."""
    usage, text = {}, ""
    final_reasoning = ""
    req_pass1, req_pass2 = None, None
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
                    if stream_as == "content":
                        emit(ev)
                elif et == "reasoning":
                    out_reason += ev["text"]
                    if stream_as != "silent" or emit_direct_non_content:
                        emit(ev)
                elif et == "usage":
                    out_usage = ev
                elif et == "request":
                    out_req = ev.get("body")
                    if emit_direct_non_content:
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
                if stream_as == "content" or emit_direct_non_content:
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
        fix_msgs = pronoun_fix.pronoun_fix_messages(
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

    emit({"type": "phase", "phase": "3", "label": "Pha 3: Đang viết..."})
    text, final_reasoning, usage, req_pass1, _, _ = _call_writer(
        msgs, active_opts, stream_as="content", emit_direct_non_content=True,
    )
    slip = pronoun_fix.detect_pronoun_slip(text, pack, state, dec["speaker"], eff_ch_parts, focus_id) if (not is_narr and not is_scene_all and text.strip()) else None
    if slip:
        emit({"type": "notice", "text": f"Phát hiện trượt đại từ '{slip['slipped']}' → đang sửa xưng hô..."})
        emit({"type": "reset_content"})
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
            stream_as="content",
            emit_direct_non_content=True,
        )
        final_reasoning += rw_reason_anti
        if ev_anti:
            usage = {
                **ev_anti,
                **{k: (ev_anti.get(k) or 0) + (u1.get(k) or 0) for k in ("prompt_tokens", "completion_tokens", "reasoning_tokens", "cost")},
            }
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
        "text": text.strip(), "reasoning": final_reasoning, "usage": usage,
        "pass1": req_pass1, "pass2": req_pass2, "writer_route": route_meta,
    }
