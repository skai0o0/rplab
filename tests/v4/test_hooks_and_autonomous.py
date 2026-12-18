"""Phase 2 & 3 tests: Deterministic hooks, NPC<->NPC commitments, autonomous Continue, and Offscreen."""

from __future__ import annotations

import copy
import json
import unittest

from rplab.domains import hooks, living_world, presence
from rplab.pipeline import director, offscreen, stage1_logic, v3_pipeline
from rplab.schemas import world as world_schema
from rplab.world import commitments
from tests.v3.test_continuity_and_k25 import make_k25_pack

ANH = "duong_ngoc_anh"
NGAN = "kim_ngan"
BINH = "nguyen_thanh_binh"
HIEN = "nguyen_minh_hien"


class TestHooksEngine(unittest.TestCase):
    def test_all_hook_sources_and_cooldown(self):
        pack = make_k25_pack()
        pack["cast"][0]["goal"] = "Chốt lịch họp với Ngân tại Phòng 302"
        pack["cast"][1]["schedule_hint"] = {"afternoon": "can_tin"}
        state = presence.ensure_v3_state(pack, world_schema.bootstrap_session(pack))
        state["clock"] = {"mode": "calendar", "year": 2027, "month": 8, "day": 30, "hour": 12, "minute": 40}

        # Setup concern (Binh sad + silent, Ngan close to Binh), tension (Anh <-> Binh), gossip, open_thread, law_violation
        state["entities"][BINH]["mood"] = "sad"
        state["entities"][BINH]["silence_turns"] = 5
        state["relationships"]["edges"][NGAN][BINH]["level"] = 85
        state["relationships"]["edges"][NGAN][BINH]["friction"] = 10
        state["relationships"]["edges"][ANH][BINH]["friction"] = 72
        state["relationships"]["edges"][NGAN][ANH]["level"] = 80
        state["entities"][ANH]["social_roles"] = ["guard"]
        state["law_violations"] = [{
            "id": "v1", "rule_id": "curfew", "label": "Giới nghiêm", "actor_id": BINH,
            "kind": "curfew", "location_id": "phong_302", "enforcers": ["guard"],
            "witnesses": [ANH, BINH], "status": "open",
        }]
        atoms = [
            {
                "atom_id": "a1", "turn_id": 2, "source_hash": "h1", "kind": "fact",
                "actor": BINH, "summary": "Bình lén cất thư tay vào cặp", "importance": 3,
                "witnesses": [NGAN, BINH], "clock": state["clock"],
            },
            {
                "atom_id": "a2", "turn_id": 3, "source_hash": "h2", "kind": "promise",
                "actor": NGAN, "summary": "Ngân hứa gửi bản thảo cho Ánh", "importance": 4,
                "witnesses": [NGAN, ANH], "clock": state["clock"],
            },
        ]

        # Generate unlimited hooks first to confirm every source fires properly
        all_hooks = hooks.generate_hooks(pack, state, [], scene_loc="phong_302", atoms=atoms, current_turn=6, limit=20)
        kinds = {h["kind"] for h in all_hooks}
        self.assertIn("law_violation", kinds)
        self.assertIn("schedule", kinds)
        self.assertIn("concern", kinds)
        self.assertIn("tension", kinds)
        self.assertIn("gossip", kinds)
        self.assertIn("open_thread", kinds)
        self.assertIn("goal", kinds)

        # Epistemic check: gossip never tells someone who already witnessed it
        gossip_h = [h for h in all_hooks if h["kind"] == "gossip"]
        self.assertTrue(all(h["actor"] == NGAN and h["toward"] == [ANH] for h in gossip_h))

        # Top 3 limit + cooldown gating
        top3 = hooks.generate_hooks(pack, state, [], scene_loc="phong_302", atoms=atoms, current_turn=6, limit=3)
        self.assertEqual(len(top3), 3)
        hooks.mark_used(state, top3[0]["key"], 6)
        next_run = hooks.generate_hooks(pack, state, [], scene_loc="phong_302", atoms=atoms, current_turn=7, limit=3)
        self.assertFalse(any(h["key"] == top3[0]["key"] for h in next_run))
        later_run = hooks.generate_hooks(pack, state, [], scene_loc="phong_302", atoms=atoms, current_turn=11, limit=3)
        self.assertTrue(any(h["key"] == top3[0]["key"] for h in later_run))

    def test_director_parses_and_marks_hook_used(self):
        pack = make_k25_pack()
        state = presence.ensure_v3_state(pack, world_schema.bootstrap_session(pack))
        state["entities"][BINH]["mood"] = "sad"
        state["relationships"]["edges"][NGAN][BINH]["level"] = 85
        turn_hooks = hooks.generate_hooks(pack, state, [], scene_loc="phong_302", current_turn=5)
        concern_h = next(h for h in turn_hooks if h["kind"] == "concern")

        stage1 = {
            "events": [{"actor_id": "user", "delivery_state": "public_room", "witnesses": ["user", ANH, NGAN, BINH], "text": "..."}],
            "scene_location_id": "phong_302",
        }
        raw_dir = {
            "world_events": [],
            "steps": [
                {
                    "step_id": 1, "actor": concern_h["actor"], "location": "phong_302", "via": "in_person",
                    "targets": [BINH], "mode": "speak", "action_type": "react", "then_go": None, "with": [],
                    "hook": concern_h["id"],
                },
                {
                    "step_id": 2, "actor": ANH, "location": "phong_302", "via": "in_person",
                    "targets": [BINH], "mode": "speak", "action_type": "react", "then_go": None, "with": [],
                    "hook": concern_h["id"],  # duplicate / wrong actor -> dropped hook ref
                },
            ],
        }
        plan = director.parse(raw_dir, pack, state, stage1, hooks=turn_hooks)
        self.assertEqual(plan["steps"][0]["hook"], concern_h["id"])
        self.assertNotIn("hook", plan["steps"][1])
        self.assertTrue(any("hook" in d for d in plan["dropped"]))
        note = director.writer_note(pack, state, concern_h["actor"], plan["steps"][0])
        self.assertIn("Bối cảnh thúc đẩy", note)


class TestNpcCommitments(unittest.TestCase):
    def test_npc_to_npc_commitment_epistemic_isolation(self):
        pack = make_k25_pack()
        state = presence.ensure_v3_state(pack, world_schema.bootstrap_session(pack))
        item = commitments.add_npc_commitment(
            state, pack,
            owner=BINH, requester=NGAN, task="Mang bản in qua thư viện",
            witnesses=[NGAN, BINH], turn_id=4,
        )
        self.assertIsNotNone(item)
        # User did not witness -> hidden when user-only, visible to Logic when BINH is present
        self.assertEqual(commitments.logic_payload(state, []), [])
        self.assertEqual(len(commitments.logic_payload(state, [], present_ids=[BINH])), 1)
        self.assertEqual(commitments.writer_block(pack, state, ANH, current_turn=5), "")
        self.assertIn("Mang bản in", commitments.writer_block(pack, state, BINH, current_turn=5))

        # Also test Logic op 'new' with NPC->NPC
        events = [{"text": '"Bình lát mua nước cho Ngân nha"', "witnesses": [NGAN, BINH]}]
        applied = commitments.apply_logic(
            state, pack,
            [{"op": "new", "owner": BINH, "for": NGAN, "task": "Mua nước cho Ngân", "evidence_quote": "Bình lát mua nước cho Ngân"}],
            user_text='"Bình lát mua nước cho Ngân nha"', events=events, history=[], turn_id=5, clock=state["clock"],
        )
        self.assertEqual(len(applied["changes"]), 1)
        self.assertNotIn("user", commitments.open_items(state)[-1]["witnesses"])


class TestAutonomousContinueAndOffscreen(unittest.TestCase):
    def test_autonomous_continue_advances_clock_and_plays_hook(self):
        pack = make_k25_pack()
        state = presence.ensure_v3_state(pack, world_schema.bootstrap_session(pack))
        state["entities"][BINH]["mood"] = "anxious"
        state["entities"][BINH]["silence_turns"] = 5
        state["relationships"]["edges"][NGAN][BINH]["level"] = 88
        state["relationships"]["edges"][NGAN][BINH]["friction"] = 5
        history = [
            {"turn_id": 1, "speaker": "user", "content": "*Tôi ngồi đọc tài liệu.*", "delivery_state": "public_room", "witnesses": ["user", ANH, NGAN, BINH]},
        ]
        before_min = living_world.clock_minutes(state["clock"])

        logic_called = {"n": 0}
        def ext_fail(*_a, **_kw):
            logic_called["n"] += 1
            return {}, 0.0

        dec, next_state, _ = v3_pipeline.route_v3_turn(
            "", "d", "l", pack, state, history,
            source="continue", new_user_turn=False, extract_fn=ext_fail,
            direct_fn=lambda p, s, h: {"speaker_probs": {}},
        )
        after_min = living_world.clock_minutes(next_state["clock"])
        self.assertEqual(logic_called["n"], 0)
        self.assertEqual(after_min - before_min, v3_pipeline.AUTONOMOUS_STEP_MIN)
        self.assertEqual(dec["v3_meta"]["stage1_source"], "autonomous_hook")
        self.assertEqual(dec["speaker"], NGAN)
        self.assertEqual(dec["reaction_toward"], BINH)

    def test_offscreen_entry_candidates_and_together_memories(self):
        pack = make_k25_pack()
        state = presence.ensure_v3_state(pack, world_schema.bootstrap_session(pack))
        state["entities"][HIEN]["location_id"] = "can_tin"
        state["entities"][NGAN]["location_id"] = "can_tin"
        state["entities"][BINH]["mood"] = "sad"  # at phong_302 with user
        state["relationships"]["edges"][NGAN][BINH]["level"] = 82

        # NGAN has close bond with anomalous BINH -> allowed entry; HIEN has no reason -> not allowed
        cands = offscreen.entry_candidates(pack, state)
        self.assertIn(NGAN, cands)
        self.assertNotIn(HIEN, cands)

        _, req_json = offscreen.build_request(pack, state, [])
        req = json.loads(req_json)
        self.assertEqual(req["allow_entry_actors"], [NGAN])

        before_lvl = state["relationships"]["edges"][NGAN][HIEN]["level"]
        offscreen.apply(pack, state, {
            "clock": state["clock"],
            "updates": [
                {"id": HIEN, "doing": "Đi tới phòng 302 không lý do", "continues": False, "location_id": "phong_302"},
                {"id": NGAN, "doing": "Lên phòng 302 hỏi thăm Bình", "continues": False, "location_id": "phong_302"},
            ],
            "together": [
                {
                    "actors": [NGAN, HIEN],
                    "location_id": "can_tin",
                    "event": "Ngân và Hiển cùng uống cà phê bàn chuyện nhóm",
                    "bond_dir": "up",
                }
            ],
        })
        # HIEN blocked from entering user_loc; NGAN allowed
        self.assertEqual(state["entities"][HIEN]["location_id"], "can_tin")
        self.assertEqual(state["entities"][NGAN]["location_id"], "phong_302")
        # Together adjusted bond and wrote witness-scoped memory (user not in known_by)
        self.assertEqual(state["relationships"]["edges"][NGAN][HIEN]["level"], before_lvl + 3)
        self.assertEqual(len(state["offscreen"]["memories"]), 1)
        self.assertEqual(set(state["offscreen"]["memories"][0]["witnesses"]), {NGAN, HIEN})
        self.assertNotIn("user", state["offscreen"]["memories"][0]["witnesses"])

    def test_user_independent_side_scenes_survive_player_move(self):
        pack = make_k25_pack()
        state = presence.ensure_v3_state(pack, world_schema.bootstrap_session(pack))
        state["side_scenes"] = [{"participants": [ANH, NGAN], "location_id": "phong_302", "state_id": "subgroup_aside"}]
        # Player moves to can_tin; ANH and NGAN stay at phong_302
        state["entities"]["user"]["location_id"] = "can_tin"
        director.update_side_scenes(state, None)
        self.assertEqual(len(presence.live_side_scenes(state)), 1)
        self.assertEqual(presence.side_scene_partners(state, ANH), [NGAN])


if __name__ == "__main__":
    unittest.main()
