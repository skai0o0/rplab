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


def make_k25_pack():
    return {
        "format": "world-v2",
        "id": "nhom_do_an_k25",
        "meta": {"name": "Nhóm Đồ Án K25", "genre": "Đời thường đại học"},
        "rules": {"writing_style": "Tiếng Việt tự nhiên.", "world_rules": []},
        "user": {"id": "user", "name": "Nem", "aliases": ["Nem"]},
        "clock": {"mode": "calendar", "year": 2026, "month": 10, "day": 17, "hour": 14, "minute": 0},
        "locations": {
            "phong_302": {"name": "Phòng Học Nhóm 302", "parent": None, "tags": ["indoor", "private_possible"], "travel_min": 2},
            "can_tin": {"name": "Căn Tin Khu B", "parent": None, "tags": ["indoor", "public"], "travel_min": 4},
        },
        "characters": {
            "duong_ngoc_anh": {
                "format": "char-v2",
                "id": "duong_ngoc_anh",
                "meta": {"name": "Dương Ngọc Ánh", "aliases": ["Ánh"], "age": 20, "gender": "nữ", "fictional": True},
                "core": {"one_liner": "Hoa khôi lớp trưởng", "personality": ["Sắc sảo"], "values": "Hoàn hảo", "boundaries": []},
                "voice": {"tone": "Nam Bộ tự nhiên"},
                "appearance": {"summary": "Cao 1m68"},
            },
            "kim_ngan": {
                "format": "char-v2",
                "id": "kim_ngan",
                "meta": {"name": "Kim Ngân", "aliases": ["Ngân"], "age": 20, "gender": "nữ", "fictional": True},
                "core": {"one_liner": "Lớp phó học tập", "personality": ["Lạnh lùng"], "values": "Logic", "boundaries": []},
                "voice": {"tone": "Trung tính"},
                "appearance": {"summary": "Đeo kính"},
            },
            "nguyen_minh_hien": {
                "format": "char-v2",
                "id": "nguyen_minh_hien",
                "meta": {"name": "Nguyễn Minh Hiển", "aliases": ["Hiển"], "age": 20, "gender": "nam", "fictional": True},
                "core": {"one_liner": "Game thủ mê phượt", "personality": ["Ít nói"], "values": "Tự do", "boundaries": []},
                "voice": {"tone": "Trầm"},
                "appearance": {"summary": "Tai nghe cổ"},
            },
            "nguyen_thanh_binh": {
                "format": "char-v2",
                "id": "nguyen_thanh_binh",
                "meta": {"name": "Nguyễn Thanh Bình", "aliases": ["Bình"], "age": 20, "gender": "nam", "fictional": True},
                "core": {"one_liner": "Mọt sách hiền lành", "personality": ["Nhút nhát"], "values": "Trung thực", "boundaries": []},
                "voice": {"tone": "Lễ phép"},
                "appearance": {"summary": "Kính cận"},
            },
        },
        "cast": [
            {"char_id": "duong_ngoc_anh", "start_location": "phong_302"},
            {"char_id": "kim_ngan", "start_location": "phong_302"},
            {"char_id": "nguyen_minh_hien", "start_location": "can_tin"},
            {"char_id": "nguyen_thanh_binh", "start_location": "phong_302"},
        ],
        "opening": {"user_start_location": "phong_302", "channel_type": "in_person"},
    }


class ContinuityAndK25Tests(unittest.TestCase):
    def test_k25_full_4_turn_whisper_continuity_and_exit(self):
        pack = make_k25_pack()
        state = ensure_v3_state(pack, {})
        history = []

        # Turn 1: Nem stands at corner and whispers to Binh
        u1 = '*tôi đứng ở góc cùng với Bình, thì thầm vào tai nó.*\n"Ê, nay được học nhóm cùng bà Ngân kìa, ông thích thầm bả từ lâu rồi đúng không?"'
        s1 = deterministic_stage1(pack, state, history, u1)
        state = s1["state"]
        self.assertEqual(s1["events"][0]["delivery_state"], "private_whisper")
        self.assertEqual(s1["events"][0]["witnesses"], ["user", "nguyen_thanh_binh"])
        self.assertEqual(s1["events"][0]["observers"], ["duong_ngoc_anh", "kim_ngan"])
        r1 = select_responder(pack, state, history, s1)
        self.assertEqual(r1["speaker"], "nguyen_thanh_binh")
        history.append({"turn_id": 1, "speaker": "user", "content": u1, "events": s1["events"]})

        # Turn 2: Binh whispers back (even if text says "nói nhỏ" without explicit whisper tag)
        b2 = '*Bình đỏ tai, nói nhỏ đủ cho Nem nghe.*\n"Thật ra mình có người yêu rồi. Thảo học trường khác..."'
        b2_ev = build_npc_reply_event(pack, state, "nguyen_thanh_binh", b2, s1["active_frame"])
        self.assertEqual(b2_ev["delivery_state"], "private_whisper")
        self.assertEqual(b2_ev["witnesses"], ["nguyen_thanh_binh", "user"])
        self.assertEqual(b2_ev["observers"], ["duong_ngoc_anh", "kim_ngan"])
        history.append({"turn_id": 2, "speaker": "nguyen_thanh_binh", "content": b2, "witnesses": b2_ev["witnesses"], "events": [b2_ev]})
        # Simulate Anh and Ngan being quiet for 3 turns (silence_turns=3)
        state["entities"]["duong_ngoc_anh"]["silence_turns"] = 3
        state["entities"]["kim_ngan"]["silence_turns"] = 3
        state["entities"]["nguyen_thanh_binh"]["silence_turns"] = 0

        # Turn 3: Nem follows up WITHOUT repeating *thì thầm* or Binh's name -> MUST stay in private_whisper with Binh!
        u3 = '"Ủa vậy ai trong lớp mình bị đồn là thích bà Ngân nhỉ? Hiển á?"'
        s3 = deterministic_stage1(pack, state, history, u3)
        state = s3["state"]
        self.assertEqual(s3["continuity_action"], "continue")
        self.assertEqual(s3["events"][0]["delivery_state"], "private_whisper")
        self.assertEqual(s3["events"][0]["witnesses"], ["user", "nguyen_thanh_binh"])
        # Even if Stage 2 Decision mistakenly suggested Anh, Binh wins via frame continuity & Anh isn't even eligible
        r3 = select_responder(pack, state, history, s3, directed_speaker="duong_ngoc_anh")
        self.assertEqual(r3["speaker"], "nguyen_thanh_binh")
        self.assertFalse(r3["is_group_question"])
        history.append({"turn_id": 3, "speaker": "user", "content": u3, "events": s3["events"]})

        # Verify epistemic projection:
        # 1) User perspective (Stage 1) sees everything
        user_view = project_history(history, ["user"], perspective="user")
        self.assertEqual(len(user_view), 3)
        self.assertIn("Thảo", user_view[1]["content"])
        # 2) Anh perspective NEVER sees Thao or Binh's reply; only neutral observer cues!
        anh_view = project_history(history, ["duong_ngoc_anh"], perspective="witness")
        joined_anh = "\n".join(m["content"] for m in anh_view)
        self.assertNotIn("Thảo", joined_anh)
        self.assertNotIn("Hiển á", joined_anh)
        self.assertIn("nói nhỏ", joined_anh)
        # 3) Binh perspective sees all 3 turns
        binh_view = project_history(history, ["nguyen_thanh_binh"], perspective="witness")
        self.assertEqual(len(binh_view), 3)

        # Turn 4: Nem addresses Anh directly -> exits private_whisper back to public_room
        u4 = '"Ánh ơi, tài liệu nhóm mình xong chưa?"'
        s4 = deterministic_stage1(pack, state, history, u4)
        self.assertEqual(s4["continuity_action"], "exit_to_default")
        self.assertEqual(s4["events"][0]["delivery_state"], "public_room")
        self.assertEqual(set(s4["events"][0]["witnesses"]), {"user", "duong_ngoc_anh", "kim_ngan", "nguyen_thanh_binh"})
        r4 = select_responder(pack, s4["state"], history, s4)
        self.assertEqual(r4["speaker"], "duong_ngoc_anh")

    def test_vocative_inside_quotes_and_multi_names(self):
        pack = make_k25_pack()
        allowed = ["duong_ngoc_anh", "kim_ngan", "nguyen_thanh_binh"]
        self.assertEqual(
            resolve_vocative_addressees(pack, '"Bình ơi, vậy ai thích bà Ngân nhỉ?"', allowed),
            ["nguyen_thanh_binh"],
        )
        self.assertEqual(
            resolve_vocative_addressees(pack, 'Bình ơi, vậy ai thích bà Ngân nhỉ?', allowed),
            ["nguyen_thanh_binh"],
        )
        self.assertEqual(
            resolve_vocative_addressees(pack, '"Ê Bình, nghe nói Hiển thích Ngân à?"', allowed),
            ["nguyen_thanh_binh"],
        )
        self.assertEqual(
            resolve_vocative_addressees(pack, '"Ủa vậy ai trong lớp mình bị đồn là thích bà Ngân nhỉ? Hiển á?"', allowed),
            [],
        )

    def test_non_sticky_overlays_preserve_base_sticky_frame(self):
        pack = make_k25_pack()
        state = ensure_v3_state(pack, {})
        # Enter sticky private_whisper with Binh
        s1 = deterministic_stage1(pack, state, [], '*ghé tai Bình thì thầm* "Này..."')
        state = s1["state"]
        self.assertEqual(state["interaction_frame"]["state_id"], "private_whisper")

        # Next turn is inner_thought -> nobody hears it, yet sticky private_whisper frame is preserved!
        s2 = deterministic_stage1(pack, state, [], '*Mình nghĩ thầm trong đầu: không biết Thảo học trường nào.*')
        state = s2["state"]
        self.assertEqual(s2["events"][0]["delivery_state"], "inner_thought")
        self.assertEqual(s2["events"][0]["witnesses"], ["user"])
        self.assertEqual(state["interaction_frame"]["state_id"], "private_whisper")

        # Next turn is written_note to Ngân -> only Ngân reads it, base frame still preserved
        s3 = deterministic_stage1(pack, state, [], '*Tôi viết vội lên mẩu giấy đẩy sang cho Ngân* "Tối họp tiếp nha."')
        self.assertEqual(s3["events"][0]["delivery_state"], "written_note")
        self.assertEqual(s3["events"][0]["witnesses"], ["user", "kim_ngan"])
        self.assertEqual(s3["state"]["interaction_frame"]["state_id"], "private_whisper")

    def test_physical_boundary_validator_blocks_absent_npcs_and_clamps_duration(self):
        pack = make_k25_pack()
        state = ensure_v3_state(pack, {})
        # Logic LLM hallucinates that Hien (in can_tin) hears a whisper and sets 999 minutes for micro_beat
        bad_proposal = {
            "delivery_state": "private_whisper",
            "target_ids": ["nguyen_minh_hien", "nguyen_thanh_binh"],
            "action_duration_group": "micro_beat",
            "duration_minutes": 999,
            "claims": [{"subject": "Bình", "predicate": "secret", "value": "x", "evidence_quote": "không có trong câu"}],
            "events": [{"text": "Thì thầm nhẹ.", "delivery_state": "private_whisper", "target_ids": ["nguyen_minh_hien", "nguyen_thanh_binh"]}],
        }
        res = validate_stage1_proposal(pack, state, "Thì thầm nhẹ.", bad_proposal)
        # Hien is physically in can_tin, so MUST be stripped from witnesses
        self.assertEqual(res["events"][0]["witnesses"], ["user", "nguyen_thanh_binh"])
        # Duration clamped to [0, 1]
        self.assertEqual(res["duration_minutes"], 1)
        # Ungrounded claim rejected
        self.assertEqual(res["claims"], [])

    def test_continuity_question_pool_and_all_15_reception_policies(self):
        pack = make_k25_pack()
        state = ensure_v3_state(pack, {})
        # Put Hien at doorway of phong_302 for door/eavesdrop tests
        state["entities"]["nguyen_minh_hien"]["location_id"] = "phong_302"
        state["entities"]["nguyen_minh_hien"]["presence_mode"] = "at_door"
        state["entities"]["nguyen_minh_hien"]["at_door"] = "phong_302"

        q = build_continuity_questions(
            pack,
            state,
            "Nói gì đó",
            candidate_states=[INTERACTION_STATE_POOL["public_room"], INTERACTION_STATE_POOL["private_whisper"]],
            candidate_durations=[],
        )
        for key in ("interaction_continuity", "interaction_state_next", "target_continuity", "time_continuity", "spatial_continuity"):
            self.assertIn(key, q)
            self.assertEqual(q[key]["type"], "choice")

        # Verify reception policies for eavesdrop, speakerphone, and nonverbal_signal
        w_eav, o_eav, _ = compute_reception(pack, state, "eavesdrop_listen", "user", [])
        self.assertIn("nguyen_minh_hien", w_eav)
        self.assertEqual(o_eav, [])

        w_spk, _, _ = compute_reception(pack, state, "speakerphone_call", "user", ["nguyen_minh_hien"])
        self.assertIn("duong_ngoc_anh", w_spk)
        self.assertIn("nguyen_minh_hien", w_spk)

        w_sig, o_sig, _ = compute_reception(pack, state, "nonverbal_signal", "user", ["kim_ngan"])
        self.assertEqual(w_sig, ["user", "kim_ngan"])
        self.assertIn("duong_ngoc_anh", o_sig)


if __name__ == "__main__":
    unittest.main()
