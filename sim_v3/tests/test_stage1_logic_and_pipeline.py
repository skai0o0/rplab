import json
import tempfile
import unittest
from pathlib import Path

from sim_v3 import (
    OpenRouterEmbedder,
    build_micro_context_pack,
    commit_v3_npc_reply,
    ensure_v3_state,
    normalize_vi_en,
    request_budget as rb,
    route_v3_turn,
    run_stage1,
)
from sim_v3.tests.test_continuity_and_k25 import make_k25_pack


class Stage1LogicAndPipelineTests(unittest.TestCase):
    def test_logic_llm_and_dual_stage_viewpoint_isolation_in_k25(self):
        pack = make_k25_pack()
        state = ensure_v3_state(pack, {"simulation_enabled": True, "three_request_mode": True})
        history = []

        # Mock Logic LLM (Stage 1) and Decision API (Stage 2)
        seen_stage1_payloads = []
        seen_stage2_histories = []

        def mock_extract(sys_prompt, user_json):
            rb.before_send()
            payload = json.loads(user_json)
            seen_stage1_payloads.append(payload)
            msg = payload["user_message"]
            if "thì thầm" in msg:
                return {
                    "continuity_action": "switch_state",
                    "delivery_state": "private_whisper",
                    "target_ids": ["nguyen_thanh_binh"],
                    "sub_zone": "corner",
                    "time_continuity": "sequential",
                    "action_duration_group": "micro_beat",
                    "duration_minutes": 1,
                    "events": [{"text": msg, "delivery_state": "private_whisper", "target_ids": ["nguyen_thanh_binh"]}],
                }, 0.0001
            if "Hiển á?" in msg:
                # Logic LLM sees Turn 1 & Turn 2 in User perspective -> knows we are continuing with Binh!
                return {
                    "continuity_action": "continue",
                    "delivery_state": "private_whisper",
                    "target_ids": ["nguyen_thanh_binh"],
                    "sub_zone": "corner",
                    "time_continuity": "sequential",
                    "action_duration_group": "dialogue_turn",
                    "duration_minutes": 3,
                    "events": [{"text": msg, "delivery_state": "private_whisper", "target_ids": ["nguyen_thanh_binh"]}],
                }, 0.0001
            return {
                "continuity_action": "exit_to_default",
                "delivery_state": "public_room",
                "target_ids": ["duong_ngoc_anh"],
                "sub_zone": "main_area",
                "time_continuity": "sequential",
                "action_duration_group": "dialogue_turn",
                "duration_minutes": 2,
                "events": [{"text": msg, "delivery_state": "public_room", "target_ids": ["duong_ngoc_anh"]}],
            }, 0.0001

        def mock_direct(s2_pack, s2_state, s2_hist):
            rb.before_send()
            seen_stage2_histories.append((list((s2_pack.get("characters") or {}).keys()), s2_hist))
            # Stage 2 simply returns valid decision output
            return {"speaker": "duong_ngoc_anh", "speaker_conf": 0.8, "cost": 0.0001}

        # Turn 1 + Turn 2 inside 3-request budget
        with rb.turn(limit=3) as budget:
            u1 = '*đứng ở góc với Bình, thì thầm* "Ông thích bà Ngân à?"'
            history.append({"turn_id": 1, "speaker": "user", "content": u1})
            d1, state, _ = route_v3_turn(
                "k", "d", "e", pack, state, history,
                new_user_turn=True, extract_fn=mock_extract, direct_fn=mock_direct,
            )
            self.assertEqual(d1["speaker"], "nguyen_thanh_binh")
            self.assertEqual(d1["v3_meta"]["stage2_viewers"], ["nguyen_thanh_binh"])
            b2 = '*Bình đỏ mặt nói nhỏ.* "Mình có bạn gái tên Thảo học trường khác rồi."'
            t2, state = commit_v3_npc_reply(pack, state, history, d1, b2)
            history.append(t2)
            with rb.role("writer"):
                rb.before_send()
            self.assertEqual(budget.report()["requests"], 3)

        # Turn 3: Follow-up -> Stage 1 sees Turn 2 (Thảo), Stage 2 runs ONLY on Binh's viewpoint (so Stage 2 sees Turn 2 too!)
        u3 = '"Ủa vậy ai bị đồn thích bà Ngân? Hiển á?"'
        history.append({"turn_id": 3, "speaker": "user", "content": u3})
        d3, state, _ = route_v3_turn(
            "k", "d", "e", pack, state, history,
            new_user_turn=True, extract_fn=mock_extract, direct_fn=mock_direct,
        )
        self.assertEqual(d3["speaker"], "nguyen_thanh_binh")
        self.assertEqual(d3["v3_meta"]["stage2_viewers"], ["nguyen_thanh_binh"])
        # Verify Stage 2 Director ACTUALLY saw Binh's Turn 2 reply (no blind director!)
        self.assertTrue(any("Thảo" in m["content"] for m in seen_stage2_histories[-1][1]))
        t4, state = commit_v3_npc_reply(pack, state, history, d3, '*Bình lắc đầu nhỏ.* "Chắc không phải Hiển đâu."')
        history.append(t4)

        # Turn 4: Exit to Anh (public_room) -> Stage 2 sees all 3 present NPCs, so Anh's secret filter MUST strip Thảo!
        u5 = '"Ánh ơi, chốt slide chưa?"'
        history.append({"turn_id": 5, "speaker": "user", "content": u5})
        d5, state, _ = route_v3_turn(
            "k", "d", "e", pack, state, history,
            new_user_turn=True, extract_fn=mock_extract, direct_fn=mock_direct,
        )
        self.assertEqual(d5["speaker"], "duong_ngoc_anh")
        s2_public_hist = "\n".join(m["content"] for m in seen_stage2_histories[-1][1])
        self.assertNotIn("Thảo", s2_public_hist)
        self.assertNotIn("Hiển á", s2_public_hist)

        # Micro-Context Pack for Anh MUST NOT contain Thảo either
        micro_anh = build_micro_context_pack(pack, state, history, d5)
        self.assertNotIn("Thảo", micro_anh)
        self.assertIn("[TRẠNG THÁI TƯƠNG TÁC & RANH GIỚI TIẾP NHẬN]", micro_anh)

    def test_decision_continuity_fallback_when_logic_llm_disabled(self):
        pack = make_k25_pack()
        state = ensure_v3_state(pack, {"simulation_enabled": True})
        # Put state into sticky private_whisper with Binh
        s1 = run_stage1(pack, state, [], '*ghé tai Bình thì thầm* "Này..."', use_logic_llm=False)
        state = s1["state"]
        self.assertEqual(state["interaction_frame"]["state_id"], "private_whisper")

        def mock_decision_continuity(st_dict, questions):
            self.assertIn("interaction_continuity", questions)
            return {
                "answers": {
                    "interaction_continuity": {"choice": "continue", "confidence": 0.91},
                    "interaction_state_next": {"choice": "private_whisper", "confidence": 0.88},
                    "target_continuity": {"choice": "nguyen_thanh_binh", "confidence": 0.90},
                    "time_continuity": {"choice": "sequential", "confidence": 0.85},
                    "action_duration_group": {"choice": "deep_talk", "confidence": 0.80},
                },
                "cost": 0.00005,
            }

        s2 = run_stage1(
            pack, state, [], '"Rồi hai người quen sao kể nghe coi."',
            decision_fn=mock_decision_continuity, use_logic_llm=False,
        )
        self.assertEqual(s2["stage1_source"], "decision_continuity")
        self.assertEqual(s2["events"][0]["delivery_state"], "private_whisper")
        self.assertEqual(s2["events"][0]["witnesses"], ["user", "nguyen_thanh_binh"])
        # Deep talk default_min = 8 -> clock advances +8 minutes from 14:01 to 14:09
        self.assertEqual((s2["state"]["clock"]["hour"], s2["state"]["clock"]["minute"]), (14, 9))

    def test_stage1_records_logic_error_and_route_v3_turn_cost_breakdown(self):
        pack = make_k25_pack()
        state = ensure_v3_state(pack, {"simulation_enabled": True})

        def failing_extract(sys_prompt, user_json):
            raise RuntimeError("rate limit 429")

        s1 = run_stage1(pack, state, [], '"Chào Bình!"', extract_fn=failing_extract, use_logic_llm=True)
        self.assertEqual(s1["stage1_source"], "deterministic")
        self.assertIn("RuntimeError: rate limit 429", s1["logic_error"] or "")

        def mock_post(url, headers, body, timeout):
            return {
                "data": [{"index": i, "embedding": [1.0, 0.0]} for i, _ in enumerate(body["input"])],
                "usage": {"total_tokens": 20, "cost": 0.00005},
            }

        with tempfile.TemporaryDirectory() as tmp:
            embedder = OpenRouterEmbedder(api_key="test-key", db_path=str(Path(tmp) / "c.db"), post_fn=mock_post)

            def ok_extract(sys_prompt, user_json):
                return {
                    "continuity_action": "switch_state",
                    "delivery_state": "private_whisper",
                    "target_ids": ["nguyen_thanh_binh"],
                    "events": [{"text": "này", "delivery_state": "private_whisper", "target_ids": ["nguyen_thanh_binh"]}],
                }, 0.00012

            def ok_direct(s2_pack, s2_state, s2_hist):
                return {"speaker": "nguyen_thanh_binh", "speaker_conf": 0.9, "cost": 0.00008}

            hist = [{"turn_id": 1, "speaker": "user", "content": '*thì thầm với Bình* "Này"'}]
            dec, _, total_cost = route_v3_turn(
                "k", "d", "e", pack, ensure_v3_state(pack, {"simulation_enabled": True}), hist,
                new_user_turn=True, extract_fn=ok_extract, direct_fn=ok_direct, embedder=embedder,
            )
            costs = dec["v3_meta"]["costs"]
            self.assertAlmostEqual(costs["logic"], 0.00012, places=7)
            self.assertAlmostEqual(costs["decision"], 0.00008, places=7)
            self.assertGreater(costs["embed"], 0.0)
            self.assertAlmostEqual(total_cost, costs["logic"] + costs["decision"] + costs["embed"], places=7)


if __name__ == "__main__":
    unittest.main()
