import copy
import unittest

from iso_engine import turn_logic as logic


def event(text, **extra):
    return {"actor_id": "user", "kind": "speech", "text": text,
            "witnesses": ["user", "vy", "tuan"], "clock": {"hour": 8},
            "location_id": "yard", **extra}


class TurnLogicTests(unittest.TestCase):
    def setUp(self):
        self.pack = {"characters": {"vy": {"meta": {"name": "Vy"}},
                                    "tuan": {"meta": {"name": "Tuấn"}}}}

    def test_detection_is_quote_aware_and_bounded(self):
        self.assertTrue(logic.needs_logic('Vy ơi? Tuấn nói sao!'))
        self.assertFalse(logic.needs_logic('Vy nói “Một. Hai?”'))
        self.assertFalse(logic.needs_logic('“Không đóng. Tuấn ơi?'))
        self.assertFalse(logic.needs_logic('A. B.' + 'x' * 4096))

    def test_valid_split_preserves_events_and_identifies_targets(self):
        source = [event('Vy ơi? Tuấn ơi!')]
        proposal = {"events": [{"text": "Vy ơi?", "kind": "speech", "target_id": "vy"},
                               {"text": "Tuấn ơi!", "kind": "speech", "target_id": "tuan"}]}
        before = copy.deepcopy((source, proposal))
        result = logic.refine(self.pack, source, proposal)
        self.assertEqual([item["target_id"] for item in result], ["vy", "tuan"])
        self.assertEqual([item["text"] for item in result], ["Vy ơi?", "Tuấn ơi!"])
        self.assertTrue(all(item["clock"] == {"hour": 8} and item["witnesses"] == source[0]["witnesses"] for item in result))
        self.assertEqual((source, proposal), before)

    def test_rejects_changes_movement_bad_targets_private_and_quotes(self):
        cases = [
            ('Vy ơi? Tuấn ơi!', ['Vy ơi?', 'Tuấn ơi.']),
            ('Vy nói “A. B”. Tuấn ơi!', ['Vy nói “A.', 'B”. Tuấn ơi!']),
            ('Tôi đi đến sân. Vy ơi!', ['Tôi đi đến sân.', 'Vy ơi!']),
        ]
        for text, parts in cases:
            src = [event(text)]
            proposal = {"events": [{"text": part, "kind": "speech", "target_id": None} for part in parts]}
            self.assertEqual(logic.refine(self.pack, src, proposal), src)
        src = [event('Vy ơi? Tuấn ơi!')]
        bad_target = {"events": [{"text": "Vy ơi?", "kind": "speech", "target_id": "tuan"},
                                 {"text": "Tuấn ơi!", "kind": "speech", "target_id": None}]}
        self.assertEqual(logic.refine(self.pack, src, bad_target), src)
        src[0]["kind"] = "whisper"
        self.assertEqual(logic.refine(self.pack, src, bad_target), src)

    def test_private_requires_proof_and_cannot_expand_witnesses(self):
        src = [event('Vy ơi. Tôi ghé tai Vy nói nhỏ “Mã là X”.')]
        proposal = {"events": [{"text": 'Vy ơi.', "kind": "speech", "target_id": "vy"},
                               {"text": 'Tôi ghé tai Vy nói nhỏ “Mã là X”.', "kind": "whisper", "target_id": "vy"}]}
        result = logic.refine(self.pack, src, proposal)
        self.assertEqual(result[1]["witnesses"], ["user", "vy"])
        proposal["events"][1]["kind"] = "speech"
        self.assertEqual(logic.refine(self.pack, src, proposal), src)

    def test_summary_has_only_common_generic_counts(self):
        history = [{"events": [event('Công khai.'), event('SECRET', kind="whisper", witnesses=["user", "vy"])]},
                   {"events": [event('Mới.')]}, {"events": [event('Vừa nói.')]}]
        result = logic.local_summary(history, ["vy", "tuan"], recent=2)
        self.assertEqual(result, 'Trước đó ghi nhận 1 lời nói chung.')
        self.assertNotIn('SECRET', result)
        self.assertEqual(logic.local_summary(history, ["missing"], recent=0), '')


if __name__ == "__main__":
    unittest.main()
