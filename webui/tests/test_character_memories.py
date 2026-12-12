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

    def test_retrieval_reason_is_passed_through_as_optional_field(self):
        records = [{"turn_id": n, "text": reason, "retrieval_reason": reason, "private": "hidden"}
                   for n, reason in enumerate(("recent", "keyword", "subject", "semantic"), 1)]
        records.append({"turn_id": 5, "text": "old"})
        with patch("iso_engine.event_memory.inspect_memories", return_value=records):
            result = self.endpoint({"session_id": "sim", "viewer": self.vy, "query": "mã"})
        self.assertEqual(result["code"], 200)
        self.assertEqual([item.get("retrieval_reason") for item in result["body"]["memories"]],
                         ["recent", "keyword", "subject", "semantic", None])
        self.assertTrue(all("private" not in item for item in result["body"]["memories"]))

    def test_agenda_requires_opt_in_and_is_scoped_to_viewer(self):
        clock = {"mode": "calendar", "year": 2026, "month": 12, "day": 13, "hour": 8, "minute": 0}
        history = [{"speaker": "user", "turn_id": 1, "events": [{"actor_id": "user", "kind": "whisper",
                    "text": 'Tôi ghé tai Vy nói nhỏ “Mai gặp nhau lúc 8 giờ ở thư viện nhé.”',
                    "clock": clock, "witnesses": ["user", self.vy]}]}]
        self.state["clock"] = clock
        server.db.upsert_session("appointment", "group", "Test", self.pack, self.state, history)
        plain = self.endpoint({"session_id": "appointment", "viewer": self.vy})
        self.assertEqual(set(plain["body"]), {"memories"})
        vy = self.endpoint({"session_id": "appointment", "viewer": self.vy, "include_agenda": True})
        self.assertEqual(len(vy["body"]["agenda"]), 1)
        item = vy["body"]["agenda"][0]
        self.assertEqual(item["kind"], "appointment")
        self.assertEqual(item["status"], "scheduled")
        self.assertEqual(tuple(item["due"][key] for key in ("year", "month", "day", "hour", "minute")),
                         (2026, 12, 14, 8, 0))
        self.assertNotIn("witnesses", item)
        tuan = self.endpoint({"session_id": "appointment", "viewer": self.tuan, "include_agenda": True})
        self.assertEqual(tuan["body"]["agenda"], [])

    def test_reloaded_agenda_history_and_writer_priority_for_each_viewer(self):
        clock = {"mode": "calendar", "year": 2026, "month": 12, "day": 13, "hour": 8, "minute": 0}
        self.state["clock"] = clock

        def event(turn, text, witnesses):
            return {"speaker": "user", "turn_id": turn, "events": [{"actor_id": "user", "kind": "speech",
                    "text": text, "clock": clock, "witnesses": witnesses}]}

        shared = ["user", self.vy, self.tuan]
        history = [event(1, "Hẹn gặp ở thư viện lúc 8 giờ ngày mai.", shared),
                   event(2, "Dời hẹn ở thư viện sang 9 giờ ngày mai.", ["user", self.vy]),
                   event(3, "Hủy hẹn ở thư viện.", ["user", self.vy])]
        history.extend(event(hour - 6, f"Tôi định đi đến công viên lúc {hour} giờ ngày mai.", shared)
                       for hour in range(10, 17))
        server.db.upsert_session("plans", "group", "Plans", self.pack, self.state, history)
        stored = server.db.get_session("plans")
        views = {}
        for viewer in (self.vy, self.tuan):
            response = self.endpoint({"session_id": "plans", "viewer": viewer, "include_agenda": True})
            self.assertEqual(response["code"], 200)
            views[viewer] = response["body"]["agenda"]
        self.assertEqual([item["status"] for item in views[self.vy] if item["turn_id"] <= 3],
                         ["cancelled", "cancelled", "rescheduled"])
        self.assertEqual([item["status"] for item in views[self.tuan] if item["turn_id"] <= 3], ["scheduled"])
        decision = {"speaker": self.vy, "speaker_name": "Vy", "turn_type_label": "", "active_modules": []}
        vy, _ = server.simulation.context(stored["pack"], stored["state"], stored["history"], decision,
                                          viewers=[self.vy], recall=True)
        tuan, _ = server.simulation.context(stored["pack"], stored["state"], stored["history"], decision,
                                            viewers=[self.tuan], recall=True)
        common, _ = server.simulation.context(stored["pack"], stored["state"], stored["history"], decision,
                                              viewers=[self.vy, self.tuan], recall=True)
        for projection in (vy, tuan, common):
            self.assertEqual(len(projection["_simulation_agenda"]), 5)
        self.assertTrue(all(item["turn_id"] > 3 for item in vy["_simulation_agenda"]))
        self.assertTrue(all(item["turn_id"] > 3 for item in common["_simulation_agenda"]))
        self.assertEqual(tuan["_simulation_agenda"][0]["turn_id"], 1)
        self.assertEqual([item["due"]["hour"] for item in vy["_simulation_agenda"]], [10, 11, 12, 13, 14])

    def test_agenda_changes_keep_recent_history_and_scope_recall_after_restart(self):
        clock = {"mode": "calendar", "year": 2026, "month": 12, "day": 13, "hour": 8, "minute": 0}
        self.state["clock"] = clock
        shared = ["user", self.vy, self.tuan]

        def event(turn, text, witnesses):
            return {"speaker": "user", "turn_id": turn, "content": text, "witnesses": witnesses,
                    "events": [{"actor_id": "user", "kind": "speech", "text": text,
                                "clock": clock, "witnesses": witnesses}]}

        old = "Hẹn gặp ở thư viện lúc 8 giờ ngày mai."
        moved = "Dời hẹn ở thư viện sang 9 giờ ngày mai."
        cancelled = "Hủy hẹn ở thư viện."
        decision = {"speaker": self.vy, "speaker_name": "Vy", "turn_type_label": "", "active_modules": []}
        for cancel in (False, True):
            with self.subTest(cancel=cancel):
                history = [event(1, old, shared), event(2, moved, ["user", self.vy])]
                if cancel:
                    history.append(event(3, cancelled, ["user", self.vy]))
                # Recent shared history remains a factual record even when the private update changes one agenda.
                _, recent = server.simulation.context(self.pack, self.state, history, decision,
                                                      viewers=[self.vy, self.tuan], recall=True)
                self.assertIn(old, json.dumps(recent, ensure_ascii=False))
                self.assertNotIn(moved, json.dumps(recent, ensure_ascii=False))
                history.extend(event(turn, f"Chuyện thường ngày {turn}.", shared) for turn in range(4, 106))
                history.append(event(106, "Lịch hẹn ở thư viện lúc nào?", shared))
                server.db.upsert_session("long-plans", "group", "Plans", self.pack, self.state, history)
                saved = server.db.get_session("long-plans")
                results = {}
                for viewer in (self.vy, self.tuan):
                    scoped, visible = server.simulation.context(saved["pack"], saved["state"], saved["history"],
                                                                 decision, viewers=[viewer], recall=True)
                    messages, *_ = server.turn_pipeline.compile_turn(saved["pack"], scoped, visible, decision, [], {})
                    results[viewer] = messages[-1]["content"]
                self.assertNotIn(old, results[self.vy])
                self.assertIn(old, results[self.tuan])
                self.assertNotIn(moved, results[self.tuan])
                if cancel:
                    self.assertNotIn(moved, results[self.vy])
                else:
                    self.assertIn(moved, results[self.vy])

    def test_agenda_prompt_caps_text_and_labels_intention_deadlines(self):
        decision = {"speaker": self.vy, "speaker_name": "Vy", "turn_type_label": "", "active_modules": []}
        state = copy.deepcopy(self.state)
        state["_simulation_agenda"] = [
            {"turn_id": 1, "kind": "intention", "status": "planned", "text": "X" * 400,
             "due": {"mode": "day_counter", "day": 13, "hour": 8, "minute": 0}},
            {"turn_id": 2, "kind": "intention", "status": "due", "text": "Dự định đến thư viện.",
             "due": {"mode": "day_counter", "day": 13, "hour": 8, "minute": 0}},
            {"turn_id": 3, "kind": "intention", "status": "past", "text": "Dự định về nhà.",
             "due": {"mode": "day_counter", "day": 12, "hour": 9, "minute": 0}},
            {"turn_id": 4, "kind": "intention", "status": "planned", "text": "Dự định đi chơi.", "due": None},
        ]
        messages, *_ = server.turn_pipeline.compile_turn(self.pack, state, [], decision, [], {})
        prompt = messages[-1]["content"]
        self.assertIn("dự định · dự kiến · giờ dự kiến Ngày 13", prompt)
        self.assertIn("đến giờ dự kiến", prompt)
        self.assertIn("qua giờ dự kiến", prompt)
        self.assertIn("chưa đủ ngày giờ", prompt)
        self.assertIn("X" * 319 + "…", prompt)
        self.assertNotIn("X" * 320, prompt)
        self.assertEqual(len(state["_simulation_agenda"][0]["text"]), 400)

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

    def test_conflicting_location_beliefs_are_scoped_and_do_not_move_player(self):
        self.state["locations"].update({
            "yard": {"name": "sân trường", "parent": None, "desc": "", "tags": [], "travel_min": 0, "lore_ids": []},
            "bus": {"name": "trạm xe buýt", "parent": None, "desc": "", "tags": [], "travel_min": 0, "lore_ids": []},
        })
        self.state["entities"]["user"]["location_id"] = "yard"
        self.state["entities"][self.tuan]["location_id"] = "yard"
        self.state["entities"][self.vy]["location_id"] = "bus"
        self.state["active_channel"] = {"channel_type": "in_person", "participants": ["user", self.tuan]}
        edges = self.state["relationships"]["edges"].setdefault(self.tuan, {})
        edges.setdefault(self.vy, {})["trust"] = 90
        edges.setdefault("user", {})["trust"] = 20
        self.pack.setdefault("relationships", {}).setdefault("edges", {}).setdefault(self.tuan, {}).setdefault(self.vy, {})["trust"] = 10
        history = [
            {"speaker": "user", "turn_id": 1, "events": [{"actor_id": "user", "kind": "whisper",
             "text": 'Tôi nói với Vy “Nem đang ở trạm xe buýt”', "witnesses": ["user", self.vy]}]},
            {"speaker": self.vy, "turn_id": 2, "events": [{"actor_id": self.vy, "kind": "speech",
             "text": 'Vy nói “Nem đang ở trạm xe buýt”', "witnesses": [self.vy, self.tuan]}]},
            {"speaker": "user", "turn_id": 3, "events": [{"actor_id": "user", "kind": "speech",
             "text": 'Tôi nói “Nem ở sân trường”', "witnesses": ["user", self.tuan]}]},
        ]
        server.db.upsert_session("belief", "group", "Belief", self.pack, self.state, history)
        result = self.endpoint({"session_id": "belief", "viewer": self.tuan, "query": "Nem"})
        self.assertEqual(result["code"], 200)
        items = result["body"]["memories"]
        by_actor = {item["actor_id"]: item for item in items}
        self.assertEqual((by_actor[self.vy]["belief"], by_actor[self.vy]["belief_reason"]), ("preferred", "trust"))
        self.assertEqual((by_actor["user"]["belief"], by_actor["user"]["belief_reason"]), ("doubtful", "trust"))
        self.assertNotIn('"trust":', json.dumps(result, ensure_ascii=False))
        decision = {"speaker": self.tuan, "speaker_name": "Tuấn", "turn_type_label": "", "active_modules": []}
        saved = copy.deepcopy(self.state)
        for extra in (0, 100):
            with self.subTest(extra=extra):
                old = copy.deepcopy(history)
                old.extend({"speaker": "user", "turn_id": n, "events": [{"actor_id": "user", "kind": "speech",
                           "text": f"Chuyện thường ngày {n}", "witnesses": ["user", self.tuan]}]}
                           for n in range(4, 4 + extra))
                old.append({"speaker": "user", "turn_id": 104, "events": [{"actor_id": "user", "kind": "speech",
                            "text": "Nem lúc trước ở đâu?", "witnesses": ["user", self.tuan]}]})
                scoped, visible = server.simulation.context(self.pack, self.state, old, decision, recall=True)
                messages, *_ = server.turn_pipeline.compile_turn(server.simulation.scoped_pack(self.pack, [self.tuan]),
                                                                  scoped, visible, decision, [], {})
                prompt = messages[-1]["content"]
                self.assertIn("đang nghiêng về", prompt)
                self.assertIn("nghi ngờ", prompt)
                self.assertIn("độ tin cậy nguồn khác nhau", prompt)
                self.assertNotIn('"trust"', prompt)
                self.assertEqual(self.state, saved)
                self.assertEqual(self.state["entities"]["user"]["location_id"], "yard")
                if not extra:
                    self.assertEqual(prompt.count("Nem đang ở trạm xe buýt"), 0)  # Recent content is in Zone 3.
                else:
                    self.assertIn("Nem đang ở trạm xe buýt", prompt)
        group_state, _ = server.simulation.context(self.pack, self.state, history, decision,
                                                   viewers=[self.tuan, self.vy], recall=True)
        self.assertEqual(group_state["_simulation_recent_beliefs"], [])
        self.assertTrue(all("belief" not in item for item in group_state["_simulation_recall"]))
        stored = server.db.get_session("belief")
        stored["state"]["relationships"]["edges"][self.tuan][self.vy].pop("trust")
        server.db.upsert_session("belief", "group", "Belief", stored["pack"], stored["state"], stored["history"])
        cleared = self.endpoint({"session_id": "belief", "viewer": self.tuan, "query": "Nem"})["body"]["memories"]
        by_actor = {item["actor_id"]: item for item in cleared}
        self.assertEqual((by_actor[self.vy]["belief"], by_actor["user"]["belief"]), ("doubtful", "preferred"))

    def test_trust_state_precedence_and_no_level_inference(self):
        self.pack.setdefault("relationships", {}).setdefault("edges", {}).setdefault(self.tuan, {})[self.vy] = {"trust": 77}
        self.state["relationships"]["edges"].setdefault(self.tuan, {})[self.vy] = {"level": 5}
        self.assertEqual(server.simulation.viewer_trust(self.pack, self.state, [self.tuan])[self.vy], 77)
        self.state["relationships"]["edges"][self.tuan][self.vy]["trust"] = 33
        self.assertEqual(server.simulation.viewer_trust(self.pack, self.state, [self.tuan])[self.vy], 33)
        for invalid in (True, 10 ** 400, -1, 101, float("nan"), "90"):
            self.state["relationships"]["edges"][self.tuan][self.vy]["trust"] = invalid
            self.assertNotIn(self.vy, server.simulation.viewer_trust(self.pack, self.state, [self.tuan]))
        self.assertIsNone(server.simulation.viewer_trust(self.pack, self.state, [self.tuan, self.vy]))
