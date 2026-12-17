"""Character avatars: stored per vault by content hash, only readable from the vault that owns them."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from rplab.pipeline import golden
from rplab.storage import db, vault
from web import v4_app

OWNER_KEY = "owner-key-1234567890"
FRIEND_KEY = "friend-key-0987654321"
WEBP = b"RIFF\x24\x00\x00\x00WEBPVP8 " + b"\x00" * 24
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 24


class AvatarTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        path = str(Path(self.temp.name) / "v4.db")
        for p in (patch.object(db, "DB_PATH", path), patch.object(v4_app, "AVATAR_DIR", str(Path(self.temp.name) / "avatars")),
                  patch.dict(v4_app._SESSIONS, {}, clear=True), patch.dict(v4_app._FAILS, {}, clear=True)):
            p.start()
            self.addCleanup(p.stop)
        db.init_db(path)
        vault.create_vault("Chủ", OWNER_KEY, owner=True)
        vault.create_vault("Bạn", FRIEND_KEY)
        self.pack, _ = golden.load_golden()
        db.upsert_session("old_session", "group", "Cũ", self.pack, {"x": 1}, [{"speaker": "user", "content": "chào"}])

    def client(self, key=None):
        c = TestClient(v4_app.app)
        if key:
            self.assertEqual(c.post("/v4/vault/unlock", json={"key": key}).status_code, 200)
        return c

    def upload(self, c, data):
        return c.post("/v4/avatar", content=data, headers={"Content-Type": "application/octet-stream"})

    def test_upload_and_read_back(self):
        c = self.client(OWNER_KEY)
        r = self.upload(c, WEBP)
        self.assertEqual(r.status_code, 200, r.text)
        url = r.json()["url"]
        self.assertRegex(url, r"^/v4/avatar/[0-9a-f]{24}\.webp$")
        g = c.get(url)
        self.assertEqual(g.status_code, 200)
        self.assertEqual(g.content, WEBP)
        self.assertEqual(g.headers["content-type"], "image/webp")
        self.assertIn("private", g.headers["cache-control"])
        # same picture, same name
        self.assertEqual(self.upload(c, WEBP).json()["url"], url)
        self.assertTrue(self.upload(c, PNG).json()["url"].endswith(".png"))

    def test_only_images_within_the_size_limit(self):
        c = self.client(OWNER_KEY)
        self.assertEqual(self.upload(c, b"<svg onload=alert(1)>").status_code, 415)
        self.assertEqual(self.upload(c, b"").status_code, 400)
        self.assertEqual(self.upload(c, WEBP + b"\x00" * v4_app.AVATAR_MAX_BYTES).status_code, 413)

    def test_avatars_are_separated_by_vault(self):
        owner, friend = self.client(OWNER_KEY), self.client(FRIEND_KEY)
        url = self.upload(owner, WEBP).json()["url"]
        self.assertEqual(friend.get(url).status_code, 404)
        self.assertEqual(self.client().get(url).status_code, 401)
        self.assertEqual(self.upload(self.client(), WEBP).status_code, 401)

    def test_names_cannot_leave_the_folder(self):
        c = self.client(OWNER_KEY)
        for bad in ("..%2Fv4.db", "abc.webp", "0" * 24 + ".svg"):
            self.assertIn(c.get("/v4/avatar/" + bad).status_code, (404,))

    def test_session_avatars_change_only_the_pack(self):
        owner, friend = self.client(OWNER_KEY), self.client(FRIEND_KEY)
        cid = next(iter(self.pack["characters"]))
        state_before = db.get_session("old_session")["state"]
        url = self.upload(owner, WEBP).json()["url"]
        r = owner.post("/v4/session/avatars", json={"session_id": "old_session", "avatars": {cid: url, "khong_co": url}})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["pack"]["characters"][cid]["meta"]["avatar"], url)
        s = db.get_session("old_session")
        self.assertEqual(s["pack"]["characters"][cid]["meta"]["avatar"], url)
        self.assertEqual(s["state"], state_before)
        self.assertEqual(len(s["history"]), 1)
        # removing, bad URLs, other vaults
        owner.post("/v4/session/avatars", json={"session_id": "old_session", "avatars": {cid: None}})
        self.assertNotIn("avatar", db.get_session("old_session")["pack"]["characters"][cid]["meta"])
        bad = owner.post("/v4/session/avatars", json={"session_id": "old_session", "avatars": {cid: "javascript:alert(1)"}})
        self.assertEqual(bad.status_code, 400)
        self.assertEqual(friend.post("/v4/session/avatars", json={"session_id": "old_session", "avatars": {cid: url}}).status_code, 403)
        self.assertEqual(owner.post("/v4/session/avatars", json={"session_id": "khong_co", "avatars": {}}).status_code, 404)


if __name__ == "__main__":
    unittest.main()
