import copy
import unittest

from iso_engine.event_memory import inspect_memories, memory_context, recall, recent_beliefs


def event(text='Tôi nói nhỏ với Vy: "Mã là HOA-17"', **overrides):
    return {"actor_id": "user", "kind": "whisper", "text": text,
            "witnesses": ["user", "vy"], "observers": ["tuan"],
            "clock": {"year": 2027, "day": 1, "hour": 8}, **overrides}


def message(turn_id, item):
    return {"speaker": "user", "turn_id": turn_id, "events": [item]}


class EventMemoryTests(unittest.TestCase):
    def test_inspector_retrieval_reason_and_writer_payload(self):
        history = [message(1, event('Mã là HOA-17')),
                   message(2, event('Mã là HOA-19'))]
        recent = inspect_memories(history, "vy", "")
        self.assertTrue(all(x["retrieval_reason"] == "recent" for x in recent))
        history = [message(1, event('Mã là CAM')),
                   message(2, event('Mã là TÍM'))]
        found = inspect_memories(history, "vy", "CAM")
        reasons = {x["turn_id"]: x["retrieval_reason"] for x in found}
        self.assertEqual(reasons, {1: "keyword", 2: "subject"})
        self.assertTrue(all("retrieval_reason" not in x for x in recall(history, ["vy"], "mã", recent=0)))

    def test_old_appointment_and_relays_suppressed_per_viewer(self):
        clock = {"mode": "day_counter", "day": 1, "hour": 8, "minute": 0}
        original = 'Hẹn gặp ở thư viện lúc 8 giờ ngày mai.'
        history = [message(1, event(original, witnesses=["user", "vy", "tuan"], clock=clock)),
                   message(2, event('Dời hẹn ở thư viện sang 9 giờ ngày mai.',
                                    witnesses=["user", "vy"], clock=clock)),
                   {"speaker": "tuan", "turn_id": 3, "events": [event(
                       'Tuấn kể “' + original + '”', actor_id="tuan", kind="speech",
                       witnesses=["tuan", "vy", "khanh"], clock=clock)]}]
        vy_recall = recall(history, ["vy"], "thư viện", recent=0)
        self.assertFalse(any(x["text"] == original for x in vy_recall))
        self.assertFalse({1, 3} & {x["turn_id"] for x in vy_recall})
        self.assertIn(1, [x["turn_id"] for x in recall(history, ["tuan"], "thư viện", recent=0)])
        self.assertEqual(recall(history, ["vy", "tuan"], "thư viện", recent=0), [])
        self.assertIn(1, [x["turn_id"] for x in inspect_memories(history, "vy", "thư viện")])
        self.assertEqual([x["turn_id"] for x in recall(history, ["khanh"], "thư viện", recent=0)], [3])
        history.append(message(4, event('Hủy hẹn ở thư viện.', witnesses=["user", "vy"], clock=clock)))
        vy_recall = recall(history, ["vy"], "thư viện", recent=0)
        self.assertFalse(any(x["text"] == original for x in vy_recall))
        self.assertFalse({1, 3} & {x["turn_id"] for x in vy_recall})
        self.assertIn(4, [x["turn_id"] for x in vy_recall])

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
                                    "confidence": "heard", "status": "active",
                                    "belief": "tentative", "belief_reason": "single_source"})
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
            "witnesses": ["vy", "tuan"], "source_type": "relay", "confidence": "reported", "status": "active",
            "belief": "tentative", "belief_reason": "single_source"})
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
        original = next(item for item in memory if item["turn_id"] == 1)
        self.assertEqual(original["status"], "superseded")
        self.assertTrue(all("HOA-17" not in item["text"] for item in recall(
            [first, correction, relay], ["tuan"], "mã", recent=0)))

    def test_relay_can_travel_multiple_hops_without_loops_or_hidden_sources(self):
        history = [message(1, event('Tôi nói nhỏ “Mã là HOA-17”'))]
        for number, speaker, recipient in ((2, "vy", "tuan"), (3, "tuan", "khanh"),
                                           (4, "khanh", "vy"), (5, "vy", "tuan")):
            history.append({"speaker": speaker, "turn_id": number, "events": [event(
                f'{speaker} nói “Mã là HOA-17”', actor_id=speaker, kind="speech",
                witnesses=[speaker, recipient], clock={"hour": number})]})
        found = inspect_memories(history, "khanh", "mã")
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["actor_id"], "tuan")
        self.assertEqual(found[0]["text"], "Mã là HOA-17")
        self.assertNotIn("vy", str(found))
        self.assertEqual(found[0]["belief"], "tentative")
        self.assertEqual([item["turn_id"] for item in inspect_memories(history, "vy", "mã")], [1])
        self.assertEqual([item["turn_id"] for item in inspect_memories(history, "tuan", "mã")], [2])

    def test_correction_after_first_hop_invalidates_later_relay_for_informed_npc(self):
        history = [message(1, event('Tôi nói “Mã là HOA-17”')),
                   {"speaker": "vy", "turn_id": 2, "events": [event(
                       'Vy nói “Mã là HOA-17”', actor_id="vy", witnesses=["vy", "tuan"])]},
                   message(3, event('Đính chính: Mã là HOA-18.', witnesses=["user", "khanh"])),
                   {"speaker": "tuan", "turn_id": 4, "events": [event(
                       'Tuấn nói “Mã là HOA-17”', actor_id="tuan", witnesses=["tuan", "khanh"])]}]
        found = inspect_memories(history, "khanh", "mã")
        old = next(item for item in found if item["actor_id"] == "tuan")
        self.assertEqual(old["status"], "superseded")
        self.assertNotIn("belief", old)
        self.assertTrue(all("HOA-17" not in item["text"] for item in recall(history, ["khanh"], "mã", recent=0)))

    def test_belief_compares_conflicting_values_after_permissions_and_trust(self):
        history = [message(1, event('Tôi nói “Mã là HOA-17”')),
                   {"speaker": "vy", "turn_id": 2, "events": [event(
                       'Vy kể “Mã là HOA-17”', actor_id="vy", witnesses=["vy", "tuan"])]},
                   message(3, event('Tôi nói “Mã là HOA-18”', witnesses=["user", "tuan"]))]
        found = recall(history, ["tuan"], "Mã HOA-18", recent=0)
        beliefs = {item["actor_id"]: (item["belief"], item["belief_reason"]) for item in found}
        self.assertEqual(beliefs, {"user": ("preferred", "direct"), "vy": ("doubtful", "direct")})
        found = recall(history, ["tuan"], "mã", recent=0, trust={"vy": 80, "user": 50})
        beliefs = {item["actor_id"]: (item["belief"], item["belief_reason"]) for item in found}
        self.assertEqual(beliefs, {"user": ("doubtful", "trust"), "vy": ("preferred", "trust")})
        found = recall(history, ["tuan"], "mã", recent=0, trust={"vy": 80, "user": 80})
        self.assertEqual(next(item for item in found if item["actor_id"] == "user")["belief_reason"], "direct")
        self.assertEqual(inspect_memories(history, "vy", "mã")[0]["belief"], "tentative")
        for item in recall(history, ["vy", "tuan"], "mã", recent=0, trust={"vy": 100}):
            self.assertNotIn("belief", item)

    def test_equal_strength_direct_claims_are_disputed_and_repeats_do_not_vote(self):
        history = [message(1, event('Tôi nói “Mã là HOA-17”')),
                   message(2, event('Tôi nói “Mã là HOA-18”'))]
        history.extend(message(n, event('Tôi nói “Mã là HOA-17”')) for n in range(3, 40))
        found = recall(history, ["vy"], "HOA-18", recent=0)
        self.assertTrue(any("HOA-17" in item["text"] for item in found))
        self.assertTrue(any("HOA-18" in item["text"] for item in found))
        self.assertTrue(all(item["belief"] == "disputed" and item["belief_reason"] == "tie" for item in found))

    def test_recent_beliefs_and_joint_pass_use_scoped_recent_without_query(self):
        history = [message(1, event('Tôi nói “Mã là HOA-17”')),
                   message(2, event('Tôi nói “Mã là HOA-18”'))]
        recent = recent_beliefs(history, ["vy"], recent=1)
        self.assertEqual(len(recent), 1)
        self.assertEqual(recent[0]["turn_id"], 2)
        self.assertEqual(recent[0]["belief"], "disputed")
        older, recent2 = memory_context(history, ["vy"], "câu hỏi không liên quan", recent=1)
        self.assertEqual(older, [])
        self.assertEqual(recent2, recent)
        self.assertEqual(recent_beliefs(history, ["vy", "tuan"], recent=10), [])

    def test_questions_do_not_become_beliefs_or_sources_for_relay(self):
        for text in ("Mã là gì", "Mã là gì nhỉ", 'Tôi hỏi “Mã là HOA-17”?',
                     'Tôi hỏi Vy “Mã là HOA-17”'):
            with self.subTest(text=text):
                history = [message(1, event(text)), {"speaker": "vy", "turn_id": 2, "events": [event(
                    'Vy kể “Mã là HOA-17”', actor_id="vy", witnesses=["vy", "tuan"])]}]
                self.assertNotIn("belief", inspect_memories(history, "vy")[0])
                self.assertEqual(inspect_memories(history, "tuan"), [])

    def test_invalid_trust_values_default_to_neutral(self):
        history = [message(1, event('Tôi nói “Mã là HOA-17”')),
                   message(2, event('Tôi nói “Mã là HOA-18”'))]
        for value in (10 ** 400, -1, 101, float("nan"), True, "80"):
            with self.subTest(value=type(value).__name__):
                items = inspect_memories(history, "vy", trust={"user": value})
                self.assertTrue(all(item["belief"] == "disputed" for item in items))

    def test_named_location_beliefs_through_relay_and_correction(self):
        history = [message(1, event('Tôi nói “Nem đang ở thư viện”')),
                   {"speaker": "vy", "turn_id": 2, "events": [event(
                       'Vy kể “Nem đang ở thư viện”', actor_id="vy", witnesses=["vy", "tuan"])]},
                   message(3, event('Tôi nói “Nem ở sân trường”', witnesses=["user", "tuan"]))]
        original = copy.deepcopy(history)
        result = inspect_memories(history, "tuan", "Nem ở đâu")
        beliefs = {item["actor_id"]: (item["belief"], item["belief_reason"]) for item in result}
        self.assertEqual(beliefs, {"user": ("preferred", "direct"), "vy": ("doubtful", "direct")})
        history.append(message(4, event('Đính chính: Nem ở sân trường.', witnesses=["user", "tuan"])))
        result = inspect_memories(history, "tuan", "Nem ở đâu")
        self.assertEqual(next(item for item in result if item["actor_id"] == "vy")["status"], "superseded")
        self.assertEqual(history[:3], original)

    def test_named_location_excludes_pronouns_other_times_negations_and_questions(self):
        for text in ("Tôi ở thư viện", "Anh ở thư viện", "Nem sẽ ở thư viện", "Nem ở thư viện ngày mai",
                     "Nem ở thư viện lúc 8 giờ", "Nem không ở thư viện", "Nem ở đâu", "Nem ở thư viện?"):
            with self.subTest(text=text):
                item = inspect_memories([message(1, event(text))], "vy")[0]
                self.assertNotIn("belief", item)

    def test_subject_specificity_distinguishes_door_code_and_ticket_code(self):
        history = [message(1, event('Tôi nói “Mã cửa là A-12”')),
                   message(2, event('Tôi nói “Mã vé là B-27”')),
                   message(3, event('Tôi nói “Mã là C-39”'))]
        for question, expected in (("Mã cửa là gì?", "A-12"), ("Mã vé là gì?", "B-27")):
            with self.subTest(question=question):
                result = recall(history, ["vy"], question, recent=0)
                self.assertEqual(len(result), 1)
                self.assertIn(expected, result[0]["text"])
        generic_only = [message(3, event('Tôi nói “Mã là C-39”'))]
        self.assertEqual(recall(generic_only, ["vy"], "Mã cửa là gì?", recent=0), [])

    def test_generic_code_questions_do_not_invent_a_qualifier(self):
        history = [message(1, event('Tôi nói “Mã là C-39”'))]
        for question in ("mã mà Vy nghe là gì", "mã hôm trước là gì", "mã cũ là gì",
                         "mã đúng là gì", "mã tui nói là gì"):
            with self.subTest(question=question):
                result = recall(history, ["vy"], question, recent=0)
                self.assertEqual(len(result), 1)
                self.assertIn("C-39", result[0]["text"])

    def test_code_qualifier_can_come_from_an_explicit_subject(self):
        history = [message(1, event('Tôi nói “Mã bưu điện là Z-54”')),
                   message(2, event('Tôi nói “Mã là C-39”'))]
        result = recall(history, ["vy"], "Mã bưu điện là gì?", recent=0)
        self.assertEqual([item["turn_id"] for item in result], [1])

    def test_common_synonyms_generalize_beyond_evaluation_fixture(self):
        cases = [
            ('Tên hàng là Ngọc', 'Danh xưng hàng là gì'),
            ('Màu áo là tím', 'Sắc trang phục là gì'),
            ('Giờ hẹn là 9 giờ', 'Thời gian hẹn là gì'),
            ('An đang ở ga tàu', 'Vị trí nhân vật An lúc này'),
            ('Mã là D-42', 'Ký hiệu bí mật là gì'),
        ]
        for claim, query in cases:
            with self.subTest(claim=claim):
                history = [message(1, event(f'Tôi nói “{claim}”'))]
                history.extend(message(i, event("Tôi chào Vy", kind="speech")) for i in range(2, 102))
                result = recall(history, ["vy"], query)
                self.assertTrue(result)
                self.assertEqual(result[0]["turn_id"], 1)
                self.assertEqual(recall(history, ["khanh"], query), [])

    def test_subject_priority_keeps_visible_conflicting_values(self):
        history = [message(1, event('Tôi nói “Mã vé là A-12”')),
                   message(2, event('Tôi nói “Mã vé là B-27”')),
                   message(3, event('Tôi nói “Mã cửa là C-39”'))]
        result = recall(history, ["vy"], "Mã vé A-12 đúng không?", recent=0)
        self.assertEqual({item["turn_id"] for item in result}, {1, 2})
        self.assertTrue(all(item["belief"] == "disputed" for item in result))

    def test_named_location_question_does_not_match_another_person(self):
        history = [message(1, event('Tôi nói với Vy “Nem ở thư viện”')),
                   message(2, event('Tôi nói với Vy “An ở nhà ga”'))]
        an = recall(history, ["vy"], "Vị trí của An ở đâu?", recent=0)
        self.assertEqual([item["turn_id"] for item in an], [2])
        unknown = recall(history, ["vy"], "Vị trí của Tuấn ở đâu?", recent=0)
        self.assertEqual(unknown, [])


if __name__ == "__main__":
    unittest.main()
