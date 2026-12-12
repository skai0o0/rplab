"""Offline single-chat and V2-to-simulation persistence checks."""

import copy
import io
import json
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

from webui.tests.test_group_turn_commit import server


class PlaytestRegressionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="rplab-playtest-")
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        patches = [
            patch.object(server.db, "DB_PATH", str(root / "playtest.sqlite")),
            patch.object(server.db, "DATA_DIR", str(root)),
            patch.object(server.prompts, "TRACES_DIR", str(root / "traces")),
            patch.dict(server.prompts._TRACE_MEM, {}, clear=True),
            patch.dict(server.prompts._LAST_PREFIX, {}, clear=True),
        ]
        for item in patches:
            item.start()
            self.addCleanup(item.stop)

    def request(self, method, path, body=None):
        handler = object.__new__(server.Handler)
        handler.path = path
        handler.wfile = io.BytesIO()
        handler._body = lambda: json.dumps(body, ensure_ascii=False).encode("utf-8")
        response = {}
        handler._json = lambda data, code=200: response.update(body=data, code=code)
        handler.send_response = lambda code: response.update(code=code)
        handler.send_header = lambda *_: None
        handler.end_headers = lambda: None
        if method == "GET":
            handler.do_GET()
        else:
            handler.do_POST()
        response["stream"] = handler.wfile.getvalue()
        return response

    @staticmethod
    def events(response):
        return [json.loads(line[6:]) for line in response["stream"].decode("utf-8").splitlines()
                if line.startswith("data: ")]

    def test_single_chat_streams_from_mock_http_with_card_and_history(self):
        sent = []
        def fake_urlopen(request, timeout):
            sent.append((request.full_url, json.loads(request.data), timeout))
            chunks = [
                {"choices": [{"delta": {"content": "Chào "}}]},
                {"choices": [{"delta": {"content": "Nem!"}, "finish_reason": "stop"}]},
                {"choices": [], "usage": {"prompt_tokens": 17, "completion_tokens": 4, "cost": 0.001}},
            ]
            return io.BytesIO(("".join("data: " + json.dumps(item, ensure_ascii=False) + "\n\n"
                                       for item in chunks) + "data: [DONE]\n\n").encode())

        body = {"session_id": "single-fixture", "user": "Nem",
                "card": {"data": {"name": "Vy", "description": "{{char}} gặp {{user}}."}},
                "history": [{"role": "assistant", "content": "Chào!"}, {"role": "user", "content": "Xin chào"}],
                "options": {"provider": "custom", "base_url": "http://fake-provider.invalid/v1",
                            "model": "fixture-model", "mode": "normal"}}
        with patch.object(server.urllib.request, "urlopen", side_effect=fake_urlopen):
            result = self.request("POST", "/api/chat", body)
        events = self.events(result)
        self.assertEqual(result["code"], 200)
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0][0], "http://fake-provider.invalid/v1/chat/completions")
        messages = sent[0][1]["messages"]
        self.assertIn("Vy gặp Nem", messages[0]["content"])
        self.assertEqual(messages[-2:], body["history"])
        self.assertEqual("".join(item["text"] for item in events if item["type"] == "content"), "Chào Nem!")
        self.assertEqual(next(item for item in events if item["type"] == "usage")["completion_tokens"], 4)
        self.assertEqual(events[-1]["type"], "done")
        self.assertFalse(any(item["type"] == "error" for item in events))

    def test_single_chat_provider_error_is_streamed_without_real_network(self):
        body = {"history": [{"role": "user", "content": "Xin chào"}],
                "options": {"provider": "custom", "base_url": "http://fake-provider.invalid/v1", "model": "fixture"}}
        failure = urllib.error.HTTPError("http://fake-provider.invalid/v1/chat/completions", 503,
                                         "offline", {}, io.BytesIO(b"provider unavailable"))
        with patch.object(server.urllib.request, "urlopen", side_effect=failure):
            events = self.events(self.request("POST", "/api/chat", body))
        self.assertIn("HTTP 503", next(item["text"] for item in events if item["type"] == "error"))
        self.assertEqual(events[-1]["type"], "done")
        self.assertFalse(any(item["type"] == "content" for item in events))

    def test_v2_saved_copy_and_deletion_preserve_original(self):
        pack = {"format": "world-v2", "cast": [{"char_id": "vy"}], "characters": {"vy": {"meta": {"name": "Vy"}}}}
        original_state = {"clock": {"mode": "day_counter", "day": 1, "hour": 8, "minute": 0},
                          "entities": {"user": {"location_id": "yard"}, "vy": {"location_id": "yard"}},
                          "co_mat": ["vy"], "relationships": {"edges": {}}}
        messages = [{"turn_id": 1, "speaker": "user", "content": "Chào Vy"},
                    {"turn_id": 2, "speaker": "vy", "content": "Chào Nem"}]
        original = {"id": "v2-original", "mode": "group", "title": "V2", "pack": pack,
                    "state": original_state, "history": messages}
        saved = self.request("POST", "/api/db/session", original)
        self.assertEqual(saved["code"], 200)
        loaded = self.request("GET", "/api/db/session?id=v2-original")["body"]["session"]
        self.assertEqual(loaded["state"], original_state)
        self.assertEqual(loaded["history"], messages)

        copy_state = copy.deepcopy(loaded["state"])
        copy_state.update(simulation_enabled=True, simulation_revision=0)
        copied = self.request("POST", "/api/db/session", {"id": "simulation-copy", "mode": "group",
            "title": "Bản mô phỏng", "pack": loaded["pack"], "state": copy_state,
            "history": copy.deepcopy(loaded["history"])})
        self.assertEqual(copied["code"], 200)
        self.assertEqual(copied["body"]["simulation_revision"], 0)
        deleted = self.request("POST", "/api/group/delete-message",
                               {"session_id": "simulation-copy", "simulation_revision": 0, "index": 0})
        self.assertEqual(deleted["code"], 200)
        self.assertEqual([item["content"] for item in deleted["body"]["history"]], ["Chào Nem"])
        reloaded_copy = self.request("GET", "/api/db/session?id=simulation-copy")["body"]["session"]
        reloaded_original = self.request("GET", "/api/db/session?id=v2-original")["body"]["session"]
        self.assertEqual(reloaded_copy["history"], deleted["body"]["history"])
        self.assertEqual(reloaded_copy["state"]["simulation_revision"], 1)
        self.assertEqual(reloaded_original["state"], original_state)
        self.assertEqual(reloaded_original["history"], messages)
        self.assertEqual(reloaded_original["pack"], pack)
        self.assertEqual(reloaded_original["title"], "V2")


if __name__ == "__main__":
    unittest.main()
