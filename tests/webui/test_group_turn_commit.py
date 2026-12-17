"""The turn's commit boundary: a turn is saved whole or not at all.

Runs real turns through the engine with the snapshot harness (fake model transport, fresh database).
"""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.golden.harness import Scene, play
from web import server


def _types(record, turn=1):
    """Event types of the n-th recorded turn (0 is session creation's first turn, if any)."""
    turns = [t for t in record["turns"] if "events" in t]
    return [e["type"] for e in turns[turn - 1]["events"]]


def _run(actions):
    with tempfile.TemporaryDirectory() as tmp:
        return play(Scene("commit", "commit boundary", actions), Path(tmp))


class TurnCommitTests(unittest.TestCase):
    def test_success_commits_after_the_stream_and_saves_the_reply(self):
        record = _run([{"text": "Chào Vy nha.", "writer": ['  *Vy cười.* "Chào ông."  '], "no_chain": True}])
        types = _types(record)
        self.assertIn("commit", types)
        self.assertLess(types.index("content"), types.index("commit"))
        self.assertNotIn("error", types)
        history = record["final"]["history"]
        self.assertEqual(history[-1]["content"], '*Vy cười.* "Chào ông."')
        self.assertEqual(history[-2]["speaker"], "user")

    def test_writer_error_after_partial_content_does_not_commit(self):
        before = _run([])["final"]["history"]
        record = _run([{"text": "Chào Vy nha.", "writer": [{"partial": "*Vy mở"}], "no_chain": True}])
        types = _types(record)
        self.assertIn("content", types)
        self.assertIn("error", types)
        self.assertNotIn("commit", types)
        self.assertEqual(len(record["final"]["history"]), len(before))

    def test_empty_writer_does_not_commit(self):
        before = _run([])["final"]["history"]
        record = _run([{"text": "Chào Vy nha.", "writer": [""], "no_chain": True}])
        types = _types(record)
        self.assertIn("error", types)
        self.assertNotIn("commit", types)
        self.assertEqual(len(record["final"]["history"]), len(before))

    def test_failed_state_commit_does_not_save_the_turn(self):
        before = _run([])["final"]["history"]

        def broken(*args, **kwargs):
            raise RuntimeError("commit failed")

        with patch.object(server.v3_pipeline, "commit_v3_npc_reply", broken):
            record = _run([{"text": "Chào Vy nha.", "no_chain": True}])
        types = _types(record)
        self.assertIn("error", types)
        self.assertNotIn("commit", types)
        self.assertEqual(len(record["final"]["history"]), len(before))

    def test_trace_failure_does_not_fail_a_committed_turn(self):
        def broken(*args, **kwargs):
            raise OSError("trace failed")

        with patch.object(server.prompts, "save_trace", broken):
            record = _run([{"text": "Chào Vy nha.", "no_chain": True}])
        types = _types(record)
        self.assertIn("commit", types)
        self.assertIn("done", types)
        self.assertNotIn("error", types)


if __name__ == "__main__":
    unittest.main()
