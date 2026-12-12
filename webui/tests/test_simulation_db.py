"""Transactional simulation persistence with isolated SQLite databases."""

import copy
import importlib.util
import tempfile
import threading
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location("simulation_test_db", Path(__file__).parents[1] / "db.py")
db = importlib.util.module_from_spec(spec)
spec.loader.exec_module(db)


class SimulationDbTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = str(Path(self.temp.name) / "test.db")
        self.state = {"simulation_enabled": True, "simulation_revision": 0, "clock": {"minute": 1}}
        self.pack = {"format": "world-v2"}
        self.saved = db.upsert_session("sim", "group", "Test", self.pack, self.state,
                                       [{"speaker": "command", "content": "/state"}], db_path=self.path)
        self.commit = {
            "type": "commit", "state": copy.deepcopy(self.state), "info": {},
            "turn": {"turn_id": 2, "speaker": "vy", "content": "Chào",
                     "channel_type": "in_person", "witnesses": ["user", "vy"],
                     "user_witnesses": ["user", "vy"],
                     "user_events": [{"kind": "whisper", "text": "Bí mật",
                                      "witnesses": ["user", "vy"]}]},
        }

    def test_create_save_commit_retry_and_roundtrip(self):
        self.assertEqual(self.saved["simulation_revision"], 0)
        self.assertIsNone(db.check_simulation_turn("sim", "req-a", 0, db_path=self.path))
        result = db.commit_simulation_turn("sim", "req-a", 0, self.commit, "Bí mật", db_path=self.path)
        self.assertEqual(result["state"]["simulation_revision"], 1)
        self.assertEqual(self.state["simulation_revision"], 0)
        self.assertEqual(self.commit["state"]["simulation_revision"], 0)
        self.assertEqual(db.check_simulation_turn("sim", "req-a", 0, db_path=self.path), result)
        self.assertEqual(db.commit_simulation_turn("sim", "req-a", 0, self.commit, "Bí mật", db_path=self.path), result)
        saved = db.get_session("sim", db_path=self.path)
        self.assertEqual(saved["state"]["simulation_revision"], 1)
        self.assertEqual([item["speaker"] for item in saved["history"]], ["command", "user", "vy"])
        self.assertEqual(saved["history"][1]["events"][0]["text"], "Bí mật")
        self.assertNotIn("user_events", saved["history"][2])
        with self.assertRaises(ValueError):
            db.commit_simulation_turn("sim", "req-b", 0, self.commit, "Bí mật", db_path=self.path)

    def test_manual_save_advances_revision_and_invalidates_cached_retry(self):
        result = db.commit_simulation_turn("sim", "req-a", 0, self.commit, "Bí mật", db_path=self.path)
        saved = db.get_session("sim", db_path=self.path)
        response = db.upsert_session("sim", "group", "Test", self.pack, result["state"],
                                     saved["history"], db_path=self.path)
        self.assertEqual(response["simulation_revision"], 2)
        with self.assertRaises(ValueError):
            db.check_simulation_turn("sim", "req-a", 0, db_path=self.path)
        with self.assertRaises(ValueError):
            db.upsert_session("sim", "group", "Stale", self.pack, result["state"], [], db_path=self.path)
        with self.assertRaises(ValueError):
            db.upsert_session("sim", "group", "Legacy", self.pack, {}, [], db_path=self.path)

    def test_legacy_cannot_be_upgraded_by_overwrite(self):
        db.upsert_session("legacy", "group", "Old", self.pack, {}, [], db_path=self.path)
        with self.assertRaises(ValueError):
            db.upsert_session("legacy", "group", "New", self.pack, self.state, [], db_path=self.path)
        self.assertEqual(db.get_session("legacy", db_path=self.path)["title"], "Old")
        self.assertNotIn("simulation_revision", db.upsert_session("legacy", "group", "Old 2",
                                                                   self.pack, {}, [], db_path=self.path))

    def test_competing_commits_accept_one(self):
        barrier = threading.Barrier(2)
        outcomes = []
        def send(request_id):
            barrier.wait()
            try:
                db.commit_simulation_turn("sim", request_id, 0, self.commit, "Chào", db_path=self.path)
                outcomes.append("ok")
            except ValueError:
                outcomes.append("conflict")
        workers = [threading.Thread(target=send, args=(request_id,)) for request_id in ("a", "b")]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join()
        self.assertCountEqual(outcomes, ["ok", "conflict"])
        self.assertEqual(len(db.get_session("sim", db_path=self.path)["history"]), 3)

    def test_validation_and_rollback(self):
        bad = copy.deepcopy(self.commit)
        bad["turn"]["content"] = ""
        with self.assertRaises(ValueError):
            db.commit_simulation_turn("sim", "bad", 0, bad, "Chào", db_path=self.path)
        self.assertEqual(db.get_session("sim", db_path=self.path)["state"]["simulation_revision"], 0)
        for revision in (True, -1, "0"):
            with self.assertRaises(ValueError):
                db.check_simulation_turn("sim", "bad", revision, db_path=self.path)
        with self.assertRaises(ValueError):
            db.check_simulation_turn("missing", "bad", 0, db_path=self.path)

    def test_snapshots_are_bounded_and_session_delete_removes_retry(self):
        state = copy.deepcopy(self.state)
        for index in range(12):
            current = copy.deepcopy(self.commit)
            current["state"] = copy.deepcopy(state)
            current["turn"]["turn_id"] = 2 * index + 2
            result = db.commit_simulation_turn("sim", f"req-{index}", index, current,
                                               "Chào", db_path=self.path)
            state = result["state"]
        saved = db.get_session("sim", db_path=self.path)
        self.assertEqual(sum("stateBefore" in item for item in saved["history"]), 18)
        self.assertTrue(db.delete_session("sim", db_path=self.path))
        recreated = db.upsert_session("sim", "group", "New", self.pack, self.state, [],
                                      db_path=self.path)
        self.assertEqual(recreated["simulation_revision"], 0)
        self.assertIsNone(db.check_simulation_turn("sim", "req-11", 0, db_path=self.path))


if __name__ == "__main__":
    unittest.main()
