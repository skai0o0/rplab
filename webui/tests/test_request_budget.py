"""Offline end-to-end request counting using real transport and temporary SQLite."""
import copy
import io
import json
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

from webui.tests.test_group_turn_commit import server


class RequestBudgetTests(unittest.TestCase):
    def setUp(self):
        path = Path(__file__).resolve().parents[2] / "samples" / "hoa_phuong_world.json"
        self.pack, _ = server.rpformat.load_world(json.loads(path.read_text(encoding="utf-8")), search_dirs=[str(path.parent / "chars")])
        self.state = server.rpformat.bootstrap_session(self.pack)
        self.state.update(simulation_enabled=True, three_request_mode=True, simulation_revision=0)
        location = self.state["entities"]["user"]["location_id"]
        for cid in ("vy", "tuan"):
            self.state["entities"][cid]["location_id"] = location
        self.state["active_channel"] = {"channel_type": "in_person", "participants": ["user", "vy", "tuan"]}
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db_patch = patch.object(server.db, "DB_PATH", str(Path(self.temp.name) / "test.db"))
        self.db_patch.start()
        self.addCleanup(self.db_patch.stop)
        server.db.upsert_session("budget", "group", "Test", self.pack, self.state, [])

    def run_turn(self, *, fail=None, request_id="first", state=None, text="Vy ơi, chào bạn. Tuấn ơi, bạn khỏe không?"):
        calls = []
        def urlopen(request, timeout=None):
            body = json.loads(request.data)
            if "questions" in body:
                role = "decision"
                payload = {"answers": {}, "usage": {"prompt_tokens": 2, "completion_tokens": 1, "cost": 0.01}}
            elif not body.get("stream"):
                role = "logic"
                events = [{"text": "Vy ơi, chào bạn.", "kind": "speech", "target_id": "vy"},
                          {"text": "Tuấn ơi, bạn khỏe không?", "kind": "speech", "target_id": "tuan"}]
                payload = {"choices": [{"message": {"content": json.dumps({"events": events}, ensure_ascii=False)}}],
                           "usage": {"prompt_tokens": 2, "completion_tokens": 1, "cost": 0.01}}
            else:
                role = "writer"
                payload = None
            calls.append(role)
            if fail == role + "429":
                raise urllib.error.HTTPError("https://example.invalid", 429, "limit", {}, io.BytesIO(b"limited"))
            if role == fail:
                raise OSError("fixture transport secret")
            if role == "writer":
                content = "" if fail == "empty" else "Tôi không thể viết nội dung này" if fail == "refusal" else "Chào bạn."
                chunks = [{"choices": [{"delta": {"content": content}, **({"finish_reason": "length"} if fail == "cut" else {})}]},
                          {"choices": [], "usage": {"prompt_tokens": 5, "completion_tokens": 3, "cost": 0.02}}]
                return io.BytesIO(b"".join(("data: " + json.dumps(chunk, ensure_ascii=False) + "\n\n").encode() for chunk in chunks) + b"data: [DONE]\n\n")
            return io.BytesIO(json.dumps(payload, ensure_ascii=False).encode())
        handler = object.__new__(server.Handler)
        handler.wfile = io.BytesIO()
        handler.send_response = handler.send_header = handler.end_headers = lambda *args: None
        request = {"session_id": "budget", "request_id": request_id, "state": copy.deepcopy(state or self.state),
                   "pack": self.pack, "history": [], "user_msg": text,
                   "options": {"provider": "openrouter", "model": "fixture", "gate": True,
                               "translate_enabled": True, "fallback_enabled": True, "fallback_model": "other"}}
        with patch.object(server, "env", return_value="fake"), patch("urllib.request.urlopen", side_effect=urlopen), \
             patch.object(server.prompts, "save_trace", return_value={}), patch.object(server.prompts, "save_non_writer_trace", return_value={}):
            server.Handler._group_turn(handler, request)
        events = [json.loads(line[6:]) for line in handler.wfile.getvalue().decode().splitlines() if line.startswith("data: ")]
        return events, calls

    def test_three_requests_owed_retry_and_modes(self):
        events, calls = self.run_turn()
        self.assertEqual(calls, ["logic", "decision", "writer"])
        commit = next(event for event in events if event["type"] == "commit")
        budget = commit["turn"]["request_budget"]
        self.assertEqual(budget["roles"], {"logic": 1, "decision": 1, "writer": 1})
        self.assertEqual(budget["requests"], 3)
        self.assertIn("tuan", commit["state"]["owed"])
        self.assertEqual(budget["total_tokens"], 14)
        again, repeated = self.run_turn()
        self.assertEqual(repeated, [])
        self.assertEqual(next(event for event in again if event["type"] == "commit"), commit)
        self.assertEqual(len(server.db.get_session("budget")["history"]), 2)

    def test_failures_do_not_exceed_budget_or_leak_error(self):
        for fail in ("logic", "decision", "writer", "empty", "refusal"):
            with self.subTest(fail=fail):
                events, calls = self.run_turn(fail=fail, request_id=fail)
                self.assertEqual(len(calls), len(set(calls)))
                self.assertLessEqual(len(calls), 3)
                if fail in ("logic", "decision"):
                    self.assertTrue(any(e["type"] == "commit" for e in events), events)
                    saved = server.db.get_session("budget")
                    self.state = saved["state"]
                else:
                    error = next(e for e in events if e["type"] == "error")
                    self.assertEqual(error["error_kind"], {"writer": "technical", "empty": "invalid_output", "refusal": "refusal"}[fail])
                    self.assertNotIn("secret", json.dumps(error))
                    self.assertFalse(any(e["type"] == "commit" for e in events))

    def test_continue_consumes_owed_without_new_user_input(self):
        first, _ = self.run_turn()
        commit = next(event for event in first if event["type"] == "commit")
        second, calls = self.run_turn(state=commit["state"], request_id="continue", text="")
        continued = next(event for event in second if event["type"] == "commit")
        self.assertEqual(continued["turn"]["speaker"], "tuan")
        self.assertEqual(calls, ["decision", "writer"])
        self.assertNotIn("tuan", continued["state"]["owed"])

    def test_silent_speaker_preserves_other_owed(self):
        self.state["entities"]["vy"]["reaction_goal"] = "observe"
        server.db.upsert_session("budget", "group", "Test", self.pack, self.state, [])
        self.state = server.db.get_session("budget")["state"]
        first, calls = self.run_turn()
        commit = next(event for event in first if event["type"] == "commit")
        self.assertEqual(commit["turn"]["reaction_action"], "silent")
        self.assertEqual(calls, ["logic", "decision"])
        self.assertIn("tuan", commit["state"]["owed"])
        second, _ = self.run_turn(state=commit["state"], request_id="continue", text="")
        self.assertEqual(next(event for event in second if event["type"] == "commit")["turn"]["speaker"], "tuan")

    def test_rate_limit_is_not_retried_and_cut_output_does_not_commit(self):
        for role in ("logic", "decision", "writer"):
            with self.subTest(role=role):
                events, calls = self.run_turn(fail=role + "429", request_id=role + "429")
                self.assertEqual(calls.count(role), 1)
                if role != "writer":
                    self.assertTrue(any(event["type"] == "commit" for event in events))
                    self.state = server.db.get_session("budget")["state"]
                else:
                    self.assertEqual(next(event for event in events if event["type"] == "error")["error_kind"], "technical")
        events, _ = self.run_turn(fail="cut", request_id="cut")
        self.assertEqual(next(event for event in events if event["type"] == "error")["error_kind"], "invalid_output")
        self.assertFalse(any(event["type"] == "commit" for event in events))

    def test_client_cannot_disable_authoritative_budget(self):
        forged = copy.deepcopy(self.state)
        forged["simulation_enabled"] = False
        forged["three_request_mode"] = False
        events, calls = self.run_turn(state=forged)
        commit = next(event for event in events if event["type"] == "commit")
        self.assertEqual(calls, ["logic", "decision", "writer"])
        self.assertTrue(commit["state"]["three_request_mode"])
        self.assertEqual(commit["turn"]["request_budget"]["requests"], 3)

    def test_private_and_movement_do_not_invoke_logic(self):
        for text in ('Tôi nói nhỏ với Vy “Chuyện này là bí mật. Bạn giữ nhé.”',
                     'Tôi đi đến sân trường. Tôi chào mọi người.'):
            with self.subTest(text=text):
                events, calls = self.run_turn(text=text, request_id=text)
                self.assertNotIn("logic", calls)
                self.assertTrue(any(event["type"] == "commit" for event in events), events)
                self.state = server.db.get_session("budget")["state"]


if __name__ == "__main__":
    unittest.main()
