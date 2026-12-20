"""Tests for Creator Studio: library storage, engine verifier, dry-run preview, AI co-pilot, and FastAPI routes."""

from __future__ import annotations

import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from rplab.pipeline import creator_assist, creator_preview, golden
from rplab.providers import spend
from rplab.schemas import verify
from rplab.storage import db, vault, vault_ctx
from web import server as legacy, v4_app

OWNER_KEY = "owner-creator-key-123456"
FRIEND_KEY = "friend-creator-key-654321"
ROOT_DIR = Path(__file__).resolve().parents[2]


def _sample_char() -> dict:
    p = ROOT_DIR / ".agents" / "skills" / "rplab-v4-creator" / "assets" / "char.template.json"
    return json.loads(p.read_text(encoding="utf-8-sig"))


class CreatorStudioTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db_path = str(Path(self.temp.name) / "creator.db")
        for p in (
            patch.object(db, "DB_PATH", self.db_path),
            patch.object(legacy.prompts, "TRACES_DIR", self.temp.name),
            patch.dict(v4_app._SESSIONS, {}, clear=True),
            patch.dict(v4_app._FAILS, {}, clear=True),
            patch.dict("os.environ", {"OPENROUTER_API_KEY": "test-or-key"}),
        ):
            p.start()
            self.addCleanup(p.stop)
        db.init_db(self.db_path)
        self.owner_id, _ = vault.create_vault("Owner", OWNER_KEY, owner=True)
        self.friend_id, _ = vault.create_vault("Friend", FRIEND_KEY)

    def _client(self, key: str | None = None) -> TestClient:
        c = TestClient(v4_app.app)
        if key:
            r = c.post("/v4/vault/unlock", json={"key": key})
            self.assertEqual(r.status_code, 200, r.text)
        return c

    def test_library_crud_vault_isolation_and_lazy_migration(self):
        pack, _ = golden.load_golden()
        # Seed legacy editor_worlds draft for owner
        with vault_ctx.use({"id": self.owner_id, "owner": True, "keys": {}}):
            db.save_editor_world(pack, "current")

        owner = self._client(OWNER_KEY)
        friend = self._client(FRIEND_KEY)

        # Unauthenticated rejected
        self.assertEqual(self._client().get("/v4/library").status_code, 401)

        # Lazy migration brings legacy draft once
        r = owner.get("/v4/library?kind=world")
        self.assertEqual(r.status_code, 200)
        items = r.json()["items"]
        self.assertEqual(len(items), 1)
        migrated_id = items[0]["id"]
        self.assertEqual(items[0]["version"], 1)

        # Friend vault cannot see or delete owner's item
        self.assertEqual(friend.get("/v4/library?kind=world").json()["items"], [])
        self.assertEqual(friend.get(f"/v4/library/{migrated_id}").status_code, 404)
        self.assertEqual(friend.delete(f"/v4/library/{migrated_id}").status_code, 403)

        # Deleting migrated item must NOT resurrect on next list call
        self.assertEqual(owner.delete(f"/v4/library/{migrated_id}").status_code, 200)
        self.assertEqual(owner.get("/v4/library?kind=world").json()["items"], [])

        # Char CRUD + version bump
        ch = _sample_char()
        cr = owner.post("/v4/library", json={"kind": "char", "data": ch}).json()["item"]
        self.assertEqual(cr["version"], 1)
        ch2 = copy.deepcopy(ch)
        ch2["core"]["one_liner"] = "Updated line"
        up = owner.put(f"/v4/library/{cr['id']}", json={"data": ch2}).json()["item"]
        self.assertEqual(up["version"], 2)
        self.assertEqual(up["summary"], "Updated line")

    def test_verify_voice_lint_world_checks_quick_fix_and_cli(self):
        ch = _sample_char()
        ch["meta"]["age"] = 16
        ch["voice"]["dialect"] = "Nam Bộ"
        ch["voice"]["tone"] = "Phát âm tròn chữ."
        ch["voice"]["modes"]["in_person"]["tics"] = ["Ờ..."]
        ch["voice"]["modes"]["in_person"]["samples"] = ["\"… Chào cậu nhé.\"", "\"Tớ không biết đâu...\"", "\"Hừ...\""]
        rep = verify.verify_char(ch)
        codes = {it["code"] for it in rep["issues"]}
        self.assertIn("char_under_18", codes)
        self.assertIn("voice_sound_description", codes)
        self.assertIn("voice_tic_ellipsis", codes)
        self.assertIn("voice_sample_leading_ellipsis", codes)
        self.assertIn("voice_sample_ellipsis_count", codes)
        self.assertIn("dialect_clash", codes)

        tic_issue = next(it for it in rep["issues"] if it["code"] == "voice_tic_ellipsis")
        self.assertIsNotNone(tic_issue["fix"])
        fixed = verify.apply_quick_fix("char", ch, tic_issue["fix"])
        self.assertEqual(fixed["voice"]["modes"]["in_person"]["tics"][0], "Ờ")

        # World checks + quick fix
        pack, _ = golden.load_golden()
        w = copy.deepcopy(pack)
        first_loc = next(iter(w["locations"]))
        w["locations"][first_loc]["tags"] = ["public", "private_possible"]
        w["locations"][first_loc]["adjacent"] = [{"to": first_loc, "barrier": "invalid_wall"}]
        wrep = verify.verify_world(w)
        wcodes = {it["code"] for it in wrep["issues"]}
        self.assertIn("loc_public_private_clash", wcodes)
        self.assertIn("loc_barrier_invalid", wcodes)
        clash = next(it for it in wrep["issues"] if it["code"] == "loc_public_private_clash")
        wfixed = verify.apply_quick_fix("world", w, clash["fix"])
        self.assertNotIn("public", wfixed["locations"][first_loc]["tags"])

        # CLI validate.py smoke check
        tpl_char = ROOT_DIR / ".agents" / "skills" / "rplab-v4-creator" / "assets" / "char.template.json"
        proc = subprocess.run(
            [sys.executable, str(ROOT_DIR / ".agents" / "skills" / "rplab-v4-creator" / "scripts" / "validate.py"), str(tpl_char)],
            cwd=str(ROOT_DIR),
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_dry_run_previews(self):
        pack, _ = golden.load_golden()
        ch = _sample_char()
        pron_char = creator_preview.preview_pronouns("char", ch, situation="normal")
        self.assertTrue(len(pron_char["rows"]) >= 1)

        pron_world = creator_preview.preview_pronouns("world", pack, situation="private")
        han = next(r for r in pron_world["rows"] if (r["src"], r["dst"]) == ("han", "user"))
        self.assertEqual((han["tier"], han["self"], han["call"]), ("private", "mình", "Nem"))

        book = {
            "format": "rplab-lore-1",
            "id": "lb_test",
            "name": "Sổ mẫu",
            "enabled": True,
            "entries": [
                {
                    "id": "k_hit", "title": "Từ khóa trúng", "kind": "fact",
                    "content": "Chi tiết về đồ án cũ.", "on": "mention",
                    "keys": ["đồ án"], "channel": "", "vibe": [],
                    "chars": [], "locs": [], "known_by": ["all"],
                    "priority": 50, "sticky": 0, "links": [], "enabled": True,
                },
                {
                    "id": "k_miss", "title": "Sai kênh", "kind": "fact",
                    "content": "Chỉ dùng khi nhắn tin.", "on": "always",
                    "keys": [], "channel": "texting", "vibe": [],
                    "chars": [], "locs": [], "known_by": ["all"],
                    "priority": 50, "sticky": 0, "links": [], "enabled": True,
                },
            ],
        }
        trig = creator_preview.preview_triggers(
            "world", pack, lorebooks=[book], channel="in_person", sample_text="Cậu làm đồ án tới đâu rồi?",
        )
        self.assertTrue(any(a["id"] == "k_hit" for a in trig["active"]))
        self.assertTrue(any(s["id"] == "k_miss" for s in trig["skipped"]))

        zones = creator_preview.preview_zones("world", pack, lorebooks=[book], sample_text="Chào buổi sáng!")
        self.assertEqual(len(zones["zones"]), 4)
        self.assertGreater(zones["total_tokens"], 0)

        sched = creator_preview.preview_schedule(pack)
        self.assertEqual(len(sched["timeline"]), 5)

    def test_ai_copilot_repair_and_ephemeral_sandbox(self):
        bad_card = _sample_char()
        bad_card["voice"]["tone"] = "Phát âm tròn chữ."
        fixed_card = _sample_char()

        with patch.object(
            creator_assist.decisions, "extract_json",
            side_effect=[(bad_card, 0.001), (fixed_card, 0.001)],
        ):
            res = creator_assist.draft_char("Cô gái sinh viên", {"extract_provider": "openrouter"})
        self.assertTrue(res["repaired"])
        self.assertTrue(res["report"]["ok"])
        self.assertAlmostEqual(res["cost"], 0.002)

        # Draft world preserves passed library characters verbatim
        lib_ch = _sample_char()
        lib_ch["id"] = "custom_lan"
        pack, _ = golden.load_golden()
        draft_w = copy.deepcopy(pack)
        with patch.object(creator_assist.decisions, "extract_json", return_value=(draft_w, 0.002)):
            wres = creator_assist.draft_world("Khu trọ", {"extract_provider": "openrouter"}, existing_chars=[lib_ch])
        self.assertIn("custom_lan", wres["world"]["characters"])
        self.assertEqual(wres["world"]["characters"]["custom_lan"]["meta"]["name"], lib_ch["meta"]["name"])

        # Sandbox SSE turn must NOT write to sessions table
        owner = self._client(OWNER_KEY)
        ch = _sample_char()

        class _FakeResp:
            def __init__(self, lines):
                self._lines = list(lines)
            def read1(self, _n=65536):
                return self._lines.pop(0) if self._lines else b""

        def _fake_open_stream(url, body, headers):
            return _FakeResp([
                b'data: {"choices":[{"delta":{"content":"*Lan g\xe1\xba\xad\x74 \xc4\x91\xe1\xba\xa7u.* \\"\xe1\xbb\x9c, \xc4\x91\xe1\xbb\x83 tui coi cho \xc3\xb4ng.\\""},"finish_reason":"stop"}],'
                b'"provider":"openrouter","usage":{"prompt_tokens":50,"completion_tokens":12,"cost":0.0005}}\n\n',
                b'data: [DONE]\n\n',
            ])

        spend.enable(self.db_path)
        self.addCleanup(spend.disable)
        with patch.object(creator_assist.llm, "open_stream", side_effect=_fake_open_stream):
            res = owner.post("/v4/creator/sandbox-turn", json={
                "kind": "char",
                "data": ch,
                "history": [],
                "user_msg": "Xem giúp tôi bản vẽ này nha.",
                "channel": "in_person",
                "vibe": "lively",
            })
        self.assertEqual(res.status_code, 200)
        self.assertIn('"type": "done"', res.text)
        self.assertIn('"pronoun_check": {"ok": true', res.text)
        with vault_ctx.use({"id": self.owner_id, "owner": True, "keys": {}}):
            self.assertEqual(db.list_sessions(), [])
            rep = db.spend_summary(since=0, vault_id=self.owner_id, owner=True)
            self.assertTrue(any(r["name"] == "creator" for r in rep["by_purpose"]))

    def test_verify_world_handles_malformed_llm_shapes_without_crashing(self):
        malformed = {
            "format": "world-v2",
            "id": "Bad-Id!",
            "meta": {"name": ""},
            "locations": [{"id": "loc1", "name": "Phố"}],
            "characters": [{"id": "nv1"}],
            "cast": {"nv1": {"role_in_world": "bạn", "secrets": ["bí mật chuỗi"]}},
            "lore": "bad",
            "relationships": {"edges": [{"from": "nv1", "to": "user", "tag": "bạn"}]},
            "initial_facts": ["fact chuỗi"],
        }
        rep = verify.verify_world(malformed)
        self.assertFalse(rep["ok"])
        codes = {it["code"] for it in rep["issues"]}
        self.assertIn("world_locations_type", codes)
        self.assertIn("world_characters_type", codes)
        self.assertIn("world_cast_type", codes)
        self.assertIn("rel_edges_type", codes)

    def test_draft_world_coerces_messy_llm_output_and_survives_repair_failure(self):
        messy_world = {
            "meta": {"name": "Quán Cà Phê Sách", "genre": "Đời thường"},
            "locations": [
                {"id": "Sân Vườn", "name": "Sân Vườn", "parent": None, "desc": "Sân thoáng.", "tags": ["outdoor", "public"]},
                {"id": "Quầy Pha", "name": "Quầy Pha", "parent": "Sân Vườn", "desc": "Quầy gỗ.", "tags": ["indoor"]},
            ],
            "characters": [
                {
                    "meta": {"name": "Ngọc Minh", "age": "24", "gender": "nữ"},
                    "core": {"one_liner": "Cô chủ tiệm sách nhỏ.", "personality": "Nhẹ nhàng; hay cười"},
                    "voice": {
                        "dialect": "Trung tính",
                        "tone": "Chậm rãi.",
                        "modes": {
                            "in_person": {"style": "Tự nhiên.", "tics": ["À ha..."], "samples": ["\"Ngồi đây nha.\"", "\"Trà mới pha đó.\"", "\"Thôi đừng giận mà.\""]},
                            "texting": {"style": "Ngắn.", "samples": ["đợi chút nha", "tới chưa", "ngủ ngon"]},
                        },
                    },
                }
            ],
            "cast": {
                "ngoc_minh": {
                    "role_in_world": "Chủ quán",
                    "start_location": "Sân Vườn",
                    "goal": "Giữ tiệm sách yên ấm",
                    "secrets": ["Từng bỏ việc văn phòng để mở tiệm."],
                }
            },
            "relationships": {
                "edges": [{"from": "ngoc_minh", "to": "user", "tag": "bạn cũ", "level": 70}]
            },
            "initial_facts": ["Quán mới mở lại cuối tuần trước."],
            "opening": {"user_start_location": "Sân Vườn", "tension": "1", "narration": "Chuông cửa khẽ reo."},
        }
        # Also force repair pass via a warning and make Call #2 fail with context-size error
        messy_world["characters"][0]["voice"]["tone"] = "Phát âm nhẹ nhàng."
        lib_ch = _sample_char()
        lib_ch["id"] = "custom_lan"

        with patch.object(
            creator_assist.decisions,
            "extract_json",
            side_effect=[
                (messy_world, 0.0),
                RuntimeError('HTTP 400: {"detail":"max_tokens outside configured context"}'),
            ],
        ):
            res = creator_assist.draft_world(
                "Tiệm cà phê sách Đà Lạt",
                {
                    "provider": "custom",
                    "model": "google/gemma-4-26B-A4B-it",
                    "base_url": "https://x.test/v1",
                    "extract_provider": "custom",
                    "extract_model": "",
                },
                existing_chars=[lib_ch],
                char_count=2,
            )

        w = res["world"]
        self.assertEqual(w["format"], "world-v2")
        self.assertIn("san_vuon", w["locations"])
        self.assertIn("ngoc_minh", w["characters"])
        self.assertIn("custom_lan", w["characters"])
        self.assertTrue(w["characters"]["ngoc_minh"]["meta"]["fictional"])
        self.assertEqual(w["characters"]["ngoc_minh"]["meta"]["age"], 24)
        # Mechanical quick-fix stripped trailing "..." from tic automatically
        self.assertEqual(w["characters"]["ngoc_minh"]["voice"]["modes"]["in_person"]["tics"], ["À ha"])
        self.assertTrue(res["report"]["ok"], res["report"]["errors"])
        self.assertFalse(res["repaired"])
        self.assertIn("max_tokens outside configured context", res.get("repair_error", ""))

    def test_creator_assist_routes_and_spend_route_tag(self):
        owner = self._client(OWNER_KEY)
        pack, _ = golden.load_golden()
        spend.enable(self.db_path)
        self.addCleanup(spend.disable)

        def _fake_extract(api_key, model, sys_p, user_p, **kw):
            spend.record({"prompt_tokens": 100, "completion_tokens": 200, "cost": 0.001}, model="m-logic", provider="openrouter", kind="extract")
            return copy.deepcopy(pack), 0.001

        with patch.object(creator_assist.decisions, "extract_json", side_effect=_fake_extract):
            # Sync POST /v4/creator/assist tags spend route
            r1 = owner.post("/v4/creator/assist", json={"action": "draft_world", "brief": "ĐH Bến Nghé", "char_count": 2})
            self.assertEqual(r1.status_code, 200, r1.text)
            self.assertIn("world", r1.json())

            # Streaming SSE POST /v4/creator/assist-stream emits phase + done
            r2 = owner.post("/v4/creator/assist-stream", json={"action": "draft_world", "brief": "ĐH Bến Nghé", "char_count": 2})
            self.assertEqual(r2.status_code, 200)
            self.assertIn('"type": "phase"', r2.text)
            self.assertIn('"type": "done"', r2.text)

        # Error case over stream returns an error SSE frame rather than crashing
        with patch.object(creator_assist.decisions, "extract_json", side_effect=RuntimeError("Model overloaded")):
            r_err = owner.post("/v4/creator/assist-stream", json={"action": "draft_world", "brief": "ĐH Bến Nghé"})
            self.assertEqual(r_err.status_code, 200)
            self.assertIn('"type": "error"', r_err.text)
            self.assertIn("Model overloaded", r_err.text)

        with vault_ctx.use({"id": self.owner_id, "owner": True, "keys": {}}):
            rep = db.spend_summary(since=0, vault_id=self.owner_id, owner=True)
            routes = {r["name"] for r in rep["by_route"]}
            self.assertIn("/v4/creator/assist", routes)
            self.assertIn("/v4/creator/assist-stream", routes)

    def test_lore4_save_book_endpoint(self):
        owner = self._client(OWNER_KEY)
        book = {
            "format": "rplab-lore-1",
            "name": "Sổ tay Studio",
            "description": "Tạo từ giao diện",
            "entries": [
                {
                    "id": "luat_1",
                    "title": "Nội quy",
                    "kind": "rule",
                    "content": "Đóng cửa lúc 22h.",
                    "activate": {"on": "always"},
                    "known_by": ["all"],
                }
            ],
        }
        r = owner.post("/v4/lore4/save-book", json={"book": book})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["ok"])
        self.assertEqual(len(r.json()["books"]), 1)


if __name__ == "__main__":
    unittest.main()
