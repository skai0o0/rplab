"""Offline regression coverage for V3 turn continuity, projection, long sessions, and guardrail edge cases."""
import copy
import json
import unittest

from rplab.domains import location_tracker, presence
from rplab.epistemic import continuity, memory, scenes
from rplab.pipeline import orchestrator, v3_pipeline
from rplab.storage import timeline
from tests.v3.test_continuity_and_k25 import make_k25_pack

ANH = "duong_ngoc_anh"
NGAN = "kim_ngan"
BINH = "nguyen_thanh_binh"
HIEN = "nguyen_minh_hien"


class SessionContinuityTests(unittest.TestCase):
    def setUp(self):
        self.pack = make_k25_pack()
        self.state = presence.ensure_v3_state(self.pack, {})
        self.history = []

    def exchange(self, line, reply="Ừ.", **kwargs):
        msg = {"turn_id": len(self.history) + 1, "speaker": "user", "content": line}
        self.history.append(msg)
        dec, st, _ = v3_pipeline.route_v3_turn(
            "", "", "", self.pack, self.state, self.history,
            new_user_turn=True, options={"chain_max": 0}, **kwargs,
        )
        answer, self.state = v3_pipeline.commit_v3_npc_reply(
            self.pack, st, self.history, dec, reply, chain_max=0,
        )
        self.history.append(answer)
        return msg, answer

    def test_text_call_and_room_switches_in_both_directions(self):
        for line, expected, speaker in [
            ('*Nhắn cho Ngân* "Chào"', "remote_dm", NGAN),
            ("Đồng ý", "remote_dm", NGAN),
            ('*Tôi quay sang Bình hỏi* "Sao thế?"', "public_room", BINH),
            ('*Nhắn vào nhóm* "Ngân ơi!"', "remote_group", NGAN),
            ('*Gọi video cho Hiển* "Alo?"', "video_call", HIEN),
            ('*Tôi nói* "Bình vừa làm gì?"', "video_call", HIEN),
            ('*Bật loa ngoài*', "speakerphone_call", HIEN),
            ('*Tắt loa ngoài*', "voice_call", HIEN),
            ('*Cúp máy rồi quay sang Bình hỏi* "Xong chưa?"', "public_room", BINH),
        ]:
            with self.subTest(line=line):
                msg, answer = self.exchange(line)
                self.assertEqual(answer["speaker"], speaker)
                for m in (msg, answer):
                    self.assertEqual(m["delivery_state"], expected)
                    if expected in ("remote_dm", "voice_call", "video_call"):
                        self.assertEqual(set(m["witnesses"]), {"user", speaker})
                    elif expected == "remote_group":
                        self.assertIn(HIEN, m["witnesses"])
                    elif expected == "speakerphone_call":
                        self.assertIn(BINH, m["witnesses"])
                    else:
                        self.assertNotIn(HIEN, m["witnesses"])

    def test_cues_override_incorrect_llm_and_call_ends_after_last_line(self):
        def bad_logic(*args):
            return {"delivery_state": "remote_dm", "target_ids": [BINH]}, 0
        msg, answer = self.exchange(
            '*Gọi video cho Hiển* "Alo"',
            '"Gặp sau!" *Hiển cúp máy.*',
            extract_fn=bad_logic,
        )
        self.assertEqual(msg["delivery_state"], "video_call")
        self.assertEqual(answer["delivery_state"], "video_call")
        self.assertEqual(self.state["interaction_frame"]["state_id"], "public_room")
        msg, answer = self.exchange("Ngân ơi", channel_override="voice_call", extract_fn=bad_logic)
        self.assertEqual(answer["delivery_state"], "voice_call")
        self.assertEqual(set(msg["witnesses"]), {"user", NGAN})

    def test_completed_departure_does_not_move_bystanders_or_act_on_plans(self):
        for text in (
            '*Ngân rời đi.*',
            '"Mình đã rời khỏi phòng rồi."',
            'Tớ về nhà rồi.',
            '"Tớ chưa rời đi."',
            '"Tôi đã rời đi chưa?"',
            '*Ngân sẽ rời đi.*',
            '"Mình về nhé?"',
        ):
            with self.subTest(text=text):
                answer, after = v3_pipeline.commit_v3_npc_reply(
                    self.pack, self.state, [], {"speaker": NGAN}, text,
                )
                moved = text in ('*Ngân rời đi.*', '"Mình đã rời khỏi phòng rồi."', 'Tớ về nhà rồi.')
                self.assertEqual(bool(answer["post_reply_moves"]), moved)
                present = presence.co_located_npcs(self.pack, after)
                self.assertEqual(NGAN in present, not moved)
                self.assertIn(BINH, present)
                self.assertEqual(after["entities"]["user"]["location_id"], "phong_302")

    def test_npc_to_npc_dm_is_not_sent_to_user(self):
        answer, after = v3_pipeline.commit_v3_npc_reply(
            self.pack, self.state, [], {"speaker": NGAN}, '*Ngân nhắn cho Bình.*\n\n> Chỉ hai đứa biết.',
        )
        for ev in answer["events"]:
            self.assertEqual(set(ev["witnesses"]), {NGAN, BINH})
        self.assertEqual(after["active_channel"]["channel_type"], "in_person")

    def test_same_room_spoken_beat_ends_dm_even_if_model_sticks_to_texting(self):
        self.exchange('*Tôi nhắn riêng cho Ngân* "Chào"')
        msg, answer = self.exchange(
            '*Tôi nói:* "Đến giờ rồi."',
            extract_fn=lambda *_: ({"delivery_state": "remote_dm"}, 0),
        )
        self.assertEqual(msg["delivery_state"], "public_room")
        self.assertIn(BINH, msg["witnesses"])
        self.assertEqual(answer["delivery_state"], "public_room")

    def test_mixed_event_summaries_never_share_private_text_or_thoughts(self):
        msg, _ = self.exchange('*Nhắn cho Ngân* "PRIVATE_CODE"\n\n*Tôi quay sang nói với Bình* "PUBLIC_LINE"')
        self.assertEqual(len(msg["events"]), 2)
        msg["events"].append({"delivery_state": "inner_thought", "text": "HIDDEN", "witnesses": ["user"]})
        scenes.consolidate_scene_deterministic(self.pack, self.state, self.history)

        def visible(cid):
            return json.dumps(v3_pipeline.scoped_state_for_viewers(self.pack, self.state, [cid])["scene_capsules"])

        self.assertIn("PRIVATE_CODE", visible(NGAN))
        self.assertIn("PUBLIC_LINE", visible(BINH))
        self.assertNotIn("PRIVATE_CODE", visible(BINH))
        self.assertNotIn("HIDDEN", visible("user"))

    def test_100_rounds_keep_hard_and_stable_dynamic_facts_with_bounded_recaps(self):
        self.state["hard_memory"] = [{"id": "pinned", "known_by": [NGAN], "text": "HARD_ANCHOR", "status": "active"}]

        def extract(*args):
            return {
                "delivery_state": "remote_dm",
                "target_ids": [NGAN],
                "claims": [
                    {"subject": "user", "predicate": "quê quán", "value": "DYNAMIC_ANCHOR", "evidence_quote": "DYNAMIC_ANCHOR"},
                    {"subject": "user", "predicate": "đang đi", "value": "TEMPORARY", "evidence_quote": "TEMPORARY"},
                ],
            }, 0

        self.exchange('*Nhắn cho Ngân* "DYNAMIC_ANCHOR TEMPORARY"', extract_fn=extract)
        for i in range(2, 101):
            self.exchange(f"Đoạn {i}", reply=f"Đã nghe lượt {i}.")
            due, reason, end = scenes.scene_boundary_due(self.pack, self.state, self.history)
            if due:
                scenes.consolidate_scene_deterministic(self.pack, self.state, self.history, end_index=end, reason=reason)
        self.assertEqual(len(self.history), 200)
        self.assertGreater(self.state["summarized_upto"], 180)
        self.assertLessEqual(len(self.state["scene_capsules"]), scenes.MAX_SCENE_CAPSULES)
        self.assertTrue(self.state["arc_summaries"])
        beliefs = memory.resolve_beliefs_for_viewer(self.pack, self.state, NGAN)
        self.assertEqual([b["value"] for b in beliefs], ["DYNAMIC_ANCHOR"])
        self.assertEqual(memory.resolve_beliefs_for_viewer(self.pack, self.state, BINH), [])
        msgs = orchestrator.compile_turn(self.pack, self.state, self.history, {"speaker": NGAN}, [], {})[0]
        self.assertIn("HARD_ANCHOR", msgs[2]["content"])
        self.assertIn("DYNAMIC_ANCHOR", msgs[2]["content"])
        self.assertIn("Đã nghe lượt 100.", msgs[1]["content"])

    def test_sparse_witness_history_not_indexed_by_global_summary_cursor(self):
        self.state["summarized_upto"] = 90
        hist = [{"speaker": "user", "turn_id": 91, "content": "NEW_VISIBLE", "witnesses": ["user", BINH]}]
        msgs = orchestrator.compile_turn(self.pack, self.state, hist, {"speaker": BINH}, [], {})[0]
        self.assertIn("NEW_VISIBLE", msgs[1]["content"])

    def test_director_continuation_and_god_reset(self):
        self.exchange('*Nhắn cho Ngân* "Tin riêng"')
        self.state, _ = timeline.apply_god_edit(self.pack, self.state, {"reset_interaction_frame": True})
        self.assertEqual(self.state["active_channel"]["channel_type"], "in_person")
        self.assertEqual(continuity.get_active_frame(self.pack, self.state)["state_id"], "public_room")
        dec, st, _ = v3_pipeline.route_v3_turn(
            "", "", "", self.pack, self.state, self.history,
            camera_location="can_tin", director_note="DIRECTOR_ONLY",
        )
        self.assertEqual(dec["speaker"], HIEN)
        self.assertEqual(st["entities"]["user"]["location_id"], "phong_302")
        msgs = orchestrator.compile_turn(self.pack, st, self.history, dec, [], {})[0]
        self.assertIn("DIRECTOR_ONLY", msgs[2]["content"])
        self.assertNotIn("Tin riêng", msgs[1]["content"])

    # --- Regression guards for the 6 edge cases caught during Codex audit ---

    def test_bug1_abstract_or_mental_depart_idioms_never_teleport(self):
        samples = [
            ("*Ngân lắc đầu, cố gạt bỏ đi suy nghĩ vớ vẩn trong đầu.*", NGAN),
            ("*Ánh cười khẩy, bỏ đi một đoạn slide thừa trên laptop.*", ANH),
            ("*Bình nghĩ lát nữa xong việc rồi cả nhóm ra về sớm.*", BINH),
            ("*Ngân thở dài, cảm giác khó chịu dần rời đi.*", NGAN),
            ("*Tôi gạt bỏ đi ý nghĩ lung tung.*", "user"),
        ]
        for txt, actor in samples:
            with self.subTest(txt=txt):
                mvs = location_tracker.extract_chat_movements(
                    self.pack, copy.deepcopy(self.state), txt, actor_id=actor,
                )
                self.assertEqual(mvs, [])

    def test_bug2_dm_narration_referencing_npc_asking_does_not_leak_to_room(self):
        self.exchange('*Tôi nhắn riêng cho Ngân* "Bà đang làm gì đó?"', reply="Đang coi bài.")
        for line in (
            '*Tôi cười khi thấy Ngân hỏi.* "Tại rảnh quá đó bà"',
            '*Tôi gật gù với điều Ngân nói.* "Chuẩn luôn"',
            '*Tôi đọc xong câu Ngân đáp.* "Ok nha"',
        ):
            with self.subTest(line=line):
                st_c = copy.deepcopy(self.state)
                h_c = copy.deepcopy(self.history) + [{"turn_id": 3, "speaker": "user", "content": line}]
                dec, st_c, _ = v3_pipeline.route_v3_turn(
                    "", "", "", self.pack, st_c, h_c, new_user_turn=True, options={"chain_max": 0},
                )
                self.assertEqual(h_c[-1]["delivery_state"], "remote_dm")
                self.assertEqual(set(h_c[-1]["witnesses"]), {"user", NGAN})
                self.assertEqual(dec["speaker"], NGAN)

    def test_bug3_dm_partner_switch_via_logic_llm_and_chat_cue_is_never_clobbered(self):
        self.exchange('*Tôi nhắn cho Ngân* "Hi"', reply="Chào cậu.")
        u_switch = '*Tôi mở khung chat với Ánh* "Cứu tui"'
        # Logic LLM picks duong_ngoc_anh
        h1 = copy.deepcopy(self.history) + [{"turn_id": 3, "speaker": "user", "content": u_switch}]
        d1, _, _ = v3_pipeline.route_v3_turn(
            "", "", "", self.pack, copy.deepcopy(self.state), h1,
            new_user_turn=True,
            extract_fn=lambda *_: ({"delivery_state": "remote_dm", "target_ids": [ANH]}, 0),
            options={"chain_max": 0},
        )
        self.assertEqual(d1["speaker"], ANH)
        self.assertEqual(set(h1[-1]["witnesses"]), {"user", ANH})

        # Deterministic mode also picks duong_ngoc_anh cleanly via _DM_PREFIX_RE
        h2 = copy.deepcopy(self.history) + [{"turn_id": 3, "speaker": "user", "content": u_switch}]
        d2, _, _ = v3_pipeline.route_v3_turn(
            "", "", "", self.pack, copy.deepcopy(self.state), h2,
            new_user_turn=True, options={"chain_max": 0, "use_logic_llm": False},
        )
        self.assertEqual(d2["speaker"], ANH)
        self.assertEqual(set(h2[-1]["witnesses"]), {"user", ANH})

    def test_bug4_past_tense_call_recall_in_narration_stays_public_room(self):
        pub_f = {"state_id": "public_room", "participants": ["user", ANH, NGAN, BINH], "channel_type": "in_person"}
        ans, after = v3_pipeline.commit_v3_npc_reply(
            self.pack,
            copy.deepcopy(self.state),
            [],
            {"speaker": NGAN, "v3_meta": {"active_frame": pub_f}},
            '*Ngân nhớ lại lúc sáng Bình gọi điện thoại nhờ vả, cô nhíu mày.* "Thôi tập trung làm bài đi."',
            chain_max=0,
        )
        self.assertEqual(ans["delivery_state"], "public_room")
        self.assertIn(BINH, ans["witnesses"])
        self.assertIn(ANH, ans["witnesses"])
        self.assertEqual(after["interaction_frame"]["state_id"], "public_room")

    def test_bug5_exit_after_dm_cue_and_punctuation_tolerant_covers_input(self):
        u_txt = '*Tôi vừa gửi tin cho Ngân xong rồi cất điện thoại quay sang nói với Bình:* "Ông coi bài chưa?"'
        s1 = continuity.deterministic_stage1(self.pack, copy.deepcopy(self.state), [], u_txt)
        self.assertEqual(s1["events"][-1]["delivery_state"], "public_room")
        self.assertIn(BINH, s1["events"][-1]["witnesses"])

        ok = continuity._covers_input(
            [{"text": '*Tôi nói với Bình:* "Đi nhé"'}, {"text": '*Rồi nhắn Ngân:* "Ở lại"'}],
            '*Tôi nói với Bình:* "Đi nhé", *Rồi nhắn Ngân:* "Ở lại"',
        )
        self.assertTrue(ok)

    def test_bug6_non_secret_world_fact_searchable_in_rag_while_secret_fact_blocked(self):
        self.state["hard_memory"] = [
            {
                "id": "pub_fact",
                "known_by": [NGAN, BINH],
                "text": "Nhóm dự án K25 nộp báo cáo cuối kỳ cho thầy vào thứ Hai tại hội trường.",
                "status": "active",
                "secret": False,
            },
            {
                "id": "sec_fact",
                "known_by": [NGAN, BINH],
                "text": "Hồ sơ mật về quỹ đen của câu lạc bộ giấu dưới ngăn kéo.",
                "status": "secret",
                "secret": True,
            },
        ]
        # Query hits the non-secret fact text; even after many turns without matching short compiler keywords, RAG includes pub_fact
        hist = [
            {"turn_id": 1, "speaker": "user", "content": "Hội trường thứ Hai nộp báo cáo thế nào?", "witnesses": ["user", NGAN]},
        ]
        v3_pack = v3_pipeline.build_micro_context_pack(
            self.pack, self.state, hist, {"speaker": NGAN},
        )
        # Ensure sec_fact is tagged secret and excluded from world_fact RAG items in v3_pipeline
        items = [
            it for it in memory.collect_searchable_items(self.pack, self.state, hist)
            if not (it["tier"] == "world_fact" and (it.get("secret") or it.get("status") == "resolved"))
        ]
        ids = [it["cache_key"] for it in items]
        self.assertIn("fact:pub_fact", ids)
        self.assertNotIn("fact:sec_fact", ids)
        self.assertIn("nộp báo cáo cuối kỳ", v3_pack)
        self.assertNotIn("quỹ đen", v3_pack)


if __name__ == "__main__":
    unittest.main()
