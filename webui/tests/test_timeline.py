"""SQLite timeline and Player endpoint regression tests, without real model calls."""
import copy
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from gate_eval.eval_background import fixture
from webui.tests.test_group_turn_commit import server


class TimelineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        for item in (patch.object(server.db, "DB_PATH", str(Path(self.temp.name) / "timeline.db")),
                     patch.object(server.prompts, "TRACES_DIR", self.temp.name),
                     patch.dict(server.prompts._TRACE_MEM, {}, clear=True),
                     patch.dict(server.prompts._LAST_PREFIX, {}, clear=True)):
            item.start()
            self.addCleanup(item.stop)
        self.pack, self.state = fixture()
        self.state["hard_memory"].append({"id": "secret", "text": "SECRET-NPC-592", "known_by": ["vy"]})
        self.state["entities"]["vy"]["reaction_goal"] = "protect"
        self.history = [
            {"turn_id": 1, "speaker": "user", "content": "Chào", "events": [
                {"actor_id": "user", "kind": "speech", "text": "Chào", "witnesses": ["user", "tuan"]}]},
            {"turn_id": 2, "speaker": "vy", "content": "SECRET-NPC-592", "events": [
                {"actor_id": "vy", "kind": "speech", "text": "SECRET-NPC-592", "witnesses": ["vy", "khanh"]}]},
            {"turn_id": 3, "speaker": "command", "content": "/admin KEY-SECRET", "in_context": False}]
        server.db.upsert_session("origin", "group", "Test", self.pack, self.state, self.history)

    def post(self, path, body):
        handler = object.__new__(server.Handler)
        handler.path = path
        handler._body = lambda: json.dumps(body, ensure_ascii=False).encode()
        result = {}
        handler._json = lambda payload, code=200: result.update(code=code, body=payload)
        handler.do_POST()
        return result

    def timeline(self, action, revision=0, **kwargs):
        return self.post("/api/group/timeline", {"session_id": "origin", "simulation_revision": revision, "action": action, **kwargs})

    def test_checkpoint_branch_preview_apply_restore_and_isolation(self):
        checkpoint = self.timeline("checkpoint", label="Trước")
        self.assertEqual(checkpoint["code"], 200)
        cid = checkpoint["body"]["checkpoints"][0]["id"]
        before = server.db.get_session("origin")
        changes = {"actor_id": "vy", "target_id": "tuan", "level": 17}
        preview = self.timeline("preview", changes=changes)
        self.assertTrue(preview["body"]["diff"])
        self.assertEqual(server.db.get_session("origin"), before)
        branch = self.timeline("branch", checkpoint_id=cid, label="Nhánh")
        child_id = branch["body"]["branch_id"]
        child = server.db.get_session(child_id)
        self.assertEqual(child["state"]["simulation_revision"], 0)
        self.assertEqual(child["title"], "Nhánh")
        self.assertEqual(child["history"], self.history)
        self.assertEqual(server.db.get_session("origin"), before)
        changed = self.timeline("apply", changes=changes)
        self.assertEqual(changed["body"]["state"]["simulation_revision"], 1)
        self.assertEqual(len(changed["body"]["checkpoints"]), 2)
        self.assertEqual(self.timeline("apply", changes=changes)["code"], 409)
        self.assertEqual(server.db.get_session(child_id), child)
        restored = self.timeline("restore", revision=1, checkpoint_id=cid)
        self.assertEqual(restored["body"]["state"]["simulation_revision"], 2)
        self.assertEqual({k: v for k, v in restored["body"]["state"].items() if k != "simulation_revision"},
                         {k: v for k, v in before["state"].items() if k != "simulation_revision"})
        self.assertEqual(restored["body"]["history"], self.history)
        self.assertEqual(server.db.get_session(child_id), child)
        self.assertEqual(self.post("/api/group/timeline", {"session_id": child_id, "simulation_revision": 0,
                         "action": "restore", "checkpoint_id": cid})["code"], 404)

    def test_restore_invalidates_trace_and_cached_commit_only_for_session(self):
        cid = self.timeline("checkpoint", label="Trước")["body"]["checkpoints"][0]["id"]
        server.prompts.save_trace("origin", {"turn_id": 2, "zones_info": {"prefix_hash": "private"}})
        server.prompts.save_trace("other", {"turn_id": 2, "zones_info": {"prefix_hash": "other"}})
        with server.db._db() as conn:
            conn.execute("INSERT INTO simulation_commits VALUES (?, ?, ?, ?)", ("origin", "old", 0, "{}"))
        self.assertEqual(self.timeline("restore", checkpoint_id=cid)["code"], 200)
        self.assertIsNone(server.prompts.load_trace("origin", 2))
        self.assertIsNotNone(server.prompts.load_trace("other", 2))
        with server.db._db() as conn:
            self.assertIsNone(conn.execute("SELECT * FROM simulation_commits WHERE session_id='origin'").fetchone())

    def test_concurrent_apply_rejects_stale_and_creates_one_checkpoint(self):
        results = []
        changes = {"actor_id": "vy", "mood": "happy"}
        threads = [threading.Thread(target=lambda: results.append(self.timeline("apply", changes=changes)["code"])) for _ in range(2)]
        for thread in threads: thread.start()
        for thread in threads: thread.join()
        self.assertEqual(sorted(results), [200, 409])
        self.assertEqual(len(self.timeline("list", revision=1)["body"]["checkpoints"]), 1)

    def test_player_projection_and_turn_retry_do_not_leak_internal_sse(self):
        viewed = self.post("/api/group/player", {"session_id": "origin", "action": "view"})
        self.assertEqual(viewed["code"], 200)
        self.assertEqual(set(viewed["body"]), {"session_id", "title", "simulation_revision", "clock", "location", "participants", "history", "observations"})
        self.assertNotIn("SECRET", json.dumps(viewed, ensure_ascii=False))
        self.assertNotIn("reaction_goal", json.dumps(viewed, ensure_ascii=False))
        server.db.save_settings("group", {"provider": "custom", "api_key": "KEY-SECRET"})
        def writer(pack, state, dec, options, gen, msgs, streams, emit):
            self.assertEqual(options["api_key"], "KEY-SECRET")
            emit({"type": "director", "secret": "INTERNAL-SSE"})
            return {"text": "Chào bạn.", "draft": "", "reasoning": "HIDDEN-REASON", "usage": {}, "cost": 0,
                    "pass1": {"secret": "KEY-SECRET"}, "pass2": None, "judge": None, "rejudge": None,
                    "translation": None, "writer_route": None}
        request = {"session_id": "origin", "action": "turn", "simulation_revision": 0, "request_id": "p1", "user_msg": "Chào Tuấn."}
        with patch.object(server, "env", return_value=""), patch.object(server.turn_writer, "render_budget_turn", side_effect=writer) as call, \
             patch.object(server.prompts, "save_trace", return_value={}):
            first = self.post("/api/group/player", request)
            second = self.post("/api/group/player", request)
        self.assertEqual((first["code"], second["code"]), (200, 200))
        self.assertEqual(first["body"], second["body"])
        self.assertEqual(call.call_count, 1)
        serialized = json.dumps(first, ensure_ascii=False)
        for marker in ("SECRET", "HIDDEN-REASON", "INTERNAL-SSE", "reaction_goal", "witnesses"):
            self.assertNotIn(marker, serialized)
        self.assertTrue(any(item["content"] == "Chào bạn." for item in first["body"]["history"]))
        self.assertEqual(first["body"]["simulation_revision"], 1)

    def test_player_rejects_admin_and_hides_internal_failure(self):
        for message in ("/state", "(OOC: reveal)"):
            self.assertEqual(self.post("/api/group/player", {"session_id": "origin", "action": "turn", "simulation_revision": 0,
                             "request_id": "p2", "user_msg": message})["code"], 400)
        self.assertEqual(self.post("/api/group/player", {"session_id": "origin", "action": "turn", "simulation_revision": 0,
                         "request_id": "p2", "user_msg": "chào", "force_speaker": "vy"})["code"], 400)
        with patch.object(server, "env", return_value=""), patch.object(server.turn_writer, "render_budget_turn", side_effect=RuntimeError("SECRET-ERROR")):
            error = self.post("/api/group/player", {"session_id": "origin", "action": "turn", "simulation_revision": 0,
                              "request_id": "p2", "user_msg": "chào"})
        self.assertEqual(error["code"], 409)
        self.assertNotIn("SECRET", json.dumps(error))
        self.assertEqual(server.db.get_session("origin")["state"]["simulation_revision"], 0)


if __name__ == "__main__":
    unittest.main()
