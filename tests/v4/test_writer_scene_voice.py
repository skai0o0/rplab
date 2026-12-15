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
