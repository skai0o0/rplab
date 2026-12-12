import copy
import unittest

from sim_v3 import (
    RESPONDER_ROLE_POOL,
    RESPONDER_TRIGGER_POOL,
    build_micro_context_pack,
    commit_v3_npc_reply,
    ensure_v3_state,
    project_history,
    route_v3_turn,
)
from sim_v3.tests.test_continuity_and_k25 import make_k25_pack


def _k25_all_present():
    pack = make_k25_pack()
    state = ensure_v3_state(pack, {"simulation_enabled": True})
    state["entities"]["nguyen_minh_hien"]["location_id"] = "phong_302"
    state["entities"]["nguyen_minh_hien"]["presence_mode"] = "present"
    state["active_channel"]["participants"] = [
        "user", "duong_ngoc_anh", "kim_ngan", "nguyen_minh_hien", "nguyen_thanh_binh",
    ]
    return pack, state


class ResponderPoolsAndHandoffTests(unittest.TestCase):
    def test_pools_contain_canonical_roles_and_triggers(self):
        self.assertIn("direct_addressee", RESPONDER_ROLE_POOL)
        self.assertIn("scene_co_actor", RESPONDER_ROLE_POOL)
        self.assertIn("intended_audience", RESPONDER_ROLE_POOL)
        self.assertFalse(RESPONDER_ROLE_POOL["intended_audience"]["beat1_allowed"])
        self.assertTrue(RESPONDER_ROLE_POOL["intended_audience"]["requires_public_exposure"])
        self.assertIn("observed_dyad_interaction", RESPONDER_TRIGGER_POOL)
        self.assertIn("private_directive_to_public_act", RESPONDER_TRIGGER_POOL)

    def test_case1_observed_dyad_calls_both_hien_and_ngan_sequentially_without_bystander_hijack(self):
        pack, state = _k25_all_present()
        history = []
        u1 = "Tôi nhìn sang Hiển đang đưa nước cho Ngân."
        history.append({"turn_id": 1, "speaker": "user", "content": u1})

        # Stage 2 Decision favors Hien first, while Anh & Binh are mere bystanders in room
        def mock_direct(s2_pack, s2_state, s2_hist):
            return {
                "speaker": "nguyen_minh_hien",
                "speaker_probs": {
                    "Nguyễn Minh Hiển [nguyen_minh_hien]": 0.65,
                    "Kim Ngân [kim_ngan]": 0.55,
                    "Dương Ngọc Ánh [duong_ngoc_anh]": 0.10,
                    "Nguyễn Thanh Bình [nguyen_thanh_binh]": 0.05,
                },
                "cost": 0.0001,
            }

        d1, state, _ = route_v3_turn(
            "k", "d", "e", pack, state, history,
            new_user_turn=True, options={"chain_max": 2, "use_logic_llm": False}, direct_fn=mock_direct,
        )
        self.assertEqual(d1["v3_meta"]["responder_trigger"], "observed_dyad_interaction")
        roles_map = {r["id"]: r["role"] for r in d1["v3_meta"]["participant_roles"]}
        self.assertEqual(roles_map["nguyen_minh_hien"], "scene_co_actor")
        self.assertEqual(roles_map["kim_ngan"], "scene_co_actor")
        self.assertEqual(d1["speaker"], "nguyen_minh_hien")
        self.assertEqual(d1["v3_meta"]["queued_responders"], ["kim_ngan"])

        # Beat 1 reply from Hien -> handoff MUST queue Ngan next!
        t2, state = commit_v3_npc_reply(
            pack, state, history, d1,
            '*Hiển đặt chai nước trước mặt Ngân rồi gật đầu với Nem.* "Lấy uống đi Ngân."',
            chain_max=2,
        )
        history.append(t2)
        self.assertEqual(t2["handoff"]["next_speaker"], "kim_ngan")
        self.assertTrue(t2["handoff"]["next_requested"])

        # Beat 2 (npc_chain) -> Ngan replies, then stops (Anh & Binh do NOT hijack!)
        d2, state, _ = route_v3_turn(
            "k", "d", "e", pack, state, history,
            source="npc_chain", force="kim_ngan", new_user_turn=False, options={"chain_max": 2},
        )
        self.assertEqual(d2["speaker"], "kim_ngan")
        t3, state = commit_v3_npc_reply(
            pack, state, history, d2,
            '*Ngân nhận lấy chai nước khẽ gật đầu.* "Cảm ơn Hiển."',
            chain_max=2,
        )
        self.assertIsNone(t3["handoff"]["next_speaker"])

    def test_case2a_private_dm_to_ngan_public_act_for_hien_triggers_beat2_zero_dm_leak(self):
        pack, state = _k25_all_present()
        history = []
        u1 = '*Tôi nhắn Ngân làm trò để cho Hiển coi:* "Ngân ơi làm mặt hề trêu ông Hiển cái coi!"'
        history.append({"turn_id": 1, "speaker": "user", "content": u1})

        # Even if Stage 2 Decision doesn't run or prefers Hien, Beat 1 MUST pick Ngan and block Hien!
        d1, state, _ = route_v3_turn(
            "k", "d", "e", pack, state, history,
            new_user_turn=True, options={"chain_max": 2, "use_logic_llm": False},
        )
        self.assertEqual(d1["v3_meta"]["active_frame"]["state_id"], "remote_dm")
        self.assertEqual(d1["v3_meta"]["responder_trigger"], "private_directive_to_public_act")
        self.assertEqual(d1["speaker"], "kim_ngan")
        self.assertEqual(history[-1]["witnesses"], ["user", "kim_ngan"])
        self.assertEqual(d1["v3_meta"]["deferred_audience"], ["nguyen_minh_hien"])
        self.assertEqual(d1["v3_meta"]["queued_responders"], [])

        # Ngan obeys and performs a public act visible in the room to Hien!
        t2, state = commit_v3_npc_reply(
            pack, state, history, d1,
            '*Ngân liếc màn hình rồi đứng dậy vẫy tay làm mặt hề về phía Hiển.* "Ê Hiển, nhìn này!"',
            chain_max=2,
        )
        history.append(t2)
        self.assertEqual(t2["delivery_state"], "public_room")
        self.assertIn("nguyen_minh_hien", t2["witnesses"])
        self.assertEqual(t2["handoff"]["next_speaker"], "nguyen_minh_hien")
        self.assertIn("exposed_reactor", t2["handoff"]["next_why"])

        # Beat 2 (Hien): MUST see Ngan's public act and NEVER see User's private DM text!
        d2, state, _ = route_v3_turn(
            "k", "d", "e", pack, state, history,
            source="npc_chain", force="nguyen_minh_hien", new_user_turn=False, options={"chain_max": 2},
        )
        self.assertEqual(d2["speaker"], "nguyen_minh_hien")
        hien_hist = "\n".join(m["content"] for m in project_history(history, ["nguyen_minh_hien"], perspective="witness"))
        self.assertIn("làm mặt hề", hien_hist)
        self.assertNotIn("Tôi nhắn Ngân", hien_hist)
        micro_hien = build_micro_context_pack(pack, state, history, d2)
        self.assertNotIn("Tôi nhắn Ngân", micro_hien)

    def test_case2b_private_dm_refusal_keeps_hien_blind_and_stops_chain(self):
        pack, state = _k25_all_present()
        history = []
        u1 = '*Tôi nhắn Ngân làm trò để cho Hiển coi:* "Làm mặt hề cho Hiển coi đi Ngân."'
        history.append({"turn_id": 1, "speaker": "user", "content": u1})

        d1, state, _ = route_v3_turn(
            "k", "d", "e", pack, state, history,
            new_user_turn=True, options={"chain_max": 2, "use_logic_llm": False},
        )
        self.assertEqual(d1["speaker"], "kim_ngan")

        # Ngan texts back privately refusing -> NO public exposure -> Hien MUST NOT be called!
        t2, state = commit_v3_npc_reply(
            pack, state, history, d1,
            '*Ngân khẽ nhíu mày, cúi xuống bấm máy nhắn lại cho Nem.* "Thôi ngại lắm, mình không làm đâu."',
            chain_max=2,
        )
        self.assertEqual(t2["delivery_state"], "remote_dm")
        self.assertEqual(t2["witnesses"], ["kim_ngan", "user"])
        self.assertIsNone(t2["handoff"]["next_speaker"])
        self.assertEqual(t2["handoff"]["stop_reason"], "no_public_exposure")

    def test_chain_max_zero_and_npc_passes_ball(self):
        pack, state = _k25_all_present()
        # 1. chain_max=0 suppresses Beat 2 even in observed dyad
        h_zero = [{"turn_id": 1, "speaker": "user", "content": "Tôi nhìn sang Hiển đang đưa nước cho Ngân."}]
        d_zero, st_zero, _ = route_v3_turn(
            "k", "d", "e", pack, copy.deepcopy(state), h_zero,
            new_user_turn=True, options={"chain_max": 0, "use_logic_llm": False},
        )
        t_zero, _ = commit_v3_npc_reply(pack, st_zero, h_zero, d_zero, "Hiển đưa chai nước.", chain_max=0)
        self.assertIsNone(t_zero["handoff"]["next_speaker"])

        # 2. NPC #1 publicly passes the ball to another witness NPC
        h_pass = [{"turn_id": 1, "speaker": "user", "content": '"Ánh ơi, phần tổng kết sao rồi?"'}]
        d_pass, st_pass, _ = route_v3_turn(
            "k", "d", "e", pack, copy.deepcopy(state), h_pass,
            new_user_turn=True, options={"chain_max": 2, "use_logic_llm": False},
        )
        self.assertEqual(d_pass["speaker"], "duong_ngoc_anh")
        t_pass, _ = commit_v3_npc_reply(
            pack, st_pass, h_pass, d_pass,
            '*Ánh quay sang gõ bàn.* "Ngân ơi, mở file tổng kết cho Nem coi đi."',
            chain_max=2,
        )
        self.assertEqual(t_pass["handoff"]["next_speaker"], "kim_ngan")
        self.assertIn("npc_passes_ball", t_pass["handoff"]["next_why"])


if __name__ == "__main__":
    unittest.main()
