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
                             "history": session["history"], "user_msg": text, "options": {}})
        return [json.loads(line[6:]) for line in handler.wfile.getvalue().decode().splitlines() if line.startswith("data: ")]

    def post(self, path, payload):
        handler = object.__new__(server.Handler)
        handler.path = path
        handler._body = lambda: json.dumps(payload, ensure_ascii=False).encode()
        result = {}
        handler._json = lambda body, code=200: result.update(body=body, code=code)
        handler.do_POST()
        return result

    def test_public_question_three_silent_npcs_stop_before_provider_in_both_modes(self):
        for budget_mode in (False, True):
            with self.subTest(budget=budget_mode):
                sid = f"mode-{budget_mode}"
                state = copy.deepcopy(self.state)
                state["three_request_mode"] = budget_mode
                server.db.upsert_session(sid, "group", "K25", self.pack, state, [])
                directed = {"speaker": "vy", "owed": ["khanh", "han"], "cost": 0,
                            "_reaction_suggestions": {"vy": "silent", "khanh": "silent", "han": "silent"}}
                with patch.object(server, "env", return_value="fake"), \
                     patch.object(server.group, "direct", return_value=directed) as decision, \
                     patch.object(server.turn_writer, "render_turn", side_effect=AssertionError("Writer called")), \
                     patch.object(server.turn_writer, "render_budget_turn", side_effect=AssertionError("Writer called")), \
                     patch.object(server.prompts, "save_non_writer_trace", return_value={}):
                    speakers = []
                    for turn in range(3):
                        events = self.turn(sid, turn, f"req-{turn}", self.question if turn == 0 else "")
                        self.assertFalse(any(event["type"] == "error" for event in events), events)
                        commit = next(event for event in events if event["type"] == "commit")
                        speakers.append(commit["turn"]["speaker"])
                        self.assertEqual(commit["turn"]["reaction_action"], "silent")
                        if turn == 0 and not budget_mode:
                            self.assertEqual(set(commit["state"]["owed"]), {"khanh", "han"})
                    self.assertEqual(set(speakers), {"vy", "khanh", "han"})
                    self.assertNotIn("tuan", speakers)
                    prior = server.db.get_session(sid)
                    # A duplicate of the most recent committed request returns the saved result.
                    replay = self.turn(sid, 2, "req-2")
                    self.assertEqual(next(event for event in replay if event["type"] == "commit"), commit)
                    before_calls = decision.call_count
                    stopped = self.turn(sid, 3, "req-stop")
                    self.assertEqual(decision.call_count, before_calls)
                    self.assertEqual(next(event for event in stopped if event["type"] == "error")["error_kind"], "no_reaction")
                    self.assertFalse(any(event["type"] == "commit" for event in stopped))
                    self.assertEqual(server.db.get_session(sid), prior)
                    player = self.post("/api/group/player", {"session_id": sid, "action": "turn", "simulation_revision": 3,
                                       "request_id": "player-stop", "user_msg": ""})
                    self.assertEqual((player["code"], player["body"]["error_kind"]), (409, "no_reaction"))
                    self.assertEqual(decision.call_count, before_calls)
                    preview = self.post("/api/group/preview", {"session_id": sid, "state": prior["state"], "pack": prior["pack"],
                                        "history": prior["history"], "user_msg": "", "options": {}})
                    self.assertEqual((preview["code"], preview["body"]["error_kind"]), (409, "no_reaction"))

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
