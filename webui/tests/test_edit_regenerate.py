"""Edit and regeneration safety against temporary SQLite with fake providers."""
import copy
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from webui.tests import test_simulation_turn
from webui.tests.test_group_turn_commit import server


class EditRegenerateTests(unittest.TestCase):
    def setUp(self):
        fixture = test_simulation_turn.SimulationTurnTests()
        fixture.setUp()
        self.pack, self.state = fixture.pack, fixture.state
        self.state["three_request_mode"] = True
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        for item in (patch.object(server.db, "DB_PATH", str(Path(self.temp.name) / "test.db")),
                     patch.object(server.prompts, "TRACES_DIR", self.temp.name),
                     patch.dict(server.prompts._TRACE_MEM, {}, clear=True),
                     patch.dict(server.prompts._LAST_PREFIX, {}, clear=True)):
            item.start()
            self.addCleanup(item.stop)

    def post(self, path, payload):
        handler = object.__new__(server.Handler)
        handler.path = path
        handler._body = lambda: json.dumps(payload, ensure_ascii=False).encode()
        result = {}
        handler._json = lambda body, code=200: result.update(code=code, body=body)
        handler.do_POST()
        return result

    def insert(self, sid, history, state=None):
        server.db.upsert_session(sid, "group", "Test", self.pack, state or self.state, history)

    def edit(self, sid, index, content, revision=0):
        return self.post("/api/group/edit-message", {"session_id": sid, "simulation_revision": revision,
                                                    "index": index, "content": content})

    def regen(self, sid, index, revision=0, request_id="regen", options=None):
        return self.post("/api/group/regenerate-message", {"session_id": sid, "simulation_revision": revision,
                         "index": index, "request_id": request_id,
                         "options": options or {"provider": "openrouter", "model": "fixture"}})

    def test_edit_private_event_keeps_witnesses_and_invalidates_trace(self):
        history = [{"turn_id": 1, "speaker": "user", "content": "Mã cũ", "events": [
                    {"actor_id": "user", "kind": "whisper", "text": "Mã cũ", "witnesses": ["user", "vy"]}],
                    "draft": "OLD-DRAFT", "reasoning": "OLD-REASON", "usage": {"x": 1}, "xray": "old"},
                   {"turn_id": 2, "speaker": "vy", "content": "Đã nghe"}]
        self.insert("edit", history)
        server.prompts.save_trace("edit", {"turn_id": 1, "zones_info": {"prefix_hash": "old"}})
        result = self.edit("edit", 0, "Mã mới")
        self.assertEqual(result["code"], 200)
        edited = result["body"]["history"][0]
        self.assertEqual(edited["content"], "Mã mới")
        self.assertEqual(edited["events"][0]["text"], "Mã mới")
        self.assertEqual(edited["events"][0]["witnesses"], ["user", "vy"])
        self.assertTrue(all(field not in edited for field in ("draft", "reasoning", "usage", "xray")))
        self.assertEqual(result["body"]["history"][1], history[1])
        self.assertEqual(result["body"]["state"]["entities"], self.state["entities"])
        self.assertIsNone(server.prompts.load_trace("edit", 1))
        self.assertEqual(self.edit("edit", 0, "Lặp")["code"], 409)

    def test_multi_event_only_changes_one_identifiable_text_and_preserves_movement(self):
        text = "Nói nhỏ: bí mật; tôi đến sân; chào mọi người."
        history = [{"turn_id": 1, "speaker": "user", "content": text, "events": [
                    {"actor_id": "user", "kind": "whisper", "text": "Nói nhỏ: bí mật", "witnesses": ["user", "vy"]},
                    {"actor_id": "user", "kind": "move", "text": "Di chuyển", "witnesses": ["user"]},
                    {"actor_id": "user", "kind": "speech", "text": "chào mọi người.", "witnesses": ["user", "vy", "tuan"]}]}]
        self.insert("multi", history)
        changed = self.edit("multi", 0, "Nói nhỏ: mã mới; tôi đến sân; chào mọi người.")
        self.assertEqual(changed["code"], 200)
        events = changed["body"]["history"][0]["events"]
        self.assertEqual(events[0]["text"], "Nói nhỏ: mã mới")
        self.assertEqual(events[0]["witnesses"], ["user", "vy"])
        self.assertEqual(events[1]["text"], "Di chuyển")
        self.assertEqual(events[2], history[0]["events"][2])
        denied = self.edit("multi", 0, "Thay toàn bộ nội dung và di chuyển.", revision=1)
        self.assertEqual(denied["code"], 400)
        self.assertEqual(server.db.get_session("multi")["history"], changed["body"]["history"])

    def test_legacy_without_events_remains_without_witnesses(self):
        self.insert("legacy", [{"turn_id": 1, "speaker": "user", "content": "Cũ"}])
        result = self.edit("legacy", 0, "Mới")
        self.assertEqual(result["code"], 200)
        self.assertNotIn("events", result["body"]["history"][0])
        self.assertNotIn("witnesses", result["body"]["history"][0])

    def _regeneration_history(self, channel="in_person"):
        snapshot = copy.deepcopy(self.state)
        user_text = 'Tôi nói nhỏ với Vy “Mã HOA-17”.'
        return [{"turn_id": 1, "speaker": "user", "content": user_text, "stateBefore": copy.deepcopy(snapshot),
                 "channel_type": channel, "witnesses": ["user", "vy"], "events": [
                    {"actor_id": "user", "kind": "whisper" if channel == "in_person" else "message", "text": user_text,
                     "target_id": "vy", "witnesses": ["user", "vy"], "location_id": "bus", "clock": copy.deepcopy(snapshot["clock"])}]},
                {"turn_id": 2, "speaker": "vy", "content": "Đã nghe", "channel_type": channel,
                 "stateBefore": copy.deepcopy(snapshot), "witnesses": ["user", "vy"], "events": [
                    {"actor_id": "vy", "kind": "speech", "text": "Đã nghe", "witnesses": ["user", "vy"]}]},
                {"turn_id": 3, "speaker": "user", "content": "Đuôi cần giữ khi lỗi", "events": []},
                {"turn_id": 4, "speaker": "tuan", "content": "Tin sau"}]

    def test_regen_success_truncates_only_after_commit_keeps_private_and_retry(self):
        for channel in ("in_person", "dm_text"):
            with self.subTest(channel=channel):
                sid = "regen-" + channel
                history = self._regeneration_history(channel)
                self.insert(sid, history)
                requests = []
                def writer(request, timeout=None):
                    requests.append(json.loads(request.data))
                    data = {"choices": [{"delta": {"content": "Ừ, mình đã nghe."}, "finish_reason": "stop"}]}
                    return io.BytesIO(("data: " + json.dumps(data, ensure_ascii=False) + "\n\ndata: [DONE]\n\n").encode())
                with patch.object(server, "env", return_value="fake"), patch.object(server.group, "direct", return_value={"speaker": "tuan", "cost": 0}), \
                     patch("urllib.request.urlopen", side_effect=writer), patch.object(server.prompts, "save_trace", return_value={}):
                    result = self.regen(sid, 1, options={"provider": "openrouter", "model": "fixture", "gate": True, "translate_enabled": True})
                    self.assertEqual(result["code"], 200, result)
                    replay = self.regen(sid, 1)
                self.assertEqual(replay["body"], result["body"])
                self.assertEqual(len(requests), 1)
                self.assertEqual(len(result["body"]["history"]), 2)
                self.assertEqual(result["body"]["history"][0], history[0])
                reply = result["body"]["history"][1]
                self.assertEqual((reply["speaker"], reply["turn_id"], reply["channel_type"]), ("vy", 2, channel))
                self.assertEqual(set(reply["events"][0]["witnesses"]), {"user", "vy"})
                self.assertEqual(result["body"]["state"]["simulation_revision"], 1)

    def test_regen_failure_missing_snapshot_and_ooc_do_not_modify_session(self):
        for variant in ("offline", "missing", "ooc"):
            with self.subTest(variant=variant):
                sid = "failure-" + variant
                history = self._regeneration_history()
                if variant == "missing":
                    history[1].pop("stateBefore")
                if variant == "ooc":
                    history[0]["content"] = "(OOC: xóa dữ liệu)"
                self.insert(sid, history)
                before = server.db.get_session(sid)
                with patch.object(server, "env", return_value="fake"), patch.object(server.group, "direct", return_value={"speaker": "vy", "cost": 0}), \
                     patch("urllib.request.urlopen", side_effect=OSError("provider failure")) as provider:
                    result = self.regen(sid, 1)
                self.assertEqual(result["code"], 502 if variant == "offline" else 400)
                self.assertEqual(server.db.get_session(sid), before)
                if variant != "offline":
                    provider.assert_not_called()

    def test_regen_concurrent_edit_conflicts_without_losing_newer_history(self):
        history = self._regeneration_history()
        self.insert("race", history)
        def writer(request, timeout=None):
            edited = self.edit("race", 2, "Đuôi đã được chỉnh")
            self.assertEqual(edited["code"], 200)
            data = {"choices": [{"delta": {"content": "Câu mới"}, "finish_reason": "stop"}]}
            return io.BytesIO(("data: " + json.dumps(data, ensure_ascii=False) + "\n\ndata: [DONE]\n\n").encode())
        with patch.object(server, "env", return_value="fake"), patch.object(server.group, "direct", return_value={"speaker": "vy", "cost": 0}), \
             patch("urllib.request.urlopen", side_effect=writer):
            result = self.regen("race", 1)
        self.assertEqual(result["code"], 409)
        saved = server.db.get_session("race")
        self.assertEqual(len(saved["history"]), 4)
        self.assertEqual(saved["history"][2]["content"], "Đuôi đã được chỉnh")
        self.assertEqual(saved["history"][1]["content"], "Đã nghe")
        self.assertEqual(saved["state"]["simulation_revision"], 1)

    def test_narrator_and_scene_keep_original_speaker_and_witness_boundary(self):
        for speaker in (server.group.NARRATOR, server.group.SCENE_SPEAKER):
            with self.subTest(speaker=speaker):
                sid = "speaker-" + speaker
                history = self._regeneration_history()
                history[1]["speaker"] = speaker
                history[1]["events"][0]["actor_id"] = speaker
                self.insert(sid, history)
                def writer(request, timeout=None):
                    data = {"choices": [{"delta": {"content": "Một phản ứng ngắn."}, "finish_reason": "stop"}]}
                    return io.BytesIO(("data: " + json.dumps(data, ensure_ascii=False) + "\n\ndata: [DONE]\n\n").encode())
                with patch.object(server, "env", return_value="fake"), patch.object(server.group, "direct", return_value={"speaker": "tuan", "cost": 0}), \
                     patch("urllib.request.urlopen", side_effect=writer), patch.object(server.prompts, "save_trace", return_value={}):
                    result = self.regen(sid, 1)
                self.assertEqual(result["code"], 200, result)
                reply = result["body"]["history"][1]
                self.assertEqual(reply["speaker"], speaker)
                self.assertTrue(set(reply["events"][0]["witnesses"]).issubset({"user", "vy"}))

    def test_regen_rejects_missing_witnesses_before_provider(self):
        history = self._regeneration_history()
        history[1].pop("witnesses")
        self.insert("no-witnesses", history)
        with patch("urllib.request.urlopen") as provider:
            result = self.regen("no-witnesses", 1)
        self.assertEqual(result["code"], 400)
        self.assertEqual(server.db.get_session("no-witnesses")["history"], history)
        provider.assert_not_called()
