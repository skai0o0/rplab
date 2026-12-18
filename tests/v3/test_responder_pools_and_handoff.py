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


def _k25_all_present():
    pack = make_k25_pack()
    state = ensure_v3_state(pack, {})
    state["entities"]["nguyen_minh_hien"]["location_id"] = "phong_302"
    state["entities"]["nguyen_minh_hien"]["presence_mode"] = "present"
    state["active_channel"]["participants"] = [
        "user", "duong_ngoc_anh", "kim_ngan", "nguyen_minh_hien", "nguyen_thanh_binh",
    ]
    return pack, state


class ResponderPoolsAndHandoffTests(unittest.TestCase):
    def test_pools_contain_canonical_roles_and_triggers(self):
        self.assertIn("direct_addressee", RESPONDER_ROLE_POOL)
        self.assertIn("scene_co_actor", RESPONDER_ROLE_POOL)
        self.assertIn("intended_audience", RESPONDER_ROLE_POOL)
        self.assertFalse(RESPONDER_ROLE_POOL["intended_audience"]["beat1_allowed"])
        self.assertTrue(RESPONDER_ROLE_POOL["intended_audience"]["requires_public_exposure"])
        self.assertIn("observed_dyad_interaction", RESPONDER_TRIGGER_POOL)
        self.assertIn("private_directive_to_public_act", RESPONDER_TRIGGER_POOL)

    def test_case1_observed_dyad_calls_both_hien_and_ngan_sequentially_without_bystander_hijack(self):
        pack, state = _k25_all_present()
        history = []
        u1 = "Tôi nhìn sang Hiển đang đưa nước cho Ngân."
        history.append({"turn_id": 1, "speaker": "user", "content": u1})

        # Stage 2 Decision favors Hien first, while Anh & Binh are mere bystanders in room
        def mock_direct(s2_pack, s2_state, s2_hist):
            return {
                "speaker": "nguyen_minh_hien",
                "speaker_probs": {
                    "Nguyễn Minh Hiển [nguyen_minh_hien]": 0.65,
                    "Kim Ngân [kim_ngan]": 0.55,
                    "Dương Ngọc Ánh [duong_ngoc_anh]": 0.10,
                    "Nguyễn Thanh Bình [nguyen_thanh_binh]": 0.05,
                },
                "cost": 0.0001,
            }

        d1, state, _ = route_v3_turn(
            "k", "d", "e", pack, state, history,
            new_user_turn=True, options={"chain_max": 2, "use_logic_llm": False}, direct_fn=mock_direct,
        )
        self.assertEqual(d1["v3_meta"]["responder_trigger"], "observed_dyad_interaction")
        roles_map = {r["id"]: r["role"] for r in d1["v3_meta"]["participant_roles"]}
        self.assertEqual(roles_map["nguyen_minh_hien"], "scene_co_actor")
        self.assertEqual(roles_map["kim_ngan"], "scene_co_actor")
        self.assertEqual(d1["speaker"], "nguyen_minh_hien")
        self.assertEqual(d1["v3_meta"]["queued_responders"], ["kim_ngan"])

        # Beat 1 reply from Hien -> handoff MUST queue Ngan next!
        t2, state = commit_v3_npc_reply(
            pack, state, history, d1,
            '*Hiển đặt chai nước trước mặt Ngân rồi gật đầu với Nem.* "Lấy uống đi Ngân."',
            chain_max=2,
        )
        history.append(t2)
        self.assertEqual(t2["handoff"]["next_speaker"], "kim_ngan")
        self.assertTrue(t2["handoff"]["next_requested"])

        # Beat 2 (npc_chain) -> Ngan replies, then stops (Anh & Binh do NOT hijack!)
        d2, state, _ = route_v3_turn(
            "k", "d", "e", pack, state, history,
            source="npc_chain", force="kim_ngan", new_user_turn=False, options={"chain_max": 2},
        )
        self.assertEqual(d2["speaker"], "kim_ngan")
        t3, state = commit_v3_npc_reply(
            pack, state, history, d2,
            '*Ngân nhận lấy chai nước khẽ gật đầu.* "Cảm ơn Hiển."',
            chain_max=2,
        )
        self.assertIsNone(t3["handoff"]["next_speaker"])

    def test_case2a_private_dm_to_ngan_public_act_for_hien_triggers_beat2_zero_dm_leak(self):
        pack, state = _k25_all_present()
        history = []
        u1 = '*Tôi nhắn Ngân làm trò để cho Hiển coi:* "Ngân ơi làm mặt hề trêu ông Hiển cái coi!"'
        history.append({"turn_id": 1, "speaker": "user", "content": u1})

        # Even if Stage 2 Decision doesn't run or prefers Hien, Beat 1 MUST pick Ngan and block Hien!
        d1, state, _ = route_v3_turn(
            "k", "d", "e", pack, state, history,
            new_user_turn=True, options={"chain_max": 2, "use_logic_llm": False},
        )
        self.assertEqual(d1["v3_meta"]["active_frame"]["state_id"], "remote_dm")
        self.assertEqual(d1["v3_meta"]["responder_trigger"], "private_directive_to_public_act")
        self.assertEqual(d1["speaker"], "kim_ngan")
        self.assertEqual(history[-1]["witnesses"], ["user", "kim_ngan"])
        self.assertEqual(d1["v3_meta"]["deferred_audience"], ["nguyen_minh_hien"])
        self.assertEqual(d1["v3_meta"]["queued_responders"], [])

        # Ngan obeys and performs a public act visible in the room to Hien!
        t2, state = commit_v3_npc_reply(
            pack, state, history, d1,
            '*Ngân liếc màn hình rồi đứng dậy vẫy tay làm mặt hề về phía Hiển.* "Ê Hiển, nhìn này!"',
            chain_max=2,
        )
        history.append(t2)
        self.assertEqual(t2["delivery_state"], "public_room")
        self.assertIn("nguyen_minh_hien", t2["witnesses"])
        self.assertEqual(t2["handoff"]["next_speaker"], "nguyen_minh_hien")
        self.assertIn("exposed_reactor", t2["handoff"]["next_why"])

        # Beat 2 (Hien): MUST see Ngan's public act and NEVER see User's private DM text!
        d2, state, _ = route_v3_turn(
            "k", "d", "e", pack, state, history,
            source="npc_chain", force="nguyen_minh_hien", new_user_turn=False, options={"chain_max": 2},
        )
        self.assertEqual(d2["speaker"], "nguyen_minh_hien")
        hien_hist = "\n".join(m["content"] for m in project_history(history, ["nguyen_minh_hien"], perspective="witness"))
        self.assertIn("làm mặt hề", hien_hist)
        self.assertNotIn("Tôi nhắn Ngân", hien_hist)
        prompt_hien = "\n".join(m["content"] for m in turn_pipeline.compile_turn(pack, state, history, d2, [], {})[0])
        self.assertNotIn("Tôi nhắn Ngân", prompt_hien)

    def test_case2b_private_dm_refusal_keeps_hien_blind_and_stops_chain(self):
        pack, state = _k25_all_present()
        history = []
        u1 = '*Tôi nhắn Ngân làm trò để cho Hiển coi:* "Làm mặt hề cho Hiển coi đi Ngân."'
        history.append({"turn_id": 1, "speaker": "user", "content": u1})

        d1, state, _ = route_v3_turn(
            "k", "d", "e", pack, state, history,
            new_user_turn=True, options={"chain_max": 2, "use_logic_llm": False},
        )
        self.assertEqual(d1["speaker"], "kim_ngan")

        # Ngan texts back privately refusing -> NO public exposure -> Hien MUST NOT be called!
        t2, state = commit_v3_npc_reply(
            pack, state, history, d1,
            '*Ngân khẽ nhíu mày, cúi xuống bấm máy nhắn lại cho Nem.* "Thôi ngại lắm, mình không làm đâu."',
            chain_max=2,
        )
        self.assertEqual(t2["delivery_state"], "remote_dm")
        self.assertEqual(t2["witnesses"], ["kim_ngan", "user"])
        self.assertIsNone(t2["handoff"]["next_speaker"])
        self.assertEqual(t2["handoff"]["stop_reason"], "no_public_exposure")

    def test_chain_max_zero_and_npc_passes_ball(self):
        pack, state = _k25_all_present()
        # 1. chain_max=0 suppresses Beat 2 even in observed dyad
        h_zero = [{"turn_id": 1, "speaker": "user", "content": "Tôi nhìn sang Hiển đang đưa nước cho Ngân."}]
        d_zero, st_zero, _ = route_v3_turn(
            "k", "d", "e", pack, copy.deepcopy(state), h_zero,
            new_user_turn=True, options={"chain_max": 0, "use_logic_llm": False},
        )
        t_zero, _ = commit_v3_npc_reply(pack, st_zero, h_zero, d_zero, "Hiển đưa chai nước.", chain_max=0)
        self.assertIsNone(t_zero["handoff"]["next_speaker"])

        # 2. NPC #1 publicly passes the ball to another witness NPC
        h_pass = [{"turn_id": 1, "speaker": "user", "content": '"Ánh ơi, phần tổng kết sao rồi?"'}]
        d_pass, st_pass, _ = route_v3_turn(
            "k", "d", "e", pack, copy.deepcopy(state), h_pass,
            new_user_turn=True, options={"chain_max": 2, "use_logic_llm": False},
        )
        self.assertEqual(d_pass["speaker"], "duong_ngoc_anh")
        t_pass, _ = commit_v3_npc_reply(
            pack, st_pass, h_pass, d_pass,
            '*Ánh quay sang gõ bàn.* "Ngân ơi, mở file tổng kết cho Nem coi đi."',
            chain_max=2,
        )
        self.assertEqual(t_pass["handoff"]["next_speaker"], "kim_ngan")
        self.assertIn("npc_passes_ball", t_pass["handoff"]["next_why"])

    def test_collective_all_present_mixed_with_named_callout_calls_all_4_members(self):
        pack, state = _k25_all_present()
        history = [{"turn_id": 1, "speaker": "user", "content": '"vậy tạm biệt mọi người nhé! chào Ngân nha!"'}]

        d1, state, _ = route_v3_turn(
            "k", "d", "e", pack, state, history,
            new_user_turn=True, options={"chain_max": 2, "use_logic_llm": False},
        )
        self.assertEqual(d1["v3_meta"]["responder_trigger"], "collective_all_present")
        self.assertEqual(d1["speaker"], "kim_ngan")
        self.assertTrue(d1["v3_meta"]["responder"]["collective_all"])
        roles_map = {r["id"]: r["role"] for r in d1["v3_meta"]["participant_roles"]}
        self.assertEqual(roles_map["kim_ngan"], "direct_addressee")
        self.assertEqual(roles_map["duong_ngoc_anh"], "collective_member")
        self.assertEqual(roles_map["nguyen_minh_hien"], "collective_member")
        self.assertEqual(roles_map["nguyen_thanh_binh"], "collective_member")
        self.assertEqual(set(d1["v3_meta"]["queued_responders"]), {"duong_ngoc_anh", "nguyen_minh_hien", "nguyen_thanh_binh"})

        spoken = [d1["speaker"]]
        cur_dec = d1
        for beat in range(2, 5):
            t_reply, state = commit_v3_npc_reply(
                pack, state, history, cur_dec,
                f'*{cur_dec["speaker_name"]} vẫy tay chào.* "Về cẩn thận nhé!"',
                chain_max=2,
            )
            history.append(t_reply)
            nxt = t_reply["handoff"]["next_speaker"]
            self.assertIsNotNone(nxt, f"Expected handoff on beat {beat - 1}")
            self.assertTrue(t_reply["handoff"]["collective_all"])
            cur_dec, state, _ = route_v3_turn(
                "k", "d", "e", pack, state, history,
                source="npc_chain", force=nxt, new_user_turn=False, options={"chain_max": 2},
            )
            spoken.append(cur_dec["speaker"])

        t_last, state = commit_v3_npc_reply(
            pack, state, history, cur_dec,
            f'*{cur_dec["speaker_name"]} gật đầu chào.* "Mai gặp lại nhé."',
            chain_max=2,
        )
        self.assertEqual(set(spoken), {"kim_ngan", "duong_ngoc_anh", "nguyen_minh_hien", "nguyen_thanh_binh"})
        self.assertEqual(len(spoken), 4)
        self.assertIsNone(t_last["handoff"]["next_speaker"])

    def test_collective_all_present_turn1_mixed_callout_anh_and_3rd_person_guard(self):
        pack, state = _k25_all_present()
        u1 = '"Xong rồi nhỉ, về thôi mọi người! Ánh có ghé trọ tao không hay cút?"'
        h1 = [{"turn_id": 1, "speaker": "user", "content": u1}]
        d1, st1, _ = route_v3_turn(
            "k", "d", "e", pack, copy.deepcopy(state), h1,
            new_user_turn=True, options={"chain_max": 2, "use_logic_llm": False},
        )
        self.assertEqual(d1["v3_meta"]["responder_trigger"], "collective_all_present")
        self.assertEqual(d1["speaker"], "duong_ngoc_anh")
        self.assertEqual(len(d1["v3_meta"]["queued_responders"]), 3)

        # 3rd-person mention ("trước mặt mọi người") inside whisper MUST stay whisper & single partner!
        h_priv = [{"turn_id": 1, "speaker": "user", "content": '*tôi ghé tai Bình thì thầm* "Đừng trêu mình trước mặt mọi người nhé!"'}]
        d_priv, _, _ = route_v3_turn(
            "k", "d", "e", pack, copy.deepcopy(state), h_priv,
            new_user_turn=True, options={"chain_max": 2, "use_logic_llm": False},
        )
        self.assertEqual(d_priv["v3_meta"]["active_frame"]["state_id"], "private_whisper")
        self.assertEqual(d_priv["speaker"], "nguyen_thanh_binh")
        self.assertEqual(d_priv["v3_meta"]["queued_responders"], [])

        # chain_max=0 still suppresses collective chain
        d_z, st_z, _ = route_v3_turn(
            "k", "d", "e", pack, copy.deepcopy(state), h1,
            new_user_turn=True, options={"chain_max": 0, "use_logic_llm": False},
        )
        t_z, _ = commit_v3_npc_reply(pack, st_z, h1, d_z, '"Ừ ghé!"', chain_max=0)
        self.assertIsNone(t_z["handoff"]["next_speaker"])

    def test_manual_continue_drains_collective_queue_and_never_repeats_last_speaker(self):
        pack, state = _k25_all_present()
        h = [{"turn_id": 1, "speaker": "user", "content": '"vậy tạm biệt mọi người nhé! chào Ngân nha!"'}]

        # Turn 1 (User): kim_ngan responds first
        d1, st, _ = route_v3_turn(
            "k", "d", "e", pack, state, h,
            new_user_turn=True, options={"chain_max": 0, "use_logic_llm": False},
        )
        self.assertEqual(d1["speaker"], "kim_ngan")
        t2, st = commit_v3_npc_reply(pack, st, h, d1, '"Chào mọi người. Tạm biệt ông."', chain_max=0)
        h.append(t2)

        # Manual "▶ Tiếp diễn" (new_user_turn=False, source="user") pops the remaining collective members without repeating kim_ngan
        seen = [d1["speaker"]]
        for _ in range(3):
            dn, st, _ = route_v3_turn(
                "k", "d", "e", pack, st, h,
                source="user", new_user_turn=False, options={"chain_max": 0, "use_logic_llm": False},
            )
            sp = dn["speaker"]
            self.assertNotEqual(sp, seen[-1])
            self.assertNotIn(sp, seen)
            seen.append(sp)
            tn, st = commit_v3_npc_reply(pack, st, h, dn, f'"Tạm biệt nhé!"', chain_max=0)
            h.append(tn)

        self.assertEqual(
            set(seen),
            {"kim_ngan", "duong_ngoc_anh", "nguyen_minh_hien", "nguyen_thanh_binh"},
        )

    def test_manual_continue_after_deleting_npc_reply_runs_stage1_on_unanswered_user_turn(self):
        pack, state = _k25_all_present()
        state["clock"] = {"day": 1, "hour": 14, "minute": 30, "mode": "clock"}
        # Simulate user having sent a turn and then deleted the old NPC reply before clicking "▶ Tiếp diễn"
        h = [{
            "turn_id": 1,
            "speaker": "user",
            "content": "*Lát sau, Ngân đang đi trên hành lang trường thì tôi quay sang hỏi Bình.* \"Bình ơi xong chưa?\"",
        }]
        d1, st1, _ = route_v3_turn(
            "k", "d", "e", pack, state, h,
            source="user", new_user_turn=False, options={"use_logic_llm": False},
        )
        self.assertNotEqual(d1["v3_meta"]["stage1_source"], "continuation")
        self.assertGreaterEqual(d1["v3_meta"]["duration_minutes"], 10)
        self.assertEqual(d1["speaker"], "nguyen_thanh_binh")

    def test_offscreen_dyad_pronouns_scope_to_partner_without_user_bleed_or_false_surgery(self):
        from rplab import schemas as rpformat; from rplab.pipeline import group, pronoun_fix

        pack, state = _k25_all_present()
        state["locations"]["hanh_lang_3"] = {
            "name": "Hành Lang Tầng 3", "parent": None, "tags": ["public"], "travel_min": 1,
        }
        state["locations"]["nha_xe"] = {
            "name": "Nhà Xe", "parent": None, "tags": ["public"], "travel_min": 3, "dynamic": True,
        }
        state["entities"]["user"]["location_id"] = "hanh_lang_3"
        state["entities"]["duong_ngoc_anh"]["location_id"] = "nha_xe"
        state["entities"]["kim_ngan"]["location_id"] = "hanh_lang_3"
        state["entities"]["nguyen_minh_hien"]["location_id"] = "hanh_lang_3"
        state["entities"]["nguyen_thanh_binh"]["location_id"] = "phong_302"

        edges = state.setdefault("relationships", {}).setdefault("edges", {})
        edges.setdefault("nguyen_minh_hien", {})["user"] = {
            "tag": "bạn thân", "level": 78, "default": {"self": "tao", "call": "mày"}, "lock": "observed",
        }
        edges["nguyen_minh_hien"]["kim_ngan"] = {
            "tag": "lớp phó", "level": 42,
            "default": {"self": "tôi", "call": "bà"},
            "overrides": {"public_formal": {"self": "tôi", "call": "cậu"}},
        }
        edges.setdefault("kim_ngan", {})["user"] = {
            "tag": "tôn sùng", "level": 98, "default": {"self": "tui", "call": "ông"}, "lock": "observed",
        }
        edges["kim_ngan"]["nguyen_minh_hien"] = {
            "tag": "bạn cùng nhóm", "level": 40,
            "default": {"self": "tôi", "call": "cậu"},
            "overrides": {"tense": {"self": "tôi", "call": "bạn"}},
        }

        h = [{
            "turn_id": 1,
            "speaker": "user",
            "content": "*Tôi nhìn sang Hiển đang giải thích với Ngân trên hành lang tầng 3.*",
        }]
        d1, st1, _ = route_v3_turn(
            "k", "d", "e", pack, state, h,
            new_user_turn=True, force="nguyen_minh_hien", options={"use_logic_llm": False},
        )
        self.assertEqual(d1["speaker"], "nguyen_minh_hien")
        self.assertEqual(d1["reaction_toward"], "kim_ngan")
        # Move user away to nha_xe (off-screen dyad): user MUST NOT bleed into Hien/Ngan pronoun context
        st_away = copy.deepcopy(st1)
        st_away["entities"]["user"]["location_id"] = "nha_xe"
        eff_hien, focus_hien = group.speaker_pronoun_context(
            pack, st_away, h, "nguyen_minh_hien", ["user"], dec=d1,
        )
        self.assertNotIn("user", eff_hien)
        self.assertIn("kim_ngan", eff_hien)
        self.assertEqual(focus_hien, "kim_ngan")
        self.assertIsNone(
            pronoun_fix.detect_pronoun_slip(
                '"Vụ lúc nãy... bà đừng có tin nó."',
                pack, st_away, "nguyen_minh_hien", eff_hien, focus_hien,
            )
        )

        # Beat 2: Kim Ngan replies to Hien
        hien_reply = '*Hiển gãi đầu.* "Vụ lúc nãy... bà đừng có tin thằng Nem."'
        t2, st2 = commit_v3_npc_reply(pack, st1, h, d1, hien_reply)
        h.append(t2)
        d2, st2, _ = route_v3_turn(
            "k", "d", "e", pack, st2, h,
            source="npc_chain", new_user_turn=False, force="kim_ngan", options={"use_logic_llm": False},
        )
        self.assertEqual(d2["reaction_toward"], "nguyen_minh_hien")
        st2_away = copy.deepcopy(st2)
        st2_away["entities"]["user"]["location_id"] = "nha_xe"
        eff_ngan, focus_ngan = group.speaker_pronoun_context(
            pack, st2_away, h, "kim_ngan", ["user"], dec=d2,
        )
        self.assertNotIn("user", eff_ngan)
        self.assertEqual(focus_ngan, "nguyen_minh_hien")
        pr_ngan = rpformat.resolve_pronouns(pack, st2_away, "kim_ngan", eff_ngan, focus_id=focus_ngan)
        self.assertEqual(pr_ngan["focus_pair"]["self"], "tôi")
        self.assertEqual(pr_ngan["focus_pair"]["call"], "cậu")
        # Catch "tui" bleed onto "tôi - cậu", while allowing proper "tôi - cậu"
        slip_bad = pronoun_fix.detect_pronoun_slip(
            '"Cậu không cần giải thích đâu. Tui không quan tâm."',
            pack, st2_away, "kim_ngan", eff_ngan, focus_ngan,
        )
        self.assertIsNotNone(slip_bad)
        self.assertEqual(slip_bad["slipped"], "tui")
        self.assertIsNone(
            pronoun_fix.detect_pronoun_slip(
                '"Cậu không cần giải thích đâu. Tôi không quan tâm."',
                pack, st2_away, "kim_ngan", eff_ngan, focus_ngan,
            )
        )


if __name__ == "__main__":
    unittest.main()
