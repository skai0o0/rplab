"""Deleting the newest message puts the world back as it was before that message."""

import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.v3.test_continuity_and_k25 import make_k25_pack
from web import server

db = server.db


class DeleteRestoresWorldTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        for p in (
            patch.object(db, "DB_PATH", str(Path(self.temp.name) / "t.db")),
            patch.object(server.prompts, "TRACES_DIR", self.temp.name),
            patch.dict(server.prompts._TRACE_MEM, {}, clear=True),
            patch.dict(server.prompts._LAST_PREFIX, {}, clear=True),
        ):
            p.start()
            self.addCleanup(p.stop)
        db.init_db(db.DB_PATH)
        created = self._post("/api/group/simulation/create", {"pack": make_k25_pack()})
        self.sid = created["body"]["session_id"]

    def _post(self, path, payload):
        h = object.__new__(server.Handler)
        h.path = path
        h._body = lambda: json.dumps(payload, ensure_ascii=False).encode("utf-8")
        out = {}
        h._json = lambda body, code=200: out.update(body=body, code=code)
        h.do_POST()
        return out

    def _turn(self, mood, user_input="", speaker="duong_ngoc_anh"):
        """Commit one turn that changes the world (scene mood) and return the saved state."""
        sess = db.get_session(self.sid)
        state = copy.deepcopy(sess["state"])
        state["scene_vibe"] = mood
        tid = len(sess["history"]) + (2 if user_input else 1)
        commit = {"type": "commit", "turn": {"turn_id": tid, "speaker": speaker, "content": f'"{mood}"'}, "state": state}
        db.commit_simulation_turn(self.sid, f"r{tid}", sess["state"]["simulation_revision"], commit, user_input)
        return db.get_session(self.sid)

    def _delete(self, index):
        rev = db.get_session(self.sid)["state"]["simulation_revision"]
        return self._post("/api/group/simulation/delete", {"session_id": self.sid, "simulation_revision": rev, "index": index})

    def test_deleting_from_the_end_walks_the_world_back(self):
        start = db.get_session(self.sid)["state"]["scene_vibe"]
        self._turn("awkward", user_input="*Tôi ngồi xuống.*")  # user message + reply
        self._turn("intimate")  # chain reply
        res = self._delete(2)
        self.assertTrue(res["body"]["state_restored"])
        self.assertEqual(db.get_session(self.sid)["state"]["scene_vibe"], "awkward")
        self._delete(1)  # the reply to the player
        self._delete(0)  # the player's own message
        after = db.get_session(self.sid)
        self.assertEqual(after["history"], [])
        self.assertEqual(after["state"]["scene_vibe"], start)
        self.assertEqual(after["state"]["simulation_revision"], 5)

    def test_older_message_keeps_the_world(self):
        self._turn("awkward", user_input="*Tôi ngồi xuống.*")
        self._turn("intimate")
        res = self._delete(1)
        self.assertFalse(res["body"]["state_restored"])
        self.assertEqual(db.get_session(self.sid)["state"]["scene_vibe"], "intimate")

    def test_world_edit_after_the_message_is_not_undone(self):
        self._turn("awkward", user_input="*Tôi ngồi xuống.*")
        sess = db.get_session(self.sid)
        state = copy.deepcopy(sess["state"])
        state["scene_vibe"] = "conflict"
        db.update_background_state(self.sid, state["simulation_revision"], state)
        res = self._delete(1)
        self.assertFalse(res["body"]["state_restored"])
        self.assertEqual(db.get_session(self.sid)["state"]["scene_vibe"], "conflict")

    def test_aiming_the_camera_does_not_keep_the_message_from_being_undone(self):
        self._turn("awkward", user_input="*Tôi ngồi xuống.*")
        rev = self._turn("intimate")["state"]["simulation_revision"]
        res = self._post("/api/group/director", {"session_id": self.sid, "simulation_revision": rev, "command": "/goto căn tin"})
        self.assertEqual(res["code"], 200, res)
        self.assertTrue(self._delete(2)["body"]["state_restored"])
        self.assertEqual(db.get_session(self.sid)["state"]["scene_vibe"], "awkward")

    def test_a_snapshot_saved_in_the_old_shape_still_walks_back(self):
        """Snapshots from before state_version 1 carry the mirrored keys and the old flags."""
        import zlib

        self._turn("awkward", user_input="*Tôi ngồi xuống.*")
        self._turn("intimate")
        key = db.get_session(self.sid)["history"][2]["snapshot_id"]
        with db._db() as conn:
            payload = json.loads(zlib.decompress(conn.execute(
                "SELECT payload FROM turn_snapshots WHERE snapshot_id=?", (key,)).fetchone()[0]))
            payload.pop("state_version", None)
            payload.update(simulation_enabled=True, engine_version="v3", three_request_mode=True,
                           dia_diem="?", co_mat=["ghost"], im_lang={}, tom_tat="old")
            conn.execute("UPDATE turn_snapshots SET payload=? WHERE snapshot_id=?",
                         (zlib.compress(json.dumps(payload).encode()), key))
        res = self._delete(2)
        self.assertTrue(res["body"]["state_restored"])
        state = db.get_session(self.sid)["state"]
        self.assertEqual(state["scene_vibe"], "awkward")
        self.assertEqual(state["state_version"], 1)
        for old in ("simulation_enabled", "engine_version", "three_request_mode", "dia_diem", "co_mat", "im_lang", "tom_tat"):
            self.assertNotIn(old, state)


if __name__ == "__main__":
    unittest.main()
