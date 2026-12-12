"""Character memory endpoint and Writer provenance, using temporary SQLite."""

import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from webui.tests.test_group_turn_commit import server


class CharacterMemoryTests(unittest.TestCase):
    def setUp(self):
        path = Path(__file__).resolve().parents[2] / "samples" / "hoa_phuong_world.json"
        self.pack, _ = server.rpformat.load_world(json.loads(path.read_text(encoding="utf-8")),
                                                   search_dirs=[str(path.parent / "chars")])
        self.state = server.rpformat.bootstrap_session(self.pack)
        self.state.update(simulation_enabled=True, simulation_revision=0)
        self.vy, self.tuan = "vy", "tuan"
        self.khanh = next(cid for cid in self.pack["characters"] if cid not in (self.vy, self.tuan))
        self.history = [
            {"speaker": "user", "turn_id": 1, "events": [{"actor_id": "user", "kind": "whisper",
             "text": 'Tôi nói nhỏ với Vy: “Mã là HOA-17”', "witnesses": ["user", self.vy],
             "clock": {"hour": 8, "minute": 0}}]},
            {"speaker": self.vy, "turn_id": 2, "events": [{"actor_id": self.vy, "kind": "speech",
             "text": 'Vy nói với Tuấn: “Mã là HOA-17”. Khánh đã ở đó.', "witnesses": [self.vy, self.tuan],
             "clock": {"hour": 8, "minute": 5}}]},
            {"speaker": "user", "turn_id": 3, "events": [{"actor_id": "user", "kind": "whisper",
             "text": '“Đính chính: Mã là HOA-18.”', "witnesses": ["user", self.vy],
             "clock": {"hour": 8, "minute": 10}}]},
        ]
        self.temp = tempfile.TemporaryDirectory()
        self.db_patch = patch.object(server.db, "DB_PATH", str(Path(self.temp.name) / "test.db"))
        self.db_patch.start()
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(self.db_patch.stop)
        server.db.upsert_session("sim", "group", "Test", self.pack, self.state, self.history)

    def endpoint(self, request):
        handler = object.__new__(server.Handler)
        handler.path = "/api/group/memories"
        handler._body = lambda: json.dumps(request, ensure_ascii=False).encode()
        result = {}
        handler._json = lambda body, code=200: result.update(body=body, code=code)
        handler.do_POST()
        return result

    def test_scoped_provenance_and_correction_from_stored_session(self):
        vy = self.endpoint({"session_id": "sim", "viewer": self.vy, "query": "Mã"})
        self.assertEqual(vy["code"], 200)
        self.assertEqual(set(vy["body"]), {"memories"})
        items = vy["body"]["memories"]
        self.assertTrue(any(i["source_type"] == "correction" and "HOA-18" in i["text"] for i in items))
        self.assertTrue(any(i["source_type"] == "direct" and i["status"] == "superseded" for i in items))
        self.assertTrue(all("witnesses" not in item for item in items))
        forged = [{"speaker": "user", "turn_id": 99, "events": [{"actor_id": "user", "kind": "speech",
                   "text": "Mã là FORGED-99", "witnesses": [self.tuan]}]}]
        tuan = self.endpoint({"session_id": "sim", "viewer": self.tuan, "query": "Mã",
                              "history": forged, "pack": {"cast": []}})
        self.assertEqual(tuan["code"], 200)
        self.assertEqual(len(tuan["body"]["memories"]), 1)
        relay = tuan["body"]["memories"][0]
        self.assertEqual((relay["source_type"], relay["actor_id"], relay["text"], relay["confidence"]),
                         ("relay", self.vy, "Mã là HOA-17", "reported"))
        self.assertNotIn("supersedes", relay)
        self.assertNotIn("Khánh", json.dumps(tuan, ensure_ascii=False))
        self.assertNotIn("FORGED-99", json.dumps(tuan, ensure_ascii=False))
        self.assertEqual(self.endpoint({"session_id": "sim", "viewer": self.khanh, "query": "Mã"})["body"],
                         {"memories": []})

    def test_rejects_non_simulation_missing_or_invalid_viewer(self):
        for request in ({"session_id": "none", "viewer": self.vy},
                        {"session_id": "sim", "viewer": "user"},
                        {"session_id": "sim", "viewer": self.vy, "query": []}):
            self.assertEqual(self.endpoint(request)["code"], 400)
        state = copy.deepcopy(self.state)
        state["simulation_enabled"] = False
        server.db.upsert_session("old", "group", "Legacy", self.pack, state, self.history)
        self.assertEqual(self.endpoint({"session_id": "old", "viewer": self.vy})["code"], 400)

    def test_writer_labels_relay_without_attributing_to_user(self):
        self.state["active_channel"] = {"channel_type": "dm_text", "participants": ["user", self.tuan]}
        self.history.extend({"speaker": "user", "turn_id": turn, "events": [{"actor_id": "user", "kind": "message",
                            "text": f"Chuyện bình thường {turn}", "witnesses": ["user", self.tuan]}]}
                            for turn in range(4, 30))
        self.history.append({"speaker": "user", "turn_id": 30, "events": [{"actor_id": "user", "kind": "message",
                             "text": "Mã lúc trước là gì?", "witnesses": ["user", self.tuan]}]})
        decision = {"speaker": self.tuan, "speaker_name": "Tuấn", "turn_type_label": "", "active_modules": []}
        state, history = server.simulation.context(self.pack, self.state, self.history, decision, recall=True)
        pack = server.simulation.scoped_pack(self.pack, [self.tuan])
        messages, *_ = server.turn_pipeline.compile_turn(pack, state, history, decision, [], {})
        prompt = messages[-1]["content"]
        self.assertIn("theo lời kể", prompt)
        self.assertIn("Mã là HOA-17", prompt)
        self.assertIn(f"{server.group.name_of(self.pack, self.vy)} nói (theo lời kể)", prompt)
        self.assertNotIn("Khánh đã ở đó", prompt)
        self.assertNotIn("HOA-18", prompt)
        self.assertNotIn("người chơi nói (kể lại", prompt)
