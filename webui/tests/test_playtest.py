"""Isolated playtest launcher and localhost smoke checks."""
import contextlib
import http.client
import io
import json
from pathlib import Path
import socket
import tempfile
import threading
import unittest
from unittest.mock import patch

from webui import playtest


class PlaytestTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "playtest.db"
        for item in (patch.object(playtest, "PLAYTEST_DB", self.path),
                     patch.object(playtest.server.db, "DB_PATH", str(Path(self.temp.name) / "untouched.db")),
                     patch.object(playtest.server.db, "DATA_DIR", str(Path(self.temp.name) / "real-data")),
                     patch.object(playtest.server.prompts, "DATA_DIR", str(Path(self.temp.name) / "real-data")),
                     patch.object(playtest.server.prompts, "CUSTOM_PATH", str(Path(self.temp.name) / "real-data" / "prompts_custom.json")),
                     patch.object(playtest.server.prompts, "TRACES_DIR", str(Path(self.temp.name) / "real-data" / "traces")),
                     patch.dict(playtest.server.prompts._CACHE, {}, clear=False),
                     patch.dict(playtest.server.prompts._TRACE_MEM, {}, clear=True),
                     patch.dict(playtest.server.prompts._LAST_PREFIX, {}, clear=True),
                     patch.object(playtest.server, "ENV_PATHS", list(playtest.server.ENV_PATHS))):
            item.start()
            self.addCleanup(item.stop)

    def test_local_server_initializes_separate_session_and_restart_preserves_it(self):
        with patch("urllib.request.urlopen", side_effect=AssertionError("unexpected external request")):
            httpd = playtest.create_server(0)
            thread = threading.Thread(target=httpd.serve_forever, daemon=True)
            thread.start()
            try:
                self.assertEqual(httpd.server_address[0], "127.0.0.1")
                conn = http.client.HTTPConnection("127.0.0.1", httpd.server_address[1], timeout=5)
                conn.request("GET", "/api/db/session?id=playtest_ben_nghe")
                response = conn.getresponse()
                self.assertEqual(response.status, 200)
                session = json.loads(response.read())["session"]
                conn.close()
                self.assertEqual(session["title"], "Bến Nghé · Chơi thử")
                self.assertTrue(session["state"]["simulation_enabled"])
                self.assertTrue(session["state"]["three_request_mode"])
                self.assertEqual(Path(playtest.server.db.DATA_DIR), Path(self.temp.name) / "playtest")
                self.assertEqual(Path(playtest.server.prompts.CUSTOM_PATH), Path(self.temp.name) / "playtest" / "prompts_custom.json")
                self.assertEqual(Path(playtest.server.prompts.TRACES_DIR), Path(self.temp.name) / "playtest" / "traces")
                for cid in ("user", "vy", "khanh"):
                    self.assertEqual(session["state"]["entities"][cid]["location_id"], "san_truong")
                    self.assertIn(cid, session["state"]["active_channel"]["participants"])
                session["state"]["clock"]["hour"] = 15
                session["history"] = [{"turn_id": 1, "speaker": "user", "content": "Giữ phiên này"}]
                playtest.server.db.upsert_session(session["id"], "group", session["title"], session["pack"],
                                                  session["state"], session["history"])
                saved = playtest.server.db.get_session(session["id"])
            finally:
                httpd.shutdown()
                thread.join(timeout=5)
                httpd.server_close()
            self.assertFalse(thread.is_alive())
            restarted = playtest.create_server(0)
            try:
                self.assertEqual(playtest.server.db.get_session(playtest.SESSION_ID), saved)
            finally:
                restarted.server_close()
        self.assertTrue(self.path.is_file())
        self.assertFalse((Path(self.temp.name) / "untouched.db").exists())

    def test_no_browser_and_env_file_are_honored(self):
        env_file = Path(self.temp.name) / "fixture.env"
        env_file.write_text("FIXTURE=yes\n", encoding="utf-8")
        class FakeServer:
            server_address = ("127.0.0.1", 7878)
            def serve_forever(self): pass
            def server_close(self): pass
        with patch.object(playtest, "create_server", return_value=FakeServer()) as create, \
             patch.object(playtest.webbrowser, "open") as browser, contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(playtest.main(["--no-browser", "--env-file", str(env_file)]), 0)
        create.assert_called_once_with(7878)
        browser.assert_not_called()
        self.assertEqual(playtest.server.ENV_PATHS, [str(env_file)])

    def test_occupied_port_is_reported_and_does_not_create_database(self):
        with socket.socket() as occupied:
            occupied.bind(("127.0.0.1", 0))
            occupied.listen()
            port = occupied.getsockname()[1]
            output = io.StringIO()
            with contextlib.redirect_stderr(output), patch.object(playtest.webbrowser, "open") as browser:
                self.assertEqual(playtest.main(["--port", str(port), "--no-browser"]), 1)
            self.assertIn(str(port), output.getvalue())
            self.assertIn("127.0.0.1", output.getvalue())
            browser.assert_not_called()
        self.assertFalse(self.path.exists())


if __name__ == "__main__":
    unittest.main()
