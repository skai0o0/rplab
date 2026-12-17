"""Lorebook V4 (rplab-lore-1): kiem tra file, do kich hoat khong de quy, vi tri trong prompt, luu theo vault."""

from __future__ import annotations

import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from rplab import schemas as rpformat
from rplab.domains import presence
from rplab.epistemic import lorebook as lb
from rplab.pipeline import golden, group, orchestrator
from rplab.world.state import new_state


def book(*entries, name="Sổ thử"):
    return {"format": lb.FORMAT, "name": name, "entries": list(entries)}


def entry(eid, keys=None, **kw):
    e = {"id": eid, "title": eid.upper(), "content": f"Nội dung {eid}.", "activate": {"on": "mention", "keys": keys or [eid]}}
    e.update(kw)
    return e


def parsed(*entries):
    b, errors, _ = lb.parse_book(book(*entries))
    assert not errors, errors
    return b


def say(*texts):
    return [{"speaker": "user", "content": t} for t in texts]


def ids(picked):
    return [e["id"] for e in picked]


class ParseTests(unittest.TestCase):
    def test_minimal_entry_gets_defaults(self):
        b = parsed({"title": "Phòng 302", "content": "Phòng góc.", "activate": {"keys": ["phòng 302"]}})
        e = b["entries"][0]
        self.assertEqual((e["id"], e["kind"], e["on"], e["known_by"], e["priority"], e["sticky"]),
                         ("phong_302", "fact", "mention", ["all"], 50, 0))
        self.assertTrue(b["id"].startswith("lb_"))

    def test_sillytavern_world_info_is_refused(self):
        b, errors, _ = lb.parse_book({"entries": {"0": {"key": ["a"], "content": "x"}}})
        self.assertIsNone(b)
        self.assertIn("SillyTavern", errors[0])

    def test_errors_name_the_field(self):
        b, errors, _ = lb.parse_book(book(
            {"id": "a", "title": "A", "content": "x", "activate": {"on": "mention"}},
            {"id": "a", "title": "B", "content": "", "kind": "magic", "about": ["npc:x"],
             "activate": {"on": "scene", "require": {"channel": "radio", "vibe": ["vui"]}}, "known_by": []},
        ))
        self.assertIsNone(b)
        text = "\n".join(errors)
        for needle in ("cần ít nhất 1 từ khóa", "trùng", "content: bắt buộc", "kind", "char:<id>", "channel", "vui", "known_by"):
            self.assertIn(needle, text)

    def test_bad_regex_and_unknown_links(self):
        _, errors, _ = lb.parse_book(book(entry("a", keys=["/[abc/i"])))
        self.assertTrue(any("regex" in e for e in errors))
        b, errors, warnings = lb.parse_book(book(entry("a", links=["b", "zzz"]), entry("b")))
        self.assertEqual(errors, [])
        self.assertEqual(b["entries"][0]["links"], ["b"])
        self.assertTrue(any("zzz" in w for w in warnings))

    def test_export_round_trip(self):
        src = book(entry("a", about=["char:vy", "loc:nha_a"], known_by=["vy"], priority=80, sticky=2, links=["b"],
                         activate={"on": "scene", "require": {"channel": "texting", "vibe": ["sensual"]}}),
                   entry("b"))
        b = parsed(*src["entries"])
        again, errors, _ = lb.parse_book(lb.export_book(b))
        self.assertEqual(errors, [])
        self.assertEqual(again["entries"], b["entries"])


class ActivateTests(unittest.TestCase):
    def test_keys_match_whole_words_in_recent_messages_only(self):
        b = parsed(entry("han", keys=["Hân"]), entry("cu", keys=["cũ"]))
        picked, _, _ = lb.activate([b], say("nhắc chuyện cũ", "nhân vật Hân đứng đó", "rồi sao"))
        self.assertEqual(ids(picked), ["han"])  # "cũ" da ra khoi cua so 2 tin; "Hân" khong khop vao "nhân"

    def test_sticky_keeps_an_entry_for_a_few_more_messages(self):
        b = parsed(entry("a", keys=["cửa kính"], sticky=2))
        hist = say("cô ấy đi về phía cửa kính", "tôi nhìn theo", "im lặng", "rồi sao")
        self.assertEqual(ids(lb.activate([b], hist[:3])[0]), ["a"])
        self.assertEqual(ids(lb.activate([b], hist)[0]), ["a"])
        self.assertEqual(ids(lb.activate([b], hist + say("x"))[0]), [])

    def test_lore_text_never_triggers_other_entries(self):
        # SillyTavern se bat "b" vi noi dung "a" nhac toi "beta"; V4 khong quet noi dung lore
        b = parsed(entry("a", keys=["alpha"], content="Nhắc tới beta."), entry("b", keys=["beta"]))
        self.assertEqual(ids(lb.activate([b], say("alpha"))[0]), ["a"])

    def test_links_go_exactly_one_step(self):
        b = parsed(entry("a", keys=["alpha"], links=["b"]), entry("b", keys=["zz"], links=["c"]), entry("c", keys=["zz"]))
        picked, log, _ = lb.activate([b], say("alpha"))
        self.assertEqual(ids(picked), ["a", "b"])
        self.assertIn("đi kèm", next(r["status"] for r in log if r["entry"] == "B"))

    def test_gates_presence_place_channel_vibe(self):
        b = parsed(
            entry("vy", about=["char:vy"], activate={"on": "scene"}),
            entry("nha", about=["loc:dh_ben_nghe"], activate={"on": "scene"}),
            entry("tin", activate={"on": "scene", "require": {"channel": "texting"}}),
            entry("nong", activate={"on": "scene", "require": {"vibe": ["intimate"]}}),
        )
        picked, _, _ = lb.activate([b], say("x"), present={"vy"}, locations=["san_truong", "dh_ben_nghe"])
        self.assertEqual(ids(picked), ["vy", "nha"])
        picked, _, _ = lb.activate([b], say("x"), channel="texting", vibe="intimate")
        self.assertEqual(ids(picked), ["tin", "nong"])

    def test_secrets_reach_only_people_who_know(self):
        b = parsed(entry("bi_mat", keys=["thư"], known_by=["han"]))
        self.assertEqual(ids(lb.activate([b], say("lá thư"), viewers=["han"])[0]), ["bi_mat"])
        self.assertEqual(ids(lb.activate([b], say("lá thư"), viewers=["vy"])[0]), [])
        self.assertEqual(ids(lb.activate([b], say("lá thư"), viewers=["han", "vy"])[0]), [])

    def test_budget_and_entry_cap_keep_priority_order(self):
        long = "x" * 600  # ~200 token
        b = parsed(*[entry(f"m{i}", keys=["k"], content=long, priority=i * 10) for i in range(6)])
        picked, log, used = lb.activate([b], say("k"), budget=450)
        self.assertEqual(ids(picked), ["m4", "m5"])  # uu tien cao nhat, giu thu tu trong file
        self.assertLessEqual(used, 450)
        self.assertTrue(any("ngân sách" in r["status"] for r in log))
        picked, _, _ = lb.activate([b], say("k"), max_entries=3)
        self.assertEqual(len(picked), 3)

    def test_disabled_book_or_entry_is_skipped(self):
        b = parsed(entry("a"), entry("b", enabled=False))
        self.assertEqual(ids(lb.activate([b], say("a b"))[0]), ["a"])
        self.assertEqual(lb.activate([{**b, "enabled": False}], say("a b"))[0], [])


class PromptPlacementTests(unittest.TestCase):
    def setUp(self):
        self.pack, _ = golden.load_golden()
        self.state = presence.ensure_v3_state(self.pack, new_state(self.pack))
        self.book = parsed(
            entry("luat", content="Trường cấm hút thuốc.", activate={"on": "always"}),
            entry("phong", keys=["phòng 302"], content="Phòng 302 ở góc tầng 3."),
        )

    def compile(self, text):
        dec = {"speaker": "vy"}
        hist = [{**m, "witnesses": ["user", "vy"]} for m in say(text)]
        msgs, log, _ = orchestrator.compile_turn(self.pack, copy.deepcopy(self.state), hist, dec, [self.book], {})
        return msgs, log

    def test_always_entries_sit_in_the_static_zone_and_scene_entries_in_zone_4(self):
        msgs, log = self.compile("phòng 302 ở đâu?")
        self.assertIn("Trường cấm hút thuốc", msgs[0]["content"])
        self.assertIn("Phòng 302 ở góc tầng 3", msgs[2]["content"])
        self.assertNotIn("Phòng 302", msgs[0]["content"])
        self.assertEqual({r["entry"] for r in log}, {"LUAT", "PHONG"})

    def test_zone_1_does_not_change_when_scene_lore_changes(self):
        a, _ = self.compile("phòng 302 ở đâu?")
        b, _ = self.compile("hôm nay trời đẹp")
        self.assertEqual(a[0]["content"], b[0]["content"])
        self.assertNotIn("Phòng 302", b[2]["content"])


class StorageTests(unittest.TestCase):
    def setUp(self):
        from rplab.storage import db, vault, vault_ctx
        from web import server
        self.db, self.vault_ctx, self.server = db, vault_ctx, server
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        p = patch.object(db, "DB_PATH", str(Path(tmp.name) / "t.db"))
        p.start()
        self.addCleanup(p.stop)
        db.init_db(db.DB_PATH)

    def test_import_replaces_by_name_and_keeps_vaults_apart(self):
        s, vc = self.server, self.vault_ctx
        with vc.use({"id": "v1", "owner": False}):
            r = s.lore4_import(book(entry("a")))
            self.assertTrue(r["ok"])
            s.lore4_update({"id": r["book"]["id"], "enabled": False})
            r2 = s.lore4_import(book(entry("a"), entry("b")))
            self.assertTrue(r2["replaced"])
            self.assertEqual(len(r2["books"]), 1)
            self.assertFalse(r2["books"][0]["enabled"])
            self.assertEqual(s.turn_lorebooks(), [])
            s.lore4_update({"id": r["book"]["id"], "enabled": True})
            self.assertEqual(len(s.turn_lorebooks()), 1)
        with vc.use({"id": "v2", "owner": False}):
            self.assertEqual(s.lore4_list()["books"], [])
        with vc.use({"id": "v1", "owner": False}):
            self.assertFalse(s.lore4_import({"entries": {}})["ok"])
            s.lore4_update({"id": r["book"]["id"], "delete": True})
            self.assertEqual(s.lore4_list()["books"], [])

    def test_routes_through_the_v4_app(self):
        from fastapi.testclient import TestClient
        from rplab.storage import vault
        from web import v4_app
        for p in (patch.dict(v4_app._SESSIONS, {}, clear=True), patch.dict(v4_app._FAILS, {}, clear=True)):
            p.start()
            self.addCleanup(p.stop)
        vault.create_vault("Chủ", "owner-key-1234567890", owner=True)
        c = TestClient(v4_app.app)
        self.assertEqual(c.get("/api/db/lore4").status_code, 401)
        c.post("/v4/vault/unlock", json={"key": "owner-key-1234567890"})
        r = c.post("/api/db/lore4/import", json={"book": book(entry("a"))})
        self.assertEqual(r.status_code, 200, r.text)
        bid = r.json()["book"]["id"]
        bad = c.post("/api/db/lore4/import", json={"book": {"entries": {}}})
        self.assertEqual(bad.status_code, 400)
        self.assertTrue(bad.json()["errors"])
        self.assertEqual(c.get(f"/api/db/lore4/export?id={bid}").json()["format"], lb.FORMAT)
        self.assertEqual(c.post("/api/db/lore4/update", json={"id": bid, "enabled": False}).json()["books"][0]["enabled"], False)
        self.assertEqual(c.get("/api/db/lore4").json()["books"][0]["id"], bid)


if __name__ == "__main__":
    unittest.main()

