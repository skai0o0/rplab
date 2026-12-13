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


class MemoryTimelineAndLivingWorldTests(unittest.TestCase):
    def test_natural_claims_trust_conflict_and_strict_viewer_isolation(self):
        pack = make_k25_pack()
        state = ensure_v3_state(pack, {"simulation_enabled": True})
        # Binh trusts Nem (user) high (85), trusts Anh low (25)
        state["relationships"]["edges"]["nguyen_thanh_binh"]["user"]["trust"] = 85
        state["relationships"]["edges"]["nguyen_thanh_binh"]["duong_ngoc_anh"]["trust"] = 25

        # Nem whispers a secret claim ONLY to Binh
        def mock_extract(sys_p, u_json):
            return {
                "continuity_action": "switch_state",
                "delivery_state": "private_whisper",
                "target_ids": ["nguyen_thanh_binh"],
                "events": [{"text": 'Tôi ghé tai Bình nói nhỏ: "Thầy chấm rất gắt phần demo thực tế."', "delivery_state": "private_whisper", "target_ids": ["nguyen_thanh_binh"]}],
                "claims": [{"subject": "Thầy chấm", "predicate": "yêu cầu", "value": "rất gắt phần demo thực tế", "evidence_quote": "Thầy chấm rất gắt phần demo thực tế"}],
                "plans": [{"text": "Họp lại lúc 5 giờ chiều", "place_id": "phong_302", "with_actors": ["nguyen_thanh_binh"], "due_hours": 3, "evidence_quote": "Thầy chấm rất gắt phần demo thực tế"}],
            }, 0.0

        s1 = run_stage1(
            pack, state, [],
            'Tôi ghé tai Bình nói nhỏ: "Thầy chấm rất gắt phần demo thực tế."',
            extract_fn=mock_extract,
        )
        state = s1["state"]
        ingest_stage1_extractions(state, s1, turn_id=1, clock=state["clock"])

        # Add a conflicting claim from Anh heard by everyone in the room
        state["claims"].append({
            "subject": "Thầy chấm",
            "predicate": "yêu cầu",
            "value": "chỉ cần lý thuyết đẹp",
            "source_actor": "duong_ngoc_anh",
            "witnesses": ["user", "duong_ngoc_anh", "kim_ngan", "nguyen_thanh_binh"],
            "turn_id": 2,
        })

        # Binh trusts Nem (85) over Anh (25) -> resolves to "rất gắt phần demo thực tế"
        binh_beliefs = resolve_beliefs_for_viewer(pack, state, "nguyen_thanh_binh")
        self.assertEqual(len(binh_beliefs), 1)
        self.assertEqual(binh_beliefs[0]["value"], "rất gắt phần demo thực tế")
        self.assertEqual(binh_beliefs[0]["certainty"], "trusted")

        # Ngan NEVER heard Nem's whisper to Binh -> sees ONLY Anh's claim!
        ngan_mem = inspect_character_memory(pack, state, [], "kim_ngan", query="demo")
        self.assertEqual(len(ngan_mem["beliefs"]), 1)
        self.assertEqual(ngan_mem["beliefs"][0]["value"], "chỉ cần lý thuyết đẹp")
        self.assertEqual(ngan_mem["agenda"], [])

    def test_player_view_and_god_mode_3_axes(self):
        pack = make_k25_pack()
        state = ensure_v3_state(pack, {"simulation_enabled": True})
        history = [
            {
                "turn_id": 1,
                "speaker": "user",
                "content": "Chào cả nhóm.",
                "events": [{"actor_id": "user", "kind": "speech", "delivery_state": "public_room", "text": "Chào cả nhóm.", "witnesses": ["user", "duong_ngoc_anh"]}],
            },
            {
                "turn_id": 2,
                "speaker": "duong_ngoc_anh",
                "content": "*Ánh nghĩ thầm: Tấn Phát lại ngủ quên rồi.*",
                "events": [{"actor_id": "duong_ngoc_anh", "kind": "thought", "delivery_state": "inner_thought", "text": "*Ánh nghĩ thầm: Tấn Phát lại ngủ quên rồi.*", "witnesses": ["duong_ngoc_anh"]}],
            },
        ]
        pv = player_view({"id": "s1", "title": "K25", "pack": pack, "state": state, "history": history})
        self.assertEqual(len(pv["history"]), 1)
        self.assertNotIn("Tấn Phát", str(pv))

        # God Mode preview & apply edits friction/trust/mood without touching input until applied
        prev = preview_god_edit(pack, state, {
            "actor_id": "duong_ngoc_anh", "mood": "angry",
            "rel_src": "duong_ngoc_anh", "rel_dst": "user", "friction": 70,
            "fact": "Ánh đang bực chuyện in tài liệu.", "known_by": ["duong_ngoc_anh"],
        })
        self.assertTrue(prev["ok"])
        self.assertEqual(state["relationships"]["edges"]["duong_ngoc_anh"]["user"]["friction"], 0)
        new_state, diffs = apply_god_edit(pack, state, {
            "actor_id": "duong_ngoc_anh", "mood": "angry",
            "rel_src": "duong_ngoc_anh", "rel_dst": "user", "friction": 70,
        })
        self.assertEqual(new_state["relationships"]["edges"]["duong_ngoc_anh"]["user"]["friction"], 70)
        self.assertGreaterEqual(len(diffs), 2)

    def test_living_world_manual_move_and_clock_equivalence(self):
        pack = make_k25_pack()
        state = ensure_v3_state(pack, {"simulation_enabled": True})
        ensure_living_world(state)["enabled"] = True

        # Schedule Hien moving from can_tin -> phong_302 (travel_min = 6 from can_tin->khu_b->phong_302 if parent exists, else 2)
        task = enqueue_npc_move(pack, state, "nguyen_minh_hien", "phong_302", reason="mua nước xong")
        self.assertIsNotNone(task)
        # Advance clock by 5 minutes -> departure/arrival witnessed!
        events = living_world_tick(
            pack, state,
            new_clock={"mode": "calendar", "year": 2026, "month": 10, "day": 17, "hour": 14, "minute": 5},
        )
        self.assertEqual([e["kind"] for e in events], ["departure", "arrival"])
        self.assertEqual(state["entities"]["nguyen_minh_hien"]["location_id"], "phong_302")
        self.assertIn("user", events[1]["witnesses"])


if __name__ == "__main__":
    unittest.main()
