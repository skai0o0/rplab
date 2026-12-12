"""P6 background integration, isolated SQLite and no external model calls."""
import copy
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from webui.tests.test_group_turn_commit import server
from webui.tests import test_simulation_turn


class BackgroundTests(unittest.TestCase):
    def setUp(self):
        fixture = test_simulation_turn.SimulationTurnTests()
        fixture.setUp()
        self.pack, self.state, self.khanh = fixture.pack, fixture.state, fixture.khanh
        self.state["clock"] = {"mode": "calendar", "year": 2026, "month": 12, "day": 13, "hour": 8, "minute": 0}
        self.state["entities"]["tuan"]["location_id"] = "yard"
        self.state["entities"][self.khanh]["location_id"] = "bus"
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        db_patch = patch.object(server.db, "DB_PATH", str(Path(self.temp.name) / "bg.db"))
        db_patch.start()
        self.addCleanup(db_patch.stop)
        server.db.upsert_session("bg", "group", "Test", self.pack, self.state, [])

    def endpoint(self, payload):
        handler = object.__new__(server.Handler)
        handler.path = "/api/group/background"
        handler._body = lambda: json.dumps(payload, ensure_ascii=False).encode()
        result = {}
        handler._json = lambda body, code=200: result.update(body=body, code=code)
        handler.do_POST()
        return result

    def test_schedule_advance_private_share_reload_and_cancel(self):
        request = {"session_id": "bg", "simulation_revision": 0, "action": "schedule", "minutes": 5,
                   "actor_id": "vy", "location_id": "yard", "activity": "Làm việc", "share": "BÍ MẬT CỦA VY"}
        scheduled = self.endpoint(request)
        self.assertEqual(scheduled["code"], 200)
        self.assertEqual(scheduled["body"]["state"]["simulation_revision"], 1)
        task = scheduled["body"]["state"]["background"]["queue"][0]
        self.assertEqual(self.endpoint(request)["code"], 409)
        advance = self.endpoint({"session_id": "bg", "simulation_revision": 1, "action": "advance", "minutes": 10})
        self.assertEqual(advance["code"], 200)
        state = advance["body"]["state"]
        self.assertEqual(state["entities"]["vy"]["location_id"], "yard")
        self.assertEqual(state["clock"]["minute"], 10)
        share = next(item for item in state["background"]["log"] if item["kind"] == "share")
        self.assertEqual(set(share["witnesses"]), {"vy", "tuan"})
        self.assertNotIn("vy", state["active_channel"]["participants"])
        self.assertEqual(server.db.get_session("bg")["state"], state)
        self.assertEqual(self.endpoint({"session_id": "bg", "simulation_revision": 2, "action": "cancel", "task_id": task["id"]})["code"], 400)
        decision = {"speaker": "tuan", "speaker_name": "Tuấn", "turn_type_label": "", "active_modules": []}
        for viewer, expected in (("vy", True), ("tuan", True), (self.khanh, False)):
            scoped, history = server.simulation.context(self.pack, state, [], decision, [viewer], recall=True)
            self.assertNotIn("background", scoped)
            messages, *_ = server.turn_pipeline.compile_turn(self.pack, scoped, history, decision, [], {})
            prompt = json.dumps(messages, ensure_ascii=False)
            self.assertEqual("BÍ MẬT CỦA VY" in prompt, expected)
            if expected:
                self.assertIn("Vy", prompt)
                self.assertIn("08:10", prompt)
                self.assertIn("sân trường", prompt)
        common, _ = server.simulation.context(self.pack, state, [], decision, ["vy", self.khanh], recall=True)
        self.assertNotIn("BÍ MẬT CỦA VY", json.dumps(common, ensure_ascii=False))
        director, _ = server.simulation.context(self.pack, state, [], decision, ["vy", "tuan"], recall=False)
        self.assertNotIn("BÍ MẬT CỦA VY", json.dumps(director, ensure_ascii=False))

    def test_invalid_requests_and_concurrent_revision(self):
        self.assertEqual(self.endpoint({"session_id": "none", "simulation_revision": 0, "action": "advance", "minutes": 1})["code"], 404)
        for minutes in (0, 1441, True, "1"):
            self.assertEqual(self.endpoint({"session_id": "bg", "simulation_revision": 0, "action": "advance", "minutes": minutes})["code"], 400)
        payload = {"session_id": "bg", "simulation_revision": 0, "action": "advance", "minutes": 5}
        results = []
        threads = [threading.Thread(target=lambda: results.append(self.endpoint(payload)["code"])) for _ in range(2)]
        for thread in threads: thread.start()
        for thread in threads: thread.join()
        self.assertEqual(sorted(results), [200, 409])
        self.assertEqual(server.db.get_session("bg")["state"]["clock"]["minute"], 5)

    def test_movement_interval_does_not_make_player_early_witness(self):
        from iso_engine import background
        state = background.command(self.pack, self.state, [], {"action": "schedule", "minutes": 5, "actor_id": "vy",
                                    "location_id": "yard", "activity": "Học", "share": "CHỈ HỌ NGHE"})
        before = copy.deepcopy(state)
        state["entities"]["user"]["location_id"] = "yard"
        state["clock"]["minute"] = 15
        server.turn_pipeline._process_background(self.pack, state, [], before)
        item = next(item for item in state["background"]["log"] if item["kind"] == "share")
        self.assertNotIn("user", item["witnesses"])
        self.assertIn("tuan", item["witnesses"])
        self.assertNotIn("transit", state["entities"]["user"])

    def test_background_masks_other_npc_activity_and_preserves_on_merge(self):
        state = copy.deepcopy(self.state)
        state["background"] = {"queue": [{"share": "RIÊNG"}], "log": []}
        state["entities"]["vy"]["activity"] = "KẾ HOẠCH RIÊNG"
        state["entities"]["vy"]["transit"] = {"from": "bus", "to": "yard", "background_task": "RIÊNG"}
        decision = {"speaker": "tuan"}
        scoped, _ = server.simulation.context(self.pack, state, [], decision, ["tuan"])
        self.assertNotIn("RIÊNG", json.dumps(scoped, ensure_ascii=False))
        merged = server.simulation.merge_state(state, scoped)
        self.assertEqual(merged["entities"]["vy"]["activity"], "KẾ HOẠCH RIÊNG")
        self.assertEqual(merged["entities"]["vy"]["transit"], state["entities"]["vy"]["transit"])
        self.assertEqual(merged["background"], state["background"])

    def test_three_hour_directed_skip_processes_before_routing(self):
        from iso_engine import background
        state = background.command(self.pack, self.state, [], {"action": "schedule", "minutes": 5, "actor_id": "vy",
                                    "location_id": "yard", "activity": "Học", "share": "TÀI LIỆU RIÊNG"})
        history = [{"speaker": "user", "turn_id": 1, "content": "Tôi ngồi đợi một lúc."}]
        directed = {"speaker": "vy", "user_time_delta": "long", "cost": 0}
        with patch.object(server.group, "direct", return_value=directed):
            dec, after, _ = server.turn_pipeline.route_turn("fake", "fixture", "", self.pack, state, history,
                                      source="user", channel_override="auto", mode="single", new_user_turn=True)
        self.assertEqual((after["clock"]["hour"], after["clock"]["minute"]), (11, 0))
        self.assertEqual(after["entities"]["vy"]["location_id"], "yard")
        self.assertNotIn("vy", after["active_channel"]["participants"])
        self.assertNotEqual(dec["speaker"], "vy")
        self.assertEqual(sum(item["kind"] == "share" for item in after["background"]["log"]), 1)
        self.assertNotIn("user", next(item for item in after["background"]["log"] if item["kind"] == "share")["witnesses"])


if __name__ == "__main__":
    unittest.main()
