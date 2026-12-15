"""The story stays where the player is.

Session simv3_1c2d311b57, turns 55-57: the player told Thảo on the phone "Tới nhanh nhé!", hung up and
slapped Nhi beside him. Thảo (at the shop) answered anyway, turned to Vy, and the chain and every
"continue" after that stayed at the shop.
"""

import unittest

from rplab.domains import presence
from rplab.pipeline import stage2_responder, v3_pipeline
from tests.v3.test_continuity_and_k25 import make_k25_pack

ANH, HIEN, NGAN = "duong_ngoc_anh", "nguyen_minh_hien", "kim_ngan"  # Ánh, Ngân at phong_302; Hiền at can_tin


def _state():
    return presence.ensure_v3_state(make_k25_pack(), {"simulation_enabled": True})


HANG_UP_EVENTS = [
    {"actor_id": "user", "delivery_state": "voice_call", "text": '"Tới nhanh nhé!"', "location_id": "phong_302",
     "witnesses": ["user", HIEN], "observers": [ANH], "target_ids": [HIEN]},
    {"actor_id": "user", "delivery_state": "public_room", "text": "*Tôi cúp máy, vỗ vai Ánh.*", "location_id": "phong_302",
     "witnesses": ["user", ANH], "observers": [], "target_ids": [ANH]},
]
ROOM_FRAME = {"state_id": "public_room", "participants": ["user", ANH], "location_id": "phong_302", "channel_type": "in_person"}


class HangUpTest(unittest.TestCase):
    def test_the_caller_hung_up_on_cannot_answer(self):
        pack, st = make_k25_pack(), _state()
        stage1 = {"events": HANG_UP_EVENTS, "active_frame": ROOM_FRAME, "responder_trigger": "direct_address_single",
                  "participant_roles": [
                      {"id": ANH, "role": "action_target", "priority": 1, "reason": ""},
                      {"id": HIEN, "role": "direct_addressee", "priority": 2, "reason": ""}]}
        res = stage2_responder.select_responders(pack, st, [], stage1)
        self.assertEqual(res["speaker"], ANH)
        self.assertNotIn(HIEN, res["eligible"])
        self.assertNotIn(HIEN, [q["id"] for q in res["queue"]])

    def test_a_call_still_open_is_answered(self):
        pack, st = make_k25_pack(), _state()
        events = [HANG_UP_EVENTS[1], {**HANG_UP_EVENTS[0], "text": '"Alo Hiền, tới nhanh nhé!"'}]
        frame = {"state_id": "voice_call", "participants": ["user", HIEN], "location_id": "phong_302", "channel_type": "dm_text"}
        res = stage2_responder.select_responders(pack, st, [], {"events": events, "active_frame": frame})
        self.assertIn(HIEN, res["eligible"])
        self.assertIn(ANH, res["eligible"])


class RemoteReplyDoesNotMoveTheCamera(unittest.TestCase):
    REMOTE_REPLY = {"actor_id": HIEN, "delivery_state": "public_room", "location_id": "can_tin",
                    "text": "*Hiền cất điện thoại, quay sang Ngân.* \"Ngân ơi, về thôi.\"", "witnesses": [HIEN, NGAN]}

    def test_no_pass_ball_to_someone_beside_a_remote_speaker(self):
        pack, st = make_k25_pack(), _state()
        st["entities"][NGAN]["location_id"] = "can_tin"
        st["v3_turn_queue"] = {"pending_responders": [], "deferred_audience": [], "trigger_id": "direct_address_single",
                               "scene_location_id": "phong_302"}
        history = [{"speaker": "user", "content": "x"}, {"speaker": HIEN, "events": [self.REMOTE_REPLY]}]
        res = stage2_responder.evaluate_post_reply_handoff(pack, st, history, {"speaker": HIEN}, [self.REMOTE_REPLY])
        self.assertIsNone(res["next_speaker"])
        # Where the camera is, passing the ball still works.
        st["v3_turn_queue"]["scene_location_id"] = "can_tin"
        res = stage2_responder.evaluate_post_reply_handoff(pack, st, history, {"speaker": HIEN}, [self.REMOTE_REPLY])
        self.assertEqual(res["next_speaker"], NGAN)

    def test_continue_after_a_remote_reply_comes_back_to_the_player(self):
        pack, st = make_k25_pack(), _state()
        st["entities"][NGAN]["location_id"] = "can_tin"
        st["v3_turn_queue"] = {"pending_responders": [], "deferred_audience": [], "trigger_id": "direct_address_single",
                               "scene_location_id": "phong_302"}
        history = [{"turn_id": 1, "speaker": "user", "content": "*Tôi vỗ vai Ánh.*", "events": [HANG_UP_EVENTS[1]]},
                   {"turn_id": 2, "speaker": HIEN, "content": "Ngân ơi, về thôi.", "events": [self.REMOTE_REPLY]}]
        decision, _, _ = v3_pipeline.route_v3_turn("", "", "", pack, st, history, source="user",
                                                    options={"chain_max": 0}, direct_fn=lambda p, s, h: {})
        self.assertNotIn(NGAN, decision["v3_meta"]["stage2_viewers"])
        self.assertNotIn(HIEN, decision["v3_meta"]["stage2_viewers"])
        self.assertEqual(st["entities"][decision["speaker"]]["location_id"], "phong_302")


if __name__ == "__main__":
    unittest.main()
