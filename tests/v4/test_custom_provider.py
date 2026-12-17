"""The OpenAI-compatible ("custom") provider: a self-hosted model such as Gemma 4 on llama.cpp behind a Cloudflare tunnel."""

import io
import json
import urllib.error
import urllib.request

from rplab.providers import decisions, endpoints, llm
from rplab.storage import settings, vault, vault_ctx

SSE = (
    'data: {"choices":[{"delta":{"reasoning_content":"nghĩ "},"index":0}]}\n\n'
    'data: {"choices":[{"delta":{"content":"Chào."},"finish_reason":"stop","index":0}]}\n\n'
    'data: {"choices":[],"usage":{"prompt_tokens":24,"completion_tokens":95}}\n\n'
    "data: [DONE]\n\n"
).encode("utf-8")


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def _env(values):
    return lambda name: values.get(name, "")


# ---- request body -------------------------------------------------------------------------
def test_reasoning_off_reaches_llama_cpp_and_deepseek_style_servers():
    body = llm.build_openai_body([], {"provider": "custom", "model": "m", "reasoning": "off"})
    assert body["thinking"] == {"type": "disabled"}
    assert body["chat_template_kwargs"] == {"enable_thinking": False}
    assert "reasoning_effort" not in body
    assert body["stream_options"] == {"include_usage": True}


def test_reasoning_levels_turn_thinking_on():
    high = llm.build_openai_body([], {"provider": "custom", "model": "m", "reasoning": "high"})
    assert high["chat_template_kwargs"] == {"enable_thinking": True}
    assert high["thinking"] == {"type": "enabled"}
    assert high["reasoning_effort"] == "high"
    auto = llm.build_openai_body([], {"provider": "custom", "model": "m", "reasoning": "auto"})
    assert auto["chat_template_kwargs"] == {"enable_thinking": True}
    assert "reasoning_effort" not in auto


def test_pasted_endpoint_is_reduced_to_the_api_root():
    for raw in ("https://x.test/v1", "https://x.test/v1/", "https://x.test/v1/chat/completions", "https://x.test/v1/models"):
        assert llm.custom_base_url(raw) == "https://x.test/v1"
    assert llm.custom_base_url("  ") == ""


# ---- writer stream ------------------------------------------------------------------------
def test_writer_stream_uses_the_vault_key_and_names_the_provider():
    calls = []

    def fake_open(url, body, headers):
        calls.append((url, body, headers))
        return _Resp(SSE)

    events = list(llm.stream_openai(
        [{"role": "user", "content": "Hi"}],
        {"provider": "custom", "model": "google/gemma-4-26B-A4B-it-Q5_K_M", "base_url": "https://x.test/v1/chat/completions"},
        env_fn=_env({"CUSTOM_API_KEY": "ck-vault"}), open_stream_fn=fake_open,
    ))
    assert calls[0][0] == "https://x.test/v1/chat/completions"
    assert calls[0][2]["Authorization"] == "Bearer ck-vault"
    assert "".join(e["text"] for e in events if e["type"] == "content") == "Chào."
    assert "".join(e["text"] for e in events if e["type"] == "reasoning") == "nghĩ "
    usage = next(e for e in events if e["type"] == "usage")
    assert usage["provider"] == "custom" and usage["completion_tokens"] == 95


def test_settings_and_turn_options_never_carry_a_key():
    """The old settings page saved its own key; a stale one sent instead of the vault's got 401."""
    old = {"provider": "custom", "api_key": "old-page", "extract_api_key": "lk", "embed_api_key": "ek",
           "fallback_api_key": "fk", "translate_enabled": True, "judge_model": "x", "model": "m"}
    clean, keys = settings.migrate_settings(old)
    assert clean == {"provider": "custom", "model": "m", "settings_version": settings.SETTINGS_VERSION}
    assert keys == {"LOGIC_API_KEY": "lk", "CUSTOM_API_KEY": "old-page"}
    assert settings.strip_secrets(old) == {"provider": "custom", "translate_enabled": True, "judge_model": "x", "model": "m"}
    assert settings.is_current(clean) and not settings.is_current(old)


def test_writer_with_a_stale_settings_key_sends_the_vault_key():
    calls = []

    def fake_open(url, body, headers):
        calls.append(headers)
        return _Resp(SSE)

    list(llm.stream_openai([{"role": "user", "content": "Hi"}],
                           {"provider": "custom", "model": "m", "base_url": "https://x.test/v1", "api_key": "stale-from-dec-10"},
                           env_fn=_env({"CUSTOM_API_KEY": "ck-vault"}), open_stream_fn=fake_open))
    assert calls[0]["Authorization"] == "Bearer ck-vault"


def test_server_refusing_unknown_fields_is_asked_again_without_them():
    bodies = []

    def fake_open(url, body, headers):
        bodies.append(body)
        if len(bodies) == 1:
            raise RuntimeError("HTTP 400: Unrecognized request argument supplied: thinking")
        return _Resp(SSE)

    events = list(llm.stream_openai([{"role": "user", "content": "Hi"}], {"provider": "custom", "model": "m", "base_url": "https://x.test/v1"},
                                    env_fn=_env({}), open_stream_fn=fake_open))
    assert "thinking" in bodies[0] and "chat_template_kwargs" in bodies[0]
    assert not set(llm.CUSTOM_OPTIONAL_FIELDS) & set(bodies[1])
    assert bodies[1]["messages"] == bodies[0]["messages"]
    assert "".join(e["text"] for e in events if e["type"] == "content") == "Chào."


def test_other_errors_are_not_retried():
    def fake_open(url, body, headers):
        raise RuntimeError("HTTP 401: bad key")

    try:
        list(llm.stream_openai([], {"provider": "custom", "model": "m", "base_url": "https://x.test/v1"}, env_fn=_env({}), open_stream_fn=fake_open))
    except RuntimeError as err:
        assert "401" in str(err)
    else:
        raise AssertionError("expected the 401 to surface")


# ---- user agent ---------------------------------------------------------------------------
def test_every_request_names_rp_lab_instead_of_python_urllib(monkeypatch):
    """Cloudflare answers the default "Python-urllib/3.x" with 403 (error 1010)."""
    seen = []

    def fake_urlopen(req, timeout=None):
        seen.append(req.get_header("User-agent"))
        return _Resp(json.dumps({"choices": [{"message": {"content": "{}"}}], "data": []}).encode())

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    llm.open_stream("https://x.test/v1/chat/completions", {}, {})
    decisions._post_headers("https://x.test/v1/chat/completions", {}, {"model": "m"})
    llm.list_models_detailed("custom", base_url="https://x.test/v1", env_fn=_env({}))
    assert seen == ["RP-Lab/4"] * 3


def test_a_request_that_never_reached_the_server_is_sent_again(monkeypatch):
    """A TLS handshake reset on the way to a Cloudflare tunnel; the answer itself is never retried."""
    calls = []

    def flaky(req, timeout=None):
        calls.append(req.full_url)
        if len(calls) == 1:
            raise urllib.error.URLError(ConnectionResetError(10054, "forcibly closed"))
        return _Resp(json.dumps({"choices": [{"message": {"content": "{}"}}]}).encode())

    monkeypatch.setattr(urllib.request, "urlopen", flaky)
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)
    monkeypatch.setattr(decisions.time, "sleep", lambda s: None)
    llm.open_stream("https://x.test/v1/chat/completions", {}, {})
    assert len(calls) == 2
    calls.clear()
    assert decisions._post_headers("https://x.test/v1/chat/completions", {}, {"model": "m"})["choices"]
    assert len(calls) == 2

    def refused(req, timeout=None):
        calls.append(req.full_url)
        raise urllib.error.HTTPError(req.full_url, 401, "Unauthorized", {}, io.BytesIO(b"bad key"))

    calls.clear()
    monkeypatch.setattr(urllib.request, "urlopen", refused)
    try:
        llm.open_stream("https://x.test/v1/chat/completions", {}, {})
    except RuntimeError as err:
        assert "HTTP 401" in str(err)
    assert len(calls) == 1


def test_model_list_reads_the_server_with_the_vault_key(monkeypatch):
    seen = []

    def fake_urlopen(req, timeout=None):
        seen.append((req.full_url, req.get_header("Authorization")))
        return _Resp(json.dumps({"object": "list", "data": [{"id": "google/gemma-4-26B-A4B-it-Q5_K_M"}]}).encode())

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    out = llm.list_models_detailed("custom", base_url="https://x.test/v1/", env_fn=_env({"CUSTOM_API_KEY": "ck"}))
    assert out["models"] == ["google/gemma-4-26B-A4B-it-Q5_K_M"]
    assert seen == [("https://x.test/v1/models", "Bearer ck")]


def test_model_list_says_where_the_key_goes_when_refused(monkeypatch):
    def fake_urlopen(req, timeout=None):
        raise urllib.error.HTTPError(req.full_url, 401, "Unauthorized", {}, io.BytesIO(b""))

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    try:
        llm.list_models_detailed("custom", base_url="https://x.test/v1", env_fn=_env({}))
    except RuntimeError as err:
        assert "401" in str(err) and "Vault" in str(err)
    else:
        raise AssertionError("expected the refusal to surface")


# ---- Logic (extract_json) -----------------------------------------------------------------
def _fake_post(replies):
    sent = []

    def post(url, headers, body):
        sent.append({"url": url, "headers": headers, "body": body})
        reply = replies[len(sent) - 1]
        if isinstance(reply, Exception):
            raise reply
        return reply

    return sent, post


def _answer(content, finish="stop"):
    return {"choices": [{"message": {"content": content, "reasoning_content": "..."}, "finish_reason": finish}]}


def test_logic_asks_for_json_with_thinking_on_and_the_vault_key(monkeypatch):
    sent, post = _fake_post([_answer('{"intent":"talk"}')])
    monkeypatch.setattr(decisions, "_custom_chat", post)
    spec = {"provider": "custom", "model": "g", "base_url": "https://x.test/v1", "key": "ck", "reasoning": "medium"}
    parsed, cost = decisions.extract_json("", spec, "sys", "usr")
    assert parsed == {"intent": "talk"} and cost == 0.0
    body = sent[0]["body"]
    assert body["response_format"] == {"type": "json_object"}
    assert body["chat_template_kwargs"] == {"enable_thinking": True}
    assert body["reasoning_effort"] == "medium"
    assert sent[0]["headers"]["Authorization"] == "Bearer ck"
    assert body["stream"] is True


def test_logic_reply_is_read_as_a_stream_so_proxies_keep_the_connection(monkeypatch):
    """Cloudflare drops a request with no answer after ~100 s; a thinking Logic call takes longer."""
    sse = (
        'data: {"id":"g1","choices":[{"delta":{"reasoning_content":"..."}}]}\n\n'
        'data: {"id":"g1","choices":[{"delta":{"content":"{\\"a\\":"}}]}\n\n'
        'data: {"id":"g1","choices":[{"delta":{"content":"3}"},"finish_reason":"stop"}]}\n\n'
        'data: {"id":"g1","choices":[],"usage":{"prompt_tokens":8400,"completion_tokens":900}}\n\n'
        "data: [DONE]\n\n"
    ).encode("utf-8")
    opened, rows = [], []
    monkeypatch.setattr(llm, "open_stream", lambda url, body, headers: opened.append(body) or _Resp(sse))
    monkeypatch.setattr(decisions.spend, "record", lambda usage, **kw: rows.append((usage, kw)))
    parsed, _ = decisions.extract_json("", {"provider": "custom", "model": "g", "base_url": "https://x.test/v1"}, "sys", "usr")
    assert parsed == {"a": 3}
    assert opened[0]["stream"] is True
    assert rows == [({"prompt_tokens": 8400, "completion_tokens": 900},
                     {"model": "g", "provider": "custom", "kind": "extract", "gen_id": "g1"})]


def test_logic_falls_back_without_json_mode_when_refused(monkeypatch):
    sent, post = _fake_post([RuntimeError("HTTP 400: response_format not supported"), _answer('{"a":1}')])
    monkeypatch.setattr(decisions, "_custom_chat", post)
    parsed, _ = decisions.extract_json("", {"provider": "custom", "model": "g", "base_url": "https://x.test/v1"}, "sys", "usr")
    assert parsed == {"a": 1}
    assert "response_format" in sent[0]["body"] and "response_format" not in sent[1]["body"]


def test_logic_thinking_past_the_ceiling_is_asked_again_without_thinking(monkeypatch):
    sent, post = _fake_post([_answer("", finish="length"), _answer('{"a":2}')])
    monkeypatch.setattr(decisions, "_custom_chat", post)
    spec = {"provider": "custom", "model": "g", "base_url": "https://x.test/v1", "reasoning": "high"}
    parsed, _ = decisions.extract_json("", spec, "sys", "usr")
    assert parsed["a"] == 2 and parsed["_logic_retry"]["reason"] == "reasoning_truncated"
    second = sent[1]["body"]
    assert second["chat_template_kwargs"] == {"enable_thinking": False}
    assert "reasoning_effort" not in second


def test_logic_on_the_writers_server_needs_no_second_url_or_key():
    keys = _env({"CUSTOM_API_KEY": "wk"})
    _, spec = decisions.decision_models({
        "provider": "custom", "model": "gemma", "base_url": "https://x.test/v1",
        "extract_provider": "custom", "extract_model": "",
    }, keys)
    assert spec["base_url"] == "https://x.test/v1" and spec["key"] == "wk" and spec["model"] == "gemma"
    _, own = decisions.decision_models({
        "provider": "venice", "base_url": "https://writer.test/v1",
        "extract_provider": "custom", "extract_model": "m", "extract_base_url": "https://logic.test/v1",
    }, keys)
    assert own["base_url"] == "https://logic.test/v1" and own["key"] == "wk"
    _, typed = decisions.decision_models({
        "provider": "custom", "base_url": "https://writer.test/v1",
        "extract_provider": "custom", "extract_base_url": "https://logic.test/v1",
    }, _env({"CUSTOM_API_KEY": "wk", "LOGIC_API_KEY": "lk"}))
    assert typed["base_url"] == "https://logic.test/v1" and typed["key"] == "lk"


def test_logic_key_order_own_server_then_the_providers_key(monkeypatch):
    def key_sent(options, keys):
        sent, post = _fake_post([_answer('{"a":1}')])
        monkeypatch.setattr(decisions, "_custom_chat", post)
        _, spec = decisions.decision_models({"provider": "custom", "base_url": "https://w.test/v1", "extract_provider": "custom",
                                             "extract_model": "g", **options}, _env(keys))
        decisions.extract_json("", spec, "sys", "usr")
        return sent[0]["headers"].get("Authorization")

    own = {"extract_base_url": "https://logic.test/v1"}
    assert key_sent({}, {"CUSTOM_API_KEY": "vault", "LOGIC_API_KEY": "own"}) == "Bearer vault"
    assert key_sent(own, {"CUSTOM_API_KEY": "vault", "LOGIC_API_KEY": "own"}) == "Bearer own"
    assert key_sent(own, {"CUSTOM_API_KEY": "vault"}) == "Bearer vault"
    assert key_sent(own, {}) is None


# ---- vault --------------------------------------------------------------------------------
def test_vault_keeps_the_custom_key_and_serves_it_to_the_provider():
    assert {"CUSTOM_API_KEY", "LOGIC_API_KEY"} <= set(vault.SECRET_NAMES)
    assert vault.SECRET_NAMES is vault_ctx.SECRET_NAMES
    with vault_ctx.use({"id": "v_x", "name": "friend", "owner": False, "keys": {"CUSTOM_API_KEY": "ck-friend"}}):
        assert endpoints.provider_key("custom") == "ck-friend"
        assert endpoints.logic_endpoint({"extract_provider": "custom", "extract_base_url": "https://l.test/v1"})["key"] == "ck-friend"
        assert endpoints.provider_key("venice") == ""  # a friend's vault never falls back to the owner's .env



# VPS errors.log 2026-12-17: "HTTP 530: error code: 1033" and "Unknown model; use /v1/models".
ERR_URL = "https://inference.example/v1/chat/completions"


def test_a_tunnel_that_is_down_is_named():
    text = llm.http_error_text(530, "error code: 1033", ERR_URL)
    assert text.startswith("Server tự host đang không truy cập được")
    assert "HTTP 530" in text


def test_an_unknown_model_lists_what_the_server_runs(monkeypatch):
    monkeypatch.setattr(llm, "_served_models", lambda url, headers: ["google/gemma-4-26B-A4B-it"])
    text = llm.http_error_text(400, '{"detail":"Unknown model; use /v1/models"}', ERR_URL,
                               {"model": "google/gemma-4-26B-A4B-it-Q4_K_M"})
    assert "Server không có model 'google/gemma-4-26B-A4B-it-Q4_K_M'" in text
    assert "Server đang chạy: google/gemma-4-26B-A4B-it." in text


def test_logic_retries_without_response_format_on_structured_output_failed(monkeypatch):
    err = RuntimeError(
        '{"type": "structured_output_failed", "code": "structured_output_failed", '
        '"message": "model did not return valid JSON: Expecting \',\' delimiter"}'
    )
    sent, post = _fake_post([err, _answer('{"ok":true}')])
    monkeypatch.setattr(decisions, "_custom_chat", post)
    spec = {"provider": "custom", "model": "g", "base_url": "https://x.test/v1", "reasoning": "medium"}
    parsed, _ = decisions.extract_json("", spec, "sys", "usr")
    assert parsed == {"ok": True}
    assert len(sent) == 2
    assert "response_format" in sent[0]["body"]
    assert "response_format" not in sent[1]["body"]
    assert sent[1]["body"]["chat_template_kwargs"] == {"enable_thinking": True}


def test_logic_shrinks_max_tokens_on_context_limit_400(monkeypatch):
    err = RuntimeError('HTTP 400: {"detail":"max_tokens outside configured context"}')
    sent, post = _fake_post([err, _answer('{"ok":2}')])
    monkeypatch.setattr(decisions, "_custom_chat", post)
    spec = {"provider": "custom", "model": "g", "base_url": "https://x.test/v1", "reasoning": "auto"}
    parsed, _ = decisions.extract_json("", spec, "sys", "usr", max_tokens=5500)
    assert parsed == {"ok": 2}
    assert len(sent) == 2
    assert sent[0]["body"]["max_tokens"] == 6000
    assert sent[1]["body"]["max_tokens"] == 3072
    assert sent[1]["body"]["chat_template_kwargs"] == {"enable_thinking": False}
    assert "reasoning_effort" not in sent[1]["body"]


def test_openrouter_errors_keep_their_shape():
    text = llm.http_error_text(404, '{"error":{"message":"model not found"}}', "https://openrouter.ai/api/v1/chat/completions")
    assert text.startswith("HTTP 404")
