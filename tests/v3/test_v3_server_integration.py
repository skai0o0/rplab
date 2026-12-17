import copy
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.v3.test_continuity_and_k25 import make_k25_pack
from rplab.epistemic import memory
from web import server

db = server.db


class V3ServerIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        # Commit-time embeds run in the background: let them finish before the database goes.
        self.addCleanup(server.v3_pipeline.join_background)
        self.db_path = str(Path(self.temp.name) / "v3_test.db")
        for p in (
            patch.object(db, "DB_PATH", self.db_path),
            patch.object(server.prompts, "TRACES_DIR", self.temp.name),
            patch.dict(server.prompts._TRACE_MEM, {}, clear=True),
            patch.dict(server.prompts._LAST_PREFIX, {}, clear=True),
        ):
            p.start()
            self.addCleanup(p.stop)
        db.init_db(self.db_path)

    def _post(self, path, payload):
        h = object.__new__(server.Handler)
        h.path = path
        h._body = lambda: json.dumps(payload, ensure_ascii=False).encode("utf-8")
        out = {}
        h._json = lambda body, code=200: out.update(body=body, code=code)
        h.do_POST()
        return out

    def _get(self, path):
        h = object.__new__(server.Handler)
        h.path = path
        out = {}
        h._json = lambda body, code=200: out.update(body=body, code=code)
        h.send_response = lambda code: out.update(code=code)
        h.send_header = lambda *_: None
        h.end_headers = lambda: None
        h.wfile = io.BytesIO()
        h.do_GET()
        if "body" not in out:
            out["raw"] = h.wfile.getvalue().decode("utf-8", errors="replace")
        return out

    def test_end_to_end_turn_idempotency_memory_scope_director_edit_delete(self):
        pack = make_k25_pack()
        created = self._post("/api/group/simulation/create", {"pack": pack})
        self.assertEqual(created["code"], 200)
        sid = created["body"]["session_id"]
        self.assertEqual(created["body"]["state"]["state_version"], 1)
        self.assertNotIn("simulation_enabled", created["body"]["state"])
        self.assertNotIn("co_mat", created["body"]["state"])

        # 1. A whispered turn, as the app sends it, with a canned Writer stream.
        def fake_writer(msgs, opts):
            yield {"type": "content", "text": '*Bình đỏ mặt nói nhỏ.* "Thảo là bạn gái mình ở trường khác."'}
            yield {"type": "usage", "prompt_tokens": 100, "completion_tokens": 20, "cost": 0.001}

        sess = db.get_session(sid)
        turn_req = {
            "session_id": sid, "request_id": "req-1", "pack": sess["pack"], "state": copy.deepcopy(sess["state"]),
            "history": [], "user_msg": '*thì thầm vào tai Bình* "Ông thích Ngân hả?"', "options": {},
        }
        events = []
        with patch.object(server, "env", return_value=""), patch.object(server, "stream_fn_for", return_value=fake_writer):
            object.__new__(server.Handler)._group_turn(copy.deepcopy(turn_req), emit_callback=events.append)
        commit = next(ev for ev in events if ev.get("type") == "commit")
        self.assertEqual(commit["state"]["simulation_revision"], 1)
        self.assertEqual(len(db.get_session(sid)["history"]), 2)

        # Retry with the same request_id and old revision 0: the saved commit comes back, the Writer never runs.
        with patch.object(server, "stream_fn_for", side_effect=AssertionError("Writer must not re-run on idempotent retry")):
            retry = []
            object.__new__(server.Handler)._group_turn({**turn_req, "user_msg": "duplicate"}, emit_callback=retry.append)
        self.assertTrue(any(ev.get("type") == "commit" and (ev.get("state") or {}).get("simulation_revision") == 1 for ev in retry))

        # 2. Memories are witness-scoped: Anh must NOT see Binh's whisper; Binh MUST see it.
        sess = db.get_session(sid)
        mem = lambda viewer: memory.inspect_character_memory(  # noqa: E731
            sess["pack"], sess["state"], sess["history"], viewer, "Thảo", session_id=sid, embedder=None)
        self.assertFalse(any("Thảo" in m["text"] for m in mem("duong_ngoc_anh")["memories"]))
        self.assertTrue(any("Thảo" in m["text"] for m in mem("nguyen_thanh_binh")["memories"]))

        # 3. Director commands: checkpoint, then a relationship edit.
        cp = self._post("/api/group/director", {"session_id": sid, "simulation_revision": 1, "command": "/checkpoint Trước God Mode"})
        self.assertEqual(cp["code"], 200, cp)
        rel = self._post("/api/group/director", {"session_id": sid, "simulation_revision": 1,
                                                 "command": "/rel @Ánh friction=55"})
        self.assertEqual(rel["code"], 200, rel)
        self.assertEqual(rel["body"]["state"]["relationships"]["edges"]["duong_ngoc_anh"]["user"]["friction"], 55)

        # 4. Edit & delete a message.
        rev_now = rel["body"]["state"]["simulation_revision"]
        edited = self._post("/api/group/simulation/edit", {
            "session_id": sid, "simulation_revision": rev_now, "index": 1, "content": '*Bình nói nhỏ.* "Thảo ở trường Bách Khoa."',
        })
        self.assertEqual(edited["code"], 200)
        deleted = self._post("/api/group/simulation/delete", {
            "session_id": sid, "simulation_revision": edited["body"]["state"]["simulation_revision"], "index": 1,
        })
        self.assertEqual(deleted["code"], 200)
        self.assertEqual(len(deleted["body"]["history"]), 1)

    def test_regenerate_middle_turn_atomic_after_snapshot_trim_and_replay(self):
        pack = make_k25_pack()
        start = self._post("/api/group/simulation/create", {"pack": pack})["body"]
        sid = start["session_id"]
        handler = object.__new__(server.Handler)

        def run(req_id, answer, **extra):
            session = db.get_session(sid)
            events = []

            def writer(*args):
                if not answer:
                    raise RuntimeError("Simulated provider failure")
                yield {"type": "content", "text": answer}
                yield {"type": "usage", "cost": 0}

            req = {
                "session_id": sid,
                "request_id": req_id,
                "pack": pack,
                "state": session["state"],
                "history": session["history"],
                "options": {"chain_max": 0},
                **extra,
            }
            with patch.object(server, "env", return_value=""), patch.object(server, "_log_turn_error"), \
                    patch.object(server, "stream_fn_for", return_value=writer), \
                    patch.object(handler, "_spawn_v3_consolidation"):
                handler._group_turn(req, emit_callback=events.append)
            return events

        for i in range(11):
            result = run(f"turn-{i}", f"Original {i}", user_msg=f"Ngân ơi, phần {i}?", channel_override="dm_text")
            self.assertTrue(any(e["type"] == "commit" for e in result))
        before = db.get_session(sid)
        self.assertNotIn("stateBefore", before["history"][1])
        self.assertEqual(len(before["history"]), 22)
        self.assertTrue(db.turn_snapshot(sid, before["history"][1]))
        stale = {
            "prefix_hash": db.history_fingerprint(before["history"], 2),
            "summarized_upto": 2,
            "scene_capsules": [{"summary": "DISCARDED_BRANCH"}],
        }
        failed = run("fail", "", regenerate_index=1)
        self.assertTrue(any(e["type"] == "error" for e in failed))
        self.assertEqual(before, db.get_session(sid))
        result = run("regen", "Replacement", regenerate_index=1)
        commit = next(e for e in result if e["type"] == "commit")
        self.assertEqual(commit["regenerated_index"], 1)
        after = db.get_session(sid)
        self.assertEqual([m["content"] for m in after["history"]], ["Ngân ơi, phần 0?", "Replacement"])
        self.assertEqual(after["history"][1]["delivery_state"], "remote_dm")
        self.assertIsNone(server.prompts.load_trace(sid, 22))
        self.assertIsNone(db.merge_v3_consolidation(sid, stale))
        self.assertEqual(db.get_session(sid)["state"].get("summarized_upto", 0), 0)
        replay = run("regen", "Invalid", regenerate_index=1, state=before["state"])
        self.assertEqual(next(e for e in replay if e["type"] == "commit")["turn"]["content"], "Replacement")
        self.assertEqual(after, db.get_session(sid))

        # A legacy session without snapshot IDs can still use the matching X-Ray replay.
        after["history"][1].pop("snapshot_id")
        after["history"][1].pop("stateBefore")
        db.upsert_session(sid, "group", "Legacy", pack, after["state"], after["history"])
        legacy = run("legacy", "From replay", regenerate_index=1)
        self.assertTrue(any(e["type"] == "commit" for e in legacy))
        self.assertEqual(db.get_session(sid)["history"][1]["content"], "From replay")

    def test_regenerate_stops_before_the_writer_when_the_speaker_no_longer_answers(self):
        """VPS 2026-12-17: the rerun's Logic failed, the fallback left the player outside, the forced
        speaker did not hear them and the turn went to a silent narrator; the save then refused it."""
        pack = make_k25_pack()
        sid = self._post("/api/group/simulation/create", {"pack": pack})["body"]["session_id"]
        handler = object.__new__(server.Handler)
        writer_calls = []

        def run(req_id, **extra):
            session = db.get_session(sid)
            events = []

            def writer(*args):
                writer_calls.append(req_id)
                yield {"type": "content", "text": "Ngân trả lời."}
                yield {"type": "usage", "cost": 0}

            req = {"session_id": sid, "request_id": req_id, "pack": pack, "state": session["state"],
                   "history": session["history"], "options": {"chain_max": 0}, **extra}
            with patch.object(server, "env", return_value=""), patch.object(server, "_log_turn_error"), \
                    patch.object(server, "stream_fn_for", return_value=writer), \
                    patch.object(handler, "_spawn_v3_consolidation"):
                handler._group_turn(req, emit_callback=events.append)
            return events

        first = run("turn-0", user_msg="Ngân ơi?", channel_override="dm_text")
        self.assertTrue(any(e["type"] == "commit" for e in first))
        before = db.get_session(sid)
        real_route = server.turn_pipeline.route_turn

        def unheard(*args, **kwargs):
            dec, state, cost = real_route(*args, **kwargs)
            return {**dec, "speaker": "nguoi_dan_truyen", "reaction_action": "silent"}, state, cost

        writer_calls.clear()
        with patch.object(server.turn_pipeline, "route_turn", side_effect=unheard):
            failed = run("regen", regenerate_index=1)
        error = next(e for e in failed if e["type"] == "error")
        self.assertIn("không còn là người đáp", error["text"])
        self.assertEqual(writer_calls, [])
        self.assertEqual(before, db.get_session(sid))

    def test_v3_turn_cost_accounting_includes_embeddings_and_null_writer_cost(self):
        pack = make_k25_pack()
        created = self._post("/api/group/simulation/create", {"pack": pack})
        sid = created["body"]["session_id"]
        sess = db.get_session(sid)

        from rplab.epistemic.embeddings import OpenRouterEmbedder

        def mock_post(url, headers, body, timeout):
            return {
                "data": [{"index": i, "embedding": [1.0, 0.0, 0.0]} for i, _ in enumerate(body["input"])],
                "usage": {"total_tokens": 10 * len(body["input"]), "cost": 0.0001},
            }

        embedder = OpenRouterEmbedder(api_key="test-key", db_path=self.db_path, post_fn=mock_post)

        captured_extract = []

        def fake_extract(key, model, sys_p, u_txt, max_tokens=900, **kwargs):
            captured_extract.append({"max_tokens": max_tokens, **kwargs})
            return {
                "continuity_action": "switch_state",
                "delivery_state": "private_whisper",
                "target_ids": ["nguyen_thanh_binh"],
                "events": [{"text": u_txt, "delivery_state": "private_whisper", "target_ids": ["nguyen_thanh_binh"]}],
            }, 0.0002

        def fake_direct(key, dmodel, s2_pack, s2_state, s2_hist, **kwargs):
            return {
                "turn_source": "user", "channel_type": "in_person",
                "speaker": "nguyen_thanh_binh", "speaker_name": "Bình",
                "speaker_conf": 0.9, "speaker_probs": {}, "cost": 0.0003,
            }

        def fake_writer_no_cost(msgs, opts):
            yield {"type": "content", "text": '*Bình gật đầu nhỏ.* "Ừ, mình hiểu rồi."'}
            # Google / Custom / BYOM writer returns cost=None
            yield {"type": "usage", "provider": "google", "prompt_tokens": 50, "completion_tokens": 12, "cost": None}

        with (
            patch.object(server, "env", return_value="test-or-key"),
            patch.object(server.v3_pipeline, "make_embedder", return_value=embedder),
            patch.object(server.turn_pipeline.group, "has_extract_auth", return_value=True),
            patch.object(server.turn_pipeline.group, "extract_json", side_effect=fake_extract),
            patch.object(server.turn_pipeline.group, "direct", side_effect=fake_direct),
            patch.object(server, "stream_fn_for", return_value=fake_writer_no_cost),
        ):
            h = object.__new__(server.Handler)
            h.wfile = io.BytesIO()
            h.send_response = h.send_header = h.end_headers = lambda *_: None
            h._group_turn({
                "session_id": sid,
                "request_id": "req-cost-1",
                "pack": pack,
                "state": copy.deepcopy(sess["state"]),
                "history": [],
                "user_msg": '*thì thầm với Bình* "Này ông ơi."',
                "options": {"provider": "google", "model": "gemini-4", "extract_model": "deepseek", "director_model": "gpt"},
            })

        sse = [json.loads(line[6:]) for line in h.wfile.getvalue().decode().splitlines() if line.startswith("data: ")]
        usage_evs = [ev for ev in sse if ev.get("type") == "usage"]
        self.assertEqual(len(usage_evs), 1)
        self.assertTrue(captured_extract)
        self.assertEqual(captured_extract[0].get("reasoning"), "medium")
        self.assertGreaterEqual(captured_extract[0]["max_tokens"], 3200)
        u = usage_evs[0]
        cb = u["cost_breakdown"]
        # Embedder runs twice before commit (counted in the turn); the commit-time embed runs in the
        # background after the reply (spend ledger only), so it never delays the next step.
        self.assertAlmostEqual(cb["logic"], 0.0002, places=7)
        self.assertAlmostEqual(cb["decision"], 0.0003, places=7)
        self.assertGreater(cb["embed"], 0.0001)
        self.assertIsNone(cb["writer"])
        expected_total = round(0.0002 + 0.0003 + cb["embed"], 7)
        self.assertAlmostEqual(u["extra_cost"], expected_total, places=7)
        self.assertAlmostEqual(u["cost"], expected_total, places=7)

    def test_v3_server_sse_handoff_dyad_and_private_directive(self):
        pack = make_k25_pack()
        init_state = ensure_v3_state_helper(pack)
        created = self._post("/api/group/simulation/create", {"pack": pack, "state": init_state})
        sid = created["body"]["session_id"]

        def run_sse(user_msg, reply_text, req_id):
            sess = db.get_session(sid)

            def writer(msgs, opts):
                yield {"type": "content", "text": reply_text}
                yield {"type": "usage", "provider": "openrouter", "prompt_tokens": 20, "completion_tokens": 10, "cost": 0.0001}

            with (
                patch.object(server, "env", return_value=""),
                patch.object(server, "stream_fn_for", return_value=writer),
            ):
                h = object.__new__(server.Handler)
                h.wfile = io.BytesIO()
                h.send_response = h.send_header = h.end_headers = lambda *_: None
                h._group_turn({
                    "session_id": sid,
                    "request_id": req_id,
                    "pack": pack,
                    "state": copy.deepcopy(sess["state"]),
                    "history": copy.deepcopy(sess["history"]),
                    "user_msg": user_msg,
                    "options": {"provider": "openrouter", "model": "gemma", "chain_max": 2, "use_logic_llm": False, "rag_embedding_enabled": False},
                })
            sse = [json.loads(line[6:]) for line in h.wfile.getvalue().decode().splitlines() if line.startswith("data: ")]
            commits = [ev for ev in sse if ev.get("type") == "commit"]
            self.assertEqual(len(commits), 1)
            return commits[0]

        # 1. Observed dyad -> hands off to second co-actor
        c1 = run_sse("Tôi nhìn sang Hiển đang đưa nước cho Ngân.", '*Hiển đưa nước.* "Nè Ngân."', "req-dyad-1")
        self.assertIn(c1["turn"]["speaker"], ("nguyen_minh_hien", "kim_ngan"))
        expected_second = "kim_ngan" if c1["turn"]["speaker"] == "nguyen_minh_hien" else "nguyen_minh_hien"
        self.assertEqual(c1["info"]["next_speaker"], expected_second)

        # 2. Private DM refusal -> stops cleanly (no next_speaker)
        c2 = run_sse(
            '*Tôi nhắn Ngân làm trò để cho Hiển coi:* "Ngân ơi làm mặt hề coi!"',
            '*Ngân bấm điện thoại nhắn lại.* "Thôi ngại lắm."',
            "req-dm-refuse",
        )
        self.assertEqual(c2["turn"]["speaker"], "kim_ngan")
        self.assertIsNone(c2["info"]["next_speaker"])

        # 3. Private DM obeyed with public act -> hands off to Hien!
        c3 = run_sse(
            '*Tôi nhắn Ngân làm trò để cho Hiển coi:* "Thôi làm mặt hề cho Hiển coi đi!"',
            '*Ngân đứng dậy vẫy tay làm mặt hề về phía Hiển.* "Ê Hiển!"',
            "req-dm-act",
        )
        self.assertEqual(c3["turn"]["speaker"], "kim_ngan")
        self.assertEqual(c3["turn"]["delivery_state"], "public_room")
        self.assertEqual(c3["info"]["next_speaker"], "nguyen_minh_hien")

        # 4. Collective address ('mọi người' + named callout 'Ngân') -> calls Ngan first, flags collective_all, queues all remaining!
        c4 = run_sse(
            '"vậy tạm biệt mọi người nhé! chào Ngân nha!"',
            '*Ngân gật đầu.* "Chào ông nhé!"',
            "req-collective-1",
        )
        self.assertEqual(c4["turn"]["speaker"], "kim_ngan")
        self.assertTrue(c4["info"]["collective_all"])
        self.assertIsNotNone(c4["info"]["next_speaker"])
        self.assertEqual(len(c4["info"]["pending_responders"]), 2)


def ensure_v3_state_helper(pack):
    from rplab.domains.presence import ensure_v3_state

    st = ensure_v3_state(pack, {})
    st["entities"]["nguyen_minh_hien"]["location_id"] = "phong_302"
    st["entities"]["nguyen_minh_hien"]["presence_mode"] = "present"
    return st


if __name__ == "__main__":
    unittest.main()
