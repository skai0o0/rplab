"""Logic points at numbered message segments instead of copying the player's words."""

from __future__ import annotations

import unittest

from rplab.epistemic import segments as sg
from rplab.pipeline import golden, stage1_logic

MSG = '*Tôi ghé sát tai Khánh, thì thầm.* "Chị giữ bí mật giùm em nha." *Rồi tôi quay sang Vy.* "Vy ơi, đi ăn không?"'


class SplitTests(unittest.TestCase):
    def test_blocks_are_exact_and_ordered(self):
        segs = sg.split(MSG)
        self.assertEqual(len(segs), 4)
        for s in segs:
            self.assertEqual(MSG[s["start"]:s["end"]], s["text"])
        self.assertEqual([s["id"] for s in segs], ["s1", "s2", "s3", "s4"])

    def test_long_block_splits_by_sentence(self):
        text = "*" + " ".join(f"Câu số {i} khá dài để vượt giới hạn đoạn." for i in range(12)) + "*"
        segs = sg.split(text)
        self.assertGreater(len(segs), 1)
        self.assertEqual(sg.span_text(text, segs, [s["id"] for s in segs]), text)

    def test_non_contiguous_ids_are_rejected(self):
        segs = sg.split(MSG)
        self.assertIsNone(sg.span_text(MSG, segs, ["s1", "s3"]))
        self.assertIsNone(sg.span_text(MSG, segs, ["s9"]))


class ExpandIntoStage1Tests(unittest.TestCase):
    def test_segment_answer_splits_whisper_from_public_line(self):
        pack, scenes = golden.load_golden()
        st = golden.initial_state(pack, scenes[0])
        logic = {
            "continuity_action": "split_events",
            "events": [
                {"segments": ["s1", "s2"], "delivery_state": "whisper", "target_ids": ["khanh"]},
                {"segments": ["s3", "s4"], "delivery_state": "public_room", "target_ids": ["vy"]},
            ],
        }
        payloads = []

        def fake(sp, ut):
            payloads.append(ut)
            return dict(logic), 0.0

        res = stage1_logic.run_stage1(pack, st, [], MSG, extract_fn=fake)
        self.assertEqual(res["stage1_source"], "logic_llm")
        self.assertIn('"message_segments"', payloads[0])
        texts = [e["text"] for e in res["events"]]
        self.assertEqual(texts[0], MSG[: MSG.index('" *Rồi') + 1])
        self.assertTrue(texts[1].endswith('"Vy ơi, đi ăn không?"'))

    def test_location_evidence_from_segment(self):
        segs = sg.split('*Tôi đi ra căn tin.* "Cô ơi!"')
        prop = sg.expand({"location_updates": [{"actor_id": "user", "phase": "arrived", "evidence_segments": ["s1"]}]},
                         '*Tôi đi ra căn tin.* "Cô ơi!"', segs)
        self.assertEqual(prop["location_updates"][0]["evidence_quote"], "Tôi đi ra căn tin.")


if __name__ == "__main__":
    unittest.main()
