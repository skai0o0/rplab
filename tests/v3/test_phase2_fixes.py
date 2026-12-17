"""Regression tests for bugs found by the live golden runs (V4 Phase 2-3)."""

from __future__ import annotations

import unittest
from unittest import mock

from rplab.domains.presence import ensure_v3_state
from rplab.epistemic import continuity
from rplab.pipeline import golden, stage1_logic
from rplab.providers import decisions


def _g5():
    pack, scenes = golden.load_golden()
    scene = next(s for s in scenes if s["id"] == "G5")
    return pack, ensure_v3_state(pack, golden.initial_state(pack, scene)), scene["lines"][0]["text"]


def _sensor_moved_without_destination(_state, questions):
    """Decision says 'moved' but picks a known place with low confidence (the new place is not a choice)."""
    answers = {}
    for key, q in questions.items():
        if key.startswith("loc_moved__"):
            answers[key] = {"noul": 0.71}
        elif key.startswith("loc_phase__"):
            answers[key] = {"choice": "arrived", "confidence": 0.8}
        elif key.startswith("loc_destination__"):
            answers[key] = {"choice": "can_tin", "confidence": 0.3}
        elif q.get("type") == "choice":
            answers[key] = {"choice": next(iter(q["criteria"])), "confidence": 0.2}
        else:
            answers[key] = {"noul": 0.1}
    return {"answers": answers, "cost": 0.0, "secs": 0.0, "model": "fake"}


class MultiVocativeTests(unittest.TestCase):
    def setUp(self):
        self.pack, _ = golden.load_golden()
        self.allowed = ["vy", "han", "khanh", "tuan"]

    def voc(self, text):
        return continuity.resolve_vocative_addressees(self.pack, text, self.allowed)

    def test_names_joined_by_voi_then_oi(self):
        self.assertEqual(self.voc('"Vy với Hân ơi, ra đây phụ mình!"'), ["vy", "han"])

    def test_each_name_with_its_own_oi(self):
        self.assertEqual(self.voc('"Vy ơi, Hân ơi, phụ mình"'), ["vy", "han"])

    def test_comma_list_after_filler(self):
        self.assertEqual(self.voc('"Ê Vy, Hân, lại đây"'), ["vy", "han"])

    def test_names_at_the_end_after_a_particle(self):
        self.assertEqual(self.voc('"Tôi về nha Vy, Hân!"'), ["vy", "han"])
        self.assertEqual(self.voc('"Hân nói đúng đó Vy"'), ["vy"])

    def test_name_as_object_is_not_a_call(self):
        self.assertEqual(self.voc('"Tôi thích Vy"'), [])
        self.assertEqual(self.voc('"Hôm qua tôi đi với Vy"'), [])

    def test_second_name_as_subject_is_not_called(self):
        self.assertEqual(self.voc('"Vy, Hân nói gì vậy?"'), ["vy"])


class SensorHandsBackUndecidedActorTests(unittest.TestCase):
    def test_new_place_still_created_when_logic_fails_and_sensor_has_no_destination(self):
        pack, state, text = _g5()
        r = stage1_logic.run_stage1(
            pack, state, [], text,
            extract_fn=lambda _s, _p: ({}, 0.0), decision_fn=_sensor_moved_without_destination,
        )
        self.assertEqual(r["state"]["entities"]["user"]["location_id"], "nha_sach_phuong_nam")
        self.assertGreaterEqual(r["duration_minutes"], 15)

    def test_confident_stay_still_blocks_the_parser(self):
        pack, state, text = _g5()

        def stay(_state, questions):
            res = _sensor_moved_without_destination(_state, questions)
            for key in res["answers"]:
                if key.startswith("loc_moved__"):
                    res["answers"][key] = {"noul": 0.1}
            return res

        r = stage1_logic.run_stage1(pack, state, [], text, extract_fn=lambda _s, _p: ({}, 0.0), decision_fn=stay)
        self.assertEqual(r["state"]["entities"]["user"]["location_id"], "san_truong")


class LogicTruncationTests(unittest.TestCase):
    def test_reasoning_that_eats_the_budget_raises_instead_of_returning_empty_json(self):
        truncated = {"choices": [{"finish_reason": "length", "message": {"content": "", "reasoning": "…"}}], "usage": {"cost": 0.001}}
        with mock.patch.object(decisions, "_post", return_value=truncated):
            with self.assertRaisesRegex(RuntimeError, "suy luận"):
                decisions.extract_json("k", "deepseek/deepseek-v4.1-flash-1017", "sys", "{}", reasoning="medium")



class AmbientBubbleTests(unittest.TestCase):
    """'Tôi về nha Vy, Hân!' in the yard (Vy, Hân, Khánh; Tuấn is in the dorm): Khánh goes to the grey bubble."""

    def _route(self, text):
        from rplab.pipeline.v3_pipeline import route_v3_turn

        pack, scenes = golden.load_golden()
        scene = next(s for s in scenes if s["id"] == "G1")
        state = golden.initial_state(pack, scene)
        history = [{"turn_id": 1, "speaker": "user", "content": text}]
        dec, state, _ = route_v3_turn("", "", None, pack, state, history, new_user_turn=True,
                                      options={"use_logic_llm": False, "ambient_bubble": True})
        return pack, state, history, dec

    def test_unaddressed_hearers_become_ambient_reactors(self):
        _, _, _, dec = self._route('*Tôi khoác balo lên vai.* "Tôi về nha Vy, Hân!"')
        ids = {r["id"] for r in dec["_ambient"]}
        self.assertIn(dec["speaker"], ("vy", "han"))
        self.assertEqual(ids, {"khanh"})  # Tuấn is not in the yard
        for r in dec["_ambient"]:
            self.assertTrue(r["label"] and r["reaction"])

    def test_calling_everyone_leaves_no_ambient(self):
        _, _, _, dec = self._route('"Tôi về trước nha mọi người!"')
        self.assertEqual(dec["_ambient"], [])

    def test_writer_line_is_cut_off_and_kept_apart(self):
        from rplab.pipeline.v3_pipeline import commit_v3_npc_reply

        pack, state, history, dec = self._route('"Tôi về nha Vy, Hân!"')
        reply = '"Ừ, về cẩn thận nha!" *Vy vẫy tay.*\n[XUNG QUANH] *Khánh liếc qua rồi quay lại chuyện riêng.*'
        turn, _ = commit_v3_npc_reply(pack, state, history, dec, reply)
        self.assertNotIn("XUNG QUANH", turn["content"])
        self.assertNotIn("Khánh", turn["content"])
        self.assertEqual(turn["ambient"]["source"], "writer")
        self.assertIn("Khánh liếc qua", turn["ambient"]["text"])

    def test_a_tagged_line_written_first_keeps_the_reply(self):
        """Everything after the tag used to count as ambient: a writer that led with it saved an empty turn."""
        from rplab.pipeline.v3_pipeline import commit_v3_npc_reply

        pack, state, history, dec = self._route('"Tôi về nha Vy, Hân!"')
        reply = '[XUNG QUANH] *Khánh liếc qua rồi quay lại chuyện riêng.*\n"Ừ, về cẩn thận nha!" *Vy vẫy tay.*'
        turn, _ = commit_v3_npc_reply(pack, state, history, dec, reply)
        self.assertEqual(turn["content"], '"Ừ, về cẩn thận nha!" *Vy vẫy tay.*')
        self.assertIn("Khánh liếc qua", turn["ambient"]["text"])
        self.assertNotIn("Vy vẫy tay", turn["ambient"]["text"])

    def test_writer_is_asked_in_the_default_layout(self):
        """The ask used to ride the v4-only psychology block: in the default layout the writer never
        saw it and the stock pool line was used every time."""
        from rplab.pipeline import compiler, v3_pipeline

        pack, state, history, dec = self._route('"Tôi về nha Vy, Hân!"')
        self.assertTrue(dec.get("_ambient"))
        sections = v3_pipeline.build_v3_context_sections(pack, state, history, dec)
        msgs = compiler.compile_context_4zones(pack, state, history, dec, v3_pack=sections)
        self.assertIn("[XUNG QUANH]", msgs[-1]["content"])

    def test_no_stock_line_when_writer_skips_it(self):
        """A canned line ("khẽ gật nhẹ, giữ vẻ mặt hòa nhã") breaks the mood: none at all is better."""
        from rplab.pipeline.v3_pipeline import commit_v3_npc_reply

        pack, state, history, dec = self._route('"Tôi về nha Vy, Hân!"')
        turn, _ = commit_v3_npc_reply(pack, state, history, dec, '"Ừ, về cẩn thận nha!"')
        self.assertNotIn("ambient", turn)


if __name__ == "__main__":
    unittest.main()
