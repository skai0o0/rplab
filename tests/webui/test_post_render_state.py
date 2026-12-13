"""Offline checks for committed state after the writer's response."""

import json
from pathlib import Path
import unittest
from unittest.mock import patch

from tests.webui.test_group_turn_commit import server


from rplab.providers import decisions
from rplab.pipeline import legacy_v2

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

    def update(self, passage, answers=None, *, prior=(), model="", key="", speaker=None, **kw):
        provider = FakeDecision(answers or {})
        history = [*prior, {"speaker": speaker or self.first, "content": passage}]
        updated, info = group.update_state(key, "", model, self.pack, self.state, history,
                                           decision_provider=provider, **kw)
        return updated, info, provider.questions

    def test_clock_uses_probabilities_for_substantive_reply_but_not_chain_or_short_ack(self):
        passage = "Tôi đã xem bản ghi và có thể giải thích vì sao lịch thay đổi."
        answers = {"dialogue_time_delta": {"choice": "dialogue", "confidence": 0.28,
                                            "probabilities": {"dialogue": 0.46, "instant": 0.48, "brief": 0.06}}}
        updated, info, _ = self.update(passage, answers)
        self.assertEqual(updated["clock"], rpformat.apply_time_delta(self.state["clock"], "dialogue"))
        self.assertEqual(info["dialogue_time_reason"], "non_instant_probability")
        for content, source in ((passage, "npc_chain"), ("Ừ.", "user"), ("", "user")):
            self.assertEqual(self.update(content, answers, turn_source=source)[0]["clock"], self.state["clock"])
        prior = [{"speaker": self.second, "content": "Tôi đang xem tiếp."}]
        self.assertEqual(self.update(passage, answers, prior=prior, turn_source="user")[1]["dialogue_time_delta"], "dialogue")

    def test_clock_floor_requires_signal_and_ambiguous_long_jump_becomes_one_minute(self):
        passage = "Cả nhóm nói thêm về lịch họp, ai nấy đều đưa ý kiến."
        for answer, bucket in (({"choice": "instant", "confidence": 0.2, "probabilities": {"dialogue": 0.45, "instant": 0.44}}, "dialogue"),
                               ({"choice": "short", "confidence": 0.25, "probabilities": {"short": 0.48}}, "dialogue"),
                               ({"choice": "short", "confidence": 0.25, "probabilities": {"short": 0.83}}, "short"),
                               ({"choice": "dialogue", "confidence": "bad", "probabilities": {"dialogue": 2}}, "instant"),
                               ({}, "instant")):
            with self.subTest(answer=answer):
                self.assertEqual(self.update(passage, {"dialogue_time_delta": answer})[1]["dialogue_time_delta"], bucket)

    def test_explicit_npc_arrival_changes_mapped_location_not_player(self):
        self.state["locations"]["workshop"] = {"name": "Xưởng mộc", "parent": None, "travel_min": 9}
        name = group.cast_by_id(self.pack)[self.first]["name"]
        key = f"location_after__{self.first}"
        updated, info, questions = self.update(f"{name} đứng dậy, bước vào xưởng mộc.", {
            key: {"choice": "workshop", "confidence": 0.83}, f"co_mat__{self.first}": {"noul": 0.97},
        })
        self.assertIn(key, questions)
        self.assertEqual(info["location_updates"], {self.first: "workshop"})
        self.assertEqual(updated["entities"][self.first]["location_id"], "workshop")
        self.assertNotIn(self.first, updated["active_channel"]["participants"])
        self.assertEqual(updated["entities"]["user"], self.state["entities"]["user"])
        self.assertEqual(updated["clock"], self.state["clock"])
        for passage, speaker in ((f'“{name} vào xưởng mộc nhé?”', self.first),
                                 (f"{name} định đi vào xưởng mộc.", self.first),
                                 (f"{name} nhìn sang xưởng mộc.", self.first),
                                 ("Người chơi bước vào xưởng mộc.", group.SCENE_SPEAKER),
                                 (f"{name} bước vào xưởng mới.", self.first)):
            with self.subTest(passage=passage):
                result, _, questions = self.update(passage, {key: {"choice": "workshop", "confidence": 1}}, speaker=speaker)
                self.assertNotIn(key, questions)
                self.assertEqual(result["entities"][self.first]["location_id"], self.state["entities"][self.first]["location_id"])
                self.assertEqual(result["entities"]["user"], self.state["entities"]["user"])

    def test_character_extraction_uses_configured_model_and_latest_evidence(self):
        self.pack["characters"][self.first]["appearance"]["outfits"]["work"] = "Áo khoác xanh"
        name2 = group.cast_by_id(self.pack)[self.second]["name"]
        model = {"provider": "agy_byom", "model": "test-extractor"}
        passage = f"*Tôi mặc chiếc áo khoác xanh và bắt đầu sửa bản vẽ. {name2} mỉm cười nhẹ nhõm.*"
        answers = {f"appearance_activity__{self.first}": {"noul": 0.81}, f"mood__{self.second}": {"choice": "happy", "confidence": 0.51}}
        obj = {"updates": [{"id": self.first, "outfit": "work", "outfit_evidence": "mặc chiếc áo khoác xanh",
                            "activity": "sửa\x00 bản vẽ", "activity_evidence": "bắt đầu sửa bản vẽ"},
                           {"id": self.second, "activity": "ngủ", "activity_evidence": "mỉm cười nhẹ nhõm"}]}
        with patch.object(legacy_v2, "extract_json", return_value=(obj, 0)) as extractor:
            updated, info, _ = self.update(passage, answers, prior=[{"speaker": "user", "content": "OLD CONTEXT"}], model=model)
        self.assertIs(extractor.call_args.args[1], model)
        self.assertNotIn("OLD CONTEXT", extractor.call_args.args[3])
        self.assertEqual(info["character_updates"], {self.first: {"outfit": "work", "activity": "sửa bản vẽ"}})
        self.assertEqual(updated["entities"][self.second]["mood"], "happy")
        self.assertEqual(updated["entities"][self.first]["outfit"], "work")

    def test_unknown_or_stale_character_extraction_preserves_previous_state(self):
        self.state["entities"][self.first]["activity"] = "đọc sách"
        answer = {f"appearance_activity__{self.first}": {"noul": 0.9}}
        obj = {"updates": [{"id": self.first, "outfit": "unknown", "outfit_evidence": "bắt đầu làm việc",
                            "activity": "", "activity_evidence": "đã đóng sách lại"}]}
        with patch.object(legacy_v2, "extract_json", return_value=(obj, 0)):
            updated, info, _ = self.update("*Tôi bắt đầu làm việc.*", answer, key="test")
        self.assertEqual(updated["entities"][self.first]["activity"], "đọc sách")
        self.assertFalse(info["character_updates"])
        with patch.object(legacy_v2, "extract_json", side_effect=RuntimeError("unavailable")):
            self.assertEqual(self.update("*Tôi bắt đầu làm việc.*", answer, key="test")[1]["character_extract_error"], "RuntimeError")

    def test_memory_uses_new_evidence_and_cannot_supersede_a_hidden_fact(self):
        secret = {"id": "hidden", "text": "HIDDEN DATA", "status": "secret", "known_by": [self.second]}
        old = {"id": "old", "text": "Lịch cũ.", "status": "active", "known_by": ["user", self.first, self.second]}
        self.state["hard_memory"] = [secret, old]
        passage = '“Tôi hẹn mọi người sáng thứ tư ở xưởng.”'
        obj = {"evidence": "hẹn mọi người sáng thứ tư", "text": "Hẹn gặp sáng thứ tư tại xưởng.",
               "entities": ["user", [], self.first], "keywords": [[], "hẹn"], "supersedes_ids": ["old", "hidden", []]}
        with patch.object(legacy_v2, "extract_json", return_value=(obj, 0)) as extractor:
            updated, info, _ = self.update(passage, {"mem_worthy": {"noul": 0.62}}, key="test")
        self.assertNotIn("HIDDEN DATA", extractor.call_args.args[3])
        self.assertEqual([f["status"] for f in updated["hard_memory"]], ["secret", "superseded", "active"])
        self.assertEqual(info["added_fact"], obj["text"])
        self.state = updated
        with patch.object(legacy_v2, "extract_json", return_value=(obj, 0)):
            self.assertIsNone(self.update(passage, {"mem_worthy": {"noul": 0.62}}, key="test")[1]["added_fact"])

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
