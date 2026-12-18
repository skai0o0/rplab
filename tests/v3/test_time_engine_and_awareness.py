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


def _rich_k25_pack():
    pack = make_k25_pack()
    pack["locations"] = {
        "khu_b": {"name": "Thư Viện Khu B", "parent": None, "tags": ["campus"], "travel_min": 0},
        "phong_302": {
            "name": "Phòng Học Nhóm 302",
            "parent": "khu_b",
            "desc": "Phòng học nhóm yên tĩnh có máy chiếu và cửa kính ra hành lang",
            "tags": ["indoor", "private_possible"],
            "travel_min": 2,
            "adjacent": [{"to": "hanh_lang_3", "travel_min": 1}],
        },
        "hanh_lang_3": {"name": "Hành Lang Tầng 3", "parent": "khu_b", "tags": ["public"], "travel_min": 1},
    }
    return pack


class TimeEngineAndAwarenessTests(unittest.TestCase):
    def test_duration_pool_contains_diverse_skip_and_pause_groups(self):
        for gid in (
            "brief_pause", "extended_pause", "multi_hour_lapse",
            "day_part_shift", "explicit_duration_skip", "explicit_clock_jump",
        ):
            self.assertIn(gid, ACTION_DURATION_POOL)

    def test_explicit_and_relative_time_lapses_parse_and_override_zero_llm_proposals(self):
        base_clock = {"mode": "calendar", "year": 2026, "month": 10, "day": 17, "hour": 14, "minute": 20}

        # 1. Exact screenshot phrase: "Sau 1 tiếng 30 phút thì..." -> +90m (14:20 -> 15:50)
        p90 = parse_narration_time_lapse(
            'Sau 1 tiếng 30 phút thì buổi học nhóm cũng kết thúc và đồ án cũng hoàn thành.\n"Xong rồi nhỉ, về thôi mọi người!"',
            base_clock,
        )
        self.assertIsNotNone(p90)
        self.assertEqual(p90["minutes"], 90)
        self.assertEqual(p90["group"], "explicit_duration_skip")

        # Even if Logic LLM mistakenly suggests dialogue_turn 2m or simultaneous 0m, engine enforces +90m!
        pack = _rich_k25_pack()
        state = ensure_v3_state(pack, {"clock": copy.deepcopy(base_clock)})

        def bad_time_extract(sys_p, user_json):
            return {
                "continuity_action": "continue",
                "delivery_state": "public_room",
                "time_continuity": "simultaneous",
                "action_duration_group": "dialogue_turn",
                "duration_minutes": 0,
                "events": [{"text": 'Sau 1 tiếng 30 phút thì xong.\n"Xong rồi nhỉ!"', "delivery_state": "public_room", "target_ids": []}],
            }, 0.0

        s_exact = run_stage1(
            pack, copy.deepcopy(state), [],
            'Sau 1 tiếng 30 phút thì xong.\n"Xong rồi nhỉ!"',
            extract_fn=bad_time_extract, use_logic_llm=True,
        )
        self.assertEqual(s_exact["duration_minutes"], 90)
        self.assertEqual((s_exact["state"]["clock"]["hour"], s_exact["state"]["clock"]["minute"]), (15, 50))

        # 2. *lát sau* -> +10m
        s_lat = run_stage1(pack, copy.deepcopy(state), [], '*lát sau*\n"Thế chốt phần này sao?"', use_logic_llm=False)
        self.assertEqual(s_lat["duration_minutes"], 10)
        self.assertEqual(s_lat["action_duration_group"], "brief_pause")
        self.assertEqual((s_lat["state"]["clock"]["hour"], s_lat["state"]["clock"]["minute"]), (14, 30))

        # 3. Half hour / 2.5h / clock jump / evening / next morning
        self.assertEqual(parse_narration_time_lapse("*nửa tiếng sau*", base_clock)["minutes"], 30)
        self.assertEqual(parse_narration_time_lapse("*2 tiếng rưỡi sau*", base_clock)["minutes"], 150)
        self.assertEqual(parse_narration_time_lapse("*đến 17h30*", base_clock)["minutes"], 190)
        self.assertEqual(parse_narration_time_lapse("*tối hôm đó*", base_clock)["minutes"], 310)
        self.assertGreaterEqual(parse_narration_time_lapse("*sáng hôm sau*", base_clock)["minutes"], 600)

        # 4. Future spoken plan in quotes MUST NOT jump clock
        self.assertIsNone(parse_narration_time_lapse('"Hẹn 2 tiếng nữa mình đi ăn nhé!"', base_clock))
        self.assertIsNone(parse_narration_time_lapse("Hẹn 2 tiếng nữa đi ăn tối nhé", base_clock))

    def test_back_and_forth_dialogue_monotonically_advances_clock_and_blocks_simultaneous_freeze(self):
        pack = _rich_k25_pack()
        state = ensure_v3_state(pack, {})
        history = []

        # Simulate Logic LLM repeatedly claiming 0m/simultaneous during spoken dialogue
        def zero_extract(sys_p, user_json):
            return {
                "continuity_action": "continue",
                "delivery_state": "public_room",
                "time_continuity": "simultaneous",
                "action_duration_group": "micro_beat",
                "duration_minutes": 0,
                "events": [{"text": "Nói tiếp câu nữa", "delivery_state": "public_room", "target_ids": ["duong_ngoc_anh"]}],
            }, 0.0

        for idx in range(5):
            turn_msg = f'"Ánh ơi câu hỏi thứ {idx + 1} về phần trình bày thì làm sao cho gọn đây?"'
            history.append({"turn_id": len(history) + 1, "speaker": "user", "content": turn_msg})
            dec, state, _ = route_v3_turn(
                "k", "d", "e", pack, state, history,
                new_user_turn=True, extract_fn=zero_extract,
            )
            t_reply, state = commit_v3_npc_reply(pack, state, history, dec, '"Mình nghĩ rút ngắn xuống 3 ý chính."')
            history.append(t_reply)

        # 5 spoken turns MUST advance clock >= 5 minutes (14:00 -> >= 14:05), NEVER stuck at 14:00
        self.assertGreaterEqual(state["clock"]["minute"], 5)

        # Pure inner thought still advances +0m
        s_thought = run_stage1(pack, copy.deepcopy(state), [], "*Mình thầm nghĩ chuyện này hơi kỳ.*", use_logic_llm=False)
        self.assertEqual(s_thought["duration_minutes"], 0)

    def test_writer_prompt_gives_characters_full_time_elapsed_and_spatial_awareness(self):
        pack = _rich_k25_pack()
        state = ensure_v3_state(pack, {
            "clock": {"mode": "calendar", "year": 2026, "month": 10, "day": 17, "hour": 14, "minute": 20},
            "simulation_enabled": True,
        })
        u1 = 'Sau 1 tiếng 30 phút thì buổi học nhóm cũng kết thúc và đồ án cũng hoàn thành.\n"Xong rồi nhỉ, về thôi mọi người! Ánh có ghé trọ tao không?"'
        history = [{"turn_id": 1, "speaker": "user", "content": u1}]
        dec, state, _ = route_v3_turn(
            "k", "d", "e", pack, state, history,
            new_user_turn=True, options={"use_logic_llm": False},
        )
        z4 = turn_pipeline.compile_turn(pack, state, history, dec, [], {})[0][-1]["content"]
        self.assertIn("15:50", z4)
        self.assertIn("+90 phút (14:20 → 15:50", z4)
        self.assertIn("máy chiếu và cửa kính", z4)
        micro = pipeline.build_v3_context_sections(pack, state, history, dec)["world_awareness"]
        self.assertIn("Thứ Bảy, 17/10/2026 · 15:50", micro)
        self.assertIn("+90 phút (14:20 → 15:50", micro)
        self.assertIn("Thư Viện Khu B > Phòng Học Nhóm 302", micro)
        self.assertIn("máy chiếu và cửa kính", micro)
        self.assertIn("Hành Lang Tầng 3", micro)


if __name__ == "__main__":
    unittest.main()
