import copy
import unittest

from rplab.domains import pools, presence
from rplab.epistemic import continuity
from rplab.epistemic.embeddings import HybridRetriever
from rplab.pipeline import orchestrator as turn_pipeline, stage2_responder as responder, v3_pipeline
from tests.v3.test_continuity_and_k25 import make_k25_pack


def _rich_k25_pack():
    pack = make_k25_pack()
    pack["characters"]["kim_ngan"]["voice"] = {
        "tone": "Trung tính, sắc lạnh",
        "dialect": "Nam Bộ",
        "modes": {
            "in_person": {
                "style": "SPOKEN_VOICE_STYLE: nói rõ từng chữ, giọng đều.",
                "samples": ['"Cậu nói vậy là có ý gì?"'],
            },
            "texting": {
                "style": "TEXTING_CHAT_STYLE: nhắn cực ngắn, không dấu chấm cuối, không văn xuôi.",
                "samples": ['"ok"', '"tui đang xem r, gửi qua đi"'],
            },
        },
    }
    pack["characters"]["duong_ngoc_anh"]["voice"] = {
        "tone": "Nam Bộ tự nhiên",
        "dialect": "Nam Bộ",
        "modes": {
            "in_person": {"style": "SPOKEN_ANH_STYLE", "samples": ['"Ủa gì vậy trời?"']},
            "texting": {"style": "TEXTING_ANH_STYLE", "samples": ['"đâu gòi m"']},
        },
    }
    return pack


class InteractionStatesAndTextingTests(unittest.TestCase):
    def test_all_15_states_have_canonical_medium(self):
        for sid, spec in pools.INTERACTION_STATE_POOL.items():
            self.assertIn("medium", spec, f"Missing medium in {sid}")
        self.assertEqual(pools.INTERACTION_STATE_POOL["remote_dm"]["medium"], "texting")
        self.assertEqual(pools.INTERACTION_STATE_POOL["remote_group"]["medium"], "texting")
        self.assertEqual(pools.INTERACTION_STATE_POOL["voice_call"]["medium"], "spoken")
        self.assertEqual(pools.INTERACTION_STATE_POOL["video_call"]["medium"], "spoken")
        self.assertEqual(pools.INTERACTION_STATE_POOL["speakerphone_call"]["medium"], "spoken")
        self.assertEqual(pools.INTERACTION_STATE_POOL["written_note"]["medium"], "written")
        self.assertEqual(pools.INTERACTION_STATE_POOL["nonverbal_signal"]["medium"], "nonverbal")
        self.assertEqual(pools.INTERACTION_STATE_POOL["screen_share"]["medium"], "visual")

    def test_vietnamese_dm_and_group_text_phrasings_compile_texting_mode(self):
        dm_phrases = [
            '*Tôi nhắn cho Ngân:* "Bà đâu rồi?"',
            '*Tôi gửi tin nhắn riêng cho Ngân:* "Chiều nay đi ăn hông?"',
            '*Tôi nhắn zalo cho Ngân.* "Check file nha"',
            '*Tôi nt cho Ngân:* "Ra đây xíu đi"',
            '*Tôi cầm điện thoại nhắn Ngân:* "Lát về chung không?"',
        ]
        for msg in dm_phrases:
            with self.subTest(msg=msg):
                pack = _rich_k25_pack()
                state = presence.ensure_v3_state(pack, {"simulation_enabled": True})
                history = [{"turn_id": 1, "speaker": "user", "content": msg}]
                dec, st, _ = v3_pipeline.route_v3_turn(
                    "", "", "", pack, state, history,
                    new_user_turn=True, options={"use_logic_llm": False},
                )
                self.assertEqual(history[-1]["delivery_state"], "remote_dm")
                self.assertEqual(dec["speaker"], "kim_ngan")
                self.assertEqual(st["active_channel"]["channel_type"], "dm_text")
                self.assertEqual(st["active_channel"]["medium"], "texting")
                msgs, _, _, _, _ = turn_pipeline.compile_turn(pack, st, history, dec, [], {})
                z4 = msgs[2]["content"]
                self.assertIn("TEXTING_CHAT_STYLE", z4)
                self.assertIn("KÊNH NHẮN TIN", z4)
                self.assertNotIn("SPOKEN_VOICE_STYLE", z4)
                self.assertNotIn("KÊNH TRỰC TIẾP", z4)
                self.assertNotIn("HÌNH DẠNG TIN (kênh trực tiếp)", z4)

        # Group chat phrasings
        for gmsg in (
            '*Tôi nhắn vào nhóm chat:* "Mấy giờ họp?"',
            '*Tôi gửi tin lên group lớp:* "Chốt slide đi mọi người!"',
        ):
            with self.subTest(gmsg=gmsg):
                pack = _rich_k25_pack()
                state = presence.ensure_v3_state(pack, {"simulation_enabled": True})
                history = [{"turn_id": 1, "speaker": "user", "content": gmsg}]
                dec, st, _ = v3_pipeline.route_v3_turn(
                    "", "", "", pack, state, history,
                    new_user_turn=True, options={"use_logic_llm": False},
                )
                self.assertEqual(history[-1]["delivery_state"], "remote_group")
                self.assertEqual(st["active_channel"]["channel_type"], "group_text")
                self.assertIn("nguyen_minh_hien", history[-1]["witnesses"])
                self.assertIn("duong_ngoc_anh", history[-1]["witnesses"])
                msgs, _, _, _, _ = turn_pipeline.compile_turn(pack, st, history, dec, [], {})
                self.assertIn("KÊNH NHẮN TIN", msgs[2]["content"])

    def test_logic_llm_wrong_public_room_upgraded_by_explicit_cue_guardrail(self):
        pack = _rich_k25_pack()
        state = presence.ensure_v3_state(pack, {"simulation_enabled": True})
        msg = '*Tôi bấm điện thoại gửi tin nhắn cho Ngân:* "Tối đi ăn hông?"'
        history = [{"turn_id": 1, "speaker": "user", "content": msg}]

        def broken_logic_llm(sys_p, user_p):
            # Intentionally misclassifies texting as public_room
            return {
                "continuity_action": "continue",
                "delivery_state": "public_room",
                "target_ids": [],
                "time_continuity": "sequential",
                "action_duration_group": "micro_beat",
                "duration_minutes": 1,
                "events": [{"text": msg, "delivery_state": "public_room", "target_ids": []}],
            }, 0.0001

        dec, st, _ = v3_pipeline.route_v3_turn(
            "k", "d", "e", pack, state, history,
            new_user_turn=True, extract_fn=broken_logic_llm,
        )
        self.assertEqual(history[-1]["delivery_state"], "remote_dm")
        self.assertEqual(dec["speaker"], "kim_ngan")
        self.assertEqual(st["active_channel"]["channel_type"], "dm_text")
        msgs, _, _, _, _ = turn_pipeline.compile_turn(pack, st, history, dec, [], {})
        self.assertIn("KÊNH NHẮN TIN", msgs[2]["content"])
        self.assertIn("TEXTING_CHAT_STYLE", msgs[2]["content"])

    def test_sticky_dm_continuation_and_clean_exit_to_public_room(self):
        pack = _rich_k25_pack()
        state = presence.ensure_v3_state(pack, {"simulation_enabled": True})
        history = []

        # Turn 1: Enter DM with Ngân while co-located in phong_302
        u1 = '*Tôi nhắn riêng cho Ngân:* "7h tối đi ăn nha."'
        history.append({"turn_id": 1, "speaker": "user", "content": u1})
        d1, state, _ = v3_pipeline.route_v3_turn(
            "", "", "", pack, state, history,
            new_user_turn=True, options={"use_logic_llm": False},
        )
        self.assertEqual(history[-1]["delivery_state"], "remote_dm")

        # Turn 2: NPC replies via DM (even mentioning another co-located NPC in 3rd-person quotes!)
        t2, state = v3_pipeline.commit_v3_npc_reply(
            pack, state, history, d1,
            '*Ngân quay người tránh màn hình, gõ tin nhắn trả lời.* "ok, Ánh đang nhìn kìa"',
        )
        history.append(t2)
        self.assertEqual(t2["delivery_state"], "remote_dm")
        self.assertEqual(t2["channel_type"], "dm_text")
        self.assertNotIn("duong_ngoc_anh", t2["witnesses"])

        # Turn 3: User follows up briefly without cue -> stays in sticky remote_dm!
        u3 = '"Ừ 7h anh qua đón."'
        history.append({"turn_id": 3, "speaker": "user", "content": u3})
        d3, state, _ = v3_pipeline.route_v3_turn(
            "", "", "", pack, state, history,
            new_user_turn=True, options={"use_logic_llm": False},
        )
        self.assertEqual(history[-1]["delivery_state"], "remote_dm")
        self.assertEqual(state["active_channel"]["channel_type"], "dm_text")

        # Turn 4: User puts phone down & asks Anh -> MUST exit cleanly back to public_room + in_person!
        u4 = '*Tôi đặt điện thoại xuống bàn, quay sang nói:* "Ánh ơi, phần slide xong chưa?"'
        history.append({"turn_id": 4, "speaker": "user", "content": u4})
        d4, state, _ = v3_pipeline.route_v3_turn(
            "", "", "", pack, state, history,
            new_user_turn=True, options={"use_logic_llm": False},
        )
        self.assertEqual(history[-1]["delivery_state"], "public_room")
        self.assertEqual(state["interaction_frame"]["state_id"], "public_room")
        self.assertEqual(state["active_channel"]["channel_type"], "in_person")
        self.assertEqual(state["active_channel"]["medium"], "spoken")
        self.assertEqual(d4["speaker"], "duong_ngoc_anh")
        msgs4, _, _, _, _ = turn_pipeline.compile_turn(pack, state, history, d4, [], {})
        self.assertIn("KÊNH TRỰC TIẾP", msgs4[2]["content"])  # V2 writer layout (default)
        self.assertIn("`---`", msgs4[2]["content"])
        self.assertIn("SPOKEN_ANH_STYLE", msgs4[2]["content"])

    def test_voice_video_and_speakerphone_calls_use_spoken_voice_not_texting(self):
        for msg, expected_state, expected_marker in (
            ('*Tôi bấm gọi điện cho Hiển:* "Alo tới đâu rồi?"', "voice_call", "KÊNH GỌI ĐIỆN THOẠI"),
            ('*Tôi gọi video cho Hiển bật cam lên:* "Nghe rõ không ông?"', "video_call", "VIDEO bật camera"),
            ('*Tôi gọi điện cho Hiển và bật loa ngoài:* "Alo cả phòng đang nghe nè."', "speakerphone_call", "BẬT LOA NGOÀI"),
        ):
            with self.subTest(expected_state=expected_state):
                pack = _rich_k25_pack()
                state = presence.ensure_v3_state(pack, {"simulation_enabled": True})
                history = [{"turn_id": 1, "speaker": "user", "content": msg}]
                dec, st, _ = v3_pipeline.route_v3_turn(
                    "", "", "", pack, state, history,
                    new_user_turn=True, options={"use_logic_llm": False},
                )
                self.assertEqual(history[-1]["delivery_state"], expected_state)
                self.assertEqual(dec["speaker"], "nguyen_minh_hien")
                msgs, _, _, _, _ = turn_pipeline.compile_turn(pack, st, history, dec, [], {})
                z4 = msgs[2]["content"]
                self.assertIn("KÊNH GỌI ĐIỆN THOẠI", z4)
                self.assertIn(expected_marker, z4)
                self.assertNotIn("KÊNH NHẮN TIN", z4)

    def test_in_person_special_states_pinning_witnesses_and_directives(self):
        cases = [
            ('*Tôi đẩy mẩu giấy sang cho Ngân:* "Tối gặp nha."', "written_note", "kim_ngan", "MẨU GIẤY"),
            ('*Tôi đá mắt ra hiệu cho Ngân.*', "nonverbal_signal", "kim_ngan", "RA HIỆU KHÔNG LỜI"),
            ('*Tôi nghiêng điện thoại cho Ngân xem tin nhắn trên màn hình.*', "screen_share", "kim_ngan", "XEM CHUNG MÀN HÌNH"),
            ('*Tôi kéo Ánh và Ngân ra góc phòng nói nhỏ.* "Khoan bàn vụ kia đã."', "subgroup_aside", None, "NHÓM NHỎ TÁCH GÓC"),
        ]
        for msg, expected_state, expected_speaker, expected_dir in cases:
            with self.subTest(expected_state=expected_state):
                pack = _rich_k25_pack()
                state = presence.ensure_v3_state(pack, {"simulation_enabled": True})
                cues, _ = continuity.detect_explicit_state_cues(pack, msg)
                self.assertIn(expected_state, cues)
                cands = HybridRetriever.retrieve_states(msg, "public_room", "in_person", top_k=5, pin_state_ids=cues)
                self.assertIn(expected_state, [c["id"] for c in cands])

                history = [{"turn_id": 1, "speaker": "user", "content": msg}]
                dec, st, _ = v3_pipeline.route_v3_turn(
                    "", "", "", pack, state, history,
                    new_user_turn=True, options={"use_logic_llm": False},
                )
                self.assertEqual(history[-1]["delivery_state"], expected_state)
                if expected_speaker:
                    self.assertEqual(dec["speaker"], expected_speaker)
                msgs, _, _, _, _ = turn_pipeline.compile_turn(pack, st, history, dec, [], {})
                self.assertIn(expected_dir, msgs[2]["content"])

    def test_ui_channel_override_routes_and_compiles_cleanly(self):
        pack = _rich_k25_pack()
        state = presence.ensure_v3_state(pack, {"simulation_enabled": True})
        history = [{"turn_id": 1, "speaker": "user", "content": '"Ngân ơi đang bận không?"'}]
        dec, st, _ = v3_pipeline.route_v3_turn(
            "", "", "", pack, state, history,
            channel_override="dm_text", new_user_turn=True, options={"use_logic_llm": False},
        )
        self.assertEqual(history[-1]["delivery_state"], "remote_dm")
        self.assertEqual(dec["speaker"], "kim_ngan")
        self.assertEqual(st["active_channel"]["channel_type"], "dm_text")
        msgs, _, _, _, _ = turn_pipeline.compile_turn(pack, st, history, dec, [], {})
        self.assertIn("KÊNH NHẮN TIN", msgs[2]["content"])
        self.assertIn("TEXTING_CHAT_STYLE", msgs[2]["content"])


if __name__ == "__main__":
    unittest.main()
