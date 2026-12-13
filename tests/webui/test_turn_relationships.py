"""Offline coverage for directed relationship decisions."""

import copy
import json
from pathlib import Path
import unittest

from rplab import schemas as rpformat
from rplab.domains import relationships as turn_state


ROOT = Path(__file__).resolve().parents[2]


class TurnRelationshipTests(unittest.TestCase):
    def setUp(self):
        world = json.loads((ROOT / "samples/hoa_phuong_world.json").read_text(encoding="utf-8"))
        self.pack, _ = rpformat.load_world(world)
        self.state = copy.deepcopy(self.pack["state"])
        self.pack["relationships"]["edges"] = {}
        self.state["relationships"]["edges"]["tuan"]["user"] = {"tag": "bạn", "level": 50}
        self.state["relationships"]["edges"]["tuan"]["han"] = {"tag": "bạn học", "level": 98}
        self.state["relationships"]["edges"]["han"]["user"] = {"tag": "bạn", "level": 1}

    def test_single_speaker_questions_each_pair_and_uses_public_evidence(self):
        checks = turn_state.relationship_checks(self.pack, self.state, ["tuan"], ["user", "tuan", "han"])
        self.assertEqual({(v[0], v[1]) for v in checks.values()}, {("tuan", "user"), ("tuan", "han")})
        question = next(value[2] for value in checks.values() if value[:2] == ("tuan", "han"))
        self.assertIn("fact_init_1", question["instructions"])
        self.assertIn("câu trả lời mới nhất", question["instructions"])

    def test_scene_asks_only_npc_to_user_and_keeps_legacy_key(self):
        checks = turn_state.relationship_checks(self.pack, self.state, ["tuan", "han"], ["user", "tuan", "han"])
        self.assertEqual({v[:2] for v in checks.values()}, {("tuan", "user"), ("han", "user")})
        one = turn_state.relationship_checks(self.pack, self.state, ["tuan"], ["user", "tuan"])
        self.assertIn("rel_shift", one)

    def test_protected_edges_excluded_and_levels_bounded(self):
        self.state["relationships"]["edges"]["tuan"]["user"]["lock"] = "manual"
        checks = turn_state.relationship_checks(self.pack, self.state, ["tuan"], ["user", "tuan", "han"])
        self.assertEqual(len(checks), 1)
        key = next(iter(checks))
        effects = turn_state.apply_relationship_shifts(self.state, checks, {key: {"choice": "warmer", "confidence": 0.9}}, 0.75)
        self.assertEqual(self.state["relationships"]["edges"]["tuan"]["han"]["level"], 100)
        self.assertEqual(self.state["relationships"]["edges"]["tuan"]["user"]["level"], 50)
        self.assertEqual(effects[key]["choice"], "warmer")

    def test_malformed_and_uncertain_answers_leave_state_unchanged(self):
        checks = turn_state.relationship_checks(self.pack, self.state, ["tuan"], ["user", "tuan"])
        original = copy.deepcopy(self.state)
        for answer in (None, {}, {"choice": "warmer", "confidence": "bad"},
                       {"choice": "warmer", "confidence": 0.2}, {"choice": "tense", "confidence": 1}):
            self.assertEqual(turn_state.apply_relationship_shifts(self.state, checks, {"rel_shift": answer}, 0.75), {})
            self.assertEqual(self.state, original)

    def test_probability_allows_only_warmer_or_colder_on_eligible_edges(self):
        checks = turn_state.relationship_checks(self.pack, self.state, ["tuan"], ["user", "tuan"])
        output = turn_state.apply_relationship_shifts(self.state, checks,
            {"rel_shift": {"choice": "warmer", "confidence": 0.50, "probabilities": {"warmer": 0.72}}},
            0.65, probability=0.70)
        self.assertEqual(output["rel_shift"]["level"], 55)
        self.state["relationships"]["edges"]["tuan"]["user"]["lock"] = "manual"
        output = turn_state.apply_relationship_shifts(self.state, checks,
            {"rel_shift": {"choice": "colder", "confidence": 0.90}}, 0.65, probability=0.70)
        self.assertEqual(output, {})


if __name__ == "__main__":
    unittest.main()
