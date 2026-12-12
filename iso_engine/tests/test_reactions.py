import copy
import unittest

from iso_engine import reactions


def message(speaker, text, witnesses, kind="speech"):
    return {"speaker": speaker, "events": [{"actor_id": speaker, "kind": kind,
            "text": text, "witnesses": witnesses}]}


class ReactionTests(unittest.TestCase):
    def setUp(self):
        self.pack = {"cast": [{"char_id": "vy", "goal": ""}, {"char_id": "tuan", "goal": ""}],
                     "relationships": {"edges": {"vy": {"user": {"trust": 20, "level": 90, "lock": True}},
                                                       "tuan": {"user": {"trust": 80, "level": 30}}}}}
        self.state = {"entities": {"vy": {"mood": "normal"}, "tuan": {"mood": "normal"}},
                      "relationships": {"edges": {}}, "owed": [], "im_lang": {}}
        self.history = [message("user", "Mọi người nghĩ sao?", ["user", "vy", "tuan"])]
        self.available = ["vy", "tuan"]

    def choose(self, **kwargs):
        return reactions.choose(self.pack, self.state, self.history, self.available, **kwargs)

    def test_auto_and_missing_data_preserve_existing_routing(self):
        self.history = [message("user", "Mọi người đang ở đây.", ["user", "vy", "tuan"])]
        self.assertIsNone(self.choose())
        self.assertIsNone(reactions.choose(self.pack, self.state, [], self.available))
        self.assertIsNone(reactions.choose(self.pack, self.state, self.history, []))
        self.assertIsNone(reactions.choose(self.pack, self.state, self.history, ["absent"]))

    def test_opposite_goals_and_directed_relationship(self):
        self.state["entities"]["vy"]["reaction_goal"] = "verify"
        self.state["entities"]["tuan"]["reaction_goal"] = "protect"
        before = copy.deepcopy((self.pack, self.state, self.history))
        result = self.choose(target="vy")
        self.assertEqual((result["speaker"], result["action"], result["trust"], result["level"]),
                         ("vy", "ask", 20, 90))
        self.assertEqual(self.choose(target="tuan")["action"], "reply")
        self.assertEqual((self.pack, self.state, self.history), before)
        self.state["entities"]["vy"]["reaction_goal"] = "protect"
        self.state["entities"]["tuan"]["reaction_goal"] = "verify"
        self.pack["relationships"]["edges"]["tuan"]["user"]["trust"] = 20
        self.assertEqual(self.choose(target="tuan")["action"], "ask")
        self.assertEqual(self.choose(target="vy")["action"], "reply")

    def test_force_whisper_and_thought_do_not_reveal_private_text(self):
        self.state["entities"]["vy"]["reaction_goal"] = "verify"
        self.state["entities"]["tuan"]["reaction_goal"] = "engage"
        self.history = [message("user", "Mã bí mật là 123?", ["user", "vy"], "whisper")]
        result = self.choose(force="tuan", suggested="tuan")
        self.assertEqual(result["speaker"], "vy")
        self.assertNotIn("123", str(result))
        self.history = [message("user", "Tôi nghĩ thầm mã bí mật", ["user"], "thought")]
        self.assertIsNone(self.choose(force="tuan"))

    def test_observe_silent_explicit_target_and_owed(self):
        self.history = [message("user", "Mọi người đang ở đây.", ["user", "vy", "tuan"])]
        for cid in self.available:
            self.state["entities"][cid]["reaction_goal"] = "observe"
        self.assertEqual(self.choose()["action"], "silent")
        self.assertEqual(self.choose(target="vy")["action"], "silent")
        self.state["owed"] = ["tuan"]
        self.assertEqual(self.choose()["speaker"], "tuan")
        self.assertEqual(self.choose()["action"], "silent")
        self.assertEqual(self.choose(force="tuan")["action"], "reply")

    def test_continue_avoids_repetition_and_uses_witnessed_npc(self):
        self.state["entities"]["vy"]["reaction_goal"] = "engage"
        self.state["entities"]["tuan"]["reaction_goal"] = "verify"
        self.history = [message("vy", "Bạn nghĩ sao?", ["vy", "tuan"])]
        result = self.choose(new_user_turn=False)
        self.assertEqual((result["speaker"], result["toward"], result["action"]), ("tuan", "vy", "ask"))
        self.history = [message("vy", "Bí mật?", ["vy"], "whisper")]
        result = self.choose(new_user_turn=False)
        self.assertNotEqual(result["toward"], "vy")

    def test_authored_goal_is_conservative_and_session_override_wins(self):
        self.history = [message("user", "Mọi người đang ở đây.", ["user", "vy", "tuan"])]
        self.pack["cast"][0]["goal"] = "Giữ bí mật cho bạn."
        self.assertEqual(self.choose(target="vy")["goal"], "protect")
        self.state["entities"]["vy"]["reaction_goal"] = "verify"
        self.assertEqual(self.choose(target="vy")["goal"], "verify")
        self.state["entities"]["vy"]["reaction_goal"] = "auto"
        self.pack["cast"][0]["goal"] = "Kéo Nem giúp dựng booth."
        self.assertIsNone(self.choose())
        self.pack["cast"][0]["goal"] = "Không muốn kết bạn."
        self.state["entities"]["vy"]["reaction_goal"] = []
        self.assertIsNone(self.choose())

    def test_trust_changes_verify_without_affinity_and_private_cue(self):
        self.state["entities"]["vy"]["reaction_goal"] = "verify"
        self.assertEqual(self.choose(target="vy")["action"], "ask")
        self.state["relationships"]["edges"] = {"vy": {"user": {"trust": 85, "level": 90, "lock": True}}}
        self.assertEqual(self.choose(target="vy")["action"], "reply")
        self.state["entities"]["vy"]["reaction_goal"] = "protect"
        self.state["hard_memory"] = [{"text": "SECRET", "known_by": ["vy"]}]
        result = self.choose(target="vy")
        self.assertEqual(result["cue"], "protect_private")
        self.assertNotIn("SECRET", str(result))

    def test_same_question_changes_with_goal_at_default_trust(self):
        self.pack["relationships"]["edges"] = {}
        self.state["entities"]["vy"]["reaction_goal"] = "verify"
        self.assertEqual(self.choose(target="vy")["action"], "ask")
        self.state["entities"]["vy"]["reaction_goal"] = "protect"
        self.assertEqual(self.choose(target="vy")["action"], "reply")

    def test_decision_suggestion_is_only_a_secondary_signal(self):
        self.state["owed"] = ["vy"]
        self.assertEqual(self.choose(suggested_action={"vy": "ask"})["action"], "ask")
        self.assertEqual(self.choose(force="vy", suggested_action={"vy": "silent"})["action"], "reply")
        self.state["entities"]["vy"]["reaction_goal"] = "protect"
        self.assertEqual(self.choose(suggested_action={"vy": "silent"})["action"], "reply")
        self.state["entities"]["vy"]["reaction_goal"] = "auto"
        self.state["owed"] = []
        self.assertEqual(self.choose(target="vy", suggested_action={"vy": "ask"})["action"], "ask")
        self.assertEqual(self.choose(suggested="tuan", suggested_action={"tuan": "ask"})["speaker"], "tuan")

    def test_silent_user_reacts_to_prior_npc_only_if_heard(self):
        self.state["entities"]["tuan"]["reaction_goal"] = "engage"
        self.history = [message("vy", "Mọi người đang làm gì?", ["vy", "tuan"]),
                        message("user", "Tôi im lặng.", ["user", "vy", "tuan"])]
        self.assertEqual(self.choose()["toward"], "vy")
        self.history[0]["events"][0]["witnesses"] = ["vy"]
        self.assertEqual(self.choose()["toward"], "user")

    def test_private_heard_protection_and_separate_affinity(self):
        self.state["entities"]["vy"]["reaction_goal"] = "protect"
        self.history.insert(0, message("user", "SECRET", ["user", "vy"], "whisper"))
        self.assertEqual(self.choose(target="vy")["cue"], "protect_private")
        self.state["entities"]["vy"]["reaction_goal"] = "engage"
        edge = self.pack["relationships"]["edges"]["vy"]["user"]
        edge["level"] = 10
        self.assertEqual(self.choose(target="vy")["action"], "ask")
        edge["level"] = 90
        self.assertEqual(self.choose(target="vy")["action"], "reply")

    def test_transition_does_not_select_person_who_did_not_hear(self):
        self.state["entities"]["tuan"]["reaction_goal"] = "engage"
        self.history = [message("user", "Vy ơi?", ["user", "vy"]),
                        message("user", "Di chuyển", ["user"], "move")]
        self.assertIsNone(self.choose(force="tuan"))

    def test_urgent_interjection_is_scoped_and_respects_addressed_target(self):
        self.history = [message("user", "Nhà cháy rồi, cứu với!", ["user", "tuan"])]
        result = self.choose()
        self.assertEqual((result["speaker"], result["reason"]), ("tuan", "urgent"))
        self.assertNotIn("cháy", str(result))
        self.history[0]["events"][0]["witnesses"] = ["user", "vy", "tuan"]
        self.assertEqual(self.choose(target="vy")["speaker"], "vy")
        self.assertEqual(self.choose(force="vy")["speaker"], "vy")
        self.history[0]["events"][0]["text"] = "Không có cháy nhà."
        self.assertIsNone(self.choose())

    def test_silent_user_and_chain_avoid_repetition_but_honor_owed(self):
        self.state["entities"]["vy"]["reaction_goal"] = "engage"
        self.state["entities"]["tuan"]["reaction_goal"] = "engage"
        self.history = [message("vy", "Đợi tôi với.", ["vy", "tuan"]),
                        message("user", "Tôi im lặng.", ["user", "vy", "tuan"])]
        self.assertEqual((self.choose()["speaker"], self.choose()["toward"]), ("tuan", "vy"))
        self.history.append(message("tuan", "Bạn cần gì?", ["vy", "tuan"]))
        self.assertEqual(self.choose(new_user_turn=False)["speaker"], "vy")
        self.history.append(message("vy", "Tôi muốn hỏi thêm.", ["vy", "tuan"]))
        self.assertEqual(self.choose(new_user_turn=False)["speaker"], "tuan")
        self.state["owed"] = ["vy"]
        self.assertEqual(self.choose(new_user_turn=False)["speaker"], "vy")

    def test_mood_changes_verify_without_mutating_relationship_or_emotion(self):
        self.state["entities"]["vy"].update(reaction_goal="verify", mood="anxious")
        self.pack["relationships"]["edges"]["vy"]["user"]["trust"] = 85
        before = copy.deepcopy((self.state, self.pack))
        for _ in range(3):
            result = self.choose(target="vy")
            self.assertEqual((result["action"], result["mood"], result["trust"]), ("ask", "anxious", 85))
        self.assertEqual((self.state, self.pack), before)
        self.state["entities"]["vy"]["mood"] = "normal"
        self.assertEqual(self.choose(target="vy")["action"], "reply")

    def test_hidden_previous_speaker_does_not_change_another_npcs_priority(self):
        self.state["entities"]["vy"]["reaction_goal"] = "engage"
        self.state["entities"]["tuan"]["reaction_goal"] = "engage"
        self.history = [message("vy", "Bí mật.", ["vy"], "whisper")]
        self.assertEqual(self.choose(new_user_turn=False)["speaker"], "vy")
        self.history[0]["events"][0]["witnesses"] = ["vy", "tuan"]
        self.assertEqual(self.choose(new_user_turn=False)["speaker"], "tuan")

    def test_chain_uses_channel_members_for_interlocutor_not_speaker(self):
        self.state["entities"]["tuan"]["reaction_goal"] = "verify"
        self.pack["relationships"]["edges"]["tuan"]["vy"] = {"trust": 33, "level": 77}
        self.history = [message("vy", "Mình cần hỏi bạn?", ["vy", "tuan"])]
        result = reactions.choose(self.pack, self.state, self.history, ["tuan"],
                                  co_present=["vy", "tuan"], new_user_turn=False)
        self.assertEqual((result["speaker"], result["toward"], result["trust"], result["level"]),
                         ("tuan", "vy", 33, 77))
        self.history[0]["events"][0]["witnesses"] = ["vy"]
        result = reactions.choose(self.pack, self.state, self.history, ["tuan"],
                                  co_present=["vy", "tuan"], new_user_turn=False)
        self.assertEqual(result["toward"], "user")

    def test_silent_user_keeps_privacy_cue_for_heard_public_question(self):
        self.state["entities"]["vy"]["reaction_goal"] = "protect"
        self.history = [message("user", "Mã là SECRET", ["user", "vy"], "whisper"),
                        message("tuan", "Mã là gì?", ["user", "vy", "tuan"]),
                        message("user", "Tôi im lặng.", ["user", "vy", "tuan"])]
        result = reactions.choose(self.pack, self.state, self.history, ["vy"],
                                  co_present=["vy", "tuan"], new_user_turn=True)
        self.assertEqual((result["speaker"], result["toward"], result["cue"]),
                         ("vy", "tuan", "protect_private"))
        self.assertNotIn("SECRET", str(result))
        self.history[1]["events"][0]["witnesses"] = ["user", "tuan"]
        result = reactions.choose(self.pack, self.state, self.history, ["vy"],
                                  co_present=["vy", "tuan"], new_user_turn=True)
        self.assertEqual(result["toward"], "user")
        self.assertNotIn("cue", result)

    def test_public_question_responds_when_all_auto_suggestions_are_silent(self):
        self.history = [message("user", "Ủa vậy ai trong lớp mình bị đồn là thích bà Ngân nhỉ? Hiền à?",
                                ["user", "vy", "tuan"])]
        result = self.choose(suggested="vy", suggested_action={"vy": "silent", "tuan": "silent"})
        self.assertIn(result["speaker"], self.available)
        self.assertEqual(result["action"], "ask")
        self.assertNotIn("Hiền", str(result))
        preferred = self.choose(suggested="vy", suggested_action={"vy": "silent", "tuan": "reply"})
        self.assertEqual((preferred["speaker"], preferred["action"]), ("tuan", "reply"))

    def test_questions_inside_quotes_and_nonquestions(self):
        for text in ('“Ai biết chuyện đó?”', '"Ai biết chuyện đó?"', 'Tôi hỏi “Ai biết chuyện đó?”'):
            with self.subTest(text=text):
                self.history = [message("user", text, ["user", "vy", "tuan"])]
                self.assertIn(self.choose(suggested="vy", suggested_action={"vy": "silent"})["action"], ("ask", "reply"))
        for text in ('Tôi nhớ Vy nói “Ai biết chuyện đó?” rồi lặng im.', 'Tôi nhìn cả phòng.'):
            with self.subTest(text=text):
                self.history = [message("user", text, ["user", "vy", "tuan"])]
                self.assertEqual(self.choose(suggested="vy", suggested_action={"vy": "silent"})["action"], "silent")

    def test_question_keeps_observe_private_force_and_hearing_boundaries(self):
        self.state["entities"]["vy"]["reaction_goal"] = "observe"
        self.state["entities"]["tuan"]["reaction_goal"] = "observe"
        result = self.choose(suggested="vy", suggested_action={"vy": "silent"})
        self.assertEqual((result["action"], result["cue"]), ("ask", "group_answer"))
        self.state["entities"]["vy"]["reaction_goal"] = "auto"
        self.state["entities"]["tuan"]["reaction_goal"] = "auto"
        self.history = [message("user", "Ai biết mã?", ["user", "vy"], "whisper")]
        result = self.choose(suggested="vy", suggested_action={"vy": "silent", "tuan": "reply"})
        self.assertEqual((result["speaker"], result["action"]), ("vy", "silent"))
        self.assertEqual(self.choose(force="vy", suggested_action={"vy": "silent"})["action"], "reply")
        self.history = [message("user", "Tôi nghĩ thầm ai biết mã?", ["user"], "thought")]
        self.assertIsNone(self.choose(suggested="vy", suggested_action={"vy": "reply"}))

    def test_group_question_all_observe_and_owed_must_answer(self):
        for cid in self.available:
            self.state["entities"][cid]["reaction_goal"] = "observe"
        self.state["owed"] = ["tuan"]
        result = self.choose(suggested="vy", suggested_action={"vy": "silent", "tuan": "silent"})
        self.assertEqual((result["speaker"], result["action"], result["cue"]),
                         ("tuan", "ask", "group_answer"))
        self.assertEqual(self.choose(target="vy")["action"], "silent")
        self.assertEqual(self.choose(force="vy")["action"], "reply")

    def test_group_question_prefers_person_willing_to_speak_over_owed_observer(self):
        self.state["entities"]["vy"]["reaction_goal"] = "observe"
        self.state["owed"] = ["vy"]
        result = self.choose(suggested="vy", suggested_action={"vy": "silent", "tuan": "reply"})
        self.assertEqual((result["speaker"], result["action"]), ("tuan", "reply"))

    def test_group_question_no_punctuation_and_quoted_question(self):
        for text in ("Mọi người nghĩ sao", "Có ai biết chuyện đó không", '“Mọi người nghĩ sao”',
                     '“Ủa vậy ai trong lớp mình bị đồn là thích bà Ngân nhỉ? Hiền à?”'):
            with self.subTest(text=text):
                self.history = [message("user", text, ["user", "vy", "tuan"])]
                self.assertTrue(reactions.is_group_question(self.history[0], self.available))
                self.assertIn(self.choose()["action"], ("ask", "reply"))
        for text in ("Mọi người nghĩ chuyện đó không đúng.", "Mọi người nghĩ sao tôi không rõ.", "Tôi tự hỏi có ai biết chuyện đó không?",
                     "Tôi nhớ câu ‘Có ai biết chuyện đó không’."):
            with self.subTest(text=text):
                self.history = [message("user", text, ["user", "vy", "tuan"])]
                self.assertFalse(reactions.is_group_question(self.history[0], self.available))

    def test_addressed_flag_comes_from_backend_not_internal_id(self):
        question = message("user", "Ánh ơi, bạn nghĩ sao?", ["user", "vy", "tuan"])
        question["events"][0].update(target_id="vy", is_addressed=True)
        self.assertFalse(reactions.is_group_question(question, self.available))
        question["events"][0]["text"] = "Mọi người nghĩ gì về Ánh?"
        question["events"][0]["is_addressed"] = False
        self.assertTrue(reactions.is_group_question(question, self.available))
        question["events"][0].pop("is_addressed")
        self.assertFalse(reactions.is_group_question(question, self.available))

    def test_mixed_private_and_group_question_only_heard_candidates(self):
        self.history = [{"speaker": "user", "events": [
            {"actor_id": "user", "kind": "whisper", "text": "SECRET", "witnesses": ["user", "vy"]},
            {"actor_id": "user", "kind": "speech", "text": "Mọi người nghĩ sao?", "witnesses": ["user", "tuan"]}]}]
        self.state["entities"]["vy"]["reaction_goal"] = "engage"
        result = self.choose(suggested="vy", suggested_action={"vy": "reply", "tuan": "silent"})
        self.assertEqual(result["speaker"], "tuan")
        self.assertEqual(result["cue"], "group_answer")
        self.assertNotIn("SECRET", str(result))
        self.assertFalse(reactions.is_group_question(self.history[0], ["vy"]))
        self.assertTrue(reactions.is_group_question(self.history[0], ["tuan"]))


if __name__ == "__main__":
    unittest.main()
