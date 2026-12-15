import copy
import os
import tempfile
import unittest

from rplab.domains import location_tracker, presence
from rplab.epistemic import memory, scenes
from rplab.epistemic.embeddings import HybridRetriever
from rplab.pipeline import orchestrator as turn_pipeline, v3_pipeline
from rplab.storage import db, timeline
from tests.v3.test_continuity_and_k25 import make_k25_pack


class TestLongPlayWorldAndDirector(unittest.TestCase):
    def test_scene_capsules_and_arcs_strictly_witness_isolated(self):
        pack = make_k25_pack()
        state = presence.ensure_v3_state(pack, {"simulation_enabled": True})
        state["entities"]["duong_ngoc_anh"]["location_id"] = "phong_302"
        state["entities"]["kim_ngan"]["location_id"] = "can_tin"
        state["entities"]["nguyen_thanh_binh"]["location_id"] = "can_tin"

        history = [
            {
                "turn_id": 1,
                "speaker": "user",
                "content": "Ngọc Ánh, đây là mật khẩu két sắt 9988.",
                "witnesses": ["user", "duong_ngoc_anh"],
                "events": [
                    {
                        "text": "Mật khẩu két sắt 9988.",
                        "delivery_state": "private_whisper",
                        "witnesses": ["user", "duong_ngoc_anh"],
                        "location_id": "phong_302",
                        "clock": {"mode": "calendar", "year": 2026, "month": 10, "day": 17, "hour": 14, "minute": 10},
                    }
                ],
            },
            {
                "turn_id": 2,
                "speaker": "duong_ngoc_anh",
                "content": "*Ánh gật đầu.* Tao nhớ kỹ rồi.",
                "witnesses": ["user", "duong_ngoc_anh"],
                "events": [
                    {
                        "text": "Tao nhớ kỹ rồi.",
                        "delivery_state": "private_whisper",
                        "witnesses": ["user", "duong_ngoc_anh"],
                        "location_id": "phong_302",
                        "clock": {"mode": "calendar", "year": 2026, "month": 10, "day": 17, "hour": 14, "minute": 12},
                    }
                ],
            },
            {
                "turn_id": 3,
                "speaker": "user",
                "content": "Mọi người ăn cơm căn tin đi.",
                "witnesses": ["user", "kim_ngan", "nguyen_thanh_binh"],
                "events": [
                    {
                        "text": "Mọi người ăn cơm căn tin đi.",
                        "delivery_state": "public_room",
                        "witnesses": ["user", "kim_ngan", "nguyen_thanh_binh"],
                        "location_id": "can_tin",
                        "clock": {"mode": "calendar", "year": 2026, "month": 10, "day": 17, "hour": 15, "minute": 0},
                    }
                ],
            },
        ]

        res = scenes.consolidate_scene_deterministic(pack, state, history, end_index=len(history), reason="auto")
        self.assertEqual(res["summarized_upto"], 3)
        self.assertEqual(len(state["scene_capsules"]), 2)

        # Force archival of oldest capsule into arc_summaries
        for idx in range(5):
            state["scene_capsules"].append({
                "scene_id": f"pad_{idx}",
                "start_turn": 10 + idx,
                "end_turn": 10 + idx,
                "time_start": "16:00",
                "time_end": "16:05",
                "location_id": "can_tin",
                "location_name": "Căn Tin Khu B",
                "witnesses": ["user", "kim_ngan"],
                "summary": f"Cảnh công khai {idx}",
            })
        while len(state["scene_capsules"]) > scenes.MAX_SCENE_CAPSULES:
            old = state["scene_capsules"].pop(0)
            scenes._fold_capsule_into_arc(pack, state, old)

        # Scoped projection for kim_ngan MUST NOT contain "9988" anywhere
        ngan_state = v3_pipeline.scoped_state_for_viewers(pack, state, ["kim_ngan"])
        self.assertFalse(any("9988" in str(c) for c in ngan_state["scene_capsules"]))
        self.assertFalse(any("9988" in str(a) for a in ngan_state["arc_summaries"]))

        # Scoped projection for duong_ngoc_anh MUST retain the secret capsule/arc
        anh_state = v3_pipeline.scoped_state_for_viewers(pack, state, ["duong_ngoc_anh"])
        self.assertTrue(
            any("9988" in str(c) for c in anh_state["scene_capsules"])
            or any("9988" in str(a) for a in anh_state["arc_summaries"])
        )

        # Zone 2 compiled for duong_ngoc_anh contains her witnessed arc/capsule; kim_ngan does not
        msgs_anh, _, _, _, _ = turn_pipeline.compile_turn(
            pack, state, history + [{"turn_id": 4, "speaker": "user", "content": "Ánh ơi", "witnesses": ["user", "duong_ngoc_anh"]}],
            {"speaker": "duong_ngoc_anh", "turn_type_label": "Thoại", "lore_used": [], "active_modules": []},
            [], {},
        )
        msgs_ngan, _, _, _, _ = turn_pipeline.compile_turn(
            pack, state, history + [{"turn_id": 4, "speaker": "user", "content": "Ngân ơi", "witnesses": ["user", "kim_ngan"]}],
            {"speaker": "kim_ngan", "turn_type_label": "Thoại", "lore_used": [], "active_modules": []},
            [], {},
        )
        self.assertIn("9988", msgs_anh[1]["content"])
        self.assertNotIn("9988", msgs_ngan[1]["content"])

    def test_memory_lifecycle_expiry_and_secret_safety(self):
        pack = make_k25_pack()
        state = presence.ensure_v3_state(pack, {
            "clock": {"mode": "calendar", "year": 2026, "month": 10, "day": 17, "hour": 16, "minute": 0},
            "claims": [
                {
                    "subject": "user", "predicate": "trạng thái", "value": "cũ",
                    "source_actor": "user", "witnesses": ["all"], "turn_id": 2,
                    "clock": {"mode": "calendar", "year": 2026, "month": 10, "day": 17, "hour": 14, "minute": 0},
                },
                {
                    "subject": "user", "predicate": "trạng thái", "value": "mới",
                    "source_actor": "user", "witnesses": ["all"], "turn_id": 40,
                    "clock": {"mode": "calendar", "year": 2026, "month": 10, "day": 17, "hour": 15, "minute": 55},
                },
                {
                    "subject": "user", "predicate": "nói tạm biệt", "value": "Hiển và Bình",
                    "source_actor": "user", "witnesses": ["all"], "turn_id": 5,
                    "clock": {"mode": "calendar", "year": 2026, "month": 10, "day": 17, "hour": 14, "minute": 5},
                },
            ],
            "agenda": [
                {
                    "text": "Hẹn uống nước lát nữa", "status": "planned", "witnesses": ["all"], "turn_id": 4,
                    "created_clock": {"mode": "calendar", "year": 2026, "month": 10, "day": 17, "hour": 14, "minute": 5},
                },
                {
                    "text": "Nộp bài vào ngày mai", "status": "planned", "witnesses": ["all"], "turn_id": 4,
                    "created_clock": {"mode": "calendar", "year": 2026, "month": 10, "day": 17, "hour": 14, "minute": 5},
                    "due_clock": {"mode": "calendar", "year": 2026, "month": 10, "day": 18, "hour": 9, "minute": 0},
                },
            ],
            "hard_memory": [
                {
                    "id": "fact_init_hien_canteen",
                    "text": "Minh Hiển vừa xuống căn tin khu B mua nước.",
                    "entities": ["nguyen_minh_hien"],
                    "known_by": ["all"],
                    "status": "active",
                    "time": "lúc mở đầu",
                },
                {
                    "id": "secret_kim_ngan_1",
                    "text": "Kim Ngân giấu hợp đồng bí mật trong cặp.",
                    "known_by": ["kim_ngan"],
                    "status": "secret",
                    "keywords": ["hợp đồng"],
                    "reveal_when": "khi bị hỏi về hợp đồng",
                },
            ],
        })

        lc = scenes.expire_stale_memory(pack, state, current_turn=42, closed_scene=True)
        self.assertEqual(lc["superseded_claims"], 1)
        self.assertGreaterEqual(lc["expired_claims"], 1)
        self.assertEqual(lc["expired_agenda"], 1)
        self.assertEqual(lc["superseded_init_facts"], 1)

        self.assertEqual(state["claims"][0]["status"], "superseded")
        self.assertNotIn("status", state["claims"][1])
        self.assertEqual(state["claims"][2]["status"], "expired")
        self.assertEqual(state["agenda"][0]["status"], "expired")
        self.assertEqual(state["agenda"][1]["status"], "planned")
        self.assertEqual(state["hard_memory"][0]["status"], "superseded")
        self.assertEqual(state["hard_memory"][1]["status"], "secret")

    def test_collective_departure_moves_entire_group(self):
        pack = make_k25_pack()
        state = presence.ensure_v3_state(pack, {"simulation_enabled": True})
        for cid in ("user", "duong_ngoc_anh", "kim_ngan"):
            state["entities"][cid]["location_id"] = "phong_302"

        text = "*Trời đã muộn, cả đám thu dọn đồ ra về.* \"Thôi giải tán nha.\""
        moves = location_tracker.extract_chat_movements(pack, state, text, actor_id="user")
        moved_ids = {m["actor_id"] for m in moves if m.get("transition") == "depart_unspecified"}
        self.assertTrue({"user", "duong_ngoc_anh", "kim_ngan"}.issubset(moved_ids))

        location_tracker.apply_tracked_movements(pack, state, moves, clock=state["clock"])
        self.assertNotEqual(state["entities"]["user"]["location_id"], "phong_302")
        self.assertNotEqual(state["entities"]["duong_ngoc_anh"]["location_id"], "phong_302")
        self.assertNotEqual(state["entities"]["kim_ngan"]["location_id"], "phong_302")

    def test_rag_dedup_timestamp_secret_gating_and_zone4_budget(self):
        pack = make_k25_pack()
        # Inject realistic bulky character sheet so we verify compact budget works under load
        pack["characters"]["duong_ngoc_anh"]["core"]["character_sheet"] = "Chi tiết hồ sơ. " * 250
        state = presence.ensure_v3_state(pack, {
            "simulation_enabled": True,
            "summarized_upto": 12,
            "scene_capsules": [
                {
                    "scene_id": "sc_1", "start_turn": 1, "end_turn": 12,
                    "time_start": "14:00", "time_end": "14:40",
                    "location_id": "phong_302", "location_name": "Phòng Học Nhóm 302",
                    "witnesses": ["user", "duong_ngoc_anh"],
                    "summary": "Nhóm bàn xong dàn ý đồ án.",
                }
            ],
            "claims": [
                {
                    "subject": "user", "predicate": "nói tạm biệt", "value": "Ngân",
                    "source_actor": "user", "witnesses": ["all"], "turn_id": 20,
                    "clock": {"mode": "calendar", "year": 2026, "month": 10, "day": 17, "hour": 17, "minute": 10},
                },
            ],
            "hard_memory": [
                {
                    "id": "sec_hidden", "text": "Ánh từng làm mất chìa khóa kho.",
                    "known_by": ["duong_ngoc_anh"], "status": "secret",
                    "keywords": ["chìa khóa"], "reveal_when": "khi nhắc tới kho đồ",
                }
            ],
        })
        history = [
            {
                "turn_id": i,
                "speaker": "user" if i % 2 == 1 else "duong_ngoc_anh",
                "content": f"Lượt #{i} thảo luận phần đồ án số {i} rất kỹ.",
                "witnesses": ["user", "duong_ngoc_anh"],
                "events": [{"text": f"Thảo luận đồ án {i}", "witnesses": ["user", "duong_ngoc_anh"], "clock": state["clock"]}],
            }
            for i in range(1, 22)
        ]

        # 1. Exclude structured_claim with turn_id in Zone 3 window
        items = memory.collect_searchable_items(pack, state, history)
        recalled = HybridRetriever.retrieve_memories(
            "tạm biệt Ngân", items, ["duong_ngoc_anh"], exclude_turn_ids={20}, top_k=5,
        )
        self.assertFalse(any(r.get("tier") == "structured_claim" and r.get("turn_id") == 20 for r in recalled))

        # 2. Irrelevant secret suppressed; Zone 2 populated; Zone 4 compact
        msgs, _, _, _, _ = turn_pipeline.compile_turn(
            pack, state, history,
            {"speaker": "duong_ngoc_anh", "turn_type_label": "Thoại", "lore_used": [], "active_modules": []},
            [], {},
        )
        z2_txt = msgs[1]["content"]
        z4_txt = msgs[2]["content"]
        self.assertIn("[TÓM TẮT CÁC CẢNH ĐÃ CHỨNG KIẾN]", z2_txt)
        self.assertIn("Nhóm bàn xong dàn ý đồ án", z2_txt)
        # V2 behaviour: a secret stays with its holder, tagged with when it may come out.
        self.assertIn("[BÍ MẬT CHƯA LỘ — chỉ lộ khi: khi nhắc tới kho đồ] Ánh từng làm mất chìa khóa kho", z4_txt)
        # V2 layout keeps the full character sheet (up to 2500 chars of extras); the V4 layout is compact.
        # +200 for the speaker's POV block (pov.py: who is around and what she makes of each of them).
        self.assertLessEqual(len(z4_txt) / 3.5, 2400)
        msgs_v4, _, _, _, _ = turn_pipeline.compile_turn(
            pack, state, history,
            {"speaker": "duong_ngoc_anh", "turn_type_label": "Thoại", "lore_used": [], "active_modules": []},
            [], {"writer_layout": "v4"},
        )
        self.assertLessEqual(len(msgs_v4[2]["content"]) / 3.5, 1550)  # +POV block (pov.py)

        # 3. Triggered secret appears + RAG timestamps appear
        history.append({
            "turn_id": 22, "speaker": "user", "content": "Ánh nhớ vụ chìa khóa kho đồ hồi xưa không?",
            "witnesses": ["user", "duong_ngoc_anh"],
            "events": [{"text": "Ánh nhớ vụ chìa khóa kho đồ hồi xưa không?", "witnesses": ["user", "duong_ngoc_anh"], "clock": state["clock"]}],
        })
        msgs_trig, _, _, _, _ = turn_pipeline.compile_turn(
            pack, state, history,
            {"speaker": "duong_ngoc_anh", "turn_type_label": "Thoại", "lore_used": [], "active_modules": []},
            [], {},
        )
        self.assertIn("mất chìa khóa kho", msgs_trig[2]["content"])

    def test_god_mode_director_note_camera_and_event_injection(self):
        pack = make_k25_pack()
        state = presence.ensure_v3_state(pack, {"simulation_enabled": True})
        state["simulation_enabled"] = True
        state["simulation_revision"] = 0
        state["entities"]["user"]["location_id"] = "phong_302"
        state["entities"]["duong_ngoc_anh"]["location_id"] = "phong_302"
        state["entities"]["kim_ngan"]["location_id"] = "can_tin"
        state["entities"]["nguyen_minh_hien"]["location_id"] = "can_tin"

        # 1. God Mode time_skip + physical_state + next_morning
        new_st, _ = timeline.apply_god_edit(pack, state, {
            "actor_id": "duong_ngoc_anh",
            "physical_state": {"trang_phuc": "áo khoác mỏng"},
            "time_skip_minutes": 45,
        })
        self.assertEqual(new_st["entities"]["duong_ngoc_anh"]["physical_state"]["trang_phuc"], "áo khoác mỏng")
        self.assertEqual(new_st["clock"]["hour"], 14)
        self.assertEqual(new_st["clock"]["minute"], 45)
        new_st2, _ = timeline.apply_god_edit(pack, new_st, {"actor_id": "duong_ngoc_anh", "physical_state": {"trang_phuc": ""}})
        self.assertNotIn("trang_phuc", new_st2["entities"]["duong_ngoc_anh"]["physical_state"])

        # 2. camera_location & director_note isolation
        hist = [{"turn_id": 1, "speaker": "user", "content": "Ở căn tin, Ngân nhìn Hiển."}]
        dec, routed_st, _ = v3_pipeline.route_v3_turn(
            "", "", "", pack, copy.deepcopy(state), hist,
            new_user_turn=True, options={"use_logic_llm": False},
            camera_location="can_tin",
            director_note="Ngân đang hơi cáu chuyện trễ giờ.",
        )
        self.assertEqual(routed_st["entities"]["user"]["location_id"], "phong_302")
        self.assertIn(dec["speaker"], ("kim_ngan", "nguyen_minh_hien"))
        self.assertEqual(dec["v3_meta"]["active_frame"]["location_id"], "can_tin")
        msgs, _, _, _, _ = turn_pipeline.compile_turn(pack, routed_st, hist, dec, [], {})
        self.assertIn("[CHỈ ĐẠO ĐẠO DIỄN LƯỢT NÀY", msgs[2]["content"])
        self.assertNotIn("Ngân đang hơi cáu", str(hist))

        # 3. DB timeline close_scene + inject_simulation_event witness scoping
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "test.db")
            db.upsert_session("s_god", "group", "Test God", pack, state, hist, db_path=db_path)
            ev_res = db.inject_simulation_event(
                "s_god", 0, "can_tin", "Chuông báo cháy căn tin vang lên!", db_path=db_path,
            )
            self.assertEqual(set(ev_res["event"]["witnesses"]), {"kim_ngan", "nguyen_minh_hien"})
            self.assertNotIn("user", ev_res["event"]["witnesses"])
            self.assertNotIn("duong_ngoc_anh", ev_res["event"]["witnesses"])

            closed = db.timeline_action("s_god", 1, "close_scene", db_path=db_path)
            self.assertGreaterEqual(len(closed["state"].get("scene_capsules") or []), 1)
            self.assertEqual(closed["state"]["simulation_revision"], 2)


if __name__ == "__main__":
    unittest.main()
