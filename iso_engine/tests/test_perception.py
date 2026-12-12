import copy
import unittest

from iso_engine.perception import build_events, visible_history


class PerceptionTests(unittest.TestCase):
    def setUp(self):
        self.pack = {
            "cast": [{"char_id": name} for name in ("vy", "tuan", "khanh", "door")],
            "characters": {
                "vy": {"meta": {"name": "Lê Phương Vy", "aliases": ["Vy"]}},
                "tuan": {"meta": {"name": "Tuấn"}},
                "khanh": {"meta": {"name": "Khánh"}},
                "door": {"meta": {"name": "Hân"}},
            },
        }
        self.before = {
            "clock": {"hour": 8, "minute": 0},
            "entities": {
                "user": {"location_id": "bus"}, "vy": {"location_id": "bus"},
                "tuan": {"location_id": "bus"}, "door": {"location_id": "bus", "at_door": True},
                "khanh": {"location_id": "yard"},
            },
            "active_channel": {"channel_type": "in_person", "participants": ["user", "vy", "tuan"]},
        }
        self.after = copy.deepcopy(self.before)
        self.after["clock"]["minute"] = 10
        self.after["entities"]["user"]["location_id"] = "yard"
        self.decision = {"user_move_to": "yard", "move_status": "arrived"}

    def test_whisper_move_greeting_has_separate_witnesses(self):
        text = 'Tôi ghé tai Vy nói nhỏ “Mã là HOA-17”, rồi đi đến sân trường và chào Khánh.'
        before, after = copy.deepcopy(self.before), copy.deepcopy(self.after)
        events = build_events(self.pack, before, after, text, self.decision)
        self.assertEqual([e["kind"] for e in events], ["whisper", "move", "speech"])
        self.assertEqual(events[0]["witnesses"], ["user", "vy"])
        self.assertEqual(events[0]["observers"], ["tuan"])
        self.assertEqual(events[0]["target_id"], "vy")
        self.assertEqual(events[1]["location_id"], "bus")
        self.assertEqual(events[2]["witnesses"], ["user", "khanh"])
        self.assertEqual(events[2]["target_id"], "khanh")
        self.assertEqual(before, self.before)
        self.assertEqual(after, self.after)

    def test_sentence_boundaries_and_transit_do_not_add_destination_people(self):
        text = 'Tôi thì thầm với Vy: "Mã là HOA-17". Sau đó tôi đi đến sân trường. Tôi nói với Khánh: "Chào cậu!"'
        self.after["entities"]["user"]["transit"] = {"from": "bus", "to": "yard"}
        decision = {**self.decision, "move_status": "in_transit", "moving_companions": ["vy"]}
        events = build_events(self.pack, self.before, self.after, text, decision)
        self.assertEqual([e["kind"] for e in events], ["whisper", "move", "speech"])
        self.assertIsNone(events[2]["location_id"])
        self.assertEqual(events[2]["witnesses"], ["user", "vy"])
        self.assertNotIn("khanh", events[2]["witnesses"])

    def test_remote_thought_and_ambiguous_move_fail_closed(self):
        state = copy.deepcopy(self.before)
        state["active_channel"] = {"channel_type": "dm_text", "participants": ["user", "khanh"]}
        event = build_events(self.pack, state, state, "Chào Khánh", {"user_move_to": "stay"})[0]
        self.assertEqual(event["kind"], "message")
        self.assertEqual(event["witnesses"], ["user", "khanh"])
        thought = build_events(self.pack, state, state, "Tôi nghĩ thầm: bí mật", {})[0]
        self.assertEqual(thought["witnesses"], ["user"])
        ambiguous = build_events(self.pack, self.before, self.after, "Sau đó tới sân trường và chào Khánh", self.decision)
        self.assertEqual(ambiguous[0]["witnesses"], ["user"])

    def test_name_in_private_quote_does_not_become_recipient(self):
        events = build_events(self.pack, self.before, self.before,
                              'Tôi nói nhỏ: "Tuấn giữ bí mật này"', {})
        self.assertEqual(events[0]["witnesses"], ["user"])
        self.assertIn("tuan", events[0]["observers"])

    def test_ambiguous_name_cannot_identify_private_recipient(self):
        self.pack["characters"]["khanh"]["meta"]["aliases"] = ["Vy"]
        events = build_events(self.pack, self.before, self.before, 'Tôi nói nhỏ với Vy: "bí mật"', {})
        self.assertEqual(events[0]["witnesses"], ["user"])

    def test_movement_mentioned_in_quote_is_not_an_action(self):
        text = 'Tôi nói với Vy: "Tôi đi đến sân trường", rồi chào mọi người.'
        events = build_events(self.pack, self.before, self.before, text, {})
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["kind"], "speech")

    def test_quoted_action_words_do_not_change_spoken_event(self):
        before = copy.deepcopy(self.before)
        before["entities"]["user"]["location_id"] = "yard"
        after = copy.deepcopy(self.before)
        text = 'Tôi đi đến trạm xe buýt trước cổng. Tôi hỏi Vy: "Vy ơi, lúc nãy tui thì thầm mã gì vậy? Nhắc lại cho tui với."'
        events = build_events(self.pack, before, after, text, {"user_move_to": "bus", "move_status": "arrived"})
        self.assertEqual([event["kind"] for event in events], ["move", "speech"])
        self.assertEqual(events[1]["location_id"], "bus")
        self.assertEqual(events[1]["target_id"], "vy")
        self.assertEqual(events[1]["witnesses"], ["user", "vy", "tuan"])
        self.assertIn("thì thầm", events[1]["text"])
        for quote in ('"Tôi nghĩ thầm bí mật"', '“Tôi nói nhỏ bí mật”', '‘Tôi tự nhủ bí mật’'):
            with self.subTest(quote=quote):
                event = build_events(self.pack, after, after, f"Tôi hỏi Vy: {quote}", {})[0]
                self.assertEqual(event["kind"], "speech")
                self.assertEqual(event["witnesses"], ["user", "vy", "tuan"])

    def test_quoted_speech_after_move_reaches_destination(self):
        text = 'Tôi đi đến sân trường và hỏi Khánh: "Lúc nãy Vy có nói cho chị biết mã đó chưa? Nếu chưa thì thôi nha."'
        events = build_events(self.pack, self.before, self.after, text, self.decision)
        self.assertEqual([event["kind"] for event in events], ["move", "speech"])
        self.assertEqual(events[1]["location_id"], "yard")
        self.assertEqual(events[1]["target_id"], "khanh")
        self.assertEqual(events[1]["witnesses"], ["user", "khanh"])
        self.assertIn('Nếu chưa thì thôi nha.', events[1]["text"])

    def test_resolved_channel_controls_recipients_after_switch(self):
        after = copy.deepcopy(self.before)
        after["active_channel"] = {"channel_type": "dm_text", "participants": ["user", "khanh"]}
        events = build_events(self.pack, self.before, after, "Tin riêng", {})
        self.assertEqual(events[0]["kind"], "message")
        self.assertEqual(events[0]["witnesses"], ["user", "khanh"])
        before = copy.deepcopy(after)
        after["active_channel"] = copy.deepcopy(self.before["active_channel"])
        events = build_events(self.pack, before, after, "Lời nói trực tiếp", {})
        self.assertEqual(events[0]["kind"], "speech")
        self.assertEqual(events[0]["witnesses"], ["user", "vy", "tuan"])

    def test_whisper_words_in_dm_use_channel_participants_not_bystanders(self):
        state = copy.deepcopy(self.before)
        state["active_channel"] = {"channel_type": "dm_text", "participants": ["user", "khanh"]}
        for text in ('Tôi nói nhỏ với Vy: "bí mật"', 'Tôi nói nhỏ với Khánh: "bí mật"'):
            with self.subTest(text=text):
                event = build_events(self.pack, state, state, text, {})[0]
                self.assertEqual(event["kind"], "message")
                self.assertEqual(event["witnesses"], ["user", "khanh"])
                self.assertEqual(event["observers"], [])
                self.assertNotEqual(event.get("target_id"), "vy")
                history = [{"speaker": "user", "events": [event]}]
                self.assertEqual(visible_history(history, ["vy"]), [])
                self.assertEqual(visible_history(history, ["tuan"]), [])
                self.assertEqual(visible_history(history, ["khanh"])[0]["content"], text)
        thought = build_events(self.pack, state, state, 'Tôi nghĩ thầm và nói nhỏ: "bí mật"', {})[0]
        self.assertEqual(thought["kind"], "thought")
        self.assertEqual(thought["witnesses"], ["user"])

    def test_private_speech_after_comma_is_never_in_move(self):
        events = build_events(self.pack, self.before, self.after,
                              'Tôi đi đến sân trường, tôi thì thầm với Khánh: "HOA-17"', self.decision)
        self.assertEqual([event["kind"] for event in events], ["move", "whisper"])
        self.assertNotIn("HOA-17", events[0]["text"])
        self.assertEqual(events[1]["witnesses"], ["user", "khanh"])
        self.assertNotIn("HOA-17", str(visible_history([{"speaker": "user", "events": events}], ["vy"])))

    def test_appointment_after_move_is_known_only_at_destination(self):
        events = build_events(self.pack, self.before, self.after,
                              "Tôi đi đến sân trường và hẹn Khánh ngày mai.", self.decision)
        self.assertEqual([event["kind"] for event in events], ["move", "speech"])
        self.assertEqual(events[1]["text"], "hẹn Khánh ngày mai.")
        self.assertEqual(events[1]["witnesses"], ["user", "khanh"])
        history = [{"speaker": "user", "turn_id": 1, "events": events}]
        self.assertNotIn("hẹn", str(visible_history(history, ["vy"])))
        from iso_engine.agenda import project
        self.assertEqual(len(project(history, ["khanh"], self.after["clock"])), 1)
        self.assertEqual(project(history, ["vy"], self.after["clock"]), [])

    def test_meeting_point_is_not_split_into_appointment(self):
        for place in ("điểm hẹn", "chỗ hẹn"):
            with self.subTest(place=place):
                text = f"Tôi đi đến {place}."
                events = build_events(self.pack, self.before, self.after, text, self.decision)
                self.assertEqual([event["kind"] for event in events], ["move"])

    def test_projection_keeps_safe_routing_metadata(self):
        original = [{"speaker": "user", "turn_id": "turn-1", "channel_type": "dm_text",
                     "content": "xin chào", "witnesses": ["user", "vy"], "secret": "ẩn"}]
        self.assertEqual(visible_history(original, ["vy"]), [{
            "speaker": "user", "content": "xin chào", "turn_id": "turn-1",
            "channel_type": "dm_text", "witnesses": ["user", "vy"],
        }])

    def test_projection_preserves_integer_turn_id_but_drops_boolean(self):
        message = {"speaker": "user", "content": "xin chào", "witnesses": ["user", "vy"]}
        projected = visible_history([{**message, "turn_id": 17}], ["vy"])
        self.assertEqual(projected[0]["turn_id"], 17)
        for value in (True, False):
            with self.subTest(value=value):
                projected = visible_history([{**message, "turn_id": value}], ["vy"])
                self.assertNotIn("turn_id", projected[0])

    def test_legacy_witnesses_can_be_disabled_without_changing_default(self):
        legacy = [{"speaker": "user", "content": "tin cũ", "witnesses": ["user", "vy"]}]
        self.assertTrue(visible_history(legacy, ["vy"]))
        self.assertEqual(visible_history(legacy, ["vy"], trust_legacy_witnesses=False), [])
        self.assertEqual(visible_history(legacy, ["user"], trust_legacy_witnesses=False),
                         [{"speaker": "user", "content": "tin cũ"}])

    def test_simulation_hides_legacy_thoughts_from_other_viewers(self):
        for event in (
            {"kind": "speech", "text": 'Vy nghĩ thầm “Mã là HOA-17”',
             "actor_id": "vy", "witnesses": ["vy", "tuan"]},
            {"kind": "thought", "text": "Mã là HOA-17", "actor_id": "vy",
             "witnesses": ["vy", "tuan"]},
        ):
            history = [{"speaker": "vy", "turn_id": 1, "events": [event]}]
            with self.subTest(event=event):
                self.assertTrue(visible_history(history, ["tuan"]))
                self.assertEqual(visible_history(history, ["tuan"], trust_legacy_witnesses=False), [])
                self.assertEqual(visible_history(history, ["vy", "tuan"], trust_legacy_witnesses=False), [])
                self.assertIn("HOA-17", str(visible_history(history, ["vy"], trust_legacy_witnesses=False)))
        quoted = [{"speaker": "vy", "events": [{"kind": "speech", "actor_id": "vy",
                   "text": 'Vy nói “Tôi nghĩ thầm về hoa”', "witnesses": ["vy", "tuan"]}]}]
        self.assertIn("hoa", str(visible_history(quoted, ["tuan"], trust_legacy_witnesses=False)))

    def test_public_legacy_thought_is_never_public_in_simulation(self):
        history = [{"speaker": "vy", "content": "Vy nghĩ thầm bí mật", "visibility": "public"}]
        self.assertEqual(visible_history(history, [], trust_legacy_witnesses=False), [])
        self.assertEqual(visible_history(history, ["tuan"], trust_legacy_witnesses=False), [])
        self.assertTrue(visible_history(history, ["vy"], trust_legacy_witnesses=False))

    def test_projection_intersection_and_no_extra_fields(self):
        events = build_events(self.pack, self.before, self.after,
            'Tôi ghé tai Vy nói nhỏ “Mã là HOA-17”, rồi đi đến sân trường và chào Khánh.', self.decision)
        history = [{"speaker": "user", "content": "HOA-17", "events": events, "summary": "HOA-17"},
                   {"speaker": "vy", "content": "của Vy", "private": "bí mật"},
                   {"speaker": "user", "content": "old secret"}]
        khanh = visible_history(history, ["khanh"])
        self.assertEqual(khanh, [{"speaker": "user", "content": "chào Khánh."}])
        self.assertNotIn("HOA-17", str(khanh))
        self.assertEqual(visible_history(history, ["vy", "khanh"]), [])
        self.assertEqual(visible_history(history, ["vy"])[1], {"speaker": "vy", "content": "của Vy"})
        self.assertEqual(visible_history(history, []), [])
        self.assertEqual(visible_history([{"speaker": "user", "content": "tin công khai", "visibility": "public"}], []),
                         [{"speaker": "user", "content": "tin công khai"}])
        self.assertEqual(visible_history([{"speaker": "user", "content": "ẩn", "events": []}], ["vy"]), [])

    def test_observers_see_only_a_generic_gesture(self):
        events = build_events(self.pack, self.before, self.before,
                              'Tôi ghé tai Vy nói nhỏ “Mã là HOA-17”.', {})
        history = [{"speaker": "user", "turn_id": 1, "events": events}]
        self.assertIn("HOA-17", str(visible_history(history, ["vy"])))
        for viewers in (["tuan"], ["vy", "tuan"]):
            with self.subTest(viewers=viewers):
                projected = visible_history(history, viewers)
                self.assertEqual(projected[0]["content"], "Có người ghé lại nói nhỏ, không nghe rõ nội dung.")
                self.assertNotIn("HOA-17", str(projected))
                self.assertNotIn("Vy", str(projected))
        self.assertEqual(visible_history(history, ["khanh"]), [])
        self.assertEqual(visible_history(history, ["tuan", "khanh"]), [])
        events[0]["observers"] = ["tuan", None]
        self.assertEqual(visible_history(history, ["tuan"]), [])


if __name__ == "__main__":
    unittest.main()
