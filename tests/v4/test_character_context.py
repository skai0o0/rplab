"""What reaches a character's prompt: the conversation first, nothing she could not know, nothing out of date."""

import copy
import unittest

from rplab.domains import presence
from rplab.epistemic import appraisal, memory, projection, scenes
from rplab.pipeline import compiler, orchestrator, pov, v3_pipeline
from tests.v3.test_continuity_and_k25 import make_k25_pack

ANH, BINH, HIEN = "duong_ngoc_anh", "nguyen_thanh_binh", "nguyen_minh_hien"
CLOCK = {"mode": "calendar", "year": 2026, "month": 10, "day": 17, "hour": 14, "minute": 0}


def at(hour, minute=0):
    return {**CLOCK, "hour": hour, "minute": minute}


def event(actor, text, witnesses, *, dstate="public_room", observers=(), clock=CLOCK, loc="phong_302"):
    return {"actor_id": actor, "kind": "speech", "delivery_state": dstate, "text": text, "location_id": loc,
            "clock": clock, "witnesses": list(witnesses), "observers": list(observers)}


def message(tid, actor, text, witnesses=("user", ANH, BINH), **kw):
    ev = event(actor, text, witnesses, **kw)
    return {"turn_id": tid, "speaker": actor, "content": text, "witnesses": ev["witnesses"],
            "delivery_state": ev["delivery_state"], "events": [ev]}


class Base(unittest.TestCase):
    def setUp(self):
        self.pack = make_k25_pack()
        self.state = presence.ensure_v3_state(self.pack, {"clock": copy.deepcopy(CLOCK)})
        for cid in ["user", *self.pack["characters"]]:
            self.state["entities"].setdefault(cid, {})["location_id"] = "phong_302" if cid in ("user", ANH, BINH) else "hanh_lang_t3"

    def prompt(self, history, speaker=ANH, **decision):
        dec = {"speaker": speaker, "lore_used": [], "active_modules": [], **decision}
        msgs, _, _ = orchestrator.compile_turn(self.pack, self.state, history, dec, [], {})
        return [m["content"] for m in msgs]


class SomeoneTextingNearby(Base):
    def texting(self, tid, text):
        return message(tid, BINH, text, [BINH, HIEN], dstate="remote_dm", observers=["user", ANH])

    def test_people_beside_see_the_gesture_and_never_the_message(self):
        seen = projection.seen_from_beside(
            self.pack, "*Bình ngả lưng ra ghế, gõ tin nhắn cho Hiển vì sốt ruột.*\n> mai đi xem phim không", [HIEN])
        self.assertIn("ngả lưng ra ghế", seen)
        for leak in ("phim", "Hiển", "tin nhắn", "sốt ruột"):
            self.assertNotIn(leak, seen)

    def test_a_run_of_texts_is_one_cue_and_not_the_message_to_answer(self):
        history = [message(1, "user", "Ánh xem giúp tôi phần kết luận với"), *[self.texting(i, f"> tin số {i}") for i in range(2, 7)]]
        for m in history[1:]:
            projection.describe_texting(self.pack, m["events"][0])
        seen = projection.project_history(history, [ANH])
        self.assertEqual(len(seen), 2)
        self.assertTrue(seen[-1]["glimpse"])
        self.assertEqual(projection.last_heard(history, ANH)["turn_id"], 1)
        tail = self.prompt(history)[2]
        self.assertIn("phần kết luận", tail)
        self.assertNotIn("tin số", "".join(self.prompt(history)))


class GoingOnAfterHerOwnMessage(Base):
    def setUp(self):
        super().setUp()
        self.asked = message(1, "user", "\"Ánh thấy bản nháp này sao?\"")

    def test_a_question_met_with_a_gesture_is_still_waiting(self):
        history = [self.asked, message(2, ANH, "*Ánh lật trang giấy, im lặng.*")]
        self.assertEqual(projection.unanswered_line(history)["turn_id"], 1)
        tail = self.prompt(history)[2]
        self.assertIn("vẫn đang chờ", tail)
        self.assertIn("bản nháp này sao", tail)

    def test_an_answered_question_is_not_asked_again(self):
        history = [self.asked, message(2, ANH, "\"Ổn rồi, chỉ cần sửa mở bài.\"")]
        self.assertIsNone(projection.unanswered_line(history))
        self.assertIn("đã đáp rồi", self.prompt(history)[2])

    def test_the_player_speaking_to_her_beats_what_she_was_doing(self):
        history = [message(1, ANH, "*Ánh xếp lại chồng sách.*"), message(2, "user", "\"Ánh ơi, nghe tôi hỏi chút.\"", ["user", ANH])]
        profile = appraisal.build_reaction_profiles(self.pack, self.state, history, {}, [ANH])[0]
        self.assertEqual(profile["role"], "addressed")
        self.assertFalse(profile["momentum"])


class OldStory(Base):
    def test_nothing_falls_between_the_summaries_and_the_conversation(self):
        history = [message(i, "user" if i % 2 else ANH, f"Ý số {i}. " + "Nói kỹ hơn. " * 40) for i in range(1, 91)]
        for end in range(1, len(history) + 1):
            due, reason, upto = scenes.scene_boundary_due(self.pack, self.state, history[:end])
            if due:
                scenes.consolidate_scene_deterministic(self.pack, self.state, history[:end], end_index=upto, reason=reason)
            start = compiler.v3_window_start(history[:end])
            self.assertLessEqual(start, self.state.get("summarized_upto") or 0, f"gap before message {start + 1} at {end}")
        conversation = self.prompt(history)[1]
        self.assertIn("Ý số 1.", conversation)  # the beginning, from the summaries
        self.assertIn("Ý số 90.", conversation)

    def test_a_chat_running_through_a_scene_is_one_summary_not_one_per_message(self):
        history = []
        for i in range(1, 13):
            history.append(message(i, "user", f"nói {i}") if i % 2 else message(
                i, BINH, f"> nhắn {i}", [BINH, HIEN], dstate="remote_dm", loc="phong_302" if i % 4 else "hanh_lang_t3"))
        added = scenes.consolidate_scene_deterministic(self.pack, self.state, history)["added_capsules"]
        self.assertEqual([c["witnesses"] for c in added], [sorted(["user", ANH, BINH]), sorted([BINH, HIEN])])
        self.assertEqual(added[1]["location_name"], "")  # a chat happens in no one place

    def test_an_arc_keeps_its_beginning_and_its_newest_part(self):
        for i in range(1, 41):
            scenes._fold_capsule_into_arc(self.pack, self.state, {
                "witnesses": ["user", ANH], "start_turn": i, "end_turn": i, "summary": f"Chuyện thứ {i}. " + "dài " * 30})
        pieces = scenes.arc_pieces(self.state["arc_summaries"][0])
        self.assertEqual([pieces[0]["start_turn"], pieces[1]["start_turn"], pieces[-1]["start_turn"]], [1, 2, 40])
        self.assertLessEqual(sum(len(p["text"]) for p in pieces), scenes.ARC_CHARS)
        self.assertEqual(len(scenes.arc_pieces({"summary": "Chuyện lưu từ bản cũ"})), 1)


class TheOpening(Base):
    def setUp(self):
        super().setUp()
        self.pack["opening"].update(narration="Nắng chiều xiên qua phòng họp.", user_start_location="phong_302")
        for entry in self.pack["cast"]:
            entry["start_location"] = "phong_302" if entry["char_id"] == ANH else "hanh_lang_t3"
        self.hello = [message(1, "user", "\"Chào Ánh.\"")]

    def test_only_whoever_was_there_remembers_it(self):
        self.assertIn("Nắng chiều xiên", self.prompt(self.hello)[1])
        self.assertNotIn("Nắng chiều xiên", "".join(self.prompt(self.hello, speaker=BINH)))

    def test_it_is_withheld_when_it_tells_a_secret_she_does_not_know(self):
        next(c for c in self.pack["cast"] if c["char_id"] == BINH)["secrets"] = [
            {"id": "s", "text": "Bình giấu bản nháp.", "known_by": [BINH], "keywords": ["phòng họp"]}]
        self.assertNotIn("Nắng chiều xiên", "".join(self.prompt(self.hello)))

    def test_a_person_s_name_among_the_keywords_of_a_secret_does_not_withhold_it(self):
        self.pack["opening"]["narration"] = "Nắng chiều xiên qua vai Ánh."
        next(c for c in self.pack["cast"] if c["char_id"] == BINH)["secrets"] = [
            {"id": "s", "text": "Bình giấu bản nháp của Ánh.", "known_by": [BINH], "keywords": ["ánh", "bản nháp"]}]
        self.assertIn("Nắng chiều xiên", self.prompt(self.hello)[1])

    def test_what_the_world_says_about_the_opening_is_dated_once_it_is_over(self):
        self.pack["clock"] = {"mode": "calendar", "start": {k: v for k, v in CLOCK.items() if k != "mode"}}
        entry = next(c for c in self.pack["cast"] if c["char_id"] == ANH)
        entry.update(role_in_world="Nhóm trưởng, đang đứng ở hành lang", goal="Xin chữ ký thầy")
        self.assertNotIn("lúc mở đầu", self.prompt(self.hello)[2])
        self.state["clock"] = at(16)
        later = self.prompt(self.hello)[2]
        self.assertIn("Vai trò trong thế giới lúc mở đầu (cách đây 2 giờ", later)
        self.assertIn("Việc bận tâm lúc mở đầu (cách đây 2 giờ", later)

    def test_opening_facts_expire_from_the_clock_the_story_opened_at(self):
        self.pack["clock"] = {"mode": "calendar", "start": {"year": 2026, "month": 10, "day": 17, "hour": 17, "minute": 45}}
        self.assertEqual(scenes.opening_clock(self.pack)["hour"], 17)
        self.state["clock"] = at(17, 50)
        self.assertEqual(scenes.since_opening(self.pack, self.state, ANH), "")


class PlainFacts(Base):
    def test_no_scores_and_no_ids_reach_the_writer(self):
        self.state["relationships"]["edges"].setdefault(ANH, {})["user"] = {
            "tag": "bạn cùng nhóm", "level": 88, "trust": 85, "friction": 0, "default": {"self": "tui", "call": "ông"}}
        self.state["claims"] = [{"subject": BINH, "predicate": "đang giữ_chìa khóa", "value": "true", "source_actor": "user",
                                 "witnesses": ["user", ANH], "turn_id": 1, "clock": at(13)}]
        history = [message(i, "user", "\"Ánh ơi.\"") for i in range(5, 8)]
        z4 = self.prompt(history)[2]
        self.assertNotIn("/100", z4)
        self.assertIn("rất thân, rất tin", z4)
        self.assertEqual(z4.count("bạn cùng nhóm"), 1)
        self.assertIn("từng nói · 13:00", z4)
        self.assertNotIn(BINH, z4)
        self.assertNotIn(": true", z4)

    def test_what_she_can_read_above_is_not_told_again_as_a_belief(self):
        self.state["claims"] = [{"subject": "user", "predicate": "muốn", "value": "về sớm", "source_actor": "user",
                                 "witnesses": ["user", ANH], "turn_id": 6, "clock": at(14)}]
        history = [message(i, "user", "\"Hôm nay về sớm nha.\"") for i in range(5, 8)]
        self.assertNotIn("từng nói", self.prompt(history)[2])
        self.assertEqual(memory.claim_text(self.pack, {"subject": "user", "predicate": "ở", "value": "phong_302"}),
                         f"{self.pack['user']['name']} ở: {self.pack['locations']['phong_302']['name']}")

    def test_first_words_line_only_for_someone_who_never_spoke(self):
        history = [message(1, ANH, "\"Chào.\""), *[message(i, "user", f"câu {i}") for i in range(2, 14)]]
        block = lambda who: pov.pov_block(self.pack, self.state, history, {}, speaker=who, around=["user"])  # noqa: E731
        self.assertNotIn("chưa lên tiếng", block(ANH))
        self.assertIn("chưa lên tiếng", block(BINH))

    def test_what_she_was_doing_before_goes_away_once_it_is_over(self):
        self.state["offscreen"] = {"doing": {ANH: {"text": "chép bài", "location_id": "phong_302", "clock": at(13, 50)}}}
        show = lambda history: pov.pov_block(self.pack, self.state, history, {}, speaker=ANH, around=["user"])  # noqa: E731
        self.assertIn("chép bài", show([]))
        self.assertNotIn("chép bài", show([message(1, ANH, "\"Xong rồi.\"")]))
        self.state["clock"] = at(15, 30)
        self.assertNotIn("chép bài", show([]))

    def test_rules_for_two_listeners_and_for_phones_only_in_those_scenes(self):
        room = [message(1, "user", "\"Chào mọi người.\"")]
        self.assertIn("MỘT TIN = MỘT NGƯỜI NGHE", self.prompt(room)[2])
        self.assertNotIn("rút điện thoại nhắn riêng", self.prompt(room)[2])
        self.assertIn("rút điện thoại nhắn riêng", self.prompt([message(1, "user", "*Tôi nhắn tin cho Hiển.*")])[2])
        self.state["entities"][BINH]["location_id"] = "hanh_lang_t3"
        self.assertNotIn("MỘT TIN = MỘT NGƯỜI NGHE", self.prompt([message(1, "user", "\"Chào Ánh.\"", ["user", ANH])])[2])


if __name__ == "__main__":
    unittest.main()
