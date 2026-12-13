import unittest

from rplab.domains.presence import ensure_v3_state
from rplab.pipeline import decision_rounds
from rplab.pipeline import request_budget as rb
from rplab.pipeline.v3_pipeline import route_v3_turn
from tests.v3.test_continuity_and_k25 import make_k25_pack

ANH, NGAN, BINH = "duong_ngoc_anh", "kim_ngan", "nguyen_thanh_binh"
ROOM = ["user", ANH, NGAN, BINH]


def _setup():
    pack = make_k25_pack()
    return pack, ensure_v3_state(pack, {"simulation_enabled": True})


def _history_with_old_memories():
    hist = [
        {"turn_id": 1, "speaker": "user", "content": "Ánh cho tôi mượn cuốn sổ đỏ ghi bài kinh tế nhé.", "witnesses": ["user", ANH]},
        {"turn_id": 2, "speaker": ANH, "content": "Cuốn sổ đỏ đó là quà của mẹ mình, giữ cẩn thận nha.", "witnesses": ["user", ANH]},
        {"turn_id": 3, "speaker": "user", "content": "Hôm qua tôi làm đổ cà phê lên cuốn sổ đỏ rồi.", "witnesses": ["user", ANH]},
        {"turn_id": 4, "speaker": ANH, "content": "Sổ đỏ mà bẩn là mình buồn lắm đấy.", "witnesses": ["user", ANH]},
    ]
    for t in range(5, 11):
        hist.append({"turn_id": t, "speaker": "user", "content": f"Chuyện phiếm số {t}.", "witnesses": ROOM})
    hist.append({"turn_id": 11, "speaker": "user", "content": "Ánh ơi, cuốn sổ đỏ của cậu đây."})
    return hist


def _is_stage2_round(questions):
    """Stage 1 also uses decision_fn (continuity/location sensors); only count R1/R3 rounds."""
    return any(k.startswith(("gate__", "stance__", "drive__")) for k in questions)


def _direct(stance_by_id=None):
    calls = []

    def fn(s2_pack, s2_state, s2_hist):
        calls.append(s2_state.get("_appraisal_request"))
        answers = {}
        for cid, (stance, conf) in (stance_by_id or {}).items():
            answers[f"stance__{cid}"] = {"choice": stance, "confidence": conf}
            answers[f"react__{cid}"] = {"noul": 0.8}
        return {"speaker": ANH, "speaker_probs": {f"Dương Ngọc Ánh [{ANH}]": 0.8}, "appraisal_answers": answers, "cost": 0.001}
    return fn, calls


class BudgetRoundsTests(unittest.TestCase):
    def test_decision_role_gets_extra_rounds_but_logic_and_writer_stay_single(self):
        with rb.turn(limit=3, decision_rounds=3) as budget:
            for _ in range(3):
                with rb.role("decision"):
                    rb.before_send()
            with self.assertRaises(rb.BudgetExceeded):
                with rb.role("decision"):
                    rb.before_send()
            with rb.role("logic"):
                rb.before_send()
            with self.assertRaises(rb.BudgetExceeded):
                with rb.role("logic"):
                    rb.before_send()
            with rb.role("writer"):
                rb.before_send()
            self.assertEqual(rb.decision_rounds_left(), 0)
            rep = budget.report()
        self.assertEqual((rep["requests"], rep["decision_rounds"], rep["limit"]), (5, 3, 5))

    def test_default_budget_keeps_legacy_single_decision(self):
        with rb.turn():
            with rb.role("decision"):
                rb.before_send()
            with self.assertRaises(rb.BudgetExceeded):
                with rb.role("decision"):
                    rb.before_send()


class PlannerTests(unittest.TestCase):
    def test_optional_rounds_respect_reserve_and_time(self):
        p = decision_rounds.Planner({"decision_max_rounds": 2, "decision_time_budget_s": 4})
        self.assertTrue(p.can_run_optional(reserve=1)[0])
        self.assertEqual(p.can_run_optional(reserve=2), (False, "no_round_left"))
        tight = decision_rounds.Planner({"decision_time_budget_s": 1})
        self.assertEqual(tight.can_run_optional(), (False, "time_budget"))  # default estimate 1.5s

    def test_optional_failure_is_logged_not_raised(self):
        p = decision_rounds.Planner({})

        def boom():
            raise RuntimeError("refused")
        self.assertIsNone(p.run("R1_memory_gate", boom))
        self.assertEqual(p.log[0]["status"], "error")
        with self.assertRaises(RuntimeError):
            p.run("R2_appraisal", boom, required=True)


class MemoryGateRoundTests(unittest.TestCase):
    def test_r1_keeps_only_memories_the_decision_model_marks_relevant(self):
        pack, state = _setup()
        history = _history_with_old_memories()
        direct_fn, direct_calls = _direct()
        gate_calls = []

        def decision_fn(st_dict, questions):
            if not _is_stage2_round(questions):
                return {"answers": {}, "cost": 0.0}
            gate_calls.append(dict(questions))
            answers = {}
            for k, q in questions.items():
                if k.startswith("gate__"):
                    answers[k] = {"noul": 0.9 if "cà phê" in q["instructions"] else 0.1}
            return {"answers": answers, "cost": 0.0005}

        dec, _, _ = route_v3_turn(
            "k", "d", "e", pack, state, history, new_user_turn=True,
            options={"use_logic_llm": False}, direct_fn=direct_fn, decision_fn=decision_fn,
        )
        rounds = [(r["round"], r["status"]) for r in dec["v3_meta"]["decision_rounds"]]
        self.assertEqual(rounds[:2], [("R1_memory_gate", "ok"), ("R2_appraisal", "ok")])
        self.assertTrue(all(k.startswith("gate__") for k in gate_calls[0]))
        anh = next(p for p in dec["v3_meta"]["reaction_profiles"] if p["id"] == ANH)
        self.assertGreater(len(anh["memory_candidates"]), 2)
        self.assertEqual(anh["memory_gate"], "decision")
        mems = [h["text"] for h in anh["hooks"] if h["kind"] == "memory"]
        self.assertEqual(len(mems), 1)
        self.assertIn("cà phê", mems[0])
        self.assertIn("cà phê", direct_calls[0]["text"])  # R2 sees the gated memory
        self.assertAlmostEqual(dec["v3_meta"]["costs"]["decision"], 0.0015, places=6)

    def test_single_round_setting_never_calls_the_gate(self):
        pack, state = _setup()
        direct_fn, _ = _direct()
        calls = []
        dec, _, _ = route_v3_turn(
            "k", "d", "e", pack, state, _history_with_old_memories(), new_user_turn=True,
            options={"use_logic_llm": False, "decision_max_rounds": 1},
            direct_fn=direct_fn,
            decision_fn=lambda s, q: (calls.append(q) if _is_stage2_round(q) else None) or {"answers": {}},
        )
        self.assertEqual(calls, [])
        anh = next(p for p in dec["v3_meta"]["reaction_profiles"] if p["id"] == ANH)
        self.assertLessEqual(len(anh["memory_candidates"]), 2)

    def test_gate_failure_falls_back_to_retrieval_order(self):
        pack, state = _setup()
        direct_fn, direct_calls = _direct()

        def decision_fn(st_dict, questions):
            if not _is_stage2_round(questions):
                return {"answers": {}, "cost": 0.0}
            raise RuntimeError("provider refused")

        dec, _, _ = route_v3_turn(
            "k", "d", "e", pack, state, _history_with_old_memories(), new_user_turn=True,
            options={"use_logic_llm": False, "appraisal_escalation": False},
            direct_fn=direct_fn, decision_fn=decision_fn,
        )
        self.assertEqual(dec["v3_meta"]["decision_rounds"][0]["status"], "error")
        self.assertEqual(len(direct_calls), 1)
        anh = next(p for p in dec["v3_meta"]["reaction_profiles"] if p["id"] == ANH)
        self.assertEqual(anh["memory_gate"], "retrieval")
        self.assertEqual(len([h for h in anh["hooks"] if h["kind"] == "memory"]), 2)


class EscalationRoundTests(unittest.TestCase):
    def _run(self, stance, conf, esc_answer=None, options=None):
        pack, state = _setup()
        state["relationships"]["edges"][ANH]["user"].update({"level": 85, "trust": 80, "friction": 0})
        history = [{"turn_id": 1, "speaker": "user", "content": "Ánh ơi, chiều nay đi thư viện không?"}]
        direct_fn, _ = _direct({ANH: (stance, conf)})
        esc_calls = []

        def decision_fn(st_dict, questions):
            if not _is_stage2_round(questions):
                return {"answers": {}, "cost": 0.0}
            esc_calls.append((st_dict, dict(questions)))
            return {"answers": esc_answer or {}, "cost": 0.0004}

        dec, _, _ = route_v3_turn(
            "k", "d", "e", pack, state, history, new_user_turn=True,
            options={"use_logic_llm": False, **(options or {})}, direct_fn=direct_fn, decision_fn=decision_fn,
        )
        return dec, esc_calls

    def test_contradiction_with_close_bond_triggers_r3_and_adopts_its_answer(self):
        dec, calls = self._run("hostile", 0.8, {f"stance__{ANH}": {"choice": "playful", "confidence": 0.7}})
        self.assertEqual(len(calls), 1)
        st_dict, questions = calls[0]
        self.assertIn(f"stance__{ANH}", questions)
        self.assertIn("quan hệ rất thân", st_dict["can_xem_lai"])
        ap = dec["v3_meta"]["appraisals"][ANH]
        self.assertEqual((ap["stance"], ap["source"], ap["escalated"]), ("playful", "decision_r3", "stance_contradicts_bond"))
        self.assertEqual(dec["v3_meta"]["decision_rounds"][-1]["round"], "R3_escalation")

    def test_low_confidence_keeps_r2_when_r3_is_not_more_sure(self):
        dec, calls = self._run("warm", 0.3, {f"stance__{ANH}": {"choice": "curious", "confidence": 0.25}})
        self.assertEqual(len(calls), 1)
        ap = dec["v3_meta"]["appraisals"][ANH]
        self.assertEqual((ap["stance"], ap["source"]), ("warm", "decision"))
        self.assertEqual(ap["escalated"], "low_confidence")

    def test_confident_consistent_answer_skips_r3(self):
        dec, calls = self._run("warm", 0.9)
        self.assertEqual(calls, [])
        self.assertIn({"round": "R3_escalation", "status": "skipped", "reason": "confident"}, dec["v3_meta"]["decision_rounds"])

    def test_time_budget_blocks_optional_rounds(self):
        dec, calls = self._run("hostile", 0.8, options={"decision_time_budget_s": 0.2})
        self.assertEqual(calls, [])
        self.assertIn({"round": "R3_escalation", "status": "skipped", "reason": "time_budget"}, dec["v3_meta"]["decision_rounds"])


if __name__ == "__main__":
    unittest.main()
