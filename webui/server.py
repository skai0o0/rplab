"""RP Lab — web UI nho de test raw API (OpenRouter / agy-byom / OpenAI-compatible / Google AI Studio / Vertex AI express).

  python rp/webui/server.py            -> http://127.0.0.1:7861
  python rp/webui/server.py --port 8000

Chi chay o 127.0.0.1. Key doc tu .env cua project (OPENROUTER_API_KEY, GEMINI_API_KEY, VERTEX_API_KEY, AGY_BYOM_URL);
key khong bao gio gui ve trinh duyet. Rieng "OpenAI-compatible tuy chinh" nhan base URL + key tu giao dien.
Ghep prompt tu character card giong SillyTavern (giong rp_chat.py): system_prompt + mo ta + tinh cach + boi canh
+ lorebook (constant + theo tu khoa) + vi du hoi thoai; first_mes + lich su; depth_prompt; post_history.
"""
import argparse, base64, copy, json, os, struct, sys, threading, time, urllib.error, urllib.parse, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lore  # noqa: E402
import judge  # noqa: E402
import group  # noqa: E402
import commands  # noqa: E402
import prompts  # noqa: E402
import rpformat  # noqa: E402
import translator  # noqa: E402
import db  # noqa: E402
import simulation  # noqa: E402
import turn_pipeline  # noqa: E402
import turn_writer  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
ENV_PATHS = [os.path.join(HERE, "..", "..", ".env"), os.path.join(HERE, "..", ".env"), os.path.join(HERE, ".env")]
DEFAULT_AGY_BYOM_URL = "http://127.0.0.1:24180"
SUMMARY_LOCK = threading.Lock()
SUMMARY_JOBS = {}  # session_key -> {running, done, end, header, body_text, arc_text, cost, error}
ERROR_LOG_LOCK = threading.Lock()


def _forget_trace_suffix(trace_sid, cutoff):
    """Caller holds prompts._TRACE_LOCK while storage and memory are synchronized."""
    for key in list(prompts._TRACE_MEM):
        if key[0] == trace_sid and key[1] >= cutoff:
            prompts._TRACE_MEM.pop(key, None)
    prompts._LAST_PREFIX.pop(trace_sid, None)


def agy_byom_base_url(o=None):
    """Resolve the local agy-byom gateway root URL cleanly."""
    raw = (o or {}).get("agy_byom_url") or env("AGY_BYOM_URL") or DEFAULT_AGY_BYOM_URL
    base = str(raw).strip().rstrip("/")
    low = base.lower()
    for suffix in ("/v1beta/models", "/v1beta", "/models"):
        if low.endswith(suffix):
            base = base[: -len(suffix)].rstrip("/")
            break
    return base or DEFAULT_AGY_BYOM_URL


def is_gemini_provider(provider):
    return (provider or "") in ("google", "vertex", "agy_byom")


def stream_fn_for(provider):
    return stream_gemini if is_gemini_provider(provider) else stream_openai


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


def _log_turn_error(session_id, endpoint, options, error_text, extra=None):
    """Append failed-turn diagnostics to data/errors.log (JSONL) without secrets."""
    o = options or {}
    rec = {
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "session_id": session_id or "",
        "endpoint": endpoint,
        "provider": o.get("provider") or "",
        "model": o.get("model") or "",
        "safety": o.get("safety") or "",
        "reasoning": o.get("reasoning") or "",
        "error": str(error_text),
    }
    if extra:
        rec["extra"] = extra
    line = json.dumps(rec, ensure_ascii=False)
    print(f"[rp-lab:error] {line}", file=sys.stderr, flush=True)
    try:
        os.makedirs(db.DATA_DIR, exist_ok=True)
        with ERROR_LOG_LOCK:
            with open(os.path.join(db.DATA_DIR, "errors.log"), "a", encoding="utf-8") as f:
                f.write(line + "\n")
    except Exception:
        pass


def env(name):
    if os.environ.get(name):
        return os.environ[name]
    for p in ENV_PATHS:
        if os.path.exists(p):
            with open(p, encoding="utf-8") as env_file:
                for line in env_file:
                    if line.strip().startswith(name + "="):
                        return line.split("=", 1)[1].strip()
    return ""


# ----------------------------------------------------------------------------- character card
def parse_card_bytes(data, filename=""):
    """JSON (CCv2/v3) hoac PNG co chunk tEXt 'ccv3'/'chara' (base64 JSON)."""
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        pos, found = 8, {}
        while pos < len(data):
            ln = struct.unpack(">I", data[pos:pos + 4])[0]
            typ = data[pos + 4:pos + 8]
            body = data[pos + 8:pos + 8 + ln]
            if typ == b"tEXt" and b"\x00" in body:
                k, v = body.split(b"\x00", 1)
                found[k.decode("latin-1").lower()] = v
            pos += 12 + ln
        raw = found.get("ccv3") or found.get("chara")
        if not raw:
            raise ValueError("PNG khong co du lieu character card (tEXt chara/ccv3)")
        card = json.loads(base64.b64decode(raw).decode("utf-8"))
    else:
        card = json.loads(data.decode("utf-8-sig"))
    d = card.get("data") or card  # CCv1 khong co "data"
    if not d.get("name"):
        raise ValueError("Card khong co ten nhan vat")
    return {"data": d}


def fill(text, char, user):
    return (text or "").replace("{{user}}", user).replace("{{char}}", char).replace("<USER>", user).replace("<BOT>", char)


def collect_books(card, lorebooks, opts):
    books = [b for b in (lorebooks or []) if b.get("enabled", True)]
    if card and opts.get("card_lore", True) and (card["data"].get("character_book") or {}).get("entries"):
        books = [lore.normalize_book(card["data"]["character_book"], name=card["data"]["name"] + " (card)")] + books
    return books


def build_messages(card, history, user, opts, lorebooks=None):
    """history: [{role: user|assistant, content}] — da gom ca first_mes (tin assistant dau tien).
    Tra ve (messages, lore_log)."""
    char = card["data"]["name"] if card else "Assistant"
    picked, log, used = lore.activate(collect_books(card, lorebooks, opts), history,
                                      scan_depth=int(opts.get("lore_scan_depth", 4)),
                                      recursive=bool(opts.get("lore_recursive", True)),
                                      budget=int(opts.get("lore_budget", 6000)),
                                      whole_words=bool(opts.get("lore_whole_words", True)))
    before = "\n\n".join(e["content"] for e in picked if e["position"] == "before")
    after = "\n\n".join(e["content"] for e in picked if e["position"] == "after")
    d = card["data"] if card else {}
    ex = (d.get("mes_example") or "").replace("<START>", "[Ví dụ hội thoại]").strip()
    sys_prompt = opts.get("system_prompt") or d.get("system_prompt") or ""
    parts = [sys_prompt, before,
             f"[Nhân vật: {char}]\n{d.get('description', '')}" if d.get("description") else "",
             f"[Tính cách]\n{d['personality']}" if d.get("personality") else "",
             f"[Bối cảnh]\n{d['scenario']}" if d.get("scenario") else "",
             f"[Người dùng: {user}]\n{opts['persona']}" if opts.get("persona") else "",
             after, ex]
    sys_text = fill("\n\n".join(p for p in parts if p), char, user)
    msgs = [{"role": "system", "content": sys_text}] if sys_text else []
    chat = [{"role": m["role"], "content": m["content"]} for m in history]
    inserts = [(e["depth"], e["role"], fill(e["content"], char, user)) for e in picked if e["position"] == "depth"]
    dp = (d.get("extensions") or {}).get("depth_prompt") or {}
    if dp.get("prompt"):
        inserts.append((int(dp.get("depth", 4)), dp.get("role", "system"), fill(dp["prompt"], char, user)))
    for depth, role, text in sorted(inserts, key=lambda x: -x[0]):  # chen sau nhat truoc de vi tri khong lech
        chat.insert(max(0, len(chat) - depth), {"role": role if role in ("system", "user", "assistant") else "system",
                                                "content": text})
    msgs += chat
    if d.get("post_history_instructions"):
        msgs.append({"role": "system", "content": fill(d["post_history_instructions"], char, user)})
    return msgs, {"entries": log, "tokens": used}


def rewrite_instruction(draft, char, user):
    """Huong dan cho luot 2 cua che do 'nhap -> soat -> viet lai'."""
    return (
        f"[BƯỚC SOÁT VÀ VIẾT LẠI — không phải một phần của câu chuyện]\n"
        f"Dưới đây là BẢN NHÁP lượt tiếp theo của {char}:\n<<<\n{draft.strip()}\n>>>\n\n"
        f"Soát bản nháp theo từng điểm:\n"
        f"1. Có phản hồi đúng và đủ vào điều {user} vừa nói hoặc vừa làm ở tin cuối không?\n"
        f"2. Có tự nhảy thời gian, đổi địa điểm, thêm nhân vật hay sự kiện mới, hoặc bịa chi tiết mà {user} chưa nhắc không?\n"
        f"3. Có mâu thuẫn với tình tiết đã xảy ra trong cuộc trò chuyện hoặc với thông tin nhân vật không?\n"
        f"4. Có lặp lại câu cửa miệng, cử chỉ hay cách mở đầu đã dùng ở 3 lượt gần nhất không?\n"
        f"5. Giọng văn, xưng hô, tính cách có đúng như mô tả nhân vật không? Có câu nào nghe như trợ lý AI không?\n"
        f"6. Có viết hộ lời, suy nghĩ hay hành động của {user} không? Độ dài và định dạng có đúng yêu cầu không?\n\n"
        f"Lưu ý: nếu hướng dẫn nhân vật có yêu cầu kiểu 'chủ động', 'đẩy cảnh', 'không đứng chờ', hãy hiểu là chủ động "
        f"trong CÁCH phản ứng (cà khịa, góp ý, cử chỉ), không phải tự mở diễn biến mới, nhắc giờ hối thúc hay rời khỏi cảnh "
        f"khi {user} chưa chuyển cảnh. Không thêm chi tiết mới nào mà bản nháp và cuộc trò chuyện chưa có.\n\n"
        f"Sau đó viết lại BẢN CUỐI hoàn chỉnh: giữ những gì bản nháp làm tốt, sửa mọi lỗi tìm thấy, "
        f"làm câu văn tự nhiên và sống động hơn nếu được. CHỈ in bản cuối, không in nhận xét, không nhắc tới bản nháp."
    )


# ----------------------------------------------------------------------------- backends (generator of events)
def sse_lines(resp):
    buf = b""
    for chunk in iter(lambda: resp.read1(65536) if hasattr(resp, "read1") else resp.read(4096), b""):
        buf += chunk
        while b"\n" in buf:
            line, buf = buf.split(b"\n", 1)
            line = line.strip()
            if line.startswith(b"data:"):
                yield line[5:].strip().decode("utf-8", errors="replace")


def open_stream(url, body, headers):
    from iso_engine import request_budget as rb
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json", **headers})
    try:
        rb.before_send()
        return urllib.request.urlopen(req, timeout=300)
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"HTTP {e.code}: {e.read().decode(errors='replace')[:2000]}  [URL gọi: {url}]")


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
    else:
        if r == "off":
            body["thinking"] = {"type": "disabled"}
        elif r == "auto":
            body["thinking"] = {"type": "enabled"}
        else:
            body["thinking"] = {"type": "enabled"}
            body["reasoning_effort"] = r
    return body


def stream_openai(msgs, o):
    prov = o["provider"]
    if prov == "openrouter":
        url, key = "https://openrouter.ai/api/v1/chat/completions", env("OPENROUTER_API_KEY")
        if not key:
            raise RuntimeError("Thiếu OPENROUTER_API_KEY trong .env")
    else:
        base = (o.get("base_url") or "").strip().rstrip("/")
        if base.lower().endswith("/chat/completions"):  # nguoi dung dan nham ca endpoint -> tranh path bi lap
            base = base[: -len("/chat/completions")].rstrip("/")
        if not base:
            raise RuntimeError("Chưa nhập Base URL")
        url, key = base + "/chat/completions", o.get("api_key") or ""
    body = build_openai_body(msgs, o)
    yield {"type": "request", "url": url, "body": body}
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    if prov == "openrouter":
        headers["X-Title"] = "RP Lab"
    resp = open_stream(url, body, headers)
    usage, provider_name = {}, None
    for data in sse_lines(resp):
        if data == "[DONE]":
            break
        try:
            j = json.loads(data)
        except json.JSONDecodeError:
            continue
        if j.get("error"):
            raise RuntimeError(json.dumps(j["error"], ensure_ascii=False)[:1500])
        provider_name = j.get("provider") or provider_name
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
    det = usage.get("completion_tokens_details") or {}
    yield {"type": "usage", "provider": provider_name, "prompt_tokens": usage.get("prompt_tokens"),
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


def stream_gemini(msgs, o):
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
        url = f"{agy_byom_base_url(o)}/v1beta/models/{q_model}:streamGenerateContent?alt=sse"
    elif prov == "vertex":
        key = env("VERTEX_API_KEY") or env("GEMINI_API_KEY")
        url = f"https://aiplatform.googleapis.com/v1/publishers/google/models/{q_model}:streamGenerateContent?alt=sse"
    else:
        key = env("GEMINI_API_KEY")
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{q_model}:streamGenerateContent?alt=sse"
    if not key:
        raise RuntimeError("Thiếu GEMINI_API_KEY / VERTEX_API_KEY trong .env")
    yield {"type": "request", "url": url, "body": body}
    try:
        resp = open_stream(url, body, {"x-goog-api-key": key})
    except RuntimeError as e:
        if is_byom and "HTTP 400" in str(e) and "thinkingConfig" in body.get("generationConfig", {}):
            retry_body = copy.deepcopy(body)
            retry_body["generationConfig"].pop("thinkingConfig", None)
            yield {"type": "request", "url": url, "body": retry_body}
            resp = open_stream(url, retry_body, {"x-goog-api-key": key})
        else:
            raise
    usage, version = {}, model
    had_content, had_thought, saw_notice = False, False, False
    splitter = _InlineThoughtSplitter()
    for data in sse_lines(resp):
        try:
            j = json.loads(data)
        except json.JSONDecodeError:
            continue
        if j.get("error"):
            raise RuntimeError(json.dumps(j["error"], ensure_ascii=False)[:1500])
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
    yield {"type": "usage", "provider": f"{prov}/{version}", "prompt_tokens": usage.get("promptTokenCount"),
           "completion_tokens": usage.get("candidatesTokenCount"), "reasoning_tokens": usage.get("thoughtsTokenCount"),
           "cost": cost}


# ----------------------------------------------------------------------------- models list
_DECISION_PINNED = [
    "openai/gpt-6-luna-decisions",
    "microsoft/microsoft-decision-1",
    "microsoft/microsoft-decision-1.1",
    "google/gemini-decision-1",
    "typesafe/jev-1.14",
    "perplexity/pplx-decider-v1.3:free",
    "antdigital/lingdt-decision-fast-1.0:free",
]


def list_models_detailed(provider, base_url=""):
    """Return both flat model IDs and display metadata for a provider."""
    prov = (provider or "").strip().lower()
    if prov == "agy_byom":
        url = f"{agy_byom_base_url({'agy_byom_url': base_url})}/v1beta/models"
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
            fallback = list(judge.JUDGE_MODELS)
            return {"models": fallback, "items": [{"id": m, "label": m, "description": ""} for m in fallback]}
    if prov == "openrouter":
        with urllib.request.urlopen("https://openrouter.ai/api/v1/models", timeout=30) as r:
            raw_models = json.loads(r.read()).get("data") or []
        items = sorted(
            [{"id": m["id"], "label": m.get("name") or m["id"], "description": ""} for m in raw_models if m.get("id")],
            key=lambda x: x["id"],
        )
        return {"models": [x["id"] for x in items], "items": items}
    if prov in ("google", "vertex"):
        key = (env("VERTEX_API_KEY") or env("GEMINI_API_KEY")) if prov == "vertex" else env("GEMINI_API_KEY")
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


def _attach_extract_env(extract_model, o=None):
    if not isinstance(extract_model, dict):
        return extract_model
    return {
        **extract_model,
        "agy_byom_url": extract_model.get("agy_byom_url") or agy_byom_base_url(o),
        "gemini_api_key": env("GEMINI_API_KEY"),
        "vertex_api_key": env("VERTEX_API_KEY") or env("GEMINI_API_KEY"),
    }


def _writer_streams():
    return {
        "openai": stream_openai,
        "gemini": stream_gemini,
        "has_gemini_key": bool(env("GEMINI_API_KEY")),
        "agy_byom_url": agy_byom_base_url(),
    }


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        sys.stderr.write("[rp-lab] " + fmt % args + "\n")

    def _json(self, obj, code=200):
        b = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def _body(self):
        return self.rfile.read(int(self.headers.get("Content-Length") or 0))

    def _spawn_async_summary(self, session_key, pack, state, history, o, gen, end_override, prev_day=None):
        with SUMMARY_LOCK:
            cur = SUMMARY_JOBS.get(session_key)
            if cur and cur.get("running"):
                return None
            job_id = f"{session_key}_{end_override}_{int(time.time())}"
            SUMMARY_JOBS[session_key] = {"running": True, "done": False, "job_id": job_id, "end": end_override}

        def _run_summary_call(msgs_in, max_tok, temp):
            init_opts, fb_opts, _ = turn_writer.resolve_initial_options(o)
            auto_fb = bool(o.get("fallback_enabled", True)) and fb_opts is not None
            run_opts = {**init_opts, "reasoning": "off", "max_tokens": max_tok, "temperature": temp}
            run_gen = gen if init_opts is o else stream_fn_for(init_opts.get("provider"))
            buf, su_ev, notices_in, err_in = "", {}, [], ""
            try:
                for ev in run_gen(msgs_in, run_opts):
                    if ev["type"] == "content":
                        buf += ev["text"]
                    elif ev["type"] == "notice":
                        notices_in.append(ev.get("text") or "")
                    elif ev["type"] == "usage":
                        su_ev = ev
            except Exception as exc:
                if not (auto_fb and init_opts is o):
                    raise
                err_in = str(exc)
            if auto_fb and init_opts is o and turn_writer.is_writer_blocked(buf, notices_in, err_in)[0]:
                fb_run = {**fb_opts, "reasoning": "off", "max_tokens": max_tok, "temperature": temp}
                buf, su_ev = "", {}
                for ev in stream_fn_for(fb_opts.get("provider"))(msgs_in, fb_run):
                    if ev["type"] == "content":
                        buf += ev["text"]
                    elif ev["type"] == "usage":
                        su_ev = ev
            return buf, su_ev

        def worker():
            try:
                end, header, smsgs = group.summary_messages(pack, state, history, end_override=end_override)
                summ, su = _run_summary_call(smsgs, 900, 0.3)
                arc_text, su2 = None, {}
                if summ.strip() and len(state.get("recent_scenes") or []) >= group.MAX_RECENT_SCENES:
                    dropped = state["recent_scenes"][0]
                    dropped_txt = dropped if isinstance(dropped, str) else dropped.get("text", "")
                    amsgs = group.arc_merge_messages(state.get("story_arc", ""), dropped_txt)
                    abuf, su2 = _run_summary_call(amsgs, 500, 0.2)
                    if abuf.strip():
                        arc_text = abuf.strip()
                cost = ((su.get("cost") or 0) + (su2.get("cost") or 0))
                with SUMMARY_LOCK:
                    SUMMARY_JOBS[session_key] = {
                        "running": False, "done": True, "job_id": job_id, "end": end,
                        "header": header, "body_text": summ.strip(), "arc_text": arc_text, "cost": cost,
                    }
            except Exception as err:
                with SUMMARY_LOCK:
                    SUMMARY_JOBS[session_key] = {"running": False, "done": True, "job_id": job_id, "error": str(err)}

        t = threading.Thread(target=worker, daemon=True)
        t.start()
        return job_id

    def _group_turn(self, req, *, emit_callback=None, regenerate=None):
        from iso_engine import request_budget as rb
        session = db.get_session(req.get("session_id")) if req.get("session_id") else None
        state = (session or {}).get("state") or {}
        if state.get("simulation_enabled") is True:
            requested_state = dict(req.get("state") or {})
            requested_state.update(simulation_enabled=True, three_request_mode=state.get("three_request_mode") is True)
            req = {**req, "state": requested_state}
        if state.get("simulation_enabled") is True and state.get("three_request_mode") is True:
            with rb.turn():
                return self._group_turn_impl(req, session, emit_callback=emit_callback, regenerate=regenerate)
        return self._group_turn_impl(req, session, emit_callback=emit_callback, regenerate=regenerate)

    def _group_turn_impl(self, req, session_snapshot=None, *, emit_callback=None, regenerate=None):
        """1 luot group chat v2 (5 Pha): Pha 1 -> EX1 -> Pha 2 -> Pha 3 -> Pha 4 -> Pha 5 + Async Summary. Stream SSE."""
        raw_pack = req["pack"]
        pack = raw_pack if raw_pack.get("format") == "world-v2" else rpformat.load_world(raw_pack)[0]
        state = group._ensure_v2_state(pack, dict(req.get("state") or {}))
        from iso_engine import request_budget as rb
        budget = rb.current()
        o = req.get("options", {})
        if budget:
            o = {**o, "gate": False, "translate_enabled": False, "fallback_enabled": False,
                 "fallback_on_intimate": False, "or_fallbacks": False}
        lorebooks = [b for b in req.get("lorebooks", []) if b.get("enabled", True)]
        next_id = group.next_turn_id(req.get("history", []))
        history = group.rp_history(req.get("history", []))
        history_before = copy.deepcopy(history)
        state_before = copy.deepcopy(state)
        user_input = (req.get("user_msg") or "").strip()
        if user_input and commands.OOC_INLINE_RE.match(user_input):
            self._group_command({**req, "command": commands.normalize_ooc_input(user_input)})
            return
        if user_input:
            history.append({"speaker": "user", "content": user_input, "turn_id": next_id})
            next_id += 1

        key = env("OPENROUTER_API_KEY")
        session_key = req.get("session_id") or pack.get("id") or "default"
        turn_source = req.get("turn_source") or ("npc_chain" if (req.get("force_speaker") and "phản ứng dây chuyền" in (req.get("force_reason") or "")) else "user")
        channel_override = req.get("channel_override") or "auto"
        dmodel, extract_model = turn_pipeline.decision_models(o)
        extract_model = _attach_extract_env(extract_model, o)

        if emit_callback is None:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()

        def emit(ev):
            if emit_callback is not None:
                emit_callback(ev)
            else:
                self.wfile.write(("data: " + json.dumps(ev, ensure_ascii=False) + "\n\n").encode())
                self.wfile.flush()

        t0, extra_cost = time.time(), 0.0
        try:
            sim = simulation.enabled(state)
            if sim:
                if not req.get("session_id") or not req.get("request_id"):
                    raise ValueError("Phiên mô phỏng cần session_id và request_id.")
                revision = state.get("simulation_revision")
                if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
                    raise ValueError("Phiên mô phỏng cần simulation_revision hợp lệ.")
                try:
                    cached = db.check_simulation_turn(session_key, req["request_id"], revision)
                except ValueError as error:
                    if regenerate:
                        raise db.DeleteRevisionConflict("Phiên đã thay đổi. Hãy tải lại trước khi tạo lại.") from error
                    raise
                if cached:
                    if regenerate and cached.get("regenerated_index") != regenerate["index"]:
                        raise ValueError("Mã yêu cầu đã được dùng cho lượt khác.")
                    emit(cached)
                    return
                stored = regenerate["session"] if regenerate else session_snapshot
                if not stored or not simulation.enabled(stored.get("state") or {}):
                    raise ValueError("Không tìm thấy phiên mô phỏng đã lưu.")
                if stored["state"].get("simulation_revision") != revision:
                    raise ValueError("Phiên đã thay đổi. Hãy tải lại trước khi gửi.")
                raw_pack = stored["pack"]
                pack = raw_pack if raw_pack.get("format") == "world-v2" else rpformat.load_world(raw_pack)[0]
                state = group._ensure_v2_state(pack, copy.deepcopy(stored["state"]))
                next_id = group.next_turn_id(stored.get("history") or [])
                history = group.rp_history(copy.deepcopy(stored.get("history") or []))
                history_before = copy.deepcopy(history)
                state_before = copy.deepcopy(state)
                if user_input:
                    history.append({"speaker": "user", "content": user_input, "turn_id": next_id})
                    next_id += 1
                if regenerate:
                    next_id = regenerate["turn_id"]
            # Dau luot: hop nhat Async Scene Summary tu bo dem cho (neu da xong duoi SUMMARY_LOCK)
            merged_job = None
            with SUMMARY_LOCK:
                job = None if sim else SUMMARY_JOBS.get(session_key)
                if job and job.get("done"):
                    merged_job = job
            if merged_job and not merged_job.get("error") and merged_job.get("body_text"):
                if int(merged_job.get("end", 0)) > int(state.get("summarized_upto", 0)):
                    state, _ = group.apply_scene_summary(
                        pack, state, merged_job["header"], merged_job["body_text"],
                        merged_job["end"], arc_text=merged_job.get("arc_text"),
                    )
                    state["summary_sync"] = {"pending": False, "last_job_id": merged_job.get("job_id")}
                    extra_cost += merged_job.get("cost") or 0
                    emit({"type": "state", "state": state, "info": {"merged_async_summary": True, "summarized_upto": merged_job["end"]}})

            prev_loc = (state.get("entities") or {}).get("user", {}).get("location_id")
            prev_day = (state.get("clock") or {}).get("day")

            emit({"type": "phase", "phase": "1", "label": "Pha 1: Đang phân tích & định tuyến..."})
            group_mode = "scene" if o.get("group_mode") == "scene" else "single"
            dec, state, routing_cost = turn_pipeline.route_turn(
                key, dmodel, extract_model, pack, state, history,
                source=turn_source, channel_override=channel_override, mode=group_mode,
                force=req.get("force_speaker"), reason=req.get("force_reason"),
                new_user_turn=bool(user_input),
                **({"simulation_events_override": regenerate["user_events"]} if regenerate and user_input else {}),
            )
            if regenerate:
                expected = regenerate["speaker"]
                if expected in (group.NARRATOR, group.SCENE_SPEAKER):
                    dec["speaker"] = expected
                    dec["speaker_name"] = group.name_of(pack, expected)
                    dec["group_mode"] = "scene" if expected == group.SCENE_SPEAKER else "single"
                    dec.pop("_reaction", None)
                    dec.pop("reaction_action", None)
                    dec.pop("reaction_toward", None)
                elif dec.get("speaker") != expected:
                    raise ValueError("Không thể tạo lại đúng người nói với phạm vi nghe đã lưu.")
                if dec.get("reaction_action") == "silent":
                    raise ValueError("Nhân vật không thể tạo lại câu trả lời trong tình huống này.")
            extra_cost += routing_cost
            if turn_source == "user":
                emit({"type": "state", "state": state, "info": {"pre_render": True}})

            emit({"type": "director", **{k: v for k, v in dec.items() if k != "decision_trace" and not k.startswith("_")}})

            if sim and dec.get("reaction_action") == "silent":
                state["owed"] = [cid for cid in state.get("owed") or [] if cid != dec["speaker"]]
                state["requested_replies"] = [cid for cid in state.get("requested_replies") or [] if cid != dec["speaker"]]
                for cid in (state.get("active_channel") or {}).get("participants") or []:
                    entity = (state.get("entities") or {}).get(cid)
                    if cid != "user" and isinstance(entity, dict):
                        entity["silence_turns"] = int(entity.get("silence_turns", 0)) + 1
                state = rpformat.sync_legacy_state(pack, state)
                turn_result = {"turn_id": next_id, "speaker": dec["speaker"],
                               "speaker_name": dec["speaker_name"], "content": "", "reaction_action": "silent",
                               "reaction_toward": dec.get("reaction_toward", "user"),
                               "channel_type": (state.get("active_channel") or {}).get("channel_type", "in_person"),
                               "witnesses": [], "events": [],
                               "user_witnesses": history[-1].get("witnesses", []) if user_input else None,
                               **({"user_events": history[-1].get("events", [])} if user_input else {})}
                if budget:
                    turn_result["request_budget"] = budget.report()
                sinfo = {"next_speaker": None}
                commit = {"type": "commit", "state": state, "info": sinfo, "turn": turn_result}
                commit = db.commit_simulation_turn(session_key, req["request_id"], state_before["simulation_revision"], commit, user_input)
                emit({"type": "turn", **turn_result})
                emit(commit)
                trace_obj = {"session_id": session_key, "turn_id": turn_result["turn_id"], "ts": int(time.time()),
                             "speaker": dec["speaker"], "speaker_name": dec["speaker_name"],
                             "channel_type": turn_result["channel_type"], "user_msg": user_input,
                             "zones_info": {}, "decision_traces": [], "requests": {},
                             "replay_ctx": {"state_before": state_before, "history_before": history_before,
                                            "user_msg": user_input, "force_speaker": req.get("force_speaker"),
                                            "turn_source": turn_source, "channel_override": channel_override,
                                            "group_mode": group_mode},
                             "output": {"final": "", "draft": "", "reasoning": "", "reaction_action": "silent"}}
                try:
                    z_meta = prompts.save_non_writer_trace(session_key, trace_obj)
                    emit({"type": "xray", "turn_id": turn_result["turn_id"], **z_meta})
                except (BrokenPipeError, ConnectionResetError):
                    raise
                except Exception as error:
                    print(f"Trace save failed ({type(error).__name__}).", file=sys.stderr)
                emit({"type": "phase", "phase": "done", "label": ""})
                emit({"type": "usage", "secs": round(time.time() - t0, 1), "extra_cost": round(extra_cost, 7), "cost": extra_cost,
                      **({"request_budget": budget.report()} if budget else {})})
                emit({"type": "done"})
                return

            emit({"type": "phase", "phase": "2", "label": "Pha 2: Đang biên dịch ngữ cảnh 4 Zone..."})
            scoped_state, scoped_history = simulation.context(pack, state, history, dec, recall=True) if sim else (state, history)
            viewers = simulation.audience(pack, state, dec) if sim else []
            scoped_pack = simulation.scoped_pack(pack, viewers) if sim else pack
            scoped_books = simulation.scoped_lorebooks(lorebooks, viewers) if sim else lorebooks
            msgs, active_lore, lore_log, lore_tokens, use_trans = turn_pipeline.compile_turn(
                scoped_pack, scoped_state, scoped_history, dec, scoped_books, o,
            )
            if budget:
                from iso_engine import turn_logic
                summary = turn_logic.local_summary(history, viewers, recent=simulation.WORKING_HISTORY_LIMIT)
                if summary:
                    msgs[-1]["content"] += "\n\n[DIỄN BIẾN CHUNG TRƯỚC ĐÓ]\n" + summary
            if lorebooks:
                emit({"type": "lore", "entries": lore_log, "tokens": lore_tokens})
            zones_info = prompts.split_4zones(msgs)
            gen = stream_fn_for(o.get("provider"))
            o = effective_writer_options(o)
            if budget:
                rendered = turn_writer.render_budget_turn(scoped_pack, scoped_state, dec, o, gen, msgs, _writer_streams(), emit)
            else:
                rendered = turn_writer.render_turn(
                    key, scoped_pack, scoped_state, scoped_history, dec, turn_source, o, gen, msgs, active_lore, use_trans, _writer_streams(), emit,
                )
            text = rendered["text"]
            extra_cost += rendered["cost"]

            turn_ch = (state.get("active_channel") or {}).get("channel_type", "in_person")
            turn_witnesses = list((state.get("active_channel") or {}).get("participants") or [])
            ai_turn_id = next_id
            turn_result = {
                "turn_id": ai_turn_id,
                "speaker": dec["speaker"],
                "speaker_name": dec["speaker_name"],
                "content": text.strip(),
                "channel_type": turn_ch,
                "witnesses": turn_witnesses,
                "user_witnesses": (history[-1].get("witnesses", []) if sim else turn_witnesses) if user_input else None,
                **({"user_events": history[-1].get("events", [])} if sim and user_input else {}),
                **({"writer_route": rendered["writer_route"]} if rendered.get("writer_route") else {}),
                **({"reaction_action": dec["reaction_action"]} if sim and dec.get("reaction_action") else {}),
                **({"reaction_toward": dec["reaction_toward"]} if sim and dec.get("reaction_toward") else {}),
            }
            if sim:
                output_witnesses = simulation.output_witnesses(pack, state, dec["speaker"], text, history)
                if regenerate:
                    output_witnesses = [cid for cid in output_witnesses if cid in regenerate["witnesses"]]
                turn_result["witnesses"] = output_witnesses
                turn_result["events"] = [{"actor_id": dec["speaker"], "kind": simulation.output_kind(text), "text": text.strip(),
                                          "witnesses": output_witnesses,
                                          "location_id": ((state.get("entities") or {}).get("user") or {}).get("location_id"),
                                          "clock": copy.deepcopy(state.get("clock") or {})}]
            if budget:
                turn_result["request_budget"] = budget.report()
            history.append({k: v for k, v in turn_result.items() if k not in ("speaker_name", "user_witnesses", "user_events")})
            emit({"type": "turn", **turn_result})

            emit({"type": "phase", "phase": "5", "label": "Pha 5: Đang cập nhật hệ quả & bộ nhớ..."})
            try:
                if budget:
                    new_state = copy.deepcopy(state)
                    participants = (new_state.get("active_channel") or {}).get("participants") or []
                    for cid in participants:
                        entity = (new_state.get("entities") or {}).get(cid)
                        if cid != "user" and isinstance(entity, dict):
                            entity["silence_turns"] = 0 if cid == dec["speaker"] else int(entity.get("silence_turns", 0)) + 1
                    new_state = rpformat.sync_legacy_state(pack, new_state)
                    sinfo = {"next_speaker": None}
                else:
                    update_viewers = [cid for cid in turn_result.get("witnesses", []) if cid in (pack.get("characters") or {})]
                    update_state, update_history = simulation.context(pack, state, history, dec, update_viewers) if sim else (state, history)
                    private_witnesses = None
                    if sim and set(turn_result["witnesses"]) != set((state.get("active_channel") or {}).get("participants") or []):
                        private_witnesses = turn_result["witnesses"]
                        update_state["active_channel"]["participants"] = list(private_witnesses)
                    if sim and not update_viewers:
                        update_history.append({"speaker": dec["speaker"], "content": text.strip()})
                    update_pack = simulation.scoped_pack(pack, update_viewers) if sim else pack
                    interaction_targets = set()
                    if sim and user_input:
                        for event in (history[-2].get("events") or []):
                            if (event.get("kind") in ("speech", "whisper", "message")
                                    and event.get("target_id") in update_viewers
                                    and event.get("target_id") in (event.get("witnesses") or [])):
                                interaction_targets.add(event["target_id"])
                    new_state, sinfo = group.update_state(
                        key, dmodel, extract_model, update_pack, update_state, update_history,
                        owed=dec.get("owed", []), arriving=dec.get("arriving", []),
                        skip_chain=(group_mode == "scene" or dec["speaker"] == group.SCENE_SPEAKER),
                        turn_source=turn_source,
                        **({"interaction_targets": interaction_targets} if sim else {}),
                    )
                    if sim:
                        new_state = simulation.merge_state(state, new_state, private_witnesses)
                        if isinstance(new_state.get("background"), dict):
                            turn_pipeline._process_background(pack, new_state, history, state)
                            turn_pipeline._refresh_simulation_channel(pack, new_state)
                            new_state = rpformat.sync_legacy_state(pack, new_state)
                        if private_witnesses is not None:
                            for field in ("owed", "requested_replies"):
                                new_state[field] = [cid for cid in new_state.get(field) or [] if cid in private_witnesses]
                            if sinfo.get("next_speaker") not in private_witnesses:
                                sinfo["next_speaker"] = None
                        next_speaker = sinfo.get("next_speaker")
                        chain_spoken = set(group.recent_chain_speakers(history))
                        if (next_speaker not in turn_result["witnesses"] or next_speaker in chain_spoken
                                or next_speaker not in (new_state.get("active_channel") or {}).get("participants", [])):
                            sinfo["next_speaker"] = None
            except Exception as e:
                raise RuntimeError(f"Không cập nhật được trạng thái: {e}") from e
            sinfo_trace = sinfo.pop("decision_trace", None)
            extra_cost += sinfo.get("cost") or 0
            final_state = new_state
            emit({"type": "state", "state": new_state, "info": sinfo})
            commit = {"type": "commit", "state": new_state, "info": sinfo, "turn": turn_result}
            if sim:
                if regenerate:
                    trace_sid = prompts._safe_sid(session_key)
                    with prompts._TRACE_LOCK:
                        commit, cutoff = db.commit_regenerated_turn(session_key, req["request_id"], state_before["simulation_revision"],
                                                                    regenerate["index"], commit, regenerate["snapshot"], trace_sid)
                        if cutoff is not None:
                            _forget_trace_suffix(trace_sid, cutoff)
                else:
                    commit = db.commit_simulation_turn(session_key, req["request_id"], state_before["simulation_revision"], commit, user_input)
                new_state = commit["state"]
                final_state = new_state
            emit(commit)
            if merged_job:
                with SUMMARY_LOCK:
                    if SUMMARY_JOBS.get(session_key) is merged_job:
                        SUMMARY_JOBS.pop(session_key, None)
            try:
                new_loc = (new_state.get("entities") or {}).get("user", {}).get("location_id")
                new_day = (new_state.get("clock") or {}).get("day")
                if not sim and group.summary_due(history, new_state, prev_loc=prev_loc, new_loc=new_loc, prev_day=prev_day, new_day=new_day):
                    upto, end = group.summary_range(history, new_state, prev_loc=prev_loc, new_loc=new_loc, prev_day=prev_day, new_day=new_day)
                    if end > upto:
                        self._spawn_async_summary(session_key, pack, new_state, history, o, gen, end, prev_day=prev_day)
            except Exception as e:
                print(f"Summary scheduling failed ({type(e).__name__}).", file=sys.stderr)

            usage = rendered["usage"]
            jr_out, jr2_out = rendered["judge"], rendered["rejudge"]
            trans_meta = rendered["translation"]
            usage_out = {
                **usage,
                "secs": round(time.time() - t0, 1),
                "extra_cost": round(extra_cost, 7),
                "cost": (usage.get("cost") or 0) + extra_cost if usage.get("cost") is not None else None,
            }
            jr_clean = {k: v for k, v in jr_out.items() if k != "decision_trace"} if jr_out else None
            dec_traces = [
                x for x in (
                    dec.get("decision_trace"),
                    jr_out.get("decision_trace") if jr_out else None,
                    jr2_out.get("decision_trace") if jr2_out else None,
                    sinfo_trace,
                ) if x
            ]
            trace_obj = {
                "session_id": session_key,
                "turn_id": ai_turn_id,
                "ts": int(time.time()),
                "speaker": dec["speaker"],
                "speaker_name": dec["speaker_name"],
                "channel_type": turn_ch,
                "user_msg": user_input,
                "zones_info": zones_info,
                "decision_traces": dec_traces,
                "state_diff": prompts.compute_state_diff(pack, state_before, final_state),
                "requests": {
                    "pass1": rendered["pass1"],
                    "pass2": rendered["pass2"],
                    **({"translate": trans_meta.get("request_body")} if trans_meta and trans_meta.get("request_body") else {}),
                },
                "replay_ctx": {
                    "state_before": state_before,
                    "history_before": history_before,
                    "user_msg": user_input,
                    "force_speaker": dec["speaker"],
                    "turn_source": turn_source,
                    "channel_override": channel_override,
                    "group_mode": group_mode,
                },
                "output": {
                    "draft": rendered["draft"],
                    "final": text.strip(),
                    "reasoning": rendered["reasoning"],
                    "usage": usage_out,
                    "judge": jr_clean,
                    **({"writer_route": rendered["writer_route"]} if rendered.get("writer_route") else {}),
                    **({"translation": {k: v for k, v in trans_meta.items() if k != "request_body"}} if trans_meta else {}),
                },
            }
            try:
                z_meta = prompts.save_trace(session_key, trace_obj)
                emit({"type": "xray", "turn_id": ai_turn_id, **z_meta})
            except (BrokenPipeError, ConnectionResetError):
                raise
            except Exception as e:
                print(f"Trace save failed ({type(e).__name__}).", file=sys.stderr)

            emit({"type": "phase", "phase": "done", "label": ""})
            emit({**usage_out, "type": "usage", **({"request_budget": budget.report()} if budget else {})})
        except db.DeleteRevisionConflict as error:
            emit({"type": "error", "error_kind": "revision_conflict", "text": str(error)})
            return
        except turn_pipeline.NoEligibleReaction as error:
            emit({"type": "error", "error_kind": "no_reaction", "text": str(error)})
            return
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception as e:
            if budget:
                kind = "budget" if isinstance(e, rb.BudgetExceeded) else e.kind if isinstance(e, turn_writer.BudgetWriterError) else "technical"
                emit({"type": "error", "text": {"budget": "Đã vượt ngân sách request.", "invalid_output": "Model trả kết quả không hợp lệ.",
                      "refusal": "Model từ chối nội dung.", "technical": "Lượt gặp lỗi kỹ thuật. Vui lòng thử lại."}[kind],
                      "error_kind": kind, "request_budget": budget.report()})
                return
            _log_turn_error(
                session_key, "/api/group/turn", o, e,
                {"turn_source": turn_source, "user_msg": user_input[:200]},
            )
            try:
                emit({"type": "error", "text": str(e)})
            except Exception:
                return
        try:
            emit({"type": "done"})
        except Exception:
            pass

    def _group_command(self, req):
        """Thuc thi lenh ngoai bang (in_context=False). Stream SSE."""
        raw_pack = req["pack"]
        pack = raw_pack if raw_pack.get("format") == "world-v2" else rpformat.load_world(raw_pack)[0]
        state = group._ensure_v2_state(pack, dict(req.get("state") or {}))
        o = req.get("options", {})
        if simulation.enabled(state):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.end_headers()
            self.wfile.write(("data: " + json.dumps({"type": "error", "text": "Lệnh ngoài vai chưa hỗ trợ trong phiên mô phỏng."}, ensure_ascii=False) + "\n\n").encode())
            self.wfile.write(b'data: {"type": "done"}\n\n')
            self.wfile.flush()
            return
        res = commands.execute_command(req.get("command", ""), pack, state, req.get("history", []))

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()

        def emit(ev):
            self.wfile.write(("data: " + json.dumps(ev, ensure_ascii=False) + "\n\n").encode())
            self.wfile.flush()

        t0 = time.time()
        try:
            emit({"type": "cmd_meta", **{k: res.get(k) for k in ("cmd", "title", "summary", "snapshot", "needs_llm")}})
            if res.get("mutated_state"):
                emit({"type": "state", "state": res["mutated_state"], "info": {"from_command": True}})
            if res.get("needs_llm") and res.get("msgs"):
                emit({"type": "phase", "phase": "cmd", "label": f"⌘ Đang chạy {res.get('cmd', '/command')}..."})
                base_cmd_opts = {**o, **(res.get("llm_options") or {})}
                active_cmd, fb_cmd, _ = turn_writer.resolve_initial_options(base_cmd_opts)
                auto_fb = bool(o.get("fallback_enabled", True)) and fb_cmd is not None
                cmd_gen = stream_fn_for(active_cmd.get("provider"))
                usage, cmd_txt, cmd_notices, cmd_err = {}, "", [], ""
                try:
                    for ev in cmd_gen(res["msgs"], active_cmd):
                        if ev["type"] == "content":
                            cmd_txt += ev["text"]
                            emit(ev)
                        elif ev["type"] == "usage":
                            usage = ev
                        elif ev["type"] == "notice":
                            cmd_notices.append(ev.get("text") or "")
                            emit(ev)
                except Exception as exc:
                    if not (auto_fb and active_cmd is base_cmd_opts):
                        raise
                    cmd_err = str(exc)
                if auto_fb and active_cmd is base_cmd_opts and turn_writer.is_writer_blocked(cmd_txt, cmd_notices, cmd_err)[0]:
                    emit({"type": "notice", "text": f"Lệnh chuyển sang model dự phòng ({fb_cmd.get('model')})..."})
                    emit({"type": "reset_content"})
                    usage = {}
                    for ev in stream_fn_for(fb_cmd.get("provider"))(res["msgs"], fb_cmd):
                        if ev["type"] == "content":
                            emit(ev)
                        elif ev["type"] == "usage":
                            usage = ev
                        elif ev["type"] == "notice":
                            emit(ev)
                if usage:
                    emit({**usage, "type": "usage", "secs": round(time.time() - t0, 1)})
            emit({"type": "phase", "phase": "done", "label": ""})
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception as e:
            _log_turn_error(
                req.get("session_id") or pack.get("id"), "/api/group/command", o, e,
                {"command": req.get("command", "")[:120]},
            )
            try:
                emit({"type": "error", "text": str(e)})
            except Exception:
                return
        try:
            emit({"type": "done"})
        except Exception:
            pass

    def _group_replay(self, req):
        from iso_engine import request_budget as rb
        session = db.get_session(req.get("session_id")) if req.get("session_id") else None
        state = (session or {}).get("state") or {}
        if state.get("simulation_enabled") is True and state.get("three_request_mode") is True:
            with rb.turn():
                return self._group_replay_impl(req)
        return self._group_replay_impl(req)

    def _group_replay_impl(self, req):
        """Single-Turn A/B Replay: chay lai 1 luot voi prompt hien tai trong Registry, khong ghi de state/history."""
        raw_pack = req["pack"]
        pack = raw_pack if raw_pack.get("format") == "world-v2" else rpformat.load_world(raw_pack)[0]
        session_id = req.get("session_id") or pack.get("id") or "default"
        turn_id = req.get("turn_id")
        orig_trace = prompts.load_trace(session_id, int(turn_id)) if turn_id is not None else None
        rctx = req.get("replay_ctx") or (orig_trace or {}).get("replay_ctx")
        if not rctx:
            raise RuntimeError("Không tìm thấy ngữ cảnh lưu lại (replay_ctx) cho lượt này.")

        state = group._ensure_v2_state(pack, copy.deepcopy(rctx["state_before"]))
        next_id = group.next_turn_id(rctx.get("history_before") or [])
        history = group.rp_history(copy.deepcopy(rctx.get("history_before") or []))
        user_input = (rctx.get("user_msg") or "").strip()
        if user_input:
            history.append({"speaker": "user", "content": user_input, "turn_id": next_id})

        from iso_engine import request_budget as rb
        budget = rb.current()
        o = req.get("options", {})
        if budget:
            o = {**o, "gate": False, "translate_enabled": False, "fallback_enabled": False,
                 "fallback_on_intimate": False, "or_fallbacks": False}
        lorebooks = [b for b in req.get("lorebooks", []) if b.get("enabled", True)]
        key = env("OPENROUTER_API_KEY")
        dmodel, extract_model = turn_pipeline.decision_models(o)
        extract_model = _attach_extract_env(extract_model, o)
        turn_source = rctx.get("turn_source") or "user"
        channel_override = rctx.get("channel_override") or "auto"
        group_mode = rctx.get("group_mode") or ("scene" if o.get("group_mode") == "scene" else "single")

        t0 = time.time()
        dec, state, routing_cost = turn_pipeline.route_turn(
            key, dmodel, extract_model, pack, state, history,
            source=turn_source, channel_override=channel_override, mode=group_mode,
            force=rctx.get("force_speaker"), reason="A/B Replay",
            new_user_turn=bool(user_input),
        )
        if simulation.enabled(state) and dec.get("reaction_action") == "silent":
            return {"original": (orig_trace or {}).get("output"), "original_zones": (orig_trace or {}).get("zones_info"),
                    "replay": {"text": "", "draft": "", "reasoning": "", "reaction_action": "silent",
                               **({"request_budget": budget.report()} if budget else {}),
                               "usage": {"secs": 0, "extra_cost": routing_cost}, "judge": None,
                               "zones_info": [], "request_body": None, "decision_traces": [], "secs": 0}}
        scoped_state, scoped_history = simulation.context(pack, state, history, dec, recall=True) if simulation.enabled(state) else (state, history)
        viewers = simulation.audience(pack, state, dec) if simulation.enabled(state) else []
        scoped_pack = simulation.scoped_pack(pack, viewers) if simulation.enabled(state) else pack
        scoped_books = simulation.scoped_lorebooks(lorebooks, viewers) if simulation.enabled(state) else lorebooks
        msgs, active_lore, _, _, use_trans = turn_pipeline.compile_turn(scoped_pack, scoped_state, scoped_history, dec, scoped_books, o)
        if budget:
            from iso_engine import turn_logic
            summary = turn_logic.local_summary(history, viewers, recent=simulation.WORKING_HISTORY_LIMIT)
            if summary:
                msgs[-1]["content"] += "\n\n[DIỄN BIẾN CHUNG TRƯỚC ĐÓ]\n" + summary
        gen = stream_fn_for(o.get("provider"))
        o = effective_writer_options(o)
        if budget:
            rendered = turn_writer.render_budget_turn(scoped_pack, scoped_state, dec, o, gen, msgs, _writer_streams(), lambda event: None)
        else:
            rendered = turn_writer.render_turn(
                key, scoped_pack, scoped_state, scoped_history, dec, turn_source, o, gen, msgs, active_lore, use_trans, _writer_streams(),
                emit=lambda event: None,
            )
        extra_cost = routing_cost + rendered["cost"]
        usage = rendered["usage"]
        jr_out, jr2_out = rendered["judge"], rendered["rejudge"]
        trans_meta = rendered["translation"]

        secs = round(time.time() - t0, 1)
        jr_clean = {k: v for k, v in jr_out.items() if k != "decision_trace"} if jr_out else None
        return {
            "original": (orig_trace or {}).get("output"),
            "original_zones": (orig_trace or {}).get("zones_info"),
            "replay": {
                **({"request_budget": budget.report()} if budget else {}),
                "text": rendered["text"],
                "draft": rendered["draft"],
                "reasoning": rendered["reasoning"],
                "usage": {
                    **usage,
                    "secs": secs,
                    "extra_cost": round(extra_cost, 7),
                    "cost": (usage.get("cost") or 0) + extra_cost if usage.get("cost") is not None else None,
                },
                "judge": jr_clean,
                **({"writer_route": rendered["writer_route"]} if rendered.get("writer_route") else {}),
                **({"translation": {k: v for k, v in trans_meta.items() if k != "request_body"}} if trans_meta else {}),
                "zones_info": prompts.split_4zones(msgs),
                "request_body": rendered["pass2"] or rendered["pass1"],
                "decision_traces": [
                    x for x in (
                        dec.get("decision_trace"),
                        jr_out.get("decision_trace") if jr_out else None,
                        jr2_out.get("decision_trace") if jr2_out else None,
                    ) if x
                ],
                "secs": secs,
            },
        }

    def do_GET(self):
        path_only = self.path.split("?", 1)[0]
        if path_only in ("/", "/index.html", "/group", "/group.html", "/editor", "/editor.html", "/prompts", "/prompts.html", "/player", "/player.html", "/quality", "/quality.html"):
            page = (
                "quality.html" if path_only.startswith("/quality")
                else "player.html" if path_only.startswith("/player")
                else "group.html" if path_only.startswith("/group")
                else "editor.html" if path_only.startswith("/editor")
                else "prompts.html" if path_only.startswith("/prompts")
                else "index.html"
            )
            b = open(os.path.join(HERE, page), "rb").read()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)
        elif path_only == "/api/group/quality-scenes":
            try:
                with open(os.path.join(HERE, "..", "gate_eval", "quality_scenes.json"), encoding="utf-8") as source:
                    self._json(json.load(source))
            except (OSError, ValueError):
                self._json({"error": "Không tải được danh sách cảnh."}, 404)
        elif path_only == "/api/prompts":
            self._json(prompts.get_studio_payload())
        elif path_only.startswith("/api/db/"):
            self._handle_db_get(path_only)
        elif path_only == "/api/group/trace":
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            sid = (qs.get("session") or ["default"])[0]
            try:
                tid = int((qs.get("turn") or ["0"])[0])
            except ValueError:
                self._json({"error": "turn không hợp lệ"}, 400)
                return
            tr = prompts.load_trace(sid, tid)
            if not tr:
                self._json({"error": "Chưa có dữ liệu X-Ray cho lượt này (chỉ lưu với các lượt chạy từ bản cập nhật mới)."}, 404)
            else:
                self._json(tr)
        elif path_only == "/api/status":
            byom_url = agy_byom_base_url()
            byom_info = {"url": byom_url, "online": False, "models": 0}
            try:
                with urllib.request.urlopen(f"{byom_url}/v1beta/models", timeout=1.5) as r:
                    bd = json.loads(r.read())
                    byom_info["online"] = True
                    byom_info["models"] = len(bd.get("models") or [])
            except Exception:
                pass
            self._json({
                "keys": {k: bool(env(k)) for k in ("OPENROUTER_API_KEY", "GEMINI_API_KEY", "VERTEX_API_KEY")},
                "agy_byom": byom_info,
            })
        elif path_only in ("/api/group/sample", "/api/group/sample_world"):
            parsed = urllib.parse.urlparse(self.path)
            qs = urllib.parse.parse_qs(parsed.query)
            world_key = (qs.get("world") or ["hoa_phuong"])[0]
            fname = "dai_hoc_ben_nghe_world.json" if world_key == "ben_nghe" else "hoa_phuong_world.json"
            world = json.load(open(os.path.join(HERE, "..", "samples", fname), encoding="utf-8"))
            pack, _ = rpformat.load_world(world)
            if parsed.path.endswith("_world"):
                # Gan kem characters da nap de editor co du du lieu chinh sua
                out = dict(world)
                out["characters"] = pack["characters"]
                self._json(out)
            else:
                self._json(pack)
        elif path_only == "/api/models":
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            prov = (qs.get("provider") or [""])[0]
            burl = (qs.get("base_url") or [""])[0]
            try:
                self._json(list_models_detailed(prov, base_url=burl))
            except Exception as e:
                self._json({"error": str(e)}, 500)
        else:
            self.send_error(404)

    def do_POST(self):
        if self.path == "/api/group/regenerate-message":
            try:
                req = json.loads(self._body().decode("utf-8-sig"))
                if not isinstance(req, dict):
                    raise ValueError("Yêu cầu tạo lại không hợp lệ.")
                sid, revision, index, request_id = (req.get("session_id"), req.get("simulation_revision"),
                                                     req.get("index"), req.get("request_id"))
                if (not isinstance(sid, str) or not sid.strip() or isinstance(revision, bool) or not isinstance(revision, int)
                        or revision < 0 or isinstance(index, bool) or not isinstance(index, int) or index < 0
                        or not isinstance(request_id, str) or not request_id.strip() or len(request_id) > 200
                        or not isinstance(req.get("options", {}), dict) or not isinstance(req.get("lorebooks", []), list)):
                    raise ValueError("Yêu cầu tạo lại không hợp lệ.")
                session = db.get_session(sid)
                if not session or session.get("mode") != "group" or (session.get("state") or {}).get("simulation_enabled") is not True:
                    self._json({"error": "Không tìm thấy phiên mô phỏng nhóm."}, 404)
                    return
                try:
                    cached = db.check_simulation_turn(sid, request_id, revision)
                except ValueError:
                    self._json({"error": "Phiên đã thay đổi. Hãy tải lại trước khi tiếp tục."}, 409)
                    return
                if cached:
                    if cached.get("regenerated_index") != index or not isinstance(cached.get("history"), list):
                        self._json({"error": "Mã yêu cầu đã dùng cho lượt khác."}, 409)
                    else:
                        self._json({"state": cached["state"], "history": cached["history"]})
                    return
                history = session.get("history") or []
                if index >= len(history) or not isinstance(history[index], dict):
                    raise ValueError("Không tìm thấy tin cần tạo lại.")
                message = history[index]
                speaker, snapshot = message.get("speaker"), message.get("stateBefore")
                raw_pack = session.get("pack") or {}
                pack = raw_pack if raw_pack.get("format") == "world-v2" else rpformat.load_world(raw_pack)[0]
                if (speaker not in (pack.get("characters") or {}) and speaker not in (group.NARRATOR, group.SCENE_SPEAKER)) or message.get("reaction_action") == "silent":
                    raise ValueError("Tin này không hỗ trợ tạo lại.")
                witnesses = message.get("witnesses")
                if (not isinstance(witnesses, list) or not witnesses
                        or any(not isinstance(cid, str) for cid in witnesses)):
                    raise ValueError("Tin này thiếu phạm vi người chứng kiến, không thể tạo lại an toàn.")
                if not isinstance(snapshot, dict) or snapshot.get("simulation_enabled") is not True:
                    raise ValueError("Không còn trạng thái trước lượt này, không thể tạo lại an toàn.")
                before_history = copy.deepcopy(history[:index])
                user_text, user_events = "", None
                if before_history and before_history[-1].get("speaker") == "user":
                    user_message = before_history[-1]
                    if user_message.get("stateBefore") != snapshot:
                        raise ValueError("Không còn trạng thái trước tin người chơi, không thể tạo lại an toàn.")
                    user_text = user_message.get("content")
                    user_events = user_message.get("events")
                    if (not isinstance(user_text, str) or not user_text.strip() or user_text.lstrip().startswith("/")
                            or commands.OOC_INLINE_RE.match(user_text) or not isinstance(user_events, list) or not user_events
                            or any(not isinstance(event, dict) or event.get("actor_id") != "user"
                                   or not isinstance(event.get("witnesses"), list) for event in user_events)):
                        raise ValueError("Tin người chơi thiếu phạm vi nghe hợp lệ hoặc chứa lệnh ngoài vai.")
                    before_history.pop()
                starting_state = copy.deepcopy(snapshot)
                starting_state["simulation_revision"] = revision
                starting_state["three_request_mode"] = session["state"].get("three_request_mode") is True
                turn_id = message.get("turn_id")
                if not isinstance(turn_id, int) or isinstance(turn_id, bool) or turn_id < 0:
                    turn_id = group.next_turn_id(history[:index])
                work = {"index": index, "speaker": speaker, "snapshot": snapshot, "turn_id": turn_id,
                        "witnesses": list(witnesses),
                        "user_events": copy.deepcopy(user_events),
                        "session": {"pack": session["pack"], "state": starting_state, "history": before_history}}
                outcome = {}
                def collect(event):
                    if event.get("type") == "commit":
                        outcome["commit"] = event
                    elif event.get("type") == "error":
                        outcome["error"] = event.get("error_kind") or "technical"
                request = {"session_id": sid, "request_id": request_id, "pack": session["pack"],
                           "state": starting_state, "history": before_history, "user_msg": user_text,
                           "force_speaker": speaker, "options": req.get("options") or {},
                           "channel_override": message.get("channel_type") if message.get("channel_type") in group.CHANNEL_TYPES else "auto",
                           "lorebooks": req.get("lorebooks") or []}
                self._group_turn(request, emit_callback=collect, regenerate=work)
                commit = outcome.get("commit")
                if not commit:
                    if outcome.get("error") == "revision_conflict":
                        self._json({"error": "Phiên đã thay đổi. Hãy tải lại trước khi tạo lại."}, 409)
                    else:
                        self._json({"error": "Không thể tạo lại lượt này. Phiên chưa thay đổi."}, 502)
                    return
                self._json({"state": commit["state"], "history": commit["history"]})
            except (ValueError, TypeError, json.JSONDecodeError) as error:
                self._json({"error": str(error)}, 400)
            except Exception:
                self._json({"error": "Không thể tạo lại lượt này. Phiên chưa thay đổi."}, 500)
            return
        if self.path == "/api/group/edit-message":
            try:
                req = json.loads(self._body().decode("utf-8-sig"))
                if not isinstance(req, dict) or not isinstance(req.get("session_id"), str) or not req["session_id"].strip():
                    raise ValueError("Yêu cầu sửa tin không hợp lệ.")
                sid = prompts._safe_sid(req["session_id"])
                with prompts._TRACE_LOCK:
                    result = db.edit_simulation_message(req["session_id"], req.get("simulation_revision"),
                                                        req.get("index"), req.get("content"), sid)
                    cutoff = result.pop("_trace_cutoff")
                    _forget_trace_suffix(sid, cutoff)
                self._json(result)
            except db.DeleteSessionNotFound as error:
                self._json({"error": str(error)}, 404)
            except db.DeleteRevisionConflict as error:
                self._json({"error": str(error)}, 409)
            except (ValueError, TypeError, json.JSONDecodeError) as error:
                self._json({"error": str(error)}, 400)
            except Exception:
                self._json({"error": "Không thể sửa tin. Vui lòng thử lại."}, 500)
            return
        if self.path == "/api/group/timeline":
            try:
                req = json.loads(self._body().decode("utf-8-sig"))
                if not isinstance(req, dict):
                    raise ValueError("Yêu cầu timeline không hợp lệ.")
                sid = req.get("session_id")
                if not isinstance(sid, str) or not sid.strip():
                    raise ValueError("Mã phiên không hợp lệ.")
                from iso_engine import timeline
                def edit(pack, state, changes):
                    normalized = pack if pack.get("format") == "world-v2" else rpformat.load_world(pack)[0]
                    updated, diff = timeline.edit(normalized, state, changes)
                    turn_pipeline._refresh_simulation_channel(normalized, updated)
                    return rpformat.sync_legacy_state(normalized, updated), diff
                trace_sid = prompts._safe_sid(sid)
                with prompts._TRACE_LOCK:
                    result = db.timeline_action(sid, req.get("simulation_revision"), req.get("action"),
                                                label=req.get("label"), checkpoint_id=req.get("checkpoint_id"),
                                                changes=req.get("changes"), editor=edit, trace_sid=trace_sid)
                    if result.pop("_invalidate_traces", False):
                        for key in list(prompts._TRACE_MEM):
                            if key[0] == trace_sid:
                                prompts._TRACE_MEM.pop(key, None)
                        prompts._LAST_PREFIX.pop(trace_sid, None)
                self._json(result)
            except db.DeleteSessionNotFound as error:
                self._json({"error": str(error)}, 404)
            except db.DeleteRevisionConflict as error:
                self._json({"error": str(error)}, 409)
            except (ValueError, TypeError, json.JSONDecodeError) as error:
                self._json({"error": str(error)}, 400)
            except Exception:
                self._json({"error": "Không thể xử lý timeline."}, 500)
            return
        if self.path == "/api/group/player":
            try:
                req = json.loads(self._body().decode("utf-8-sig"))
                if not isinstance(req, dict) or set(req) - {"session_id", "action", "simulation_revision", "request_id", "user_msg", "channel_override"}:
                    raise ValueError("Yêu cầu không hợp lệ.")
                sid, action = req.get("session_id"), req.get("action")
                if not isinstance(sid, str) or not sid.strip() or action not in ("view", "turn"):
                    raise ValueError("Yêu cầu không hợp lệ.")
                session = db.get_session(sid)
                if not session or session.get("mode") != "group" or (session.get("state") or {}).get("simulation_enabled") is not True:
                    self._json({"error": "Không tìm thấy phiên mô phỏng."}, 404)
                    return
                from iso_engine import timeline
                if action == "turn":
                    text = req.get("user_msg", "")
                    revision, request_id = req.get("simulation_revision"), req.get("request_id")
                    channel = req.get("channel_override") or "auto"
                    if (not isinstance(text, str) or len(text) > 20000 or text.lstrip().startswith("/")
                            or commands.OOC_INLINE_RE.match(text) or isinstance(revision, bool) or not isinstance(revision, int)
                            or revision < 0 or not isinstance(request_id, str) or not request_id.strip() or len(request_id) > 200
                            or channel not in ("auto", "in_person", "dm_text", "group_text")):
                        raise ValueError("Lượt chơi không hợp lệ.")
                    outcome = {"committed": False}
                    def record_commit(event):
                        if event.get("type") == "commit":
                            outcome["committed"] = True
                        elif event.get("type") == "error" and event.get("error_kind") == "no_reaction":
                            outcome["no_reaction"] = True
                    state = copy.deepcopy(session["state"])
                    state["simulation_revision"] = revision
                    self._group_turn({"session_id": sid, "request_id": request_id, "state": state,
                                          "pack": session["pack"], "history": session["history"], "user_msg": text,
                                          "channel_override": channel, "options": db.get_settings("group"),
                                          "lorebooks": db.get_lorebooks("group")}, emit_callback=record_commit)
                    if not outcome["committed"]:
                        if outcome.get("no_reaction"):
                            self._json({"error": "Không còn nhân vật phù hợp để tiếp diễn.", "error_kind": "no_reaction"}, 409)
                        else:
                            self._json({"error": "Không thể hoàn tất lượt chơi. Hãy tải lại hoặc thử lại."}, 409)
                        return
                    session = db.get_session(sid)
                    if not session:
                        self._json({"error": "Không tìm thấy phiên mô phỏng."}, 404)
                        return
                self._json(timeline.player_view(session))
            except (ValueError, TypeError, json.JSONDecodeError):
                self._json({"error": "Yêu cầu không hợp lệ."}, 400)
            except Exception:
                self._json({"error": "Không thể xử lý lượt chơi."}, 500)
            return
        if self.path == "/api/group/background":
            try:
                req = json.loads(self._body().decode("utf-8-sig"))
                if not isinstance(req, dict) or not isinstance(req.get("session_id"), str) or not req["session_id"].strip():
                    raise ValueError("Mã phiên không hợp lệ.")
                revision = req.get("simulation_revision")
                if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
                    raise ValueError("Revision không hợp lệ.")
                session = db.get_session(req["session_id"])
                if not session or session.get("mode") != "group" or (session.get("state") or {}).get("simulation_enabled") is not True:
                    self._json({"error": "Không tìm thấy phiên mô phỏng nhóm."}, 404)
                    return
                if session["state"].get("simulation_revision") != revision:
                    self._json({"error": "Phiên đã thay đổi. Hãy tải lại trước khi tiếp tục."}, 409)
                    return
                from iso_engine import background
                raw_pack = session.get("pack") or {}
                pack = raw_pack if raw_pack.get("format") == "world-v2" else rpformat.load_world(raw_pack)[0]
                state = background.command(pack, copy.deepcopy(session["state"]), session.get("history") or [], req)
                turn_pipeline._refresh_simulation_channel(pack, state)
                state = rpformat.sync_legacy_state(pack, state)
                try:
                    state = db.update_background_state(req["session_id"], revision, state)
                except db.DeleteRevisionConflict:
                    self._json({"error": "Phiên đã thay đổi. Hãy tải lại trước khi tiếp tục."}, 409)
                    return
                except db.DeleteSessionNotFound:
                    self._json({"error": "Không tìm thấy phiên mô phỏng nhóm."}, 404)
                    return
                self._json({"state": state})
            except (ValueError, TypeError, json.JSONDecodeError) as error:
                self._json({"error": str(error)}, 400)
            except Exception:
                self._json({"error": "Không thể cập nhật hoạt động nền."}, 500)
            return
        if self.path == "/api/group/delete-message":
            try:
                req = json.loads(self._body().decode("utf-8-sig"))
                if not isinstance(req, dict) or not isinstance(req.get("session_id"), str) or not req["session_id"].strip():
                    raise ValueError("Yêu cầu xóa tin không hợp lệ.")
                sid = prompts._safe_sid(req["session_id"])
                with prompts._TRACE_LOCK:
                    result = db.delete_simulation_message(req["session_id"], req.get("simulation_revision"), req.get("index"), sid)
                    cutoff = result.pop("_trace_cutoff")
                    _forget_trace_suffix(sid, cutoff)
                self._json(result)
            except db.DeleteSessionNotFound as error:
                self._json({"error": str(error)}, 404)
            except db.DeleteRevisionConflict as error:
                self._json({"error": str(error)}, 409)
            except (ValueError, TypeError, json.JSONDecodeError) as error:
                self._json({"error": str(error)}, 400)
            except Exception:
                self._json({"error": "Không thể xóa tin. Vui lòng thử lại."}, 500)
            return
        if self.path == "/api/group/memories":
            try:
                req = json.loads(self._body().decode("utf-8-sig"))
                if not isinstance(req, dict):
                    raise ValueError("Yêu cầu không hợp lệ.")
                sid, viewer, query = req.get("session_id"), req.get("viewer"), req.get("query", "")
                if (not isinstance(sid, str) or not sid.strip() or not isinstance(viewer, str)
                        or not viewer.strip() or not isinstance(query, str) or len(query) > 4096):
                    raise ValueError("Phiên, nhân vật hoặc từ khóa không hợp lệ.")
                session = db.get_session(sid)
                if (not session or session.get("mode") != "group"
                        or not simulation.enabled(session.get("state") or {})):
                    raise ValueError("Không tìm thấy phiên mô phỏng nhóm đã lưu.")
                raw_pack = session.get("pack") or {}
                pack = raw_pack if raw_pack.get("format") == "world-v2" else rpformat.load_world(raw_pack)[0]
                cast = {entry.get("char_id") for entry in pack.get("cast") or [] if isinstance(entry, dict)}
                if viewer not in cast or viewer not in (pack.get("characters") or {}):
                    raise ValueError("Nhân vật không thuộc phiên này.")
                from iso_engine.event_memory import inspect_memories
                trust = simulation.viewer_trust(pack, session["state"], [viewer])
                memories = inspect_memories(group.rp_history(session.get("history") or []), viewer, query, trust=trust)
                fields = ("turn_id", "event_index", "actor_id", "kind", "text", "clock",
                          "source_type", "status", "confidence", "supersedes", "belief", "belief_reason",
                          "retrieval_reason")
                result = {"memories": [{field: item[field] for field in fields if field in item}
                                       for item in memories]}
                if req.get("include_agenda") is True:
                    from iso_engine import agenda
                    agenda_fields = ("turn_id", "event_index", "kind", "text", "created", "due", "status", "replaces")
                    entries = agenda.project(group.rp_history(session.get("history") or []), [viewer],
                                             session["state"].get("clock") or {}, limit=20)
                    result["agenda"] = [{field: item[field] for field in agenda_fields if field in item}
                                        for item in entries]
                self._json(result)
            except (ValueError, TypeError, KeyError, json.JSONDecodeError):
                self._json({"error": "Không tra cứu được ký ức. Kiểm tra phiên, nhân vật và từ khóa."}, 400)
            except Exception:
                self._json({"error": "Không tra cứu được ký ức. Vui lòng thử lại."}, 500)
            return
        if self.path == "/api/card":
            try:
                self._json({"card": parse_card_bytes(self._body())})
            except Exception as e:
                self._json({"error": f"Không đọc được card: {e}"}, 400)
            return
        if self.path in ("/api/single/card", "/api/single/load"):
            try:
                if self.path == "/api/single/card":
                    raw = self._body()
                    obj = json.loads(raw.decode("utf-8-sig")) if raw[:1] in (b"{", b"\xef") else None
                    card_obj = obj if (obj and obj.get("format") in ("rplab-char-1", "char-v2")) else parse_card_bytes(raw)
                    hdr = self.headers.get("X-User-Opts")
                    opts = json.loads(urllib.parse.unquote(hdr)) if hdr else {}
                else:
                    opts = json.loads(self._body().decode("utf-8-sig"))
                    sample = (opts.get("sample") or "").strip()
                    if sample:
                        spath = (
                            os.path.join(HERE, "..", "samples", "world_sim_card.json")
                            if sample == "world_sim"
                            else os.path.join(HERE, "..", "samples", "chars", f"{sample}.json")
                        )
                        if not os.path.exists(spath):
                            raise FileNotFoundError(f"Không tìm thấy mẫu '{sample}'")
                        card_obj = json.load(open(spath, encoding="utf-8"))
                    else:
                        card_obj = opts.get("raw_card")
                g_idx = opts.get("greeting_idx", 0)
                pack = rpformat.build_single_world_pack(
                    card_obj,
                    user_name=opts.get("user") or "Nem",
                    user_gender=opts.get("gender") or "nam",
                    user_persona=opts.get("persona") or "",
                    custom_style=opts.get("writing_style") or "",
                    greeting_idx=int(0 if g_idx is None else g_idx),
                    include_card_lore=bool(opts.get("card_lore", True)),
                )
                self._json({"pack": pack, "state": pack["state"], "raw_card": card_obj})
            except Exception as e:
                self._json({"error": f"Không đọc được card / phiên 1-1: {e}"}, 400)
            return
        if self.path == "/api/lorebook":
            try:
                raw = self._body()
                name = self.headers.get("X-Filename", "Lorebook")
                name = urllib.parse.unquote(name).rsplit(".", 1)[0]
                try:
                    obj = json.loads(raw.decode("utf-8-sig"))
                except Exception:
                    obj = parse_card_bytes(raw)
                self._json({"book": lore.normalize_book(obj, name=name)})
            except Exception as e:
                self._json({"error": f"Không đọc được lorebook: {e}"}, 400)
            return
        if self.path == "/api/preview":
            req = json.loads(self._body())
            msgs, lore_log = build_messages(req.get("card"), req.get("history", []), req.get("user") or "User",
                                            req.get("options", {}), req.get("lorebooks"))
            self._json({"messages": msgs, "lore": lore_log})
            return
        if self.path == "/api/group/load":
            try:
                pack, warns = rpformat.load_world(json.loads(self._body().decode("utf-8-sig")))
                self._json({"pack": pack, "warnings": warns})
            except Exception as e:
                self._json({"error": str(e)}, 400)
            return
        if self.path == "/api/group/bootstrap":
            try:
                req = json.loads(self._body().decode("utf-8-sig"))
                raw_pack = req.get("pack") or {}
                pack = raw_pack if raw_pack.get("format") == "world-v2" else rpformat.load_world(raw_pack)[0]
                state = group._ensure_v2_state(pack, req["state"]) if req.get("state") else rpformat.bootstrap_session(pack)
                cost = 0.0
                force_refresh = bool(req.get("force_refresh", False))
                if req.get("use_llm", True) and (force_refresh or (pack.get("relationships") or {}).get("auto_bootstrap", True)):
                    key = env("OPENROUTER_API_KEY")
                    o = req.get("options") or {}
                    _, ex_spec = turn_pipeline.decision_models(o)
                    ex_spec = _attach_extract_env(ex_spec, o)
                    if group._has_extract_auth(key, ex_spec):
                        state, cost = group.bootstrap_relationships_llm(key, ex_spec, pack, state, force_refresh=force_refresh)
                state = rpformat.sync_legacy_state(pack, state)
                self._json({"pack": pack, "state": state, "cost": cost})
            except Exception as e:
                self._json({"error": str(e)}, 400)
            return
        if self.path == "/api/group/card":
            # file nhan vat char-v2, rplab-char-1, hoac card SillyTavern (JSON/PNG) -> chuan hoa char-v2
            try:
                raw = self._body()
                ids = json.loads(urllib.parse.unquote(self.headers.get("X-Existing-Ids", "[]")))
                obj = None
                if raw[:1] in (b"{", b"\xef"):
                    obj = json.loads(raw.decode("utf-8-sig"))
                if obj and obj.get("format") in ("rplab-char-1", "char-v2"):
                    char_raw, mo_dau, converted = obj, None, False
                    cid = (char_raw.get("id") or "").strip() or rpformat.slug(((char_raw.get("meta") or {}).get("name")) or char_raw.get("name") or "nhan_vat")
                    char_raw["id"] = cid
                    if cid in ids:
                        raise rpformat.FormatError(f"id '{cid}' đã có trong dàn nhân vật")
                else:
                    char_raw, mo_dau = rpformat.ccv3_to_char(parse_card_bytes(raw), ids)
                    converted = True
                member = rpformat.char_to_internal(char_raw)
                self._json({
                    "member": member,
                    "char": member["v2"],
                    "char_v1": char_raw if char_raw.get("format") == "rplab-char-1" else None,
                    "mo_dau": mo_dau,
                    "converted": converted,
                })
            except Exception as e:
                self._json({"error": f"Không đọc được nhân vật: {e}"}, 400)
            return
        if self.path == "/api/group/turn":
            self._group_turn(json.loads(self._body()))
            return
        if self.path == "/api/group/command":
            self._group_command(json.loads(self._body()))
            return
        if self.path == "/api/prompts":
            try:
                req = json.loads(self._body().decode("utf-8-sig"))
                if req.get("action") == "reset":
                    self._json(prompts.reset_custom(req.get("keys")))
                else:
                    self._json(prompts.save_custom(req.get("updates") or {}))
            except Exception as e:
                self._json({"error": str(e)}, 400)
            return
        if self.path == "/api/group/preview":
            try:
                req = json.loads(self._body().decode("utf-8-sig"))
                from contextlib import nullcontext
                from iso_engine import request_budget as rb
                stored_preview = db.get_session(req.get("session_id")) if req.get("session_id") else None
                preview_budget = bool((stored_preview or {}).get("state", {}).get("simulation_enabled") is True
                                      and (stored_preview or {}).get("state", {}).get("three_request_mode") is True)
                raw_pack = req["pack"]
                pack = raw_pack if raw_pack.get("format") == "world-v2" else rpformat.load_world(raw_pack)[0]
                state = group._ensure_v2_state(pack, dict(req.get("state") or {}))
                next_id = group.next_turn_id(req.get("history", []))
                history = group.rp_history(req.get("history", []))
                user_input = (req.get("user_msg") or "").strip()
                if user_input:
                    history.append({"speaker": "user", "content": user_input, "turn_id": next_id})
                o = req.get("options", {})
                if preview_budget:
                    o = {**o, "gate": False, "translate_enabled": False, "fallback_enabled": False,
                         "fallback_on_intimate": False, "or_fallbacks": False}
                lorebooks = [b for b in req.get("lorebooks", []) if b.get("enabled", True)]
                if simulation.enabled(state):
                    with rb.turn() if preview_budget else nullcontext():
                        dec, state, _ = turn_pipeline.route_turn(
                            "", "", "", pack, state, history, source="user",
                            channel_override=req.get("channel_override") or "auto",
                            mode="scene" if o.get("group_mode") == "scene" else "single",
                            force=req.get("force_speaker"), new_user_turn=bool(user_input),
                        )
                    sp = dec["speaker"]
                    scoped_state, scoped_history = simulation.context(pack, state, history, dec, recall=True)
                    if dec.get("reaction_action") == "silent":
                        self._json({"speaker": sp, "speaker_name": dec["speaker_name"],
                                    "reaction_action": "silent", "zones_info": [], "messages": [], "request_preview": None})
                        return
                else:
                    scoped_state = scoped_history = None
                channel_type = req.get("channel_override")
                if channel_type not in group.CHANNEL_TYPES:
                    channel_type = (state.get("active_channel") or {}).get("channel_type", "in_person")
                if not simulation.enabled(state):
                    movement = group.detect_location_change(pack, state, user_input, channel_type) if user_input else None
                    if movement:
                        state, _ = group.apply_pre_render_updates("", "", pack, state, history, {
                            **movement, "channel_type": channel_type, "speaker": group.NARRATOR,
                        })
                    sp = turn_pipeline.preview_speaker(pack, state, user_input, req.get("force_speaker"), o.get("group_mode"))
                    dec = {
                        "speaker": sp,
                        "speaker_name": group.name_of(pack, sp),
                        "turn_type_label": "Đối thoại là chính (Xem trước)",
                        "lore_used": [],
                        "active_modules": [],
                    }
                    scoped_state, scoped_history = state, history
                viewers = simulation.audience(pack, state, dec) if simulation.enabled(state) else []
                scoped_pack = simulation.scoped_pack(pack, viewers) if simulation.enabled(state) else pack
                scoped_books = simulation.scoped_lorebooks(lorebooks, viewers) if simulation.enabled(state) else lorebooks
                msgs, _, _, _, _ = turn_pipeline.compile_turn(scoped_pack, scoped_state, scoped_history, dec, scoped_books, o)
                if preview_budget:
                    from iso_engine import turn_logic
                    summary = turn_logic.local_summary(history, viewers, recent=simulation.WORKING_HISTORY_LIMIT)
                    if summary:
                        msgs[-1]["content"] += "\n\n[DIỄN BIẾN CHUNG TRƯỚC ĐÓ]\n" + summary
                zi = prompts.split_4zones(msgs)
                o, _, _ = turn_writer.resolve_initial_options(o, dec, state)
                o = effective_writer_options(o)
                if is_gemini_provider(o.get("provider")):
                    req_preview = {
                        "model": o.get("model"),
                        "messages": msgs,
                        "temperature": float(o.get("temperature", 1.0)),
                        "top_p": float(o.get("top_p", 0.95)),
                        "max_tokens": o["max_tokens"],
                    }
                else:
                    req_preview = build_openai_body(msgs, o)
                self._json({
                    "speaker": sp,
                    "speaker_name": dec["speaker_name"],
                    "zones_info": zi,
                    "messages": msgs,
                    "request_preview": req_preview,
                })
            except turn_pipeline.NoEligibleReaction as error:
                self._json({"error": str(error), "error_kind": "no_reaction"}, 409)
            except Exception as e:
                self._json({"error": str(e)}, 400)
            return
        if self.path == "/api/group/replay":
            try:
                self._json(self._group_replay(json.loads(self._body().decode("utf-8-sig"))))
            except Exception as e:
                self._json({"error": str(e)}, 400)
            return
        if self.path.startswith("/api/db/"):
            self._handle_db_post(self.path.split("?", 1)[0])
            return
        if self.path == "/api/chat":
            req = json.loads(self._body())
            o = req.get("options", {})
            msgs, lore_log = build_messages(req.get("card"), req.get("history", []), req.get("user") or "User", o,
                                            req.get("lorebooks"))
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()

            def emit(ev):
                self.wfile.write(("data: " + json.dumps(ev, ensure_ascii=False) + "\n\n").encode())
                self.wfile.flush()

            t0 = time.time()
            try:
                emit({"type": "lore", **lore_log})
                gen = stream_fn_for(o.get("provider"))
                first = None
                if o.get("mode") in ("rewrite", "gate"):
                    # Luot 1: viet nhap (stream ve giao dien duoi dang "draft")
                    draft, u1, cut = "", {}, False
                    rename = {"content": "draft", "reasoning": "draft_reasoning", "request": "request1"}
                    for ev in gen(msgs, o):
                        if ev["type"] == "content":
                            draft += ev["text"]
                        if ev["type"] == "notice" and "Bị cắt" in ev.get("text", ""):
                            cut = True
                            continue  # luot 2 se viet lai, khong bao loi cho ban nhap
                        if ev["type"] == "usage":
                            u1 = ev
                            ev = {**ev, "type": "usage1", "secs": round(time.time() - t0, 1)}
                        else:
                            ev = {**ev, "type": rename.get(ev["type"], ev["type"])}
                        emit(ev)
                    if not draft.strip():
                        raise RuntimeError("Lượt nháp trả về rỗng, không có gì để soát.")
                    char = ((req.get("card") or {}).get("data") or {}).get("name") or "Assistant"
                    uname = req.get("user") or "User"
                    instruction = rewrite_instruction(draft, char, uname)
                    if o.get("mode") == "gate":
                        # Cham ban nhap bang model Decisions; dat thi xuat luon, truot thi chi sua dung loi bi bat
                        hist = req.get("history", [])
                        user_msg = next((m["content"] for m in reversed(hist) if m["role"] == "user"), "")
                        prev = next((m["content"] for m in reversed(hist[:-1]) if m["role"] == "assistant"), "")
                        jr = judge.judge(env("OPENROUTER_API_KEY"), o.get("judge_model") or judge.JUDGE_MODELS[0],
                                         prev, user_msg, draft, char, uname, float(o.get("judge_threshold", 0.8)))
                        if cut:
                            jr["passed"] = False
                            jr["failed"] = jr.get("failed", []) + ["bi_cat"]
                        jr["labels"] = {k: v["label"] for k, v in judge.CRITERIA.items()} | {"bi_cat": "bị cắt cụt"}
                        emit({"type": "judge", **jr})
                        jcost = jr.get("cost") or 0
                        if jr.get("passed"):
                            emit({"type": "content", "text": draft})
                            emit({**u1, "type": "usage", "secs": round(time.time() - t0, 1), "passes": 1,
                                  "cost": (u1.get("cost") or 0) + jcost if u1.get("cost") is not None else None,
                                  "judge_cost": jcost, "gate": "pass"})
                            emit({"type": "done"})
                            return
                        if not jr.get("error"):
                            instruction = judge.fix_instruction(draft, [k for k in jr["failed"] if k in judge.CRITERIA],
                                                                jr["probs"], char, uname)
                        u1 = {**u1, "cost": (u1.get("cost") or 0) + jcost if u1.get("cost") is not None else None}
                    # Luot 2: viet lai (che do rewrite: checklist chung; che do gate: chi sua loi bi bat)
                    msgs2 = msgs + [{"role": "system", "content": instruction}]
                    # luot viet lai suy nghi nhieu hon (soat + viet) -> nhan doi han muc de khong bi cat cut
                    o2 = {**o, "model": o.get("rewrite_model") or o["model"],
                          "max_tokens": int(o.get("max_tokens", 1500)) * 2}
                    t1 = time.time()
                    for ev in gen(msgs2, o2):
                        if ev["type"] in ("content", "reasoning") and first is None:
                            first = time.time() - t1
                        if ev["type"] == "usage":
                            ev = {**ev, "secs": round(time.time() - t0, 1), "ttft": round(first, 1) if first else None,
                                  "pass1": {k: u1.get(k) for k in ("prompt_tokens", "completion_tokens", "reasoning_tokens", "cost")}}
                            for k in ("prompt_tokens", "completion_tokens", "reasoning_tokens", "cost"):
                                if isinstance(u1.get(k), (int, float)) and isinstance(ev.get(k), (int, float)):
                                    ev[k] = ev[k] + u1[k]
                            ev["passes"] = 2
                            if o.get("mode") == "gate":
                                ev["gate"] = "rewrite"
                        emit(ev)
                else:
                    for ev in gen(msgs, o):
                        if ev["type"] in ("content", "reasoning") and first is None:
                            first = time.time() - t0
                        if ev["type"] == "usage":
                            ev["secs"] = round(time.time() - t0, 1)
                            ev["ttft"] = round(first, 1) if first else None
                        emit(ev)
            except (BrokenPipeError, ConnectionResetError):
                return
            except Exception as e:
                _log_turn_error(req.get("session_id"), "/api/chat", o, e)
                try:
                    emit({"type": "error", "text": str(e)})
                except Exception:
                    return
            try:
                emit({"type": "done"})
            except Exception:
                pass
            return
        self.send_error(404)

    def _handle_db_get(self, path_only):
        qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        try:
            if path_only == "/api/db/sessions":
                mode = (qs.get("mode") or [None])[0] or None
                self._json({"sessions": db.list_sessions(mode=mode)})
            elif path_only == "/api/db/session":
                sid = (qs.get("id") or [""])[0]
                sess = db.get_session(sid)
                if not sess:
                    self._json({"error": "Không tìm thấy phiên lưu"}, 404)
                else:
                    self._json({"session": sess})
            elif path_only == "/api/db/settings":
                scope = (qs.get("scope") or ["single"])[0]
                self._json({"data": db.get_settings(scope)})
            elif path_only == "/api/db/lorebooks":
                scope = (qs.get("scope") or ["single"])[0]
                self._json({"books": db.get_lorebooks(scope)})
            elif path_only == "/api/db/editor":
                wid = (qs.get("id") or ["current"])[0]
                self._json({"draft": db.get_editor_world(wid)})
            else:
                self.send_error(404)
        except Exception as e:
            self._json({"error": str(e)}, 500)

    def _handle_db_post(self, path_only):
        try:
            req = json.loads(self._body().decode("utf-8-sig") or "{}")
            if path_only == "/api/db/session":
                self._json(
                    db.upsert_session(
                        req.get("id") or "",
                        req.get("mode") or "single",
                        req.get("title") or "",
                        req.get("pack"),
                        req.get("state") or {},
                        req.get("history") or [],
                    )
                )
            elif path_only == "/api/db/session/rename":
                res = db.rename_session(req.get("id") or "", req.get("title") or "")
                if not res:
                    self._json({"error": "Không tìm thấy phiên lưu hoặc tên trống"}, 404)
                else:
                    self._json(res)
            elif path_only == "/api/db/session/delete":
                sid = req.get("id") or ""
                self._json({"ok": db.delete_session(sid), "id": sid})
            elif path_only == "/api/db/settings":
                self._json(db.save_settings(req.get("scope") or "single", req.get("data") or {}))
            elif path_only == "/api/db/lorebooks":
                self._json(db.save_lorebooks(req.get("scope") or "single", req.get("books") or []))
            elif path_only == "/api/db/editor":
                self._json(db.save_editor_world(req.get("world") or {}, world_id=req.get("id") or "current"))
            else:
                self.send_error(404)
        except Exception as e:
            self._json({"error": str(e)}, 400)


def main():
    for s in (sys.stdout, sys.stderr):  # console Windows (cp1252) khong in duoc tieng Viet
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=7861)
    ap.add_argument("--host", default="127.0.0.1",
                    help="Dia chi bind. Mac dinh 127.0.0.1 (chi may nay); 0.0.0.0 = moi giao dien; hoac IP Tailscale")
    ap.add_argument("--listen", action="store_true", help="Tuong duong --host 0.0.0.0")
    ap.add_argument("--env-file", metavar="PATH", help="Duong dan den file .env")
    a = ap.parse_args()
    if a.env_file is not None:
        env_path = os.path.abspath(os.path.expanduser(a.env_file))
        if not os.path.isfile(env_path):
            ap.error("--env-file phai tro den mot file hien co")
        ENV_PATHS[:] = [env_path]
    host = "0.0.0.0" if a.listen else a.host
    db.init_db()
    srv = ThreadingHTTPServer((host, a.port), Handler)
    if host not in ("127.0.0.1", "localhost"):
        print(f"[CANH BAO] Dang lang nghe tren {host}: server KHONG co dang nhap, ai vao duoc se dung duoc API key cua ban. "
              f"Chi nen mo qua Tailscale.", flush=True)
    print(f"RP Lab: http://{'127.0.0.1' if host == '0.0.0.0' else host}:{a.port}  (Ctrl+C để dừng)", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
