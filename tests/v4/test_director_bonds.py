"""The director sees the bonds between characters, and a bond moves only between people in contact."""

import copy
import unittest
from unittest import mock

from rplab.pipeline import benchmark, director, logic_eval, sandbox_metrics
from tests.v4.test_director import ANH, BINH, HIEN, NGAN, Run, _proposal, plan, step


def _rivals(st):
    for a, b in ((ANH, NGAN), (NGAN, ANH)):
        st["relationships"]["edges"][a][b].update(level=30, trust=25, friction=75, tag="ganh nhau vì Nem")


def _edge(run, a, b):
    return run.state["relationships"]["edges"][a][b]


class BondsInPayload(unittest.TestCase):
    def test_notable_bonds_reach_the_director(self):
        def edit(st):
            _rivals(st)
            st["relationships"]["edges"][BINH][HIEN].update(level=80, tag="bạn cùng phòng ký túc")
        run = Run(None, state_edit=edit)
        system, payload = run.prompts[0]
        bonds = payload["bonds"]
        self.assertIn({"from": ANH, "to": NGAN, "level": 30, "trust": 25, "friction": 75, "tag": "ganh nhau vì Nem"}, bonds)
        # Both at the scene first; a bond to someone elsewhere (Hiển in the canteen) after.
        self.assertEqual([b["to"] for b in bonds][-1], HIEN)
        # Indifferent pairs (the default 50/50/0, no tag) and bonds toward the player stay out.
        self.assertFalse(any(b["from"] == ANH and b["to"] == BINH for b in bonds))
        self.assertFalse(any(b["to"] == "user" for b in bonds))
        self.assertIn("bonds [{from, to, level, trust, friction, tag}]", system)
        self.assertNotIn("thường 'user'", system)

    def test_no_authored_bonds_no_field(self):
        _, payload = Run(None).prompts[0]
        self.assertNotIn("bonds", payload)

    def test_only_people_at_the_scene_speak_for_their_bonds(self):
        def edit(st):
            st["relationships"]["edges"][HIEN][BINH].update(friction=90)  # Hiển is in the canteen
        _, payload = Run(None, state_edit=edit).prompts[0]
        self.assertNotIn("bonds", payload)

    def test_capped(self):
        pack = Run(None).pack
        st = copy.deepcopy(Run(None).state)
        for a in (ANH, NGAN, BINH):
            for b in (ANH, NGAN, BINH, HIEN):
                if a != b:
                    st["relationships"]["edges"][a][b].update(friction=60)
        self.assertEqual(len(director.notable_bonds(pack, st, limit=4)), 4)


class BondNeedsContact(unittest.TestCase):
    def test_bond_between_two_characters_who_had_a_step(self):
        run = Run(plan(step(ANH), step(NGAN, targets=(ANH,), action="react"), world=[
            {"kind": "bond", "actor": NGAN, "toward": ANH, "axis": "friction", "dir": "up"},
        ]))
        self.assertGreater(_edge(run, NGAN, ANH)["friction"], 0)
        self.assertFalse(any("bond" in d for d in run.meta["direction"]["dropped"]))

    def test_bond_toward_someone_named_in_what_they_heard(self):
        run = Run(plan(step(ANH), world=[
            {"kind": "bond", "actor": ANH, "toward": NGAN, "axis": "trust", "dir": "down"},
        ]), text='"Ánh ơi, hôm qua Ngân nói xấu bà đó."')
        self.assertLess(_edge(run, ANH, NGAN)["trust"], 50)

    def test_bond_without_contact_is_dropped(self):
        run = Run(plan(step(ANH), world=[
            {"kind": "bond", "actor": BINH, "toward": NGAN, "axis": "friction", "dir": "up"},
            {"kind": "bond", "actor": HIEN, "toward": "user", "axis": "level", "dir": "down"},
        ]))
        self.assertEqual(_edge(run, BINH, NGAN)["friction"], 0)
        self.assertEqual(_edge(run, HIEN, "user")["level"], 50)
        dropped = run.meta["direction"]["dropped"]
        self.assertTrue(any(f"bond {BINH}→{NGAN}" in d for d in dropped))
        self.assertTrue(any(f"bond {HIEN}→user" in d for d in dropped))

    def test_bond_toward_the_player_who_was_heard(self):
        run = Run(plan(step(ANH), world=[{"kind": "bond", "actor": ANH, "toward": "user", "axis": "friction", "dir": "up"}]))
        self.assertGreater(_edge(run, ANH, "user")["friction"], 0)


class SandboxEval(unittest.TestCase):
    """The sandbox cases run offline end to end: setup, director prompt, engine parse, scoring."""

    def run_case(self, case_id, direction, targets=(ANH,)):
        case = next(c for c in logic_eval.SANDBOX_CASES if c["id"] == case_id)
        seen = {}

        def fake(key, spec, system, user, **kw):
            seen["system"], seen["user"] = system, user
            return copy.deepcopy(_proposal(direction, targets=targets)), 0.0

        with mock.patch.object(logic_eval.decisions, "extract_json", fake):
            row = logic_eval.run_logic(case, "", {"provider": "agy_byom", "model": "x"}, "high",
                                       benchmark._make_offline_embedder())
        return row, seen

    def test_tense_pair_scores_a_step_between_them(self):
        row, seen = self.run_case("sb_tense_pair", plan(step(ANH, targets=(NGAN,), action="react")), targets=())
        self.assertEqual(row["score"], {"npc_step_among": True})
        self.assertIn('"bonds"', seen["user"])

    def test_direct_question_scores_the_first_step(self):
        row, _ = self.run_case("sb_direct_question", plan(step(NGAN, targets=(ANH,)), step(BINH)), targets=(BINH,))
        self.assertFalse(row["score"]["first_step"])

    def test_appointment_scores_then_go(self):
        row, _ = self.run_case("sb_npc_appointment", plan(step(NGAN, targets=(HIEN,), via="text", action="call_someone",
                                                             then_go="can_tin")), targets=())
        self.assertTrue(row["score"]["goes"])


class Metrics(unittest.TestCase):
    def test_counts_from_a_session(self):
        pack = {"characters": {ANH: {}, NGAN: {}, BINH: {}}}
        history = [
            {"speaker": "user", "content": '"Ánh ơi"', "events": [{"actor_id": "user", "target_ids": [ANH]}]},
            {"speaker": ANH, "content": "Ừ.", "reaction": 4, "v3_meta": {
                "director_beat": {"actor": ANH, "targets": ["user"]},
                "direction": {"steps": [
                    {"actor": ANH, "targets": ["user"], "action_type": "reply"},
                    {"actor": NGAN, "targets": [ANH], "action_type": "react"},
                ], "applied": [{"kind": "bond", "actor": NGAN, "toward": ANH}]},
            }},
            {"speaker": NGAN, "content": "Hừ.", "reaction": 5, "v3_meta": {"director_beat": {"actor": NGAN, "targets": [ANH]}},
             "events": [{"actor_id": NGAN, "delivery_state": "private_whisper", "target_ids": [ANH], "witnesses": [NGAN, ANH]}]},
            {"speaker": BINH, "content": "", "reaction_action": "silent"},
            {"speaker": BINH, "turn_id": 9, "content": "Từ thời chưa có engine."},
        ]
        # Ratings live in their own table, keyed by turn and by the text that was rated.
        ratings = {9: (sandbox_metrics._content_sig("Từ thời chưa có engine."), 2), 3: ("stale", 1)}
        s = sandbox_metrics.summary(sandbox_metrics.session_metrics(pack, history, ratings))
        self.assertEqual((s["player_turns"], s["npc_messages"], s["directed_turns"], s["msg_unknown"]), (1, 3, 1, 1))
        self.assertEqual((s["msg_to_npc_pct"], s["msg_to_player_pct"]), (50.0, 50.0))
        self.assertEqual((s["steps"], s["steps_to_npc_pct"], s["steps_self_started_pct"]), (2, 50.0, 50.0))
        self.assertEqual((s["bonds"], s["bonds_to_npc_pct"], s["private_npc_npc"]), (1, 100.0, 1))
        self.assertEqual(s["rating_avg"], {"player": 4.0, "npc": 5.0, "room": None, "unknown": 2.0})


if __name__ == "__main__":
    unittest.main()
