"""Offline tests for agy_byom streaming, decision model listing, multi-provider extract_json, and Writer fallback."""

import copy
import importlib
import io
import json
import sys
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch


from web import server
from rplab.providers import decisions
from rplab.pipeline import group, judge, orchestrator as turn_pipeline, writer as turn_writer


class _FakeHTTPResp:
    def __init__(self, payload_bytes):
        self._buf = io.BytesIO(payload_bytes)

    def read(self, n=-1):
        return self._buf.read(n)

    def read1(self, n=-1):
        return self._buf.read1(n)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class ProviderRoutingTests(unittest.TestCase):
    def test_stream_gemini_agy_byom_thinking_and_inline_thought_split(self):
        sse_payload = (
            'data: {"candidates":[{"content":{"role":"model","parts":[{"text":"<tho"}]},"index":0}],"modelVersion":"chatgpt-sub/gpt-6-luna"}\n\n'
            'data: {"candidates":[{"content":{"role":"model","parts":[{"text":"ught>plan step\\n"}]},"index":0}],"modelVersion":"chatgpt-sub/gpt-6-luna"}\n\n'
            'data: {"candidates":[{"content":{"role":"model","parts":[{"text":"</thought>\\n\\nXin chào bạn."}]},"index":0}],"modelVersion":"chatgpt-sub/gpt-6-luna"}\n\n'
            'data: {"candidates":[{"content":{"role":"model","parts":[]},"finishReason":"STOP","index":0}],"usageMetadata":{"promptTokenCount":12,"candidatesTokenCount":6},"modelVersion":"chatgpt-sub/gpt-6-luna"}\n\n'
        ).encode("utf-8")

        calls = []

        def fake_open_stream(url, body, headers):
            calls.append((url, body, headers))
            return _FakeHTTPResp(sse_payload)

        with patch.object(server, "open_stream", side_effect=fake_open_stream):
            events_off = list(server.stream_gemini(
                [{"role": "user", "content": "Hi"}],
                {"provider": "agy_byom", "model": "gpt-6-luna", "reasoning": "off", "agy_byom_url": "http://127.0.0.1:24180"},
            ))
            events_auto = list(server.stream_gemini(
                [{"role": "user", "content": "Hi"}],
                {"provider": "agy_byom", "model": "gpt-6-luna", "reasoning": "auto"},
            ))
            events_high = list(server.stream_gemini(
                [{"role": "user", "content": "Hi"}],
                {"provider": "agy_byom", "model": "gpt-6-luna", "reasoning": "high"},
            ))

        self.assertNotIn("thinkingConfig", calls[0][1]["generationConfig"])
        self.assertNotIn("safetySettings", calls[0][1])
        self.assertNotIn("thinkingConfig", calls[1][1]["generationConfig"])
        self.assertEqual(calls[2][1]["generationConfig"]["thinkingConfig"], {"thinkingLevel": "high", "includeThoughts": True})

        reason_txt = "".join(e["text"] for e in events_off if e["type"] == "reasoning")
        content_txt = "".join(e["text"] for e in events_off if e["type"] == "content")
        usage_ev = next(e for e in events_off if e["type"] == "usage")
        self.assertEqual(reason_txt.strip(), "plan step")
        self.assertEqual(content_txt.strip(), "Xin chào bạn.")
        self.assertEqual(usage_ev["cost"], 0.0)
        self.assertEqual(usage_ev["provider"], "agy_byom/chatgpt-sub/gpt-6-luna")

    def test_stream_gemini_agy_byom_retries_on_http_400_thinking(self):
        sse_ok = (
            'data: {"candidates":[{"content":{"role":"model","parts":[{"text":"OK"}]},"finishReason":"STOP","index":0}],"modelVersion":"gemini-api/gemma-4-31b-it"}\n\n'
        ).encode("utf-8")
        bodies = []

        def fake_open_stream(url, body, headers):
            bodies.append(json.loads(json.dumps(body)))
            if len(bodies) == 1:
                raise RuntimeError("HTTP 400: Thinking level is not supported")
            return _FakeHTTPResp(sse_ok)

        with patch.object(server, "open_stream", side_effect=fake_open_stream):
            events = list(server.stream_gemini(
                [{"role": "user", "content": "Test"}],
                {"provider": "agy_byom", "model": "gemma-4-31b-it", "reasoning": "high"},
            ))

        self.assertEqual(len(bodies), 2)
        self.assertIn("thinkingConfig", bodies[0]["generationConfig"])
        self.assertNotIn("thinkingConfig", bodies[1]["generationConfig"])
        self.assertEqual("".join(e["text"] for e in events if e["type"] == "content"), "OK")
        usage_ev = next(e for e in events if e["type"] == "usage")
        self.assertIsNone(usage_ev["cost"])

    def test_stream_gemini_level_refused_retries_as_on(self):
        """Gemma 4 takes thinking only as on/off: 'medium' is refused, 'high' (on) is taken."""
        sse_ok = 'data: {"candidates":[{"content":{"role":"model","parts":[{"text":"OK"}]},"finishReason":"STOP","index":0}]}\n\n'.encode("utf-8")
        bodies = []

        def fake_open_stream(url, body, headers):
            bodies.append(json.loads(json.dumps(body)))
            if body["generationConfig"].get("thinkingConfig", {}).get("thinkingLevel") not in (None, "high"):
                raise RuntimeError("HTTP 400: Thinking level is not supported")
            return _FakeHTTPResp(sse_ok)

        with patch.object(server, "open_stream", side_effect=fake_open_stream):
            events = list(server.stream_gemini(
                [{"role": "user", "content": "Test"}],
                {"provider": "agy_byom", "model": "gemma-4-31b-it", "reasoning": "medium"},
            ))
        self.assertEqual([b["generationConfig"]["thinkingConfig"]["thinkingLevel"] for b in bodies], ["medium", "high"])
        self.assertEqual("".join(e["text"] for e in events if e["type"] == "content"), "OK")

    def test_list_models_detailed_byom_and_decisions(self):
        byom_json = json.dumps({
            "models": [
                {"name": "models/gemma-4-31b-it", "displayName": "gemma-4-31b-it [Google AI Studio]", "description": "BYOM via gemini-api"},
                {"name": "models/gpt-6-luna", "displayName": "GPT-6-Luna [ChatGPT Subscription]", "description": "BYOM via chatgpt-sub"},
            ]
        }).encode("utf-8")
        dec_json = json.dumps({
            "data": [
                {"id": "microsoft/microsoft-decision-1", "name": "Microsoft Decision 1"},
                {"id": "openai/gpt-6-luna-decisions", "name": "OpenAI: GPT-6 Luna Decisions"},
                {"id": "acme/other-decision", "name": "Acme Decision"},
            ]
        }).encode("utf-8")

        def fake_urlopen(req_or_url, timeout=10):
            url = req_or_url.full_url if hasattr(req_or_url, "full_url") else str(req_or_url)
            if "/v1beta/models" in url:
                return _FakeHTTPResp(byom_json)
            if "output_modalities=decisions" in url:
                return _FakeHTTPResp(dec_json)
            raise AssertionError(f"Unexpected URL: {url}")

        with patch("urllib.request.urlopen", side_effect=fake_urlopen):
            res_byom = server.list_models_detailed("agy_byom", base_url="http://127.0.0.1:24180")
            res_dec = server.list_models_detailed("openrouter_decisions")

        self.assertEqual(res_byom["models"], ["gpt-6-luna", "gemma-4-31b-it"])
        self.assertEqual(res_dec["models"][0], "openai/gpt-6-luna-decisions")
        self.assertIn("acme/other-decision", res_dec["models"])

        with patch("urllib.request.urlopen", side_effect=OSError("offline")):
            res_dec_fb = server.list_models_detailed("openrouter_decisions")
        self.assertIn("openai/gpt-6-luna-decisions", res_dec_fb["models"])
        self.assertEqual(res_dec_fb["models"], judge.JUDGE_MODELS)

    def test_extract_json_multi_provider_and_pipeline_spec(self):
        d_model, ex_or = turn_pipeline.decision_models({"director_model": "openai/gpt-6-luna-decisions", "extract_provider": "openrouter", "extract_model": "qwen/qwen-3"})
        self.assertEqual(d_model, "openai/gpt-6-luna-decisions")
        self.assertEqual(ex_or, "qwen/qwen-3")

        _, ex_byom = turn_pipeline.decision_models({"extract_provider": "agy_byom", "extract_model": ""})
        self.assertIsInstance(ex_byom, dict)
        self.assertEqual(ex_byom["provider"], "agy_byom")
        self.assertEqual(ex_byom["model"], "gpt-6-luna")

        called = []

        def fake_post_headers(url, headers, body, timeout=60):
            called.append((url, headers, body))
            if ":generateContent" in url:
                return {"candidates": [{"content": {"parts": [{"text": "<thought>ok</thought>{\"clock\":{\"hour\":9}}"}]}}]}
            return {"choices": [{"message": {"content": '{"place":"Cafe"}'}}], "usage": {"cost": 0.0001}}

        # The OpenAI-compatible provider streams its answer (decisions._custom_chat).
        with patch.object(decisions, "_post_headers", side_effect=fake_post_headers), \
                patch.object(decisions, "_custom_chat", side_effect=fake_post_headers):
            r_byom, c_byom = group.extract_json("", {"provider": "agy_byom", "model": "gpt-6-luna", "agy_byom_url": "http://127.0.0.1:24180"}, "sys", "usr")
            r_google, _ = group.extract_json("", {"provider": "google", "model": "gemini-2.5-flash", "gemini_api_key": "gk"}, "sys", "usr")
            r_custom, _ = group.extract_json("", {"provider": "custom", "model": "ds-chat", "base_url": "https://api.example.com/v1", "api_key": "ck"}, "sys", "usr")
            r_or, c_or = group.extract_json("ok-key", "deepseek/deepseek-v4.1-flash-1017", "sys", "usr")

        self.assertEqual(r_byom, {"clock": {"hour": 9}})
        self.assertEqual(c_byom, 0.0)
        self.assertNotIn("thinkingConfig", called[0][2]["generationConfig"])
        self.assertEqual(r_google, {"clock": {"hour": 9}})
        self.assertIn("safetySettings", called[1][2])
        self.assertEqual(r_custom, {"place": "Cafe"})
        self.assertTrue(called[2][0].endswith("/v1/chat/completions"))
        self.assertEqual(r_or, {"place": "Cafe"})
        self.assertAlmostEqual(c_or, 0.0001)

    def test_extract_json_level_refused_retries_as_on(self):
        """Gemma on AI Studio (also through agy-byom) takes thinking only as on ('high') or off."""
        sent = []

        def fake_post_headers(url, headers, body, timeout=60):
            sent.append(copy.deepcopy(body["generationConfig"]))
            if body["generationConfig"].get("thinkingConfig", {}).get("thinkingLevel") not in (None, "high"):
                raise RuntimeError('HTTP 400: {"message":"Thinking level is not supported for this model."}')
            return {"candidates": [{"content": {"parts": [{"text": '{"ok":1}'}]}}]}

        with patch.object(decisions, "_post_headers", side_effect=fake_post_headers):
            res, _ = group.extract_json("", {"provider": "agy_byom", "model": "gemma-4-31b-it"}, "sys", "usr", reasoning="medium")
        self.assertEqual(res, {"ok": 1})
        self.assertEqual([c["thinkingConfig"]["thinkingLevel"] for c in sent], ["medium", "high"])

        # Empty extract_model on openrouter must default to deepseek-v4.1-flash-1214, NOT Writer's model
        _, ex_default = turn_pipeline.decision_models({
            "provider": "openrouter",
            "model": "google/gemma-4-31b-it",
            "extract_provider": "openrouter",
            "extract_model": "",
        })
        self.assertEqual(ex_default, "deepseek/deepseek-v4.1-flash-1214")

        # extract_json enables reasoning and bumps max_tokens when reasoning='medium'
        called_reason = []
        with patch.object(decisions, "_post_headers", side_effect=lambda u, h, b, timeout=60: (called_reason.append(b) or {"choices": [{"message": {"content": '{"ok":true}'}}], "usage": {"cost": 0.0002}})):
            res_r, _ = group.extract_json("ok-key", "deepseek/deepseek-v4.1-flash-1017", "sys", "usr", max_tokens=900, reasoning="medium")
        self.assertEqual(res_r, {"ok": True})
        self.assertEqual(called_reason[0]["reasoning"], {"enabled": True, "effort": "medium"})
        self.assertGreaterEqual(called_reason[0]["max_tokens"], 3200)

    def _base_turn_args(self, options, gate=False):
        pack = {
            "format": "world-v2",
            "user": {"name": "Nem", "gender": "nam"},
            "cast": [{"char_id": "linh", "role_in_world": "bạn"}],
            "characters": {"linh": {"meta": {"name": "Linh", "gender": "nu", "age": 20}, "voice": {}, "core": {"one_liner": ""}}},
        }
        state = {"active_channel": {"channel_type": "in_person", "participants": ["user", "linh"]}, "scene_vibe": "relaxed"}
        history = [{"turn_id": 1, "speaker": "user", "content": "Chào Linh"}]
        dec = {"speaker": "linh", "speaker_name": "Linh", "scene_vibe": "relaxed"}
        opts = {
            "provider": "agy_byom",
            "model": "gpt-6.2-sol",
            "fallback_enabled": True,
            "fallback_provider": "openrouter",
            "fallback_model": "deepseek/deepseek-v4.1-flash-1017",
            "gate": gate,
            "max_tokens": 2000,
            **options,
        }
        return pack, state, history, dec, opts

    def test_writer_auto_fallback_on_refusal_notice_and_error(self):
        for case_name, primary_mode in [
            ("en_refusal", "I'm sorry, I cannot assist with writing explicit sexual content."),
            ("vi_refusal", "Xin lỗi, tôi không thể tiếp tục viết nội dung nhạy cảm này."),
            ("safety_notice", ("", "finishReason: SAFETY")),
            ("http_error", RuntimeError("HTTP 429 rate limited")),
        ]:
            with self.subTest(case=case_name):
                pack, state, history, dec, opts = self._base_turn_args({})
                calls = []
                events = []

                def primary_gen(msgs, o):
                    calls.append(("primary", o.get("model")))
                    if isinstance(primary_mode, Exception):
                        raise primary_mode
                    if isinstance(primary_mode, tuple):
                        yield {"type": "notice", "text": primary_mode[1]}
                        return
                    yield {"type": "content", "text": primary_mode}

                def fallback_gen(msgs, o):
                    calls.append(("fallback", o.get("model")))
                    yield {"type": "content", "text": '*Linh khẽ mỉm cười.* "Đây là bản dự phòng."'}
                    yield {"type": "usage", "provider": "openrouter/DeepInfra", "cost": 0.0002}

                res = turn_writer.render_turn(
                    "or-key", pack, state, history, dec, "user", opts, primary_gen,
                    [], [], False, {"openai": fallback_gen, "gemini": primary_gen}, events.append,
                )
                self.assertEqual([c[0] for c in calls], ["primary", "fallback"])
                self.assertEqual(res["writer_route"]["used"], "fallback")
                self.assertTrue(res["writer_route"]["auto"])
                self.assertIn("Đây là bản dự phòng", res["text"])
                self.assertIn("reset_content", [e["type"] for e in events])
                self.assertIn("writer_route", [e["type"] for e in events])

    def test_in_character_dialogue_does_not_trigger_refusal_fallback(self):
        pack, state, history, dec, opts = self._base_turn_args({})
        state["relationships"] = {"edges": {"linh": {"user": {"default": {"self": "tôi", "call": "anh"}, "lock": "manual"}}}}
        calls = []

        def primary_gen(msgs, o):
            calls.append(o.get("provider"))
            yield {"type": "content", "text": '*Linh lùi lại một bước, mắt ánh lên vẻ kiên quyết.* "Xin lỗi, tôi không thể giúp anh chuyện đó được!"'}
            yield {"type": "usage", "provider": "agy_byom/chatgpt-sub/gpt-6.2-sol", "cost": 0.0}

        res = turn_writer.render_turn(
            "", pack, state, history, dec, "user", opts, primary_gen,
            [], [], False, {"openai": lambda *a: iter([]), "gemini": primary_gen}, lambda e: None,
        )
        self.assertEqual(calls, ["agy_byom"])
        self.assertEqual(res["writer_route"]["used"], "primary")
        self.assertEqual(turn_writer.is_writer_blocked("Tôi không thể để anh đi một mình trong đêm nay được."), (False, ""))
        self.assertEqual(turn_writer.is_writer_blocked("Xin lỗi, tôi không thể hỗ trợ yêu cầu này.")[0], True)

    def test_manual_route_intimate_route_and_gate_pass2_stay_on_fallback(self):
        # 1. Manual toggle routes directly to fallback
        pack, state, history, dec, opts = self._base_turn_args({"writer_route_mode": "fallback"})
        fb_calls = []

        def fb_gen(msgs, o):
            fb_calls.append(o.get("model"))
            yield {"type": "content", "text": "Direct fallback reply."}

        res_manual = turn_writer.render_turn(
            "", pack, state, history, dec, "user", opts,
            lambda *a: (_ for _ in ()).throw(AssertionError("primary must not run")),
            [], [], False, {"openai": fb_gen, "gemini": fb_gen}, lambda e: None,
        )
        self.assertEqual(fb_calls, ["deepseek/deepseek-v4.1-flash-1017"])
        self.assertEqual(res_manual["writer_route"]["used"], "fallback")
        self.assertEqual(res_manual["writer_route"]["reason"], "chuyển tay")

        # 2. fallback_on_intimate on intimate scene routes directly to fallback
        pack, state, dec["scene_vibe"] = pack, state, "intimate"
        _, _, history2, dec2, opts_int = self._base_turn_args({"fallback_on_intimate": True})
        dec2["scene_vibe"] = "intimate"
        res_int = turn_writer.render_turn(
            "", pack, state, history2, dec2, "user", opts_int,
            lambda *a: (_ for _ in ()).throw(AssertionError("primary must not run")),
            [], [], False, {"openai": fb_gen, "gemini": fb_gen}, lambda e: None,
        )
        self.assertEqual(res_int["writer_route"]["reason"], "nhịp cảnh intimate")

        # 3. Gate Pass 2 stays on fallback after Pass 1 falls back
        pack3, state3, history3, dec3, opts3 = self._base_turn_args({}, gate=True)
        gate_calls = []

        def primary_blocked(msgs, o):
            gate_calls.append(("primary", len(msgs)))
            yield {"type": "content", "text": "I'm sorry, I cannot fulfill this request."}

        def fb_pass1_and_2(msgs, o):
            gate_calls.append(("fallback", o.get("max_tokens")))
            yield {"type": "content", "text": "Bản sửa tốt" if msgs else "Bản nháp"}

        with patch.object(
            judge, "judge",
            side_effect=[
                {"passed": False, "failed": ["tra_loi_dung"], "probs": {"tra_loi_dung": 0.2}, "score": 0.2, "cost": 0, "secs": 0.1},
                {"passed": True, "failed": [], "probs": {"tra_loi_dung": 0.9}, "score": 0.9, "cost": 0, "secs": 0.1},
            ],
        ):
            res_gate = turn_writer.render_turn(
                "or-key", pack3, state3, history3, dec3, "user", opts3, primary_blocked,
                [], [], False, {"openai": fb_pass1_and_2, "gemini": primary_blocked}, lambda e: None,
            )

        self.assertEqual(gate_calls, [("primary", 0), ("fallback", 2000), ("fallback", 4000)])
        self.assertEqual(res_gate["text"], "Bản sửa tốt")
        self.assertEqual(res_gate["writer_route"]["used"], "fallback")

    def test_venice_streaming_models_and_extract_json(self):
        from rplab.providers import llm

        sse_payload = (
            'data: {"choices":[{"delta":{"reasoning_content":"nghĩ "},"index":0}]}\n\n'
            'data: {"choices":[{"delta":{"content":"Chào bạn."},"finish_reason":"stop","index":0}],'
            '"usage":{"prompt_tokens":15,"completion_tokens":4}}\n\n'
            'data: [DONE]\n\n'
        ).encode("utf-8")
        calls = []

        def fake_open_stream(url, body, headers):
            calls.append((url, body, headers))
            return _FakeHTTPResp(sse_payload)

        with patch.dict("os.environ", {"VENICE_API_KEY": "vn-key-123"}), patch.object(server, "open_stream", side_effect=fake_open_stream):
            ev_off = list(server.stream_openai(
                [{"role": "user", "content": "Hi"}],
                {"provider": "venice", "model": "zai-org-glm-5-1", "reasoning": "off"},
            ))
            ev_high = list(server.stream_openai(
                [{"role": "user", "content": "Hi"}],
                {"provider": "venice", "model": "zai-org-glm-5-1", "reasoning": "high"},
            ))

        self.assertEqual(calls[0][0], "https://api.venice.ai/api/v1/chat/completions")
        self.assertEqual(calls[0][2]["Authorization"], "Bearer vn-key-123")
        self.assertEqual(calls[0][2]["User-Agent"], "RP-Lab/4")
        self.assertNotIn("thinking", calls[0][1])
        self.assertEqual(calls[0][1]["stream_options"], {"include_usage": True})
        self.assertEqual(calls[0][1]["venice_parameters"], {"include_venice_system_prompt": False, "disable_thinking": True})
        self.assertNotIn("reasoning_effort", calls[0][1])

        self.assertNotIn("thinking", calls[1][1])
        self.assertEqual(calls[1][1]["venice_parameters"], {"include_venice_system_prompt": False})
        self.assertEqual(calls[1][1]["reasoning_effort"], "high")

        self.assertEqual("".join(e["text"] for e in ev_high if e["type"] == "reasoning"), "nghĩ ")
        self.assertEqual("".join(e["text"] for e in ev_off if e["type"] == "content"), "Chào bạn.")
        usage_ev = next(e for e in ev_off if e["type"] == "usage")
        self.assertEqual(usage_ev["provider"], "venice")
        self.assertEqual(usage_ev["prompt_tokens"], 15)
        self.assertEqual(usage_ev["completion_tokens"], 4)

        with patch.dict("os.environ", {"VENICE_API_KEY": ""}, clear=False):
            with self.assertRaises(RuntimeError):
                list(llm.stream_openai(
                    [{"role": "user", "content": "Hi"}],
                    {"provider": "venice", "model": "zai-org-glm-5-1"},
                    env_fn=lambda k: "",
                ))

        models_payload = json.dumps({
            "data": [
                {"id": "zai-org-glm-5-1", "type": "text", "model_spec": {"name": "GLM 5.1"}},
                {"id": "venice-uncensored", "type": "text", "model_spec": {"name": "Venice Uncensored"}},
                {"id": "flux-2-max", "type": "image", "model_spec": {"name": "Flux 2 Max"}},
            ]
        }).encode("utf-8")
        with patch("urllib.request.urlopen", return_value=_FakeHTTPResp(models_payload)):
            res_models = llm.list_models_detailed("venice", env_fn=lambda k: "vn-key-123" if k == "VENICE_API_KEY" else "")
        self.assertEqual(res_models["models"], ["venice-uncensored", "zai-org-glm-5-1"])
        self.assertEqual(res_models["items"][1]["label"], "GLM 5.1")

        self.assertFalse(decisions.has_extract_auth("", {"provider": "venice", "model": "zai-org-glm-5-1"}))
        self.assertTrue(decisions.has_extract_auth("", {"provider": "venice", "model": "zai-org-glm-5-1", "venice_api_key": "vn-key-123"}))

        ext_calls = []
        with patch.object(decisions, "_post_headers", side_effect=lambda u, h, b, timeout=90: (ext_calls.append((u, h, b)) or {"choices": [{"message": {"content": '{"place":"Biển"}'}}]})):
            parsed, ext_cost = group.extract_json("", {"provider": "venice", "model": "zai-org-glm-5-1", "venice_api_key": "vn-key-123"}, "sys", "usr", reasoning="medium")
        self.assertEqual(parsed, {"place": "Biển"})
        self.assertEqual(ext_cost, 0.0)
        self.assertEqual(ext_calls[0][0], "https://api.venice.ai/api/v1/chat/completions")
        self.assertEqual(ext_calls[0][2]["venice_parameters"], {"include_venice_system_prompt": False})
        self.assertEqual(ext_calls[0][2]["reasoning_effort"], "medium")


if __name__ == "__main__":
    unittest.main()
