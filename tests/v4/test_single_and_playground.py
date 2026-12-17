"""Tests for Single-Character Chat (Sim-lite & Direct) and Pure LLM Test Playground."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from rplab.providers import spend
from rplab.storage import db, vault, vault_ctx
from web import server as legacy, v4_app

OWNER_KEY = "owner-single-pg-key-1234"
ROOT_DIR = Path(__file__).resolve().parents[2]


def _sample_char() -> dict:
    p = ROOT_DIR / ".agents" / "skills" / "rplab-v4-creator" / "assets" / "char.template.json"
    ch = json.loads(p.read_text(encoding="utf-8-sig"))
    ch["greetings"] = [
        "*Lan ngẩng lên từ bàn vẽ.* \"Tới rồi hả ông?\"",
        "*Lan nhắn vội một dòng.* > tới chưa ông?",
    ]
    ch["scenario"] = "Xưởng thiết kế buổi chiều."
    return ch


def _parse_sse(raw: str) -> list[dict]:
    events = []
    for chunk in raw.split("\n\n"):
        line = chunk.strip()
        if line.startswith("data:"):
            events.append(json.loads(line[5:]))
    return events


class SingleAndPlaygroundTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db_path = str(Path(self.temp.name) / "sp.db")
        for p in (
            patch.object(db, "DB_PATH", self.db_path),
            patch.object(legacy.prompts, "TRACES_DIR", self.temp.name),
            patch.dict(v4_app._SESSIONS, {}, clear=True),
            patch.dict(v4_app._FAILS, {}, clear=True),
            patch.dict("os.environ", {"OPENROUTER_API_KEY": "test-or-key", "VENICE_API_KEY": "test-venice-key"}),
        ):
            p.start()
            self.addCleanup(p.stop)
        db.init_db(self.db_path)
        self.owner_id, _ = vault.create_vault("Owner", OWNER_KEY, owner=True)

    def _client(self) -> TestClient:
        c = TestClient(v4_app.app)
        r = c.post("/v4/vault/unlock", json={"key": OWNER_KEY})
        self.assertEqual(r.status_code, 200, r.text)
        return c

    def test_personas_and_single_direct_vs_sim_lite_and_promote(self):
        c = self._client()
        # Personas CRUD
        r = c.post("/v4/personas", json={"name": "Minh", "gender": "nam", "persona": "Sinh viên IT"})
        self.assertEqual(r.status_code, 200)
        pid = r.json()["persona"]["id"]
        self.assertTrue(any(p["name"] == "Minh" for p in c.get("/v4/personas").json()["personas"]))
        self.assertEqual(c.delete(f"/v4/personas/{pid}").status_code, 200)

        # Save char in library then create 1-1 session
        ch = _sample_char()
        lib_item = c.post("/v4/library", json={"kind": "char", "data": ch}).json()["item"]
        created = c.post("/v4/single/create", json={
            "card_id": lib_item["id"],
            "user_name": "Minh",
            "user_gender": "nam",
            "engine_mode": "direct",
            "pronouns": {"self": "tui", "call": "ông", "level": 72},
        }).json()
        sid = created["session_id"]
        self.assertEqual(created["session"]["mode"], "single")
        self.assertEqual(created["session"]["state"]["single_engine_mode"], "direct")

        # Swipe greeting at turn 0
        sw = c.post(f"/v4/single/{sid}/greeting", json={"greeting_idx": 1}).json()
        self.assertIn("tới chưa ông", sw["session"]["pack"]["opening"]["narration"])

        # Direct turn: Logic & Decision MUST NOT be called
        fake_writer = lambda msgs, o: iter([
            {"type": "content", "text": "*Lan khẽ cười.* \"Ừ, tui đang vẽ dở nè ông.\""},
            {"type": "usage", "provider": "openrouter", "prompt_tokens": 120, "completion_tokens": 18, "cost": 0.0004},
        ])
        with (
            patch("rplab.pipeline.v3_pipeline.make_embedder", side_effect=AssertionError("Direct mode must not initialize embedder")),
            patch("rplab.providers.decisions.extract_json", side_effect=AssertionError("Direct mode must not call Logic")),
            patch("rplab.pipeline.group.direct", side_effect=AssertionError("Direct mode must not call Decision")),
            patch("rplab.providers.llm.stream_openai", side_effect=fake_writer),
        ):
            r_turn = c.post(f"/v4/single/{sid}/turn", json={"request_id": "req_d1", "user_msg": "Đang làm gì đó?"})
        self.assertEqual(r_turn.status_code, 200)
        evs = _parse_sse(r_turn.text)
        self.assertTrue(any(e["type"] == "commit" for e in evs))

        # Greeting swipe blocked once history is non-empty
        self.assertEqual(c.post(f"/v4/single/{sid}/greeting", json={"greeting_idx": 0}).status_code, 400)

        # Switch to sim_lite + dm_text and run turn: Logic runs, Decision R2 bypassed
        cfg = c.post(f"/v4/single/{sid}/config", json={"engine_mode": "sim_lite", "channel_type": "dm_text"}).json()
        self.assertEqual(cfg["state"]["single_engine_mode"], "sim_lite")
        self.assertEqual(cfg["state"]["active_channel"]["channel_type"], "dm_text")

        logic_payload = {
            "continuity_action": "continue",
            "delivery_state": "remote_dm",
            "target_ids": ["tran_ngoc_lan"],
            "responder_trigger": "direct_address_single",
            "participant_roles": [{"id": "tran_ngoc_lan", "role": "direct_addressee", "priority": 1, "reason": ""}],
            "sub_zone": "main_area",
            "time_continuity": "sequential",
            "action_duration_group": "dialogue_turn",
            "duration_minutes": 3,
            "move_to": None,
            "moving_companions": [],
            "new_location": None,
            "location_updates": [],
            "events": [{"segments": ["s1"], "delivery_state": "remote_dm", "target_ids": ["tran_ngoc_lan"]}],
            "claims": [],
            "plans": [],
            "commitments": [{
                "op": "new",
                "owner": "tran_ngoc_lan",
                "for": "user",
                "task": "gửi file bản vẽ",
                "due_hours": None,
                "evidence_quote": "gửi file bản vẽ giúp mình",
            }],
            "next_questions": [],
        }
        from rplab.pipeline import v3_pipeline as _v3p
        orig_make_embedder = _v3p.make_embedder
        with (
            patch("rplab.pipeline.v3_pipeline.make_embedder", wraps=orig_make_embedder) as mock_mk_embed,
            patch("rplab.providers.decisions.extract_json", return_value=(logic_payload, 0.0002)) as mock_logic,
            patch("rplab.pipeline.group.direct", side_effect=AssertionError("Sim-lite must bypass Decision R2")),
            patch("rplab.providers.llm.stream_openai", side_effect=fake_writer),
        ):
            r_lite = c.post(f"/v4/single/{sid}/turn", json={"request_id": "req_s1", "user_msg": "Tối gửi file bản vẽ giúp mình nha."})
        self.assertEqual(r_lite.status_code, 200)
        self.assertEqual(mock_logic.call_count, 1)
        self.assertTrue(mock_mk_embed.called)
        self.assertEqual(mock_mk_embed.call_args.kwargs.get("db_path"), self.db_path)

        # Verify session in DB has commitments + mode single + timeline checkpoint/branch works
        sess = c.get(f"/api/db/session?id={sid}").json()["session"]
        self.assertEqual(len(sess["state"].get("commitments") or []), 1)
        rev = sess["state"]["simulation_revision"]
        cp = c.post(f"/v4/single/{sid}/timeline", json={"action": "checkpoint", "label": "Mốc 1", "simulation_revision": rev}).json()
        cp_id = cp["checkpoints"][0]["id"]
        br = c.post(f"/v4/single/{sid}/timeline", json={"action": "branch", "checkpoint_id": cp_id, "label": "Nhánh A", "simulation_revision": rev}).json()
        branch_sess = c.get(f"/api/db/session?id={br['branch_id']}").json()["session"]
        self.assertEqual(branch_sess["mode"], "single")

        # Promote 1-1 session to Library World
        prom = c.post(f"/v4/single/{sid}/promote").json()
        self.assertEqual(prom["item"]["kind"], "world")
        self.assertIn("tran_ngoc_lan", prom["item"]["data"]["characters"])

    def test_playground_isolated_state_and_streaming_telemetry(self):
        c = self._client()
        with vault_ctx.use({"id": self.owner_id, "owner": True, "keys": {}}):
            db.save_settings("group", {"provider": "openrouter", "model": "google/gemma-4-31b-it"})

        st = c.get("/v4/playground/state").json()["state"]
        self.assertTrue(len(st["presets"]) >= 2)
        st["config"]["model"] = "test-venice-model"
        self.assertEqual(c.put("/v4/playground/state", json={"state": st}).status_code, 200)

        # Group settings remain completely untouched
        with vault_ctx.use({"id": self.owner_id, "owner": True, "keys": {}}):
            self.assertEqual(db.get_settings("group")["model"], "google/gemma-4-31b-it")

        seen_bodies = []

        class _FakeResp:
            def __init__(self, lines):
                self._lines = list(lines)
            def read1(self, _n=65536):
                return self._lines.pop(0) if self._lines else b""

        def _fake_open_stream(url, body, headers):
            seen_bodies.append((url, body, headers))
            return _FakeResp([
                b'data: {"choices":[{"delta":{"reasoning":"nghi"},"finish_reason":null}]}\n\n',
                b'data: {"choices":[{"delta":{"content":"{\\"ok\\":true}"},"finish_reason":"stop"}],'
                b'"provider":"venice","usage":{"prompt_tokens":40,"prompt_tokens_details":{"cached_tokens":20},'
                b'"completion_tokens":10,"cost":0.0001}}\n\n',
                b'data: [DONE]\n\n',
            ])

        spend.enable(self.db_path)
        self.addCleanup(spend.disable)
        with patch("rplab.providers.llm.open_stream", side_effect=_fake_open_stream):
            res = c.post("/v4/playground/chat", json={
                "system_prompt": "Trả JSON.",
                "messages": [{"role": "user", "content": "Test"}],
                "config": {
                    "provider": "venice",
                    "model": "venice-uncensored",
                    "json_mode": True,
                    "venice_cache_key": "pg-cache-99",
                    "include_venice_system_prompt": False,
                    "reasoning": "off",
                    "max_tokens": 512,
                },
            })
        self.assertEqual(res.status_code, 200)
        evs = _parse_sse(res.text)
        req_ev = next(e for e in evs if e["type"] == "request")
        self.assertEqual(req_ev["body"]["response_format"], {"type": "json_object"})
        self.assertTrue(req_ev["body"]["prompt_cache_key"].startswith("rplab-"))
        usage_ev = next(e for e in evs if e["type"] == "usage")
        self.assertIn("ttft_ms", usage_ev)
        self.assertIn("total_ms", usage_ev)
        self.assertEqual(usage_ev["cached_tokens"], 20)

        with vault_ctx.use({"id": self.owner_id, "owner": True, "keys": {}}):
            rep = db.spend_summary(since=0, vault_id=self.owner_id, owner=True)
            self.assertTrue(any(r["name"] == "playground" for r in rep["by_purpose"]))


if __name__ == "__main__":
    unittest.main()
