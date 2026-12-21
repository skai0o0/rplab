"""V4 Phase 4: vault keys, per-vault data and API keys, and the FastAPI bridge."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from rplab.pipeline import golden
from rplab.providers import llm
from rplab.storage import db, vault
from web import server as legacy
from web import v4_app

OWNER_KEY = "owner-key-1234567890"
FRIEND_KEY = "friend-key-0987654321"


class VaultServerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        path = str(Path(self.temp.name) / "v4.db")
        for p in (patch.object(db, "DB_PATH", path), patch.object(legacy.prompts, "TRACES_DIR", self.temp.name),
                  patch.dict(v4_app._SESSIONS, {}, clear=True), patch.dict(v4_app._FAILS, {}, clear=True),
                  patch.dict("os.environ", {"OPENROUTER_API_KEY": "server-env-key"})):
            p.start()
            self.addCleanup(p.stop)
        db.init_db(path)
        self.owner_id, _ = vault.create_vault("Chủ", OWNER_KEY, owner=True)
        self.friend_id, _ = vault.create_vault("Bạn", FRIEND_KEY)
        # a pre-vault session belongs to the owner
        pack, _ = golden.load_golden()
        self.pack = pack
        db.upsert_session("old_session", "group", "Cũ", pack, {}, [])

    def client(self, key=None):
        c = TestClient(v4_app.app)
        if key:
            r = c.post("/v4/vault/unlock", json={"key": key})
            self.assertEqual(r.status_code, 200, r.text)
        return c

    def test_spend_report_is_per_vault(self):
        from rplab.providers import spend
        from rplab.storage import vault_ctx

        spend.enable()
        self.addCleanup(spend.disable)
        spend.record({"cost": 0.5}, model="owner-model")  # the server's own .env key
        with vault_ctx.use({"id": self.friend_id, "owner": False, "keys": {}}), spend.purpose("writer"):
            spend.record({"cost": 0.25, "prompt_tokens": 100}, model="friend-model")
        self.assertEqual(self.client().get("/v4/spend").status_code, 401)
        friend = self.client(FRIEND_KEY).get("/v4/spend").json()
        self.assertAlmostEqual(friend["today"]["total"]["cost"], 0.25)
        self.assertEqual(friend["week"]["by_purpose"][0]["name"], "writer")
        owner = self.client(OWNER_KEY).get("/v4/spend").json()
        self.assertAlmostEqual(owner["week"]["total"]["cost"], 0.5)

    def test_unlock_moves_keys_from_an_old_settings_row_into_the_vault(self):
        from rplab.storage import vault_ctx

        old = {"provider": "custom", "model": "m", "api_key": "old-custom", "extract_api_key": "old-logic",
               "translate_enabled": True, "lore_budget": 900}
        with vault_ctx.use({"id": self.friend_id, "name": "Bạn", "owner": False, "keys": {}}):
            with db._db() as conn:  # written the way the old page saved it
                conn.execute("INSERT INTO settings (scope, data_json, updated_at) VALUES (?, ?, 0)",
                             (vault_ctx.scope_name("group"), legacy.json.dumps(old)))
        friend = self.client(FRIEND_KEY)
        info = friend.get("/v4/vault/status").json()
        self.assertTrue(info["keys"]["LOGIC_API_KEY"] and info["keys"]["CUSTOM_API_KEY"])
        saved = friend.get("/api/db/settings?scope=group").json()["data"]
        self.assertEqual(saved, {"provider": "custom", "model": "m", "settings_version": 1})
        v = vault.find_vault(FRIEND_KEY)
        self.assertEqual(vault.load_secrets(v), {"CUSTOM_API_KEY": "old-custom", "LOGIC_API_KEY": "old-logic"})
        with db._db() as conn:
            raw = conn.execute("SELECT data_json FROM settings WHERE scope LIKE ?", ("%" + self.friend_id + "%",)).fetchone()[0]
        self.assertNotIn("old-logic", raw)
        self.assertNotIn("old-custom", raw)

    def test_a_key_already_in_the_vault_keeps_winning_over_the_settings_copy(self):
        v = vault.find_vault(OWNER_KEY)
        vault.set_secret(v, "CUSTOM_API_KEY", "vault-custom")
        db.save_settings("group", {"model": "m"})
        with db._db() as conn:
            conn.execute("UPDATE settings SET data_json = ? WHERE scope = 'group'",
                         (legacy.json.dumps({"model": "m", "api_key": "stale"}),))
        self.client(OWNER_KEY)
        self.assertEqual(vault.load_secrets(v), {"CUSTOM_API_KEY": "vault-custom"})
        self.assertEqual(db.get_settings("group"), {"model": "m", "settings_version": 1})

    def test_only_the_owner_vault_changes_the_shared_prompts(self):
        from rplab.storage import prompts

        custom = str(Path(self.temp.name) / "prompts_custom.json")
        with patch.object(prompts, "CUSTOM_PATH", custom), patch.object(prompts, "DATA_DIR", self.temp.name), \
                patch.dict(prompts._CACHE, {"def_mtime": None, "cust_mtime": None, "default": None, "custom": {}, "merged": None}):
            friend, owner = self.client(FRIEND_KEY), self.client(OWNER_KEY)
            studio = friend.get("/api/prompts").json()
            key = next(k for k, it in studio["items"].items() if not it["locked"])
            self.assertTrue(studio["assembled"])
            self.assertNotIn("custom_path", studio)
            r = friend.post("/api/prompts", json={"updates": {key: {"text": "x"}}})
            self.assertEqual(r.status_code, 403)
            self.assertFalse(Path(custom).exists())
            saved = owner.post("/api/prompts", json={"updates": {key: {"text": "đã sửa"}}}).json()
            self.assertTrue(saved["items"][key]["is_custom"])
            self.assertEqual(owner.post("/api/prompts", json={"action": "reset", "keys": []}).status_code, 400)
            back = owner.post("/api/prompts", json={"action": "reset", "keys": [key]}).json()
            self.assertFalse(back["items"][key]["is_custom"])

    def test_deleting_a_session_removes_every_row_it_owns(self):
        owner = self.client(OWNER_KEY)
        with db._db() as conn:
            conn.execute("INSERT INTO message_reactions VALUES ('old_session', 1, 'sig', 2, 0)")
            conn.execute("INSERT INTO trace_invalidations(session_id, first_invalid_turn) VALUES ('old_session', 0)")
        self.assertTrue(owner.post("/api/db/session/delete", json={"id": "old_session"}).json()["ok"])
        with db._db() as conn:
            for table in ("sessions", "message_reactions", "trace_invalidations", "turn_snapshots", "timeline_checkpoints"):
                col = "id" if table == "sessions" else "session_id"
                self.assertEqual(conn.execute(f"SELECT COUNT(*) FROM {table} WHERE {col}='old_session'").fetchone()[0], 0, table)

    def test_locked_requests_are_refused(self):
        c = self.client()
        self.assertEqual(c.get("/api/db/sessions").status_code, 401)
        self.assertEqual(c.post("/v4/vault/unlock", json={"key": "sai-khoa-hoan-toan-123"}).status_code, 401)

    def test_sessions_are_separated(self):
        owner, friend = self.client(OWNER_KEY), self.client(FRIEND_KEY)
        r = friend.post("/api/group/simulation/create", json={"session_id": "friend_s", "title": "Của bạn",
                                                              "pack": self.pack, "state": {}, "history": []})
        self.assertEqual(r.status_code, 200, r.text)
        ids = lambda c: {s["id"] for s in c.get("/api/db/sessions").json()["sessions"]}
        self.assertEqual(ids(friend), {"friend_s"})
        self.assertEqual(ids(owner), {"old_session"})
        self.assertEqual(friend.get("/api/db/session?id=old_session").status_code, 403)
        self.assertEqual(owner.post("/api/db/session/delete", json={"id": "friend_s"}).status_code, 403)

    def test_api_keys_are_per_vault_and_encrypted(self):
        friend = self.client(FRIEND_KEY)
        with vault.use({"id": self.friend_id, "name": "Bạn", "owner": False, "keys": {}}):
            self.assertEqual(llm.env("OPENROUTER_API_KEY"), "")  # never the server's key
        with vault.use({"id": self.owner_id, "name": "Chủ", "owner": True, "keys": {}}):
            self.assertEqual(llm.env("OPENROUTER_API_KEY"), "server-env-key")
        r = friend.post("/v4/vault/keys", json={"OPENROUTER_API_KEY": "sk-friend", "VENICE_API_KEY": "vn-friend"})
        self.assertTrue(r.json()["keys"]["OPENROUTER_API_KEY"])
        self.assertTrue(r.json()["keys"]["VENICE_API_KEY"])
        with db._db() as conn:
            stored = conn.execute("SELECT ciphertext FROM vault_secrets").fetchone()[0]
        self.assertNotIn("sk-friend", stored)
        v = vault.find_vault(FRIEND_KEY)
        secrets = vault.load_secrets(v)
        self.assertEqual(secrets["OPENROUTER_API_KEY"], "sk-friend")
        self.assertEqual(secrets["VENICE_API_KEY"], "vn-friend")

    def test_rate_limit_after_repeated_failures(self):
        c = self.client()
        for _ in range(v4_app.FAIL_LIMIT):
            c.post("/v4/vault/unlock", json={"key": "sai-khoa-hoan-toan-123"})
        self.assertEqual(c.post("/v4/vault/unlock", json={"key": OWNER_KEY}).status_code, 429)

    def test_lock_ends_the_session(self):
        c = self.client(OWNER_KEY)
        self.assertTrue(c.get("/v4/vault/status").json()["open"])
        c.post("/v4/vault/lock")
        self.assertFalse(c.get("/v4/vault/status").json()["open"])

    def test_short_keys_are_rejected(self):
        with self.assertRaises(ValueError):
            vault.create_vault("x", "ngan")


if __name__ == "__main__":
    unittest.main()
