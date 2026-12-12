"""No-repeat silent continuations with isolated simulation sessions."""
import copy
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from gate_eval.eval_background import fixture
from webui.tests.test_group_turn_commit import server


class SilenceLoopTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        for item in (patch.object(server.db, "DB_PATH", str(Path(self.temp.name) / "test.db")),
                     patch.object(server.prompts, "TRACES_DIR", self.temp.name),
                     patch.dict(server.prompts._TRACE_MEM, {}, clear=True),
                     patch.dict(server.prompts._LAST_PREFIX, {}, clear=True)):
            item.start()
            self.addCleanup(item.stop)
        self.pack, self.state = fixture()
        for cid, name in (("vy", "Ánh"), ("khanh", "Ngân"), ("han", "Bình"), ("tuan", "Hiền")):
            self.pack["characters"][cid]["meta"].update(name=name, aliases=[name])
            for member in self.pack["cast"]:
                if member["char_id"] == cid:
                    member["name"] = name
            self.state["entities"][cid]["location_id"] = "thu_vien" if cid == "tuan" else "san_truong"
            self.state["entities"][cid]["reaction_goal"] = "observe"
        self.state["entities"]["user"]["location_id"] = "san_truong"
        self.state["active_channel"] = {"channel_type": "in_person", "participants": ["user", "vy", "khanh", "han"]}
        self.question = "Ủa vậy ai trong lớp mình bị đồn là thích bà Ngân nhỉ? Hiền à?"

    def turn(self, sid, revision, request_id, text=""):
        session = server.db.get_session(sid)
        handler = object.__new__(server.Handler)
        handler.wfile = io.BytesIO()
        handler.send_response = handler.send_header = handler.end_headers = lambda *_: None
        state = copy.deepcopy(session["state"])
        state["simulation_revision"] = revision
        handler._group_turn({"session_id": sid, "request_id": request_id, "state": state, "pack": session["pack"],
                             "history": session["history"], "user_msg": text,
                             "options": {"provider": "openrouter", "model": "fixture"}})
        return [json.loads(line[6:]) for line in handler.wfile.getvalue().decode().splitlines() if line.startswith("data: ")]

    def post(self, path, payload):
        handler = object.__new__(server.Handler)
        handler.path = path
        handler._body = lambda: json.dumps(payload, ensure_ascii=False).encode()
        result = {}
        handler._json = lambda body, code=200: result.update(body=body, code=code)
        handler.do_POST()
        return result

    def test_public_question_receives_spoken_answer_on_first_turn_in_both_modes(self):
        for budget_mode in (False, True):
            with self.subTest(budget=budget_mode):
                sid = f"initial-{budget_mode}"
                state = copy.deepcopy(self.state)
                state["three_request_mode"] = budget_mode
                server.db.upsert_session(sid, "group", "K25", self.pack, state, [])
                directed = {"speaker": "vy", "owed": [], "cost": 0,
                            "_reaction_suggestions": {"vy": "silent", "khanh": "silent", "han": "silent"}}
                requests = []
                def writer(request, timeout=None):
                    requests.append(json.loads(request.data))
                    data = {"choices": [{"delta": {"content": "Mình chưa biết chuyện đó, bạn nghe từ ai vậy?"}, "finish_reason": "stop"}]}
                    return io.BytesIO(("data: " + json.dumps(data, ensure_ascii=False) + "\n\ndata: [DONE]\n\n").encode())
                with patch.object(server, "env", return_value="fake"), patch.object(server.group, "direct", return_value=directed), \
                     patch.object(server.group, "extract_json", return_value=({}, 0)), patch("urllib.request.urlopen", side_effect=writer), \
                     patch.object(server.group, "update_state", side_effect=lambda key, dm, em, pack, state, history, **kwargs: (copy.deepcopy(state), {"next_speaker": None})), \
                     patch.object(server.prompts, "save_trace", return_value={}):
                    events = self.turn(sid, 0, "first", self.question)
                self.assertFalse(any(event["type"] == "error" for event in events), events)
                commit = next(event for event in events if event["type"] == "commit")
                self.assertIn(commit["turn"]["speaker"], ("vy", "khanh", "han"))
                self.assertTrue(commit["turn"]["content"].strip())
                self.assertNotEqual(commit["turn"].get("reaction_action"), "silent")
                self.assertEqual(len(requests), 1)
                prompt = json.dumps(requests[0]["messages"], ensure_ascii=False)
                self.assertIn("Không tự xác nhận tin đồn", prompt)

    def test_legacy_repeated_silence_recovers_question_without_new_user_event(self):
        for budget_mode in (False, True):
            with self.subTest(budget=budget_mode):
                sid = f"legacy-{budget_mode}"
                state = copy.deepcopy(self.state)
                state["three_request_mode"] = budget_mode
                state["owed"] = []
                history = [{"turn_id": 1, "speaker": "user", "content": self.question, "events": [
                    {"actor_id": "user", "kind": "speech", "text": self.question,
                     "witnesses": ["user", "vy", "khanh", "han"], "target_id": "khanh"}]}]
                history += [{"turn_id": index, "speaker": cid, "content": "", "reaction_action": "silent", "events": []}
                            for index, cid in enumerate(("vy", "khanh", "khanh", "khanh"), 2)]
                server.db.upsert_session(sid, "group", "K25", self.pack, state, history)
                directed = {"speaker": "vy", "owed": [], "cost": 0,
                            "_reaction_suggestions": {"vy": "silent", "khanh": "silent", "han": "silent"}}
                calls = []
                def writer(request, timeout=None):
                    calls.append(json.loads(request.data))
                    chunk = {"choices": [{"delta": {"content": "Mình chưa rõ, bạn hỏi chuyện nào vậy?"}, "finish_reason": "stop"}]}
                    return io.BytesIO(("data: " + json.dumps(chunk, ensure_ascii=False) + "\n\ndata: [DONE]\n\n").encode())
                with patch.object(server, "env", return_value="fake"), patch.object(server.group, "direct", return_value=directed), \
                     patch("urllib.request.urlopen", side_effect=writer), \
                     patch.object(server.group, "update_state", side_effect=lambda key, dm, em, pack, state, history, **kwargs: (copy.deepcopy(state), {"next_speaker": None})), \
                     patch.object(server.prompts, "save_trace", return_value={}):
                    events = self.turn(sid, 0, "recovery")
                self.assertFalse(any(event["type"] == "error" for event in events), events)
                commit = next(event for event in events if event["type"] == "commit")
                self.assertEqual(commit["turn"]["speaker"], "han")
                self.assertTrue(commit["turn"]["content"].strip())
                self.assertEqual(len(calls), 1)
                self.assertIn("Không tự xác nhận tin đồn", json.dumps(calls[0]["messages"], ensure_ascii=False))
                stored = server.db.get_session(sid)["history"]
                self.assertEqual(stored[:len(history)], history)
                self.assertEqual(sum(item["speaker"] == "user" for item in stored), 1)
                preview = self.post("/api/group/preview", {"session_id": sid, "state": state, "pack": self.pack,
                                    "history": history, "user_msg": "", "options": {}})
                self.assertEqual(preview["code"], 200)
                self.assertEqual(preview["body"]["speaker"], "han")
                self.assertIn("Không tự xác nhận tin đồn", json.dumps(preview["body"]["messages"], ensure_ascii=False))
                replay_payload = {"pack": self.pack, "session_id": sid, "options": {"provider": "openrouter", "model": "fixture"},
                                  "replay_ctx": {"state_before": state, "history_before": history, "user_msg": ""}}
                with patch.object(server, "env", return_value="fake"), patch.object(server.group, "direct", return_value=directed), \
                     patch("urllib.request.urlopen", side_effect=writer):
                    replay = self.post("/api/group/replay", replay_payload)
                self.assertEqual(replay["code"], 200)
                self.assertTrue(replay["body"]["replay"]["text"].strip())

    def test_genuine_silence_stops_without_another_card_or_provider(self):
        history = [{"turn_id": 1, "speaker": "user", "content": "Mình đang ngắm sân.", "events": [
                    {"actor_id": "user", "kind": "speech", "text": "Mình đang ngắm sân.",
                     "witnesses": ["user", "vy", "khanh", "han"]}]},
                   {"turn_id": 2, "speaker": "vy", "content": "", "reaction_action": "silent", "events": []}]
        for mode in (False, True):
            with self.subTest(budget=mode):
                state = copy.deepcopy(self.state)
                state["three_request_mode"] = mode
                sid = f"quiet-{mode}"
                server.db.upsert_session(sid, "group", "K25", self.pack, state, history)
                with patch.object(server, "env", return_value="fake"), patch.object(server.group, "direct") as decision:
                    stopped = self.turn(sid, 0, "stop")
                    player = self.post("/api/group/player", {"session_id": sid, "action": "turn", "simulation_revision": 0,
                                       "request_id": "player-stop", "user_msg": ""})
                    preview = self.post("/api/group/preview", {"session_id": sid, "state": state, "pack": self.pack,
                                        "history": history, "user_msg": "", "options": {}})
                self.assertEqual(next(event for event in stopped if event["type"] == "error")["error_kind"], "no_reaction")
                self.assertFalse(any(event["type"] == "commit" for event in stopped))
                self.assertEqual((player["code"], player["body"]["error_kind"]), (409, "no_reaction"))
                self.assertEqual((preview["code"], preview["body"]["error_kind"]), (409, "no_reaction"))
                self.assertEqual(server.db.get_session(sid)["history"], history)
                decision.assert_not_called()

    def test_directly_addressed_observer_can_remain_silent(self):
        for mode in (False, True):
            with self.subTest(budget=mode):
                state = copy.deepcopy(self.state)
                state["three_request_mode"] = mode
                sid = f"direct-{mode}"
                server.db.upsert_session(sid, "group", "K25", self.pack, state, [])
                with patch.object(server, "env", return_value="fake"), \
                     patch.object(server.group, "direct", return_value={"speaker": "vy", "cost": 0}), \
                     patch.object(server.turn_writer, "render_turn", side_effect=AssertionError("Writer called")), \
                     patch.object(server.turn_writer, "render_budget_turn", side_effect=AssertionError("Writer called")), \
                     patch.object(server.prompts, "save_non_writer_trace", return_value={}):
                    events = self.turn(sid, 0, "direct", "Ánh ơi, bạn nghĩ sao?")
                commit = next(event for event in events if event["type"] == "commit")
                self.assertEqual((commit["turn"]["speaker"], commit["turn"]["reaction_action"]), ("vy", "silent"))

    def test_private_whisper_does_not_pass_to_other_participants(self):
        state = copy.deepcopy(self.state)
        state["three_request_mode"] = False
        history = [{"turn_id": 1, "speaker": "user", "content": "SECRET",
                    "events": [{"actor_id": "user", "kind": "whisper", "text": "SECRET", "witnesses": ["user", "vy"]}]},
                   {"turn_id": 2, "speaker": "vy", "content": "", "reaction_action": "silent", "events": []}]
        server.db.upsert_session("private", "group", "K25", self.pack, state, history)
        with patch.object(server, "env", return_value="fake"), patch.object(server.group, "direct") as decision:
            events = self.turn("private", 0, "private-stop")
        self.assertEqual(next(e for e in events if e["type"] == "error")["error_kind"], "no_reaction")
        decision.assert_not_called()
        self.assertEqual(len(server.db.get_session("private")["history"]), 2)

    def test_speaker_cannot_react_to_own_utterance_after_listener_silent(self):
        state = copy.deepcopy(self.state)
        state["three_request_mode"] = False
        history = [{"turn_id": 1, "speaker": "vy", "content": "Ánh nói riêng.",
                    "events": [{"actor_id": "vy", "kind": "whisper", "text": "Ánh nói riêng.", "witnesses": ["vy", "khanh"]}]},
                   {"turn_id": 2, "speaker": "khanh", "content": "", "reaction_action": "silent", "events": []}]
        server.db.upsert_session("self", "group", "K25", self.pack, state, history)
        with patch.object(server, "env", return_value="fake"), patch.object(server.group, "direct") as decision:
            events = self.turn("self", 0, "stop")
        self.assertEqual(next(e for e in events if e["type"] == "error")["error_kind"], "no_reaction")
        decision.assert_not_called()

    def test_explicit_force_selects_only_eligible_listener(self):
        history = [{"speaker": "user", "content": "Chào mọi người.", "events": [
                    {"actor_id": "user", "kind": "speech", "text": "Chào mọi người.",
                     "witnesses": ["user", "vy", "khanh"]}]},
                   {"speaker": "vy", "content": "", "reaction_action": "silent", "events": []}]
        with patch.object(server.group, "direct", return_value={}):
            decision, _, _ = server.turn_pipeline.route_turn("", "", "", self.pack, copy.deepcopy(self.state), history,
                                     source="user", channel_override="auto", mode="single", force="khanh", new_user_turn=False)
        self.assertEqual(decision["speaker"], "khanh")

    def test_recovery_only_chooses_listener_of_public_question_not_private_event(self):
        history = [{"speaker": "user", "content": "Mọi người nghĩ sao? SECRET", "events": [
                    {"actor_id": "user", "kind": "speech", "text": "Mọi người nghĩ sao?", "witnesses": ["user", "vy"]},
                    {"actor_id": "user", "kind": "whisper", "text": "SECRET", "witnesses": ["user", "han"], "target_id": "han"}]},
                   {"speaker": "vy", "content": "", "reaction_action": "silent", "events": []}]
        decision, state, _ = server.turn_pipeline.route_turn("", "", "", self.pack, copy.deepcopy(self.state), history,
                                source="user", channel_override="auto", mode="single", new_user_turn=False)
        self.assertEqual(decision["speaker"], "vy")
        self.assertNotEqual(decision["reaction_action"], "silent")
        scoped, visible = server.simulation.context(self.pack, state, history, decision, recall=True)
        self.assertNotIn("SECRET", json.dumps(visible, ensure_ascii=False))
        messages, *_ = server.turn_pipeline.compile_turn(self.pack, scoped, visible, decision, [], {})
        self.assertNotIn("SECRET", json.dumps(messages, ensure_ascii=False))

    def test_quality_scene_endpoint_reads_local_fixture_without_provider(self):
        handler = object.__new__(server.Handler)
        handler.path = "/api/group/quality-scenes"
        response = {}
        handler._json = lambda body, code=200: response.update(body=body, code=code)
        with patch("urllib.request.urlopen", side_effect=AssertionError("external call")):
            handler.do_GET()
        self.assertEqual(response["code"], 200)
        expected = json.loads((Path(server.HERE).parent / "gate_eval" / "quality_scenes.json").read_text(encoding="utf-8"))
        self.assertEqual(response["body"], expected)
