import copy
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from rplab import schemas as rpformat
from rplab.domains import living_world, location_tracker, pools, presence, spatial, time_engine
from rplab.domains.living_world import enqueue_npc_move, ensure_living_world, tick as living_world_tick
from rplab.domains.presence import ensure_v3_state
from rplab.pipeline import request_budget as rb
from rplab.epistemic import continuity, embeddings, memory, projection as epistemic
from rplab.epistemic.continuity import (
    build_continuity_questions,
    compute_reception,
    deterministic_stage1,
    get_active_frame,
    resolve_vocative_addressees,
    validate_stage1_proposal,
)
from rplab.epistemic.embeddings import (
    DEFAULT_EMBED_MODEL,
    RECOMMENDED_EMBED_MODELS,
    HybridRetriever,
    OpenRouterEmbedder,
    cosine_similarity,
    keyword_score,
    normalize_vi_en,
)
from rplab.epistemic.memory import (
    active_agenda_for_viewers,
    collect_searchable_items,
    ingest_stage1_extractions,
    inspect_character_memory,
    resolve_beliefs_for_viewer,
)
from rplab.epistemic.projection import (
    build_npc_reply_event,
    project_history,
    sanitize_legacy_history_witnesses,
    select_responder,
)
from rplab.pipeline import benchmark, group, judge, orchestrator as turn_pipeline, request_budget, stage1_logic, stage2_responder as responder, v3_pipeline as pipeline
from rplab.pipeline.stage1_logic import (
    STAGE1_SYSTEM_PROMPT,
    advance_clock,
    build_stage1_payload,
    run_decision_continuity,
    run_stage1,
)
from rplab.pipeline.v3_pipeline import (
    build_micro_context_pack,
    commit_v3_npc_reply,
    make_embedder,
    route_v3_turn,
    scoped_lorebooks,
    scoped_pack,
    scoped_state_for_viewers,
)
from rplab.storage import db, timeline
from rplab.storage.timeline import apply_god_edit, player_view, preview_god_edit
from rplab.domains.pools import (
    ACTION_DURATION_POOL,
    BARRIER_POOL,
    DEFAULT_SUBZONES,
    INTERACTION_STATE_POOL,
    MEMORY_TIERS,
    MOOD_POOL,
    PRESENCE_MODES,
    PSYCHOLOGY_AXES,
    REACTION_GOALS,
    RESPONDER_ROLE_POOL,
    RESPONDER_TRIGGER_POOL,
    SPATIAL_TRANSITION_POOL,
    clamp_duration,
)
from rplab.domains.location_tracker import (
    advance_in_transit_entities,
    apply_tracked_movements,
    build_character_location_questions,
    extract_chat_movements,
    resolve_location_mention,
    run_decision_location_check,
)
from rplab.domains.presence import (
    apply_npc_move,
    at_door_npcs,
    co_located_npcs,
    occupied_locations_summary,
    present_entities_at,
)
from rplab.domains.spatial import (
    barrier_between,
    normalize_locations,
    normalize_subzone,
    proximity,
    travel_time,
    validate_and_create_location,
)
from rplab.domains.time_engine import (
    format_clock_rich,
    format_clock_short,
    parse_narration_time_lapse,
    resolve_turn_duration,
)
from rplab.pipeline.stage2_responder import (
    detect_npc_reply_delivery,
    evaluate_post_reply_handoff,
    infer_participant_roles,
    parse_directed_probs,
    select_responders,
)
from tests.v3.test_continuity_and_k25 import make_k25_pack
from web import server
from rplab import schemas as rpformat
from rplab.pipeline import group, judge, orchestrator as turn_pipeline


class Phase1BehavioralFixesTests(unittest.TestCase):
    def test_authored_pronouns_protected_from_observed_clobber_and_restored(self):
        pack = make_k25_pack()
        # Give Kim Ngan explicit authored pronouns (tôi - cậu)
        pack.setdefault("relationships", {}).setdefault("edges", {})["kim_ngan"] = {
            "user": {
                "tag": "lớp phó",
                "level": 80,
                "default": {"self": "tôi", "call": "cậu", "ref_3rd": "Nem"},
                "overrides": {"private": {"self": "tôi", "call": "cậu"}},
                "is_fallback": False,
            }
        }
        state = ensure_v3_state(pack, {})
        state["relationships"]["edges"]["kim_ngan"]["user"] = copy.deepcopy(
            pack["relationships"]["edges"]["kim_ngan"]["user"]
        )
        history = [{"turn_id": 1, "speaker": "user", "content": "Chào ông Ngân nha"}]
        dec = {
            "speaker": "kim_ngan",
            "channel_type": "in_person",
            "entering": False,
            "arriving": [],
            "moving_companions": [],
            "user_time_delta": "instant",
            "user_move_to": "stay",
            "user_pronoun_pair": "tui_ong",
            "pronoun_lock_target": "kim_ngan",
            "is_group_address": False,
            "scene_vibe": "relaxed",
        }
        new_state, _ = group.apply_pre_render_updates("", "", pack, state, history, dec)
        ngan_edge = new_state["relationships"]["edges"]["kim_ngan"]["user"]
        self.assertEqual(ngan_edge["default"], {"self": "tôi", "call": "cậu", "ref_3rd": "Nem"})
        self.assertNotEqual(ngan_edge.get("lock"), "observed")

        # Simulate legacy corrupted state and verify restore_authored_pronouns rescues it
        ngan_edge["default"] = {"self": "tui", "call": "ông", "ref_3rd": "Nem"}
        ngan_edge["overrides"] = {"private": {"self": "tui", "call": "ông"}}
        ngan_edge["lock"] = "observed"
        ngan_edge["level"] = 98
        restored = rpformat.restore_authored_pronouns(pack, new_state)
        self.assertEqual(restored, 1)
        self.assertEqual(ngan_edge["default"], {"self": "tôi", "call": "cậu", "ref_3rd": "Nem"})
        self.assertEqual(ngan_edge["level"], 98)
        self.assertIsNone(ngan_edge.get("lock"))

    def test_collective_greeting_keeps_reaction_toward_user_on_chain_while_offscreen_dyad_stays_partner(self):
        pack = make_k25_pack()
        state = ensure_v3_state(pack, {"simulation_enabled": True})
        h = [{"turn_id": 1, "speaker": "user", "content": '"Chào mọi người nha, chào Ngân nha!"'}]
        d1, st1, _ = route_v3_turn(
            "k", "d", "e", pack, state, h,
            new_user_turn=True, options={"use_logic_llm": False},
        )
        t2, st2 = commit_v3_npc_reply(pack, st1, h, d1, '*Ngân gật đầu.* "Chào cậu."')
        h.append(t2)
        d2, _, _ = route_v3_turn(
            "k", "d", "e", pack, st2, h,
            source="npc_chain", new_user_turn=False, options={"use_logic_llm": False},
        )
        self.assertEqual(d2["reaction_toward"], "user")

    def test_detect_pronoun_slip_catches_bystander_bleed_in_4_person_room(self):
        pack = make_k25_pack()
        state = ensure_v3_state(pack, {})
        edges = state.setdefault("relationships", {}).setdefault("edges", {})
        edges.setdefault("kim_ngan", {})["user"] = {
            "tag": "lớp phó", "level": 80, "default": {"self": "tôi", "call": "cậu"},
        }
        edges.setdefault("kim_ngan", {})["nguyen_minh_hien"] = {
            "tag": "bạn nhóm", "level": 40, "default": {"self": "tui", "call": "ông"},
        }
        parts = ["user", "duong_ngoc_anh", "nguyen_minh_hien", "nguyen_thanh_binh"]
        # Speaking directly to user (focus='user', tôi - cậu) without naming Hien: 'ông'/'tui' MUST be caught!
        slip = judge.detect_pronoun_slip(
            '"Chào ông. Tui về trước nha."', pack, state, "kim_ngan", parts, "user",
        )
        self.assertIsNotNone(slip)
        self.assertIn(slip["slipped"], ("ông", "tui"))
        # Addressing Hien explicitly in the quote allows Hien's pronoun pair
        ok = judge.detect_pronoun_slip(
            '"Hiển ơi, ông nhớ gửi slide nhé."', pack, state, "kim_ngan", parts, "user",
        )
        self.assertIsNone(ok)

    def test_advance_in_transit_completes_arrival_and_strips_internal_reason_tags(self):
        pack = make_k25_pack()
        pack["locations"] = {
            "khu_b": {"name": "Khu B", "parent": None, "tags": ["campus"], "travel_min": 0},
            "phong_302": {"name": "Phòng 302", "parent": "khu_b", "tags": ["indoor"], "travel_min": 2},
            "nha_xe": {"name": "Nhà Xe", "parent": "khu_b", "tags": ["public"], "travel_min": 4},
        }
        state = ensure_v3_state(pack, {})
        state["entities"]["duong_ngoc_anh"]["location_id"] = "phong_302"
        state["entities"]["duong_ngoc_anh"]["presence_mode"] = "in_transit"
        state["entities"]["duong_ngoc_anh"]["transit"] = {
            "from": "phong_302", "to": "nha_xe", "remaining_min": 5,
        }
        evs = advance_in_transit_entities(pack, state, 6, clock=state.get("clock"))
        self.assertEqual(state["entities"]["duong_ngoc_anh"]["location_id"], "nha_xe")
        self.assertEqual(state["entities"]["duong_ngoc_anh"]["presence_mode"], "present")
        self.assertNotIn("transit", state["entities"]["duong_ngoc_anh"])
        self.assertTrue(evs)
        for ev in evs:
            self.assertNotIn("stage1_entity_move", ev.get("text", ""))

    def test_compile_turn_offscreen_dyad_speaker_centric_no_contradictions_or_echo(self):
        pack = make_k25_pack()
        pack["locations"] = {
            "khu_b": {"name": "Khu B", "parent": None, "tags": ["campus"], "travel_min": 0},
            "phong_302": {
                "name": "Phòng 302", "parent": "khu_b", "tags": ["indoor"], "travel_min": 2,
                "lore_ids": ["lore_p302"],
            },
            "hanh_lang_3": {"name": "Hành Lang Tầng 3", "parent": "khu_b", "tags": ["public"], "travel_min": 1},
            "nha_xe": {"name": "Nhà Xe", "parent": "khu_b", "tags": ["public"], "travel_min": 3},
        }
        pack["lore"] = [
            {
                "id": "lore_p302", "title": "Nội quy Phòng 302", "activation": "location",
                "keys": [], "content": "Phòng 302 có rèm kéo và máy lạnh.", "known_by": ["all"],
            }
        ]
        state = ensure_v3_state(pack, {"simulation_enabled": True})
        state["entities"]["user"]["location_id"] = "hanh_lang_3"
        state["entities"]["kim_ngan"]["location_id"] = "hanh_lang_3"
        state["entities"]["nguyen_minh_hien"]["location_id"] = "hanh_lang_3"
        state["entities"]["duong_ngoc_anh"]["location_id"] = "phong_302"
        state["entities"]["nguyen_thanh_binh"]["location_id"] = "phong_302"
        living_world.ensure_living_world(state)["log"] = [
            {
                "actor_id": "kim_ngan",
                "text": "*Kim Ngân bước vào Hành Lang Tầng 3, stage1_entity_move.*",
                "witnesses": ["kim_ngan", "nguyen_minh_hien"],
            }
        ]

        history = [
            {"turn_id": i, "speaker": "user" if i % 2 else "kim_ngan", "content": f"Lượt cũ #{i}", "witnesses": ["user", "kim_ngan", "nguyen_minh_hien"]}
            for i in range(1, 13)
        ]
        history[-1] = {
            "turn_id": 13,
            "speaker": "user",
            "content": "*Lát sau, Ngân đang đi trên hành lang trường thì Hiển chạy theo, đính chính chuyện lúc nãy, tôi và Ánh đi ra nhà xe.*",
        }
        dec, state, _ = route_v3_turn(
            "k", "d", "e", pack, state, history,
            new_user_turn=True, force="nguyen_minh_hien", options={"use_logic_llm": False},
        )
        self.assertEqual(state["entities"]["user"]["location_id"], "nha_xe")
        self.assertEqual(state["entities"]["duong_ngoc_anh"]["location_id"], "nha_xe")
        self.assertEqual(dec["reaction_toward"], "kim_ngan")

        msgs, _, _, _, _ = turn_pipeline.compile_turn(pack, state, history, dec, [], {})
        z4 = msgs[-1]["content"]
        self.assertNotIn("Địa điểm: Nhà Xe", z4)
        self.assertNotIn("người tiếp nhận tại chỗ: Nem", z4)
        self.assertNotIn("stage1_entity_move", z4)
        self.assertNotIn("Nội quy Phòng 302", z4)
        self.assertIn("Hành Lang Tầng 3", z4)
        self.assertIn("Nem KHÔNG có mặt tại đây", z4)
        # Zone 4 must end with the verification tail, not a duplicated V3 append block
        self.assertGreater(z4.rfind("[NHỊP DIỄN XUẤT & KIỂM CHỨNG"), z4.rfind("[NHẬN THỨC THỜI GIAN & KHÔNG GIAN HIỆN TẠI]"))
        # Turn 13 is in Zone 3 window and MUST NOT be echoed inside RAG block
        if "[KÝ ỨC, NIỀM TIN" in z4:
            rag_part = z4.split("[KÝ ỨC, NIỀM TIN", 1)[1].split("\n\n[", 1)[0]
            self.assertNotIn("Lát sau, Ngân đang đi trên hành lang", rag_part)

    def test_sanitize_legacy_history_witnesses_isolates_whisper_and_dm(self):
        pack = make_k25_pack()
        state = ensure_v3_state(pack, {})
        all_w = ["user", "duong_ngoc_anh", "kim_ngan", "nguyen_minh_hien", "nguyen_thanh_binh"]
        history = [
            {"turn_id": 1, "speaker": "user", "content": '*Tôi đứng ở góc thì thầm với Bình.* "Ông thích Ngân hả?"', "witnesses": list(all_w)},
            {"turn_id": 2, "speaker": "nguyen_thanh_binh", "content": '*Bình giật mình.* "Tui hổng biết!"', "witnesses": list(all_w)},
            {"turn_id": 3, "speaker": "user", "content": '"Nghe sao được, tui nghe đồn vậy đó!"', "witnesses": list(all_w)},
            {"turn_id": 4, "speaker": "nguyen_thanh_binh", "content": '*Bình rụt vai.* "Đừng nói to!"', "witnesses": list(all_w)},
            {"turn_id": 5, "speaker": "user", "content": '*Tôi quay qua Ngân.* "Ngân ơi!"', "witnesses": list(all_w)},
            {"turn_id": 6, "speaker": "kim_ngan", "content": '[dm_text]\n"Tui nghe đây."', "witnesses": list(all_w)},
        ]
        changed = sanitize_legacy_history_witnesses(pack, state, history)
        self.assertTrue(changed)
        for i in range(4):
            self.assertEqual(history[i]["delivery_state"], "private_whisper")
            self.assertEqual(history[i]["witnesses"], ["user", "nguyen_thanh_binh"])
        self.assertIsNone(history[4].get("delivery_state"))
        self.assertEqual(history[5]["delivery_state"], "remote_dm")
        self.assertEqual(history[5]["witnesses"], ["user", "kim_ngan"])

    def test_three_request_mode_honors_nsfw_fallback_on_intimate_in_single_writer_call(self):
        pack = make_k25_pack()
        with tempfile.TemporaryDirectory() as td:
            db_path = str(Path(td) / "test_nsfw.db")
            with (
                patch.object(server.db, "DB_PATH", db_path),
                patch.object(server.prompts, "TRACES_DIR", td),
                patch.dict(server.prompts._TRACE_MEM, {}, clear=True),
                patch.dict(server.prompts._LAST_PREFIX, {}, clear=True),
            ):
                server.db.init_db(db_path)
                state = ensure_v3_state(pack, {
                    "simulation_enabled": True,
                    "three_request_mode": True,
                    "scene_vibe": "intimate",
                    "simulation_revision": 0,
                })
                server.db.upsert_session("s_int", "group", "Intimate", pack, state, [])
                used_models = []

                def fake_stream(msgs, opts):
                    used_models.append(opts.get("model"))
                    yield {"type": "content", "text": '*Ngân khẽ gật đầu.* "Được."'}
                    yield {"type": "usage", "prompt_tokens": 50, "completion_tokens": 10, "cost": 0.001}

                h = object.__new__(server.Handler)
                h.wfile = io.BytesIO()
                h.send_response = h.send_header = h.end_headers = lambda *_: None
                with (
                    patch.object(server, "env", return_value=""),
                    patch.object(server, "stream_fn_for", return_value=fake_stream),
                    patch.object(server, "stream_openai", side_effect=fake_stream),
                ):
                    h._group_turn({
                        "session_id": "s_int",
                        "request_id": "req-intimate-1",
                        "pack": pack,
                        "state": state,
                        "history": [],
                        "user_msg": '*Tôi khóa cửa phòng lại, kéo Ngân sát vào người.*',
                        "force_speaker": "kim_ngan",
                        "options": {
                            "provider": "openrouter",
                            "model": "google/gemma-4-31b-it",
                            "fallback_on_intimate": True,
                            "fallback_provider": "openrouter",
                            "fallback_model": "deepseek/deepseek-v4.1-flash-1017",
                            "use_logic_llm": False,
                        },
                    })
                self.assertEqual(used_models, ["deepseek/deepseek-v4.1-flash-1017"])

    def test_desire_not_treated_as_departure_and_hallway_departure_tracks_mover(self):
        pack = make_k25_pack()
        state = ensure_v3_state(pack, {"simulation_enabled": True})
        state["entities"]["kim_ngan"]["location_id"] = "hanh_lang_tang_3"
        state["entities"]["nguyen_minh_hien"]["location_id"] = "hanh_lang_tang_3"

        ngan_reply = (
            '*Ngân khẽ chậm lại nhịp bước.* "Về nhà mà nghỉ ngơi đi." '
            '*Trong đầu cô lúc này chỉ còn là hình ảnh của Nem và khao khát được nhanh chóng rời khỏi đây để thực hiện bất cứ mệnh lệnh nào cậu đưa ra.*'
        )
        self.assertEqual(location_tracker.extract_chat_movements(pack, state, ngan_reply, actor_id="kim_ngan"), [])

        hien_reply = (
            '*Hiển nhún vai.* "Ờ... vậy thôi." '
            '*Cậu xoay người bước đi về hướng ngược lại, lầm bầm trong miệng về việc thằng Nem đã "báo" cậu ra sao rồi lủi thủi rời khỏi hành lang.*'
        )
        hien_moves = location_tracker.extract_chat_movements(pack, state, hien_reply, actor_id="nguyen_minh_hien")
        self.assertEqual(len(hien_moves), 1)
        self.assertEqual(hien_moves[0]["actor_id"], "nguyen_minh_hien")
        self.assertEqual(hien_moves[0]["transition"], "depart_unspecified")

    def test_ensure_v2_and_v3_state_heal_clobbered_authored_pronouns(self):
        pack = make_k25_pack()
        pack.setdefault("relationships", {})["edges"] = {
            "duong_ngoc_anh": {"user": {"tag": "bạn thân", "level": 80, "default": {"self": "tao", "call": "mày", "ref_3rd": "Nem"}, "is_fallback": False}},
            "kim_ngan": {"user": {"tag": "lớp phó", "level": 60, "default": {"self": "tôi", "call": "cậu", "ref_3rd": "Nem"}, "is_fallback": False}},
            "nguyen_thanh_binh": {"user": {"tag": "bạn", "level": 60, "default": {"self": "mình", "call": "cậu", "ref_3rd": "Nem"}, "is_fallback": False}},
        }
        stale_state = ensure_v3_state(pack, {"simulation_enabled": True})
        for cid in ("duong_ngoc_anh", "kim_ngan", "nguyen_thanh_binh"):
            stale_state["relationships"]["edges"][cid]["user"]["default"] = {"self": "tui", "call": "ông", "ref_3rd": "Nem"}
            stale_state["relationships"]["edges"][cid]["user"]["lock"] = "observed"

        healed_v2 = group._ensure_v2_state(pack, stale_state)
        self.assertEqual(healed_v2["relationships"]["edges"]["kim_ngan"]["user"]["default"]["self"], "tôi")
        self.assertEqual(healed_v2["relationships"]["edges"]["duong_ngoc_anh"]["user"]["default"]["self"], "tao")
        self.assertEqual(healed_v2["relationships"]["edges"]["nguyen_thanh_binh"]["user"]["default"]["self"], "mình")

        healed_v3 = ensure_v3_state(pack, stale_state)
        self.assertEqual(healed_v3["relationships"]["edges"]["kim_ngan"]["user"]["default"]["self"], "tôi")
        self.assertEqual(healed_v3["relationships"]["edges"]["duong_ngoc_anh"]["user"]["default"]["self"], "tao")
        self.assertEqual(healed_v3["relationships"]["edges"]["nguyen_thanh_binh"]["user"]["default"]["self"], "mình")


if __name__ == "__main__":
    unittest.main()
