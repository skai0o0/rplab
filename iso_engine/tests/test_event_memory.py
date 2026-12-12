import copy
import unittest

from iso_engine.event_memory import inspect_memories, recall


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
                                    "witnesses": ["user", "vy"], "source_type": "direct",
                                    "confidence": "heard", "status": "active"})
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

    def test_relay_only_verbatim_quotation_directly_heard_by_speaker(self):
        original = message(1, event('Tôi thì thầm với Vy “Mã là HOA-17”'))
        spoken = {"speaker": "vy", "turn_id": 2, "events": [event(
            'Vy kể bí mật của mình: "Mã là HOA-17". Tôi bịa thêm là ở nhà Vy.',
            actor_id="vy", kind="speech", witnesses=["vy", "tuan"],
            clock={"hour": 9}, observers=[])]}
        history = [original, spoken]
        for n in range(3, 105):
            history.append(message(n, event("Chào Tuấn", kind="speech", witnesses=["user", "tuan"])))
        result = recall(history, ["tuan"], "mã", recent=20)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0], {"turn_id": 2, "event_index": 0, "actor_id": "vy",
            "kind": "speech", "text": "Mã là HOA-17", "clock": {"hour": 9},
            "witnesses": ["vy", "tuan"], "source_type": "relay", "confidence": "reported", "status": "active"})
        self.assertNotIn("nhà Vy", str(result))
        self.assertNotIn("user", result[0]["witnesses"])
        self.assertEqual(recall(history, ["khanh"], "mã", recent=0), [])
        self.assertEqual(recall(history, ["vy", "tuan"], "mã", recent=0)[0]["source_type"], "relay")
        spoken["events"][0]["text"] = 'Vy nói “Mã là HOA-18”'
        self.assertEqual(recall(history, ["tuan"], "mã", recent=0), [])
        spoken["events"][0]["text"] = 'Vy nói “Mã là HOA-17 thêm thắt”'
        self.assertEqual(recall(history, ["tuan"], "mã", recent=0), [])

    def test_relay_requires_prior_direct_witness_and_valid_actor(self):
        initial = message(1, event('Tôi nói nhỏ “Mã là HOA-17”'))
        def speech(speaker, text, actor=None):
            return {"speaker": speaker, "turn_id": 2, "events": [event(
                text, actor_id=actor or speaker, kind="speech", witnesses=[speaker, "tuan"])]}
        for candidate in (speech("khanh", '“Mã là HOA-17”'),
                          speech("vy", '“Mã là HOA-17”', actor="khanh"),
                          speech("nguoi_dan_truyen", '“Mã là HOA-17”'),
                          speech("toan_canh", '“Mã là HOA-17”')):
            with self.subTest(candidate=candidate):
                self.assertEqual(inspect_memories([initial, candidate], "tuan", "mã"), [])
        relay = speech("vy", '“Mã là HOA-17”')
        self.assertEqual(inspect_memories([relay, initial], "tuan", "mã"), [])
        self.assertEqual(inspect_memories([{"speaker": "user", "turn_id": 1,
                          "content": '“Mã là HOA-17”', "witnesses": ["vy"]}, relay], "tuan"), [])

    def test_negated_relay_and_negated_source_are_not_affirmed(self):
        source = message(1, event('Tôi nói nhỏ “Mã là HOA-17”'))
        relay = {"speaker": "vy", "turn_id": 2, "events": [event(
            'Vy không hề nói “Mã là HOA-17”', actor_id="vy", kind="speech", witnesses=["vy", "tuan"])]}
        self.assertEqual(inspect_memories([source, relay], "tuan"), [])
        relay["events"][0]["text"] = 'Vy nói “Mã là HOA-17”'
        source["events"][0]["text"] = 'Tôi chưa từng nói “Mã là HOA-17”'
        self.assertEqual(inspect_memories([source, relay], "tuan"), [])
        direct = inspect_memories([source, relay], "vy")
        self.assertEqual(len(direct), 1)
        self.assertEqual(direct[0]["text"], 'Tôi chưa từng nói “Mã là HOA-17”')
        correction = message(3, event('Đính chính: Mã là HOA-18.'))
        self.assertNotIn("supersedes", inspect_memories([source, correction], "vy")[0])

    def test_old_npc_thought_mislabeled_speech_does_not_relay(self):
        first = message(1, event('Tôi nói nhỏ “Mã là HOA-17”'))
        thought = {"speaker": "vy", "turn_id": 2, "events": [event(
            'Vy nghĩ thầm “Mã là HOA-17”', actor_id="vy", kind="speech", witnesses=["vy", "tuan"])]}
        self.assertEqual(inspect_memories([first, thought], "tuan", "mã"), [])
        thought["events"][0]["text"] = 'Vy kể “Mã là HOA-17”'
        self.assertEqual(inspect_memories([first, thought], "tuan", "mã")[0]["source_type"], "relay")

    def test_old_user_thought_mislabeled_speech_is_not_a_source(self):
        first = message(1, event('Tôi nghĩ thầm “Mã là HOA-17”', kind="speech"))
        relay = {"speaker": "vy", "turn_id": 2, "events": [event(
            'Vy kể “Mã là HOA-17”', actor_id="vy", kind="speech", witnesses=["vy", "tuan"])]}
        self.assertEqual(inspect_memories([first, relay], "vy", "mã"), [])
        self.assertEqual(inspect_memories([first, relay], "tuan", "mã"), [])

    def test_thought_words_inside_quoted_speech_do_not_hide_it(self):
        first = message(1, event('Tôi kể “Tôi nghĩ thầm về hoa”', kind="speech"))
        relay = {"speaker": "vy", "turn_id": 2, "events": [event(
            'Vy kể “Tôi nghĩ thầm về hoa”', actor_id="vy", kind="speech", witnesses=["vy", "tuan"])]}
        self.assertEqual(inspect_memories([first, relay], "tuan", "hoa")[0]["text"], "Tôi nghĩ thầm về hoa")

    def test_private_correction_is_scoped_even_inside_recent_window(self):
        first = message(1, event('Tôi nói nhỏ với Vy “Mã là HOA-17”', witnesses=["user", "vy", "tuan"]))
        correction = message(2, event('Tôi nói nhỏ với Vy “Đính chính: Mã là HOA-18.”'))
        history = [first, correction]
        vy = inspect_memories(history, "vy")
        self.assertEqual([item["turn_id"] for item in vy], [2, 1])
        self.assertEqual([item["status"] for item in vy], ["active", "superseded"])
        self.assertEqual(vy[0]["source_type"], "correction")
        self.assertEqual(vy[0]["supersedes"], {"turn_id": 1, "event_index": 0})
        tuan = inspect_memories(history, "tuan")
        self.assertEqual(len(tuan), 1)
        self.assertEqual(tuan[0]["status"], "active")
        self.assertEqual(recall(history, ["vy"], "mã", recent=1), [])
        self.assertEqual(recall(history, ["tuan"], "mã", recent=0)[0]["turn_id"], 1)
        self.assertEqual(recall(history, ["vy", "tuan"], "mã", recent=0), [])

    def test_correction_does_not_expose_private_source_link(self):
        old = message(1, event('Tôi nói nhỏ “Mã là HOA-17”', witnesses=["user", "vy"]))
        corrected = message(2, event('Đính chính: Mã là HOA-18.', kind="speech",
                                     witnesses=["user", "vy", "tuan"]))
        history = [old, corrected]
        self.assertNotIn("supersedes", inspect_memories(history, "tuan")[0])
        group = recall(history, ["vy", "tuan"], "mã", recent=0)
        self.assertEqual(len(group), 1)
        self.assertNotIn("supersedes", group[0])
        self.assertEqual(inspect_memories(history, "vy")[0]["supersedes"]["turn_id"], 1)

    def test_questions_negations_unrelated_claims_are_not_corrections(self):
        first = message(1, event('Tôi nói “Mã là HOA-17”'))
        for text in ('Mã là HOA-18?', 'Đính chính: Mã không là HOA-18.',
                     'Đính chính: Mã là không phải HOA-18.', 'Đính chính: Tên là Vy.'):
            with self.subTest(text=text):
                history = [first, message(2, event(text))]
                initial = next(item for item in inspect_memories(history, "vy") if item["turn_id"] == 1)
                self.assertEqual(initial["status"], "active")

    def test_negated_quoted_corrections_and_ambiguous_quotes_are_not_asserted(self):
        first = message(1, event('Tôi nói “Mã là HOA-17”'))
        for text in ('Tôi không nói “Đính chính: Mã là HOA-18.”',
                     'Tôi có nói “Đính chính: Mã là HOA-18” không?',
                     'Tôi hỏi “Đính chính: Mã là HOA-18.”',
                     '“Đính chính: Mã là HOA-18.” rồi nhắc “chuyện khác”'):
            with self.subTest(text=text):
                found = inspect_memories([first, message(2, event(text))], "vy")
                self.assertEqual(found[0]["source_type"], "direct")
                self.assertEqual(found[1]["status"], "active")

    def test_multiple_quotes_do_not_establish_a_relay_source(self):
        first = message(1, event('Tôi nói “Mã là HOA-17” và “chuyện khác”'))
        relay = {"speaker": "vy", "turn_id": 2, "events": [event(
            'Vy kể “Mã là HOA-17”', actor_id="vy", witnesses=["vy", "tuan"])]}
        self.assertEqual(inspect_memories([first, relay], "tuan"), [])
        first["events"][0]["text"] = 'Tôi nói “Mã là HOA-17”'
        relay["events"][0]["text"] += ' và “chuyện khác”'
        self.assertEqual(inspect_memories([first, relay], "tuan"), [])

    def test_relay_source_viewer_sees_original_without_own_relay(self):
        first = message(1, event('Tôi nói “Mã là HOA-17”'))
        relay = {"speaker": "vy", "turn_id": 2, "events": [event(
            'Vy kể “Mã là HOA-17”', actor_id="vy", witnesses=["vy", "tuan"])]}
        found = inspect_memories([first, relay], "vy")
        self.assertEqual([item["turn_id"] for item in found], [1])
        self.assertEqual(inspect_memories([first, relay], "tuan")[0]["source_type"], "relay")

    def test_repeated_same_value_correction_has_no_supersedes_link(self):
        first = message(1, event('Tôi nói “Mã là HOA-17”'))
        repeat = message(2, event('Đính chính: Mã là HOA-17.'))
        memories = inspect_memories([first, repeat], "vy")
        self.assertNotIn("supersedes", memories[0])
        self.assertEqual(memories[1]["status"], "active")

    def test_relay_of_old_quote_after_correction_is_stale_for_informed_viewer(self):
        first = message(1, event('Tôi nói “Mã là HOA-17”', witnesses=["user", "vy", "tuan"]))
        correction = message(2, event('Đính chính: Mã là HOA-18.', witnesses=["user", "tuan"]))
        relay = {"speaker": "vy", "turn_id": 3, "events": [event(
            'Vy kể “Mã là HOA-17”', actor_id="vy", kind="speech", witnesses=["vy", "tuan"])]}
        memory = inspect_memories([first, correction, relay], "tuan")
        self.assertEqual(memory[0]["source_type"], "relay")
        self.assertEqual(memory[0]["status"], "superseded")
        self.assertTrue(all("HOA-17" not in item["text"] for item in recall(
            [first, correction, relay], ["tuan"], "mã", recent=0)))


if __name__ == "__main__":
    unittest.main()
