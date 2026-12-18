"""Phase 5 tests: 6-axis behavioral baseline, daily life events, POV, hooks integration, metrics & eval."""

from __future__ import annotations

import copy
import re
import unittest

from rplab.domains import hooks, living_world, presence
from rplab.pipeline import logic_eval, pov, sandbox_metrics
from rplab.world import baseline
from tests.v3.test_continuity_and_k25 import make_k25_pack

ANH = "duong_ngoc_anh"
NGAN = "kim_ngan"
BINH = "nguyen_thanh_binh"


class TestBehavioralBaseline(unittest.TestCase):
    def test_infer_baseline_and_authored_override(self):
        pack = make_k25_pack()
        # Authored overrides
        card = copy.deepcopy(pack["characters"][ANH])
        card["core"]["baseline"] = {"talkative": 5, "energy": 4, "warmth": 4, "impulsive": 2, "guarded": 1, "volatile": 2}
        b = baseline.infer_baseline(card)
        self.assertEqual(b["talkative"], 5)
        self.assertEqual(b["guarded"], 1)

        # Inferred from Vietnamese keywords
        shy_card = {
            "core": {"one_liner": "Trầm tính, ít nói, kín tiếng.", "personality": ["Điềm đạm", "Lạnh nhạt"]},
            "voice": {"tone": "Kiềm chế, ít lộ cảm xúc."},
        }
        b2 = baseline.infer_baseline(shy_card)
        self.assertLessEqual(b2["talkative"], 2)
        self.assertGreaterEqual(b2["guarded"], 4)
        self.assertLessEqual(b2["impulsive"], 2)

    def test_daily_roll_determinism_decay_and_privacy(self):
        pack = make_k25_pack()
        state = presence.ensure_v3_state(pack, {})
        state["clock"] = {"mode": "calendar", "year": 2027, "month": 8, "day": 30, "hour": 10, "minute": 0}
        baseline.ensure_behavior(pack, state, ANH)
        state["entities"][ANH]["behavior"]["today"]["energy"] = 1  # drifted low

        # Advance 1 day -> deterministic across identical copies
        s_a = copy.deepcopy(state)
        s_b = copy.deepcopy(state)
        next_clk = {"mode": "calendar", "year": 2027, "month": 8, "day": 31, "hour": 9, "minute": 0}
        living_world.ensure_living_world(s_a)["enabled"] = True
        living_world.ensure_living_world(s_b)["enabled"] = True
        living_world.tick(pack, s_a, new_clock=next_clk)
        living_world.tick(pack, s_b, new_clock=next_clk)

        self.assertEqual(s_a["entities"][ANH]["behavior"], s_b["entities"][ANH]["behavior"])
        # Decayed or event-modified; any life event is private to the actor only
        for cid in (ANH, NGAN, BINH):
            evs = s_a["entities"][cid]["behavior"]["life_events"]
            for ev in evs:
                self.assertEqual(ev["known_by"], [cid])

    def test_anomalies_and_pov_never_expose_raw_numbers(self):
        pack = make_k25_pack()
        state = presence.ensure_v3_state(pack, {})
        state["clock"] = {"mode": "calendar", "year": 2027, "month": 8, "day": 30, "hour": 14, "minute": 0}
        beh = baseline.ensure_behavior(pack, state, BINH)
        beh["base"] = {"talkative": 5, "energy": 4, "warmth": 3, "impulsive": 3, "guarded": 2, "volatile": 3}
        beh["today"] = {"talkative": 2, "energy": 1, "warmth": 3, "impulsive": 3, "guarded": 2, "volatile": 3}
        beh["life_events"] = [{
            "id": "poor_sleep",
            "day": baseline._day_index(state["clock"]),
            "label": "đêm qua mất ngủ, sáng dậy hơi mệt",
            "mood": "normal",
            "known_by": [BINH],
        }]
        state["entities"][BINH]["silence_turns"] = 3

        anoms = baseline.detect_anomalies(pack, state, BINH)
        self.assertTrue(any(a["kind"] == "silence" for a in anoms))
        self.assertTrue(any(a["kind"] == "tired" for a in anoms))
        for a in anoms:
            self.assertIsNone(re.search(r"\d", a["text"]))

        # Hooks picks up baseline anomaly and warmth bonus
        state["relationships"]["edges"][NGAN][BINH]["level"] = 80
        baseline.ensure_behavior(pack, state, NGAN)["today"]["warmth"] = 5
        turn_hooks = hooks.generate_hooks(pack, state, [], scene_loc="phong_302", current_turn=6)
        self.assertTrue(any(h["kind"] == "concern" and h["actor"] == NGAN and h["toward"] == [BINH] for h in turn_hooks))

        # POV shows private life event to BINH only, never to NGAN, and contains no raw 1..5 scores
        pov_binh = pov.pov_block(pack, state, [], {}, speaker=BINH, around=["user", NGAN])
        pov_ngan = pov.pov_block(pack, state, [], {}, speaker=NGAN, around=["user", BINH])
        self.assertIn("đêm qua mất ngủ", pov_binh)
        self.assertNotIn("đêm qua mất ngủ", pov_ngan)
        self.assertNotIn("talkative", pov_binh)


class TestMetricsAndEval(unittest.TestCase):
    def test_sandbox_metrics_and_world_sim_eval_suite(self):
        pack = make_k25_pack()
        history = [
            {"turn_id": 1, "speaker": "user", "content": "Alo", "events": [{"target_ids": []}]},
            {
                "turn_id": 2,
                "speaker": NGAN,
                "content": "*Nhìn Bình.* \"Sao nay im thế?\"",
                "v3_meta": {
                    "stage1_source": "autonomous_hook",
                    "hooks": [{"id": "h1"}],
                    "law_blocks": [{"target": "can_tin"}],
                    "law_violations": [{"id": "v1"}],
                    "direction": {
                        "steps": [{"actor": NGAN, "targets": [BINH], "action_type": "react", "hook": "h1"}],
                        "applied": [],
                    },
                },
            },
        ]
        m = sandbox_metrics.session_metrics(pack, history)
        s = sandbox_metrics.summary(m)
        self.assertEqual(s["hooks_offered"], 1)
        self.assertEqual(s["hooks_used"], 1)
        self.assertEqual(s["hook_use_pct"], 100.0)
        self.assertEqual(s["law_blocks"], 1)
        self.assertEqual(s["law_violations"], 1)
        self.assertEqual(s["autonomous_turns"], 1)

        # Offline sanity check on WORLD_SIM_CASES
        self.assertGreaterEqual(len(logic_eval.WORLD_SIM_CASES), 4)
        for case in logic_eval.WORLD_SIM_CASES:
            p_case, st_case = logic_eval._fresh()
            case["pack_setup"](p_case, st_case)
            self.assertTrue(case["id"].startswith("ws_"))


if __name__ == "__main__":
    unittest.main()
