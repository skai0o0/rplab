import io
import json
import os
import tempfile
import time
import unittest

from rplab.providers import llm, spend
from rplab.storage import db, vault_ctx


def _sse(*events):
    lines = [f"data: {json.dumps(e)}\n".encode() for e in events] + [b"data: [DONE]\n"]
    return io.BytesIO(b"".join(lines))


class SpendLedgerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "t.db")
        spend.enable(self.path)

    def tearDown(self):
        spend.disable()
        self.tmp.cleanup()

    def _stream(self, events):
        o = {"provider": "openrouter", "model": "google/gemma-4-31b-it"}
        return llm.stream_openai(
            [{"role": "user", "content": "hi"}], o,
            env_fn=lambda name: "k", open_stream_fn=lambda url, body, headers: _sse(*events),
        )

    def test_writer_stream_records_real_cache_and_tags(self):
        events = [
            {"id": "gen-1", "provider": "Inferact vLLM", "choices": [{"delta": {"content": "Chào"}}]},
            {"id": "gen-1", "choices": [], "usage": {
                "prompt_tokens": 5000, "completion_tokens": 300, "cost": 0.0002,
                "prompt_tokens_details": {"cached_tokens": 4000},
                "completion_tokens_details": {"reasoning_tokens": 200},
            }},
        ]
        with vault_ctx.use({"id": "v1", "owner": False, "keys": {}}), spend.tag(session="s1", route="/api/group/turn"), \
                spend.purpose("writer"):
            out = list(self._stream(events))
        usage = [e for e in out if e["type"] == "usage"][0]
        self.assertEqual(usage["cached_tokens"], 4000)
        rep = db.spend_summary(since=time.time() - 60, vault_id="v1", owner=False, db_path=self.path)
        self.assertEqual(rep["total"]["calls"], 1)
        row = rep["by_purpose"][0]
        self.assertEqual((row["name"], row["cached_tokens"], row["reasoning_tokens"]), ("writer", 4000, 200))
        self.assertEqual(rep["by_route"][0]["name"], "/api/group/turn")
        self.assertAlmostEqual(rep["total"]["cost"], 0.0002)

    def test_stopped_stream_still_leaves_a_failed_row(self):
        events = [{"id": "gen-2", "provider": "X", "choices": [{"delta": {"content": "a"}}]}] * 3
        gen = self._stream(events)
        next(gen)  # request
        next(gen)  # first chunk, then the user presses stop
        gen.close()
        rep = db.spend_summary(since=time.time() - 60, db_path=self.path)
        self.assertEqual((rep["total"]["calls"], rep["total"]["failed"]), (1, 1))

    def test_other_vault_does_not_see_owner_rows(self):
        spend.record({"cost": 0.01}, model="m")  # no vault: the server's own key
        with vault_ctx.use({"id": "friend", "owner": False, "keys": {}}):
            spend.record({"cost": 0.02}, model="m")
        friend = db.spend_summary(since=0, vault_id="friend", owner=False, db_path=self.path)
        owner = db.spend_summary(since=0, vault_id="me", owner=True, db_path=self.path)
        self.assertAlmostEqual(friend["total"]["cost"], 0.02)
        self.assertAlmostEqual(owner["total"]["cost"], 0.01)

    def test_disabled_ledger_writes_nothing(self):
        spend.disable()
        spend.record({"cost": 1.0}, model="m")
        self.assertEqual(db.spend_summary(since=0, db_path=self.path)["total"]["calls"], 0)


if __name__ == "__main__":
    unittest.main()
