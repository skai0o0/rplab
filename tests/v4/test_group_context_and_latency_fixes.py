"""Regression tests for group chat continuity, pronouns, speaker ordering, and latency fixes."""

from __future__ import annotations

import copy
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from rplab.domains import presence
from rplab.domains.pronoun_slip import find_pronoun_slip
from rplab.epistemic import appraisal, embeddings
from rplab.pipeline import director, orchestrator, v3_pipeline
from tests.v3.test_continuity_and_k25 import make_k25_pack
from web import server

db = server.db


def _beach_pack():
    """Minimal multi-NPC pack matching Kim Ngan & Thanh Binh pronoun pairs."""
    return {
        "format": "world-v2",
        "meta": {"id": "bai_xanh", "name": "Bãi Xanh"},
        "user": {"name": "Nem", "gender": "nam", "persona": "Sinh viên"},
        "rules": {"writing_style": "Tự nhiên", "world_rules": []},
        "cast": [
            {"char_id": "kim_ngan", "role_in_world": "Bạn nhóm"},
            {"char_id": "nguyen_thanh_binh", "role_in_world": "Bạn thân"},
        ],
        "characters": {
            "kim_ngan": {
                "id": "kim_ngan",
                "meta": {"name": "Kim Ngân", "aliases": ["Ngân"], "gender": "nu", "age": 20},
                "core": {"one_liner": "Điềm tĩnh", "personality": ["Chu đáo"], "boundaries": []},
                "voice": {"dialect": "Bắc", "tone": "nhẹ nhàng", "modes": {"in_person": {"style": "tự nhiên", "samples": []}}},
                "appearance": {"summary": "", "outfits": {"default": ""}},
            },
            "nguyen_thanh_binh": {
                "id": "nguyen_thanh_binh",
                "meta": {"name": "Nguyễn Thanh Bình", "aliases": ["Bình"], "gender": "nam", "age": 20},
                "core": {"one_liner": "Vui tính", "personality": ["Hài hước"], "boundaries": []},
                "voice": {"dialect": "Nam", "tone": "thoải mái", "modes": {"in_person": {"style": "tự nhiên", "samples": []}}},
                "appearance": {"summary": "", "outfits": {"default": ""}},
            },
        },
        "locations": {
            "phong_khach": {"name": "Phòng khách", "parent": None, "tags": ["indoor"], "travel_min": 0},
        },
        "opening": {"start_location": "phong_khach", "narration": ""},
        "relationships": {
            "edges": {
                "kim_ngan": {
                    "user": {"tag": "quý mến", "level": 92, "default": {"self": "tôi", "call": "cậu"}, "lock": "manual"},
                    "nguyen_thanh_binh": {"tag": "bạn nhóm", "level": 55, "default": {"self": "tôi", "call": "ông"}, "lock": "manual"},
                },
                "nguyen_thanh_binh": {
                    "user": {"tag": "bạn thân", "level": 75, "default": {"self": "tui", "call": "ông"}, "lock": "manual"},
                    "kim_ngan": {"tag": "bạn nhóm", "level": 55, "default": {"self": "tui", "call": "bà"}, "lock": "manual"},
                },
            },
        },
    }


def _beach_state(pack):
    st = presence.ensure_v3_state(pack, {})
    for cid in ("user", "kim_ngan", "nguyen_thanh_binh"):
        st["entities"][cid]["location_id"] = "phong_khach"
    return st


class ReactionTowardTests(unittest.TestCase):
    def test_collective_turn_with_scene_co_actors_targets_user_not_other_npc(self):
        pack = _beach_pack()
        state = _beach_state(pack)
        history = [{"turn_id": 1, "speaker": "user", "content": '“Đói thế nhở.” *Tôi bước xuống phòng khách.*'}]
        reaction = {
            "trigger_id": "collective_all_present",
            "participant_roles": [
                {"id": "kim_ngan", "role": "scene_co_actor", "priority": 1, "reason": "vừa tới nơi"},
                {"id": "nguyen_thanh_binh", "role": "scene_co_actor", "priority": 2, "reason": "vừa tới nơi"},
            ],
            "reason": "collective_all_present",
        }
        toward = v3_pipeline._resolve_reaction_toward(
            pack, state, history, "kim_ngan", reaction, "user", True,
        )
        self.assertEqual(toward, "user")

    def test_observed_dyad_interaction_still_targets_partner_npc(self):
        pack = _beach_pack()
        state = _beach_state(pack)
        history = [{"turn_id": 1, "speaker": "user", "content": "*Tôi đứng nhìn Ngân đang bàn với Bình.*"}]
        reaction = {
            "trigger_id": "observed_dyad_interaction",
            "participant_roles": [
                {"id": "kim_ngan", "role": "scene_co_actor", "priority": 1, "reason": "dyad"},
                {"id": "nguyen_thanh_binh", "role": "scene_co_actor", "priority": 2, "reason": "dyad"},
            ],
            "reason": "observed_dyad_interaction",
        }
        toward = v3_pipeline._resolve_reaction_toward(
            pack, state, history, "kim_ngan", reaction, "user", True,
        )
        self.assertEqual(toward, "nguyen_thanh_binh")


class PronounSplitBubbleTests(unittest.TestCase):
    def test_turn6_two_bubble_reply_with_divider_does_not_flag_second_hearer(self):
        pack = _beach_pack()
        state = _beach_state(pack)
        draft = (
            '*Kim Ngân hơi nghiêng người theo hướng Nem tựa vào, không hề né tránh mà còn khẽ nhích lại gần '
            'để cậu có điểm tựa thoải mái hơn, tay đưa một miếng táo đã gọt sẵn về phía Nem.*\n\n'
            '"Cậu cứ việc chơi, việc chuẩn bị đồ tiếp sức cho sáng mai cứ để tôi lo."\n\n'
            '---\n\n'
            '"Ông nói đúng đấy, tôi sẽ canh chừng để cậu ấy không \'quẩy\' quá đà."'
        )
        slip = find_pronoun_slip(
            draft, pack, state, "kim_ngan", ["user", "nguyen_thanh_binh"], "user",
        )
        self.assertIsNone(slip)

    def test_real_slip_in_second_bubble_is_caught_against_second_hearer_rule(self):
        pack = _beach_pack()
        state = _beach_state(pack)
        # Bubble 2 speaks to Bình (tôi/ông), not Nem (tôi/cậu) -> using 'cậu' here is caught.
        bad_draft = (
            '*Kim Ngân nhìn Nem.*\n\n"Cậu cứ việc chơi."\n\n---\n\n'
            '"Cậu nói đúng đấy, tôi sẽ canh chừng giúp mọi người."'
        )
        slip = find_pronoun_slip(
            bad_draft, pack, state, "kim_ngan", ["user", "nguyen_thanh_binh"], "user",
        )
        self.assertIsNotNone(slip)
        self.assertEqual(slip["slipped"], "cậu")
        self.assertEqual(slip["rules"][0]["target_id"], "nguyen_thanh_binh")


class DirectorSpeakerPromotionTests(unittest.TestCase):
    def test_promotes_single_named_present_npc_over_unnamed_bystander(self):
        pack = _beach_pack()
        state = _beach_state(pack)
        u_text = '“Ngủ siêu sướng luôn! Tối nay phải quẩy hết mình nhé!” *Tôi ngồi xuống sofa cạnh Ngân, tựa người vào.*'
        stage1 = {
            "state": state,
            "events": [{"delivery_state": "public_room", "actor_id": "user", "text": u_text, "witnesses": ["user", "kim_ngan", "nguyen_thanh_binh"], "target_ids": []}],
            "scene_location_id": "phong_khach",
        }
        plan = {
            "world": [],
            "steps": [
                {"actor": "nguyen_thanh_binh", "location": "phong_khach", "via": "in_person", "targets": ["user"], "mode": "speak", "action_type": "reply", "then_go": None, "with": []},
                {"actor": "kim_ngan", "location": "phong_khach", "via": "in_person", "targets": ["user"], "mode": "speak", "action_type": "reply", "then_go": None, "with": []},
            ],
            "dropped": [],
        }
        reaction = {
            "speaker": "kim_ngan",
            "eligible": ["kim_ngan", "nguyen_thanh_binh"],
            "participant_roles": [
                {"id": "kim_ngan", "role": "scene_co_actor", "priority": 1, "reason": "Present"},
                {"id": "nguyen_thanh_binh", "role": "scene_co_actor", "priority": 1, "reason": "Present"},
            ],
            "candidates_debug": [],
        }
        out = director.cast_script(pack, state, reaction, plan, stage1)
        self.assertEqual(out["speaker"], "kim_ngan")
        self.assertEqual([s["actor"] for s in plan["steps"]], ["kim_ngan", "nguyen_thanh_binh"])

    def test_preserves_director_reordering_when_direct_addressee_already_classified(self):
        pack = _beach_pack()
        state = _beach_state(pack)
        u_text = '"Ngân ơi, tối nay quẩy nhé!"'
        stage1 = {
            "state": state,
            "events": [{"delivery_state": "public_room", "actor_id": "user", "text": u_text, "witnesses": ["user", "kim_ngan", "nguyen_thanh_binh"], "target_ids": ["kim_ngan"]}],
            "scene_location_id": "phong_khach",
        }
        plan = {
            "world": [],
            "steps": [
                {"actor": "nguyen_thanh_binh", "location": "phong_khach", "via": "in_person", "targets": ["user"], "mode": "speak", "action_type": "reply", "then_go": None, "with": []},
                {"actor": "kim_ngan", "location": "phong_khach", "via": "in_person", "targets": ["user"], "mode": "speak", "action_type": "reply", "then_go": None, "with": []},
            ],
            "dropped": [],
        }
        reaction = {
            "speaker": "kim_ngan",
            "eligible": ["kim_ngan", "nguyen_thanh_binh"],
            "participant_roles": [
                {"id": "kim_ngan", "role": "direct_addressee", "priority": 1, "reason": "named"},
                {"id": "nguyen_thanh_binh", "role": "bystander_witness", "priority": 2, "reason": "present"},
            ],
            "candidates_debug": [],
        }
        out = director.cast_script(pack, state, reaction, plan, stage1)
        self.assertEqual(out["speaker"], "nguyen_thanh_binh")
        self.assertEqual([s["actor"] for s in plan["steps"]], ["nguyen_thanh_binh", "kim_ngan"])


class StylePromptConsistencyTests(unittest.TestCase):
    def test_concise_and_detailed_styles_reconcile_conflicting_word_counts(self):
        pack = make_k25_pack()
        state = presence.ensure_v3_state(pack, {})
        history = [{"turn_id": 1, "speaker": "user", "content": '*Tôi quay sang Ánh.* "Slide xong chưa?"'}]
        dec, state, _ = v3_pipeline.route_v3_turn("", "", "", pack, state, history, new_user_turn=True, options={"chain_max": 0})

        concise = orchestrator.compile_turn(pack, state, history, dec, [], {"writer_style": "concise"})[0][2]["content"]
        self.assertIn("VĂN PHONG NGẮN GỌN", concise)
        self.assertIn("~30–70 từ", concise)
        self.assertNotIn("80–160 từ", concise)
        self.assertTrue(concise.rstrip().endswith("Tối đa 2 tin."))

        detailed = orchestrator.compile_turn(pack, state, history, dec, [], {"writer_style": "detailed"})[0][2]["content"]
        self.assertIn("VĂN PHONG CHI TIẾT", detailed)
        self.assertIn("180–320 từ", detailed)
        self.assertNotIn("80–160 từ", detailed)

        neutral = orchestrator.compile_turn(pack, state, history, dec, [], {"writer_style": "neutral"})[0][2]["content"]
        self.assertIn("80–160 từ", neutral)


class EmbeddingReuseAndAppraisalBatchTests(unittest.TestCase):
    def test_text_hash_cache_reuses_vectors_across_scopes_and_appraisal_batches_viewers(self):
        pack = make_k25_pack()
        state = presence.ensure_v3_state(pack, {})
        state["hard_memory"] = [
            {"id": "f_all", "text": "Nhóm A1 họp lúc 8 giờ sáng.", "known_by": ["all"], "status": "active"},
            {"id": "f_secret_anh", "text": "Bí mật riêng của Ánh.", "known_by": ["duong_ngoc_anh"], "status": "secret"},
        ]
        history = [
            {"turn_id": 1, "speaker": "user", "content": "Hôm nay họp ở đâu?", "witnesses": ["user", "duong_ngoc_anh", "kim_ngan", "nguyen_thanh_binh"]},
            {"turn_id": 2, "speaker": "kim_ngan", "content": "Tôi để sẵn tài liệu trên bàn phòng khách rồi.", "witnesses": ["user", "duong_ngoc_anh", "kim_ngan", "nguyen_thanh_binh"]},
        ]

        post_calls: list[list[str]] = []

        def mock_post(url, headers, body, timeout):
            post_calls.append(list(body["input"]))
            return {
                "data": [{"index": i, "embedding": [float(i + 1), 0.5]} for i, _ in enumerate(body["input"])],
                "usage": {"total_tokens": 10 * len(body["input"]), "cost": 0.0001},
            }

        with tempfile.TemporaryDirectory() as tmp:
            db_path = str(Path(tmp) / "emb.db")
            embedder = embeddings.OpenRouterEmbedder(api_key="test-key", db_path=db_path, post_fn=mock_post)

            # Committing reply text under scope session:s1 makes query lookup reuse it with 0 HTTP calls.
            reply_text = history[-1]["content"]
            embedder.embed_cached("session:s1", [("turn:2:0", reply_text)])
            self.assertEqual(len(post_calls), 1)
            q_vec = embeddings.HybridRetriever.embed_query(reply_text, embedder)
            self.assertIsNotNone(q_vec)
            self.assertEqual(len(post_calls), 1)

            # Cross-scope key reuse avoids HTTP round-trip too.
            cross = embedder.embed_cached("session:s2", [("other_key", reply_text)])
            self.assertEqual(len(cross), 1)
            self.assertEqual(len(post_calls), 1)

            # Appraisal pre-batches authorized items across multiple viewers in 1 HTTP call, skipping invisible secrets.
            post_calls.clear()
            viewers = ["kim_ngan", "nguyen_thanh_binh"]
            stage1 = {"events": [{"delivery_state": "public_room", "witnesses": ["user", *viewers], "target_ids": viewers}]}
            appraisal.build_reaction_profiles(
                pack, state, history, stage1, viewers,
                session_id="s1", embedder=embedder, query_vec=q_vec,
            )
            self.assertLessEqual(len(post_calls), 1)
            embedded_flat = [txt for batch in post_calls for txt in batch]
            self.assertNotIn("Bí mật riêng của Ánh.", embedded_flat)


class ForcedChainAndDeferredBackgroundTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(server.v3_pipeline.join_background)
        self.db_path = str(Path(self.temp.name) / "test.db")
        for p in (
            patch.object(db, "DB_PATH", self.db_path),
            patch.object(server.prompts, "TRACES_DIR", self.temp.name),
            patch.dict(server.prompts._TRACE_MEM, {}, clear=True),
            patch.dict(server.prompts._LAST_PREFIX, {}, clear=True),
        ):
            p.start()
            self.addCleanup(p.stop)
        db.init_db(self.db_path)

    def test_forced_chain_turn_only_appraises_forced_speaker(self):
        pack = _beach_pack()
        state = _beach_state(pack)
        history = [
            {"turn_id": 1, "speaker": "user", "content": "Chào hai người.", "witnesses": ["user", "kim_ngan", "nguyen_thanh_binh"]},
            {"turn_id": 2, "speaker": "nguyen_thanh_binh", "content": "Chào Nem!", "witnesses": ["user", "kim_ngan", "nguyen_thanh_binh"]},
        ]
        asked_questions: list[list[str]] = []

        def mock_direct(s2_pack, s2_state, s2_hist):
            qs = list(((s2_state.get("_appraisal_request") or {}).get("questions") or {}).keys())
            asked_questions.append(qs)
            return {"speaker": "kim_ngan", "cost": 0.0}

        dec, _, _ = v3_pipeline.route_v3_turn(
            "k", "d", "e", pack, state, history,
            source="npc_chain", new_user_turn=False, force="kim_ngan",
            direct_fn=mock_direct,
        )
        self.assertEqual(dec["speaker"], "kim_ngan")
        self.assertEqual(len(asked_questions), 1)
        self.assertTrue(any(q.endswith("__kim_ngan") for q in asked_questions[0]))
        self.assertFalse(any(q.endswith("__nguyen_thanh_binh") for q in asked_questions[0]))

    def test_background_jobs_defer_while_chain_next_requested_then_run_at_chain_end(self):
        pack = _beach_pack()
        state = _beach_state(pack)
        h_create = object.__new__(server.Handler)
        h_create.path = "/api/group/simulation/create"
        h_create._body = lambda: json.dumps({"pack": pack, "state": state}).encode("utf-8")
        created = {}
        h_create._json = lambda body, code=200: created.update(body=body, code=code)
        h_create.do_POST()
        sid = created["body"]["session_id"]
        sess = db.get_session(sid)

        atom_calls: list[str] = []
        offscreen_calls: list[str] = []

        def fake_extract(key, model, sys_p, u_txt, **kwargs):
            return {
                "continuity_action": "continue",
                "delivery_state": "public_room",
                "target_ids": [],
                "responder_trigger": "collective_all_present",
                "participant_roles": [
                    {"id": "kim_ngan", "role": "collective_member", "priority": 1, "reason": "r"},
                    {"id": "nguyen_thanh_binh", "role": "collective_member", "priority": 2, "reason": "r"},
                ],
                "events": [{"text": "Chào mọi người", "delivery_state": "public_room", "target_ids": []}],
                "direction": {
                    "world_events": [],
                    "steps": [
                        {"step_id": 1, "actor": "kim_ngan", "location": "phong_khach", "via": "in_person", "targets": ["user"], "mode": "speak", "action_type": "reply", "then_go": None, "with": []},
                        {"step_id": 2, "actor": "nguyen_thanh_binh", "location": "phong_khach", "via": "in_person", "targets": ["user"], "mode": "speak", "action_type": "reply", "then_go": None, "with": []},
                    ],
                },
            }, 0.0

        def fake_direct(key, dmodel, s2_pack, s2_state, s2_hist, **kwargs):
            return {"speaker": "kim_ngan", "cost": 0.0}

        def fake_writer(msgs, opts):
            yield {"type": "content", "text": '*Cười nhẹ.* "Chào cậu nha."'}
            yield {"type": "usage", "prompt_tokens": 20, "completion_tokens": 10, "cost": 0.0}

        with (
            patch.object(server, "env", return_value="test-key"),
            patch.object(server.v3_pipeline, "make_embedder", return_value=None),
            patch.object(server.turn_pipeline.group, "has_extract_auth", return_value=True),
            patch.object(server.turn_pipeline.group, "extract_json", side_effect=fake_extract),
            patch.object(server.turn_pipeline.group, "direct", side_effect=fake_direct),
            patch.object(server, "stream_fn_for", return_value=fake_writer),
            patch.object(server.Handler, "_spawn_memory_atoms", side_effect=lambda *a, **kw: atom_calls.append("atom")),
            patch.object(server.Handler, "_spawn_offscreen", side_effect=lambda *a, **kw: offscreen_calls.append("off")),
        ):
            # Depth 0 (player turn, next_requested=True): background jobs MUST be deferred.
            h1 = object.__new__(server.Handler)
            h1.wfile = io.BytesIO()
            h1.send_response = h1.send_header = h1.end_headers = lambda *_: None
            h1._group_turn({
                "session_id": sid, "request_id": "req-defer-1", "pack": pack,
                "state": copy.deepcopy(sess["state"]), "history": [],
                "user_msg": "Chào mọi người!",
                "options": {"chain_max": 2, "use_director": True, "director_script": True},
            })
            self.assertEqual(atom_calls, [])
            self.assertEqual(offscreen_calls, [])

            # Depth 1 (final chain turn, next_requested=False): background jobs run now.
            sess2 = db.get_session(sid)
            h2 = object.__new__(server.Handler)
            h2.wfile = io.BytesIO()
            h2.send_response = h2.send_header = h2.end_headers = lambda *_: None
            h2._group_turn({
                "session_id": sid, "request_id": "req-defer-2", "pack": pack,
                "state": copy.deepcopy(sess2["state"]), "history": copy.deepcopy(sess2["history"]),
                "user_msg": "", "turn_source": "npc_chain", "force_speaker": "nguyen_thanh_binh",
                "options": {"chain_max": 2, "use_director": True, "director_script": True},
            })
            self.assertEqual(len(atom_calls), 1)
            self.assertEqual(len(offscreen_calls), 1)


if __name__ == "__main__":
    unittest.main()
