import copy
import json
import unittest
from pathlib import Path
from webui.tests.test_group_turn_commit import server

group = server.group
rpformat = server.rpformat

class FakeDecision:
    def __init__(self, answers=None):
        self.answers = answers or {}
        self.questions = None

    def ask(self, state, questions):
        self.questions = questions
        return {"answers": self.answers, "cost": 0, "secs": 0, "model": "fake"}

class RoutingTests(unittest.TestCase):
    def setUp(self):
        path = Path(__file__).resolve().parents[2] / "samples" / "hoa_phuong_world.json"
        self.pack, _ = rpformat.load_world(json.loads(path.read_text(encoding="utf-8")), search_dirs=[str(path.parent / "chars")])
        self.state = rpformat.bootstrap_session(self.pack)
        self.ids = list(self.pack["characters"])
        self.place = self.state["entities"]["user"]["location_id"]
        for cid in self.ids:
            self.state["entities"][cid]["location_id"] = self.place
        self.state["active_channel"] = {"channel_type": "in_person", "participants": ["user"] + self.ids}

    def direct(self, text, answers=None, **kwargs):
        dp = FakeDecision(answers)
        result = group.direct("", "", self.pack, copy.deepcopy(self.state), [{"speaker": "user", "content": text}], decision_provider=dp, **kwargs)
        return result, dp

    def test_collision_and_pronouns(self):
        a, b = self.ids[:2]
        for cid in (a, b):
            self.pack["characters"][cid]["meta"]["name"] = "An"
            self.pack["characters"][cid]["meta"]["aliases"] = ["An", "anh"]
        self.assertEqual(group.resolve_addressees(self.pack, "anh nói đi")["mentioned"], [])
        self.assertEqual(set(group.resolve_addressees(self.pack, "@An nói đi")["ambiguous"]), {a, b})
        self.assertEqual(group.resolve_addressees(self.pack, f"@{a} nói đi")["explicit"], [a])
        result, _ = self.direct("@An nói đi", {"speaker": {"choice": a, "confidence": 1}, "noi_voi": {"choice": a, "confidence": 1}})
        self.assertNotEqual(result["speaker"], a)
        self.assertIsNone(result["addressee"])

    def test_named_recipients_queued_and_forced_speaker_keeps_other_targets(self):
        a, b = self.ids[:2]
        self.pack["characters"][a]["meta"].update(name="Lan", aliases=["Lan"])
        self.pack["characters"][b]["meta"].update(name="Hoa", aliases=["Hoa"])
        result, dp = self.direct("Lan và Hoa, hai bạn nghĩ sao?", {"speaker": {"choice": a, "confidence": 1}})
        self.assertEqual(result["speaker"], a)
        self.assertIn(b, result["owed"])
        self.assertIn(f"[id: {a}]", dp.questions["speaker"]["criteria"][a])
        result, _ = self.direct("Lan và Hoa, hai bạn nghĩ sao?", force_speaker=b)
        self.assertEqual(result["speaker"], b)
        self.assertIn(a, result["owed"])

    def test_presence_missing_answer_does_not_remove_and_owed_is_prioritized(self):
        a, b = self.ids[:2]
        history = [{"speaker": "user", "content": "Chào"}, {"speaker": a, "content": "Chào"}]
        state, info = group.update_state("", "", "", self.pack, copy.deepcopy(self.state), history, owed=[b], decision_provider=FakeDecision())
        self.assertEqual(state["entities"][b]["location_id"], self.place)
        self.assertEqual(info["next_speaker"], b)

    def test_without_mention_resolver_does_not_invent_address(self):
        self.assertEqual(group.resolve_addressees(self.pack, "Chào mọi người")["mentioned"], [])

    def test_addressed_names_are_distinct_from_incidental_mentions(self):
        a, b, c = self.ids[:3]
        for cid, name in ((a, "Tuấn"), (b, "Hân"), (c, "Lan")):
            self.pack["characters"][cid]["meta"].update(name=name, aliases=[name])
        resolved = group.resolve_addressees(self.pack, "Tuấn ơi, sao Hân chưa tới?")
        self.assertEqual(resolved["addressed"], [a])
        self.assertEqual(resolved["mentioned"], [a, b])
        answers = {"speaker": {"choice": b, "confidence": 1}, f"addressed__{b}": {"noul": 1}, f"addressed__{c}": {"noul": 1}}
        result, _ = self.direct("Tuấn ơi, sao Hân chưa tới?", answers)
        self.assertEqual(result["speaker"], a)
        self.assertEqual(result["owed"], [])
        resolved = group.resolve_addressees(self.pack, "Hân, Tuấn, cả hai nghĩ sao về Lan?")
        self.assertEqual(resolved["addressed"], [b, a])
        result, _ = self.direct("Hân, Tuấn, cả hai nghĩ sao về Lan?", answers)
        self.assertEqual(result["speaker"], b)
        self.assertEqual(result["owed"], [a])

    def test_collective_targets_only_active_members(self):
        a, b, c = self.ids[:3]
        self.state["entities"][c]["location_id"] = "elsewhere"
        self.state["active_channel"]["participants"] = ["user", a, b]
        result, _ = self.direct("Mọi người ơi, mỗi người cho ý kiến nhé?")
        self.assertEqual({result["speaker"], *result["owed"]}, {a, b})
        result, _ = self.direct("Mọi người nghĩ sao?")
        self.assertEqual({result["speaker"], *result["owed"]}, {a, b})
        result, _ = self.direct("Chào mọi người!")
        self.assertFalse(result["requested_replies"])
        result, _ = self.direct("Mọi người ơi, mỗi người cho ý kiến nhé?", channel_override="group_text")
        self.assertEqual({result["speaker"], *result["owed"]}, {a, b})
        self.state["active_channel"]["channel_type"] = "group_text"
        result, _ = self.direct("Mọi người ơi, mỗi người cho ý kiến nhé?", {"speaker": {"choice": a, "confidence": 1}, "noi_voi": {"choice": group.GROUP, "confidence": 1}})
        self.assertEqual(result["channel_type"], "group_text")
        self.assertEqual({result["speaker"], *result["owed"]}, {a, b})
        result, _ = self.direct("Mọi người ơi, mỗi người cho ý kiến nhé?", channel_override="dm_text")
        self.assertEqual(result["owed"], [])

    def test_at_mention_does_not_move_absent_character(self):
        a = self.ids[0]
        self.state["entities"][a]["location_id"] = "elsewhere"
        self.state["active_channel"]["participants"].remove(a)
        result, _ = self.direct(f"@{a} ơi, giúp mình nhé", {"speaker": {"choice": a, "confidence": 1}, f"xuat_hien__{a}": {"noul": 1}})
        self.assertNotEqual(result["speaker"], a)
        self.assertNotIn(a, result["seen_physical"])
        state, _ = group.apply_pre_render_updates("", "", self.pack, copy.deepcopy(self.state), [{"speaker": "user", "content": f"@{a} ơi"}], result)
        self.assertEqual(state["entities"][a]["location_id"], "elsewhere")

    def test_hyphenated_id_tag(self):
        a = self.ids[0]
        char = self.pack["characters"].pop(a)
        self.pack["characters"]["person-one"] = char
        resolved = group.resolve_addressees(self.pack, "@person-one ơi")
        self.assertEqual(resolved["explicit"], ["person-one"])
        self.assertEqual(resolved["addressed"], ["person-one"])

if __name__ == "__main__":
    unittest.main()

