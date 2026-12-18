"""Phase 4 tests: Dynamic NPC world adaptation, live hot-swap, and DB CAS mutation."""

from __future__ import annotations

import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from rplab.domains import living_world, presence
from rplab.epistemic import causality
from rplab.pipeline import compiler, director, npc_adapt, offscreen, stage1_logic
from rplab.storage import db, vault
from tests.v3.test_continuity_and_k25 import make_k25_pack
from web import v4_app

ANH = "duong_ngoc_anh"


def _sample_card(cid="minh_tam", name="Trần Minh Tâm"):
    return {
        "format": "char-v2",
        "id": cid,
        "meta": {"name": name, "aliases": ["Tâm"], "age": 21, "gender": "nữ", "fictional": True},
        "core": {
            "one_liner": "Cô gái hoạt ngôn, hay tò mò chuyện xung quanh.",
            "personality": ["Hoạt ngôn", "Thẳng tính", "Nhiệt tình"],
            "values": "Muốn kết bạn và tìm hiểu nơi mới chuyển tới.",
            "boundaries": [],
        },
        "voice": {
            "dialect": "Nam Bộ",
            "tone": "Tự nhiên, hay trêu nhẹ.",
            "modes": {
                "in_person": {"style": "Nói thẳng.", "tics": [], "samples": ['"Chào nha, mới tới mà đông vui ghê!"']},
                "texting": {"style": "Nhắn gọn.", "samples": ["alo tới rồi nè"]},
            },
        },
        "appearance": {"summary": "Tóc buộc cao, áo khoác jean.", "outfits": {"default": "Áo khoác jean"}},
        "modules": [],
    }


def _law_pack():
    pack = copy.deepcopy(make_k25_pack())
    pack["locations"]["phong_cam"] = {
        "name": "Phòng cấm", "parent": "phong_302", "desc": "Kho lưu trữ khóa.", "tags": ["indoor"], "travel_min": 1, "lore_ids": [],
    }
    pack["rules"]["world_rules"] = ["Sinh viên không được vào Phòng cấm."]
    pack["rules"]["world_laws"] = {
        "roles": {
            "warden": {"label": "Quản lý", "authority": 5, "enforces": ["location_access"]},
            "guest": {"label": "Khách mới", "authority": 1, "enforces": []},
        },
        "access_rules": [{
            "id": "ban_secret_room",
            "kind": "location_access",
            "label": "Phòng cấm khóa với khách",
            "locations": ["phong_cam"],
            "allow_roles": ["warden"],
            "deny_roles": [],
            "hours": None,
            "enforcement": "block",
            "enforcers": ["warden"],
        }],
    }
    pack["cast"][0]["social_role"] = "warden"
    return pack


class TestNpcAdaptAndHotSwap(unittest.TestCase):
    def test_same_card_adapts_differently_to_two_worlds(self):
        card = _sample_card()
        plain_pack = make_k25_pack()
        plain_state = presence.ensure_v3_state(plain_pack, {})
        ad_plain = npc_adapt.deterministic_adapt(plain_pack, plain_state, card)

        law_pack = _law_pack()
        law_state = presence.ensure_v3_state(law_pack, {})
        ad_law = npc_adapt.deterministic_adapt(law_pack, law_state, card, preferred_location="phong_cam")

        self.assertEqual(ad_plain["social_role"], "")
        self.assertEqual(ad_law["social_role"], "guest")
        # Blocked preferred_location ('phong_cam') is rejected for guest!
        self.assertNotEqual(ad_law["start_location"], "phong_cam")
        self.assertIn("Khách mới", ad_law["role_in_world"])
        self.assertIn("Sinh viên không được vào Phòng cấm", ad_law["adaptation_note"])

        # LLM output with invalid location/role is strictly sanitized
        ad_llm, cost = npc_adapt.adapt_npc_to_world(
            law_pack, law_state, card,
            extract_fn=lambda s, u: ({
                "social_role": "alien_god",
                "start_location": "phong_cam",  # blocked for guest!
                "role_in_world": "Thực tập sinh mới chuyển tới",
                "goal": "Làm quen với mọi người ở căn tin",
                "adaptation_note": "Giữ tính hoạt ngôn nhưng kiềm chế trước quản lý.",
                "entry_event": "Minh Tâm xách túi bước vào căn tin.",
                "edges": {"to_cast": {"user": {"tag": "người mới gặp", "level": 55, "default": {"self": "tui", "call": "bạn"}}}},
            }, 0.001),
        )
        self.assertEqual(cost, 0.001)
        self.assertEqual(ad_llm["social_role"], "guest")
        self.assertNotEqual(ad_llm["start_location"], "phong_cam")
        self.assertEqual(ad_llm["role_in_world"], "Thực tập sinh mới chuyển tới")

    def test_add_depart_and_purge_lifecycle(self):
        pack = _law_pack()
        state = presence.ensure_v3_state(pack, {})
        card = _sample_card()
        adapt, _ = npc_adapt.adapt_npc_to_world(pack, state, card)

        # Add live
        p1, s1, info1 = npc_adapt.apply_add_npc(pack, state, card, adapt, turn_id=3)
        cid = info1["added"]
        self.assertIn(cid, p1["characters"])
        self.assertIn(cid, s1["entities"])
        self.assertEqual(s1["entities"][cid]["social_roles"], ["guest"])
        self.assertEqual(causality.check_state(p1, s1), [])

        # Compiler includes adaptation_note in profile
        msgs = compiler.compile_context_4zones(
            p1, s1, [{"turn_id": 1, "speaker": "user", "content": "Chào Tâm"}],
            {"speaker": cid, "turn_type_label": "Đối thoại"},
        )
        self.assertIn("Thích nghi theo thế giới này", msgs[2]["content"])

        # Depart (preserves history/card, removes from active cast)
        p2, s2, info2 = npc_adapt.apply_remove_npc(p1, s1, cid, mode="depart", reason="chuyển đi")
        self.assertEqual(info2["mode"], "depart")
        self.assertEqual(s2["entities"][cid]["status"], "departed")
        self.assertIsNone(s2["entities"][cid]["location_id"])
        self.assertNotIn(cid, presence.co_located_npcs(p2, s2))
        self.assertNotIn(cid, offscreen.absent(p2, s2))
        self.assertEqual(causality.check_state(p2, s2), [])
        s1_payload = stage1_logic.build_stage1_payload(
            p2, s2, [], "Chào", candidate_states=[], candidate_durations=[], continuity_questions={},
        )
        self.assertFalse(any(n["id"] == cid for n in s1_payload["present_npcs"] + s1_payload["absent_npcs"]))
        self.assertNotIn(cid, director.payload_extras(p2, s2)["cast_state"])
        # Scheduled task for departed NPC is skipped cleanly
        living_world.enqueue_npc_move(p2, s2, cid, "can_tin")
        self.assertEqual(living_world.tick(p2, s2), [])

        # Purge removes completely
        p3, s3, _ = npc_adapt.apply_remove_npc(p1, s1, cid, mode="purge")
        self.assertNotIn(cid, p3["characters"])
        self.assertNotIn(cid, s3["entities"])
        self.assertEqual(causality.check_state(p3, s3), [])


class TestNpcHotSwapEndpoints(unittest.TestCase):
    def test_v4_session_npc_endpoints_and_cas(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "test.db")
            with (
                patch.object(db, "DB_PATH", path),
                patch.dict(v4_app._SESSIONS, {}, clear=True),
                patch.dict(v4_app._FAILS, {}, clear=True),
            ):
                db.init_db(path)
                _, key = vault.create_vault("Owner", "secret_key_123456789", owner=True)
                v_obj = vault.find_vault("secret_key_123456789")
                with vault.use({"id": v_obj["id"], "name": v_obj["name"], "owner": True, "keys": {}}):
                    pack = _law_pack()
                    state = presence.ensure_v3_state(pack, {})
                    state["simulation_revision"] = 0
                    db.upsert_session("s_hot", "group", "Test", pack, state, [])

                client = TestClient(v4_app.app)
                r = client.post("/v4/vault/unlock", json={"key": key})
                self.assertEqual(r.status_code, 200)

                card = _sample_card()
                r_ad = client.post("/v4/session/npc/adapt", json={
                    "session_id": "s_hot", "char_card": card, "use_llm": False,
                })
                self.assertEqual(r_ad.status_code, 200, r_ad.text)
                ad = r_ad.json()["adaptation"]

                # Wrong revision -> 409
                r_bad = client.post("/v4/session/npc/add", json={
                    "session_id": "s_hot", "simulation_revision": 99, "char_card": card, "adaptation": ad,
                })
                self.assertEqual(r_bad.status_code, 409)

                # Correct revision -> 200, revision bumped to 1
                r_add = client.post("/v4/session/npc/add", json={
                    "session_id": "s_hot", "simulation_revision": 0, "char_card": card, "adaptation": ad,
                })
                self.assertEqual(r_add.status_code, 200, r_add.text)
                body_add = r_add.json()
                self.assertEqual(body_add["state"]["simulation_revision"], 1)
                cid = body_add["info"]["added"]

                # Remove (depart) -> 200, revision bumped to 2
                r_rem = client.post("/v4/session/npc/remove", json={
                    "session_id": "s_hot", "simulation_revision": 1, "char_id": cid, "mode": "depart",
                })
                self.assertEqual(r_rem.status_code, 200, r_rem.text)
                self.assertEqual(r_rem.json()["state"]["simulation_revision"], 2)
                self.assertEqual(r_rem.json()["state"]["entities"][cid]["status"], "departed")


if __name__ == "__main__":
    unittest.main()
