"""Offline checks for loading an old state and reading Decision answers."""

import json
from pathlib import Path
import unittest
from unittest.mock import patch

from web import server


from rplab.providers import decisions
from rplab.world.state import normalize_state

group = server.group
rpformat = server.rpformat


class FakeDecision:
    def __init__(self, answers):
        self.answers = answers

    def ask(self, state, questions):
        self.questions = questions
        return {"answers": self.answers, "cost": 0, "secs": 0, "model": "fake"}


class PostRenderTests(unittest.TestCase):
    def setUp(self):
        sample = Path(__file__).resolve().parents[2] / "samples" / "dai_hoc_ben_nghe_world.json"
        self.pack, _ = rpformat.load_world(json.loads(sample.read_text(encoding="utf-8")))
        self.first, self.second = list(group.cast_by_id(self.pack))[:2]
        self.authored_edge = {
            "tag": "chị em", "level": 75, "default": {"self": "chị", "call": "em"},
        }
        self.pack["relationships"]["edges"] = {self.first: {"user": self.authored_edge}}
        self.state = rpformat.bootstrap_session(self.pack)
        user_loc = self.state["entities"]["user"]["location_id"]
        self.state["entities"][self.first]["location_id"] = user_loc
        self.state["entities"][self.second]["location_id"] = user_loc
        self.state["active_channel"]["participants"] = ["user", self.first, self.second]

    def test_legacy_state_keeps_explicit_empty_presence_and_saved_edge(self):
        edge = {**self.authored_edge, "level": 81, "lock": "manual"}
        legacy = {"co_mat": [], "thoi_gian": "15:28", "relationships": {"edges": {self.first: {"user": edge}}}}
        migrated = normalize_state(self.pack, legacy)
        self.assertEqual(rpformat.co_located_npcs(self.pack, migrated), [])
        self.assertNotIn("co_mat", migrated)
        self.assertNotIn("thoi_gian", migrated)
        self.assertEqual(migrated["active_channel"]["participants"], ["user"])
        self.assertEqual((migrated["clock"]["hour"], migrated["clock"]["minute"]), (15, 28))
        self.assertEqual(migrated["relationships"]["edges"][self.first]["user"], edge)

    def test_decision_keeps_valid_sensors_and_ignores_unknown_ids(self):
        questions = {
            "speaker": {"type": "choice", "criteria": {self.first: "Valid"}},
            "vibe": {"type": "choice", "criteria": {"lively": "Valid"}},
            "present": {"type": "noul"},
            "tension": {"type": "score", "criteria": group.TENSION},
        }
        with patch.object(decisions, "_post", return_value={"answers": {
            "speaker": {"choice": "unknown", "confidence": 1},
            "vibe": {"choice": "lively", "confidence": 0.8, "probabilities": {"lively": 0.91, "other": 0.09}},
            "present": {"noul": "not a probability"},
            "tension": {"score": 3},
            "unrequested": {"noul": 1},
        }}):
            answers = group.DecisionProvider("").ask({}, questions)["answers"]
        self.assertEqual(answers, {
            "vibe": {"choice": "lively", "confidence": 0.8, "probabilities": {"lively": 0.91}},
            "tension": {"score": 3.0},
        })
