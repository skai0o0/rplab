"""A turn survives a busy provider, and a client that lost its stream can ask how the turn ended."""

from __future__ import annotations

import io
import os
import tempfile
import threading
import urllib.error
import urllib.request
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from rplab import turn_registry
from rplab.pipeline import request_budget
from rplab.providers import decisions, llm
from rplab.storage import db, vault
from tests.v4.test_single_and_playground import _parse_sse, _sample_char
from web import server as legacy, v4_app

URL = "https://x.test/v1"
OK = (b'data: {"choices":[{"delta":{"content":"Ch\xc3\xa0o."},"finish_reason":"stop"}]}\n\n' b"data: [DONE]\n\n")
BUSY_IN_STREAM = b': PROCESSING\n\ndata: {"error":{"code":502,"message":"Provider returned error"}}\n\n'


class _Resp(io.BytesIO):
    pass


def _http(code, headers=None):
    return urllib.error.HTTPError(URL, code, "x", headers or {}, io.BytesIO(b'{"error":{"message":"busy"}}'))


@pytest.fixture
def answers(monkeypatch):
    """Queue of what the server answers; also returns the requests sent and the waits between them."""
    queue, sent, waits = [], [], []

    def fake_urlopen(req, timeout=None):
        sent.append(req.full_url)
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return _Resp(item)

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(llm.time, "sleep", waits.append)
    return queue, sent, waits


def _write():
    opts = {"provider": "custom", "model": "m", "base_url": URL}
    return "".join(e["text"] for e in llm.stream_openai([], opts, env_fn=lambda n: "") if e["type"] == "content")


# ---- busy provider ------------------------------------------------------------------------
@pytest.mark.parametrize("first", [_http(429), _http(503), BUSY_IN_STREAM])
def test_writer_asks_again_when_the_provider_is_busy(answers, first):
    queue, sent, waits = answers
    queue += [first, OK]
    assert _write() == "Chào."
    assert (len(sent), waits) == (2, [2])


def test_retry_after_is_followed_up_to_a_limit(answers):
    queue, _, waits = answers
    queue += [_http(429, {"Retry-After": "7"}), _http(429, {"Retry-After": "600"}), OK]
    assert _write() == "Chào."
    assert waits == [7, llm.MAX_RETRY_WAIT]


def test_a_provider_that_stays_busy_fails_after_three_tries(answers):
    queue, sent, _ = answers
    queue += [_http(503), _http(503), _http(503)]
    with pytest.raises(RuntimeError, match="HTTP 503"):
        _write()
    assert len(sent) == 3


def test_nothing_is_asked_twice_once_text_has_arrived_or_for_a_real_refusal(answers):
    queue, sent, _ = answers
    queue += [b'data: {"choices":[{"delta":{"content":"Ch"}}]}\n\n' + BUSY_IN_STREAM]
    with pytest.raises(RuntimeError, match="Provider returned error"):
        _write()
    queue += [_http(401)]
    with pytest.raises(RuntimeError, match="HTTP 401"):
        _write()
    assert len(sent) == 2


@pytest.mark.parametrize("first", [_http(503), BUSY_IN_STREAM])
def test_self_hosted_logic_follows_the_same_rule(answers, first):
    queue, sent, _ = answers
    queue += [first, OK]
    assert decisions._custom_chat(URL + "/chat/completions", {}, {"model": "m"})["choices"][0]["message"]["content"] == "Chào."
    assert len(sent) == 2


def test_a_budgeted_run_never_retries(answers):
    queue, sent, _ = answers
    queue += [_http(503), OK]
    with request_budget.turn(limit=3), request_budget.role("writer"), pytest.raises(RuntimeError, match="HTTP 503"):
        _write()
    assert len(sent) == 1


# ---- how a turn ended ---------------------------------------------------------------------
@pytest.fixture
def client():
    with tempfile.TemporaryDirectory() as tmp, patch.object(db, "DB_PATH", os.path.join(tmp, "t.db")), \
            patch.object(legacy.prompts, "TRACES_DIR", tmp), \
            patch.dict(v4_app._SESSIONS, {}, clear=True), patch.dict(v4_app._FAILS, {}, clear=True), \
            patch.dict(turn_registry._TURNS, {}, clear=True), patch.dict(turn_registry._STOPS, {}, clear=True), \
            patch.dict("os.environ", {"OPENROUTER_API_KEY": "test-or-key"}):
        db.init_db(db.DB_PATH)
        vault.create_vault("Owner", "owner-key-turns-1234", owner=True)
        vault.create_vault("Bạn", "friend-key-turns-1234")
        c = TestClient(v4_app.app)
        assert c.post("/v4/vault/unlock", json={"key": "owner-key-turns-1234"}).status_code == 200
        yield c


def _single(c) -> str:
    item = c.post("/v4/library", json={"kind": "char", "data": _sample_char()}).json()["item"]
    return c.post("/v4/single/create", json={"card_id": item["id"], "user_name": "Minh", "engine_mode": "direct"}).json()["session_id"]


def _status(c, sid, rid):
    return c.get("/v4/turns/status", params={"session_id": sid, "request_id": rid}).json()


def _turn(c, sid, rid, stream, **extra):
    def writer(msgs, o, **kw):
        yield {"type": "request", "url": "u", "body": {}}
        yield from stream()

    with patch.object(llm, "stream_openai", writer), patch.object(llm, "stream_gemini", writer):
        return _parse_sse(c.post(f"/v4/single/{sid}/turn", json={"request_id": rid, "user_msg": "Chào Lan", **extra}).text)


def _reply():
    yield {"type": "content", "text": '*Lan cười.* "Tới rồi hả?"'}
    yield {"type": "usage"}


def _broken():
    raise RuntimeError("HTTP 503: busy")
    yield


def test_status_tells_saved_failed_and_never_seen_apart(client):
    sid = _single(client)
    assert _status(client, sid, "r0")["status"] == "unknown"
    assert any(e["type"] == "error" for e in _turn(client, sid, "r1", _broken))
    assert _status(client, sid, "r1") == {"status": "failed", "reason": "HTTP 503: busy", "info": {}}
    assert any(e["type"] == "commit" for e in _turn(client, sid, "r2", _reply))
    saved = _status(client, sid, "r2")
    assert (saved["status"], saved["info"]["engine"]) == ("saved", "v3")  # the handoff travels with it
    turn_registry._TURNS.clear()  # the server restarted: the database still knows the saved turn
    assert _status(client, sid, "r2")["status"] == "saved"
    assert _status(client, sid, "r1")["status"] == "unknown"


def test_a_stopped_single_turn_is_never_saved(client):
    sid = _single(client)

    def stopped_midway():
        yield {"type": "content", "text": "*Lan "}
        assert _status(client, sid, "r1")["status"] == "running"
        assert turn_registry.running_count() == 1
        assert client.post("/v4/turns/stop", json={"session_id": sid, "request_id": "r1"}).json() == {"ok": True}
        yield {"type": "content", "text": 'cười.*'}

    evs = _turn(client, sid, "r1", stopped_midway)
    assert not any(e["type"] in ("commit", "error") for e in evs)
    assert _status(client, sid, "r1")["status"] == "stopped"
    assert db.get_session(sid)["history"] == []
    assert turn_registry.running_count() == 0


def test_a_stop_after_the_save_changes_nothing(client):
    sid = _single(client)
    _turn(client, sid, "r1", _reply)
    client.post("/v4/turns/stop", json={"session_id": sid, "request_id": "r1"})
    assert _status(client, sid, "r1")["status"] == "saved"
    assert not turn_registry.cancelled("r1")


def test_a_single_turn_sent_from_an_old_screen_is_refused(client):
    """The first answer was saved while the phone slept: sending the same words again must not double it."""
    sid = _single(client)
    _turn(client, sid, "r1", _reply, simulation_revision=0)
    evs = _turn(client, sid, "r2", _reply, simulation_revision=0)
    assert "Phiên đã thay đổi" in next(e["text"] for e in evs if e["type"] == "error")
    assert len(db.get_session(sid)["history"]) == 2


def test_turns_of_another_vault_stay_private(client):
    sid = _single(client)
    _turn(client, sid, "r1", _reply)
    other = TestClient(v4_app.app)
    assert other.get("/v4/turns/status", params={"session_id": sid, "request_id": "r1"}).status_code == 401
    other.post("/v4/vault/unlock", json={"key": "friend-key-turns-1234"})
    assert other.get("/v4/turns/status", params={"session_id": sid, "request_id": "r1"}).status_code == 403
    assert other.post("/v4/turns/stop", json={"session_id": sid, "request_id": "r1"}).status_code == 403
    assert other.get("/v4/turns/running").status_code == 403  # not from the server itself


def test_group_turns_are_tracked_too(client):
    """A failure before the first event (a broken request) still ends the turn."""
    h = object.__new__(legacy.Handler)
    with pytest.raises(KeyError):
        h._group_turn({"request_id": "g1", "session_id": "s1"}, emit_callback=lambda ev: None)
    assert turn_registry.status("g1", "s1")["status"] == "failed"
    assert turn_registry.status("g1", "other")["status"] == "unknown"


def test_running_turns_are_counted_across_threads():
    with patch.dict(turn_registry._TURNS, {}, clear=True):
        inside, leave = threading.Event(), threading.Event()

        def work():
            with turn_registry.track("t1", "s"):
                inside.set()
                leave.wait(5)

        t = threading.Thread(target=work)
        t.start()
        inside.wait(5)
        assert turn_registry.running_count() == 1
        leave.set()
        t.join(5)
        assert turn_registry.running_count() == 0
