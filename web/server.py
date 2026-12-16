"""RP Lab — web HTTP server and SSE streaming API (OpenRouter / agy-byom / OpenAI-compatible / Google / Vertex).

  py -3 web/server.py            -> http://127.0.0.1:7861
  py -3 web/server.py --port 8000
"""
import argparse, base64, contextvars, copy, json, os, socket, struct, sys, threading, time, urllib.error, urllib.parse, urllib.request, uuid
from contextlib import nullcontext
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(HERE)
PAGES_DIR = os.path.join(HERE, "pages")
STATIC_DIR = os.path.join(HERE, "static")
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from rplab import schemas as rpformat  # noqa: E402
from rplab.domains import living_world as v3_living, presence as v3_presence, relocate as v3_relocate  # noqa: E402
from rplab.epistemic import (  # noqa: E402
    embeddings as v3_embeddings,
    lore,
    lorebook as lore4,
    memory as v3_memory,
    projection as v3_epistemic,
    scenes as v3_scenes,
)
from rplab.pipeline import (  # noqa: E402
    commands,
    director_commands,
    group,
    judge,
    decision_rounds as v3_decision_rounds,
    director as v3_director,
    memory_atoms as v3_memory_atoms,
    offscreen as v3_offscreen,
    orchestrator as turn_pipeline,
    request_budget as rb,
    stage1_logic as v3_stage1,
    translator,
    v3_pipeline,
    writer as turn_writer,
)
from rplab.providers import llm, spend  # noqa: E402
from rplab.storage import db, prompts, timeline as v3_timeline, vault_ctx  # noqa: E402

ENV_PATHS = [os.path.join(ROOT_DIR, "..", ".env"), os.path.join(ROOT_DIR, ".env"), os.path.join(HERE, ".env")]
DEFAULT_AGY_BYOM_URL = llm.DEFAULT_AGY_BYOM_URL
SUMMARY_LOCK = threading.Lock()
SUMMARY_JOBS = {}  # session_key -> {running, done, end, header, body_text, arc_text, cost, error}
CONSOLIDATION_LOCK = threading.Lock()
CONSOLIDATION_JOBS = {}  # session_key -> {running, done, end, scene_capsules, arc_summaries, error}
ATOM_LOCK = threading.Lock()
ATOM_JOBS = {}  # session_key -> {running, done, status, atoms, error}
OFFSCREEN_LOCK = threading.Lock()
OFFSCREEN_JOBS = {}  # session_key -> {running, done, result | error}: the hourly off-screen life pulse
ERROR_LOG_LOCK = threading.Lock()
# Turns the player stopped. The server keeps running a turn after its stream drops (a phone that
# backgrounds the app), so a stop has to be said explicitly: the turn ends at its next event and
# never commits.
CANCEL_LOCK = threading.Lock()
CANCELLED_TURNS: dict[str, float] = {}


class TurnCancelled(ConnectionResetError):
    """The player stopped this turn; handled like a dropped connection (nothing is saved)."""


def cancel_turn(request_id: str) -> None:
    with CANCEL_LOCK:
        now = time.time()
        for rid in [r for r, t in CANCELLED_TURNS.items() if now - t > 900]:
            CANCELLED_TURNS.pop(rid, None)
        CANCELLED_TURNS[request_id] = now


def turn_cancelled(request_id: str | None) -> bool:
    if not request_id:
        return False
    with CANCEL_LOCK:
        return request_id in CANCELLED_TURNS

_STATIC_MIME = {
    ".js": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
}

_InlineThoughtSplitter = llm._InlineThoughtSplitter
is_gemini_provider = llm.is_gemini_provider
sse_lines = llm.sse_lines
effective_writer_options = llm.effective_writer_options
build_openai_body = llm.build_openai_body
to_gemini = llm.to_gemini
_DECISION_PINNED = llm._DECISION_PINNED


def env(name):
    override = vault_ctx.env_override(name)  # V4: a vault only sees its own API keys
    if override is not None:
        return override
    if os.environ.get(name):
        return os.environ[name]
    for p in ENV_PATHS:
        if os.path.exists(p):
            with open(p, encoding="utf-8") as env_file:
                for line in env_file:
                    if line.strip().startswith(name + "="):
                        return line.split("=", 1)[1].strip()
    return ""


def agy_byom_base_url(o=None):
    return llm.agy_byom_base_url(o, env_fn=env)


def open_stream(url, body, headers):
    return llm.open_stream(url, body, headers)


def stream_openai(msgs, o):
    return llm.stream_openai(msgs, o, env_fn=env, open_stream_fn=open_stream)


def stream_gemini(msgs, o):
    return llm.stream_gemini(msgs, o, env_fn=env, open_stream_fn=open_stream)


def stream_fn_for(provider):
    return stream_gemini if is_gemini_provider(provider) else stream_openai


def list_models_detailed(provider, base_url=""):
    return llm.list_models_detailed(provider, base_url=base_url, env_fn=env, judge_models=judge.JUDGE_MODELS)


def list_models(provider, base_url=""):
    return list_models_detailed(provider, base_url=base_url)["models"]


def _attach_extract_env(extract_model, o=None):
    return llm._attach_extract_env(extract_model, o=o, env_fn=env)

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


LORE4_SCOPE = "lore4"


def relocate_session(session_id, revision):
    """Map refresh: a cheap LLM puts everyone back where the recent chat says they are."""
    row = db.get_session(session_id) if isinstance(session_id, str) else None
    state = (row or {}).get("state") or {}
    if not row or state.get("simulation_enabled") is not True:
        raise db.DeleteSessionNotFound("Không tìm thấy phiên mô phỏng nhóm.")
    if type(revision) is not int or state.get("simulation_revision") != revision:
        raise db.DeleteRevisionConflict("Phiên đã thay đổi. Hãy tải lại.")
    key = env("OPENROUTER_API_KEY")
    if not key:
        raise ValueError("Chưa có khóa OpenRouter để gọi DeepSeek.")
    spec = {"provider": "openrouter", "model": v3_relocate.MODEL, "api_key": key}
    ask = lambda system, user: group.extract_json(key, spec, system, user, max_tokens=1200, reasoning="off")
    new_state, changed, cost = v3_relocate.relocate(row.get("pack") or {}, state, row.get("history") or [], ask)
    if changed:
        new_state = db.update_background_state(session_id, revision, new_state)
    return {"ok": True, "state": new_state if changed else state, "moves": changed, "cost": round(cost, 7)}


def turn_lorebooks(req):
    """Lorebook cho mot luot: sach client gui (giao dien cu) + lorebook V4 luu trong vault khi req['lore4']."""
    books = [b for b in (req.get("lorebooks") or []) if isinstance(b, dict) and b.get("enabled", True)]
    if req.get("lore4"):
        books += [b for b in db.get_lorebooks(LORE4_SCOPE) if b.get("enabled", True)]
    return books


def lore4_list():
    return {"books": db.get_lorebooks(LORE4_SCOPE)}


def lore4_import(obj):
    """Nhap 1 file rplab-lore-1. Trung ten -> thay the sach cu (giu trang thai bat/tat)."""
    book, errors, warnings = lore4.parse_book(obj)
    if errors:
        return {"ok": False, "errors": errors, "warnings": warnings}
    books = db.get_lorebooks(LORE4_SCOPE)
    old = next((b for b in books if b.get("id") == book["id"]), None)
    if old is not None:
        book["enabled"] = old.get("enabled", True)
        books = [book if b.get("id") == book["id"] else b for b in books]
    else:
        books.append(book)
    db.save_lorebooks(LORE4_SCOPE, books)
    return {"ok": True, "replaced": old is not None, "book": book, "warnings": warnings, **lore4_list()}


def lore4_update(req):
    """Bat/tat hoac xoa 1 lorebook V4."""
    books = db.get_lorebooks(LORE4_SCOPE)
    bid = req.get("id")
    if req.get("delete"):
        books = [b for b in books if b.get("id") != bid]
    else:
        for b in books:
            if b.get("id") == bid and "enabled" in req:
                b["enabled"] = bool(req["enabled"])
    db.save_lorebooks(LORE4_SCOPE, books)
    return {"ok": True, **lore4_list()}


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
def _writer_streams():
    return {
        "openai": stream_openai,
        "gemini": stream_gemini,
        "has_gemini_key": bool(env("GEMINI_API_KEY")),
        "agy_byom_url": agy_byom_base_url(),
    }



def _reply_target(pack, history, raw):
    """The character message the player is quoting: {turn_id, speaker, excerpt}, or None when it is not in history."""
    if not isinstance(raw, dict):
        return None
    tid = raw.get("turn_id")
    msg = next((m for m in reversed(history or []) if m.get("turn_id") == tid and m.get("speaker") != "user"), None)
    if msg is None or msg.get("speaker") not in (pack.get("characters") or {}):
        return None
    text = " ".join(str(msg.get("content") or "").split())
    return {"turn_id": tid, "speaker": msg["speaker"], "excerpt": text[:180] + ("…" if len(text) > 180 else "")}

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
            spend.set_purpose("summary")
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

        t = threading.Thread(target=contextvars.copy_context().run, args=(worker,), daemon=True)
        t.start()
        return job_id

    def _spawn_memory_atoms(self, session_key, pack, state, history, key, extract_model):
        """Atomize freshly committed messages in the background (off the per-turn budget)."""
        if not session_key or not group.has_extract_auth(key, extract_model):
            return None
        with ATOM_LOCK:
            cur = ATOM_JOBS.get(session_key)
            if cur and cur.get("running"):
                return None  # the next commit picks up whatever this run leaves pending
            ATOM_JOBS[session_key] = {"running": True, "done": False}

        pack_cp = copy.deepcopy(pack)
        state_cp = copy.deepcopy(state)
        hist_cp = copy.deepcopy(history)

        def worker():
            spend.set_purpose("memory_atoms")
            try:
                ext_fn = lambda sys_p, u_txt: group.extract_json(
                    key, extract_model, sys_p, u_txt, max_tokens=1600, reasoning="off",
                )
                res = v3_memory_atoms.run_atomize_job(session_key, pack_cp, state_cp, hist_cp, ext_fn)
                with ATOM_LOCK:
                    ATOM_JOBS[session_key] = {"running": False, "done": True, **res}
            except Exception as err:
                with ATOM_LOCK:
                    ATOM_JOBS[session_key] = {"running": False, "done": True, "status": "error", "error": str(err)}
                print(f"Memory atomization failed ({type(err).__name__}).", file=sys.stderr)

        threading.Thread(target=contextvars.copy_context().run, args=(worker,), daemon=True).start()
        return True

    def _spawn_offscreen(self, session_key, pack, state, history, key, extract_model):
        """Once per story hour: one background Logic-model call for everyone away from the player."""
        if not session_key or not group.has_extract_auth(key, extract_model) or not v3_offscreen.due(pack, state):
            return None
        with OFFSCREEN_LOCK:
            cur = OFFSCREEN_JOBS.get(session_key)
            if cur and (cur.get("running") or (cur.get("done") and not cur.get("applied"))):
                return None
            OFFSCREEN_JOBS[session_key] = {"running": True, "done": False}
        pack_cp, state_cp, hist_cp = copy.deepcopy(pack), copy.deepcopy(state), copy.deepcopy(history)

        def worker():
            spend.set_purpose("offscreen")
            try:
                ext_fn = lambda sys_p, u_txt: group.extract_json(
                    key, extract_model, sys_p, u_txt, max_tokens=1500, reasoning="off",
                )
                res = v3_offscreen.run(pack_cp, state_cp, hist_cp, ext_fn)
                with OFFSCREEN_LOCK:
                    OFFSCREEN_JOBS[session_key] = {"running": False, "done": True, "result": res}
            except Exception as err:
                with OFFSCREEN_LOCK:
                    OFFSCREEN_JOBS[session_key] = {"running": False, "done": True, "applied": True, "error": str(err)}
                print(f"Off-screen pulse failed ({type(err).__name__}).", file=sys.stderr)

        threading.Thread(target=contextvars.copy_context().run, args=(worker,), daemon=True).start()
        return True

    def _spawn_v3_consolidation(self, session_key, pack, state, history, key, extract_model, end_index, reason, *, persist_db=True):
        with CONSOLIDATION_LOCK:
            cur = CONSOLIDATION_JOBS.get(session_key)
            if cur and cur.get("running"):
                return None
            job_id = f"v3_{session_key}_{end_index}_{int(time.time())}"
            CONSOLIDATION_JOBS[session_key] = {"running": True, "done": False, "job_id": job_id, "end": end_index}

        pack_cp = copy.deepcopy(pack)
        state_cp = copy.deepcopy(state)
        hist_cp = copy.deepcopy(history)

        def worker():
            spend.set_purpose("scene_summary")
            try:
                ext_fn = None
                if group.has_extract_auth(key, extract_model):
                    ext_fn = lambda sys_p, u_txt: group.extract_json(
                        key, extract_model, sys_p, u_txt, max_tokens=700, reasoning="off",
                    )
                res = v3_scenes.consolidate_scene_with_llm(
                    pack_cp, state_cp, hist_cp, extract_fn=ext_fn, end_index=end_index, reason=reason,
                )
                prefix_hash = db.history_fingerprint(hist_cp, end_index)
                patch = {
                    "summarized_upto": res.get("summarized_upto", end_index),
                    "scene_capsules": copy.deepcopy(state_cp.get("scene_capsules") or []),
                    "arc_summaries": copy.deepcopy(state_cp.get("arc_summaries") or []),
                    "closed_scene": True,
                    "prefix_hash": prefix_hash,
                }
                if persist_db and session_key:
                    db.merge_v3_consolidation(session_key, patch)
                with CONSOLIDATION_LOCK:
                    CONSOLIDATION_JOBS[session_key] = {
                        "running": False,
                        "done": True,
                        "job_id": job_id,
                        "prefix_hash": prefix_hash,
                        "summarized_upto": patch["summarized_upto"],
                        "scene_capsules": patch["scene_capsules"],
                        "arc_summaries": patch["arc_summaries"],
                        "cost": res.get("cost", 0.0),
                    }
            except Exception as err:
                with CONSOLIDATION_LOCK:
                    CONSOLIDATION_JOBS[session_key] = {"running": False, "done": True, "job_id": job_id, "error": str(err)}

        t = threading.Thread(target=contextvars.copy_context().run, args=(worker,), daemon=True)
        t.start()
        return job_id

    def _group_turn(self, req, *, emit_callback=None):
        """1 luot group chat (V2 hoac V3 simulation). Stream SSE hoac tra ve qua emit_callback."""
        raw_pack = req["pack"]
        pack = raw_pack if raw_pack.get("format") == "world-v2" else rpformat.load_world(raw_pack)[0]
        state = group.ensure_v2_state(pack, dict(req.get("state") or {}))
        sim = state.get("simulation_enabled") is True
        if sim:
            state = v3_presence.ensure_v3_state(pack, state)
        session_id = (req.get("session_id") or "").strip()
        request_id = (req.get("request_id") or "").strip()
        session_row = db.get_session(session_id) if (sim and session_id) else None
        db_is_sim = bool(session_row and (session_row.get("state") or {}).get("simulation_enabled") is True)
        regen = req.get("regenerate_index")
        if sim and session_row and regen is None:
            db_state = session_row.get("state") or {}
            if db_state.get("simulation_enabled") is True:
                state["three_request_mode"] = db_state.get("three_request_mode") is True if "three_request_mode" not in (req.get("state") or {}) else state.get("three_request_mode") is True
                if int(db_state.get("summarized_upto") or 0) >= int(state.get("summarized_upto") or 0):
                    if db_state.get("scene_capsules") or int(db_state.get("summarized_upto") or 0) > int(state.get("summarized_upto") or 0):
                        state["summarized_upto"] = int(db_state.get("summarized_upto") or 0)
                        state["scene_capsules"] = copy.deepcopy(db_state.get("scene_capsules") or [])
                        state["arc_summaries"] = copy.deepcopy(db_state.get("arc_summaries") or [])

        o = req.get("options", {})
        budget_on = sim and (state.get("three_request_mode") is True)
        if budget_on:
            o = {
                **o, "gate": False, "translate_enabled": False, "fallback_enabled": False,
                "or_fallbacks": False,
            }
        lorebooks = turn_lorebooks(req)
        history = group.rp_history(req.get("history", []))
        if sim:
            v3_epistemic.sanitize_legacy_history_witnesses(pack, state, history)
        history_before = copy.deepcopy(history)
        state_before = copy.deepcopy(state)
        user_input = (req.get("user_msg") or "").strip()
        if user_input and commands.OOC_INLINE_RE.match(user_input):
            self._group_command({**req, "command": commands.normalize_ooc_input(user_input)})
            return
        if user_input:
            next_tid = (max([int(m.get("turn_id") or 0) for m in history] + [0]) + 1) if history else 1
            history.append({"speaker": "user", "content": user_input, "turn_id": next_tid})

        key = env("OPENROUTER_API_KEY")
        session_key = session_id or pack.get("id") or "default"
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
            if turn_cancelled(request_id):
                raise TurnCancelled(request_id)
            if emit_callback is not None:
                emit_callback(ev)
                return
            self.wfile.write(("data: " + json.dumps(ev, ensure_ascii=False) + "\n\n").encode())
            self.wfile.flush()

        if regen is not None and (not db_is_sim or not request_id):
            emit({"type": "error", "text": "Cần lưu phiên V3 trước khi tạo lại."})
            emit({"type": "done"})
            return

        # Idempotent replay check for committed V3 simulation turns
        revision = state.get("simulation_revision")
        if sim and db_is_sim and request_id:
            if isinstance(revision, int) and not isinstance(revision, bool):
                try:
                    cached_commit = db.check_simulation_turn(session_id, request_id, revision)
                    if cached_commit is not None:
                        emit({**cached_commit, "type": "commit"})
                        emit({"type": "done"})
                        return
                except ValueError as conflict_err:
                    emit({"type": "error", "text": str(conflict_err), "error_kind": "conflict"})
                    emit({"type": "done"})
                    return

        t0, extra_cost = time.time(), 0.0
        snapshot = None
        try:
            if regen is not None:
                saved = session_row["history"]
                if type(revision) is not int or revision != session_row["state"].get("simulation_revision"):
                    raise ValueError("Phiên đã thay đổi. Hãy tải lại trước khi tạo lại.")
                if type(regen) is not int or not 0 <= regen < len(saved):
                    raise ValueError("Không tìm thấy tin cần tạo lại.")
                old = saved[regen]
                if old.get("speaker") not in pack["characters"]:
                    raise ValueError("Chỉ tạo lại được phản hồi của nhân vật.")
                snapshot = db.turn_snapshot(session_id, old)
                replay = {}
                if not old.get("snapshot_id") and old.get("turn_id") is not None:
                    # Older builds trimmed stateBefore after 18 messages, but X-Ray kept replay inputs.
                    trace = prompts.load_trace(session_id, old["turn_id"]) or {}
                    if trace.get("speaker") == old["speaker"]:
                        ctx = trace.get("replay_ctx") or {}
                        expected = [(m.get("speaker"), m.get("content")) for m in ctx.get("history_before") or []]
                        if ctx.get("user_msg"):
                            expected.append(("user", ctx["user_msg"]))
                        actual = [(m.get("speaker"), m.get("content")) for m in group.rp_history(saved[:regen])]
                        if expected == actual:
                            replay = ctx
                            snapshot = snapshot or ctx.get("state_before")
                if not snapshot:
                    raise ValueError("Tin cũ thiếu bản lưu trạng thái trước lượt. Lịch sử vẫn được giữ nguyên.")
                state = v3_presence.ensure_v3_state(pack, copy.deepcopy(snapshot))
                state["simulation_revision"] = revision
                history = [
                    {
                        k: copy.deepcopy(m[k])
                        for k in ("speaker", "turn_id", "content", "channel_type", "delivery_state", "events", "witnesses", "observers", "reply_to")
                        if k in m
                    }
                    for m in group.rp_history(saved[:regen])
                ]
                user_input = ""
                channel_override = old.get("channel_override") or replay.get("channel_override") or "auto"
                if history and history[-1]["speaker"] == "user":
                    # Replay the paired input once, from its pre-input snapshot.
                    user_input = history[-1]["content"]
                req = {**req, "force_speaker": old["speaker"]}
                state_before = copy.deepcopy(state)
                history_before = copy.deepcopy(history[:-1] if user_input else history)

            def persist_turn(payload):
                if turn_cancelled(request_id):
                    raise TurnCancelled(request_id)
                rev = int(state_before.get("simulation_revision") or 0)
                payload["turn"]["channel_override"] = channel_override
                if regen is None:
                    return db.commit_simulation_turn(session_id, request_id, rev, payload, user_input)
                result, cutoff = db.commit_regenerated_turn(
                    session_id, request_id, rev, regen, payload, snapshot, session_id,
                )
                if cutoff is not None:
                    prompts.forget_trace_suffix(session_id, cutoff)
                return result

            decision_rounds = v3_decision_rounds.Planner(o).max_rounds if sim else 1
            with (rb.turn(decision_rounds=decision_rounds) if budget_on else nullcontext()):
                budget = rb.current()
                merged_job = None
                if not sim:
                    with SUMMARY_LOCK:
                        job = SUMMARY_JOBS.get(session_key)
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
                else:
                    v3_job = None
                    with CONSOLIDATION_LOCK:
                        job = CONSOLIDATION_JOBS.get(session_key)
                        if job and job.get("done") and not job.get("error"):
                            v3_job = job
                    if (
                        v3_job
                        and int(v3_job.get("summarized_upto") or 0) > int(state.get("summarized_upto") or 0)
                        and v3_job.get("prefix_hash") == db.history_fingerprint(history_before, v3_job["summarized_upto"])
                    ):
                        state["summarized_upto"] = int(v3_job["summarized_upto"])
                        state["scene_capsules"] = copy.deepcopy(v3_job.get("scene_capsules") or [])
                        state["arc_summaries"] = copy.deepcopy(v3_job.get("arc_summaries") or [])
                    v3_scenes.expire_stale_memory(pack, state, current_turn=len(history), closed_scene=False)
                    # The off-screen pulse finished in the background: everyone away moves on now.
                    with OFFSCREEN_LOCK:
                        off_job = OFFSCREEN_JOBS.get(session_key)
                        if off_job and off_job.get("done") and not off_job.get("applied"):
                            off_job["applied"] = True
                        else:
                            off_job = None
                    if off_job and off_job.get("result"):
                        v3_offscreen.apply(pack, state, off_job["result"])
                        extra_cost += float(off_job["result"].get("cost") or 0)
                        emit({"type": "state", "state": state, "info": {"offscreen_pulse": True}})

                prev_loc = (state.get("entities") or {}).get("user", {}).get("location_id")
                prev_day = (state.get("clock") or {}).get("day")

                if user_input and regen is None:
                    reply_to = _reply_target(pack, history[:-1], req.get("reply_to"))
                    if reply_to:
                        history[-1]["reply_to"] = reply_to
                        if not req.get("force_speaker"):
                            # Quoting a character's message names who answers next.
                            req = {**req, "force_speaker": reply_to["speaker"],
                                   "force_reason": f"người chơi trả lời trích dẫn tin của {reply_to['speaker']}"}
                if sim and db_is_sim:
                    levels = db.reactions_for(session_id, history)
                    for m in history:
                        if m.get("turn_id") in levels and m.get("speaker") != "user":
                            m["reaction"] = levels[m["turn_id"]]
                emit({"type": "phase", "phase": "1", "label": "Pha 1: Đang phân tích & định tuyến..."})
                group_mode = "scene" if (not sim and o.get("group_mode") == "scene") else "single"
                embedder = v3_pipeline.make_embedder(key, o, db_path=db.DB_PATH) if sim else None
                cam_loc = (req.get("camera_location") or "").strip() or None
                dir_note = (req.get("director_note") or "").strip() or None
                dec, state, routing_cost = turn_pipeline.route_turn(
                    key, dmodel, extract_model, pack, state, history,
                    source=turn_source, channel_override=channel_override, mode=group_mode,
                    force=req.get("force_speaker"), reason=req.get("force_reason"),
                    new_user_turn=bool(user_input),
                    **({"options": o, "session_id": session_key, "db_path": db.DB_PATH, "embedder": embedder,
                        "camera_location": cam_loc, "director_note": dir_note} if sim else {}),
                )
                extra_cost += routing_cost
                embed_cost_counted = float((((dec.get("v3_meta") or {}).get("costs") or {}).get("embed")) or 0.0) if sim else 0.0
                if turn_source == "user":
                    emit({"type": "state", "state": state, "info": {"pre_render": True}})

                dec_public = {k: v for k, v in dec.items() if k not in ("decision_trace", "_v3_query_vec", "_script_beat")}
                emit({"type": "director", **dec_public})
                if sim:
                    step_now = dec.get("_script_beat")
                    q_ev = v3_director.queue_event(state, active=step_now["index"] if step_now else None)
                    if q_ev:
                        emit(q_ev)

                if sim and dec.get("reaction_action") == "silent":
                    turn_result, final_state = v3_pipeline.commit_v3_npc_reply(
                        pack, state, history, dec, "", session_id=session_key, embedder=None,
                    )
                    embed_total = float(getattr(embedder, "total_cost", 0.0) or 0.0) if embedder is not None else 0.0
                    extra_cost += max(0.0, embed_total - embed_cost_counted)
                    vm_costs = ((dec.get("v3_meta") or {}).get("costs") or {})
                    cost_breakdown = {
                        "logic": round(float(vm_costs.get("logic") or 0.0), 7),
                        "decision": round(float(vm_costs.get("decision") or 0.0) + float(turn_result.get("post_location_cost") or 0.0), 7),
                        "embed": round(embed_total, 7),
                        "writer": 0.0,
                        "gate": 0.0,
                        "translate": 0.0,
                    }
                    if isinstance(dec.get("v3_meta"), dict):
                        dec["v3_meta"]["costs"] = cost_breakdown
                        dec["v3_meta"]["embedding"] = embedder.usage_summary() if embedder is not None else None
                    if user_input and history:
                        turn_result["user_channel_type"] = history[-1].get("channel_type")
                        turn_result["user_channel_types"] = list(history[-1].get("channel_types") or [])
                        turn_result["user_delivery_state"] = history[-1].get("delivery_state")
                        if history[-1].get("reply_to"):
                            turn_result["user_reply_to"] = copy.deepcopy(history[-1]["reply_to"])
                        turn_result["user_witnesses"] = list(history[-1].get("witnesses") or [])
                        turn_result["user_events"] = list(history[-1].get("events") or [])
                    if budget:
                        turn_result["request_budget"] = budget.report()
                    history.append({
                        k: v for k, v in turn_result.items()
                        if k not in (
                            "speaker_name",
                            "user_witnesses",
                            "user_events",
                            "user_channel_type",
                            "user_channel_types",
                            "user_delivery_state",
                            "user_reply_to",
                        )
                    })
                    emit({"type": "turn", **turn_result})
                    sinfo = {"next_speaker": None, "silent": True}
                    commit_payload = {"type": "commit", "state": final_state, "info": sinfo, "turn": turn_result}
                    if db_is_sim and request_id:
                        commit_payload = persist_turn(commit_payload)
                        final_state = commit_payload["state"]
                    emit({"type": "state", "state": final_state, "info": sinfo})
                    emit({**commit_payload, "type": "commit"})
                    emit({"type": "phase", "phase": "done", "label": ""})
                    emit({
                        "secs": round(time.time() - t0, 1),
                        "extra_cost": round(extra_cost, 7),
                        "cost": round(extra_cost, 7),
                        "cost_breakdown": cost_breakdown,
                        **({"embedding": embedder.usage_summary()} if embedder is not None else {}),
                        "type": "usage",
                        **({"request_budget": budget.report()} if budget else {}),
                    })
                    emit({"type": "done"})
                    return

                emit({"type": "phase", "phase": "2", "label": "Pha 2: Đang biên dịch ngữ cảnh 4 Zone..."})
                msgs, active_lore, lore_log, lore_tokens, use_trans = turn_pipeline.compile_turn(
                    pack, state, history, dec, lorebooks, o,
                    **({"session_id": session_key, "embedder": embedder} if sim else {}),
                )
                if lorebooks:
                    emit({"type": "lore", "entries": lore_log, "tokens": lore_tokens})
                zones_info = prompts.split_4zones(msgs)
                gen = stream_fn_for(o.get("provider"))
                o = effective_writer_options(o)
                if budget:
                    rendered = turn_writer.render_budget_turn(pack, state, dec, o, gen, msgs, _writer_streams(), emit)
                else:
                    rendered = turn_writer.render_turn(
                        key, pack, state, history, dec, turn_source, o, gen, msgs, active_lore, use_trans, _writer_streams(), emit,
                    )
                text = rendered["text"]
                extra_cost += rendered["cost"]

                if sim:
                    chain_max = int(o.get("chain_max", 2)) if o.get("chain_max") is not None else 2
                    loc_decision_fn = (
                        (lambda st_p, qs: group.DecisionProvider(key, dmodel).ask(st_p, qs))
                        if key else None
                    )
                    turn_result, final_state = v3_pipeline.commit_v3_npc_reply(
                        pack, state, history, dec, text,
                        session_id=session_key, embedder=embedder, chain_max=chain_max,
                        decision_fn=loc_decision_fn,
                    )
                    extra_cost += float(turn_result.get("post_location_cost") or 0.0)
                    embed_total = float(getattr(embedder, "total_cost", 0.0) or 0.0) if embedder is not None else 0.0
                    extra_cost += max(0.0, embed_total - embed_cost_counted)
                    if rendered.get("writer_route"):
                        turn_result["writer_route"] = rendered["writer_route"]
                    if user_input and history:
                        turn_result["user_channel_type"] = history[-1].get("channel_type")
                        turn_result["user_channel_types"] = list(history[-1].get("channel_types") or [])
                        turn_result["user_delivery_state"] = history[-1].get("delivery_state")
                        if history[-1].get("reply_to"):
                            turn_result["user_reply_to"] = copy.deepcopy(history[-1]["reply_to"])
                        turn_result["user_witnesses"] = list(history[-1].get("witnesses") or [])
                        turn_result["user_events"] = list(history[-1].get("events") or [])
                    if budget:
                        turn_result["request_budget"] = budget.report()
                    history.append({
                        k: v for k, v in turn_result.items()
                        if k not in (
                            "speaker_name",
                            "user_witnesses",
                            "user_events",
                            "user_channel_type",
                            "user_channel_types",
                            "user_delivery_state",
                            "user_reply_to",
                        )
                    })
                    v3_scenes.expire_stale_memory(pack, final_state, current_turn=len(history), closed_scene=False)
                    emit({"type": "turn", **turn_result})
                    handoff = turn_result.get("handoff") or {}
                    v3_m = dec.get("v3_meta") or {}
                    turn_moves = list(v3_m.get("entity_moves") or []) + list(turn_result.get("post_reply_moves") or [])
                    sinfo = {
                        "engine": "v3",
                        "next_speaker": handoff.get("next_speaker"),
                        "next_why": handoff.get("next_why"),
                        "next_requested": bool(handoff.get("next_requested")),
                        "collective_all": bool(handoff.get("collective_all")),
                        "scripted": bool(handoff.get("scripted")),
                        **({"step_index": handoff["step_index"]} if "step_index" in handoff else {}),
                        "stop_reason": handoff.get("stop_reason"),
                        "pending_responders": handoff.get("pending_responders") or [],
                        "moves": turn_moves,
                        "occupied_locations": v3_m.get("occupied_locations") or [],
                    }
                    sinfo_trace = None
                    commit_payload = {"type": "commit", "state": final_state, "info": sinfo, "turn": turn_result}
                    if db_is_sim and request_id:
                        commit_payload = persist_turn(commit_payload)
                        final_state = commit_payload["state"]
                    emit({"type": "state", "state": final_state, "info": sinfo})
                    emit({**commit_payload, "type": "commit"})
                    q_ev = v3_director.queue_event(final_state)
                    if q_ev:
                        emit(q_ev)
                    try:
                        due, cons_reason, end_idx = v3_scenes.scene_boundary_due(
                            pack, final_state, history, prev_state=state_before,
                        )
                        if due and end_idx > int(final_state.get("summarized_upto") or 0):
                            self._spawn_v3_consolidation(
                                session_key, pack, final_state, history, key, extract_model, end_idx, cons_reason,
                                persist_db=bool(db_is_sim),
                            )
                    except Exception as e:
                        print(f"V3 consolidation scheduling failed ({type(e).__name__}).", file=sys.stderr)
                    if db_is_sim and o.get("atomize_memory", True) is not False:
                        try:
                            self._spawn_memory_atoms(session_key, pack, final_state, history, key, extract_model)
                        except Exception as e:
                            print(f"Memory atomization scheduling failed ({type(e).__name__}).", file=sys.stderr)
                    if db_is_sim and o.get("offscreen_life", True) is not False:
                        try:
                            self._spawn_offscreen(session_key, pack, final_state, history, key, extract_model)
                        except Exception as e:
                            print(f"Off-screen pulse scheduling failed ({type(e).__name__}).", file=sys.stderr)
                else:
                    turn_ch = (state.get("active_channel") or {}).get("channel_type", "in_person")
                    turn_witnesses = list((state.get("active_channel") or {}).get("participants") or [])
                    ai_turn_id = len(history) + 1
                    turn_result = {
                        "turn_id": ai_turn_id,
                        "speaker": dec["speaker"],
                        "speaker_name": dec["speaker_name"],
                        "content": text.strip(),
                        "channel_type": turn_ch,
                        "witnesses": turn_witnesses,
                        "user_witnesses": turn_witnesses if user_input else None,
                        **({"writer_route": rendered["writer_route"]} if rendered.get("writer_route") else {}),
                    }
                    history.append({k: v for k, v in turn_result.items() if k not in ("speaker_name", "user_witnesses")})
                    emit({"type": "turn", **turn_result})

                    emit({"type": "phase", "phase": "5", "label": "Pha 5: Đang cập nhật hệ quả & bộ nhớ..."})
                    try:
                        new_state, sinfo = group.update_state(
                            key, dmodel, extract_model, pack, state, history,
                            owed=dec.get("owed", []), arriving=dec.get("arriving", []),
                            skip_chain=(group_mode == "scene" or dec["speaker"] == group.SCENE_SPEAKER),
                            turn_source=turn_source,
                        )
                    except Exception as e:
                        raise RuntimeError(f"Không cập nhật được trạng thái: {e}") from e
                    sinfo_trace = sinfo.pop("decision_trace", None)
                    extra_cost += sinfo.get("cost") or 0
                    final_state = new_state
                    emit({"type": "state", "state": new_state, "info": sinfo})
                    emit({"type": "commit", "state": new_state, "info": sinfo, "turn": turn_result})
                    if merged_job:
                        with SUMMARY_LOCK:
                            if SUMMARY_JOBS.get(session_key) is merged_job:
                                SUMMARY_JOBS.pop(session_key, None)
                    try:
                        new_loc = (new_state.get("entities") or {}).get("user", {}).get("location_id")
                        new_day = (new_state.get("clock") or {}).get("day")
                        if group.summary_due(history, new_state, prev_loc=prev_loc, new_loc=new_loc, prev_day=prev_day, new_day=new_day):
                            upto, end = group.summary_range(history, new_state, prev_loc=prev_loc, new_loc=new_loc, prev_day=prev_day, new_day=new_day)
                            if end > upto:
                                self._spawn_async_summary(session_key, pack, new_state, history, o, gen, end, prev_day=prev_day)
                    except Exception as e:
                        print(f"Summary scheduling failed ({type(e).__name__}).", file=sys.stderr)

                ai_turn_id = turn_result["turn_id"]
                turn_ch = turn_result["channel_type"]
                usage = rendered["usage"]
                jr_out, jr2_out = rendered["judge"], rendered["rejudge"]
                trans_meta = rendered["translation"]
                writer_cost = float(usage.get("cost")) if usage.get("cost") is not None else None
                cost_breakdown = None
                if sim:
                    vm_costs = ((dec.get("v3_meta") or {}).get("costs") or {})
                    embed_total = float(getattr(embedder, "total_cost", 0.0) or 0.0) if embedder is not None else 0.0
                    gate_cost = round(float((jr_out or {}).get("cost") or 0.0) + float((jr2_out or {}).get("cost") or 0.0), 7)
                    translate_cost = round(float((trans_meta or {}).get("cost") or 0.0), 7)
                    cost_breakdown = {
                        "logic": round(float(vm_costs.get("logic") or 0.0), 7),
                        "decision": round(float(vm_costs.get("decision") or 0.0) + float(turn_result.get("post_location_cost") or 0.0), 7),
                        "embed": round(embed_total, 7),
                        "writer": round(writer_cost, 7) if writer_cost is not None else None,
                        "gate": gate_cost,
                        "translate": translate_cost,
                    }
                    if isinstance(dec.get("v3_meta"), dict):
                        dec["v3_meta"]["costs"] = cost_breakdown
                        dec["v3_meta"]["embedding"] = embedder.usage_summary() if embedder is not None else None
                total_turn_cost = round((writer_cost or 0.0) + extra_cost, 7) if (writer_cost is not None or extra_cost > 0) else None
                usage_out = {
                    **usage,
                    "secs": round(time.time() - t0, 1),
                    "extra_cost": round(extra_cost, 7),
                    "cost": total_turn_cost,
                    **({"cost_breakdown": cost_breakdown} if cost_breakdown is not None else {}),
                    **({"embedding": embedder.usage_summary()} if sim and embedder is not None else {}),
                    **({"request_budget": budget.report()} if budget else {}),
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
                    **({"v3_meta": dec.get("v3_meta")} if sim and dec.get("v3_meta") else {}),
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
                emit({**usage_out, "type": "usage"})
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception as e:
            _log_turn_error(
                session_key, "/api/group/turn", o, e,
                {"turn_source": turn_source, "user_msg": user_input[:200]},
            )
            kind = "budget" if isinstance(e, rb.BudgetExceeded) else (e.kind if isinstance(e, turn_writer.BudgetWriterError) else "technical")
            try:
                emit({"type": "error", "text": str(e), "error_kind": kind})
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
        state = group.ensure_v2_state(pack, dict(req.get("state") or {}))
        o = req.get("options", {})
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
        """Single-Turn A/B Replay: chay lai 1 luot voi prompt hien tai trong Registry, khong ghi de state/history."""
        raw_pack = req["pack"]
        pack = raw_pack if raw_pack.get("format") == "world-v2" else rpformat.load_world(raw_pack)[0]
        session_id = req.get("session_id") or pack.get("id") or "default"
        turn_id = req.get("turn_id")
        orig_trace = prompts.load_trace(session_id, int(turn_id)) if turn_id is not None else None
        rctx = req.get("replay_ctx") or (orig_trace or {}).get("replay_ctx")
        if not rctx:
            raise RuntimeError("Không tìm thấy ngữ cảnh lưu lại (replay_ctx) cho lượt này.")

        state = group.ensure_v2_state(pack, copy.deepcopy(rctx["state_before"]))
        history = group.rp_history(copy.deepcopy(rctx.get("history_before") or []))
        user_input = (rctx.get("user_msg") or "").strip()
        if user_input:
            history.append({"speaker": "user", "content": user_input, "turn_id": len(history) + 1})

        o = req.get("options", {})
        lorebooks = turn_lorebooks(req)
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
            new_user_turn=bool(user_input), options=o, session_id=session_id, db_path=db.DB_PATH,
        )
        msgs, active_lore, _, _, use_trans = turn_pipeline.compile_turn(pack, state, history, dec, lorebooks, o)
        gen = stream_fn_for(o.get("provider"))
        o = effective_writer_options(o)
        rendered = turn_writer.render_turn(
            key, pack, state, history, dec, turn_source, o, gen, msgs, active_lore, use_trans, _writer_streams(),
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
                "decision_rounds": (dec.get("v3_meta") or {}).get("decision_rounds") or [],
                "appraisals": (dec.get("v3_meta") or {}).get("appraisals") or {},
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
        if path_only in (
            "/", "/index.html", "/group", "/group.html", "/editor", "/editor.html",
            "/prompts", "/prompts.html", "/player", "/player.html", "/quality", "/quality.html",
        ):
            page = (
                "group.html" if path_only.startswith("/group")
                else "editor.html" if path_only.startswith("/editor")
                else "prompts.html" if path_only.startswith("/prompts")
                else "player.html" if path_only.startswith("/player")
                else "quality.html" if path_only.startswith("/quality")
                else "index.html"
            )
            with open(os.path.join(PAGES_DIR, page), "rb") as fh:
                b = fh.read()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)
        elif path_only.startswith("/static/"):
            rel = urllib.parse.unquote(path_only[len("/static/"):]).lstrip("/")
            base_real = os.path.realpath(STATIC_DIR)
            cand = os.path.realpath(os.path.join(STATIC_DIR, rel))
            if not (cand == base_real or cand.startswith(base_real + os.sep)) or not os.path.isfile(cand):
                self.send_error(404)
                return
            ext = os.path.splitext(cand)[1].lower()
            ctype = _STATIC_MIME.get(ext, "application/octet-stream")
            with open(cand, "rb") as fh:
                b = fh.read()
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)
        elif path_only == "/api/group/quality-scenes":
            try:
                with open(os.path.join(ROOT_DIR, "samples", "quality_scenes.json"), encoding="utf-8") as source:
                    self._json(json.load(source))
            except (OSError, ValueError):
                self._json({"error": "Không tải được danh sách cảnh."}, 404)
        elif path_only == "/api/group/player":
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            sid = (qs.get("session") or qs.get("session_id") or [""])[0]
            sess = db.get_session(sid) if sid else None
            if not sess or sess.get("mode") != "group" or (sess.get("state") or {}).get("simulation_enabled") is not True:
                self._json({"error": "Không tìm thấy phiên mô phỏng."}, 404)
            else:
                self._json(v3_timeline.player_view(sess))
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
                "keys": {k: bool(env(k)) for k in ("OPENROUTER_API_KEY", "GEMINI_API_KEY", "VERTEX_API_KEY", "VENICE_API_KEY")},
                "agy_byom": byom_info,
            })
        elif path_only in ("/api/group/sample", "/api/group/sample_world"):
            parsed = urllib.parse.urlparse(self.path)
            qs = urllib.parse.parse_qs(parsed.query)
            world_key = (qs.get("world") or ["hoa_phuong"])[0]
            fname = "dai_hoc_ben_nghe_world.json" if world_key == "ben_nghe" else "hoa_phuong_world.json"
            world = json.load(open(os.path.join(ROOT_DIR, "samples", fname), encoding="utf-8"))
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
                            os.path.join(ROOT_DIR, "samples", "world_sim_card.json")
                            if sample == "world_sim"
                            else os.path.join(ROOT_DIR, "samples", "chars", f"{sample}.json")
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
                state = group.ensure_v2_state(pack, req["state"]) if req.get("state") else rpformat.bootstrap_session(pack)
                cost = 0.0
                force_refresh = bool(req.get("force_refresh", False))
                if req.get("use_llm", True) and (force_refresh or (pack.get("relationships") or {}).get("auto_bootstrap", True)):
                    key = env("OPENROUTER_API_KEY")
                    o = req.get("options") or {}
                    _, ex_spec = turn_pipeline.decision_models(o)
                    ex_spec = _attach_extract_env(ex_spec, o)
                    if group.has_extract_auth(key, ex_spec):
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
                raw_pack = req["pack"]
                pack = raw_pack if raw_pack.get("format") == "world-v2" else rpformat.load_world(raw_pack)[0]
                state = group.ensure_v2_state(pack, dict(req.get("state") or {}))
                history = group.rp_history(req.get("history", []))
                user_input = (req.get("user_msg") or "").strip()
                if user_input:
                    history.append({"speaker": "user", "content": user_input, "turn_id": len(history) + 1})
                o = req.get("options", {})
                lorebooks = turn_lorebooks(req)
                channel_type = req.get("channel_override")
                if channel_type not in group.CHANNEL_TYPES:
                    channel_type = (state.get("active_channel") or {}).get("channel_type", "in_person")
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
                    "director_note": (req.get("director_note") or "").strip()[:600],
                }
                msgs, _, _, _, _ = turn_pipeline.compile_turn(pack, state, history, dec, lorebooks, o)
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
            except Exception as e:
                self._json({"error": str(e)}, 400)
            return
        if self.path == "/api/group/replay":
            try:
                self._json(self._group_replay(json.loads(self._body().decode("utf-8-sig"))))
            except Exception as e:
                self._json({"error": str(e)}, 400)
            return
        if self.path == "/api/group/simulation/create":
            try:
                req = json.loads(self._body().decode("utf-8-sig") or "{}")
                raw_pack = req.get("pack") or {}
                pack = raw_pack if raw_pack.get("format") == "world-v2" else rpformat.load_world(raw_pack)[0]
                base_state = group.ensure_v2_state(pack, copy.deepcopy(req.get("state") or {}))
                v3_state = v3_presence.ensure_v3_state(pack, base_state)
                v3_state["simulation_enabled"] = True
                v3_state["engine_version"] = "v3"
                v3_state["simulation_revision"] = 0
                v3_state["three_request_mode"] = bool(req.get("three_request_mode", False))
                v3_living.ensure_living_world(v3_state)["enabled"] = bool(req.get("living_world_enabled", False))
                v3_state = v3_pipeline.sync_legacy_fields(pack, v3_state)
                sid = (req.get("session_id") or f"simv3_{uuid.uuid4().hex[:10]}").strip()
                title = (req.get("title") or ((pack.get("meta") or {}).get("name") or "Phiên mô phỏng V3")).strip()
                history = group.rp_history(req.get("history") or [])
                db.upsert_session(sid, "group", title, pack, v3_state, history)
                self._json({"ok": True, "session_id": sid, "title": title, "pack": pack, "state": v3_state, "history": history})
            except Exception as e:
                self._json({"error": str(e)}, 400)
            return
        if self.path == "/api/group/simulation/edit":
            try:
                req = json.loads(self._body().decode("utf-8-sig"))
                res = db.edit_simulation_message(
                    req.get("session_id"), req.get("simulation_revision"),
                    req.get("index"), req.get("content"),
                    req.get("trace_session_id") or req.get("session_id"),
                )
                self._json({"ok": True, "state": res["state"], "history": res["history"]})
            except db.DeleteRevisionConflict as e:
                self._json({"error": str(e)}, 409)
            except db.DeleteSessionNotFound as e:
                self._json({"error": str(e)}, 404)
            except Exception as e:
                self._json({"error": str(e)}, 400)
            return
        if self.path == "/api/group/simulation/relocate":
            try:
                req = json.loads(self._body().decode("utf-8-sig"))
                self._json(relocate_session(req.get("session_id"), req.get("simulation_revision")))
            except db.DeleteRevisionConflict as e:
                self._json({"error": str(e)}, 409)
            except db.DeleteSessionNotFound as e:
                self._json({"error": str(e)}, 404)
            except Exception as e:
                self._json({"error": str(e)}, 400)
            return
        if self.path == "/api/group/simulation/script":
            # Stop the running step (it never commits; the script waits at that step) or drop the rest
            # of the script. No revision check: a stop must win over the turn it stops.
            try:
                req = json.loads(self._body().decode("utf-8-sig"))
                action = req.get("action")
                if action not in ("stop", "cancel"):
                    raise ValueError("action phải là stop hoặc cancel.")
                rid = (req.get("request_id") or "").strip()
                if rid:
                    cancel_turn(rid)
                state = db.set_script_queue_status(req.get("session_id") or "", "paused" if action == "stop" else "cancelled")
                self._json({"ok": True, **({"state": state} if state is not None else {})})
            except db.DeleteSessionNotFound as e:
                self._json({"error": str(e)}, 404)
            except Exception as e:
                self._json({"error": str(e)}, 400)
            return
        if self.path == "/api/group/simulation/react":
            try:
                req = json.loads(self._body().decode("utf-8-sig"))
                sess = db.get_session(req.get("session_id") or "")
                if not sess:
                    self._json({"error": "Không tìm thấy phiên lưu"}, 404)
                    return
                tid = req.get("turn_id")
                msg = next((m for m in sess.get("history") or [] if m.get("turn_id") == tid and m.get("speaker") != "user"), None)
                if msg is None or type(tid) is not int:
                    self._json({"error": "Không tìm thấy tin cần thả cảm xúc."}, 404)
                    return
                db.set_reaction(sess["id"], tid, msg.get("content") or "", int(req.get("level") or 0))
                self._json({"ok": True, "reactions": db.reactions_for(sess["id"], sess.get("history") or [])})
            except Exception as e:
                self._json({"error": str(e)}, 400)
            return
        if self.path == "/api/group/simulation/delete":
            try:
                req = json.loads(self._body().decode("utf-8-sig"))
                res = db.delete_simulation_message(
                    req.get("session_id"), req.get("simulation_revision"),
                    req.get("index"), req.get("trace_session_id") or req.get("session_id"),
                )
                self._json({"ok": True, "state": res["state"], "history": res["history"], "state_restored": res["state_restored"]})
            except db.DeleteRevisionConflict as e:
                self._json({"error": str(e)}, 409)
            except db.DeleteSessionNotFound as e:
                self._json({"error": str(e)}, 404)
            except Exception as e:
                self._json({"error": str(e)}, 400)
            return
        if self.path == "/api/group/timeline":
            try:
                req = json.loads(self._body().decode("utf-8-sig"))
                res = db.timeline_action(
                    req.get("session_id"),
                    req.get("simulation_revision", 0),
                    req.get("action"),
                    label=req.get("label"),
                    checkpoint_id=req.get("checkpoint_id"),
                    changes=req.get("changes"),
                    editor=v3_timeline.apply_god_edit,
                    trace_sid=req.get("trace_session_id") or req.get("session_id"),
                )
                if res.pop("_invalidate_traces", False):
                    prompts.forget_trace_suffix(req.get("trace_session_id") or req["session_id"], 0)
                self._json(res)
            except db.DeleteRevisionConflict as e:
                self._json({"error": str(e)}, 409)
            except db.DeleteSessionNotFound as e:
                self._json({"error": str(e)}, 404)
            except ValueError as e:
                self._json({"error": str(e)}, 400)
            except Exception as e:
                self._json({"error": str(e)}, 500)
            return
        if self.path == "/api/group/event":
            try:
                req = json.loads(self._body().decode("utf-8-sig"))
                res = db.inject_simulation_event(
                    req.get("session_id"),
                    req.get("simulation_revision", 0),
                    req.get("location_id"),
                    req.get("text") or "",
                )
                self._json(res)
            except db.DeleteRevisionConflict as e:
                self._json({"error": str(e)}, 409)
            except db.DeleteSessionNotFound as e:
                self._json({"error": str(e)}, 404)
            except ValueError as e:
                self._json({"error": str(e)}, 400)
            except Exception as e:
                self._json({"error": str(e)}, 500)
            return
        if self.path == "/api/group/memories":
            try:
                req = json.loads(self._body().decode("utf-8-sig"))
                sid = (req.get("session_id") or "").strip()
                viewer = (req.get("viewer") or "").strip()
                session = db.get_session(sid) if sid else None
                if not session or session.get("mode") != "group" or (session.get("state") or {}).get("simulation_enabled") is not True:
                    self._json({"error": "Không tìm thấy phiên mô phỏng."}, 404)
                    return
                opts = req.get("options") or db.get_settings("group") or {}
                embedder = v3_pipeline.make_embedder(env("OPENROUTER_API_KEY"), opts, db_path=db.DB_PATH)
                res = v3_memory.inspect_character_memory(
                    session["pack"], session["state"], session["history"],
                    viewer, req.get("query") or "", session_id=sid, embedder=embedder,
                )
                self._json(res)
            except ValueError as e:
                self._json({"error": str(e)}, 400)
            except Exception as e:
                self._json({"error": str(e)}, 500)
            return
        if self.path == "/api/group/director":
            # Director slash commands typed in the chat box (/skip, /move, /mood, /rel, /fact, /mute, /checkpoint).
            try:
                req = json.loads(self._body().decode("utf-8-sig"))
                sid = (req.get("session_id") or "").strip()
                session = db.get_session(sid) if sid else None
                if not session or session.get("mode") != "group" or (session.get("state") or {}).get("simulation_enabled") is not True:
                    self._json({"error": "Lệnh đạo diễn chỉ chạy trên phiên mô phỏng V3 đã lưu."}, 404)
                    return
                rev = req.get("simulation_revision", 0)
                act = director_commands.parse_director_command(req.get("command") or "", session["pack"], session["state"])
                trace_sid = req.get("trace_session_id") or sid
                if act["action"] == "god_edit":
                    res = db.timeline_action(sid, rev, "apply", changes=act["changes"], editor=v3_timeline.apply_god_edit, trace_sid=trace_sid)
                    if res.pop("_invalidate_traces", False):
                        prompts.forget_trace_suffix(trace_sid, 0)
                elif act["action"] == "checkpoint":
                    res = db.timeline_action(sid, rev, "checkpoint", label=act.get("label"), trace_sid=trace_sid)
                elif act["action"] == "skip":
                    st = v3_presence.ensure_v3_state(session["pack"], copy.deepcopy(session["state"]))
                    lw = v3_living.ensure_living_world(st)
                    was_enabled = lw["enabled"]
                    lw["enabled"] = True  # NPCs follow their schedules during the skip
                    v3_memory_atoms.sync_appointments(sid, st, group.rp_history(session.get("history") or []))
                    new_clock = v3_stage1.advance_clock(st.get("clock"), act["minutes"])
                    events = v3_living.tick(session["pack"], st, new_clock=new_clock)
                    st["clock"] = new_clock
                    v3_living.ensure_living_world(st)["enabled"] = was_enabled
                    st = v3_pipeline.sync_legacy_fields(session["pack"], st)
                    res = {"state": db.update_background_state(sid, rev, st), "events": events}
                else:  # mute / unmute
                    st = director_commands.apply_mute(copy.deepcopy(session["state"]), act["ids"], act["action"] == "mute")
                    res = {"state": db.update_background_state(sid, rev, st)}
                self._json({"ok": True, "summary": act.get("summary") or "", **res})
            except db.DeleteRevisionConflict as e:
                self._json({"error": str(e)}, 409)
            except db.DeleteSessionNotFound as e:
                self._json({"error": str(e)}, 404)
            except ValueError as e:
                self._json({"error": str(e)}, 400)
            except Exception as e:
                self._json({"error": str(e)}, 500)
            return
        if self.path == "/api/group/living_world/tick":
            try:
                req = json.loads(self._body().decode("utf-8-sig"))
                sid = (req.get("session_id") or "").strip()
                mins = req.get("minutes", 15)
                if isinstance(mins, bool) or not isinstance(mins, int) or not (1 <= mins <= 1440):
                    raise ValueError("Số phút tua phải trong khoảng 1..1440.")
                session = db.get_session(sid) if sid else None
                if not session or session.get("mode") != "group" or (session.get("state") or {}).get("simulation_enabled") is not True:
                    self._json({"error": "Không tìm thấy phiên mô phỏng."}, 404)
                    return
                st = v3_presence.ensure_v3_state(session["pack"], copy.deepcopy(session["state"]))
                v3_living.ensure_living_world(st)["enabled"] = True
                v3_memory_atoms.sync_appointments(sid, st, group.rp_history(session.get("history") or []))
                new_clock = v3_stage1.advance_clock(st.get("clock"), mins)
                events = v3_living.tick(session["pack"], st, new_clock=new_clock)
                st = v3_pipeline.sync_legacy_fields(session["pack"], st)
                rev = req.get("simulation_revision", st.get("simulation_revision", 0))
                updated_state = db.update_background_state(sid, rev, st)
                self._json({"ok": True, "state": updated_state, "events": events})
            except db.DeleteRevisionConflict as e:
                self._json({"error": str(e)}, 409)
            except db.DeleteSessionNotFound as e:
                self._json({"error": str(e)}, 404)
            except Exception as e:
                self._json({"error": str(e)}, 400)
            return
        if self.path == "/api/group/player":
            try:
                req = json.loads(self._body().decode("utf-8-sig"))
                sid, action = req.get("session_id"), req.get("action")
                if not isinstance(sid, str) or not sid.strip() or action not in ("view", "turn"):
                    raise ValueError("Yêu cầu không hợp lệ.")
                session = db.get_session(sid)
                if not session or session.get("mode") != "group" or (session.get("state") or {}).get("simulation_enabled") is not True:
                    self._json({"error": "Không tìm thấy phiên mô phỏng."}, 404)
                    return
                if action == "view":
                    self._json(v3_timeline.player_view(session))
                    return
                events_out = []
                state = copy.deepcopy(session["state"])
                if req.get("simulation_revision") is not None:
                    state["simulation_revision"] = req["simulation_revision"]
                opts = db.get_settings("group") or {}
                self._group_turn({
                    "session_id": sid,
                    "request_id": req.get("request_id") or uuid.uuid4().hex,
                    "pack": session["pack"],
                    "state": state,
                    "history": session["history"],
                    "user_msg": req.get("user_msg") or "",
                    "channel_override": req.get("channel_override") or "auto",
                    "options": opts,
                }, emit_callback=events_out.append)
                err_ev = next((ev for ev in events_out if ev.get("type") == "error"), None)
                if err_ev:
                    code = 409 if err_ev.get("error_kind") == "conflict" else 400
                    self._json({"error": err_ev["text"], "error_kind": err_ev.get("error_kind")}, code)
                    return
                fresh = db.get_session(sid)
                self._json(v3_timeline.player_view(fresh))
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
                    sess["reactions"] = db.reactions_for(sess["id"], sess.get("history") or [])
                    self._json({"session": sess})
            elif path_only == "/api/db/settings":
                scope = (qs.get("scope") or ["single"])[0]
                self._json({"data": db.get_settings(scope)})
            elif path_only == "/api/db/lore4":
                self._json(lore4_list())
            elif path_only == "/api/db/lore4/export":
                bid = (qs.get("id") or [""])[0]
                book = next((b for b in db.get_lorebooks(LORE4_SCOPE) if b.get("id") == bid), None)
                if book is None:
                    self.send_error(404)
                else:
                    self._json(lore4.export_book(book))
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
            elif path_only == "/api/db/lore4/import":
                res = lore4_import(req.get("book"))
                self._json(res, 200 if res["ok"] else 400)
            elif path_only == "/api/db/lore4/update":
                self._json(lore4_update(req))
            elif path_only == "/api/db/lorebooks":
                self._json(db.save_lorebooks(req.get("scope") or "single", req.get("books") or []))
            elif path_only == "/api/db/editor":
                self._json(db.save_editor_world(req.get("world") or {}, world_id=req.get("id") or "current"))
            else:
                self.send_error(404)
        except Exception as e:
            self._json({"error": str(e)}, 400)


class ExclusiveThreadingHTTPServer(ThreadingHTTPServer):
    """Prevent silent Windows SO_REUSEADDR port shadowing when another instance already owns the port."""

    allow_reuse_address = os.name != "nt"

    def server_bind(self):
        if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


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
    spend.enable()
    try:
        srv = ExclusiveThreadingHTTPServer((host, a.port), Handler)
    except OSError as e:
        print(
            f"[LOI] Cong {a.port} dang bi tien trinh khac chiem giu hoac khong bind duoc ({e}). "
            "Hay tat ban web/server.py cu roi khoi dong lai.",
            file=sys.stderr,
            flush=True,
        )
        sys.exit(1)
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
