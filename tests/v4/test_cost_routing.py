"""Each OpenRouter JSON call goes to the endpoint that is cheapest for its own token mix, and
Venice calls carry a cache key so the provider can reuse the prompt prefix."""

import os
import unittest
from unittest import mock

from rplab.providers import decisions, llm, or_routing, spend


def _ep(tag, prompt, completion, cache=None, *, thr=180, lat=500, params=("reasoning", "response_format"),
        uptime=100, tier=None):
    return {
        "tag": tag,
        "pricing": {"prompt": str(prompt / 1e6), "completion": str(completion / 1e6),
                    **({"input_cache_read": str(cache / 1e6)} if cache is not None else {})},
        "supported_parameters": list(params),
        "status": 0,
        "uptime_last_30m": uptime,
        "service_tier": tier,
        "max_completion_tokens": 100000,
        "latency_last_30m": {"p50": lat} if lat is not None else None,
        "throughput_last_30m": {"p50": thr} if thr is not None else None,
    }


# Shaped like DeepSeek V4.1 Flash 1214 on 2026-12-16: the default router's pick ("prime") is cheap on
# input but $0.50/M on output; the same model is $0.10/M output elsewhere at the same speed.
ENDPOINTS = [
    _ep("relace/prime", 0.033, 0.50, 0.033, thr=183, lat=466, tier="priority"),
    _ep("relace/fp4", 0.08, 0.10, 0.006, thr=197, lat=496),
    _ep("stepfun/fp8", 0.075, 0.30, 0.0015, thr=191, lat=654),
    _ep("morph/fp8", 0.10, 0.40, 0.003, thr=180, lat=490),
    _ep("tenstorrent/fp8", 0.05, 0.20, 0.001, thr=45, lat=3332),   # cheap but four times slower
    _ep("pearl-research/fp4", 0.05, 0.30, 0.003, thr=115, lat=731),
]
LOGIC = or_routing.PROFILES["logic"]


class RankTests(unittest.TestCase):
    def test_thinking_call_goes_where_output_is_cheap(self):
        picked = or_routing.rank(ENDPOINTS, LOGIC, reasoning=True, json_mode=True, max_tokens=8000)
        self.assertEqual(picked[0]["tag"], "relace/fp4")
        prime = or_routing.call_cost(ENDPOINTS[0], LOGIC, reasoning=True)
        self.assertLess(picked[0]["cost"], prime * 0.5)

    def test_slow_endpoints_are_never_preferred_however_cheap(self):
        tags = [r["tag"] for r in or_routing.rank(ENDPOINTS, LOGIC, reasoning=True, json_mode=True, limit=10)]
        self.assertNotIn("tenstorrent/fp8", tags)
        self.assertNotIn("pearl-research/fp4", tags)

    def test_endpoint_must_support_json_mode_and_reasoning_when_used(self):
        eps = [_ep("a/no-json", 0.01, 0.01, params=("reasoning",)), _ep("b/no-think", 0.01, 0.01, params=("response_format",)),
               _ep("c/ok", 0.1, 0.5), _ep("d/ok", 0.2, 0.6)]
        self.assertEqual([r["tag"] for r in or_routing.rank(eps, LOGIC, reasoning=True, json_mode=True)], ["c/ok", "d/ok"])
        self.assertIn("b/no-think", [r["tag"] for r in or_routing.rank(eps, LOGIC, reasoning=False, json_mode=True, limit=10)])

    def test_no_speed_figures_means_no_preference(self):
        eps = [_ep("a", 0.1, 0.1, thr=None), _ep("b", 0.2, 0.2, lat=None)]
        self.assertEqual(or_routing.rank(eps, LOGIC, reasoning=True, json_mode=True), [])

    def test_unhealthy_and_flex_endpoints_are_skipped(self):
        eps = [_ep("down", 0.01, 0.01, uptime=60), _ep("flex", 0.01, 0.01, tier="flex"),
               _ep("ok1", 0.1, 0.5), _ep("ok2", 0.2, 0.6)]
        tags = [r["tag"] for r in or_routing.rank(eps, LOGIC, reasoning=True, json_mode=True, limit=10)]
        self.assertNotIn("down", tags)
        self.assertNotIn("flex", tags)

    def test_missing_cache_price_bills_cached_tokens_at_full_price(self):
        with_cache = or_routing.call_cost(_ep("x", 0.1, 0.1, 0.01), LOGIC, reasoning=False)
        without = or_routing.call_cost(_ep("y", 0.1, 0.1), LOGIC, reasoning=False)
        self.assertAlmostEqual(without, LOGIC.prompt * 0.1e-6 + LOGIC.out * 0.1e-6)
        self.assertLess(with_cache, without)


class PrefsTests(unittest.TestCase):
    def test_order_keeps_fallbacks_on(self):
        with mock.patch.object(or_routing, "endpoints_for", return_value=ENDPOINTS):
            prefs = or_routing.provider_prefs("m", "k", purpose="logic", reasoning=True, json_mode=True)
        self.assertEqual(prefs["order"][0], "relace/fp4")
        self.assertTrue(prefs["allow_fallbacks"])

    def test_off_switch_and_missing_list_keep_default_routing(self):
        with mock.patch.object(or_routing, "endpoints_for", return_value=ENDPOINTS), \
                mock.patch.dict(os.environ, {"RPLAB_OR_ROUTING": "off"}):
            self.assertIsNone(or_routing.provider_prefs("m", "k", purpose="logic", reasoning=True, json_mode=True))
        with mock.patch.object(or_routing, "endpoints_for", return_value=None):
            self.assertIsNone(or_routing.provider_prefs("m", "k", purpose="logic", reasoning=True, json_mode=True))

    def test_first_lookup_never_waits_for_the_network(self):
        or_routing._cache.pop("test/model", None)
        with mock.patch.object(or_routing, "_fetch", side_effect=lambda *a: ENDPOINTS) as fetch, \
                mock.patch.object(or_routing.threading, "Thread") as thread:
            self.assertIsNone(or_routing.endpoints_for("test/model", "k"))
            thread.assert_called_once()
            fetch.assert_not_called()
            thread.call_args.kwargs["target"](*thread.call_args.kwargs["args"])
            self.assertEqual(or_routing.endpoints_for("test/model", "k"), ENDPOINTS)
        or_routing._cache.pop("test/model", None)


class ExtractJsonRouteTests(unittest.TestCase):
    def _run(self, purpose, reasoning, replies):
        sent = []

        def fake_post(url, key, body, timeout=60):
            sent.append(body)
            return replies.pop(0)

        with mock.patch.object(or_routing, "endpoints_for", return_value=ENDPOINTS), \
                mock.patch.object(decisions, "_post", side_effect=fake_post), spend.purpose(purpose):
            decisions.extract_json("k", "deepseek/deepseek-v4.1-flash-1214", "sys", "user", reasoning=reasoning)
        return sent

    def test_logic_call_carries_the_cheapest_fast_order(self):
        ok = {"choices": [{"message": {"content": "{\"a\": 1}"}}], "usage": {"cost": 0.001}}
        body = self._run("logic", "medium", [ok])[0]
        self.assertEqual(body["provider"]["order"][0], "relace/fp4")
        self.assertEqual(body["response_format"], {"type": "json_object"})

    def test_retry_after_truncated_thinking_keeps_the_route(self):
        cut = {"choices": [{"message": {"content": ""}, "finish_reason": "length"}], "usage": {"cost": 0.001}}
        ok = {"choices": [{"message": {"content": "{\"a\": 1}"}}], "usage": {"cost": 0.0001}}
        first, second = self._run("logic", "medium", [cut, ok])
        self.assertEqual(second["provider"], first["provider"])
        self.assertEqual(second["reasoning"], {"enabled": False})

    def test_refused_route_falls_back_to_default_routing(self):
        ok = {"choices": [{"message": {"content": "{\"a\": 1}"}}], "usage": {"cost": 0.001}}
        sent = []

        def fake_post(url, key, body, timeout=60):
            sent.append(dict(body))
            if "provider" in body:
                raise RuntimeError("HTTP 400: unknown provider")
            return ok

        with mock.patch.object(or_routing, "endpoints_for", return_value=ENDPOINTS), \
                mock.patch.object(decisions, "_post", side_effect=fake_post), spend.purpose("logic"):
            parsed, _ = decisions.extract_json("k", "deepseek/deepseek-v4.1-flash-1214", "sys", "user", reasoning="medium")
        self.assertEqual(parsed, {"a": 1})
        self.assertIn("provider", sent[0])
        self.assertNotIn("provider", sent[1])


class VeniceCacheKeyTests(unittest.TestCase):
    def _body(self, session):
        o = {"provider": "venice", "model": "google-gemma-4-31b-it", "reasoning": "low"}
        if session is None:
            return llm.build_openai_body([], o)
        with spend.tag(session=session):
            return llm.build_openai_body([], o)

    def test_one_key_per_session(self):
        a1, a2, b = self._body("simv3_a"), self._body("simv3_a"), self._body("simv3_b")
        self.assertEqual(a1["prompt_cache_key"], a2["prompt_cache_key"])
        self.assertNotEqual(a1["prompt_cache_key"], b["prompt_cache_key"])
        self.assertNotIn("simv3_a", a1["prompt_cache_key"])  # the session id itself never leaves

    def test_no_session_no_key_and_openrouter_untouched(self):
        self.assertNotIn("prompt_cache_key", self._body(None))
        with spend.tag(session="simv3_a"):
            body = llm.build_openai_body([], {"provider": "openrouter", "model": "m"})
        self.assertNotIn("prompt_cache_key", body)


if __name__ == "__main__":
    unittest.main()
