"""LLM streaming adapters (OpenAI-compatible, OpenRouter, Gemini, Vertex, agy-byom)."""

import copy
import functools
import hashlib
import json
import time
import urllib.error
import urllib.parse
import urllib.request

from rplab.providers import spend
from rplab.providers.endpoints import (  # noqa: F401  (re-exported: callers read them from llm)
    DEFAULT_AGY_BYOM_URL,
    ENV_PATHS,
    agy_byom_base_url,
    custom_base_url,
    env,
    provider_key,
)

from rplab.pipeline import request_budget as rb

VENICE_BASE_URL = "https://api.venice.ai/api/v1"
# urllib names itself "Python-urllib/3.x", and Cloudflare's browser check answers that name with
# 403 (error 1010). A self-hosted model behind a Cloudflare tunnel then failed on every call.
USER_AGENT = "RP-Lab/4"
# The provider is overloaded or briefly down: the same request a few seconds later usually works.
BUSY_CODES = (429, 500, 502, 503, 529)
SEND_ATTEMPTS = 3
MAX_RETRY_WAIT = 10
# Fields an OpenAI-compatible server may not know. Most ignore them; one that refuses the request
# (OpenAI itself does) is asked once more without them, so the turn still gets its answer.
CUSTOM_OPTIONAL_FIELDS = ("thinking", "chat_template_kwargs", "reasoning_effort", "stream_options", "response_format")
_DECISION_PINNED = [
    "openai/gpt-6-luna-decisions",
    "microsoft/microsoft-decision-1",
    "microsoft/microsoft-decision-1.1",
    "google/gemini-decision-1",
    "typesafe/jev-1.14",
    "perplexity/pplx-decider-v1.3:free",
    "antdigital/lingdt-decision-fast-1.0:free",
]


def thinking_fallback(thinking_config):
    """The thinkingConfig to retry with after a model refused this one with HTTP 400.

    Some models take thinking only as on/off (Gemma 4 on AI Studio: 'high' is on, any other level
    is refused). A refused level asks again with 'high'; a refused 'high', 'minimal' or budget sends
    no thinkingConfig at all. ``None`` means: drop the field.
    """
    level = (thinking_config or {}).get("thinkingLevel")
    if level and level not in ("high", "minimal", "none"):
        return {**thinking_config, "thinkingLevel": "high"}
    return None


def is_thinking_refusal(err) -> bool:
    text = str(err)
    return "HTTP 400" in text and "hinking" in text


def custom_reasoning_fields(reasoning):
    """Thinking switches for an OpenAI-compatible server, in each dialect in use.

    ModelArk and the DeepSeek API read ``thinking``. llama.cpp, vLLM and SGLang ignore it and read
    the chat template's ``enable_thinking`` instead; Gemma 4 on llama.cpp thinks unless told not to,
    so "off" used to cost a full reasoning pass on every call.
    """
    r = str(reasoning or "off").strip().lower()
    on = r != "off"
    fields = {"thinking": {"type": "enabled" if on else "disabled"}, "chat_template_kwargs": {"enable_thinking": on}}
    if on and r != "auto":
        fields["reasoning_effort"] = r
    return fields


def without_optional_fields(body):
    return {k: v for k, v in body.items() if k not in CUSTOM_OPTIONAL_FIELDS}


def is_gemini_provider(provider):
    return (provider or "") in ("google", "vertex", "agy_byom")


class _InlineThoughtSplitter:
    """Split leading <thought>...</thought> blocks streamed inside plain text parts."""

    OPEN_TAG = "<thought>"
    CLOSE_TAG = "</thought>"

    def __init__(self):
        self.state = "init"  # init -> in_thought -> prose (or init -> prose)
        self.buf = ""

    def feed(self, chunk):
        if not chunk:
            return []
        if self.state == "prose":
            return [("content", chunk)]
        out = []
        self.buf += chunk
        while self.buf:
            if self.state == "init":
                stripped = self.buf.lstrip()
                if not stripped:
                    break
                low = stripped.lower()
                if low.startswith(self.OPEN_TAG):
                    pos = self.buf.lower().find(self.OPEN_TAG) + len(self.OPEN_TAG)
                    self.buf = self.buf[pos:].lstrip("\r\n")
                    self.state = "in_thought"
                    continue
                if self.OPEN_TAG.startswith(low):
                    break
                self.state = "prose"
                out.append(("content", self.buf))
                self.buf = ""
                break
            if self.state == "in_thought":
                idx = self.buf.lower().find(self.CLOSE_TAG)
                if idx >= 0:
                    if idx > 0:
                        out.append(("reasoning", self.buf[:idx]))
                    after = self.buf[idx + len(self.CLOSE_TAG):].lstrip("\r\n")
                    self.buf = ""
                    self.state = "prose"
                    if after:
                        out.append(("content", after))
                    break
                last_lt = self.buf.rfind("<")
                if last_lt >= 0 and self.CLOSE_TAG.startswith(self.buf[last_lt:].lower()):
                    safe = self.buf[:last_lt]
                    if safe:
                        out.append(("reasoning", safe))
                    self.buf = self.buf[last_lt:]
                else:
                    out.append(("reasoning", self.buf))
                    self.buf = ""
                break
        return out

    def flush(self):
        if not self.buf:
            return []
        ev_type = "reasoning" if self.state == "in_thought" else "content"
        text = self.buf
        self.buf = ""
        return [(ev_type, text)]



def sse_lines(resp):
    buf = b""
    for chunk in iter(lambda: resp.read1(65536) if hasattr(resp, "read1") else resp.read(4096), b""):
        buf += chunk
        while b"\n" in buf:
            line, buf = buf.split(b"\n", 1)
            line = line.strip()
            if line.startswith(b"data:"):
                yield line[5:].strip().decode("utf-8", errors="replace")


def _served_models(url, headers) -> list[str]:
    """The model ids an OpenAI-compatible server lists next to ``url`` (``.../chat/completions``)."""
    base = url.rsplit("/chat/completions", 1)[0]
    try:
        req = urllib.request.Request(base + "/models", headers={"User-Agent": USER_AGENT, **headers})
        with urllib.request.urlopen(req, timeout=10) as r:
            return sorted(m["id"] for m in (json.loads(r.read()).get("data") or []) if m.get("id"))
    except Exception:
        return []


def http_error_text(code, text, url, body=None, headers=None) -> str:
    """What went wrong, in words the player can act on, then the raw answer.

    A self-hosted server behind Cloudflare answers 530 / error 1033 while its tunnel is down, and an
    unknown model id after the model on the server was swapped (the settings keep the old id).
    """
    raw = f"HTTP {code}: {text[:2000]}  [URL gọi: {url}]"
    low = text.lower()
    if code == 530 and "1033" in low:
        return f"Server tự host đang không truy cập được: Cloudflare Tunnel của nó đang tắt (lỗi 1033). {raw}"
    own_server = "openrouter.ai" not in url  # OpenRouter's own 400/404s feed its routing retry as they are
    if own_server and code in (400, 404) and ("unknown model" in low or "model_not_found" in low or "model not found" in low):
        served = _served_models(url, headers or {})
        asked = (body or {}).get("model")
        now = f" Server đang chạy: {', '.join(served)}." if served else ""
        return f"Server không có model '{asked}'.{now} Chọn lại model trong cài đặt. {raw}"
    return raw


class StreamError(RuntimeError):
    """The provider answered 200 and then reported an error inside the stream."""

    def __init__(self, error):
        super().__init__(json.dumps(error, ensure_ascii=False)[:1500])
        code = error.get("code") if isinstance(error, dict) else None
        self.code = int(code) if str(code).isdigit() else None


def retry_wait(err, attempt):
    """Seconds to wait before sending the same model request again, or None when it must not be sent again.

    The one rule for every model call: the provider was busy or never got the request, so asking again
    is likely to work and cannot run an answer twice. Callers stop asking once any text has arrived.
    """
    if attempt >= SEND_ATTEMPTS - 1:
        return None
    if isinstance(err, (urllib.error.HTTPError, StreamError)):
        if err.code not in BUSY_CODES or rb.current() is not None:  # a budgeted run counts every request
            return None
        headers = getattr(err, "headers", None)
        asked = str((headers.get("Retry-After") if headers else None) or "")
        return min(max(2 * (attempt + 1), int(asked) if asked.isdigit() else 0), MAX_RETRY_WAIT)
    return 1 + attempt if connect_failed(err) else None


def open_stream(url, body, headers):
    rb.before_send()
    req = urllib.request.Request(
        url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json", "User-Agent": USER_AGENT, **headers}
    )
    for attempt in range(SEND_ATTEMPTS):
        try:
            return urllib.request.urlopen(req, timeout=300)
        except urllib.error.URLError as e:
            wait = retry_wait(e, attempt)
            if wait is None:
                if isinstance(e, urllib.error.HTTPError):
                    raise RuntimeError(http_error_text(e.code, e.read().decode(errors="replace"), url, body, headers))
                raise
            time.sleep(wait)


def _ask_again_while_busy(stream_once):
    """A provider stream that starts over when the provider gives up before its first word.

    OpenRouter opens the stream (200) before it has a backend, so a busy model arrives as an error
    inside the stream rather than as HTTP 429/503, which ``open_stream`` already retries.
    """

    @functools.wraps(stream_once)
    def stream(*args, **kwargs):
        for attempt in range(SEND_ATTEMPTS):
            spoke = False
            try:
                for ev in stream_once(*args, **kwargs):
                    spoke = spoke or ev["type"] in ("content", "reasoning")
                    yield ev
                return
            except StreamError as e:
                wait = None if spoke else retry_wait(e, attempt)
                if wait is None:
                    raise
                time.sleep(wait)

    return stream


def connect_failed(err) -> bool:
    """True for an error raised while connecting or sending, never for one while reading the answer.

    urllib wraps only connect/send failures in URLError (a TLS handshake reset or timeout on the way
    to a Cloudflare tunnel happens a few times an hour). The server never got the request, so asking
    again cannot run it twice. HTTPError subclasses URLError but is an answer, so it is excluded.
    """
    return isinstance(err, urllib.error.URLError) and not isinstance(err, urllib.error.HTTPError)


def effective_writer_options(o):
    """Dam bao tran max_tokens du rong cho thinking_content + content khi bat suy luan."""
    min_tok = 2000 if o.get("reasoning", "off") == "off" else 4096
    return {**o, "max_tokens": max(int(o.get("max_tokens", min_tok)), min_tok)}


def build_openai_body(msgs, o):
    """Dung JSON request body chuan cho OpenRouter va OpenAI-compatible (ModelArk / DeepSeek API)."""
    r = o.get("reasoning", "off")
    body = {
        "model": o.get("model"),
        "messages": msgs,
        "stream": True,
        "temperature": float(o.get("temperature", 1.0)),
        "top_p": float(o.get("top_p", 0.95)),
        "max_tokens": int(o.get("max_tokens", 1500)),
    }
    if o.get("provider") == "openrouter":
        body["usage"] = {"include": True}
        if r == "off":
            body["reasoning"] = {"enabled": False}
        elif r == "auto":
            body["reasoning"] = {"enabled": True}
        else:
            or_effort = "xhigh" if r == "max" else r
            body["reasoning"] = {"enabled": True, "effort": or_effort}
        order = [x.strip() for x in (o.get("or_providers") or "").split(",") if x.strip()]
        quants = [x.strip() for x in (o.get("or_quant") or "").split(",") if x.strip()]
        if order or quants or not o.get("or_fallbacks", True):
            body["provider"] = {
                **({"order": order} if order else {}),
                **({"quantizations": quants} if quants else {}),
                "allow_fallbacks": bool(o.get("or_fallbacks", True)),
            }
    elif o.get("provider") == "venice":
        body["stream_options"] = {"include_usage": True}
        # Venice caches prompt prefixes per backend and, without a key, picks the backend from the
        # first user message. Ours is the conversation, which grows every turn, so each call landed
        # on a fresh backend and only ~6% of prompt tokens were ever cached. One key per session
        # keeps a session's calls together, so the static world block and the shared history are
        # read from cache ($0.05 instead of $0.12 per million for Gemma 4 31B).
        sid = spend.current_session()
        if sid:
            body["prompt_cache_key"] = "rplab-" + hashlib.sha256(str(sid).encode("utf-8")).hexdigest()[:16]
        venice_params = {"include_venice_system_prompt": bool(o.get("include_venice_system_prompt", False))}
        if r == "off":
            venice_params["disable_thinking"] = True
        elif r != "auto":
            body["reasoning_effort"] = r
        body["venice_parameters"] = venice_params
    else:
        # Any other OpenAI-compatible server (llama.cpp, vLLM, ModelArk, DeepSeek API...).
        body["stream_options"] = {"include_usage": True}
        body.update(custom_reasoning_fields(r))
    if o.get("json_mode"):
        body["response_format"] = {"type": "json_object"}
    return body



@_ask_again_while_busy
def stream_openai(msgs, o, env_fn=None, open_stream_fn=None):
    _env = env_fn or env
    _open_stream = open_stream_fn or open_stream
    prov = o["provider"]
    key = provider_key(prov if prov in ("openrouter", "venice") else "custom", _env)
    if prov == "openrouter":
        url = "https://openrouter.ai/api/v1/chat/completions"
        if not key:
            raise RuntimeError("Thiếu OPENROUTER_API_KEY trong .env")
    elif prov == "venice":
        url = VENICE_BASE_URL + "/chat/completions"
        if not key:
            raise RuntimeError("Thiếu VENICE_API_KEY trong Vault hoặc .env")
    else:
        base = custom_base_url(o.get("base_url"))
        if not base:
            raise RuntimeError("Chưa nhập Base URL")
        url = base + "/chat/completions"
    body = build_openai_body(msgs, o)
    yield {"type": "request", "url": url, "body": body}
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    if prov == "openrouter":
        headers["X-Title"] = "RP Lab"
    elif prov == "venice":
        headers["User-Agent"] = "RP-Lab/4"
    try:
        resp = _open_stream(url, body, headers)
    except RuntimeError as err:
        if prov in ("openrouter", "venice") or not str(err).startswith("HTTP 400"):
            raise
        body = without_optional_fields(body)
        resp = _open_stream(url, body, headers)
    usage, provider_name, gen_id = {}, (None if prov == "openrouter" else prov), None
    try:
        for data in sse_lines(resp):
            if data == "[DONE]":
                break
            try:
                j = json.loads(data)
            except json.JSONDecodeError:
                continue
            if j.get("error"):
                raise StreamError(j["error"])
            provider_name = j.get("provider") or provider_name
            gen_id = j.get("id") or gen_id
            for ch in j.get("choices") or []:
                dl = ch.get("delta") or {}
                rs = dl.get("reasoning") or dl.get("reasoning_content")
                if rs:
                    yield {"type": "reasoning", "text": rs}
                if dl.get("content"):
                    yield {"type": "content", "text": dl["content"]}
                if ch.get("finish_reason") == "length":
                    yield {"type": "notice", "text": "Bị cắt vì chạm Max tokens (token suy nghĩ cũng tính vào đây) — tăng Max tokens rồi tạo lại."}
                elif ch.get("finish_reason") == "content_filter":
                    yield {"type": "notice", "text": "Bị chặn: content_filter"}
            if j.get("usage"):
                usage = j["usage"]
    except BaseException:
        # Stopped, regenerated or failed mid-stream: the provider still bills what it generated.
        spend.record(usage, model=body.get("model"), provider=provider_name, kind="writer", ok=False, gen_id=gen_id)
        raise
    det = usage.get("completion_tokens_details") or {}
    spend.record(usage, model=body.get("model"), provider=provider_name, kind="writer", gen_id=gen_id)
    yield {"type": "usage", "provider": provider_name, "prompt_tokens": usage.get("prompt_tokens"),
           "cached_tokens": spend.cached_tokens(usage),
           "completion_tokens": usage.get("completion_tokens"), "reasoning_tokens": det.get("reasoning_tokens"),
           "cost": usage.get("cost")}



def to_gemini(msgs):
    """system dau -> systemInstruction; system giua/cuoi (depth, post-history) -> gop vao tin user cuoi."""
    sys_inst = msgs[0]["content"] if msgs and msgs[0]["role"] == "system" else ""
    rest = msgs[1:] if sys_inst else msgs
    extra = [m["content"] for m in rest if m["role"] == "system"]
    convo = [m for m in rest if m["role"] != "system"]
    contents = []
    if convo and convo[0]["role"] == "assistant":
        contents.append({"role": "user", "parts": [{"text": "(Bắt đầu.)"}]})
    for m in convo:
        role = "model" if m["role"] == "assistant" else "user"
        if contents and contents[-1]["role"] == role:
            contents[-1]["parts"].append({"text": m["content"]})
        else:
            contents.append({"role": role, "parts": [{"text": m["content"]}]})
    if extra and contents:
        contents[-1]["parts"].append({"text": "\n\n[Hướng dẫn cho người viết: " + " ".join(extra) + "]"})
    return sys_inst, contents


@_ask_again_while_busy
def stream_gemini(msgs, o, env_fn=None, open_stream_fn=None):
    _env = env_fn or env
    _open_stream = open_stream_fn or open_stream
    sys_inst, contents = to_gemini(msgs)
    prov = o.get("provider") or "google"
    model = (o.get("model") or "").strip()
    if model.startswith("models/"):
        model = model.split("/", 1)[1]
    is_byom = prov == "agy_byom"
    is_25 = "gemini-2.5" in model.lower()
    r = o.get("reasoning", "off")
    gen = {
        "temperature": float(o.get("temperature", 1.0)),
        "topP": float(o.get("top_p", 0.95)),
        "maxOutputTokens": int(o.get("max_tokens", 1500)) + (8000 if (r not in ("off", "", None)) else 0),
    }
    if is_byom:
        # agy-byom tra HTTP 400 neu thinkingConfig la 'minimal' hoac thinkingBudget=0; chi gui khi user chon muc ro rang
        if r in ("low", "medium", "high", "xhigh", "max"):
            gen["thinkingConfig"] = {"thinkingLevel": r, "includeThoughts": True}
    else:
        if r == "off":
            gen["thinkingConfig"] = {"thinkingBudget": 0} if is_25 else {"thinkingLevel": "minimal"}
        elif r != "auto":
            if is_25:
                budgets = {"minimal": 512, "low": 1024, "medium": 4096, "high": 8192, "max": 16384}
                gen["thinkingConfig"] = {"thinkingBudget": budgets.get(r, 1024), "includeThoughts": True}
            else:
                gen["thinkingConfig"] = {"thinkingLevel": ("high" if r == "max" else r), "includeThoughts": True}
        else:
            gen["thinkingConfig"] = {"includeThoughts": True}
    if o.get("json_mode"):
        gen["responseMimeType"] = "application/json"
    body = {"contents": contents, "generationConfig": gen}
    if not is_byom:
        body["safetySettings"] = [
            {"category": c, "threshold": o.get("safety", "BLOCK_ONLY_HIGH")}
            for c in ("HARM_CATEGORY_HARASSMENT", "HARM_CATEGORY_HATE_SPEECH",
                      "HARM_CATEGORY_SEXUALLY_EXPLICIT", "HARM_CATEGORY_DANGEROUS_CONTENT")
        ]
    if sys_inst:
        body["systemInstruction"] = {"parts": [{"text": sys_inst}]}
    q_model = urllib.parse.quote(model, safe="/:")
    if is_byom:
        key = "byom"
        url = f"{agy_byom_base_url(o, env_fn=_env)}/v1beta/models/{q_model}:streamGenerateContent?alt=sse"
    elif prov == "vertex":
        key = provider_key("vertex", _env)
        url = f"https://aiplatform.googleapis.com/v1/publishers/google/models/{q_model}:streamGenerateContent?alt=sse"
    else:
        key = provider_key("google", _env)
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{q_model}:streamGenerateContent?alt=sse"
    if not key:
        raise RuntimeError("Thiếu GEMINI_API_KEY / VERTEX_API_KEY trong .env")
    yield {"type": "request", "url": url, "body": body}
    try:
        resp = _open_stream(url, body, {"x-goog-api-key": key})
    except RuntimeError as e:
        if not (is_thinking_refusal(e) and "thinkingConfig" in gen):
            raise
        # The model takes thinking only as on/off: ask once more with 'on', or without it.
        retry_body = copy.deepcopy(body)
        fallback = thinking_fallback(gen["thinkingConfig"])
        if fallback:
            retry_body["generationConfig"]["thinkingConfig"] = fallback
        else:
            retry_body["generationConfig"].pop("thinkingConfig", None)
        yield {"type": "request", "url": url, "body": retry_body}
        try:
            resp = _open_stream(url, retry_body, {"x-goog-api-key": key})
        except RuntimeError as e2:
            if not (fallback and is_thinking_refusal(e2)):
                raise
            retry_body["generationConfig"].pop("thinkingConfig", None)
            yield {"type": "request", "url": url, "body": retry_body}
            resp = _open_stream(url, retry_body, {"x-goog-api-key": key})
    usage, version = {}, model
    had_content, had_thought, saw_notice = False, False, False
    splitter = _InlineThoughtSplitter()
    for data in sse_lines(resp):
        try:
            j = json.loads(data)
        except json.JSONDecodeError:
            continue
        if j.get("error"):
            raise StreamError(j["error"])
        version = j.get("modelVersion", version)
        for c in j.get("candidates") or []:
            for p in (c.get("content") or {}).get("parts", []):
                if p.get("text"):
                    if p.get("thought"):
                        had_thought = True
                        yield {"type": "reasoning", "text": p["text"]}
                    else:
                        for ev_type, ev_txt in splitter.feed(p["text"]):
                            if ev_type == "reasoning":
                                had_thought = True
                            else:
                                had_content = True
                            yield {"type": ev_type, "text": ev_txt}
            fr = c.get("finishReason")
            if fr == "MAX_TOKENS":
                saw_notice = True
                yield {"type": "notice", "text": "Bị cắt vì chạm Max tokens — tăng Max tokens rồi tạo lại."}
            elif fr and fr != "STOP":
                saw_notice = True
                flagged = [
                    f"{rt.get('category', '').replace('HARM_CATEGORY_', '')}:{rt.get('probability', '')}"
                    + ("(blocked)" if rt.get("blocked") else "")
                    for rt in (c.get("safetyRatings") or [])
                    if rt.get("blocked") or rt.get("probability") not in (None, "NEGLIGIBLE", "LOW")
                ]
                extra_fr = f" ({', '.join(flagged)})" if flagged else ""
                yield {"type": "notice", "text": f"finishReason: {fr}{extra_fr}"}
        pf = j.get("promptFeedback") or {}
        if pf.get("blockReason"):
            saw_notice = True
            msg = f" — {pf['blockReasonMessage']}" if pf.get("blockReasonMessage") else ""
            yield {"type": "notice", "text": f"Bị chặn: {pf['blockReason']}{msg}"}
        if j.get("usageMetadata"):
            usage = j["usageMetadata"]
    for ev_type, ev_txt in splitter.flush():
        if ev_type == "reasoning":
            had_thought = True
        else:
            had_content = True
        yield {"type": ev_type, "text": ev_txt}
    if not had_content and not saw_notice:
        why_empty = "chỉ có thought, chưa xuất content" if had_thought else "stream không có candidate/text nào"
        yield {"type": "notice", "text": f"Gemini kết thúc stream rỗng ({why_empty})"}
    cost = 0.0 if (is_byom and str(version).startswith("chatgpt-sub/")) else None
    spend.record({**usage, "cost": cost}, model=version, provider=prov, kind="writer")
    yield {"type": "usage", "provider": f"{prov}/{version}", "prompt_tokens": usage.get("promptTokenCount"),
           "cached_tokens": spend.cached_tokens(usage),
           "completion_tokens": usage.get("candidatesTokenCount"), "reasoning_tokens": usage.get("thoughtsTokenCount"),
           "cost": cost}



def list_models_detailed(provider, base_url="", env_fn=None):
    _env = env_fn or env
    """Return both flat model IDs and display metadata for a provider."""
    prov = (provider or "").strip().lower()
    if prov == "agy_byom":
        url = f"{agy_byom_base_url({'agy_byom_url': base_url}, env_fn=_env)}/v1beta/models"
        with urllib.request.urlopen(url, timeout=10) as r:
            raw_models = json.loads(r.read()).get("models") or []
        items = []
        for m in raw_models:
            name = m.get("name") or ""
            mid = name.split("/", 1)[1] if name.startswith("models/") else name
            if not mid:
                continue
            label = m.get("displayName") or mid
            desc = m.get("description") or ""
            is_sub = ("chatgpt subscription" in label.lower()) or ("chatgpt-sub" in desc.lower())
            items.append((0 if is_sub else 1, mid.lower(), {"id": mid, "label": label, "description": desc}))
        items.sort(key=lambda x: (x[0], x[1]))
        return {"models": [x[2]["id"] for x in items], "items": [x[2] for x in items]}
    if prov == "openrouter_decisions":
        pin_idx = {mid: i for i, mid in enumerate(_DECISION_PINNED)}
        try:
            with urllib.request.urlopen("https://openrouter.ai/api/v1/models?output_modalities=decisions", timeout=20) as r:
                raw_models = json.loads(r.read()).get("data") or []
            items = []
            for m in raw_models:
                mid = m.get("id") or ""
                if not mid:
                    continue
                items.append((pin_idx.get(mid, 999), mid.lower(), {"id": mid, "label": m.get("name") or mid, "description": ""}))
            items.sort(key=lambda x: (x[0], x[1]))
            return {"models": [x[2]["id"] for x in items], "items": [x[2] for x in items]}
        except Exception:
            fallback = list(_DECISION_PINNED)
            return {"models": fallback, "items": [{"id": m, "label": m, "description": ""} for m in fallback]}
    if prov == "venice":
        headers = {"User-Agent": "RP-Lab/4"}
        if vkey := provider_key("venice", _env):
            headers["Authorization"] = f"Bearer {vkey}"
        req = urllib.request.Request(f"{VENICE_BASE_URL}/models", headers=headers)
        with urllib.request.urlopen(req, timeout=30) as r:
            raw_models = json.loads(r.read()).get("data") or []
        items = sorted(
            [
                {
                    "id": m["id"],
                    "label": (m.get("model_spec") or {}).get("name") or m["id"],
                    "description": "",
                }
                for m in raw_models
                if m.get("id") and m.get("type") in (None, "", "text")
            ],
            key=lambda x: x["id"],
        )
        return {"models": [x["id"] for x in items], "items": items}
    if prov == "openrouter":
        with urllib.request.urlopen("https://openrouter.ai/api/v1/models", timeout=30) as r:
            raw_models = json.loads(r.read()).get("data") or []
        items = sorted(
            [{"id": m["id"], "label": m.get("name") or m["id"], "description": ""} for m in raw_models if m.get("id")],
            key=lambda x: x["id"],
        )
        return {"models": [x["id"] for x in items], "items": items}
    if prov == "custom":
        base = custom_base_url(base_url)
        if not base:
            raise RuntimeError("Chưa nhập Base URL")
        headers = {"User-Agent": USER_AGENT}
        if ckey := provider_key("custom", _env):
            headers["Authorization"] = f"Bearer {ckey}"
        try:
            with urllib.request.urlopen(urllib.request.Request(base + "/models", headers=headers), timeout=20) as r:
                raw_models = json.loads(r.read()).get("data") or []
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                raise RuntimeError(f"Server từ chối key (HTTP {e.code}). Lưu API key ở ô OpenAI-compatible trong mục Vault.") from e
            raise
        items = sorted(
            [{"id": m["id"], "label": m["id"], "description": ""} for m in raw_models if m.get("id")],
            key=lambda x: x["id"],
        )
        return {"models": [x["id"] for x in items], "items": items}
    if prov in ("google", "vertex"):
        key = provider_key(prov, _env)
        req = urllib.request.Request("https://generativelanguage.googleapis.com/v1beta/models?pageSize=500",
                                     headers={"x-goog-api-key": key})
        with urllib.request.urlopen(req, timeout=30) as r:
            raw_models = json.loads(r.read()).get("models", [])
        items = sorted(
            [
                {"id": m["name"].split("/", 1)[1], "label": m.get("displayName") or m["name"].split("/", 1)[1], "description": ""}
                for m in raw_models
                if "generateContent" in m.get("supportedGenerationMethods", [])
            ],
            key=lambda x: x["id"],
        )
        return {"models": [x["id"] for x in items], "items": items}
    return {"models": [], "items": []}


def list_models(provider, base_url=""):
    return list_models_detailed(provider, base_url=base_url)["models"]
