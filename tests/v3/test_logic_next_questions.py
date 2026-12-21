"""V4 Phase 2 item 6: Logic never silently fails, and its next-situation questions reach Decision."""

from __future__ import annotations

import json
import unittest
from unittest.mock import patch

from rplab.epistemic import next_questions as nq
from rplab.pipeline import golden, stage1_logic
from rplab.pipeline.v3_pipeline import route_v3_turn
from rplab.providers import decisions


def _resp(content, finish="stop", cost=0.001):
    return {"choices": [{"message": {"content": content}, "finish_reason": finish}], "usage": {"cost": cost}}


class ExtractRetryTests(unittest.TestCase):
    def _call(self, responses, reasoning="medium"):
        calls = []

        def fake_post(url, key, body, timeout=60):
            calls.append(body)
            return responses[len(calls) - 1]

        with patch.object(decisions, "_post", side_effect=fake_post), \
                patch.object(decisions, "_extract_spec", return_value={"provider": "openrouter", "api_key": "k", "model": "m"}):
            out = decisions.extract_json("k", "m", "sys", "user", max_tokens=2500, reasoning=reasoning)
        return out, calls

    def test_truncated_reasoning_retries_once_without_reasoning(self):
        (obj, cost), calls = self._call([_resp("", "length"), _resp('{"events":[{"text":"x"}]}')])
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0]["max_tokens"], 8000)
        self.assertEqual(calls[1]["reasoning"], {"enabled": False})
        self.assertEqual(obj["_logic_retry"]["first_reasoning"], "medium")
        self.assertAlmostEqual(cost, 0.002)

    def test_retry_also_empty_raises(self):
        with self.assertRaises(RuntimeError):
            self._call([_resp("", "length"), _resp("", "length")])

    def test_normal_answer_single_call(self):
        (obj, _), calls = self._call([_resp('{"events":[]}')])
        self.assertEqual(len(calls), 1)
        self.assertNotIn("_logic_retry", obj)


class ValidateTests(unittest.TestCase):
    def test_keeps_valid_and_drops_bad(self):
        raw = [
            {"kind": "who_reacts", "about": "vy", "question": "Vy có phản ứng ngay không?"},
            {"kind": "who_reacts", "about": "nguoi_vang_mat", "question": "Người vắng mặt có phản ứng không?"},
            {"kind": "what_next", "about": "vy", "question": "Chuyện gì xảy ra tiếp theo?", "options": ["A", "B", "a"]},
            {"kind": "hidden_motive", "about": "khanh", "question": "Khánh muốn gì thật sự?", "options": ["Một"]},
            {"kind": "bịa", "about": "scene", "question": "Câu hỏi loại lạ thì sao?", "options": ["A", "B"]},
            {"kind": "condition_change", "about": "scene", "question": "Trời mưa thì sao nhỉ?", "options": ["Ở lại", "Về"]},
            {"kind": "what_next", "about": "scene", "question": "Câu thứ tư bị cắt bỏ?", "options": ["A", "B"]},
        ]
        out = nq.validate(raw, ["vy", "khanh"])
        self.assertEqual([q["kind"] for q in out], ["who_reacts", "what_next", "condition_change"])
        self.assertEqual(out[1]["about"], "scene")
        self.assertEqual(out[1]["options"], ["A", "B"])

    def test_resolve_attaches_the_decision_answers(self):
        qs = nq.validate([
            {"kind": "what_next", "about": "scene", "question": "Ai lên tiếng trước?", "options": ["Vy", "Khánh"]},
            {"kind": "hidden_motive", "about": "khanh", "question": "Khánh muốn gì thật sự?", "options": ["Trêu", "Thích"]},
            {"kind": "who_reacts", "about": "khanh", "question": "Khánh có chen vào không?"},
        ], ["vy", "khanh"])
        res = nq.resolve(qs, {"next__0": {"choice": "o2", "confidence": 0.8},
                              "next__1": {"choice": "o2", "confidence": 0.9}, "next__2": {"noul": 0.7}})
        self.assertEqual(res[0]["answer"]["option"], "Khánh")
        self.assertEqual(res[1]["answer"], {"option": "Thích", "confidence": 0.9})
        self.assertEqual(res[2]["answer"], {"probability": 0.7})


class PipelineTests(unittest.TestCase):
    def test_payload_is_compact(self):
        pack, scenes = golden.load_golden()
        st = golden.initial_state(pack, scenes[0])
        hist = [{"turn_id": i, "speaker": "vy", "content": "x" * 2000} for i in range(40)]
        p = stage1_logic.build_stage1_payload(pack, st, hist, "chào", candidate_states=[], candidate_durations=[],
                                              continuity_questions={})
        self.assertNotIn("continuity_questions", p)
        shown = p["recent_user_history"]
        self.assertEqual(len(shown), stage1_logic.HISTORY_MAX)  # nothing summarized yet
        self.assertTrue(all(len(m["content"]) <= stage1_logic.OLDER_CLIP + 1 for m in shown[:-8]))
        self.assertTrue(all(len(m["content"]) <= 701 for m in shown))
        st["summarized_upto"] = 35  # summaries cover the rest: the last eight only
        p = stage1_logic.build_stage1_payload(pack, st, hist, "chào", candidate_states=[], candidate_durations=[],
                                              continuity_questions={})
        self.assertEqual([m["content"][:1] for m in p["recent_user_history"]], ["x"] * 8)

    def test_logic_questions_ride_on_r2_and_reach_writer(self):
        pack, scenes = golden.load_golden()
        st = golden.initial_state(pack, scenes[0])
        hist = [{"turn_id": 1, "speaker": "user", "content": '"Vy ơi, nay học gì?"'}]
        logic = {"continuity_action": "continue", "delivery_state": "public_room", "target_ids": ["vy"],
                 "events": [{"text": '"Vy ơi, nay học gì?"', "delivery_state": "public_room", "target_ids": ["vy"]}],
                 "next_questions": [{"kind": "what_next", "about": "scene", "question": "Vy trả lời thế nào?",
                                     "options": ["Kể lịch học", "Than mệt"]}]}
        seen = {}

        def direct_fn(p, s, h):
            seen.update((s.get("_appraisal_request") or {}).get("questions") or {})
            return {"speaker": "vy", "appraisal_answers": {"next__0": {"choice": "o2", "confidence": 0.9}}}

        dec, _, _ = route_v3_turn("", "", None, pack, st, hist, new_user_turn=True,
                                  extract_fn=lambda sp, ut: (json.loads(json.dumps(logic)), 0.0), direct_fn=direct_fn)
        self.assertIn("next__0", seen)
        self.assertEqual(dec["v3_meta"]["next_questions"][0]["answer"]["option"], "Than mệt")
        self.assertEqual(dec["_next_questions"][0]["answer"]["option"], "Than mệt")



class LogicTransitGuardTests(unittest.TestCase):
    def _moves(self, text, phase="in_transit", dest="can_tin", new_name=None):
        from rplab.domains import location_tracker
        pack, scenes = golden.load_golden()
        st = golden.initial_state(pack, scenes[0])
        lu = {"actor_id": "user", "phase": phase, "to_location_id": dest, "new_location_name": new_name,
              "evidence_quote": text.strip("*")}
        return location_tracker.extract_chat_movements(pack, st, text, actor_id="user",
                                                       llm_proposal={"location_updates": [lu]})

    def test_trip_without_en_route_cue_counts_as_arrived(self):
        mv = self._moves("*Tôi phủi tay, đi ra căn tin mua chai nước.*")
        self.assertEqual(mv[0]["transition"], "arrive_known")

    def test_explicit_en_route_stays_in_transit(self):
        mv = self._moves("*Tôi đang đạp xe tới căn tin.*")
        self.assertEqual(mv[0]["transition"], "depart_in_transit")



class WireQuestionsTests(unittest.TestCase):
    def test_score_scale_is_sent_as_ordered_array(self):
        q = {"intensity__vy": {"type": "score", "criteria": {"1": "b", "0": "a", "3": "d", "2": "c"}},
             "stance__vy": {"type": "choice", "criteria": {"x": "X"}}}
        wired = decisions.wire_questions(q)
        self.assertEqual(wired["intensity__vy"]["criteria"], ["a", "b", "c", "d"])
        self.assertEqual(wired["stance__vy"]["criteria"], {"x": "X"})
        self.assertIsInstance(q["intensity__vy"]["criteria"], dict)  # caller's dict untouched


if __name__ == "__main__":
    unittest.main()
