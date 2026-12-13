import copy
import unittest

from rplab.domains.location_tracker import extract_chat_movements, resolve_location_candidates
from rplab.domains.presence import co_located_npcs, ensure_v3_state
from rplab.epistemic import continuity
from rplab.epistemic.projection import build_npc_reply_events, project_history
from rplab.pipeline import orchestrator as turn_pipeline
from rplab.pipeline.v3_pipeline import commit_v3_npc_reply, route_v3_turn
from tests.v3.test_continuity_and_k25 import make_k25_pack


def _k25_room_state():
    pack = make_k25_pack()
    state = ensure_v3_state(pack, {"simulation_enabled": True})
    return pack, state


class MixedBubblesAndDeparturesTests(unittest.TestCase):
    def test_third_party_observed_npc_departure_moves_ngan_only(self):
        pack, state = _k25_room_state()
        t7_anh = (
            "*Ánh nhìn theo bóng Ngân rời khỏi phòng. Đôi mày thanh tú khẽ nhướng lên đầy nghi hoặc.*\n\n"
            '"Ừ đi đi bà, lẹ lẹ rồi về chốt nốt cái giải pháp cho tui nhé."'
        )
        cands = resolve_location_candidates(
            pack, state, t7_anh, actor_id="duong_ngoc_anh", context_stage="post_reply",
        )
        self.assertIn("duong_ngoc_anh", cands)
        self.assertIn("kim_ngan", cands)

        moves = extract_chat_movements(pack, state, t7_anh, actor_id="duong_ngoc_anh")
        self.assertEqual(len(moves), 1)
        self.assertEqual(moves[0]["actor_id"], "kim_ngan")
        self.assertEqual(moves[0]["transition"], "depart_unspecified")

    def test_third_party_observed_user_departure_does_not_teleport_anyone(self):
        pack, state = _k25_room_state()
        txt = '*Ánh nhìn theo bóng Nem rời khỏi phòng rồi thở dài.*\n\n"Ủa tự dưng bỏ ra ngoài luôn vậy?"'
        moves = extract_chat_movements(pack, state, txt, actor_id="duong_ngoc_anh")
        self.assertEqual(moves, [])

    def test_mixed_npc_reply_dm_then_public_excuse_isolates_events_and_triggers_handoff(self):
        pack, state = _k25_room_state()
        history = [
            {
                "turn_id": 5,
                "speaker": "user",
                "content": '*Tôi nhắn trả lời.* "Vào toilet nam, buồng số 02 đợi tôi nhé!"',
            }
        ]
        d1, state, _ = route_v3_turn(
            "k", "d", "e", pack, state, history,
            new_user_turn=True, options={"chain_max": 2, "use_logic_llm": False},
        )
        # Active frame is remote_dm after texting; simulate Ngân replying with DM + public excuse
        u_dm = '*15 phút sau, giữa lúc học, tôi lấy điện thoại nhắn tin riêng cho Ngân.* "Bà sẵn sàng chưa?"'
        history2 = [{"turn_id": 1, "speaker": "user", "content": u_dm}]
        d_dm, state, _ = route_v3_turn(
            "k", "d", "e", pack, ensure_v3_state(pack, {"simulation_enabled": True}), history2,
            new_user_turn=True, options={"chain_max": 2, "use_logic_llm": False},
        )
        self.assertEqual(d_dm["speaker"], "kim_ngan")
        self.assertEqual(history2[-1]["channel_type"], "dm_text")

        t6_ngan = (
            "*Ngân khẽ liếc nhìn quanh, đảm bảo Ánh và Bình không chú ý đến sự xao động của mình, "
            "rồi đẩy gọng kính.*\n\n"
            "(dm_text)\n"
            '"Tôi rõ rồi."\n'
            '"Tôi sẽ thực hiện đúng như cậu yêu cầu. Đợi tôi 2 phút."\n\n'
            "*Cô khẽ nhíu môi, bàn tay siết chặt chiếc điện thoại trước khi chậm rãi đặt nó xuống bàn. "
            "Ngân đứng dậy, nhìn sang Ánh rồi nói bằng giọng phẳng lặng.*\n\n"
            '"Tui xin phép đi vệ sinh một chút."'
        )
        t6, state = commit_v3_npc_reply(pack, state, history2, d_dm, t6_ngan, chain_max=2)
        history2.append(t6)

        self.assertNotIn("(dm_text)", t6["content"])
        self.assertEqual(len(t6["events"]), 2)
        self.assertEqual(t6["events"][0]["delivery_state"], "remote_dm")
        self.assertEqual(t6["events"][1]["delivery_state"], "public_room")
        self.assertEqual(t6["channel_types"], ["dm_text", "in_person"])
        self.assertTrue(t6["is_mixed_channel"])
        self.assertEqual(state["interaction_frame"]["state_id"], "public_room")
        self.assertEqual(t6["handoff"]["next_speaker"], "duong_ngoc_anh")

        # Binh (co-located bystander) sees ONLY the public excuse and NEVER the DM!
        binh_hist = "\n".join(m["content"] for m in project_history(history2, ["nguyen_thanh_binh"], perspective="witness"))
        self.assertIn("Tui xin phép đi vệ sinh một chút", binh_hist)
        self.assertNotIn("Tôi rõ rồi", binh_hist)
        self.assertNotIn("Đợi tôi 2 phút", binh_hist)

    def test_mixed_npc_reply_public_then_dm_and_followup_user_reply_with_departure(self):
        pack, state = _k25_room_state()
        history = [
            {
                "turn_id": 6,
                "speaker": "kim_ngan",
                "content": '"Tui xin phép đi vệ sinh một chút."',
                "delivery_state": "public_room",
                "witnesses": ["kim_ngan", "user", "duong_ngoc_anh", "nguyen_thanh_binh"],
                "events": [{
                    "actor_id": "kim_ngan",
                    "delivery_state": "public_room",
                    "text": '"Tui xin phép đi vệ sinh một chút."',
                    "witnesses": ["kim_ngan", "user", "duong_ngoc_anh", "nguyen_thanh_binh"],
                    "observers": [],
                }],
            }
        ]
        d_anh, state, _ = route_v3_turn(
            "k", "d", "e", pack, state, history,
            force="duong_ngoc_anh", source="npc_chain", new_user_turn=False,
            options={"chain_max": 2, "use_logic_llm": False},
        )
        t7_anh = (
            "*Ánh nhìn theo bóng Ngân rời khỏi phòng. Đôi mày thanh tú khẽ nhướng lên đầy nghi hoặc.*\n\n"
            '"Ừ đi đi bà, lẹ lẹ rồi về chốt nốt cái giải pháp cho tui nhé."\n\n'
            "*Ánh nói vọng theo Ngân, nhưng ngay sau đó cô cúi xuống, ngón tay lướt nhanh trên màn hình điện thoại, "
            "gửi một loạt tin nhắn cho Nem.*\n\n"
            "(dm_text)\n"
            "mày\n"
            "vừa nhắn j cho bả v\n"
            "khai mau k t báo"
        )
        t7, state = commit_v3_npc_reply(pack, state, history, d_anh, t7_anh, chain_max=2)
        history.append(t7)

        # Ngan moved out of phòng 302; Ánh stayed in phòng 302
        self.assertNotIn("kim_ngan", co_located_npcs(pack, state, "phong_302"))
        self.assertIn("duong_ngoc_anh", co_located_npcs(pack, state, "phong_302"))

        # Mixed event split + symmetric active_frame switch to remote_dm with Ánh
        self.assertNotIn("(dm_text)", t7["content"])
        self.assertEqual([ev["delivery_state"] for ev in t7["events"]], ["public_room", "remote_dm"])
        self.assertEqual(t7["channel_types"], ["in_person", "dm_text"])
        self.assertEqual(state["interaction_frame"]["state_id"], "remote_dm")
        self.assertEqual(state["interaction_frame"]["participants"], ["user", "duong_ngoc_anh"])

        # Binh sees ONLY public speech and ZERO DM text
        binh_hist = "\n".join(m["content"] for m in project_history(history, ["nguyen_thanh_binh"], perspective="witness"))
        self.assertIn("Ừ đi đi bà", binh_hist)
        self.assertNotIn("vừa nhắn j cho bả v", binh_hist)

        # Follow-up Turn 8 from Nem: "*Tôi nhắn trả lời.*" routes back to Ánh on dm_text!
        u8 = '*Tôi nhắn trả lời.* "Mày ở lại làm giúp tao nhé! Tao đi vệ sinh bớt cho đỡ tức người đã"'
        history.append({"turn_id": 8, "speaker": "user", "content": u8})
        d8, state, _ = route_v3_turn(
            "k", "d", "e", pack, state, history,
            new_user_turn=True, options={"chain_max": 2, "use_logic_llm": False},
        )
        self.assertEqual(history[-1]["channel_type"], "dm_text")
        self.assertEqual(history[-1]["delivery_state"], "remote_dm")
        self.assertEqual(history[-1]["witnesses"], ["user", "duong_ngoc_anh"])
        self.assertEqual(d8["speaker"], "duong_ngoc_anh")

    def test_mixed_user_bubble_splits_public_and_dm_with_zero_leak(self):
        pack, state = _k25_room_state()
        u_mixed = (
            '*Tôi quay sang nói với Bình.* "Ông coi giùm phần slide nhé."\n\n'
            '*Rồi tôi cúi xuống lấy điện thoại nhắn riêng cho Ngân:*\n'
            '> Ra hành lang một chút đi bà.'
        )
        s1 = continuity.deterministic_stage1(pack, copy.deepcopy(state), [], u_mixed)
        self.assertEqual(s1["continuity_action"], "split_events")
        self.assertEqual(len(s1["events"]), 2)
        self.assertEqual(s1["events"][0]["delivery_state"], "public_room")
        self.assertEqual(s1["events"][1]["delivery_state"], "remote_dm")
        self.assertIn("nguyen_thanh_binh", s1["events"][0]["witnesses"])
        self.assertEqual(s1["events"][1]["witnesses"], ["user", "kim_ngan"])

        # Even if Logic LLM proposes collapsing into 1 public_room event, validator splits it!
        forced_single = continuity.validate_stage1_proposal(
            pack,
            copy.deepcopy(state),
            u_mixed,
            {"continuity_action": "continue", "events": [{"text": u_mixed, "delivery_state": "public_room"}]},
        )
        self.assertEqual(len(forced_single["events"]), 2)
        self.assertEqual(forced_single["events"][1]["delivery_state"], "remote_dm")
        self.assertNotIn("nguyen_thanh_binh", forced_single["events"][1]["witnesses"])

        hist = [{"turn_id": 1, "speaker": "user", "content": u_mixed, "events": forced_single["events"]}]
        binh_view = "\n".join(m["content"] for m in project_history(hist, ["nguyen_thanh_binh"], perspective="witness"))
        self.assertIn("Ông coi giùm phần slide nhé", binh_view)
        self.assertNotIn("Ra hành lang một chút đi bà", binh_view)

    def test_no_literal_dm_text_token_in_compiled_writer_prompt(self):
        pack, state = _k25_room_state()
        u_dm = '*Tôi lấy điện thoại nhắn riêng cho Ngân.* "Bà xong chưa?"'
        history = [{"turn_id": 1, "speaker": "user", "content": u_dm}]
        dec, state, _ = route_v3_turn(
            "k", "d", "e", pack, state, history,
            new_user_turn=True, options={"use_logic_llm": False},
        )
        msgs, _, _, _, _ = turn_pipeline.compile_turn(
            pack, state, history, dec, [], {"three_request_mode": True},
        )
        full_prompt = "\n".join(str(m.get("content") or "") for m in msgs)
        self.assertNotIn("dm_text", full_prompt)
        self.assertNotIn("group_text", full_prompt)

    def test_pure_texting_t5_ngan_stays_single_remote_dm_event(self):
        pack, state = _k25_room_state()
        frame = {
            "state_id": "remote_dm",
            "participants": ["user", "kim_ngan"],
            "channel_type": "dm_text",
            "location_id": "phong_302",
        }
        t5_ngan = (
            "*Ngân khẽ nghiêng người, một tay vẫn lật trang tài liệu, tay kia kín đáo đặt điện thoại trên đùi. "
            "Cảm nhận độ rung nhẹ từ thiết bị, cô liếc nhìn Nem một cái rồi nhanh chóng cúi xuống, "
            "ngón tay lướt nhanh trên màn hình với nhịp tim bắt đầu đập nhanh hơn.*\n\n"
            "(dm_text)\n"
            '"Tôi vẫn tuân thủ đúng chỉ dẫn của cậu. Hiện tại không có gì cả."\n'
            '"Tôi sẽ giữ nguyên trạng thái này cho đến khi cậu cho phép thay đổi."'
        )
        evs = build_npc_reply_events(pack, state, "kim_ngan", t5_ngan, frame)
        self.assertEqual(len(evs), 1)
        self.assertEqual(evs[0]["delivery_state"], "remote_dm")
        self.assertEqual(evs[0]["witnesses"], ["kim_ngan", "user"])


if __name__ == "__main__":
    unittest.main()
