"""Two people keep one way to address each other; an NPC who arrives this turn may answer.

Regression for a real session: texting Ánh, then "Sau 15 phút thì Ánh cũng tới" at a cinema.
1. The cinema's `public` tag alone flipped Ánh from "tao – mày" to "mình – bạn". Later any third
   person in earshot did the same, so a best friend spoke like a stranger in every group scene.
2. Ánh, now standing next to the player, was classed `mentioned_only`, nobody could speak and an
   empty narrator turn was stored.
"""
import copy
import json
import os
import unittest

from rplab import schemas as rpformat
from rplab.domains import presence
from rplab.pipeline import stage1_logic, stage2_responder
from rplab.text import vi_lexicon as lex

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def make_world():
    with open(os.path.join(ROOT, "samples", "dai_hoc_ben_nghe_world.json"), encoding="utf-8") as fh:
        pack, _ = rpformat.load_world(json.load(fh))
    state = presence.ensure_v3_state(pack, copy.deepcopy(pack.get("state") or rpformat.bootstrap_session(pack)))
    edges = state.setdefault("relationships", {}).setdefault("edges", {})
    edges.setdefault("vy", {})["user"] = {
        "tag": "bạn thân", "level": 92, "is_fallback": False, "lock": "manual",
        "default": {"self": "tao", "call": "mày", "ref_3rd": "Bạn"},
        "overrides": {"private": {"self": "tao", "call": "mày"}, "public_formal": {"self": "mình", "call": "bạn"}},
    }
    return pack, state


def place(state, **where):
    for cid, loc in where.items():
        ent = state["entities"].setdefault(cid, {})
        ent.update({"location_id": loc, "presence_mode": "present"})
        ent.pop("transit", None)
        ent.pop("at_door", None)


def vy_pair(pack, state, channel="in_person"):
    state["active_channel"] = {"channel_type": channel, "participants": ["user", "vy"]}
    pr = rpformat.resolve_pronouns(pack, state, "vy", ["user", "vy"], focus_id="user")
    p = pr["pairs"][0]
    return p["tier"], p["self"], p["call"]


class OnePairPerRelationship(unittest.TestCase):
    """Vy's edge still carries the "in public" pair old sessions and worlds have: nothing reads it."""

    def setUp(self):
        self.pack, self.state = make_world()
        place(self.state, user="can_tin", vy="can_tin", khanh="thu_vien", han="thu_vien", tuan="phong_ktx_a")
        self.edge = self.state["relationships"]["edges"]["vy"]["user"]

    def test_the_pair_holds_in_a_crowd_in_a_text_and_in_anger(self):
        scenes = {
            "alone in a public place": ({}, "in_person"),
            "a friend in earshot": ({"khanh": "can_tin"}, "in_person"),
            "texting from a crowd": ({"khanh": "can_tin", "han": "can_tin"}, "dm_text"),
        }
        for angry in (False, True):
            for name, (others, channel) in scenes.items():
                with self.subTest(scene=name, angry=angry):
                    place(self.state, khanh="thu_vien", han="thu_vien")
                    place(self.state, **others)
                    if angry:
                        self.edge["overrides"]["tense"] = {"self": "tôi", "call": "ông"}
                        self.state["entities"]["vy"]["mood"] = "angry"
                        self.state.update(scene_vibe="conflict", tension=5)
                    self.assertEqual(vy_pair(self.pack, self.state, channel), ("default", "tao", "mày"))

    def test_a_hidden_closeness_shows_only_when_nobody_else_hears(self):
        self.edge["overrides"] = {"private": {"self": "em", "call": "anh"}}
        self.assertEqual(vy_pair(self.pack, self.state, "dm_text"), ("private", "em", "anh"))
        self.assertEqual(vy_pair(self.pack, self.state), ("default", "tao", "mày"), "the canteen is a public place")
        place(self.state, user="ho_sen", vy="ho_sen")
        self.assertEqual(vy_pair(self.pack, self.state), ("private", "em", "anh"))
        place(self.state, khanh="ho_sen")
        self.assertEqual(vy_pair(self.pack, self.state), ("default", "tao", "mày"))
        self.state["interaction_frame"] = {"state_id": "private_whisper", "participants": ["user", "vy"], "location_id": "ho_sen"}
        self.assertEqual(vy_pair(self.pack, self.state), ("private", "em", "anh"))

    def test_a_half_written_secret_pair_keeps_the_usual_other_half(self):
        self.edge["overrides"] = {"private": {"self": "em", "call": ""}}
        self.assertEqual(vy_pair(self.pack, self.state, "dm_text"), ("private", "em", "mày"))

    def test_a_generated_pair_for_two_is_not_a_secret(self):
        self.edge.update(source="llm", overrides={"private": {"self": "em", "call": "anh"}})
        self.assertEqual(vy_pair(self.pack, self.state, "dm_text"), ("default", "tao", "mày"))

    def test_an_undeclared_pair_follows_age_not_the_place(self):
        self.state["relationships"]["edges"]["vy"].pop("khanh", None)
        self.pack["relationships"]["edges"].get("vy", {}).pop("khanh", None)
        self.pack["characters"]["vy"]["meta"]["age"] = 20
        for age, pair in ((21, None), (27, ("em", "chị"))):
            self.pack["characters"]["khanh"]["meta"]["age"] = age
            seen = set()
            for spot in ("thu_vien", "ho_sen"):
                place(self.state, vy=spot, khanh=spot)
                pr = rpformat.resolve_pronouns(self.pack, self.state, "vy", ["khanh"], focus_id="khanh")["pairs"][0]
                seen.add((pr["self"], pr["call"]))
            self.assertEqual(len(seen), 1, seen)
            if pair:
                self.assertEqual(seen, {pair})
            else:
                self.assertNotIn(("em", "chị"), seen)


class ArrivingNpcCanAnswer(unittest.TestCase):
    def setUp(self):
        self.pack, self.state = make_world()
        place(self.state, user="can_tin", vy="thu_vien", khanh="san_truong", han="phong_ktx_a", tuan="phong_ktx_a")
        self.state["active_channel"] = {"channel_type": "dm_text", "medium": "texting", "participants": ["user", "vy"]}
        self.state["interaction_frame"] = {
            "state_id": "remote_dm", "participants": ["user", "vy"], "sub_zone": "main_area",
            "location_id": "can_tin", "channel_type": "dm_text", "barrier_id": None, "sticky": True,
        }

    def _turn(self, text):
        res = stage1_logic.run_stage1(self.pack, self.state, [], text, extract_fn=None, decision_fn=None, embedder=None, use_logic_llm=False)
        dec = stage2_responder.select_responders(self.pack, res["state"], [{"speaker": "user", "content": text, "turn_id": 1}], res)
        return res, dec

    def test_texting_partner_who_arrives_answers_in_person(self):
        res, dec = self._turn("*Sau 15 phút thì Vy cũng tới*")
        self.assertEqual(res["state"]["entities"]["vy"]["location_id"], "can_tin")
        self.assertEqual(res["arrived"], ["vy"])
        self.assertEqual(res["active_frame"]["state_id"], "public_room")
        self.assertEqual(res["state"]["active_channel"]["channel_type"], "in_person")
        self.assertIn("vy", res["events"][-1]["witnesses"])
        self.assertEqual(dec["speaker"], "vy")

    def test_trip_that_ends_inside_the_turn_counts_as_arrived(self):
        ent = self.state["entities"]["vy"]
        ent.update({"presence_mode": "in_transit", "transit": {"from": "thu_vien", "to": "can_tin", "remaining_min": 5}})
        res, dec = self._turn("*15 phút sau, mình vẫn ngồi chờ*")  # Vy is not named: only her trip ends
        self.assertEqual(res["state"]["entities"]["vy"]["location_id"], "can_tin")
        self.assertIn("vy", res["arrived"])
        self.assertIn("vy", res["events"][-1]["witnesses"])
        self.assertEqual(dec["speaker"], "vy")

    def test_logic_calling_the_arrival_mentioned_only_is_overruled(self):
        res = stage1_logic.run_stage1(self.pack, self.state, [], "*Sau 15 phút thì Vy cũng tới*", extract_fn=None, decision_fn=None, embedder=None, use_logic_llm=False)
        res["participant_roles"] = [{"id": "vy", "role": "mentioned_only", "priority": 1, "reason": "logic"}]
        res["responder_trigger"] = "open_group_prompt"
        dec = stage2_responder.select_responders(self.pack, res["state"], [{"speaker": "user", "content": "x", "turn_id": 1}], res)
        self.assertEqual(dec["speaker"], "vy")


class BareArrivalPattern(unittest.TestCase):
    def test_matches_arrivals_without_destination(self):
        for text in ("Sau 15 phút thì Ánh cũng tới", "Hiển đến rồi", "Vy có mặt", "Bình xuất hiện*", "Ánh tới nơi rồi"):
            self.assertTrue(lex.ARRIVE_HERE_RE.search(text), text)

    def test_ignores_other_uses(self):
        for text in ("Ánh đến muộn 10 phút", "tôi đi tới căn tin", "Ánh tới lớp"):
            self.assertFalse(lex.ARRIVE_HERE_RE.search(text), text)


if __name__ == "__main__":
    unittest.main()
