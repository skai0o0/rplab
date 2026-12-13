import copy
import json
import unittest
from unittest.mock import patch
from tests.webui import test_routing as fixtures

FakeDecision = fixtures.FakeDecision
from rplab.pipeline import legacy_v2

group = fixtures.group


class LocationTests(unittest.TestCase):
    def setUp(self):
        fixture = fixtures.RoutingTests()
        fixture.setUp()
        self.pack = fixture.pack
        self.state = fixture.state
        self.origin = self.state["entities"]["user"]["location_id"]

    def turn(self, text, answers=None, channel="in_person"):
        history = [{"speaker": "user", "content": text}]
        dec = group.direct("", "", self.pack, copy.deepcopy(self.state), history,
                           channel_override=channel, decision_provider=FakeDecision(answers))
        state, _ = group.apply_pre_render_updates("", "", self.pack, copy.deepcopy(self.state), history, dec)
        context = group.compile_context_4zones(self.pack, state, history, dec)
        return dec, state, json.dumps(context, ensure_ascii=False)

    def test_move_even_when_decision_says_stay(self):
        dec, state, context = self.turn("*Tôi đi từ phòng 304 đến căn tin*", {"user_move_to": {"choice": "stay", "confidence": 1}})
        self.assertEqual(dec["user_move_to"], "can_tin")
        self.assertEqual(state["entities"]["user"]["location_id"], "can_tin")
        self.assertIn("Căn tin khu B", context)

    def test_move_to_known_location_outside_candidate_limit(self):
        for i in range(12):
            self.state["locations"][f"far_{i}"] = {"name": f"Phòng họp số {i}", "parent": None}
        dec, state, context = self.turn("*Tôi bước vào phòng họp số 11*")
        self.assertEqual(dec["user_move_to"], "far_11")
        self.assertEqual(state["entities"]["user"]["location_id"], "far_11")
        self.assertIn("Phòng họp số 11", context)

    def test_new_place_uses_destination_not_origin(self):
        dec, state, context = self.turn("*Tôi đi từ phòng 304 đến quán trà hoa*")
        target = state["entities"]["user"]["location_id"]
        self.assertNotEqual(target, self.origin)
        self.assertEqual(state["locations"][target]["name"].lower(), "quán trà hoa")
        self.assertIn("quán trà hoa", context.lower())

    def test_extractor_cannot_choose_unrelated_origin(self):
        text = "*Tôi đi từ phòng 304 đến quán trà hoa*"
        history = [{"speaker": "user", "content": text}]
        dec = group.direct("", "", self.pack, copy.deepcopy(self.state), history, decision_provider=FakeDecision())
        with patch.object(legacy_v2, "extract_json", return_value=({"name": "Phòng 304", "id": "phong_304"}, 0)):
            state, _ = group.apply_pre_render_updates("fake", "", self.pack, copy.deepcopy(self.state), history, dec)
        target = state["entities"]["user"]["location_id"]
        self.assertEqual(state["locations"][target]["name"].lower(), "quán trà hoa")

    def test_speech_plans_npc_action_and_mention_do_not_move(self):
        false_decision = {"user_move_to": {"choice": "can_tin", "confidence": 1}, "move_status": {"choice": "arrived", "confidence": 1}}
        for text, channel in [("Mình nghe căn tin ngon lắm", "in_person"),
                              ("\"Tôi đi tới căn tin nhé\"", "in_person"),
                              ("*Tôi định đi tới căn tin*", "in_person"),
                              ("*Tôi có nên đi tới căn tin?*", "in_person"),
                              ("*Tôi đến căn tin ngày mai*", "in_person"),
                              ("*Tuấn đi tới căn tin*", "in_person"),
                              ("Tôi đi tới căn tin", "dm_text")]:
            with self.subTest(text=text):
                dec, state, _ = self.turn(text, false_decision, channel)
                self.assertEqual(dec["user_move_to"], "stay")
                self.assertEqual(state["entities"]["user"]["location_id"], self.origin)

    def test_looking_pointing_and_multiple_destinations_do_not_move(self):
        answers = {"user_move_to": {"choice": "can_tin", "confidence": 1}, "move_status": {"choice": "arrived", "confidence": 1}}
        for text in ("*Tôi liếc sang quầy bếp*", "*Tôi liếc nhẹ sang căn tin*", "*Tôi quay mặt về căn tin*",
                     "*Tôi chỉ tay vào căn tin*", "*Tôi không bước vào căn tin*",
                     "*Tôi thấy Tuấn đi tới căn tin*", "Qua căn tin nhé",
                     "*Tôi bước vào căn tin. Tôi bước vào phòng 304.*"):
            with self.subTest(text=text):
                dec, state, _ = self.turn(text, answers)
                self.assertEqual(dec["user_move_to"], "stay")
                self.assertEqual(state["entities"]["user"]["location_id"], self.origin)

    def test_known_destination_fallback_needs_actual_arrival_and_strong_decision(self):
        answers = {"user_move_to": {"choice": "can_tin", "confidence": 0.90}, "move_status": {"choice": "arrived", "confidence": 0.91}}
        dec, state, _ = self.turn("*Tôi đặt chân ngay mép căn tin khu B.*", answers)
        self.assertEqual(state["entities"]["user"]["location_id"], "can_tin")
        for key in ("user_move_to", "move_status"):
            weak = {**answers, key: {**answers[key], "confidence": 0.40}}
            dec, _, _ = self.turn("*Tôi đặt chân ngay mép căn tin khu B.*", weak)
            self.assertEqual(dec["user_move_to"], "stay")

    def test_remote_narrated_user_action_moves(self):
        dec, state, _ = self.turn("*Tôi bước vào căn tin*", channel="dm_text")
        self.assertEqual(state["entities"]["user"]["location_id"], "can_tin")

    def test_explicit_location_statement_and_scene_label(self):
        for text in ("*Mình đang ở căn tin*", "[Địa điểm: căn tin]"):
            with self.subTest(text=text):
                dec, state, context = self.turn(text)
                self.assertEqual(state["entities"]["user"]["location_id"], "can_tin")
                self.assertIn("Căn tin khu B", context)

    def test_model_can_resolve_unrecognized_named_destination(self):
        self.state["locations"]["thap_trang"] = {"name": "Tháp Trắng", "parent": None}
        answers = {"user_move_to": {"choice": "thap_trang", "confidence": 1}, "move_status": {"choice": "arrived", "confidence": 1}}
        dec, state, _ = self.turn("*Tôi đi tới chỗ tháp trắng phía trước*", answers)
        self.assertEqual(state["entities"]["user"]["location_id"], "thap_trang")

if __name__ == "__main__":
    unittest.main()
