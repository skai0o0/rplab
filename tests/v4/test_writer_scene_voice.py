"""V4 writer: replies start from the character's place in the scene, and recent tics are named so they vary."""

import unittest

from rplab.pipeline import compiler

ANH = "duong_ngoc_anh"


def _anh(text, tid):
    return {"turn_id": tid, "speaker": ANH, "content": text}


class RepetitionGuardTest(unittest.TestCase):
    def test_needs_two_own_messages(self):
        hist = [{"turn_id": 1, "speaker": "user", "content": "ê"}, _anh('*Tặc lưỡi một cái.* "Gì?"', 2)]
        self.assertEqual(compiler._repetition_guard(hist, ANH, "Ánh"), "")

    def test_names_repeated_openers_and_gestures(self):
        hist = [
            _anh('*Tặc lưỡi một cái, lườm Nem.* "Đụ mẹ, gì nữa?"', 2),
            {"turn_id": 3, "speaker": "user", "content": "*cười*"},
            _anh('*Nảy người lên, tặc lưỡi rồi bám chặt ga giường.* "Đụ mẹ... sâu quá!"', 4),
            _anh('*Tặc lưỡi một cái, lột áo ra.* "Má nó, coi nè."', 6),
        ]
        block = compiler._repetition_guard(hist, ANH, "Ánh")
        self.assertIn("TRÁNH LẶP", block)
        self.assertIn("Tặc lưỡi một cái", block)  # opener
        self.assertIn("tặc lưỡi", block)  # gesture found in 3 messages
        self.assertIn("Đụ mẹ", block)  # dialogue opener
        self.assertNotIn("một cái", block.split("Cử chỉ")[1])  # filler pairs are not tics

    def test_other_speakers_do_not_count(self):
        hist = [
            {"turn_id": 1, "speaker": "kim_ngan", "content": '*Tặc lưỡi.* "A"'},
            {"turn_id": 2, "speaker": "kim_ngan", "content": '*Tặc lưỡi.* "B"'},
            _anh('*Ngồi xuống.* "Ừ"', 3),
        ]
        self.assertEqual(compiler._repetition_guard(hist, ANH, "Ánh"), "")


class MarkerLegendTest(unittest.TestCase):
    def test_thought_marker_is_spelled_out(self):
        from rplab.storage import prompts
        legend = prompts.get_text("writer.v4_markers")
        # The old "`...`" wording made the model start thought lines with an ellipsis.
        self.assertIn("[Nghĩ: ...]", legend)
        for marker in ("[Ảnh:", "[Ghi âm:", "[Vị trí:", "[Âm thanh:"):
            self.assertIn(marker, legend)
        self.assertIn("[Nghĩ: ...]", prompts.get_text("writer.v4_shape_in_person"))


if __name__ == "__main__":
    unittest.main()


class WriterStyleTest(unittest.TestCase):
    """Văn phong (World tab): concise / neutral / detailed, and one person per message."""

    def _zone4(self, options):
        from rplab.domains import presence
        from rplab.pipeline import orchestrator, v3_pipeline
        from tests.v3.test_continuity_and_k25 import make_k25_pack

        pack = make_k25_pack()
        state = presence.ensure_v3_state(pack, {"simulation_enabled": True})
        history = [{"turn_id": 1, "speaker": "user", "content": '*Tôi quay sang Ánh* "Slide xong chưa?"'}]
        dec, state, _ = v3_pipeline.route_v3_turn("", "", "", pack, state, history, new_user_turn=True, options={"chain_max": 0})
        return orchestrator.compile_turn(pack, state, history, dec, [], options)[0][2]["content"]

    def test_each_style_sets_the_last_words(self):
        neutral = self._zone4({})
        self.assertNotIn("VĂN PHONG NGẮN GỌN", neutral)
        self.assertNotIn("VĂN PHONG CHI TIẾT", neutral)
        concise = self._zone4({"writer_style": "concise"})
        self.assertIn("VĂN PHONG NGẮN GỌN", concise)
        detailed = self._zone4({"writer_style": "detailed"})
        self.assertIn("VĂN PHONG CHI TIẾT", detailed)
        # The style comes after the checklist so it overrides its 80-160 words; the split rule is last.
        self.assertGreater(detailed.index("VĂN PHONG CHI TIẾT"), detailed.index("Tin vừa rồi cần đáp lại"))
        for z4 in (neutral, concise, detailed):
            self.assertTrue(z4.rstrip().endswith("Tối đa 2 tin."))
            self.assertIn("BẮT BUỘC viết thành 2 tin", z4)
