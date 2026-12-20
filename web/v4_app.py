"""RP Lab V4 server: FastAPI + vault keys, running the existing engine (V4 Phase 4).

Run:  py -3 web/v4_app.py --port 8800      (behind Cloudflare Tunnel: rplab.skai0o0.id.vn)

- ``/v4/vault/*``  unlock / lock / status / save API keys (cookie ``rplab_vault``, HttpOnly).
- ``/app/``        the new React interface (``webapp/dist``).
- ``/api/*`` is served by the ``web/server.py`` handler through a bridge, inside the opened vault:
  sessions, settings and API keys are the vault's own.
- Every request that names a session is checked against the vault before the engine sees it.

Manage vaults:  py -3 web/v4_app.py vault create --name "Tên" [--owner]
                py -3 web/v4_app.py vault list | vault rekey <vault_id>
"""

from __future__ import annotations

import argparse
import collections
import contextvars
import hashlib
import io
import json
import os
import queue
import re
import secrets
import sys
import threading
import time
import urllib.parse
from typing import Any, Iterator

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(HERE)
sys.path.insert(0, ROOT_DIR)

from fastapi import FastAPI, Request  # noqa: E402
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response, StreamingResponse  # noqa: E402

from rplab import api_creator, api_playground, api_single, api_turns  # noqa: E402
from rplab.pipeline import npc_adapt  # noqa: E402
from rplab.providers import decisions, endpoints, spend  # noqa: E402
from rplab.storage import db as rplab_db, vault  # noqa: E402
from web import server as legacy  # noqa: E402

if __name__ == "__main__":
    sys.modules.setdefault("web.v4_app", sys.modules[__name__])
    if "web" in sys.modules:
        setattr(sys.modules["web"], "v4_app", sys.modules[__name__])

COOKIE = "rplab_vault"
SESSION_TTL = 12 * 3600
FAIL_WINDOW = 600
FAIL_LIMIT = 6
DIST_DIR = os.path.join(ROOT_DIR, "webapp", "dist")
SESSION_KEYS = ("session_id", "sid", "trace_session_id", "source_session_id", "session")
# /api/db/session* name the session "id" (editor worlds also use "id", but those are scoped by vault in db).
ID_IS_SESSION = ("/api/db/session",)

app = FastAPI(title="RP Lab V4", docs_url=None, redoc_url=None, openapi_url=None)
app.include_router(api_creator.router)
app.include_router(api_single.router)
app.include_router(api_playground.router)
app.include_router(api_turns.router)

_SESSIONS: dict[str, dict] = {}  # cookie token -> {"vault": {...}, "exp": ts}
_FAILS: dict[str, collections.deque] = collections.defaultdict(collections.deque)
_LOCK = threading.Lock()


# ---- vault sessions ----------------------------------------------------------------------
def client_ip(request: Request) -> str:
    """Real client IP: Cloudflare sets CF-Connecting-IP; fall back to the socket peer."""
    return (request.headers.get("cf-connecting-ip") or (request.client.host if request.client else "") or "?").strip()


def _too_many_fails(ip: str) -> bool:
    now = time.time()
    with _LOCK:
        q = _FAILS[ip]
        while q and now - q[0] > FAIL_WINDOW:
            q.popleft()
        return len(q) >= FAIL_LIMIT


def _record_fail(ip: str) -> None:
    with _LOCK:
        _FAILS[ip].append(time.time())


def opened_vault(request: Request) -> dict | None:
    token = request.cookies.get(COOKIE) or ""
    with _LOCK:
        sess = _SESSIONS.get(token)
        if not sess:
            return None
        if sess["exp"] < time.time():
            _SESSIONS.pop(token, None)
            return None
        sess["exp"] = time.time() + SESSION_TTL
        return sess["vault"]


def _ctx(v: dict) -> dict:
    """Request context for the engine (no encryption key inside)."""
    return {"id": v["id"], "name": v["name"], "owner": v["owner"], "keys": dict(v.get("keys") or {})}


def _upgrade_settings(v: dict) -> None:
    """A settings row an older page saved: its API keys move into this vault, its dead options go.

    A key the vault (or, for the owner, .env) already has keeps winning, as it did before the move.
    """
    def store(found: dict[str, str]) -> None:
        for name, value in found.items():
            if not endpoints.env(name):
                vault.set_secret(v, name, value)

    try:
        with vault.use(_ctx(v)):
            if legacy.db.upgrade_settings("group", store):
                v["keys"] = vault.load_secrets(v)
    except Exception as e:  # pragma: no cover - never blocks the unlock; settings are read clean anyway
        print(f"[vault] settings upgrade failed for {v['id']}: {e}", file=sys.stderr)


def _secure(request: Request) -> bool:
    return request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https" or bool(request.headers.get("cf-ray"))


@app.post("/v4/vault/unlock")
async def unlock(request: Request) -> Response:
    ip = client_ip(request)
    if _too_many_fails(ip):
        return JSONResponse({"error": "Thử sai quá nhiều lần. Đợi 10 phút rồi thử lại."}, 429)
    try:
        body = await request.json()
    except ValueError:
        body = {}
    key = str((body or {}).get("key") or "")
    v = vault.find_vault(key)
    if not v:
        _record_fail(ip)
        return JSONResponse({"error": "Khóa vault không đúng."}, 401)
    v["keys"] = vault.load_secrets(v)
    _upgrade_settings(v)
    token = secrets.token_urlsafe(32)
    with _LOCK:
        _SESSIONS[token] = {"vault": v, "exp": time.time() + SESSION_TTL}
    resp = JSONResponse(vault.public_info(_ctx(v)))
    resp.set_cookie(COOKIE, token, max_age=SESSION_TTL, httponly=True, secure=_secure(request), samesite="lax", path="/")
    return resp


@app.post("/v4/vault/lock")
async def lock(request: Request) -> Response:
    with _LOCK:
        _SESSIONS.pop(request.cookies.get(COOKIE) or "", None)
    resp = JSONResponse({"open": False})
    resp.delete_cookie(COOKIE, path="/")
    return resp


@app.get("/v4/vault/status")
async def status(request: Request) -> Response:
    v = opened_vault(request)
    return JSONResponse(vault.public_info(_ctx(v)) if v else {"open": False})


@app.get("/v4/spend")
async def spend_report(request: Request) -> Response:
    """What this vault's model calls cost: today (local midnight), last 7 days, by purpose / model / route."""
    v = opened_vault(request)
    if not v:
        return JSONResponse({"error": "Vault đang khóa."}, 401)
    t = time.localtime()
    midnight = time.mktime((t.tm_year, t.tm_mon, t.tm_mday, 0, 0, 0, 0, 0, -1))
    def one(since: float) -> dict:
        return legacy.db.spend_summary(since=since, vault_id=v["id"], owner=bool(v.get("owner")))
    return JSONResponse({"today": one(midnight), "week": one(time.time() - 7 * 86400)})


@app.post("/v4/vault/keys")
async def save_keys(request: Request) -> Response:
    v = opened_vault(request)
    if not v:
        return JSONResponse({"error": "Vault đang khóa."}, 401)
    body = await request.json()
    try:
        for name, value in (body or {}).items():
            vault.set_secret(v, name, str(value or "").strip())
    except ValueError as e:
        return JSONResponse({"error": str(e)}, 400)
    v["keys"] = vault.load_secrets(v)
    return JSONResponse(vault.public_info(_ctx(v)))


# ---- character avatars -------------------------------------------------------------------
# The browser crops and shrinks the picture; the server only checks it and stores it per vault,
# named by its content hash. The pack keeps just the URL, so turns stay small.
AVATAR_DIR = os.path.join(ROOT_DIR, "data", "avatars")
AVATAR_MAX_BYTES = 2 * 1024 * 1024
AVATAR_NAME = re.compile(r"^[0-9a-f]{24}\.(webp|png|jpg)$")
AVATAR_MEDIA = {"webp": "image/webp", "png": "image/png", "jpg": "image/jpeg"}


def _image_kind(data: bytes) -> str | None:
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:3] == b"\xff\xd8\xff":
        return "jpg"
    return None


def _avatar_dir(v: dict) -> str:
    return os.path.join(AVATAR_DIR, re.sub(r"[^A-Za-z0-9_-]", "_", str(v["id"])))


@app.post("/v4/avatar")
async def upload_avatar(request: Request) -> Response:
    v = opened_vault(request)
    if not v:
        return JSONResponse({"error": "Vault đang khóa."}, 401)
    data = await request.body()
    if not data:
        return JSONResponse({"error": "Chưa có ảnh."}, 400)
    if len(data) > AVATAR_MAX_BYTES:
        return JSONResponse({"error": "Ảnh quá lớn (tối đa 2 MB sau khi thu nhỏ)."}, 413)
    kind = _image_kind(data)
    if not kind:
        return JSONResponse({"error": "Chỉ nhận ảnh WebP, PNG hoặc JPEG."}, 415)
    name = f"{hashlib.sha256(data).hexdigest()[:24]}.{kind}"
    folder = _avatar_dir(v)
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, name)
    if not os.path.exists(path):
        tmp = path + ".tmp"
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
    return JSONResponse({"url": f"/v4/avatar/{name}"})


@app.get("/v4/avatar/{name}")
async def get_avatar(name: str, request: Request) -> Response:
    v = opened_vault(request)
    if not v:
        return JSONResponse({"error": "Vault đang khóa."}, 401)
    m = AVATAR_NAME.match(name)
    path = os.path.join(_avatar_dir(v), name)
    if not m or not os.path.isfile(path):
        return JSONResponse({"error": "Không có ảnh này."}, 404)
    # named by content hash, so it never changes; private because it belongs to one vault
    return FileResponse(path, media_type=AVATAR_MEDIA[m.group(1)], headers={"Cache-Control": "private, max-age=31536000, immutable"})


@app.post("/v4/session/avatars")
async def session_avatars(request: Request) -> Response:
    """Put avatars into a session that already exists (its world was copied when it was created)."""
    v = opened_vault(request)
    if not v:
        return JSONResponse({"error": "Vault đang khóa."}, 401)
    try:
        body = await request.json()
    except ValueError:
        body = None
    sid = str((body or {}).get("session_id") or "").strip()
    avatars = (body or {}).get("avatars")
    if not sid or not isinstance(avatars, dict):
        return JSONResponse({"error": "Thiếu session_id hoặc avatars."}, 400)
    clean: dict[str, str | None] = {}
    for cid, url in avatars.items():
        if url in (None, ""):
            clean[str(cid)] = None
        elif isinstance(url, str) and url.startswith("/v4/avatar/") and AVATAR_NAME.match(url[len("/v4/avatar/"):]):
            clean[str(cid)] = url
        else:
            return JSONResponse({"error": f"Đường dẫn avatar không hợp lệ cho {cid}."}, 400)
    with vault.use(_ctx(v)):
        try:
            pack = legacy.db.set_pack_avatars(sid, clean)
        except KeyError:
            return JSONResponse({"error": "Không tìm thấy phiên."}, 404)
        except ValueError as e:
            return JSONResponse({"error": str(e)}, 403)
    return JSONResponse({"ok": True, "pack": pack})


@app.post("/v4/session/npc/adapt")
async def session_npc_adapt(request: Request) -> Response:
    v = opened_vault(request)
    if not v:
        return JSONResponse({"error": "Vault đang khóa."}, 401)
    try:
        body = await request.json()
    except ValueError:
        body = {}
    body = body if isinstance(body, dict) else {}
    sid = str(body.get("session_id") or "").strip()
    if not sid:
        return JSONResponse({"error": "Thiếu session_id."}, 400)
    with vault.use(_ctx(v)), spend.tag(session=sid, route="/v4/session/npc/adapt"):
        if not vault.may_access_session(sid):
            return JSONResponse({"error": "Phiên này thuộc vault khác."}, 403)
        sess = rplab_db.get_session(sid)
        if not sess:
            return JSONResponse({"error": "Không tìm thấy phiên."}, 404)
        card = body.get("char_card")
        card_id = str(body.get("card_id") or "").strip()
        if not isinstance(card, dict) and card_id:
            item = rplab_db.get_library_item(card_id)
            if not item or item.get("kind") != "char":
                return JSONResponse({"error": "Không tìm thấy card nhân vật trong thư viện."}, 404)
            card = item["data"]
        if not isinstance(card, dict):
            return JSONResponse({"error": "Thiếu char_card hoặc card_id."}, 400)
        extract_fn = None
        if body.get("use_llm", True):
            opts = rplab_db.get_settings("group") or {}
            or_key = endpoints.provider_key("openrouter")
            logic_ep = endpoints.logic_endpoint(opts)
            if decisions.has_extract_auth(or_key, logic_ep):
                extract_fn = lambda sys_p, u_txt: decisions.extract_json(
                    or_key, logic_ep, sys_p, u_txt, max_tokens=2000, reasoning="low",
                )
        try:
            adapt, cost = npc_adapt.adapt_npc_to_world(
                sess["pack"], sess["state"], card,
                extract_fn=extract_fn,
                preferred_location=body.get("preferred_location") or None,
                preferred_role=body.get("preferred_role") or None,
                user_hint=str(body.get("hint") or ""),
            )
        except Exception as exc:  # noqa: BLE001
            return JSONResponse({"error": f"Không thích nghi được nhân vật: {exc}"}, 400)
        return JSONResponse({"card": card, "adaptation": adapt, "cost": cost})


@app.post("/v4/session/npc/add")
async def session_npc_add(request: Request) -> Response:
    v = opened_vault(request)
    if not v:
        return JSONResponse({"error": "Vault đang khóa."}, 401)
    try:
        body = await request.json()
    except ValueError:
        body = {}
    body = body if isinstance(body, dict) else {}
    sid = str(body.get("session_id") or "").strip()
    rev = body.get("simulation_revision")
    card = body.get("char_card")
    adaptation = body.get("adaptation")
    if not sid or type(rev) is not int or not isinstance(card, dict):
        return JSONResponse({"error": "Thiếu session_id, simulation_revision hoặc char_card."}, 400)
    with vault.use(_ctx(v)):
        if not vault.may_access_session(sid):
            return JSONResponse({"error": "Phiên này thuộc vault khác."}, 403)
        try:
            res = rplab_db.mutate_session_cast(
                sid, rev,
                lambda p, s, h: npc_adapt.apply_add_npc(
                    p, s, card, adaptation,
                    turn_id=max((m.get("turn_id") for m in h if isinstance(m, dict) and isinstance(m.get("turn_id"), int)), default=0),
                ),
            )
        except rplab_db.DeleteSessionNotFound as e:
            return JSONResponse({"error": str(e)}, 404)
        except rplab_db.DeleteRevisionConflict as e:
            return JSONResponse({"error": str(e)}, 409)
        except Exception as e:  # noqa: BLE001
            return JSONResponse({"error": str(e)}, 400)
        return JSONResponse({"ok": True, **res})


@app.post("/v4/session/npc/remove")
async def session_npc_remove(request: Request) -> Response:
    v = opened_vault(request)
    if not v:
        return JSONResponse({"error": "Vault đang khóa."}, 401)
    try:
        body = await request.json()
    except ValueError:
        body = {}
    body = body if isinstance(body, dict) else {}
    sid = str(body.get("session_id") or "").strip()
    rev = body.get("simulation_revision")
    cid = str(body.get("char_id") or "").strip()
    mode = str(body.get("mode") or "depart").strip()
    reason = str(body.get("reason") or "").strip()
    if not sid or type(rev) is not int or not cid:
        return JSONResponse({"error": "Thiếu session_id, simulation_revision hoặc char_id."}, 400)
    with vault.use(_ctx(v)):
        if not vault.may_access_session(sid):
            return JSONResponse({"error": "Phiên này thuộc vault khác."}, 403)
        try:
            res = rplab_db.mutate_session_cast(
                sid, rev,
                lambda p, s, _h: npc_adapt.apply_remove_npc(p, s, cid, mode=mode, reason=reason),
            )
        except rplab_db.DeleteSessionNotFound as e:
            return JSONResponse({"error": str(e)}, 404)
        except rplab_db.DeleteRevisionConflict as e:
            return JSONResponse({"error": str(e)}, 409)
        except KeyError as e:
            return JSONResponse({"error": str(e)}, 404)
        except Exception as e:  # noqa: BLE001
            return JSONResponse({"error": str(e)}, 400)
        return JSONResponse({"ok": True, **res})


# ---- bridge to the existing engine server ------------------------------------------------
class _Headers(dict):
    def get(self, key, default=None):  # case-insensitive like http.client headers
        return super().get(str(key).lower(), default)


class _Pipe(io.RawIOBase):
    """``wfile`` for the legacy handler: every write becomes a chunk of the streaming response."""

    def __init__(self, q: queue.Queue):
        self.q = q

    def writable(self) -> bool:
        return True

    def write(self, b) -> int:
        data = bytes(b)
        if data:
            self.q.put(data)
        return len(data)

    def flush(self) -> None:
        return None


def _session_ids(request: Request, body: bytes) -> list[str]:
    keys = SESSION_KEYS + (("id",) if request.url.path.startswith(ID_IS_SESSION) else ())
    ids = [request.query_params.get(k) for k in keys]
    if body and (request.headers.get("content-type") or "").startswith("application/json"):
        try:
            data = json.loads(body.decode("utf-8-sig"))
        except ValueError:
            data = None
        if isinstance(data, dict):
            ids += [data.get(k) for k in keys]
    return [i for i in ids if isinstance(i, str) and i.strip()]


HEARTBEAT_SECS = 10


def run_legacy(method: str, path: str, headers: dict[str, str], body: bytes, ctx: dict | None,
               session_id: str | None = None) -> tuple[int, list, Iterator[bytes]]:
    """Run ``web.server.Handler`` for one request in a worker thread; stream its output."""
    q: queue.Queue = queue.Queue()
    head: dict[str, Any] = {"code": 200, "headers": []}
    ready = threading.Event()
    done = object()

    h = object.__new__(legacy.Handler)
    h.path = path
    h.command = method
    h.headers = _Headers({k.lower(): v for k, v in headers.items()} | {"content-length": str(len(body))})
    h.rfile = io.BytesIO(body)
    h.wfile = _Pipe(q)
    h.client_address = ("127.0.0.1", 0)
    h.request_version = "HTTP/1.1"
    h.send_response = lambda code, message=None: head.update(code=int(code))
    h.send_header = lambda k, v: head["headers"].append((k, str(v)))
    h.end_headers = ready.set

    def send_error(code, message=None, explain=None):
        payload = json.dumps({"error": message or "Không tìm thấy."}, ensure_ascii=False).encode()
        head.update(code=int(code))
        head["headers"] = [("Content-Type", "application/json; charset=utf-8")]
        ready.set()
        q.put(payload)

    h.send_error = send_error

    def work():
        try:
            with vault.use(ctx), spend.tag(session=session_id, route=path.split("?", 1)[0]):
                (h.do_POST if method == "POST" else h.do_GET)()
        except Exception as e:  # pragma: no cover - surfaced to the client
            if not ready.is_set():
                head.update(code=500, headers=[("Content-Type", "application/json; charset=utf-8")])
                ready.set()
                q.put(json.dumps({"error": str(e)}, ensure_ascii=False).encode())
        finally:
            ready.set()
            q.put(done)

    threading.Thread(target=contextvars.copy_context().run, args=(work,), daemon=True).start()
    ready.wait()

    streaming = any(k.lower() == "content-type" and "text/event-stream" in v for k, v in head["headers"])

    def chunks() -> Iterator[bytes]:
        while True:
            try:
                item = q.get(timeout=HEARTBEAT_SECS if streaming else None)
            except queue.Empty:
                # An SSE comment: keeps proxies from closing a quiet stream and lets the client
                # tell a slow model from a dead connection.
                yield b": ping\n\n"
                continue
            if item is done:
                return
            yield item

    return head["code"], head["headers"], chunks()


async def _bridge(request: Request) -> Response:
    v = opened_vault(request)
    if not v:
        return JSONResponse({"error": "Vault đang khóa."}, 401)
    body = await request.body()
    sids = _session_ids(request, body)
    with vault.use(_ctx(v)):
        for sid in sids:
            if not vault.may_access_session(sid):
                return JSONResponse({"error": "Phiên này thuộc vault khác."}, 403)
    path = request.url.path + (("?" + request.url.query) if request.url.query else "")
    code, headers, chunks = run_legacy(request.method, path, dict(request.headers), body, _ctx(v), sids[0] if sids else None)
    hdrs = {k: val for k, val in headers if k.lower() not in ("content-length", "connection", "transfer-encoding")}
    media = hdrs.pop("Content-Type", None) or hdrs.pop("content-type", None)
    return StreamingResponse(chunks, status_code=code, headers=hdrs, media_type=media)


# ---- new interface -----------------------------------------------------------------------
@app.get("/")
async def root() -> Response:
    return RedirectResponse("/app/")


@app.get("/app/{rest:path}")
async def spa(rest: str) -> Response:
    base = os.path.realpath(DIST_DIR)
    cand = os.path.realpath(os.path.join(DIST_DIR, urllib.parse.unquote(rest)))
    if rest and cand.startswith(base + os.sep) and os.path.isfile(cand):
        return FileResponse(cand, headers={"Cache-Control": "public, max-age=31536000, immutable"} if "/assets/" in cand.replace("\\", "/") else None)
    index = os.path.join(DIST_DIR, "index.html")
    if not os.path.isfile(index):
        return JSONResponse({"error": "Chưa build giao diện mới: chạy `npm run build` trong webapp/."}, 503)
    return FileResponse(index, headers={"Cache-Control": "no-store"})


app.add_api_route("/api/{rest:path}", _bridge, methods=["GET", "POST"])


# ---- CLI ---------------------------------------------------------------------------------
def _cli(argv: list[str]) -> None:
    p = argparse.ArgumentParser(prog="v4_app.py vault")
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("create")
    c.add_argument("--name", required=True)
    c.add_argument("--owner", action="store_true")
    c.add_argument("--key", help="để trống để tự sinh khóa ngẫu nhiên")
    sub.add_parser("list")
    r = sub.add_parser("rekey")
    r.add_argument("vault_id")
    a = p.parse_args(argv)
    if a.cmd == "create":
        vid, key = vault.create_vault(a.name, a.key, owner=a.owner)
        print(f"Đã tạo vault {vid} ({a.name}). Khóa (chỉ hiện một lần): {key}")
    elif a.cmd == "list":
        for v in vault.list_vaults():
            print(f"{v['id']}  {'[chủ] ' if v['owner'] else ''}{v['name']}")
    else:
        print(f"Khóa mới (chỉ hiện một lần): {vault.rekey_vault(a.vault_id)}")


def main() -> None:
    if len(sys.argv) > 1 and sys.argv[1] == "vault":
        _cli(sys.argv[2:])
        return
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8800)
    a = ap.parse_args()
    import uvicorn

    legacy.db.init_db()
    vault.init()
    spend.enable()
    uvicorn.run(app, host=a.host, port=a.port, proxy_headers=True, forwarded_allow_ips="127.0.0.1")


if __name__ == "__main__":
    main()
