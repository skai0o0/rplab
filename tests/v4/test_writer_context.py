"""What the Writer is given and where: live facts near the message, stored data in readable form."""

import copy
import unittest

from rplab.domains import presence
from rplab.epistemic import memory, projection
from rplab.pipeline import compiler, orchestrator, v3_pipeline
from rplab.text.clip import clip_sentences
from tests.v3.test_continuity_and_k25 import make_k25_pack

ANH, BINH, HIEN = "duong_ngoc_anh", "nguyen_thanh_binh", "nguyen_minh_hien"
CLOCK = {"mode": "calendar", "year": 2026, "month": 10, "day": 17, "hour": 14, "minute": 0}


def _event(text, loc, hour, minute, dstate="public_room"):
    who = ["user", ANH, BINH]
    return {"actor_id": "user", "kind": "speech", "delivery_state": dstate, "text": text, "location_id": loc,
            "clock": {**CLOCK, "hour": hour, "minute": minute}, "witnesses": who, "observers": []}


def _message(turn_id, text, *scene, **kw):
    ev = _event(text, *scene, **kw)
    return {"turn_id": turn_id, "speaker": "user", "content": text, "witnesses": ev["witnesses"], "events": [ev]}


class WriterPromptTests(unittest.TestCase):
    def _prompt(self, history=None, change=None, tics=None):
        pack = make_k25_pack()
        if tics:
            pack["characters"][ANH]["voice"]["modes"] = {"in_person": {"tics": tics}}
        state = presence.ensure_v3_state(pack, {})
        history = history or [{"turn_id": 1, "speaker": "user", "content": '*Tôi quay sang Ánh* "Slide xong chưa?"'}]
        dec, state, _ = v3_pipeline.route_v3_turn(
            "", "", "", pack, state, history, new_user_turn=True, options={"chain_max": 0}, force=ANH)
        if change:
            change(state)
        return orchestrator.compile_turn(pack, state, history, dec, [], {})[0]

    def test_the_settled_position_is_the_last_thing_before_the_cue(self):
        pack = make_k25_pack()
        state = presence.ensure_v3_state(pack, {})
        history = [{"turn_id": 1, "speaker": "user", "content": '*Tôi quay sang Ánh* "Làm nốt slide giúp mình nhé?"'}]
        dec, state, _ = v3_pipeline.route_v3_turn(
            "", "", "", pack, state, history, new_user_turn=True, options={"chain_max": 0}, force=ANH)
        dec["_v3_appraisal"] = {"id": ANH, "toward": "user", "stance_label": "Bình thản", "intensity_label": "Vừa phải",
                                "position": "refuse", "position_label": "từ chối"}
        z4 = orchestrator.compile_turn(pack, state, history, dec, [], {})[0][-1]["content"]
        *_, position, cue = z4.split("\n\n")
        self.assertTrue(position.startswith(f"{compiler.name_of(pack, ANH)} đã chốt với điều") and "từ chối" in position, position)
        self.assertTrue(cue.startswith("(Viết lượt"), cue)
        self.assertEqual(z4.count("đã chốt với điều"), 1)

    def test_body_state_set_by_the_player_reaches_the_writer(self):
        def cast(state):
            state["entities"][ANH]["physical_state"] = {"tay phải": "đang bó bột"}
            state["entities"][BINH]["physical_state"] = {"túi áo": "giấu một lá thư"}

        z4 = self._prompt(change=cast)[-1]["content"]
        self.assertIn("tay phải: đang bó bột", z4)
        self.assertNotIn("lá thư", z4)  # what another character carries is not hers to know

    def test_a_catchphrase_just_used_rests(self):
        z4 = self._prompt(tics=["Ý là…", "Hiểu hông?", "Đụ mẹ"], history=[
            {"turn_id": 1, "speaker": ANH, "content": '"Ý là mình mệt."', "witnesses": ["user", ANH]},
            {"turn_id": 2, "speaker": "user", "content": '*Tôi quay sang Ánh* "Slide xong chưa?"'},
        ])[-1]["content"]
        self.assertIn('lượt này cho nghỉ: "Ý là".', z4.split("[TRÁNH LẶP")[1])
        self.assertIn("- Câu cửa miệng (dùng thỉnh thoảng): Hiểu hông? / Đụ mẹ\n", z4)

    def test_history_says_where_and_when_once_per_scene(self):
        locs = list(make_k25_pack()["locations"])
        a, b = locs[0], locs[1]
        z3 = self._prompt([
            _message(1, "Một.", a, 14, 0), _message(2, "Hai.", a, 14, 4),
            _message(3, "Ba.", b, 14, 5), _message(4, "Bốn.", b, 14, 40),
            {"turn_id": 5, "speaker": "user", "content": "Năm."},
        ])[1]["content"]
        self.assertNotIn("[Cảnh: ", z3[z3.index("Một."):z3.index("Hai.")])
        self.assertLess(z3.index("14:05]"), z3.index("Ba."))
        self.assertLess(z3.index("14:40]"), z3.index("Bốn."))

    def test_a_phone_message_does_not_tell_where_its_sender_is(self):
        msg = _message(1, "Tui tới liền.", "can_tin", 14, 0, dstate="remote_dm")
        seen = projection.project_history([msg], [ANH], perspective="witness")
        self.assertEqual(seen[0]["content"], "Tui tới liền.")
        self.assertNotIn("scene", seen[0])


class StoredDataTests(unittest.TestCase):
    def setUp(self):
        self.pack = make_k25_pack()

    def test_ids_become_names(self):
        out = memory.with_names(self.pack, f"{ANH} tình trạng: ngồi cạnh user, username giữ nguyên")
        self.assertNotIn(ANH, out)
        self.assertIn(f"cạnh {self.pack['user']['name']},", out)
        self.assertIn("username", out)

    def test_a_plan_is_not_given_to_whoever_overheard_it(self):
        name_of = lambda c: {"user": "Nem", ANH: "Ánh", BINH: "Bình"}[c]  # noqa: E731
        plan = {"text": "đi xem phim với bạn gái", "with_actors": [], "turn_id": 72, "witnesses": ["user", ANH, BINH]}
        self.assertFalse(memory.plan_concerns(plan, ANH))
        line = memory.plan_line(self.pack, plan, ANH, name_of)
        self.assertIn("Nem nhắc ở lượt #72", line)
        self.assertIn("Ánh đừng tự nhận", line)
        mine = {**copy.deepcopy(plan), "with_actors": [ANH]}
        self.assertTrue(memory.plan_concerns(mine, ANH))
        self.assertFalse(memory.plan_concerns(mine, BINH))
        self.assertNotIn("đừng tự nhận", memory.plan_line(self.pack, mine, ANH, name_of))
        self.assertTrue(memory.plan_concerns({**plan, "witnesses": ["user", ANH]}, ANH))
        # A plan the characters made themselves is not put in the player's mouth.
        own = {**mine, "atom_key": "k", "due_clock": {**CLOCK, "hour": 19, "minute": 30}}
        line = memory.plan_line(self.pack, own, ANH, name_of)
        self.assertNotIn("Nem nhắc", line)
        self.assertIn("gồm Ánh", line)
        self.assertIn("19:30", line)

    def test_recalled_text_ends_at_a_sentence(self):
        text = "Câu một khá dài để vượt nửa giới hạn. Câu hai bị cắt giữa chừng."
        self.assertEqual(clip_sentences(text, 50), "Câu một khá dài để vượt nửa giới hạn.")
        self.assertEqual(clip_sentences("một hai ba bốn năm", 12), "một hai ba…")
        self.assertEqual(clip_sentences("ngắn", 12), "ngắn")

    def test_voice_notes_keep_everything_but_the_fixed_pair(self):
        strip = compiler._without_pronoun_rules
        self.assertEqual(
            strip("Khẩu ngữ Nam Bộ. Xưng hô cố định với Nem: tao – mày/Nem. Không giọng trợ lý."),
            "Khẩu ngữ Nam Bộ. Không giọng trợ lý.")
        self.assertEqual(
            strip("Nói thong thả; hay gọi trêu 'cưng' lúc chỉ có hai chị em, còn bình thường xưng chị - em."),
            "Nói thong thả; hay gọi trêu 'cưng' lúc chỉ có hai chị em")
        self.assertEqual(strip("Nhỏ nhẹ, lễ phép."), "Nhỏ nhẹ, lễ phép.")


if __name__ == "__main__":
    unittest.main()
