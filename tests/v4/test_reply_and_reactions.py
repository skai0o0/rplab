"""Quote-to-reply and 1-5 reactions: storage, Logic payload, writer prompt."""

import os
import tempfile
import unittest

from rplab.domains.presence import ensure_v3_state
from rplab.pipeline import benchmark, compiler, stage1_logic
from rplab.storage import db
from web import server

ANH, NGAN = "duong_ngoc_anh", "kim_ngan"


class ReactionStoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path = os.path.join(self.tmp, "r.db")
        db.init_db(self.path)
        self.history = [
            {"turn_id": 1, "speaker": "user", "content": "chào"},
            {"turn_id": 2, "speaker": ANH, "content": "*Ánh ngẩng lên.* \"Gì đó?\""},
        ]

    def test_set_read_clear(self):
        db.set_reaction("s1", 2, self.history[1]["content"], 1, db_path=self.path)
        self.assertEqual(db.reactions_for("s1", self.history, db_path=self.path), {2: 1})
        db.set_reaction("s1", 2, self.history[1]["content"], 0, db_path=self.path)
        self.assertEqual(db.reactions_for("s1", self.history, db_path=self.path), {})

    def test_rating_dies_with_the_text_it_rated(self):
        db.set_reaction("s1", 2, self.history[1]["content"], 5, db_path=self.path)
        edited = [self.history[0], {**self.history[1], "content": "*Ánh cười.*"}]
        self.assertEqual(db.reactions_for("s1", edited, db_path=self.path), {})

    def test_level_out_of_range(self):
        with self.assertRaises(ValueError):
            db.set_reaction("s1", 2, "x", 7, db_path=self.path)


class ReplyTargetTest(unittest.TestCase):
    def test_reply_target(self):
        pack = benchmark._k25_pack()
        hist = [{"turn_id": 4, "speaker": NGAN, "content": "  Tối nay   rảnh không? "}]
        self.assertEqual(server._reply_target(pack, hist, {"turn_id": 4}),
                         {"turn_id": 4, "speaker": NGAN, "excerpt": "Tối nay rảnh không?"})
        self.assertIsNone(server._reply_target(pack, hist, {"turn_id": 9}))
        self.assertIsNone(server._reply_target(pack, [{"turn_id": 4, "speaker": "user", "content": "x"}], {"turn_id": 4}))


class LogicAndWriterSignalsTest(unittest.TestCase):
    def setUp(self):
        self.pack = benchmark._k25_pack()
        self.state = ensure_v3_state(self.pack, {"simulation_enabled": True})
        self.history = [
            {"turn_id": 1, "speaker": "user", "content": "Ánh ơi"},
            {"turn_id": 2, "speaker": ANH, "content": "*Ánh quay sang.* \"Sao?\"", "reaction": 1},
            {"turn_id": 3, "speaker": NGAN, "content": "*Ngân đẩy kính.* \"Tớ xong rồi.\"", "reaction": 5},
            {"turn_id": 4, "speaker": "user", "content": "Giỏi quá", "reply_to": {"turn_id": 3, "speaker": NGAN, "excerpt": "Tớ xong rồi."}},
        ]

    def test_logic_payload_carries_feedback_and_quote(self):
        p = stage1_logic.build_stage1_payload(
            self.pack, self.state, self.history, "Giỏi quá",
            candidate_states=[], candidate_durations=[], continuity_questions={},
            reply_to=self.history[-1]["reply_to"],
        )
        self.assertEqual([(f["speaker"], f["level"]) for f in p["player_feedback"]], [(ANH, 1), (NGAN, 5)])
        self.assertEqual(p["user_reply_to"]["speaker"], NGAN)
        self.assertIn("R10", stage1_logic.STAGE1_SYSTEM_PROMPT)
        self.assertIn("R11", stage1_logic.STAGE1_SYSTEM_PROMPT)

    def test_writer_signals(self):
        block = compiler._player_signals(self.pack, self.history, NGAN, "Nem")
        self.assertIn("ĐANG TRẢ LỜI TRÍCH DẪN", block)
        self.assertIn("tin của bạn", block)
        self.assertIn("rất không hài lòng", block)
        self.assertIn("rất hài lòng", block)


class ProjectionCarriesPlayerMetaTest(unittest.TestCase):
    def test_witness_view_keeps_reply_and_rating(self):
        from rplab.epistemic.projection import project_history
        hist = [
            {"turn_id": 1, "speaker": ANH, "content": "Ừ", "witnesses": ["user", ANH, NGAN], "reaction": 2},
            {"turn_id": 2, "speaker": "user", "content": "Sao?", "witnesses": ["user", ANH, NGAN],
             "reply_to": {"turn_id": 1, "speaker": ANH, "excerpt": "Ừ"}},
        ]
        view = project_history(hist, [NGAN], perspective="witness")
        self.assertEqual(view[0].get("reaction"), 2)
        self.assertEqual(view[1]["reply_to"]["speaker"], ANH)

    def test_unseen_quote_is_not_shown(self):
        pack = benchmark._k25_pack()
        hist = [{"turn_id": 5, "speaker": "user", "content": "ok", "reply_to": {"turn_id": 4, "speaker": ANH, "excerpt": "bí mật"}}]
        self.assertNotIn("bí mật", compiler._player_signals(pack, hist, NGAN, "Nem"))


if __name__ == "__main__":
    unittest.main()
