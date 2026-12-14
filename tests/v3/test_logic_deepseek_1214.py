"""Logic on DeepSeek V4.1 Flash 1214: JSON mode, default model, and candidate pinning."""

import unittest
from unittest.mock import patch

from rplab.domains.presence import ensure_v3_state
from rplab.pipeline import benchmark, stage1_logic
from rplab.providers import decisions


class DeepSeekLogicCallTest(unittest.TestCase):
    def _call(self, model):
        sent = []

        def fake_post(url, key, body, timeout=60):
            sent.append(body)
            return {"choices": [{"message": {"content": '{"delivery_state":"public_room"}'}}], "usage": {"cost": 0.001}}

        with patch.object(decisions, "_post", side_effect=fake_post):
            out, _ = decisions.extract_json("k", model, "sys json", "{}", reasoning="medium")
        return out, sent[0]

    def test_default_model_is_1214_with_json_mode(self):
        out, body = self._call({"provider": "openrouter", "model": "", "api_key": "k"})
        self.assertEqual(out, {"delivery_state": "public_room"})
        self.assertEqual(body["model"], "deepseek/deepseek-v4.1-flash-1214")
        self.assertEqual(body["response_format"], {"type": "json_object"})
        self.assertEqual(body["reasoning"], {"enabled": True, "effort": "medium"})

    def test_other_models_get_no_json_mode(self):
        _, body = self._call({"provider": "openrouter", "model": "google/gemma-4-31b-it", "api_key": "k"})
        self.assertNotIn("response_format", body)


class CandidatePinningTest(unittest.TestCase):
    def setUp(self):
        self.pack = benchmark._k25_pack()
        self.state = ensure_v3_state(self.pack, {"simulation_enabled": True})

    def _triggers(self, text):
        _, _, trig = stage1_logic.retrieve_candidates(self.pack, self.state, text)
        return [t["id"] for t in trig]

    def test_two_present_names_pin_multi_address(self):
        self.assertIn("direct_address_multi", self._triggers('"Ánh với Ngân thấy ý này thế nào?"'))

    def test_one_name_does_not_pin_it(self):
        # keyword-only retrieval (no embedder): the pin is the only way it could appear for this text
        self.assertNotIn("direct_address_multi", self._triggers('"Ánh thấy ý này thế nào?"'))

    def test_prompt_is_a_typed_spec(self):
        p = stage1_logic.STAGE1_SYSTEM_PROMPT
        self.assertIn("interface Stage1Result", p)
        self.assertIn("next_questions", p)
        self.assertIn("JSON", p)


if __name__ == "__main__":
    unittest.main()
