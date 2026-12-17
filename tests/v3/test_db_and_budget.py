import json
import tempfile
import unittest
from pathlib import Path

from rplab.pipeline import request_budget as rb
from rplab.storage import db


class DbAndBudgetTests(unittest.TestCase):
    def test_embedding_cache_roundtrip_and_invalidation(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = str(Path(tmp) / "test.db")
            db.init_db(db_path)

            pack = {"id": "w1", "meta": {"name": "Test"}}
            state = {"simulation_revision": 0}
            history = [{"turn_id": 1, "speaker": "user", "content": "Chào Bình", "events": [{"actor_id": "user", "kind": "speech", "text": "Chào Bình"}]}]
            db.upsert_session("sess1", "group", "Test", pack, state, history, db_path=db_path)

            written = db.put_cached_embeddings(
                "qwen/qwen3-embedding-8b",
                "session:sess1",
                [("turn:1:0", "hash1", [0.6, 0.8])],
                db_path=db_path,
            )
            self.assertEqual(written, 1)
            cached = db.get_cached_embeddings("qwen/qwen3-embedding-8b", "session:sess1", ["turn:1:0"], db_path=db_path)
            self.assertEqual(cached["turn:1:0"][0], "hash1")
            self.assertEqual(cached["turn:1:0"][1], [0.6, 0.8])

            # Editing turn 1 message invalidates its cached embedding
            db.edit_simulation_message("sess1", 0, 0, "Chào Ánh", "sess1", db_path=db_path)
            after_edit = db.get_cached_embeddings("qwen/qwen3-embedding-8b", "session:sess1", ["turn:1:0"], db_path=db_path)
            self.assertEqual(after_edit, {})

            # Re-add and verify delete_session wipes session cache
            db.put_cached_embeddings(
                "qwen/qwen3-embedding-8b",
                "session:sess1",
                [("turn:2:0", "hash2", [0.1, 0.9])],
                db_path=db_path,
            )
            self.assertTrue(db.delete_session("sess1", db_path=db_path))
            after_del = db.get_cached_embeddings("qwen/qwen3-embedding-8b", "session:sess1", ["turn:2:0"], db_path=db_path)
            self.assertEqual(after_del, {})

    def test_request_budget_caps_3_llm_roles_and_tracks_embedding_separately(self):
        with rb.turn(limit=3) as budget:
            with rb.role("logic"):
                rb.before_send()
                rb.record_usage({"prompt_tokens": 100, "completion_tokens": 20, "cost": 0.001})
            with rb.role("decision"):
                rb.before_send()
                rb.record_usage({"total_tokens": 80, "cost": 0.0005})
            with rb.role("writer"):
                rb.before_send()
                rb.first_token()
                rb.record_usage({"total_tokens": 200, "cost": 0.002})

            # Embedding telemetry does NOT trip the 3-LLM-role budget
            rb.record_embedding_usage(tokens=32, cost=0.00001, elapsed_ms=14.2)

            # A 4th LLM request is blocked
            with rb.role("writer"):
                with self.assertRaises(rb.BudgetExceeded):
                    rb.before_send()

            report = budget.report()
            self.assertEqual(report["requests"], 3)
            self.assertEqual(report["blocked"], 1)
            self.assertEqual(report["total_tokens"], 400)
            self.assertEqual(report["embedding_calls"], 1)
            self.assertEqual(report["embedding_tokens"], 32)

    def test_group_sessions_carry_a_revision_and_old_saves_migrate_on_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = str(Path(tmp) / "upgrade.db")
            db.init_db(db_path)
            pack = {"id": "k25", "meta": {"name": "K25"}}
            history = [{"turn_id": 1, "speaker": "user", "content": "Chào mọi người"}]
            legacy = {
                "clock": {"mode": "calendar", "year": 2026, "month": 10, "day": 17, "hour": 9, "minute": 0},
                "entities": {"user": {"location_id": "phong_302"}},
                "dia_diem": "phong_302", "co_mat": [], "tom_tat": "x",
                "simulation_enabled": True, "engine_version": "v3", "three_request_mode": True,
            }
            # A save from before the state had a version, written as the old server stored it.
            with db._db(db_path) as conn:
                conn.execute(
                    "INSERT INTO sessions (id, mode, title, pack_json, state_json, history_json, turn_count, created_at, updated_at)"
                    " VALUES (?, 'group', 'K25', ?, ?, ?, 1, 0, 0)",
                    ("old", json.dumps(pack), json.dumps(legacy), json.dumps(history)),
                )
            loaded = db.get_session("old", db_path=db_path)["state"]
            self.assertEqual(loaded["state_version"], 1)
            self.assertEqual(loaded["simulation_revision"], 0)
            for key in ("dia_diem", "co_mat", "tom_tat", "simulation_enabled", "engine_version", "three_request_mode"):
                self.assertNotIn(key, loaded)
            self.assertEqual(loaded["entities"]["user"]["location_id"], "phong_302")

            # The next save checks and moves its revision like any other session.
            saved = db.upsert_session("old", "group", "K25", pack, loaded, history, db_path=db_path)
            self.assertEqual(saved["simulation_revision"], 1)
            with self.assertRaises(ValueError):
                db.upsert_session("old", "group", "K25", pack, loaded, history, db_path=db_path)

            # A new group session starts at revision 0 even when the client sends none.
            fresh = db.upsert_session("new", "group", "K25", pack, {"x": 1}, history, db_path=db_path)
            self.assertEqual(fresh["simulation_revision"], 0)
            with self.assertRaises(ValueError):
                db.upsert_session("other", "group", "K25", pack, {"simulation_revision": 3}, history, db_path=db_path)

if __name__ == "__main__":
    unittest.main()
