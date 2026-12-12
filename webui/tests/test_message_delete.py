"""Message deletion and trace invalidation on temporary SQLite only."""
import copy
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from webui.tests.test_group_turn_commit import server


class MessageDeleteTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.stack = [patch.object(server.db, "DB_PATH", str(Path(self.temp.name) / "test.db")),
                      patch.object(server.prompts, "TRACES_DIR", self.temp.name),
                      patch.dict(server.prompts._TRACE_MEM, {}, clear=True),
                      patch.dict(server.prompts._LAST_PREFIX, {}, clear=True)]
        for item in self.stack:
            item.start()
            self.addCleanup(item.stop)
        self.state = {"simulation_enabled": True, "simulation_revision": 0, "clock": {"hour": 14},
                      "entities": {"user": {"location_id": "yard"}}, "owed": ["vy"], "requested_replies": ["vy"]}
        self.history = [{"turn_id": 2, "speaker": "user", "content": "Một"},
                        {"turn_id": 4, "speaker": "vy", "content": "Hai"},
                        {"turn_id": 8, "speaker": "command", "content": "/state", "in_context": False},
                        {"turn_id": 10, "speaker": "user", "content": "Ba"},
                        {"turn_id": 11, "speaker": "vy", "content": "Bốn"}]
        server.db.upsert_session("test", "group", "Test", {"format": "world-v2"}, self.state, self.history)

    def endpoint(self, index, revision=0, sid="test"):
        handler = object.__new__(server.Handler)
        handler.path = "/api/group/delete-message"
        handler._body = lambda: json.dumps({"session_id": sid, "simulation_revision": revision, "index": index}).encode()
        result = {}
        handler._json = lambda body, code=200: result.update(body=body, code=code)
        handler.do_POST()
        return result

    def test_middle_deletion_preserves_later_messages_and_world(self):
        result = self.endpoint(1)
        self.assertEqual(result["code"], 200)
        self.assertEqual([m["turn_id"] for m in result["body"]["history"]], [2, 8, 10, 11])
        self.assertEqual(result["body"]["state"]["clock"], self.state["clock"])
        self.assertEqual(result["body"]["state"]["entities"], self.state["entities"])
        self.assertEqual(result["body"]["state"]["owed"], ["vy"])
        self.assertEqual(result["body"]["state"]["simulation_revision"], 1)
        self.assertEqual(server.db.get_session("test")["history"], result["body"]["history"])
        self.assertEqual(self.endpoint(1)["code"], 409)
        self.assertEqual(server.db.get_session("test")["history"], result["body"]["history"])

    def test_latest_user_assistant_or_command_clear_pending(self):
        for index in (3, 4):
            with self.subTest(index=index):
                sid = f"case-{index}"
                server.db.upsert_session(sid, "group", sid, {"format": "world-v2"}, self.state, self.history)
                result = self.endpoint(index, sid=sid)
                self.assertEqual(result["code"], 200)
                self.assertEqual(result["body"]["state"]["owed"], [])
                self.assertEqual(result["body"]["state"]["requested_replies"], [])
        result = self.endpoint(2)
        self.assertEqual(result["code"], 200)
        self.assertEqual(result["body"]["state"]["owed"], ["vy"])

    def test_trace_memory_sqlite_legacy_and_commit_cache_are_invalidated(self):
        server.prompts.save_trace("test", {"turn_id": 2, "zones_info": {"prefix_hash": "earlier"}})
        server.prompts.save_trace("test", {"turn_id": 4, "zones_info": {"prefix_hash": "later"}})
        server.prompts.save_trace("other", {"turn_id": 4, "zones_info": {"prefix_hash": "other"}})
        Path(self.temp.name, "test.jsonl").write_text(json.dumps({"turn_id": 10, "output": {"final": "stale"}}) + "\n", encoding="utf-8")
        with server.db._db() as conn:
            conn.execute("INSERT INTO simulation_commits VALUES (?, ?, ?, ?)", ("test", "old", 0, "{}"))
        self.assertEqual(self.endpoint(1)["code"], 200)
        self.assertIsNotNone(server.prompts.load_trace("test", 2))
        self.assertIsNone(server.prompts.load_trace("test", 4))
        self.assertIsNone(server.prompts.load_trace("test", 10))
        self.assertIsNotNone(server.prompts.load_trace("other", 4))
        self.assertEqual(server.db.get_last_prefix_hash("test"), "earlier")
        with server.db._db() as conn:
            self.assertIsNone(conn.execute("SELECT * FROM simulation_commits WHERE session_id='test'").fetchone())
        server.prompts._TRACE_MEM.clear()
        self.assertIsNone(server.prompts.load_trace("test", 10))

    def test_late_writer_trace_cannot_restore_deleted_history(self):
        stale_trace = {"turn_id": 11, "zones_info": {"prefix_hash": "stale"},
                       "replay_ctx": {"state_before": {"simulation_enabled": True, "simulation_revision": 0}}}
        # Commit that produced the trace, then delete a message before the trace is saved.
        with server.db._db() as conn:
            state = copy.deepcopy(self.state)
            state["simulation_revision"] = 1
            conn.execute("UPDATE sessions SET state_json=? WHERE id='test'", (json.dumps(state),))
        self.assertEqual(self.endpoint(1, revision=1)["code"], 200)
        result = server.prompts.save_trace("test", stale_trace)
        self.assertEqual(result["cache_status"], "stale")
        self.assertIsNone(server.prompts.load_trace("test", 11))

    def test_validate_revision_mode_and_index(self):
        for index in (-1, True, 99, "1"):
            self.assertEqual(self.endpoint(index)["code"], 400)
        self.assertEqual(self.endpoint(0, revision=True)["code"], 400)
        self.assertEqual(self.endpoint(0, sid="missing")["code"], 404)
        server.db.upsert_session("legacy", "group", "Legacy", {}, {"simulation_enabled": False}, self.history)
        self.assertEqual(self.endpoint(0, sid="legacy")["code"], 404)
        server.db.upsert_session("single", "single", "Single", {}, self.state, self.history)
        self.assertEqual(self.endpoint(0, sid="single")["code"], 404)

    def test_concurrent_deletes_same_revision_do_not_delete_twice(self):
        results = []
        threads = [threading.Thread(target=lambda: results.append(self.endpoint(1)["code"])) for _ in range(2)]
        for thread in threads: thread.start()
        for thread in threads: thread.join()
        self.assertEqual(sorted(results), [200, 409])
        self.assertEqual(len(server.db.get_session("test")["history"]), 4)

    def test_next_id_uses_commands_and_handles_legacy(self):
        self.assertEqual(server.group.next_turn_id(self.history), 12)
        self.assertEqual(server.group.next_turn_id([{"speaker": "user"}, {"speaker": "vy"},
                                                     {"speaker": "command", "turn_id": 20}]), 21)
        self.assertEqual(server.group.next_turn_id([{"speaker": "user"}, {"speaker": "vy"}]), 3)

    def test_simulation_next_turn_id_after_delete_includes_command(self):
        from webui.tests.test_simulation_turn import SimulationTurnTests
        scenario = SimulationTurnTests()
        scenario.setUp()
        history = [{"turn_id": 2, "speaker": "user", "content": "Trước đó"},
                   {"turn_id": 7, "speaker": "command", "content": "/state", "in_context": False},
                   {"turn_id": 5, "speaker": "vy", "content": "Chào"}]
        server.db.upsert_session("simulation-test", "group", "Test", scenario.pack, scenario.state, history)
        result = self.endpoint(2, sid="simulation-test")
        self.assertEqual(result["code"], 200)
        scenario.state = result["body"]["state"]
        events, _ = scenario.run_turn("Vy ơi, chào bạn.", force="vy", real_db=True)
        commit = next(event for event in events if event["type"] == "commit")
        self.assertEqual(commit["turn"]["turn_id"], 9)
        saved = server.db.get_session("simulation-test")
        self.assertEqual([entry["turn_id"] for entry in saved["history"]], [2, 7, 8, 9])


if __name__ == "__main__":
    unittest.main()
