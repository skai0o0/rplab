"""A quiet event stream gets SSE heartbeats, so the phone can tell a slow model from a dead link."""
import time
import unittest
from unittest import mock

from web import v4_app
import web.server as legacy


def slow_stream(self):
    self.send_response(200)
    self.send_header("Content-Type", "text/event-stream; charset=utf-8")
    self.end_headers()
    time.sleep(0.35)
    self.wfile.write(b'data: {"type": "done"}\n\n')


def slow_json(self):
    self.send_response(200)
    self.send_header("Content-Type", "application/json")
    self.end_headers()
    time.sleep(0.25)
    self.wfile.write(b"{}")


class HeartbeatTest(unittest.TestCase):
    def run_with(self, handler):
        with mock.patch.object(v4_app, "HEARTBEAT_SECS", 0.1), mock.patch.object(legacy.Handler, "do_POST", handler):
            _, _, chunks = v4_app.run_legacy("POST", "/api/group/turn", {}, b"", None)
            return list(chunks)

    def test_quiet_event_stream_gets_pings_then_the_data(self):
        out = self.run_with(slow_stream)
        self.assertGreaterEqual(out.count(b": ping\n\n"), 2)
        self.assertEqual(out[-1], b'data: {"type": "done"}\n\n')

    def test_plain_json_gets_no_pings(self):
        self.assertEqual(self.run_with(slow_json), [b"{}"])


if __name__ == "__main__":
    unittest.main()
