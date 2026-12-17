"""Turn snapshots: whole turns through the server's own handler, with every model call answered offline.

``urllib.request.urlopen`` is replaced by ``FakeTransport``. It records each request (URL, headers, JSON
body) and answers by role: Logic, Decision API, Writer stream, embeddings, and the background JSON jobs.
A scene is a list of player actions sent the way the React app sends them; the record of a scene is every
model request, the SSE events of each turn and the saved session after the last action.

The record is compared with ``tests/golden/snapshots/<scene>.json``. A refactor must leave it unchanged;
a change in it is a change in behaviour and has to be explained. ``RPLAB_UPDATE_SNAPSHOTS=1`` rewrites
the files.
"""

from __future__ import annotations

import copy
import hashlib
import io
import json
import re
import threading
import types
import urllib.request
import uuid
from contextlib import ExitStack
from pathlib import Path
from typing import Any, Callable
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
SNAPSHOT_DIR = Path(__file__).resolve().parent / "snapshots"
WORLD = ROOT / "samples" / "dai_hoc_ben_nghe_world.json"

# Fake secrets, one per vault slot. Requests record which slot a key came from, never a value.
FAKE_KEYS = {
    "OPENROUTER_API_KEY": "sk-or-fake",
    "VENICE_API_KEY": "venice-fake",
    "CUSTOM_API_KEY": "custom-fake",
    "GEMINI_API_KEY": "gemini-fake",
    "VERTEX_API_KEY": "vertex-fake",
    "LOGIC_API_KEY": "logic-fake",
}
# Keys a client from before the vault may still send in the options: the server must never use them.
SETTINGS_KEYS = {"stale-settings-key": "settings.api_key", "own-logic-key": "settings.extract_api_key"}
KEY_NAMES = {**{v: k for k, v in FAKE_KEYS.items()}, **SETTINGS_KEYS}

# What the React app sends for the live setup (optionsFrom(withDefaults(settings))).
OPTIONS: dict[str, Any] = {
    "provider": "openrouter",
    "model": "google/gemma-4-31b-it",
    "reasoning": "high",
    "writer_route_mode": "primary",
    "director_model": "microsoft/microsoft-decision-1.1",
    "extract_provider": "openrouter",
    "extract_model": "deepseek/deepseek-v4.1-flash-1214",
    "extract_reasoning": "medium",
    "extract_max_tokens": 3200,
    "use_logic_llm": True,
    "use_director": True,
    "director_script": True,
    "embed_model": "qwen/qwen3-embedding-8b",
    "rag_embedding_enabled": True,
    "chain_max": 2,
    "decision_max_rounds": 3,
    "decision_time_budget_s": 4,
    "memory_gate": True,
    "appraisal_escalation": True,
    "atomize_memory": True,
    "top_p": 0.95,
}

# Default Writer answers, used in turn; distinct so the engine's repeat check never fires on them.
DEFAULT_REPLIES = [
    '*gật đầu, mắt vẫn nhìn xấp giấy.* "Ừ, mình nghe rồi. Để mình tính tiếp nha."',
    '*kéo ghế ngồi xuống cạnh bàn.* "Vậy thì mình chia việc ra cho nhanh đi."',
    '*cười khẽ, chỉ tay về phía sân.* "Bên kia còn trống chỗ đó, qua phụ đi."',
    '*đặt cây bút xuống, nhìn quanh.* "Ủa, mọi người đi đâu hết rồi ta?"',
    '*lật trang sổ, gạch một dòng.* "Xong phần này rồi, còn phần hậu cần thôi."',
    '*ngáp dài, vươn vai.* "Sáng giờ chạy muốn hụt hơi luôn á."',
]
EMBED_DIM = 16


# ----------------------------------------------------------------------------- fake transport
class FakeResponse(io.BytesIO):
    status = 200

    def __init__(self, data: bytes):
        super().__init__(data)
        self.headers = {"Content-Type": "application/json"}

    def read1(self, n: int = -1) -> bytes:  # sse_lines prefers read1
        return self.read(n)

    def getcode(self) -> int:
        return 200

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False


class DroppedResponse(FakeResponse):
    """A stream whose connection drops once the bytes it was given run out."""

    def read(self, n: int = -1) -> bytes:
        data = super().read(n)
        if not data:
            raise ConnectionResetError("stream dropped")
        return data


def _vector(text: str) -> list[float]:
    digest = hashlib.sha256(str(text).encode("utf-8")).digest()
    return [round((b - 128) / 128.0, 4) for b in digest[:EMBED_DIM]]


def _sse(chunks: list[dict]) -> bytes:
    return b"".join(b"data: " + json.dumps(c, ensure_ascii=False).encode("utf-8") + b"\n\n" for c in chunks) + b"data: [DONE]\n\n"


def _chat_json(obj: Any) -> dict:
    content = obj if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False)
    return {
        "id": "gen-fake",
        "provider": "FakeProvider",
        "model": "fake",
        "choices": [{"message": {"content": content}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 1000, "completion_tokens": 100, "total_tokens": 1100, "cost": 0.0001},
    }


class FakeTransport:
    """Replaces ``urllib.request.urlopen``: records requests, answers each role offline."""

    def __init__(self, scene: "Scene"):
        self.scene = scene
        self.calls: list[dict] = []
        self.line: dict = {}
        self._writer_i = 0
        self._default_i = 0

    # -- recording ---------------------------------------------------------------
    def _record(self, method: str, url: str, headers: dict, body: Any) -> dict:
        hdrs = {}
        for k, v in sorted(headers.items(), key=lambda kv: kv[0].lower()):
            k = k.lower()
            if k in ("authorization", "x-goog-api-key", "x-api-key"):
                token = str(v).split()[-1] if v else ""
                v = f"<{KEY_NAMES.get(token, 'unknown key' if token else 'none')}>"
            elif k == "content-length":
                continue
            hdrs[k] = v
        if "key=" in url:
            url = re.sub(r"key=([^&]+)", lambda m: f"key=<{KEY_NAMES.get(m.group(1), 'unknown key')}>", url)
        call = {"method": method, "url": url, "headers": hdrs, "body": body}
        self.calls.append(call)
        return call

    # -- answering ---------------------------------------------------------------
    def __call__(self, req, timeout=None, *args, **kwargs):
        if isinstance(req, str):
            self._record("GET", req, {}, None)
            return FakeResponse(json.dumps({"data": []}).encode())
        url = req.full_url
        raw = req.data
        body = json.loads(raw.decode("utf-8")) if raw else None
        method = req.get_method()
        call = self._record(method, url, dict(req.header_items()), body)
        if method == "GET" or body is None:
            return FakeResponse(json.dumps({"data": []}).encode())
        if "/embeddings" in url:
            inputs = body.get("input")
            inputs = inputs if isinstance(inputs, list) else [inputs]
            call["role"] = "embed"
            return FakeResponse(json.dumps({
                "data": [{"index": i, "embedding": _vector(t)} for i, t in enumerate(inputs)],
                "usage": {"prompt_tokens": 10, "cost": 0.0},
            }).encode())
        if "/decisions" in url:
            call["role"] = "decision"
            return FakeResponse(json.dumps(self._decision(body)).encode())
        if "generatecontent" in url.lower():
            return self._gemini(call, url, body)
        if body.get("stream"):
            role, text = self._stream_role(body)
            call["role"] = role
            if role == "writer" and isinstance(text, dict):
                # {"partial": "..."}: the Writer sends this much, then the connection drops.
                return DroppedResponse(b"data: " + json.dumps(
                    {"id": "gen-fake", "choices": [{"delta": {"content": text["partial"]}}]}, ensure_ascii=False,
                ).encode("utf-8") + b"\n\n")
            if role == "writer":
                return FakeResponse(_sse([
                    {"id": "gen-fake", "choices": [{"delta": {"content": text}}]},
                    {"id": "gen-fake", "choices": [{"delta": {}, "finish_reason": "stop"}],
                     "usage": {"prompt_tokens": 9000, "completion_tokens": 60, "cost": 0.0002}},
                ]))
            return FakeResponse(_sse([
                {"id": "gen-fake", "choices": [{"delta": {"content": text}}]},
                {"id": "gen-fake", "choices": [{"delta": {}, "finish_reason": "stop"}],
                 "usage": {"prompt_tokens": 1000, "completion_tokens": 100, "cost": 0.0001}},
            ]))
        role, answer = self._json_role(body)
        call["role"] = role
        return FakeResponse(json.dumps(_chat_json(answer), ensure_ascii=False).encode("utf-8"))

    def _gemini(self, call: dict, url: str, body: dict) -> FakeResponse:
        """Gemini wire format (Google AI Studio, Vertex, agy-byom): systemInstruction + contents."""
        system = "".join(p.get("text", "") for p in ((body.get("systemInstruction") or {}).get("parts") or []))
        last = (body.get("contents") or [{}])[-1]
        user = "".join(p.get("text", "") for p in last.get("parts") or [])
        oa = {"messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        if ":streamGenerateContent" in url:
            role, text = self._stream_role(oa)
        else:
            role, answer = self._json_role(oa)
            text = answer if isinstance(answer, str) else json.dumps(answer, ensure_ascii=False)
        call["role"] = role
        usage = {"promptTokenCount": 1000, "candidatesTokenCount": 100, "totalTokenCount": 1100}
        chunk = {"candidates": [{"content": {"role": "model", "parts": [{"text": text}]}, "finishReason": "STOP"}],
                 "usageMetadata": usage}
        if ":streamGenerateContent" in url:
            return FakeResponse(b"data: " + json.dumps(chunk, ensure_ascii=False).encode("utf-8") + b"\n\n")
        return FakeResponse(json.dumps(chunk, ensure_ascii=False).encode("utf-8"))

    def _system(self, body: dict) -> str:
        for m in body.get("messages") or []:
            if m.get("role") == "system":
                c = m.get("content")
                return c if isinstance(c, str) else json.dumps(c, ensure_ascii=False)
        return ""

    def _user(self, body: dict) -> str:
        msgs = [m for m in body.get("messages") or [] if m.get("role") == "user"]
        c = msgs[-1].get("content") if msgs else ""
        return c if isinstance(c, str) else json.dumps(c, ensure_ascii=False)

    def _stream_role(self, body: dict) -> tuple[str, Any]:
        system = self._system(body)
        if system.startswith("# VAI TRÒ\nBạn là hàm `analyze"):
            return "logic", json.dumps(self._logic(system, self._user(body)), ensure_ascii=False)
        for marker, role, answer in JSON_ROLES:
            if marker in system:
                out = answer(json.loads(self._user(body))) if callable(answer) else copy.deepcopy(answer)
                return role, json.dumps(out, ensure_ascii=False)
        replies = self.line.get("writer") or []
        if self._writer_i < len(replies):
            text = replies[self._writer_i]
        else:
            text = DEFAULT_REPLIES[self._default_i % len(DEFAULT_REPLIES)]
            self._default_i += 1
        self._writer_i += 1
        return "writer", text

    def _json_role(self, body: dict) -> tuple[str, Any]:
        system = self._system(body)
        if system.startswith("# VAI TRÒ\nBạn là hàm `analyze"):
            return "logic", self._logic(system, self._user(body))
        for marker, role, answer in JSON_ROLES:
            if marker in system:
                return role, answer(json.loads(self._user(body))) if callable(answer) else copy.deepcopy(answer)
        return "json:" + hashlib.sha1(system[:200].encode("utf-8")).hexdigest()[:8], {}

    def _decision(self, body: dict) -> dict:
        answers = {}
        for key, q in (body.get("questions") or {}).items():
            kind = q.get("type")
            crit = q.get("criteria")
            if kind == "choice":
                opts = list(crit) if isinstance(crit, dict) else []
                pick = (self.line.get("decision") or {}).get(key) or (opts[0] if opts else None)
                answers[key] = {"choice": pick, "confidence": 0.8,
                                "probabilities": {o: (0.8 if o == pick else round(0.2 / max(1, len(opts) - 1), 4)) for o in opts}}
            elif kind == "noul":
                answers[key] = {"noul": 0.7}
            elif kind == "score":
                answers[key] = {"score": 1}
        return {"model": body.get("model"), "answers": answers, "usage": {"cost": 0.00005}}

    def _logic(self, system: str, user: str) -> dict:
        payload = json.loads(user)
        segs = [s["id"] for s in payload.get("message_segments") or []]
        present = _ids(payload.get("present_npcs"))
        msg = str(payload.get("user_message") or "")
        names = payload.get("present_npcs")
        named = [cid for cid in present if _name_in(names, cid, msg)]
        frame = payload.get("active_frame") or {}
        states = _ids(payload.get("candidate_states"))
        state_id = frame.get("state_id") if frame.get("state_id") in states else ("public_room" if "public_room" in states else (states[0] if states else None))
        triggers = _ids(payload.get("candidate_triggers"))
        durations = payload.get("candidate_durations") or []
        dur = next((d for d in durations if isinstance(d, dict) and d.get("id") == "dialogue_turn"), durations[0] if durations else {})
        result = {
            "continuity_action": "continue",
            "delivery_state": state_id,
            "target_ids": named,
            "responder_trigger": triggers[0] if triggers else None,
            "participant_roles": [{"id": c, "role": "direct_addressee", "priority": 1, "reason": "được gọi tên"} for c in named],
            "sub_zone": "main_area",
            "time_continuity": "sequential",
            "action_duration_group": dur.get("id") if isinstance(dur, dict) else None,
            "duration_minutes": int((dur or {}).get("min_min") or 2) if isinstance(dur, dict) else 2,
            "move_to": None,
            "moving_companions": [],
            "new_location": None,
            "location_updates": [],
            "events": [{"segments": segs, "delivery_state": state_id, "target_ids": named}],
            "claims": [],
            "plans": [],
            "commitments": [],
            "next_questions": [],
        }
        if "kiêm đạo diễn" in system:
            actor = (named or present or [None])[0]
            steps = []
            if actor:
                steps.append({
                    "step_id": 1, "actor": actor, "location": payload.get("user_location"), "via": "in_person",
                    "targets": ["user"], "mode": "speak", "action_type": "reply", "then_go": None, "with": [],
                })
            result["direction"] = {"world_events": [], "steps": steps}
        override = self.line.get("logic")
        if callable(override):
            result = override(result, payload)
        elif isinstance(override, dict):
            result = {**result, **copy.deepcopy(override)}
        return result


def _ids(value: Any) -> list:
    if isinstance(value, dict):
        return list(value)
    out = []
    for item in value or []:
        if isinstance(item, dict) and item.get("id") is not None:
            out.append(item["id"])
        elif isinstance(item, str):
            out.append(item)
    return out


def _name_in(present: Any, cid: str, msg: str) -> bool:
    info = present.get(cid) if isinstance(present, dict) else next(
        (p for p in present or [] if isinstance(p, dict) and p.get("id") == cid), None)
    name = str((info or {}).get("name") or cid) if isinstance(info, dict) else str(cid)
    words = name.split()
    return bool(words) and words[-1].lower() in msg.lower()


def _atoms(payload: dict) -> dict:
    """One 'event' atom for the first unit, quoting its first words."""
    units = payload.get("units") or []
    if not units:
        return {"atoms": [], "threads": []}
    u = units[0]
    words = str(u.get("text") or "").replace("*", "").replace('"', "").split()
    return {
        "atoms": [{
            "unit": u.get("unit"), "kind": "event", "actor": u.get("speaker"), "target": None,
            "summary": f"{u.get('speaker_name') or u.get('speaker')} nói chuyện ở gian hàng.",
            "valence": 0, "importance": 2, "evidence": " ".join(words[:6]), "tags": ["gian hàng"],
            "time": None, "day_offset": 0, "place": None, "with": [],
        }],
        "threads": [{"thread": t.get("thread"), "status": "open", "unit": None} for t in payload.get("threads") or []
                    if isinstance(t, dict)],
    }


def _offscreen(payload: dict) -> dict:
    """Everyone off screen keeps doing what they did; the first one gets a fixed activity."""
    chars = payload.get("characters") or []
    return {"updates": [
        {"id": c.get("id"), "doing": "đang sắp xếp lại giấy tờ" if i == 0 else (c.get("doing_before") or "đang nghỉ"),
         "continues": i != 0, "location_id": c.get("location_id")}
        for i, c in enumerate(chars) if isinstance(c, dict)
    ]}


# Background JSON jobs: a marker in their system prompt and an answer (a value, or a function of the payload).
JSON_ROLES: list[tuple[str, str, Any]] = [
    ("Bạn là bộ tách ký ức", "atoms", _atoms),
    ("đời sống NGOÀI MÀN HÌNH", "offscreen", _offscreen),
]


# ----------------------------------------------------------------------------- normalizing
_UUID = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b")
_HEX32 = re.compile(r"\b[0-9a-f]{32}\b")
VOLATILE_KEYS = {
    "created_at", "updated_at", "ts", "at", "time_ms", "elapsed", "elapsed_ms", "secs", "ms", "latency_ms",
    "started_at", "finished_at", "saved_at", "last_seen", "role_ms", "duration_ms", "t", "wall_ms",
}


def normalize(value: Any, key: str | None = None) -> Any:
    if key in VOLATILE_KEYS:
        return "<volatile>"
    if isinstance(value, dict):
        return {k: normalize(v, k) for k, v in value.items()}
    if isinstance(value, list):
        return [normalize(v) for v in value]
    if isinstance(value, float):
        if 1.5e9 < value < 4e9:
            return "<epoch>"
        return round(value, 6)
    if isinstance(value, int) and not isinstance(value, bool) and 1.5e9 < value < 4e9:
        return "<epoch>"
    if isinstance(value, int) and not isinstance(value, bool) and 1.5e12 < value < 4e12:
        return "<epoch-ms>"
    if isinstance(value, str):
        value = _UUID.sub("<uuid>", value)
        value = _HEX32.sub("<hex>", value)
        if "\n" in value and len(value) > 160:
            return {"lines": value.split("\n")}
        return value
    return value


# ----------------------------------------------------------------------------- scenes
class Scene:
    def __init__(self, sid: str, title: str, actions: list[dict], *, options: dict | None = None):
        self.id = sid
        self.title = title
        self.actions = actions
        self.options = {**OPTIONS, **(options or {})}


class InlineThread:
    """``threading.Thread`` stand-in that runs the target at ``start()``, so background jobs are ordered."""

    def __init__(self, group=None, target=None, name=None, args=(), kwargs=None, *, daemon=None):
        self._target, self._args, self._kwargs = target, args, kwargs or {}

    def start(self):
        if self._target:
            self._target(*self._args, **self._kwargs)

    def join(self, timeout=None):
        return None

    def is_alive(self):
        return False


def _inline_threading() -> types.SimpleNamespace:
    ns = types.SimpleNamespace(**{k: getattr(threading, k) for k in dir(threading) if not k.startswith("__")})
    ns.Thread = InlineThread
    return ns


class Runner:
    """Plays a scene through ``web.server.Handler`` the way the React app drives it."""

    def __init__(self, tmp: Path, scene: Scene):
        from web import server

        self.server = server
        self.db = server.db
        self.scene = scene
        self.tmp = tmp
        self.transport = FakeTransport(scene)
        self.turns: list[dict] = []
        self.session_id: str | None = None

    # -- handler plumbing ----------------------------------------------------------
    def _post(self, path: str, payload: Any) -> dict:
        h = object.__new__(self.server.Handler)
        h.path = path
        h.headers = {}
        h._body = lambda: json.dumps(payload, ensure_ascii=False).encode("utf-8")
        out: dict = {}
        h._json = lambda body, code=200: out.update(body=body, code=code)
        h.wfile = io.BytesIO()
        h.send_response = lambda code: out.update(code=code)
        h.send_header = lambda *_: None
        h.end_headers = lambda: None
        h.do_POST()
        if "body" not in out:
            out["sse"] = [json.loads(line[6:]) for line in h.wfile.getvalue().decode("utf-8").splitlines()
                          if line.startswith("data: ")]
        return out

    def _get(self, path: str) -> dict:
        h = object.__new__(self.server.Handler)
        h.path = path
        h.headers = {}
        out: dict = {}
        h._json = lambda body, code=200: out.update(body=body, code=code)
        h.wfile = io.BytesIO()
        h.send_response = lambda code: out.update(code=code)
        h.send_header = lambda *_: None
        h.end_headers = lambda: None
        h.do_GET()
        return out

    def session(self) -> dict:
        got = self._get(f"/api/db/session?id={self.session_id}")
        body = got["body"]
        return body.get("session") or body

    # -- actions ----------------------------------------------------------------------
    def create(self) -> None:
        world = json.loads(WORLD.read_text(encoding="utf-8"))
        loaded = self._post("/api/group/load", world)
        pack = loaded["body"]["pack"]
        made = self._post("/api/group/simulation/create", {
            "pack": pack, "state": pack.get("state") or {}, "history": [], "title": self.scene.title,
            "living_world_enabled": True,
        })
        assert made.get("code", 200) == 200, made
        self.session_id = made["body"]["session_id"]

    def turn(self, action: dict) -> None:
        s = self.session()
        depth, force, reason, text = 0, None, None, action.get("text", "")
        regen = action.get("regenerate_index")
        n = 0
        while True:
            n += 1
            self.transport.line = action
            self.transport._writer_i = 0 if n == 1 else self.transport._writer_i
            req = {
                "session_id": self.session_id,
                **({"regenerate_index": regen} if regen is not None else {}),
                "request_id": f"req-{len(self.turns) + 1}",
                "pack": s["pack"],
                "state": s["state"],
                "history": [] if regen is not None else rp_history(s["history"]),
                "user_msg": text,
                "turn_source": "npc_chain" if depth > 0 else "user",
                "channel_override": "auto",
                "force_speaker": force,
                "force_reason": reason,
                "options": self.scene.options,
                **({"reply_to": action["reply_to"]} if action.get("reply_to") and text else {}),
                **({k: action[k] for k in ("camera_location", "director_note") if k in action} if depth == 0 else {}),
            }
            events: list[dict] = []
            self.server.Handler._group_turn(self._handler(), req, emit_callback=events.append)
            self.turns.append({"action": {k: v for k, v in action.items() if k not in ("writer", "logic", "decision")},
                               "depth": depth, "events": [e for e in events if e.get("type") != "heartbeat"]})
            commit = next((e for e in events if e.get("type") == "commit"), None)
            if not commit or any(e.get("type") == "error" for e in events):
                return
            s = self.session()
            info = commit.get("info") or {}
            nxt = info.get("next_speaker")
            chain_max = int(self.scene.options.get("chain_max") or 0)
            can_chain = depth < chain_max or (info.get("collective_all") and depth < 7) or (info.get("scripted") and depth < 12)
            if (regen is None or info.get("scripted")) and nxt and chain_max > 0 and can_chain and not action.get("no_chain"):
                depth, force, text, regen = depth + 1, nxt, "", None
                reason = "phản ứng dây chuyền: " + (info.get("next_why") or "chen vào sau lượt trước")
                continue
            return

    def _handler(self):
        h = object.__new__(self.server.Handler)
        h.headers = {}
        return h

    def run(self) -> dict:
        self.create()
        steps = []
        for action in self.scene.actions:
            kind = action.get("kind", "turn")
            if kind == "turn":
                self.turn(action)
                continue
            s = self.session()
            rev = s["state"].get("simulation_revision") or 0
            if kind == "director":
                out = self._post("/api/group/director", {"session_id": self.session_id, "simulation_revision": rev,
                                                          "command": action["command"]})
            elif kind == "delete":
                index = action["index"] if action["index"] >= 0 else len(s["history"]) + action["index"]
                out = self._post("/api/group/simulation/delete", {"session_id": self.session_id,
                                                                   "simulation_revision": rev, "index": index})
            elif kind == "script":
                out = self._post("/api/group/simulation/script", {"session_id": self.session_id, "action": action["action"]})
            elif kind == "edit":
                out = self._post("/api/group/simulation/edit", {"session_id": self.session_id, "simulation_revision": rev,
                                                                 "index": action["index"], "content": action["content"]})
            elif kind == "event":
                out = self._post("/api/group/event", {"session_id": self.session_id, "simulation_revision": rev,
                                                       "location_id": action.get("location_id"), "text": action["text"]})
            elif kind == "regenerate":
                index = action["index"] if action["index"] >= 0 else len(s["history"]) + action["index"]
                self.turn({**action, "kind": "turn", "regenerate_index": index, "text": ""})
                continue
            else:
                raise ValueError(kind)
            body = out.get("body") or {}
            steps.append({"action": action, "code": out.get("code", 200),
                          "result": {k: v for k, v in body.items() if k not in ("state", "history")}})
            self.turns.append({"action": action, "result": steps[-1]["result"], "code": steps[-1]["code"]})
        final = self.session()
        return normalize({
            "scene": self.scene.id,
            "title": self.scene.title,
            "requests": self.transport.calls,
            "turns": self.turns,
            "final": {"state": final.get("state"), "history": final.get("history")},
        })


def rp_history(history: list[dict]) -> list[dict]:
    """webapp/src/api.ts rpHistory."""
    out = []
    for m in history:
        if m.get("in_context") is False or m.get("speaker") == "command":
            continue
        item = {k: m.get(k) for k in ("turn_id", "speaker", "content", "channel_type", "witnesses")}
        for k in ("delivery_state", "observers", "events"):
            if m.get(k):
                item[k] = m[k]
        out.append(item)
    return out


def play(scene: Scene, tmp: Path) -> dict:
    """Run one scene in a fresh database and return its normalized record."""
    from rplab.epistemic import embeddings
    from rplab.pipeline import v3_pipeline
    from rplab.providers import or_routing
    from rplab.storage import vault_ctx
    from web import server

    runner = Runner(tmp, scene)
    counter = iter(range(1, 1_000_000))
    # Session ids seed per-turn choices (ambient reactions): fixed ids keep a scene reproducible.
    fixed_uuid4 = lambda: uuid.UUID(int=(0x5EED << 96) + next(counter), version=4)  # noqa: E731
    db_path = str(tmp / "snapshot.db")
    with ExitStack() as stack:
        for p in (
            patch.object(server.db, "DB_PATH", db_path),
            patch.object(server.prompts, "TRACES_DIR", str(tmp)),
            patch.dict(server.prompts._TRACE_MEM, {}, clear=True),
            patch.dict(server.prompts._LAST_PREFIX, {}, clear=True),
            patch.object(urllib.request, "urlopen", runner.transport),
            patch.object(server, "threading", _inline_threading()),
            patch.object(v3_pipeline, "_in_background", lambda job: job()),
            patch.object(or_routing, "endpoints_for", lambda model, key: None),
            patch.dict(embeddings._QUERY_MEMO, {}, clear=True),
            patch.object(uuid, "uuid4", fixed_uuid4),
        ):
            stack.enter_context(p)
        for name in ("CONSOLIDATION_JOBS", "MEMORY_ATOM_JOBS", "OFFSCREEN_JOBS"):
            jobs = getattr(server, name, None)
            if isinstance(jobs, dict):
                stack.enter_context(patch.dict(jobs, {}, clear=True))
        server.db.init_db(db_path)
        stack.enter_context(vault_ctx.use({"id": "vault-snapshot", "name": "snapshot", "owner": False,
                                           "keys": dict(FAKE_KEYS)}))
        return runner.run()


def snapshot_path(scene_id: str) -> Path:
    return SNAPSHOT_DIR / f"{scene_id}.json"


def dump(record: dict) -> str:
    return json.dumps(record, ensure_ascii=False, indent=1, sort_keys=False) + "\n"


def first_difference(a: Any, b: Any, path: str = "$") -> str | None:
    if type(a) is not type(b):
        return f"{path}: {type(a).__name__} != {type(b).__name__}"
    if isinstance(a, dict):
        for k in list(dict.fromkeys(list(a) + list(b))):
            if k not in a:
                return f"{path}.{k}: missing in snapshot"
            if k not in b:
                return f"{path}.{k}: missing now"
            d = first_difference(a[k], b[k], f"{path}.{k}")
            if d:
                return d
        return None
    if isinstance(a, list):
        for i, (x, y) in enumerate(zip(a, b)):
            d = first_difference(x, y, f"{path}[{i}]")
            if d:
                return d
        if len(a) != len(b):
            return f"{path}: length {len(a)} != {len(b)}"
        return None
    if a != b:
        return f"{path}: {json.dumps(a, ensure_ascii=False)[:200]} != {json.dumps(b, ensure_ascii=False)[:200]}"
    return None
