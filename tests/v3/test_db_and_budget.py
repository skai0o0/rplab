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
            state = {"simulation_enabled": True, "simulation_revision": 0}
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

    def test_upsert_session_allows_v2_to_v3_upgrade_and_revision_increments(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = str(Path(tmp) / "upgrade.db")
            db.init_db(db_path)
            pack = {"id": "k25", "meta": {"name": "K25"}}
            history = [{"turn_id": 1, "speaker": "user", "content": "Chào mọi người"}]

            # 1. Legacy V2 save (no simulation_enabled)
            r_v2 = db.upsert_session("sess_v2", "group", "K25", pack, {"dia_diem": "phong_302"}, history, db_path=db_path)
            self.assertTrue(r_v2["ok"])
            self.assertNotIn("simulation_revision", r_v2)

            # 2. In-place V2 -> V3 upgrade (even without prior simulation_revision)
            r_v3_1 = db.upsert_session(
                "sess_v2",
                "group",
                "K25",
                pack,
                {"dia_diem": "phong_302", "simulation_enabled": True, "engine_version": "v3"},
                history,
                db_path=db_path,
            )
            self.assertTrue(r_v3_1["ok"])
            self.assertEqual(r_v3_1["simulation_revision"], 0)

            # 3. Subsequent V3 save using returned revision increments cleanly
            r_v3_2 = db.upsert_session(
                "sess_v2",
                "group",
                "K25",
                pack,
                {
                    "dia_diem": "phong_302",
                    "simulation_enabled": True,
                    "engine_version": "v3",
                    "simulation_revision": r_v3_1["simulation_revision"],
                },
                history + [{"turn_id": 2, "speaker": "kim_ngan", "content": "Chào"}],
                db_path=db_path,
            )
            self.assertEqual(r_v3_2["simulation_revision"], 1)

            # 4. Stale revision still rejected cleanly
            with self.assertRaises(ValueError):
                db.upsert_session(
                    "sess_v2",
                    "group",
                    "K25",
                    pack,
                    {"simulation_enabled": True, "simulation_revision": 0},
                    history,
                    db_path=db_path,
                )

            # 5. Explicit downgrade back to V2 succeeds
            r_back = db.upsert_session(
                "sess_v2",
                "group",
                "K25",
                pack,
                {"dia_diem": "phong_302", "simulation_enabled": False, "engine_version": "v2"},
                history,
                db_path=db_path,
            )
            self.assertTrue(r_back["ok"])


if __name__ == "__main__":
    unittest.main()
