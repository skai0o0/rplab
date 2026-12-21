"""The director's script after its first step, the character's own position, the director's memory.

- After every written step the steps left are checked against what it really did
  (``director.after_step``): a character who did not go along takes no more steps, a step that hung on
  theirs goes too, a text already sent is not sent again, and a move the prose did not show is not made.
- Before the writer writes, someone asked or answering settles a position (``appraisal.POSITION_POOL``).
- The director reads the story so far: summaries of what the player witnessed, then every message no
  summary covers yet (``stage1_logic.story_so_far`` / ``_history_window``).
"""

import copy
import unittest

from rplab.domains import presence
from rplab.epistemic import appraisal
from rplab.pipeline import stage1_logic
from tests.v3.test_continuity_and_k25 import make_k25_pack
from tests.v4.test_director import ANH, BINH, HIEN, NGAN, ChainOfOrders, Run, campus, plan, step


def settle(**positions):
    """A Decision answer that settles positions, keyed by character id."""
    return lambda p, s, h: {"appraisal_answers": {
        f"position__{cid}": {"choice": pos, "confidence": 0.9} for cid, pos in positions.items()
    }}


class AfterEachStep(unittest.TestCase):
    """Ánh is told to have Hiền (canteen) bring Bình (water counter) up: five steps planned at once."""

    def _run(self, **kw):
        return Run(plan(*copy.deepcopy(ChainOfOrders.STEPS)), text=ChainOfOrders.TEXT, state_edit=campus, **kw)

    def _check(self, run):
        return run.history[-1]["v3_meta"].get("script_check") or {}

    def test_a_refusal_ends_the_steps_that_hung_on_it(self):
        run = self._run(direct_fn=settle(**{ANH: "refuse"}))
        self.assertEqual(run.meta["appraisals"][ANH]["position"], "refuse")
        handoff = run.commit('"Không, em không gọi ai hết."')["handoff"]
        self.assertIsNone(handoff["next_speaker"])
        self.assertEqual(run.queue, [])
        dropped = self._check(run)["dropped"]
        self.assertTrue(any("từ chối" in d for d in dropped), dropped)  # her own call
        self.assertTrue(any("chưa nhận được tin" in d for d in dropped), dropped)  # Hiền never heard
        self.assertEqual((run.where(HIEN), run.where(BINH)), ("can_tin", "quay_nuoc"))

    def test_going_along_keeps_the_script(self):
        run = self._run(direct_fn=settle(**{ANH: "accept"}))
        handoff = run.commit('"Dạ, em gọi liền."')["handoff"]
        self.assertEqual(handoff["next_speaker"], ANH)
        self.assertEqual(run.queue, [ANH, HIEN, HIEN, BINH])
        self.assertEqual(self._check(run), {})

    def test_a_text_already_sent_is_not_sent_again(self):
        run = self._run()
        # The writer names people the way the engine shows them: the last two words of the name.
        reply = run.commit('"Dạ, em liên lạc liền." *Ánh rút điện thoại ra gõ.*\n\nNhắn cho Minh Hiển:\n> Hiển ơi, dắt Bình lên 302 cho Nem nha.')
        self.assertIn(HIEN, [w for ev in reply["events"] for w in ev.get("witnesses") or []])
        self.assertEqual(reply["handoff"]["next_speaker"], HIEN)
        q = run.state["script_queue"]
        left = q["steps"][q["cursor"]:]
        self.assertEqual([(s["actor"], s["via"]) for s in left], [(HIEN, "text"), (HIEN, "in_person"), (BINH, "in_person")])
        check = self._check(run)
        self.assertTrue(any("đã nhắn" in d for d in check["dropped"]), check)
        self.assertTrue(any("tin nhắn" in c for c in check["changed"]), check)
        self.assertIn("nhắn", run.chain()["director_note"])  # Hiền answers the way he was reached

    def test_a_scripted_answer_settles_a_position_too(self):
        asked = []

        def direct_fn(p, s, h):
            asked.append(sorted(k for k in ((s.get("_appraisal_request") or {}).get("questions") or {}) if k.startswith("position__")))
            return {}

        run = self._run(direct_fn=direct_fn)
        self.assertEqual(asked[-1], [f"position__{ANH}"])  # the one the player spoke to
        run.commit('"Dạ, em gọi liền."')
        run.chain()
        self.assertEqual(asked[-1], [])  # her call to Hiền answers nobody: nothing to settle
        run.commit('*Ánh áp máy lên tai.* "Hiền à, lên 302 với Bình nhé."')
        run.chain()
        self.assertEqual(asked[-1], [f"position__{HIEN}"])  # Hiền answers Ánh's order


class TheProseWins(unittest.TestCase):
    """Ngân reacts, then the plan sends her to the canteen."""

    def _run(self):
        run = Run(plan(step(ANH), step(NGAN, action="react", then_go="can_tin")), state_edit=campus)
        run.commit()
        run.chain()
        return run

    def test_a_scene_in_view_without_a_walk_keeps_her_here(self):
        run = self._run()
        run.commit('*Ngân khoanh tay, tựa vào bàn nhìn Ánh.* "Tự mà làm."')
        self.assertEqual(run.where(NGAN), "phong_302")
        self.assertIn("ở lại", run.history[-1]["v3_meta"]["script_check"]["stayed"])

    def test_a_walk_in_the_prose_still_leaves(self):
        run = self._run()
        run.commit('*Ngân xách túi bước ra khỏi phòng.* "Tự mà làm."')
        self.assertNotEqual(run.where(NGAN), "phong_302")

    def test_words_alone_keep_the_plan(self):
        run = self._run()
        run.commit('"Tự mà làm."')
        self.assertEqual(run.state["entities"][NGAN]["presence_mode"], "in_transit")


class Position(unittest.TestCase):
    PROFILES = [
        {"id": "a", "name": "A", "toward_name": "Nem", "role": "addressed", "hooks": []},
        {"id": "b", "name": "B", "toward_name": "Nem", "role": "witness", "hooks": []},
        {"id": "c", "name": "C", "toward_name": "Nem", "role": "witness", "hooks": []},
    ]

    def test_only_who_is_asked_or_answering_settles_one(self):
        q = appraisal.build_appraisal_questions(self.PROFILES, answering=("c",))
        self.assertEqual(sorted(k for k in q if k.startswith("position__")), ["position__a", "position__c"])
        self.assertIn("none", q["position__a"]["criteria"])

    def _resolved(self, answer):
        p = dict(self.PROFILES[0], momentum=False, toward="user",
                 relationship={"level": 50, "trust": 50, "friction": 0}, mood="normal",
                 baseline={"react": 0.5, "stance": "neutral", "drive": "situation", "intensity": 1})
        return appraisal.resolve_appraisals([p], {"position__a": answer})["a"]

    def test_the_writer_gets_it_in_words(self):
        ap = self._resolved({"choice": "conditional", "confidence": 0.8})
        self.assertEqual(ap["position"], "conditional")
        line = appraisal.position_line(ap, "Ánh", "Nem")
        self.assertTrue(line.startswith("Ánh đã chốt với điều Nem vừa nói") and "ra điều kiện" in line, line)
        self.assertFalse(any("chốt" in x for x in appraisal.writer_lines(ap, "Nem")))  # said once, at the end

    def test_nothing_asked_or_a_shaky_answer_leaves_it_to_the_writer(self):
        for answer in ({"choice": "none", "confidence": 0.9}, {"choice": "refuse", "confidence": 0.2}, None):
            ap = self._resolved(answer)
            self.assertIsNone(ap["position"])
            self.assertEqual(appraisal.position_line(ap, "Ánh", "Nem"), "")


class DirectorMemory(unittest.TestCase):
    def _payload(self, history, **state_edit):
        pack = make_k25_pack()
        st = presence.ensure_v3_state(pack, {})
        st.update(state_edit)
        return stage1_logic.build_stage1_payload(pack, st, history, '"Ánh ơi?"', candidate_states=[],
                                                 candidate_durations=[], continuity_questions={})

    def _talk(self, n):
        return [{"turn_id": i, "speaker": "user" if i % 2 else ANH, "content": f'"Câu số {i}."'} for i in range(1, n + 1)]

    def test_story_so_far_is_only_what_the_player_witnessed(self):
        caps = [
            {"start_turn": 2, "end_turn": 20, "witnesses": ["user", ANH], "summary": "Ánh hứa tối nay gửi slide."},
            {"start_turn": 5, "end_turn": 9, "witnesses": [ANH, NGAN], "summary": "Ánh kể với Ngân chuyện riêng."},
        ]
        p = self._payload(self._talk(40), scene_capsules=caps, summarized_upto=20)
        self.assertEqual(p["story_so_far"], ["Ánh hứa tối nay gửi slide."])
        self.assertNotIn("chuyện riêng", str(p))

    def test_nothing_falls_between_the_summaries_and_the_messages(self):
        p = self._payload(self._talk(40), summarized_upto=20)
        shown = p["recent_user_history"]
        self.assertEqual(len(shown), 20)  # turns 21..40: no summary covers them yet
        self.assertIn("Câu số 21", shown[0]["content"])
        p = self._payload(self._talk(40), summarized_upto=38)
        self.assertEqual(len(p["recent_user_history"]), 8)  # the last eight always

    def test_a_short_story_is_read_whole(self):
        p = self._payload(self._talk(12))
        self.assertEqual(len(p["recent_user_history"]), 12)
        self.assertNotIn("story_so_far", p)


if __name__ == "__main__":
    unittest.main()
