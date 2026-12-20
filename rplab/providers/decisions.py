"""Decision Sensor API, structured JSON extraction, and turn-0 relationship bootstrap."""

from concurrent.futures import ThreadPoolExecutor
import copy
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request

from rplab.domains.constants import (
    DECISIONS_URL,
    MOODS,
    OPENROUTER_CHAT_URL,
    SCENE_VIBES,
    SCENE_VIBE_CRITERIA,
    TENSION,
)
from rplab.domains.pronouns import cast_by_id, user_name_of
from rplab.domains.relationships import relationship_evidence
from rplab.providers import endpoints, llm, or_routing, spend
from rplab.storage import prompts
from rplab import schemas as rpformat

def _post_headers(url, headers, body, timeout=60):
    import os
    import sys
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if root not in sys.path:
        sys.path.insert(0, root)
    from rplab.pipeline import request_budget as rb

    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "User-Agent": llm.USER_AGENT, **headers},
    )
    last = None
    for attempt in range(llm.SEND_ATTEMPTS):
        try:
            rb.before_send()
            result = json.loads(urllib.request.urlopen(req, timeout=timeout).read())
            usage = result.get("usage") if isinstance(result, dict) else None
            rb.record_usage(usage)
            spend.record(
                usage, model=body.get("model"), provider=(result or {}).get("provider"),
                kind="decision" if "/decisions" in url else "extract", gen_id=(result or {}).get("id"),
            )
            return result
        except rb.BudgetExceeded:
            raise
        except urllib.error.URLError as e:
            last = f"HTTP {e.code}: {e.read().decode(errors='replace')[:300]}" if isinstance(e, urllib.error.HTTPError) else str(e)
            wait = llm.retry_wait(e, attempt)
            if wait is None:
                break
            time.sleep(wait)
        except Exception as e:
            last = str(e)
            break
    raise RuntimeError(last)


def _custom_chat(url, headers, body):
    """``_custom_chat_once``, asked again while the server is busy (nothing has been used from the answer yet)."""
    for attempt in range(llm.SEND_ATTEMPTS):
        try:
            return _custom_chat_once(url, headers, body)
        except llm.StreamError as e:
            wait = llm.retry_wait(e, attempt)
            if wait is None:
                raise
            time.sleep(wait)


def _custom_chat_once(url, headers, body):
    """One chat completion from an OpenAI-compatible server, read as a stream, returned in the plain shape.

    Self-hosted models sit behind tunnels and proxies that drop a request whose answer has not begun
    within ~100 s (Cloudflare). Gemma thinking through a director-sized Logic call takes longer, so the
    plain request died with a TLS EOF or a read timeout. Streamed, the tokens keep the connection alive
    and the timeout bounds each silence instead of the whole answer.
    """
    from rplab.pipeline import request_budget as rb

    resp = llm.open_stream(url, body, headers)
    content, finish, usage, gen_id = [], None, {}, None
    try:
        for data in llm.sse_lines(resp):
            if data == "[DONE]":
                break
            try:
                j = json.loads(data)
            except json.JSONDecodeError:
                continue
            if j.get("error"):
                raise llm.StreamError(j["error"])
            gen_id = j.get("id") or gen_id
            for ch in j.get("choices") or []:
                if (ch.get("delta") or {}).get("content"):
                    content.append(ch["delta"]["content"])
                finish = ch.get("finish_reason") or finish
            usage = j.get("usage") or usage
    except BaseException:
        spend.record(usage, model=body.get("model"), provider="custom", kind="extract", ok=False, gen_id=gen_id)
        raise
    rb.record_usage(usage)
    spend.record(usage, model=body.get("model"), provider="custom", kind="extract", gen_id=gen_id)
    return {"choices": [{"message": {"content": "".join(content)}, "finish_reason": finish}], "usage": usage}


def _post(url, api_key, body, timeout=60):
    return _post_headers(
        url,
        {"Authorization": f"Bearer {api_key}", "X-Title": "RP Lab"},
        body,
        timeout=timeout,
    )


# ----------------------------------------------------------------------------- Tang 2 & 3 Abstraction
def _decision_number(value, low, high):
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return result if low <= result <= high else None


def _decision_answers(questions, raw):
    if not isinstance(raw, dict):
        return {}
    answers = {}
    for key, question in questions.items():
        response = raw.get(key)
        if not isinstance(response, dict):
            continue
        kind = question.get("type")
        criteria = question.get("criteria") or {}
        if kind == "choice":
            choice = response.get("choice")
            confidence = _decision_number(response.get("confidence"), 0, 1)
            if isinstance(choice, str) and choice in criteria:
                answer = {"choice": choice, "confidence": confidence if confidence is not None else 0.0}
                probabilities = response.get("probabilities")
                if isinstance(probabilities, dict):
                    answer["probabilities"] = {
                        item: probability for item in criteria if
                        (probability := _decision_number(probabilities.get(item), 0, 1)) is not None
                    }
                answers[key] = answer
        elif kind in ("noul", "score"):
            maximum = len(criteria) - 1 if kind == "score" and criteria else 1
            number = _decision_number(response.get(kind), 0, maximum)
            if number is not None:
                answers[key] = {kind: number}
    return answers


def wire_questions(questions: dict) -> dict:
    """The Decision API wants ``score`` criteria as an ordered array (index = score).

    Engine code may describe a scale as ``{"0": "...", "1": "..."}``; sending that dict made the API
    reject the WHOLE call with HTTP 400, so every R2 call that carried an intensity question failed.
    """
    out = {}
    for key, q in (questions or {}).items():
        if isinstance(q, dict) and q.get("type") == "score" and isinstance(q.get("criteria"), dict):
            crit = q["criteria"]
            ordered = sorted(crit, key=lambda k: (0, int(k)) if str(k).isdigit() else (1, str(k)))
            q = dict(q, criteria=[crit[k] for k in ordered])
        out[key] = q
    return out


class DecisionProvider:
    """Lop truu tuong cho Decision API (noul / choice / score)."""

    def __init__(self, api_key, model="microsoft/microsoft-decision-1", url=DECISIONS_URL):
        self.api_key = api_key
        self.model = model
        self.url = url

    def ask(self, state_dict, questions_dict):
        t = time.time()
        d = _post(self.url, self.api_key, {"model": self.model, "state": state_dict, "questions": wire_questions(questions_dict)})
        return {
            "answers": _decision_answers(questions_dict, d.get("answers")),
            "cost": (d.get("usage") or {}).get("cost") or 0,
            "model": d.get("model", self.model),
            "secs": round(time.time() - t, 2),
        }


def _strip_json_fences(txt):
    s = (txt or "").strip()
    m = re.search(r"```(?:json)?\s*([\s\S]*?)```", s, re.I)
    if m:
        s = m.group(1).strip()
    elif "```" in s:
        # Truong hop block ```json bi cat cut nen khong co dau ``` dong
        s = re.sub(r"^[\s\S]*?```(?:json)?\s*", "", s, count=1, flags=re.I).strip()
    idx = s.find("{")
    if idx > 0:
        s = s[idx:]
    return s


def _balance_brackets(snippet):
    """Tinh chuoi ngoac dong con thieu ben ngoai chuoi string."""
    stack, in_str, esc = [], False, False
    for ch in snippet:
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch in "{[":
            stack.append("}" if ch == "{" else "]")
        elif ch in "}]" and stack and stack[-1] == ch:
            stack.pop()
    return stack, in_str


def _parse_or_repair_json(raw_text):
    """Parse JSON voi kha nang tu sua loi trailing comma, thieu dau phay va cat cut do max_tokens."""
    cleaned = _strip_json_fences(raw_text)
    if not cleaned:
        return {}
    # 1. Thu parse truc tiep va xoa trailing comma
    candidates = [
        cleaned,
        re.sub(r",\s*([}\]])", r"\1", cleaned),
    ]
    # Thu sua loi thieu dau phay giua hai dong JSON ("val"\n"next_key": hoac }\n"next_key":)
    comma_fixed = re.sub(r'([}\]"0-9]|true|false|null)[ \t]*\r?\n[ \t]*(")', r"\1,\n\2", candidates[1])
    candidates.append(comma_fixed)

    for cand in candidates:
        try:
            return json.loads(cand)
        except json.JSONDecodeError:
            pass

    # 2. Neu bi cat cut giua chung: thu cat lui ve cac moc '}', ']', ',' hoac dong ngoac con thieu
    base = candidates[-1]
    cut_points = [len(base)]
    in_str, esc = False, False
    for i, ch in enumerate(base):
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch in "}]":
            cut_points.append(i + 1)
        elif ch == ",":
            cut_points.append(i)

    # Thu tu vi tri xa nhat lui dan ve phia truoc
    for pos in reversed(cut_points):
        sub = base[:pos].rstrip(" \t\r\n,:")
        if not sub:
            continue
        stack, still_str = _balance_brackets(sub)
        if still_str:
            sub += '"'
        sub = re.sub(r",\s*([}\]])", r"\1", sub)
        trial = sub + "".join(reversed(stack))
        try:
            obj = json.loads(trial)
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            continue
    raise json.JSONDecodeError("Không thể phục hồi JSON bị lỗi cú pháp hoặc cắt cụt", cleaned, len(cleaned))


def _extract_spec(api_key, model):
    """The Logic call as a dict: ``endpoints.logic_endpoint`` gives one, or an OpenRouter model id."""
    if isinstance(model, dict):
        spec = dict(model)
        spec.setdefault("provider", "openrouter")
        return spec
    return {"provider": "openrouter", "model": model or "", "key": api_key or ""}


def has_extract_auth(api_key, extract_model):
    if not isinstance(extract_model, dict):
        return bool(api_key)
    prov = (extract_model.get("provider") or "openrouter").strip().lower()
    if prov == "openrouter":
        return bool(extract_model.get("key") or api_key)
    if prov == "agy_byom":
        return bool((extract_model.get("model") or "").strip())
    if prov in ("google", "vertex", "venice"):
        return bool((extract_model.get("key") or "").strip())
    if prov == "custom":
        return bool((extract_model.get("base_url") or "").strip())
    return False


DEFAULT_LOGIC_MODEL = endpoints.DEFAULT_LOGIC_MODEL


def _is_structured_output_error(err: BaseException) -> bool:
    low = str(err).lower()
    return (
        "structured_output_failed" in low
        or "json_validate_failed" in low
        or "did not return valid json" in low
    )


def _is_context_limit_error(err: BaseException) -> bool:
    low = str(err).lower()
    return (
        "max_tokens outside configured context" in low
        or "exceed_context_size_error" in low
        or ("max_tokens" in low and "context" in low)
    )


def extract_json(api_key, model, system_prompt, user_text, max_tokens=500, reasoning=None):
    """Tang 3 — Small JSON LLM goi co dieu kien (explicit_time, new_place, mem_worthy, bootstrap)."""
    spec = _extract_spec(api_key, model)
    prov = (spec.get("provider") or "openrouter").strip().lower()
    sys_msg = system_prompt + "\nChỉ trả về JSON minified hợp lệ trên 1 dòng (không markdown, không thụt dòng, không giải thích)."

    eff_reasoning = str((reasoning if reasoning is not None else spec.get("reasoning")) or "off").strip().lower()
    if eff_reasoning not in ("off", "auto", "minimal", "low", "medium", "high", "xhigh", "max"):
        eff_reasoning = "off"
    # Total-token ceilings per reasoning level. Measured on DeepSeek V4.1 Flash with real Stage 1 payloads:
    # effort barely bounds the reasoning length (low used up to 6.000, medium up to 6.400 tokens) and
    # OpenRouter's reasoning.max_tokens is not honoured, so the ceiling must cover the natural length.
    floors = {"off": 0, "auto": 6000, "minimal": 4000, "low": 6000, "medium": 8000, "high": 12000, "xhigh": 16000, "max": 16000}
    eff_max_tokens = max(int(max_tokens or 500), floors.get(eff_reasoning, 2400))

    if prov == "openrouter":
        or_key = spec.get("key") or api_key
        if not or_key:
            raise RuntimeError("Thiếu OPENROUTER_API_KEY để gọi Extractor")
        raw_model = spec.get("model")
        use_model = raw_model if (raw_model and raw_model != "cloudflare/clairic") else DEFAULT_LOGIC_MODEL
        if eff_reasoning == "off":
            or_reason = {"enabled": False}
        elif eff_reasoning == "auto":
            or_reason = {"enabled": True}
        else:
            or_reason = {"enabled": True, "effort": ("xhigh" if eff_reasoning == "max" else eff_reasoning)}
        body = {
            "model": use_model,
            "messages": [{"role": "system", "content": sys_msg}, {"role": "user", "content": user_text}],
            "temperature": 0.1,
            "max_tokens": eff_max_tokens,
            "reasoning": or_reason,
            "usage": {"include": True},
        }
        if "deepseek" in use_model.lower():
            # DeepSeek's JSON mode: guarantees parseable output (thinking mode ignores temperature anyway).
            body["response_format"] = {"type": "json_object"}
        route = or_routing.provider_prefs(
            use_model, or_key, purpose=spend.current_purpose(), reasoning=eff_reasoning != "off",
            json_mode="response_format" in body, max_tokens=eff_max_tokens,
        )
        if route:
            body["provider"] = route
        try:
            res = _post(OPENROUTER_CHAT_URL, or_key, body, timeout=90)
        except RuntimeError as err:
            # A routing preference must never cost a turn: if OpenRouter refuses it, ask without it.
            if not route or not str(err).startswith(("HTTP 400", "HTTP 404")):
                raise
            body.pop("provider", None)
            res = _post(OPENROUTER_CHAT_URL, or_key, body, timeout=90)
        cost = float((res.get("usage") or {}).get("cost") or 0)
        choice0 = (res.get("choices") or [{}])[0]
        retry = None
        if not ((choice0.get("message") or {}).get("content") or "").strip() and choice0.get("finish_reason") == "length":
            if eff_reasoning == "off":
                raise RuntimeError(f"Logic hết {eff_max_tokens} token trước khi trả JSON")
            # Reasoning ran past the ceiling and no JSON came out. Ask once more without reasoning
            # (2-3 s) so the turn still gets a Logic answer instead of the regex fallback.
            retry = {"reason": "reasoning_truncated", "first_reasoning": eff_reasoning, "first_max_tokens": eff_max_tokens}
            body = dict(body, reasoning={"enabled": False}, max_tokens=max(int(max_tokens or 500), 2500))
            res = _post(OPENROUTER_CHAT_URL, or_key, body, timeout=60)
            cost += float((res.get("usage") or {}).get("cost") or 0)
            choice0 = (res.get("choices") or [{}])[0]
            if not ((choice0.get("message") or {}).get("content") or "").strip():
                raise RuntimeError(
                    f"Logic hết {eff_max_tokens} token cho phần suy luận ({eff_reasoning}) và lần gọi lại không suy luận cũng rỗng"
                )
        raw = ((choice0.get("message") or {}).get("content")) or "{}"
        raw = re.sub(r"<(?:thought|think)>[\s\S]*?</(?:thought|think)>", "", raw, flags=re.I)
        parsed = _parse_or_repair_json(raw)
        if retry and isinstance(parsed, dict):
            parsed["_logic_retry"] = retry
        return parsed, cost

    if prov == "venice":
        vkey = (spec.get("key") or "").strip()
        if not vkey:
            raise RuntimeError("Thiếu VENICE_API_KEY để gọi Extractor")
        use_model = (spec.get("model") or "").strip()
        if not use_model:
            raise RuntimeError("Thiếu tên model cho Extractor")
        venice_params = {"include_venice_system_prompt": False}
        if eff_reasoning == "off":
            venice_params["disable_thinking"] = True
        body = {
            "model": use_model,
            "messages": [{"role": "system", "content": sys_msg}, {"role": "user", "content": user_text}],
            "temperature": 0.1,
            "max_tokens": eff_max_tokens,
            "venice_parameters": venice_params,
            # Same system prompt for every call of one purpose: keep them on one Venice backend so it is cached.
            "prompt_cache_key": f"rplab-{spend.current_purpose() or 'json'}",
        }
        if eff_reasoning not in ("off", "auto"):
            body["reasoning_effort"] = eff_reasoning
        res = _post_headers(
            "https://api.venice.ai/api/v1/chat/completions",
            {"Authorization": f"Bearer {vkey}", "User-Agent": "RP-Lab/4"},
            body,
            timeout=90,
        )
        raw = (((res.get("choices") or [{}])[0].get("message") or {}).get("content")) or "{}"
        raw = re.sub(r"<(?:thought|think)>[\s\S]*?</(?:thought|think)>", "", raw, flags=re.I)
        parsed = _parse_or_repair_json(raw)
        return parsed, 0.0

    if prov == "custom":
        base = endpoints.custom_base_url(spec.get("base_url"))
        if not base:
            raise RuntimeError("Thiếu Base URL cho Extractor (OpenAI-compatible)")
        use_model = (spec.get("model") or "").strip()
        if not use_model:
            raise RuntimeError("Thiếu tên model cho Extractor")
        ckey = (spec.get("key") or "").strip()  # chosen by endpoints.logic_endpoint
        headers = {"Authorization": f"Bearer {ckey}"} if ckey else {}
        url = base + "/chat/completions"
        body = {
            "model": use_model,
            "messages": [{"role": "system", "content": sys_msg}, {"role": "user", "content": user_text}],
            "temperature": 0.1,
            "max_tokens": eff_max_tokens,
            "stream": True,
            "stream_options": {"include_usage": True},
            # JSON mode (llama.cpp, vLLM, SGLang, DeepSeek): a parseable answer from smaller models too.
            "response_format": {"type": "json_object"},
            **llm.custom_reasoning_fields(eff_reasoning),
        }

        def ask(b):
            try:
                return _custom_chat(url, headers, b)
            except RuntimeError as err:
                if "response_format" in b and _is_structured_output_error(err):
                    no_rf = {k: v for k, v in b.items() if k != "response_format"}
                    return ask(no_rf)
                if str(err).startswith("HTTP 400") and _is_context_limit_error(err):
                    cur_max = int(b.get("max_tokens") or 4096)
                    if cur_max > 2048:
                        smaller = {
                            **b,
                            **llm.custom_reasoning_fields("off"),
                            "max_tokens": min(cur_max, 3072) if cur_max > 3072 else 2048,
                        }
                        smaller.pop("reasoning_effort", None)
                        return ask(smaller)
                    raise
                if not str(err).startswith("HTTP 400") or b == llm.without_optional_fields(b):
                    raise
                return _custom_chat(url, headers, llm.without_optional_fields(b))

        res = ask(body)
        choice0 = (res.get("choices") or [{}])[0]
        retry = None
        if not ((choice0.get("message") or {}).get("content") or "").strip() and choice0.get("finish_reason") == "length":
            if eff_reasoning == "off":
                raise RuntimeError(f"Logic hết {eff_max_tokens} token trước khi trả JSON")
            # Thinking used up the ceiling before any JSON: ask once more without it, as for OpenRouter.
            retry = {"reason": "reasoning_truncated", "first_reasoning": eff_reasoning, "first_max_tokens": eff_max_tokens}
            body = {**body, **llm.custom_reasoning_fields("off"), "max_tokens": max(int(max_tokens or 500), 2500)}
            body.pop("reasoning_effort", None)
            choice0 = (ask(body).get("choices") or [{}])[0]
        raw = ((choice0.get("message") or {}).get("content")) or "{}"
        raw = re.sub(r"<(?:thought|think)>[\s\S]*?</(?:thought|think)>", "", raw, flags=re.I)
        parsed = _parse_or_repair_json(raw)
        if retry and isinstance(parsed, dict):
            parsed["_logic_retry"] = retry
        return parsed, 0.0

    if prov in ("agy_byom", "google", "vertex"):
        use_model = (spec.get("model") or "").strip()
        if use_model.startswith("models/"):
            use_model = use_model.split("/", 1)[1]
        if not use_model:
            use_model = "gpt-6-luna" if prov == "agy_byom" else "gemini-2.5-flash"
        q_model = urllib.parse.quote(use_model, safe="/:")
        gem_max_tok = max(eff_max_tokens, 2400 if eff_reasoning != "off" else 1500) if prov == "agy_byom" else eff_max_tokens
        gen_cfg = {"temperature": 0.1, "maxOutputTokens": gem_max_tok}
        if prov == "agy_byom":
            if eff_reasoning in ("low", "medium", "high", "xhigh", "max"):
                gen_cfg["thinkingConfig"] = {"thinkingLevel": eff_reasoning, "includeThoughts": True}
        elif prov in ("google", "vertex"):
            is_25 = "gemini-2.5" in use_model.lower()
            if eff_reasoning == "off":
                if is_25:
                    gen_cfg["thinkingConfig"] = {"thinkingBudget": 0}
            elif eff_reasoning == "auto":
                gen_cfg["thinkingConfig"] = {"includeThoughts": True}
            elif is_25:
                budgets = {"minimal": 512, "low": 1024, "medium": 2048, "high": 4096, "xhigh": 6144, "max": 8192}
                gen_cfg["thinkingConfig"] = {"thinkingBudget": budgets.get(eff_reasoning, 2048), "includeThoughts": True}
            else:
                gen_cfg["thinkingConfig"] = {"thinkingLevel": ("high" if eff_reasoning == "max" else eff_reasoning), "includeThoughts": True}
        body = {
            "systemInstruction": {"parts": [{"text": sys_msg}]},
            "contents": [{"role": "user", "parts": [{"text": user_text}]}],
            "generationConfig": gen_cfg,
        }
        if prov == "agy_byom":
            byom_base = (spec.get("agy_byom_url") or "http://127.0.0.1:24180").strip().rstrip("/")
            url = f"{byom_base}/v1beta/models/{q_model}:generateContent"
            gkey = "byom"
        elif prov == "vertex":
            gkey = (spec.get("key") or "").strip()
            if not gkey:
                raise RuntimeError("Thiếu VERTEX_API_KEY / GEMINI_API_KEY cho Extractor")
            url = f"https://aiplatform.googleapis.com/v1/publishers/google/models/{q_model}:generateContent"
        else:
            gkey = (spec.get("key") or "").strip()
            if not gkey:
                raise RuntimeError("Thiếu GEMINI_API_KEY cho Extractor")
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{q_model}:generateContent"
        if prov in ("google", "vertex"):
            body["safetySettings"] = [
                {"category": c, "threshold": "BLOCK_NONE"}
                for c in ("HARM_CATEGORY_HARASSMENT", "HARM_CATEGORY_HATE_SPEECH",
                          "HARM_CATEGORY_SEXUALLY_EXPLICIT", "HARM_CATEGORY_DANGEROUS_CONTENT")
            ]
        # Gemma on AI Studio thinks inline and needs ~100 s for a director-sized Logic answer.
        try:
            res = _post_headers(url, {"x-goog-api-key": gkey}, body, timeout=180)
        except RuntimeError as e:
            # Some models take thinking only as on/off (Gemma 4 on AI Studio): ask again with 'on',
            # then without thinkingConfig, as the Writer stream does.
            if not (llm.is_thinking_refusal(e) and "thinkingConfig" in gen_cfg):
                raise
            fallback = llm.thinking_fallback(gen_cfg["thinkingConfig"])
            res = None
            if fallback:
                body["generationConfig"] = {**gen_cfg, "thinkingConfig": fallback}
                try:
                    res = _post_headers(url, {"x-goog-api-key": gkey}, body, timeout=180)
                except RuntimeError as e2:
                    if not llm.is_thinking_refusal(e2):
                        raise
            if res is None:
                body["generationConfig"] = {k: v for k, v in gen_cfg.items() if k != "thinkingConfig"}
                res = _post_headers(url, {"x-goog-api-key": gkey}, body, timeout=180)
        parts = (((res.get("candidates") or [{}])[0].get("content") or {}).get("parts") or [])
        raw = "".join(p.get("text") or "" for p in parts if p.get("text") and not p.get("thought"))
        raw = re.sub(r"<(?:thought|think)>[\s\S]*?</(?:thought|think)>", "", raw, flags=re.I)
        parsed = _parse_or_repair_json(raw or "{}")
        return parsed, 0.0

    raise RuntimeError(f"Nhà cung cấp Extractor không hỗ trợ: {prov}")


def bootstrap_relationships_llm(api_key, model, pack, state, force_refresh=False):
    """Turn 0 Bootstrap (tuy chon LLM): sinh ma tran xung ho bat doi xung theo lo an toan (khong cat cut)."""
    chars = pack.get("characters") or {}
    if not chars:
        return state, 0.0
    new_state = copy.deepcopy(state)
    cur_edges = new_state.setdefault("relationships", {}).setdefault("edges", {})
    raw_world_edges = (pack.get("relationships") or {}).get("edges") or {}

    all_pairs = [(s, t) for s in cur_edges for t in (cur_edges[s] or {}) if s != "user"]
    missing_or_generic = [
        (s, t) for (s, t) in all_pairs
        if (cur_edges[s][t].get("tag") in ("", "quen biết") or not (cur_edges[s][t].get("default") or {}).get("self"))
        and t not in (raw_world_edges.get(s) or {})
        and (cur_edges[s][t] or {}).get("lock") not in ("manual", "observed")
    ]

    if force_refresh:
        llm_pairs = [
            (s, t) for (s, t) in all_pairs
            if (cur_edges[s][t] or {}).get("source") == "llm"
            and (cur_edges[s][t] or {}).get("lock") not in ("manual", "observed")
            and (s, t) not in missing_or_generic
            and (
                t not in (raw_world_edges.get(s) or {})
                or ((raw_world_edges.get(s) or {}).get(t) or {}).get("source") == "llm"
            )
        ]
        pairs_to_gen = missing_or_generic + llm_pairs
    else:
        pairs_to_gen = missing_or_generic

    if not pairs_to_gen:
        return new_state, 0.0

    cast_brief = "\n".join(
        f"- {cid} ({c['meta']['name']}, {c['meta'].get('age', '?')}t, giới tính: {c['meta'].get('gender') or 'không rõ'}): {c['core']['one_liner']} | vai trò: {e.get('role_in_world', '')} | "
        f"giọng: {c['voice'].get('dialect', '')}"
        for e in pack.get("cast") or []
        if (cid := e["char_id"]) in chars and (c := chars[cid])
    )
    sys_p = prompts.get_text("commands.bootstrap_rel_sys")

    user_g = rpformat.gender_of(pack, "user")
    user_g_lbl = "nam" if user_g == "nam" else ("nữ" if user_g == "nu" else "không rõ")
    total_cost = 0.0
    batch_size = 8
    for i in range(0, len(pairs_to_gen), batch_size):
        batch = pairs_to_gen[i:i + batch_size]
        pair_desc = ", ".join(f"{s}->{t}" for s, t in batch)
        sample_cur = {}
        evidence = {}
        for s, t in batch:
            sample_cur.setdefault(s, {})[t] = cur_edges[s][t]
            evidence[f"{s}->{t}"] = rpformat.relationship_evidence(pack, s, t)
        user_p = (
            f"Người chơi: id='user', tên='{pack['user']['name']}', giới tính='{user_g_lbl}', persona='{pack['user'].get('persona', '')}'.\n"
            f"Nhân vật:\n{cast_brief}\n\n"
            f"Các cặp cần tạo/làm giàu: {pair_desc}\n"
            f"Tham khảo hiện tại: {json.dumps(sample_cur, ensure_ascii=False, separators=(',', ':'))}\n"
            f"Lore và sự kiện công khai cho từng cặp, phải tôn trọng khi xây dựng quan hệ: "
            f"{json.dumps(evidence, ensure_ascii=False, separators=(',', ':'))}"
        )
        try:
            data, cost = extract_json(api_key, model, sys_p, user_p, max_tokens=2500)
            total_cost += cost
        except Exception:
            # Giu nguyen canh deterministic neu 1 lo gap su co
            continue

        gen_edges = data.get("edges") if isinstance(data, dict) else {}
        if not isinstance(gen_edges, dict):
            continue
        for s, t in batch:
            edge = (gen_edges.get(s) or {}).get(t) if isinstance(gen_edges.get(s), dict) else None
            raw_edge = (raw_world_edges.get(s) or {}).get(t)
            if (cur_edges[s][t] or {}).get("lock") in ("manual", "observed"):
                continue
            if t in (raw_world_edges.get(s) or {}) and (raw_edge or {}).get("source") != "llm":
                continue
            if isinstance(edge, dict) and isinstance(edge.get("default"), dict):
                old = cur_edges[s][t]
                tgt_g = rpformat.gender_of(pack, t)
                tgt_short = pack["user"]["name"] if t == "user" else (chars.get(t, {}).get("meta", {}).get("name") or t).split()[-1]
                raw_ov = edge.get("overrides") if isinstance(edge.get("overrides"), dict) else old.get("overrides", {})
                norm_ov = {}
                for ok, ov_pair in (raw_ov or {}).items():
                    if isinstance(ov_pair, dict):
                        norm_ov[ok] = {
                            **ov_pair,
                            "call": rpformat.adapt_call(ov_pair.get("call") or old["default"].get("call", "bạn"), tgt_g, tgt_short),
                        }
                cur_edges[s][t] = {
                    "tag": edge.get("tag") or old.get("tag", "quen biết"),
                    "level": max(0, min(100, int(edge.get("level") if edge.get("level") is not None else old.get("level", 50)))),
                    "source": "llm",
                    "lock": None,
                    "default": {
                        "self": edge["default"].get("self") or old["default"].get("self", "tui"),
                        "call": rpformat.adapt_call(edge["default"].get("call") or old["default"].get("call", "bạn"), tgt_g, tgt_short),
                        "ref_3rd": edge["default"].get("ref_3rd") or old["default"].get("ref_3rd", tgt_short),
                    },
                    "overrides": norm_ov,
                }
    return new_state, total_cost



def decision_models(options, env_fn=None):
    """``(Decision model, Logic call)`` for these options; keys come from the vault (endpoints)."""
    director = (options.get("director_model") or "").strip() or "microsoft/microsoft-decision-1"
    return director, endpoints.logic_endpoint(options, env_fn)
