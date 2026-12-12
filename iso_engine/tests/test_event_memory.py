import copy
import unittest

from iso_engine.event_memory import recall


def event(text='Tôi nói nhỏ với Vy: "Mã là HOA-17"', **overrides):
    return {"actor_id": "user", "kind": "whisper", "text": text,
            "witnesses": ["user", "vy"], "observers": ["tuan"],
            "clock": {"year": 2027, "day": 1, "hour": 8}, **overrides}


def message(turn_id, item):
    return {"speaker": "user", "turn_id": turn_id, "events": [item]}


class EventMemoryTests(unittest.TestCase):
    def test_recall_after_100_turns_and_permissions(self):
        history = [message(1, event())]
        history.extend(message(i, event("Tôi chào Vy", kind="speech")) for i in range(2, 102))
        original = copy.deepcopy(history)
        found = recall(history, ["vy"], "Vy ơi, mã lúc trước là gì nhỉ?")
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0], {"turn_id": 1, "event_index": 0, "actor_id": "user",
                                    "kind": "whisper", "text": event()["text"],
                                    "clock": {"year": 2027, "day": 1, "hour": 8},
                                    "witnesses": ["user", "vy"]})
        for viewers in (["tuan"], ["khanh"], ["vy", "tuan"], []):
            with self.subTest(viewers=viewers):
                self.assertEqual(recall(history, viewers, "mã là gì"), [])
        self.assertEqual(history, original)

    def test_recent_is_counted_in_projected_history(self):
        history = [message(1, event())]
        history.extend(message(i, event("mã mới", witnesses=["user", "khanh"], observers=[]))
                       for i in range(2, 40))
        self.assertEqual(recall(history, ["vy"], "mã", recent=1), [])
        self.assertEqual(recall(history, ["vy"], "mã", recent=0)[0]["turn_id"], 1)
        history.append(message(40, event("chào Vy", kind="speech")))
        self.assertEqual(recall(history, ["vy"], "mã", recent=1)[0]["turn_id"], 1)

    def test_legacy_witnesses_do_not_shift_the_projected_recent_window(self):
        history = [message(1, event()),
                   {"speaker": "user", "turn_id": 2, "content": "tin cũ",
                    "witnesses": ["user", "vy"]}]
        self.assertEqual(recall(history, ["vy"], "mã", recent=1), [])
        history.append(message(3, event("Chào Vy", kind="speech")))
        self.assertEqual(recall(history, ["vy"], "mã", recent=1)[0]["turn_id"], 1)

    def test_rare_relevant_word_beats_many_recent_name_matches(self):
        history = [message(1, event('Tôi nói nhỏ: "Mã là HOA-17"'))]
        history.extend(message(i, event("Vy ơi, chiều nay thế nào?", kind="speech"))
                       for i in range(2, 102))
        result = recall(history, ["vy"], "Vy ơi, mã lúc trước là gì nhỉ?", recent=0)
        self.assertEqual(result[0]["turn_id"], 1)

    def test_ignores_writer_thought_legacy_invalid_and_unknown_witnesses(self):
        fake = event('Mã Writer bịa HOA-99')
        history = [
            {"speaker": "vy", "turn_id": 1, "events": [fake]},
            message(2, event("mã suy nghĩ", kind="thought")),
            {"speaker": "user", "turn_id": 3, "content": "mã cũ", "witnesses": ["vy"]},
            message(True, event("mã sai ID")),
            message(5, event("mã giả actor", actor_id="vy")),
            message(6, event("mã không quyền", witnesses=["user", None])),
            message(7, event("mã sai loại", kind=[])),
            message(8, event("mã quan sát", witnesses=["user"], observers=["vy"])),
        ]
        self.assertEqual(recall(history, ["vy"], "mã", recent=0), [])

    def test_relevance_recency_and_bounded_fields(self):
        history = [message(1, event("mã bưu kiện xanh", clock={"hour": 8, "extra": "secret"})),
                   message(2, event("mã cũ")), message(3, event("mã bưu kiện đỏ"))]
        result = recall(history, ["vy"], "mã bưu kiện", recent=0, limit=2)
        self.assertEqual([item["turn_id"] for item in result], [3, 1])
        self.assertEqual(result[1]["clock"], {"hour": 8})
        self.assertEqual(recall(history, ["vy"], "mã", recent=0, limit=0), [])
        self.assertEqual(recall(history, ["vy", None], "mã", recent=0), [])


if __name__ == "__main__":
    unittest.main()
