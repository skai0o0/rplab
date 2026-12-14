import unittest

from rplab.domains.presence import ensure_v3_state
from rplab.epistemic import appraisal
from rplab.pipeline.v3_pipeline import route_v3_turn
from tests.v3.test_continuity_and_k25 import make_k25_pack

ANH, NGAN, HIEN, BINH = "duong_ngoc_anh", "kim_ngan", "nguyen_minh_hien", "nguyen_thanh_binh"
ROOM = [ANH, NGAN, BINH]  # Hiển starts at the canteen


def _setup():
    pack = make_k25_pack()
    state = ensure_v3_state(pack, {"simulation_enabled": True})
    return pack, state


def _public_stage1(targets=()):
    return {
        "events": [{
            "delivery_state": "public_room",
            "witnesses": ["user", *ROOM],
            "observers": [],
            "target_ids": list(targets),
        }],
        "active_frame": {"state_id": "public_room", "participants": ["user", *ROOM], "sticky": False},
    }


class BaselineStanceTests(unittest.TestCase):
    def test_relationship_and_mood_shape_baseline(self):
        self.assertEqual(appraisal._baseline_stance({"level": 30, "trust": 20, "friction": 75}, "normal"), "hostile")
        self.assertEqual(appraisal._baseline_stance({"level": 80, "trust": 60, "friction": 70}, "normal"), "hurt")
        self.assertEqual(appraisal._baseline_stance({"level": 80, "trust": 70, "friction": 5}, "normal"), "warm")
        self.assertEqual(appraisal._baseline_stance({"level": 50, "trust": 50, "friction": 0}, "angry"), "irritated")
        self.assertEqual(appraisal._baseline_stance({"level": 50, "trust": 50, "friction": 0}, "normal"), "neutral")


class ReactionProfileTests(unittest.TestCase):
    def test_profiles_rank_addressee_and_grudge_above_plain_bystander(self):
        pack, state = _setup()
        state["relationships"]["edges"][BINH]["user"].update({"level": 25, "trust": 20, "friction": 80})
        history = [{"turn_id": 1, "speaker": "user", "content": "Ngân ơi, tối nay đi ăn không?",
                    "witnesses": ["user", *ROOM]}]
        profiles = appraisal.build_reaction_profiles(pack, state, history, _public_stage1([NGAN]), ROOM)
        by_id = {p["id"]: p for p in profiles}
        self.assertEqual(by_id[NGAN]["role"], "addressed")
        self.assertEqual(by_id[BINH]["baseline"]["stance"], "hostile")
        self.assertEqual(by_id[BINH]["baseline"]["drive"], "rel")
        self.assertGreater(by_id[BINH]["salience"], by_id[ANH]["salience"])
        self.assertEqual(profiles[0]["id"], NGAN)

    def test_private_memory_only_reaches_its_own_witness(self):
        pack, state = _setup()
        history = [
            {"turn_id": 1, "speaker": "user", "content": "Bí mật nhé: tôi đã nộp nhầm file đồ án cuối kỳ rồi.",
             "witnesses": ["user", ANH], "delivery_state": "private_whisper"},
        ]
        for t in range(2, 8):
            history.append({"turn_id": t, "speaker": "user", "content": f"Ừ, câu chuyện phiếm số {t}.",
                            "witnesses": ["user", *ROOM]})
        history.append({"turn_id": 8, "speaker": "user", "content": "Mọi người ơi, file đồ án cuối kỳ nộp chưa?",
                        "witnesses": ["user", *ROOM]})
        profiles = appraisal.build_reaction_profiles(pack, state, history, _public_stage1(), ROOM)
        hooks = {p["id"]: [h["kind"] for h in p["hooks"]] for p in profiles}
        self.assertIn("memory", hooks[ANH])
        self.assertNotIn("memory", hooks[NGAN])
        self.assertNotIn("memory", hooks[BINH])
        anh = next(p for p in profiles if p["id"] == ANH)
        self.assertEqual(anh["baseline"]["drive"], "mem0")

    def test_max_npcs_caps_question_load(self):
        pack, state = _setup()
        history = [{"turn_id": 1, "speaker": "user", "content": "Chào cả phòng.", "witnesses": ["user", *ROOM]}]
        profiles = appraisal.build_reaction_profiles(pack, state, history, _public_stage1(), ROOM, max_npcs=2)
        self.assertEqual(len(profiles), 2)
        q = appraisal.build_appraisal_questions(profiles)
        self.assertTrue(all(k.split("__")[0] in ("react", "stance", "drive", "intensity") for k in q))
        self.assertEqual(q[f"intensity__{profiles[0]['id']}"]["type"], "score")


class ResolveAppraisalTests(unittest.TestCase):
    def _profile(self):
        pack, state = _setup()
        state["relationships"]["edges"][BINH]["user"].update({"level": 25, "trust": 20, "friction": 80})
        history = [{"turn_id": 1, "speaker": "user", "content": "Bình, ông lại đi trễ à?", "witnesses": ["user", *ROOM]}]
        return appraisal.build_reaction_profiles(pack, state, history, _public_stage1([BINH]), [BINH])

    def test_decision_answers_override_baseline_and_low_confidence_is_ignored(self):
        profiles = self._profile()
        got = appraisal.resolve_appraisals(profiles, {
            f"react__{BINH}": {"noul": 0.9},
            f"stance__{BINH}": {"choice": "hurt", "confidence": 0.8},
            f"drive__{BINH}": {"choice": "rel", "confidence": 0.2},
            f"intensity__{BINH}": {"score": 3},
        })[BINH]
        self.assertEqual(got["source"], "decision")
        self.assertEqual(got["stance"], "hurt")
        self.assertEqual(got["intensity"], 3)
        self.assertEqual(got["react"], 0.9)
        self.assertEqual(got["drive"], profiles[0]["baseline"]["drive"])

    def test_no_answers_falls_back_to_engine_baseline(self):
        profiles = self._profile()
        got = appraisal.resolve_appraisals(profiles, None)[BINH]
        self.assertEqual(got["source"], "engine")
        self.assertEqual(got["stance"], "hostile")
        lines = appraisal.writer_lines(got, "Nem")
        self.assertIn("thù địch", lines[0])
        self.assertTrue(any("Quan hệ với Nem" in ln for ln in lines))

    def test_blend_only_uses_decision_sourced_reacts(self):
        engine = {ANH: {"react": 0.9, "source": "engine"}}
        self.assertEqual(appraisal.blend_speaker_probs({ANH: 0.2}, engine), {ANH: 0.2})
        decided = {ANH: {"react": 0.8, "source": "decision"}}
        self.assertEqual(appraisal.blend_speaker_probs({ANH: 0.2}, decided), {ANH: 0.5})
        self.assertEqual(appraisal.blend_speaker_probs({}, decided), {ANH: 0.8})


class PipelineIntegrationTests(unittest.TestCase):
    def test_appraisal_rides_inside_the_single_stage2_decision_call(self):
        pack, state = _setup()
        state["relationships"]["edges"][BINH]["user"].update({"level": 25, "trust": 20, "friction": 80})
        history = [{"turn_id": 1, "speaker": "user", "content": "Bình, ông lại làm hỏng slide của nhóm à?"}]
        calls = []

        def mock_direct(s2_pack, s2_state, s2_hist):
            calls.append(s2_state.get("_appraisal_request"))
            return {
                "speaker": BINH,
                "speaker_probs": {f"Nguyễn Thanh Bình [{BINH}]": 0.7},
                "appraisal_answers": {
                    f"react__{BINH}": {"noul": 0.95},
                    f"stance__{BINH}": {"choice": "irritated", "confidence": 0.7},
                    f"drive__{BINH}": {"choice": "rel", "confidence": 0.6},
                    f"intensity__{BINH}": {"score": 2},
                },
                "cost": 0.0001,
            }

        dec, state, _ = route_v3_turn(
            "k", "d", "e", pack, state, history,
            new_user_turn=True, options={"use_logic_llm": False}, direct_fn=mock_direct,
        )
        self.assertEqual(len(calls), 1)
        req = calls[0]
        self.assertIsNotNone(req)
        self.assertIn(f"react__{BINH}", req["questions"])
        self.assertNotIn(f"react__{HIEN}", req["questions"])  # Hiển is at the canteen, did not hear
        self.assertNotIn(HIEN, req["text"])
        self.assertEqual(dec["speaker"], BINH)
        ap = dec["v3_meta"]["appraisals"][BINH]
        self.assertEqual((ap["source"], ap["stance"], ap["drive"]), ("decision", "irritated", "rel"))
        self.assertEqual(dec["_v3_appraisal"]["id"], BINH)

    def test_npc_mid_action_keeps_going_when_the_player_only_watches(self):
        # Ngân agreed to walk to the window of room 302; the player just watches her. Decision
        # rates everyone's urge to *react* low, but Ngân's own action is unfinished: the turn
        # must continue it instead of ending with "no one speaks".
        pack, state = _setup()
        history = [
            {"turn_id": 1, "speaker": "user", "content": "\"Cậu ra sát cửa kính chỗ Bình đi.\"",
             "witnesses": ["user", *ROOM]},
            {"turn_id": 2, "speaker": NGAN, "content": "Tôi khẽ cúi đầu rồi chậm rãi bước từng bước về phía ô cửa kính.",
             "witnesses": ["user", *ROOM]},
            {"turn_id": 3, "speaker": "user", "content": "Tôi nhìn theo phía cô ấy"},
        ]
        seen = []

        def mock_direct(s2_pack, s2_state, s2_hist):
            seen.append(s2_state.get("_appraisal_request"))
            return {
                "speaker": ANH,
                "speaker_probs": {f"Dương Ngọc Ánh [{ANH}]": 0.6},
                "appraisal_answers": {f"react__{c}": {"noul": 0.1} for c in ROOM},
                "cost": 0.0,
            }

        dec, _, _ = route_v3_turn(
            "k", "d", "e", pack, state, history,
            new_user_turn=True, options={"use_logic_llm": False}, direct_fn=mock_direct,
        )
        self.assertIn("[momentum]", seen[0]["text"])
        self.assertEqual(dec["speaker"], NGAN)
        self.assertNotEqual(dec["reaction_action"], "silent")
        self.assertEqual(dec["v3_meta"]["responder"]["reason"], "momentum")
        self.assertTrue(dec["_v3_appraisal"]["momentum"])
        self.assertTrue(any("đang dở hành động" in ln for ln in appraisal.writer_lines(dec["_v3_appraisal"], "Nem")))

    def test_momentum_ends_once_the_player_had_a_turn_in_between(self):
        history = [
            {"turn_id": 1, "speaker": NGAN, "content": "Tôi bước về phía cửa kính."},
            {"turn_id": 2, "speaker": "user", "content": "Tôi đứng yên."},
            {"turn_id": 3, "speaker": "user", "content": "Tôi nhìn ra ngoài."},
        ]
        self.assertEqual(appraisal.pending_beat(history, NGAN), "")
        self.assertEqual(appraisal.pending_beat(history[:2], NGAN), "Tôi bước về phía cửa kính.")
        self.assertEqual(appraisal.pending_beat(history[:2], BINH), "")

    def test_appraisal_can_be_disabled(self):
        pack, state = _setup()
        history = [{"turn_id": 1, "speaker": "user", "content": "Chào cả phòng."}]
        calls = []

        def mock_direct(s2_pack, s2_state, s2_hist):
            calls.append(s2_state.get("_appraisal_request"))
            return {"cost": 0.0}

        dec, _, _ = route_v3_turn(
            "k", "d", "e", pack, state, history,
            new_user_turn=True, options={"use_logic_llm": False, "use_appraisal": False}, direct_fn=mock_direct,
        )
        self.assertEqual(calls, [None])
        self.assertEqual(dec["v3_meta"]["appraisals"], {})


if __name__ == "__main__":
    unittest.main()
