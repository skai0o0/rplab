"""Offline checks for committed state after the writer's response."""

import json
from pathlib import Path
import unittest
from unittest.mock import patch

from webui.tests.test_group_turn_commit import server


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

    def test_committed_relation_uses_directed_pairs_and_protects_world_edge(self):
        key = f"rel_shift__{self.first}__{self.second}"
        provider = FakeDecision({
            key: {"choice": "warmer", "confidence": 0.96},
            "rel_shift": {"choice": "colder", "confidence": 0.96},
        })
        history = [
            {"speaker": "user", "content": "Hai người làm xong chưa?"},
            {"speaker": self.first, "content": f"Cảm ơn @{self.second} đã giúp mình."},
        ]
        updated, info = group.update_state("", "", "", self.pack, self.state, history, decision_provider=provider)
        self.assertIn(self.first, provider.questions[key]["instructions"])
        self.assertNotIn("rel_shift", provider.questions)
        self.assertEqual(updated["relationships"]["edges"][self.first]["user"]["level"], 75)
        self.assertEqual(updated["relationships"]["edges"][self.first][self.second]["level"], 55)
        self.assertEqual(updated["relationships"]["edges"][self.second][self.first]["level"], 50)
        self.assertEqual(info["relationship_shifts"][0]["target"], self.second)

    def test_scene_updates_known_mood_and_time_without_inventing_location(self):
        provider = FakeDecision({
            f"mood__{self.first}": {"choice": "happy", "confidence": 0.9},
            f"co_mat__{self.second}": {"noul": 0.1},
            "dialogue_time_delta": {"choice": "short", "confidence": 0.9},
        })
        history = [{"speaker": group.SCENE_SPEAKER, "content": "Một lúc sau, cả hai chia tay ở cửa."}]
        updated, _ = group.update_state("", "", "", self.pack, self.state, history, decision_provider=provider)
        self.assertEqual(updated["clock"], rpformat.apply_time_delta(self.state["clock"], "short"))
        self.assertEqual(updated["entities"][self.first]["mood"], "happy")
        self.assertIsNone(updated["entities"][self.second]["location_id"])
        self.assertNotIn(self.second, updated["active_channel"]["participants"])

    def test_legacy_state_keeps_explicit_empty_presence_and_saved_edge(self):
        edge = {**self.authored_edge, "level": 81, "lock": "manual"}
        legacy = {"co_mat": [], "thoi_gian": "15:28", "relationships": {"edges": {self.first: {"user": edge}}}}
        migrated = group._ensure_v2_state(self.pack, legacy)
        self.assertEqual(migrated["co_mat"], [])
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
        with patch.object(group, "_post", return_value={"answers": {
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

    def test_explicit_replies_remain_queued_for_every_channel_member(self):
        active = list(group.cast_by_id(self.pack))
        self.state["active_channel"] = {"channel_type": "group_text", "participants": ["user", *active]}
        history = [{"speaker": "user", "content": "Mọi người ơi, mỗi người cho ý kiến nhé?"}]
        director = group.direct("", "", self.pack, self.state, history, decision_provider=FakeDecision({}))
        state, _ = group.apply_pre_render_updates("", "", self.pack, self.state, history, director)
        speaker = director["speaker"]
        replies = []
        while speaker and len(replies) < len(active):
            history.append({"speaker": speaker, "content": f"Ý kiến của {speaker}"})
            replies.append(speaker)
            state, info = group.update_state(
                "", "", "", self.pack, state, history,
                owed=state["owed"], decision_provider=FakeDecision({}),
            )
            speaker = info["next_speaker"]
            self.assertEqual(info["next_requested"], speaker is not None)
        self.assertCountEqual(replies, active)
        self.assertIsNone(speaker)

    def test_group_tag_does_not_invite_nonmember(self):
        self.state["active_channel"] = {"channel_type": "group_text", "participants": ["user", self.first]}
        history = [{"speaker": "user", "content": f"@{self.second} cho ý kiến nhé?"}]
        director = group.direct("", "", self.pack, self.state, history, decision_provider=FakeDecision({
            "speaker": {"choice": self.second, "confidence": 1.0},
        }), channel_override="group_text")
        state, _ = group.apply_pre_render_updates("", "", self.pack, self.state, history, director)
        self.assertEqual(state["active_channel"]["participants"], ["user", self.first])
        self.assertNotEqual(director["speaker"], self.second)
