"""Offline regression coverage for V3 turn continuity, projection and long sessions."""
import json
import unittest

from rplab.domains import presence
from rplab.epistemic import continuity, memory, scenes
from rplab.pipeline import orchestrator, v3_pipeline
from rplab.storage import timeline
from tests.v3.test_continuity_and_k25 import make_k25_pack

NGAN = "kim_ngan"
BINH = "nguyen_thanh_binh"
HIEN = "nguyen_minh_hien"


class SessionContinuityTests(unittest.TestCase):
    def setUp(self):
        self.pack = make_k25_pack()
        self.state = presence.ensure_v3_state(self.pack, {"simulation_enabled": True})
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
        msg, answer = self.exchange('*Gọi video cho Hiển* "Alo"', '"Gặp sau!" *Hiển cúp máy.*',
                                    extract_fn=bad_logic)
        self.assertEqual(msg["delivery_state"], "video_call")
        self.assertEqual(answer["delivery_state"], "video_call")
        self.assertEqual(self.state["interaction_frame"]["state_id"], "public_room")
        msg, answer = self.exchange("Ngân ơi", channel_override="voice_call", extract_fn=bad_logic)
        self.assertEqual(answer["delivery_state"], "voice_call")
        self.assertEqual(set(msg["witnesses"]), {"user", NGAN})

    def test_completed_departure_does_not_move_bystanders_or_act_on_plans(self):
        for text in ('*Ngân rời đi.*', '"Mình đã rời khỏi phòng rồi."', 'Tớ về nhà rồi.',
                     '"Tớ chưa rời đi."', '"Tôi đã rời đi chưa?"', '*Ngân sẽ rời đi.*', '"Mình về nhé?"'):
            with self.subTest(text=text):
                answer, after = v3_pipeline.commit_v3_npc_reply(
                    self.pack, self.state, [], {"speaker": NGAN}, text)
                moved = text in ('*Ngân rời đi.*', '"Mình đã rời khỏi phòng rồi."', 'Tớ về nhà rồi.')
                self.assertEqual(bool(answer["post_reply_moves"]), moved)
                self.assertEqual(NGAN in after["co_mat"], not moved)
                self.assertIn(BINH, after["co_mat"])
                self.assertEqual(after["entities"]["user"]["location_id"], "phong_302")

    def test_npc_to_npc_dm_is_not_sent_to_user(self):
        answer, after = v3_pipeline.commit_v3_npc_reply(
            self.pack, self.state, [], {"speaker": NGAN}, '*Ngân nhắn cho Bình.*\\n\\n> Chỉ hai đứa biết.')
        for ev in answer["events"]:
            self.assertEqual(set(ev["witnesses"]), {NGAN, BINH})
        self.assertEqual(after["active_channel"]["channel_type"], "in_person")

    def test_same_room_spoken_beat_ends_dm_even_if_model_sticks_to_texting(self):
        self.exchange('*Tôi nhắn riêng cho Ngân* "Chào"')
        msg, answer = self.exchange('*Tôi nói:* "Đến giờ rồi."',
                                    extract_fn=lambda *_: ({"delivery_state": "remote_dm"}, 0))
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
            return {"delivery_state": "remote_dm", "target_ids": [NGAN], "claims": [
                {"subject": "user", "predicate": "quê quán", "value": "DYNAMIC_ANCHOR", "evidence_quote": "DYNAMIC_ANCHOR"},
                {"subject": "user", "predicate": "đang đi", "value": "TEMPORARY", "evidence_quote": "TEMPORARY"},
            ]}, 0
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
        dec, st, _ = v3_pipeline.route_v3_turn("", "", "", self.pack, self.state, self.history,
                                               camera_location="can_tin", director_note="DIRECTOR_ONLY")
        self.assertEqual(dec["speaker"], HIEN)
        self.assertEqual(st["entities"]["user"]["location_id"], "phong_302")
        msgs = orchestrator.compile_turn(self.pack, st, self.history, dec, [], {})[0]
        self.assertIn("DIRECTOR_ONLY", msgs[2]["content"])
        self.assertNotIn("Tin riêng", msgs[1]["content"])
