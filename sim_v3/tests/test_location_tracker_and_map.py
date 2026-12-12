import copy
import unittest

from sim_v3 import (
    SPATIAL_TRANSITION_POOL,
    build_character_location_questions,
    commit_v3_npc_reply,
    ensure_v3_state,
    occupied_locations_summary,
    route_v3_turn,
    run_decision_location_check,
)
from sim_v3.tests.test_continuity_and_k25 import make_k25_pack


def _k25_multi_location_pack():
    pack = make_k25_pack()
    pack["locations"] = {
        "khu_b": {"name": "Thư Viện Khu B", "parent": None, "tags": ["campus"], "travel_min": 0},
        "phong_302": {
            "name": "Phòng Học Nhóm 302",
            "parent": "khu_b",
            "tags": ["indoor", "private_possible"],
            "travel_min": 2,
            "adjacent": [{"to": "hanh_lang_3", "travel_min": 1}],
        },
        "hanh_lang_3": {"name": "Hành Lang Tầng 3", "parent": "khu_b", "tags": ["public"], "travel_min": 1},
        "can_tin": {"name": "Căn Tin Khu B", "parent": "khu_b", "tags": ["indoor", "public"], "travel_min": 4},
        "sanh_tang_1": {"name": "Sảnh Tầng 1", "parent": "khu_b", "tags": ["public"], "travel_min": 3},
    }
    return pack


class LocationTrackerAndOccupiedMapTests(unittest.TestCase):
    def test_occupied_locations_summary_hides_empty_places_and_pins_user_location_first(self):
        pack = _k25_multi_location_pack()
        state = ensure_v3_state(pack, {"simulation_enabled": True})
        # Start: user + anh + ngan + binh at phong_302; hien at can_tin; hanh_lang_3 & sanh_tang_1 empty
        occ = occupied_locations_summary(pack, state)
        self.assertEqual([b["location_id"] for b in occ], ["phong_302", "can_tin"])
        self.assertTrue(occ[0]["is_user_here"])
        self.assertFalse(occ[1]["is_user_here"])
        self.assertEqual({x["id"] for x in occ[0]["occupants"]}, {"user", "duong_ngoc_anh", "kim_ngan", "nguyen_thanh_binh"})
        self.assertEqual([x["id"] for x in occ[1]["occupants"]], ["nguyen_minh_hien"])

    def test_location_question_pool_and_decision_evaluator(self):
        self.assertEqual(len(SPATIAL_TRANSITION_POOL), 7)
        pack = _k25_multi_location_pack()
        state = ensure_v3_state(pack, {"simulation_enabled": True})
        q = build_character_location_questions(pack, state, ["user", "kim_ngan"])
        self.assertIn("loc_transition__user", q)
        self.assertIn("loc_destination__kim_ngan", q)
        self.assertIn("arrive_new_place", q["loc_transition__kim_ngan"]["criteria"])

        def mock_dec(payload, questions):
            return {
                "answers": {
                    "loc_transition__kim_ngan": {"choice": "arrive_known", "confidence": 0.88},
                    "loc_destination__kim_ngan": {"choice": "can_tin", "confidence": 0.85},
                },
                "cost": 0.00004,
            }

        moves, cost = run_decision_location_check(mock_dec, pack, state, "Ngân đi xuống căn tin.", ["kim_ngan"])
        self.assertEqual(len(moves), 1)
        self.assertEqual(moves[0]["actor_id"], "kim_ngan")
        self.assertEqual(moves[0]["to_location_id"], "can_tin")
        self.assertAlmostEqual(cost, 0.00004, places=7)

    def test_chat_tracks_npc_arrival_spoken_plan_guard_post_reply_departure_and_companion_new_place(self):
        pack = _k25_multi_location_pack()
        state = ensure_v3_state(pack, {"simulation_enabled": True})
        history = []

        # 1. Absent NPC (Hien at can_tin) walks into phong_302 in narration -> moves ONLY Hien, can_tin disappears!
        u1 = '*Hiển xách túi nước đẩy cửa bước vào Phòng Học Nhóm 302.* "Ê Hiển, mua nước xong rồi hả?"'
        history.append({"turn_id": 1, "speaker": "user", "content": u1})
        d1, state, _ = route_v3_turn(
            "k", "d", "e", pack, state, history,
            new_user_turn=True, options={"use_logic_llm": False},
        )
        self.assertEqual(state["entities"]["user"]["location_id"], "phong_302")
        self.assertEqual(state["entities"]["nguyen_minh_hien"]["location_id"], "phong_302")
        self.assertEqual(d1["speaker"], "nguyen_minh_hien")
        occ1 = occupied_locations_summary(pack, state)
        self.assertEqual([b["location_id"] for b in occ1], ["phong_302"])
        t2, state = commit_v3_npc_reply(pack, state, history, d1, '"Ừ mới mua dưới căn tin lên nè."')
        history.append(t2)

        # 2. Spoken invitation/question MUST NOT falsely move anyone!
        u3 = '"Xong rồi nhỉ, về thôi mọi người! Ánh có ghé trọ tao không hay cút?"'
        history.append({"turn_id": 3, "speaker": "user", "content": u3})
        d3, state, _ = route_v3_turn(
            "k", "d", "e", pack, state, history,
            new_user_turn=True, options={"use_logic_llm": False},
        )
        self.assertEqual(d3["v3_meta"]["entity_moves"], [])
        self.assertEqual([b["location_id"] for b in occupied_locations_summary(pack, state)], ["phong_302"])
        t4, state = commit_v3_npc_reply(pack, state, history, d3, '"Ghé chứ, ai thèm cút!"')
        history.append(t4)

        # 3. Post-reply NPC departure: Ngan walks out to a new place ("ký túc xá nữ") in her own reply!
        u5 = '"Tạm biệt Ngân nhé!"'
        history.append({"turn_id": 5, "speaker": "user", "content": u5})
        d5, state, _ = route_v3_turn(
            "k", "d", "e", pack, state, history,
            new_user_turn=True, options={"use_logic_llm": False},
        )
        self.assertEqual(d5["speaker"], "kim_ngan")
        t6, state = commit_v3_npc_reply(
            pack, state, history, d5,
            '*Ngân đeo balo lên vai, mở cửa bước ra ngoài rồi đi bộ về ký túc xá nữ.* "Chào mọi người, mình về trước đây."',
        )
        history.append(t6)
        ngan_loc = state["entities"]["kim_ngan"]["location_id"]
        self.assertNotEqual(ngan_loc, "phong_302")
        self.assertIn("ky_tuc_xa", ngan_loc)
        occ2 = occupied_locations_summary(pack, state)
        self.assertEqual([b["location_id"] for b in occ2], ["phong_302", ngan_loc])
        self.assertNotIn("kim_ngan", {x["id"] for x in occ2[0]["occupants"]})
        self.assertEqual([x["id"] for x in occ2[1]["occupants"]], ["kim_ngan"])

        # 4. User + companion (Anh) walk together to a brand-new place ("phòng trọ của Nem")
        u7 = '*Tôi và Ánh khoác tay nhau rời khỏi phòng 302, đi bộ về phòng trọ của Nem.* "Vào nghỉ ngơi thôi Ánh."'
        history.append({"turn_id": 7, "speaker": "user", "content": u7})
        d7, state, _ = route_v3_turn(
            "k", "d", "e", pack, state, history,
            new_user_turn=True, options={"use_logic_llm": False},
        )
        tro_loc = state["entities"]["user"]["location_id"]
        self.assertIn("phong_tro", tro_loc)
        self.assertEqual(state["entities"]["duong_ngoc_anh"]["location_id"], tro_loc)
        # Binh & Hien stayed behind at phong_302; Ngan is at ky_tuc_xa_nu -> 3 occupied places total!
        self.assertEqual(state["entities"]["nguyen_thanh_binh"]["location_id"], "phong_302")
        self.assertEqual(state["entities"]["nguyen_minh_hien"]["location_id"], "phong_302")
        occ3 = occupied_locations_summary(pack, state)
        self.assertEqual(occ3[0]["location_id"], tro_loc)
        self.assertTrue(occ3[0]["is_user_here"])
        self.assertEqual({x["id"] for x in occ3[0]["occupants"]}, {"user", "duong_ngoc_anh"})
        self.assertEqual({b["location_id"] for b in occ3}, {tro_loc, "phong_302", ngan_loc})

    def test_post_reply_multi_clause_exit_to_elevator_moves_npc_out_of_room(self):
        pack = _k25_multi_location_pack()
        state = ensure_v3_state(pack, {})
        h = [{"turn_id": 1, "speaker": "user", "content": '"Chào Ngân nha!"'}]
        d1, st, _ = route_v3_turn(
            "k", "d", "e", pack, state, h,
            new_user_turn=True, force="kim_ngan", options={"use_logic_llm": False},
        )
        reply = (
            "Ngân bước ra khỏi phòng 302, tiếng gót giày gõ nhẹ trên sàn hành lang thư viện. "
            "Cô thong thả đi về phía thang máy."
        )
        t2, st = commit_v3_npc_reply(pack, st, h, d1, reply)
        ngan_loc = st["entities"]["kim_ngan"]["location_id"]
        self.assertEqual(ngan_loc, "thang_may")
        self.assertEqual(st["entities"]["user"]["location_id"], "phong_302")
        occ = occupied_locations_summary(pack, st)
        self.assertEqual({b["location_id"] for b in occ}, {"phong_302", "can_tin", "thang_may"})
        by_lid = {b["location_id"]: b for b in occ}
        self.assertEqual([x["id"] for x in by_lid["thang_may"]["occupants"]], ["kim_ngan"])
        self.assertNotIn("kim_ngan", {x["id"] for x in by_lid["phong_302"]["occupants"]})
        self.assertTrue(len(t2.get("post_reply_moves") or []) >= 1)

    def test_split_party_comma_sentence_tracks_each_group_accurately(self):
        # Test exact Turn 30 split-party narration both without LLM and with a misleading move_to proposal
        text = (
            "*Lát sau, Ngân đang đi trên hành lang trường thì Hiển chạy theo, "
            "đính chính về chuyện lúc nãy, Bình đã ra khỏi cổng, tôi và Ánh đang đi ra phía nhà xe.*"
        )
        llm_bad_transit = lambda _s, _p: ({
            "continuity_action": "continue",
            "action_duration_group": "brief_pause",
            "duration_minutes": 10,
            "move_to": "nha_xe",
            "entity_moves": [
                {"actor_id": "duong_ngoc_anh", "transition": "depart_in_transit", "to_location_id": "khu_b"},
                {"actor_id": "nguyen_thanh_binh", "transition": "depart_unspecified", "to_location_id": None},
            ],
            "events": [{"text": text, "delivery_state": "public_room", "target_ids": []}],
        }, 0.0)
        llm_misleading_move = lambda _s, _p: ({"continuity_action": "continue", "action_duration_group": "brief_pause", "duration_minutes": 10, "move_to": "hanh_lang_3", "moving_companions": ["duong_ngoc_anh"], "events": [{"text": text, "delivery_state": "public_room", "target_ids": []}]}, 0.0)
        for extract_fn in (None, llm_misleading_move, llm_bad_transit):
            pack = _k25_multi_location_pack()
            state = ensure_v3_state(pack, {})
            state["entities"]["user"]["location_id"] = "hanh_lang_3"
            state["entities"]["kim_ngan"]["location_id"] = "hanh_lang_3"
            state["entities"]["nguyen_minh_hien"]["location_id"] = "hanh_lang_3"
            state["entities"]["duong_ngoc_anh"]["location_id"] = "phong_302"
            state["entities"]["nguyen_thanh_binh"]["location_id"] = "phong_302"

            h = [{"turn_id": 1, "speaker": "user", "content": text}]
            _, st, _ = route_v3_turn(
                "k", "d", "e", pack, state, h,
                new_user_turn=True,
                extract_fn=extract_fn,
                options={"use_logic_llm": extract_fn is not None},
            )
            ents = st["entities"]
            self.assertEqual(ents["user"]["location_id"], "nha_xe")
            self.assertEqual(ents["duong_ngoc_anh"]["location_id"], "nha_xe")
            self.assertEqual(ents["kim_ngan"]["location_id"], "hanh_lang_3")
            self.assertEqual(ents["nguyen_minh_hien"]["location_id"], "hanh_lang_3")
            self.assertNotEqual(ents["nguyen_thanh_binh"]["location_id"], "phong_302")


if __name__ == "__main__":
    unittest.main()
