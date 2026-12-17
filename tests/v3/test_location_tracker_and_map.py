import copy
import unittest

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
from rplab.pipeline import benchmark, group, orchestrator as turn_pipeline, pronoun_fix, request_budget, stage1_logic, stage2_responder as responder, v3_pipeline as pipeline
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
    build_location_pool_questions,
    evaluate_location_with_decision,
    extract_chat_movements,
    has_motion_signal,
    resolve_location_candidates,
    resolve_location_mention,
    run_decision_location_check,
    shortlist_destinations,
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


def _k25_multi_location_pack():
    pack = make_k25_pack()
    pack["locations"] = {
        "khu_b": {"name": "Thư Viện Khu B", "parent": None, "tags": ["campus"], "travel_min": 0},
        "phong_302": {
            "name": "Phòng Học Nhóm 302",
            "parent": "khu_b",
            "tags": ["indoor", "private_possible"],
            "travel_min": 2,
            "adjacent": [{"to": "hanh_lang_3", "travel_min": 1}],
        },
        "hanh_lang_3": {"name": "Hành Lang Tầng 3", "parent": "khu_b", "tags": ["public"], "travel_min": 1},
        "can_tin": {"name": "Căn Tin Khu B", "parent": "khu_b", "tags": ["indoor", "public"], "travel_min": 4},
        "sanh_tang_1": {"name": "Sảnh Tầng 1", "parent": "khu_b", "tags": ["public"], "travel_min": 3},
    }
    return pack


class LocationTrackerAndOccupiedMapTests(unittest.TestCase):
    def test_occupied_locations_summary_hides_empty_places_and_pins_user_location_first(self):
        pack = _k25_multi_location_pack()
        state = ensure_v3_state(pack, {})
        # Start: user + anh + ngan + binh at phong_302; hien at can_tin; hanh_lang_3 & sanh_tang_1 empty
        occ = occupied_locations_summary(pack, state)
        self.assertEqual([b["location_id"] for b in occ], ["phong_302", "can_tin"])
        self.assertTrue(occ[0]["is_user_here"])
        self.assertFalse(occ[1]["is_user_here"])
        self.assertEqual({x["id"] for x in occ[0]["occupants"]}, {"user", "duong_ngoc_anh", "kim_ngan", "nguyen_thanh_binh"})
        self.assertEqual([x["id"] for x in occ[1]["occupants"]], ["nguyen_minh_hien"])

    def test_location_question_pool_and_decision_evaluator(self):
        self.assertEqual(len(SPATIAL_TRANSITION_POOL), 7)
        pack = _k25_multi_location_pack()
        state = ensure_v3_state(pack, {})
        q = build_character_location_questions(pack, state, ["user", "kim_ngan"])
        self.assertIn("loc_transition__user", q)
        self.assertIn("loc_destination__kim_ngan", q)
        self.assertIn("arrive_new_place", q["loc_transition__kim_ngan"]["criteria"])

        def mock_dec(payload, questions):
            return {
                "answers": {
                    "loc_transition__kim_ngan": {"choice": "arrive_known", "confidence": 0.88},
                    "loc_destination__kim_ngan": {"choice": "can_tin", "confidence": 0.85},
                },
                "cost": 0.00004,
            }

        moves, cost = run_decision_location_check(mock_dec, pack, state, "Ngân đi xuống căn tin.", ["kim_ngan"])
        self.assertEqual(len(moves), 1)
        self.assertEqual(moves[0]["actor_id"], "kim_ngan")
        self.assertEqual(moves[0]["to_location_id"], "can_tin")
        self.assertAlmostEqual(cost, 0.00004, places=7)

    def test_chat_tracks_npc_arrival_spoken_plan_guard_post_reply_departure_and_companion_new_place(self):
        pack = _k25_multi_location_pack()
        state = ensure_v3_state(pack, {})
        history = []

        # 1. Absent NPC (Hien at can_tin) walks into phong_302 in narration -> moves ONLY Hien, can_tin disappears!
        u1 = '*Hiển xách túi nước đẩy cửa bước vào Phòng Học Nhóm 302.* "Ê Hiển, mua nước xong rồi hả?"'
        history.append({"turn_id": 1, "speaker": "user", "content": u1})
        d1, state, _ = route_v3_turn(
            "k", "d", "e", pack, state, history,
            new_user_turn=True, options={"use_logic_llm": False},
        )
        self.assertEqual(state["entities"]["user"]["location_id"], "phong_302")
        self.assertEqual(state["entities"]["nguyen_minh_hien"]["location_id"], "phong_302")
        self.assertEqual(d1["speaker"], "nguyen_minh_hien")
        occ1 = occupied_locations_summary(pack, state)
        self.assertEqual([b["location_id"] for b in occ1], ["phong_302"])
        t2, state = commit_v3_npc_reply(pack, state, history, d1, '"Ừ mới mua dưới căn tin lên nè."')
        history.append(t2)

        # 2. Spoken invitation/question MUST NOT falsely move anyone!
        u3 = '"Xong rồi nhỉ, về thôi mọi người! Ánh có ghé trọ tao không hay cút?"'
        history.append({"turn_id": 3, "speaker": "user", "content": u3})
        d3, state, _ = route_v3_turn(
            "k", "d", "e", pack, state, history,
            new_user_turn=True, options={"use_logic_llm": False},
        )
        self.assertEqual(d3["v3_meta"]["entity_moves"], [])
        self.assertEqual([b["location_id"] for b in occupied_locations_summary(pack, state)], ["phong_302"])
        t4, state = commit_v3_npc_reply(pack, state, history, d3, '"Ghé chứ, ai thèm cút!"')
        history.append(t4)

        # 3. Post-reply NPC departure: Ngan walks out to a new place ("ký túc xá nữ") in her own reply!
        u5 = '"Tạm biệt Ngân nhé!"'
        history.append({"turn_id": 5, "speaker": "user", "content": u5})
        d5, state, _ = route_v3_turn(
            "k", "d", "e", pack, state, history,
            new_user_turn=True, options={"use_logic_llm": False},
        )
        self.assertEqual(d5["speaker"], "kim_ngan")
        t6, state = commit_v3_npc_reply(
            pack, state, history, d5,
            '*Ngân đeo balo lên vai, mở cửa bước ra ngoài rồi đi bộ về ký túc xá nữ.* "Chào mọi người, mình về trước đây."',
        )
        history.append(t6)
        ngan_loc = state["entities"]["kim_ngan"]["location_id"]
        self.assertNotEqual(ngan_loc, "phong_302")
        self.assertIn("ky_tuc_xa", ngan_loc)
        occ2 = occupied_locations_summary(pack, state)
        self.assertEqual([b["location_id"] for b in occ2], ["phong_302", ngan_loc])
        self.assertNotIn("kim_ngan", {x["id"] for x in occ2[0]["occupants"]})
        self.assertEqual([x["id"] for x in occ2[1]["occupants"]], ["kim_ngan"])

        # 4. User + companion (Anh) walk together to a brand-new place ("phòng trọ của Nem")
        u7 = '*Tôi và Ánh khoác tay nhau rời khỏi phòng 302, đi bộ về phòng trọ của Nem.* "Vào nghỉ ngơi thôi Ánh."'
        history.append({"turn_id": 7, "speaker": "user", "content": u7})
        d7, state, _ = route_v3_turn(
            "k", "d", "e", pack, state, history,
            new_user_turn=True, options={"use_logic_llm": False},
        )
        tro_loc = state["entities"]["user"]["location_id"]
        self.assertIn("phong_tro", tro_loc)
        self.assertEqual(state["entities"]["duong_ngoc_anh"]["location_id"], tro_loc)
        # Binh & Hien stayed behind at phong_302; Ngan is at ky_tuc_xa_nu -> 3 occupied places total!
        self.assertEqual(state["entities"]["nguyen_thanh_binh"]["location_id"], "phong_302")
        self.assertEqual(state["entities"]["nguyen_minh_hien"]["location_id"], "phong_302")
        occ3 = occupied_locations_summary(pack, state)
        self.assertEqual(occ3[0]["location_id"], tro_loc)
        self.assertTrue(occ3[0]["is_user_here"])
        self.assertEqual({x["id"] for x in occ3[0]["occupants"]}, {"user", "duong_ngoc_anh"})
        self.assertEqual({b["location_id"] for b in occ3}, {tro_loc, "phong_302", ngan_loc})

    def test_post_reply_multi_clause_exit_to_elevator_moves_npc_out_of_room(self):
        pack = _k25_multi_location_pack()
        state = ensure_v3_state(pack, {})
        h = [{"turn_id": 1, "speaker": "user", "content": '"Chào Ngân nha!"'}]
        d1, st, _ = route_v3_turn(
            "k", "d", "e", pack, state, h,
            new_user_turn=True, force="kim_ngan", options={"use_logic_llm": False},
        )
        reply = (
            "Ngân bước ra khỏi phòng 302, tiếng gót giày gõ nhẹ trên sàn hành lang thư viện. "
            "Cô thong thả đi về phía thang máy."
        )
        t2, st = commit_v3_npc_reply(pack, st, h, d1, reply)
        ngan_loc = st["entities"]["kim_ngan"]["location_id"]
        self.assertEqual(ngan_loc, "thang_may")
        self.assertEqual(st["entities"]["user"]["location_id"], "phong_302")
        occ = occupied_locations_summary(pack, st)
        self.assertEqual({b["location_id"] for b in occ}, {"phong_302", "can_tin", "thang_may"})
        by_lid = {b["location_id"]: b for b in occ}
        self.assertEqual([x["id"] for x in by_lid["thang_may"]["occupants"]], ["kim_ngan"])
        self.assertNotIn("kim_ngan", {x["id"] for x in by_lid["phong_302"]["occupants"]})
        self.assertTrue(len(t2.get("post_reply_moves") or []) >= 1)

    def test_split_party_comma_sentence_tracks_each_group_accurately(self):
        # Test exact Turn 30 split-party narration both without LLM and with a misleading move_to proposal
        text = (
            "*Lát sau, Ngân đang đi trên hành lang trường thì Hiển chạy theo, "
            "đính chính về chuyện lúc nãy, Bình đã ra khỏi cổng, tôi và Ánh đang đi ra phía nhà xe.*"
        )
        llm_bad_transit = lambda _s, _p: ({
            "continuity_action": "continue",
            "action_duration_group": "brief_pause",
            "duration_minutes": 10,
            "move_to": "nha_xe",
            "entity_moves": [
                {"actor_id": "duong_ngoc_anh", "transition": "depart_in_transit", "to_location_id": "khu_b"},
                {"actor_id": "nguyen_thanh_binh", "transition": "depart_unspecified", "to_location_id": None},
            ],
            "events": [{"text": text, "delivery_state": "public_room", "target_ids": []}],
        }, 0.0)
        llm_misleading_move = lambda _s, _p: ({"continuity_action": "continue", "action_duration_group": "brief_pause", "duration_minutes": 10, "move_to": "hanh_lang_3", "moving_companions": ["duong_ngoc_anh"], "events": [{"text": text, "delivery_state": "public_room", "target_ids": []}]}, 0.0)
        for extract_fn in (None, llm_misleading_move, llm_bad_transit):
            pack = _k25_multi_location_pack()
            state = ensure_v3_state(pack, {})
            state["entities"]["user"]["location_id"] = "hanh_lang_3"
            state["entities"]["kim_ngan"]["location_id"] = "hanh_lang_3"
            state["entities"]["nguyen_minh_hien"]["location_id"] = "hanh_lang_3"
            state["entities"]["duong_ngoc_anh"]["location_id"] = "phong_302"
            state["entities"]["nguyen_thanh_binh"]["location_id"] = "phong_302"

            h = [{"turn_id": 1, "speaker": "user", "content": text}]
            _, st, _ = route_v3_turn(
                "k", "d", "e", pack, state, h,
                new_user_turn=True,
                extract_fn=extract_fn,
                options={"use_logic_llm": extract_fn is not None},
            )
            ents = st["entities"]
            self.assertEqual(ents["user"]["location_id"], "nha_xe")
            self.assertEqual(ents["duong_ngoc_anh"]["location_id"], "nha_xe")
            self.assertEqual(ents["kim_ngan"]["location_id"], "hanh_lang_3")
            self.assertEqual(ents["nguyen_minh_hien"]["location_id"], "hanh_lang_3")
            self.assertNotEqual(ents["nguyen_thanh_binh"]["location_id"], "phong_302")

    def test_three_tier_pool_shortlist_motion_signal_and_expanded_candidates(self):
        pack = _k25_multi_location_pack()
        state = ensure_v3_state(pack, {})
        # Make sure quote-only dialogue doesn't trigger motion pre-filter
        self.assertFalse(has_motion_signal('*Bình mỉm cười gật đầu.* "Mình đi về đây nhé?"'))
        self.assertTrue(has_motion_signal('*Bình đứng dậy bước ra khỏi phòng.* "Chào."'))

        # Mentioning off-screen NPC (hien at can_tin) includes them in candidates
        text = "*Hiển từ căn tin chạy lên hành lang, còn Ngân vẫn ngồi trong phòng 302.*"
        cands = resolve_location_candidates(pack, state, text, actor_id="user", context_stage="stage1")
        self.assertIn("user", cands)
        self.assertIn("nguyen_minh_hien", cands)
        self.assertIn("kim_ngan", cands)

        q = build_location_pool_questions(pack, state, text, context_stage="stage1")
        self.assertIn("loc_moved__nguyen_minh_hien", q)
        self.assertEqual(q["loc_moved__nguyen_minh_hien"]["type"], "noul")
        self.assertEqual(set(q["loc_phase__nguyen_minh_hien"]["criteria"]), {"arrived", "in_transit", "at_door", "left_unspecified"})
        dest_keys = set(q["loc_destination__user"]["criteria"])
        self.assertIn("__unchanged__", dest_keys)
        self.assertIn("__new_place__", dest_keys)
        self.assertIn("__away__", dest_keys)
        self.assertIn("hanh_lang_3", dest_keys)
        self.assertLessEqual(len(dest_keys), 9)  # capped compact shortlist instead of dumping 24+ rooms

    def test_an_unsure_sensor_leaves_the_move_to_the_narration_parser(self):
        """VPS 2026-12-17: Logic failed, the sensor said P(moved) = 0.54 for "đi vào phòng ... đẩy cửa
        bước vào", that counted as a stay, the parser's exact match was skipped, nobody heard the player."""
        pack = _k25_multi_location_pack()
        state = ensure_v3_state(pack, {})
        state["entities"]["user"]["location_id"] = "hanh_lang_3"
        text = "*Tôi đi vào Căn Tin Khu B, đẩy cửa bước vào.*"

        def sensor(p, qs):
            return {"answers": {k: ({"noul": p_moved} if k.startswith("loc_moved__") else {"choice": "__unchanged__", "confidence": 0.3})
                                for k in qs}, "cost": 0.0}

        for p_moved, expect in ((0.54, "can_tin"), (0.2, None)):
            st = copy.deepcopy(state)
            moves, _, meta = location_tracker.evaluate_location_with_decision(sensor, pack, st, text, ["user"], context_stage="stage1")
            det = location_tracker.extract_chat_movements(
                pack, st, text, actor_id="user", confirmed_stay=meta["confirmed_stay"],
                skip_deterministic_for=meta["evaluated_actors"],
            )
            got = next((m["to_location_id"] for m in moves + det if m["actor_id"] == "user"), None)
            self.assertEqual(got, expect, f"P(moved)={p_moved}")

    def test_option1_post_reply_sensor_blocks_false_desire_and_moves_real_departure_within_budget(self):
        pack = _k25_multi_location_pack()
        state = ensure_v3_state(pack, {})
        state["entities"]["kim_ngan"]["location_id"] = "hanh_lang_3"
        state["entities"]["nguyen_minh_hien"]["location_id"] = "hanh_lang_3"
        sensor_calls = []

        def sensor_decision(payload, questions):
            rb.before_send()
            sensor_calls.append(sorted(questions.keys()))
            if "loc_moved__kim_ngan" in questions:
                return {
                    "answers": {
                        "loc_moved__kim_ngan": {"noul": 0.14},
                        "loc_phase__kim_ngan": {"choice": "left_unspecified", "confidence": 0.4},
                        "loc_destination__kim_ngan": {"choice": "__unchanged__", "confidence": 0.9},
                    },
                    "cost": 0.00003,
                }
            return {
                "answers": {
                    "loc_moved__nguyen_minh_hien": {"noul": 0.91},
                    "loc_phase__nguyen_minh_hien": {"choice": "left_unspecified", "confidence": 0.88},
                    "loc_destination__nguyen_minh_hien": {"choice": "__away__", "confidence": 0.85},
                },
                "cost": 0.00003,
            }

        with rb.turn(limit=3) as budget:
            # Simulate all 3 normal LLM roles already consumed in this turn
            for rname in ("logic", "decision", "writer"):
                with rb.role(rname):
                    rb.before_send()
                    rb.record_usage({"total_tokens": 50, "cost": 0.0002})

            # 1. Ngan inner desire contains "rời khỏi đây" -> Decision sensor vetoes via noul=0.14
            d_ngan = {"speaker": "kim_ngan", "reaction_action": "reply", "v3_meta": {"costs": {"logic": 0.0, "decision": 0.0, "embed": 0.0}}}
            t_ngan, state = commit_v3_npc_reply(
                pack, state, [], d_ngan,
                '*Ngân khẽ chậm lại bước chân, trong lòng khao khát rời khỏi đây ngay.* "Về đi."',
                decision_fn=sensor_decision,
            )
            self.assertEqual(state["entities"]["kim_ngan"]["location_id"], "hanh_lang_3")
            self.assertEqual(t_ngan["post_reply_moves"], [])
            self.assertEqual(len(sensor_calls), 1)
            self.assertEqual(t_ngan["v3_meta"]["post_location_sensor"]["confirmed_stay"], ["kim_ngan"])

            # 2. Pure speech turn with no motion signal -> sensor skipped ($0, 0ms)
            d_binh = {"speaker": "nguyen_thanh_binh", "reaction_action": "reply"}
            _, state = commit_v3_npc_reply(
                pack, state, [], d_binh,
                '*Bình gật đầu nhẹ.* "Ừ, để mình sửa lại slide."',
                decision_fn=sensor_decision,
            )
            self.assertEqual(len(sensor_calls), 1)

            # 3. Hien real departure -> Decision sensor confirms move out
            d_hien = {"speaker": "nguyen_minh_hien", "reaction_action": "reply", "v3_meta": {"costs": {"logic": 0.0, "decision": 0.0, "embed": 0.0}}}
            t_hien, state = commit_v3_npc_reply(
                pack, state, [], d_hien,
                '*Hiển kéo tai nghe lên rồi lủi thủi bước đi mất hút về phía cuối hành lang.* "Ừ, thôi vậy."',
                decision_fn=sensor_decision,
            )
            self.assertEqual(state["entities"]["nguyen_minh_hien"]["location_id"], "ben_ngoai_khu_vuc")
            self.assertEqual(len(t_hien["post_reply_moves"]), 1)
            self.assertEqual(len(sensor_calls), 2)

            rep = budget.report()
            self.assertEqual(rep["requests"], 3)
            self.assertEqual(rep["sensor_calls"], 2)

    def test_stage1_location_updates_evidence_validation_and_ai_first(self):
        pack = _k25_multi_location_pack()
        state = ensure_v3_state(pack, {})
        text = '*Tôi đẩy cửa bước xuống sân trường gặp Bình.* "Ánh đi căn tin đi!"'
        proposal = {
            "location_updates": [
                {
                    "actor_id": "user",
                    "phase": "arrived",
                    "to_location_id": "sanh_tang_1",
                    "evidence_quote": "đẩy cửa bước xuống sân trường",
                },
                {
                    "actor_id": "duong_ngoc_anh",
                    "phase": "arrived",
                    "to_location_id": "can_tin",
                    # Quoted only in speech -> must be rejected by validator!
                    "evidence_quote": "Ánh đi căn tin đi",
                },
            ]
        }
        moves = extract_chat_movements(pack, state, text, actor_id="user", llm_proposal=proposal)
        by_actor = {m["actor_id"]: m for m in moves}
        self.assertEqual(by_actor["user"]["to_location_id"], "sanh_tang_1")
        self.assertEqual(by_actor["user"]["source"], "stage1_location_update")
        self.assertNotIn("duong_ngoc_anh", by_actor)


if __name__ == "__main__":
    unittest.main()
