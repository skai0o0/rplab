"""Who hears decides the pronoun register; an NPC who arrives this turn may answer.

Regression for a real session: texting Ánh, then "Sau 15 phút thì Ánh cũng tới" at a cinema.
1. The cinema's `public` tag alone flipped Ánh from "tao – mày" to "mình – bạn".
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
    state["simulation_enabled"] = True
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


class PublicPronounsFollowListeners(unittest.TestCase):
    def setUp(self):
        self.pack, self.state = make_world()
        place(self.state, user="can_tin", vy="can_tin", khanh="thu_vien", han="thu_vien", tuan="phong_ktx_a")

    def test_two_friends_alone_in_a_public_place_keep_their_pronouns(self):
        tier, me, you = vy_pair(self.pack, self.state)
        self.assertNotEqual(tier, "public_formal")
        self.assertEqual((me, you), ("tao", "mày"))

    def test_a_third_person_in_earshot_switches_to_public_pronouns(self):
        place(self.state, khanh="can_tin")
        self.assertEqual(vy_pair(self.pack, self.state), ("public_formal", "mình", "bạn"))

    def test_texting_is_never_public_even_from_a_crowd(self):
        place(self.state, khanh="can_tin", han="can_tin")
        tier, me, you = vy_pair(self.pack, self.state, channel="dm_text")
        self.assertEqual((me, you), ("tao", "mày"))
        self.assertNotEqual(tier, "public_formal")

    def test_a_private_whisper_frame_hides_the_others(self):
        place(self.state, khanh="can_tin")
        self.state["interaction_frame"] = {"state_id": "private_whisper", "participants": ["user", "vy"], "location_id": "can_tin"}
        self.assertEqual(vy_pair(self.pack, self.state)[1:], ("tao", "mày"))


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
